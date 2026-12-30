"""Merge finished match recordings into one upload per eFootball Net session."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import uuid

from youtube_upload import YouTubeError, delete_verified_recording

SESSION_ROOT = Path.home() / 'Library/Application Support/eFootball Net/sessions'
MEMBER_PHASES = ('queued', 'retry', 'waiting_upload_limit', 'pending_merge')
MIN_MEMBER_SECONDS = 10
MIN_MATCH_MEMBER_SECONDS = 120
NOTE_GRACE_SECONDS = 900
IDLE_SECONDS = 3600
MAX_MERGE_SECONDS = 39600
MAX_MERGE_BYTES = 200_000_000_000
FREE_SPACE_FACTOR = 2.2
MIN_FREE_BYTES = 6 * 1024**3
WIB = dt.timezone(dt.timedelta(hours=7))
MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun', 'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des')


def summary(session_id, root=None):
    root = SESSION_ROOT if root is None else root
    try:
        data = json.loads((Path(root) / str(session_id) / 'summary.json').read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def timestamp(value):
    try:
        return dt.datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError):
        return float('-inf')


def session_started_at(session_id, root=None):
    value = summary(session_id, root).get('started_at')
    return float(value) if isinstance(value, (int, float)) else None


def session_ended_at(session_id, root=None):
    value = summary(session_id, root).get('ended_at')
    return float(value) if isinstance(value, (int, float)) else None


def minimum_member_seconds(member):
    return MIN_MATCH_MEMBER_SECONDS if member.get('net_session') else MIN_MEMBER_SECONDS


def eligible(job):
    return (job.get('phase') in MEMBER_PHASES and job.get('kind') != 'merge'
            and not job.get('video_id')
            and not job.get('merged_into') and not job.get('hold_upload')
            and bool(job.get('created')))


def group_key(job):
    session = job.get('net_session')
    if isinstance(session, str) and session:
        return 'session:' + session
    created = dt.datetime.fromisoformat(job['created']).astimezone(WIB)
    return 'day:' + created.strftime('%Y-%m-%d')


def group_jobs(jobs, root=None):
    groups = {}
    for job in jobs:
        if not eligible(job):
            continue
        key = group_key(job)
        group = groups.setdefault(key, {'key': key, 'members': [], 'started_at': None, 'ended_at': None})
        group['members'].append(job)
    for key, group in groups.items():
        group['members'].sort(key=lambda job: timestamp(job.get('created')))
        if key.startswith('session:'):
            session_id = key.split(':', 1)[1]
            group['started_at'] = session_started_at(session_id, root)
            group['ended_at'] = session_ended_at(session_id, root)
    return sorted(groups.values(), key=lambda group: (group['ended_at'] is None,
                                                      group['ended_at'] or group['started_at'] or 0, group['key']))


def compact_groups(jobs, *, now, max_seconds, free_bytes=None, root=None, force=False):
    """Pack backlog recordings without a session into blocks of at most max_seconds.

    Legacy files have no session boundary, so a calendar day is an arbitrary cut
    that wastes one upload slot per short day. Packing keeps every block close to
    the soft cap and gives blocks of three or more matches a chapter list.
    """
    groups = group_jobs(jobs, root=root)
    sessions = [group for group in groups if group['key'].startswith('session:')]
    backlog = [group for group in groups
               if not group['key'].startswith('session:') and (force or due(group, now))]
    members = sorted((member for group in backlog for member in group['members']),
                     key=lambda job: timestamp(job.get('created')))
    chunks, current, seconds, size = [], [], 0.0, 0
    for member in members:
        duration = float(member.get('duration') or 0)
        grown_size = size + int(member.get('size') or 0)
        over = (seconds + duration > max_seconds
                or (free_bytes is not None and grown_size * FREE_SPACE_FACTOR > free_bytes))
        if current and over:
            chunks.append(current)
            current, seconds, size, grown_size = [], 0.0, 0, int(member.get('size') or 0)
        current.append(member)
        seconds, size = seconds + duration, grown_size
        if seconds >= max_seconds:
            chunks.append(current)
            current, seconds = [], 0.0
    if current:
        chunks.append(current)
    packed = [{'key': 'pack:' + chunk[0]['id'], 'members': chunk,
               'started_at': timestamp(chunk[0].get('created')), 'ended_at': None}
              for chunk in chunks]
    return sessions + packed


def due(group, now):
    members = group['members']
    if not members:
        return False
    finished = max(timestamp(job.get('created')) for job in members)
    if now - finished < NOTE_GRACE_SECONDS:
        return False
    return group.get('ended_at') is not None or now - finished >= IDLE_SECONDS


def label(group):
    if group['key'].startswith('session:') and group.get('started_at'):
        moment = dt.datetime.fromtimestamp(group['started_at'], WIB)
        return 'Sesi ' + f'{moment.day:02d} {MONTHS[moment.month - 1]} {moment.year} {moment:%H:%M}'
    if group['key'].startswith('pack:') and group.get('members'):
        first = dt.datetime.fromisoformat(group['members'][0]['created']).astimezone(WIB)
        last = dt.datetime.fromisoformat(group['members'][-1]['created']).astimezone(WIB)
        return range_label(first, last)
    newest = max(group['members'], key=lambda job: timestamp(job.get('created')))
    moment = dt.datetime.fromisoformat(newest['created']).astimezone(WIB)
    return f'{moment.day:02d} {MONTHS[moment.month - 1]} {moment.year}'


def range_label(first, last):
    if first.date() == last.date():
        return f'{last.day:02d} {MONTHS[last.month - 1]} {last.year}'
    if first.year != last.year:
        return (f'{first.day:02d} {MONTHS[first.month - 1]} {first.year}'
                f'–{last.day:02d} {MONTHS[last.month - 1]} {last.year}')
    if first.month != last.month:
        return f'{first.day:02d} {MONTHS[first.month - 1]}–{last.day:02d} {MONTHS[last.month - 1]} {last.year}'
    return f'{first.day:02d}–{last.day:02d} {MONTHS[last.month - 1]} {last.year}'


def group_merge_jobs(jobs, group):
    key = group['key']
    if key.startswith('session:'):
        session = key.split(':', 1)[1]
        return [job for job in jobs if job.get('kind') == 'merge'
                and job.get('phase') != 'merge_failed' and job.get('session') == session]
    if key.startswith('day:'):
        day = key.split(':', 1)[1]
        return [job for job in jobs if job.get('kind') == 'merge'
                and job.get('phase') != 'merge_failed' and not job.get('session')
                and job.get('day') == day]
    name = label(group)
    return [job for job in jobs if job.get('kind') == 'merge'
            and job.get('phase') != 'merge_failed' and not job.get('session')
            and not job.get('day') and job.get('label') == name]


def clock(seconds):
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, rest = divmod(rest, 60)
    return f'{hours}:{minutes:02d}:{rest:02d}' if hours else f'{minutes:02d}:{rest:02d}'


def note_of(member, index):
    note = ' '.join(str(member.get('note') or '').split())
    if note:
        return note
    moment = dt.datetime.fromisoformat(member['created']).astimezone(WIB)
    return f'Match {index} · {moment:%H:%M}'


def chapter_lines(members):
    lines, offset = [], 0.0
    for index, member in enumerate(members, start=1):
        lines.append(f'{clock(offset)} {note_of(member, index)}')
        offset += float(member.get('duration') or 0)
    return lines


def description(label, members):
    header = ['Rekaman eFootball untuk evaluasi permainan pribadi. GameDesk.', label]
    if len(members) >= 3:
        return '\n'.join(header + [''] + chapter_lines(members)) + '\n'
    return '\n'.join(header + [''] + [f'- {note_of(member, index)}'
                                      for index, member in enumerate(members, start=1)]) + '\n'


def title(label, count, part, parts):
    suffix = f' ({part}/{parts})' if parts > 1 else ''
    return f'eFootball — {label}{suffix} · {count} match'


def split_parts(members, *, free_bytes, max_seconds_soft):
    if free_bytes < MIN_FREE_BYTES:
        raise ValueError('Ruang penyimpanan kurang untuk menggabungkan rekaman.')
    parts, current, seconds, size = [], [], 0.0, 0
    for member in members:
        duration = float(member.get('duration') or 0)
        grown, grown_size = seconds + duration, size + int(member.get('size') or 0)
        fits = (grown <= min(max_seconds_soft, MAX_MERGE_SECONDS)
                and grown_size * FREE_SPACE_FACTOR <= min(free_bytes, MAX_MERGE_BYTES))
        if current and not fits:
            parts.append(current)
            current, grown, grown_size = [], duration, int(member.get('size') or 0)
        if (grown > MAX_MERGE_SECONDS or grown_size > MAX_MERGE_BYTES
                or grown_size * FREE_SPACE_FACTOR > free_bytes):
            raise ValueError('Satu bagian rekaman melebihi batas durasi atau ruang penyimpanan.')
        current.append(member)
        seconds, size = grown, grown_size
    if current:
        parts.append(current)
    return parts


FFMPEG = '/opt/homebrew/bin/ffmpeg'
FFPROBE = '/opt/homebrew/bin/ffprobe'


def read_json(path):
    try:
        data = json.loads(Path(path).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_json(path, data):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data) + '\n')
    temporary.chmod(0o600)
    temporary.replace(path)


def digest(path, chunk=1 << 20):
    sha = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for block in iter(lambda: handle.read(chunk), b''):
            sha.update(block)
    return sha.hexdigest()


def probe(path):
    result = subprocess.run([FFPROBE, '-v', 'error', '-show_streams', '-show_format',
                             '-of', 'json', str(path)], capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise ValueError('Hasil gabungan tidak dapat dibaca sebagai video.')
    return json.loads(result.stdout)


def concat_list_text(paths):
    return ''.join("file '" + str(path).replace("'", "'\\''") + "'\n" for path in paths)


def concat_command(list_file, output):
    return [FFMPEG, '-hide_banner', '-loglevel', 'error', '-f', 'concat', '-safe', '0',
            '-i', str(list_file), '-c', 'copy', '-movflags', '+faststart', '-f', 'mp4', '-n', str(output)]


def fallback_command(list_file, output):
    return [FFMPEG, '-hide_banner', '-loglevel', 'error', '-f', 'concat', '-safe', '0',
            '-i', str(list_file), '-c:v', 'h264_videotoolbox', '-b:v', '8M', '-pix_fmt', 'yuv420p',
            '-fps_mode', 'cfr', '-r', '60', '-c:a', 'aac', '-b:a', '160k',
            '-movflags', '+faststart', '-f', 'mp4', '-n', str(output)]


def scan_command(path):
    return [FFMPEG, '-hide_banner', '-loglevel', 'error', '-i', str(path),
            '-map', '0', '-c', 'copy', '-f', 'null', '-']


def scan_merged(path, runner=subprocess.run):
    try:
        result = runner(scan_command(path), capture_output=True)
    except OSError:
        return False
    return result.returncode == 0


def verify_merged(path, expected_seconds, inspect, scan=None):
    try:
        metadata = inspect(path)
        streams = metadata.get('streams') or []
        video = any(stream.get('codec_type') == 'video' and stream.get('codec_name') for stream in streams)
        audio = any(stream.get('codec_type') == 'audio' for stream in streams)
        duration = float(metadata['format']['duration'])
    except (OSError, ValueError, KeyError, TypeError):
        return False
    if not (video and audio and abs(duration - expected_seconds) <= max(0.5, expected_seconds * 0.002)):
        return False
    return scan is None or bool(scan(path))


def build(job, *, queue, sessions_root=SESSION_ROOT, runner=subprocess.run, inspect=None,
          scan=None, free_bytes=None):
    queue = Path(queue)
    inspect = inspect or probe
    scan = scan or scan_merged
    members = []
    for member in job.get('members') or []:
        stored = queue / (str(member.get('id')) + '.json')
        members.append(read_json(stored) or dict(member))
    if not members:
        raise ValueError('Tidak ada rekaman untuk digabungkan.')
    for member in members:
        if member.get('normalize_pending'):
            import sunshine_backend
            sunshine_backend.normalize_job(
                member, lambda value: save_json(queue / (value['id'] + '.json'), value))
    output = Path(job['file'])
    if free_bytes is None:
        free_bytes = shutil.disk_usage(output.parent).free
    seconds = sum(float(member.get('duration') or 0) for member in members)
    size = sum(int(member.get('size') or 0) for member in members)
    if seconds > MAX_MERGE_SECONDS or size > MAX_MERGE_BYTES:
        raise ValueError('Gabungan rekaman melebihi batas durasi atau ukuran.')
    if size * FREE_SPACE_FACTOR > free_bytes:
        raise ValueError('Ruang penyimpanan kurang untuk menggabungkan rekaman.')
    paths = [Path(member['file']) for member in members]
    for path, member in zip(paths, members):
        if not path.is_file() or path.stat().st_size != int(member.get('size') or 0):
            raise ValueError(f'Rekaman {member.get("id")} tidak utuh.')
    temporary = output.with_name(f'{output.stem}.{uuid.uuid4().hex}.part')
    with tempfile.TemporaryDirectory() as folder:
        list_file = Path(folder) / 'concat.txt'
        list_file.write_text(concat_list_text(paths))
        try:
            runner(concat_command(list_file, temporary), check=True, capture_output=True)
            verified = verify_merged(temporary, seconds, inspect, scan)
        except subprocess.CalledProcessError:
            verified = False
        if not verified:
            temporary.unlink(missing_ok=True)
            try:
                runner(fallback_command(list_file, temporary), check=True, capture_output=True)
                verified = verify_merged(temporary, seconds, inspect, scan)
            finally:
                if temporary.exists() and not verified:
                    temporary.unlink(missing_ok=True)
            if not verified:
                raise ValueError('Hasil gabungan tidak lolos verifikasi.')
    with temporary.open('rb') as handle:
        os.fsync(handle.fileno())
    final_size, final_digest = temporary.stat().st_size, digest(temporary)
    os.replace(temporary, output)
    label = job.get('label') or job.get('session') or job.get('day') or ''
    manifest = dict(job)
    manifest.pop('error', None)
    manifest.pop('retry_at', None)
    manifest.update(kind='merge', phase='queued', file=str(output), size=final_size,
                    sha256=final_digest, duration=round(seconds, 3),
                    description=description(label, members), title=job.get('title') or label,
                    members=members, privacy='unlisted', auto_upload=True,
                    delete_after_upload=True, created=dt.datetime.now().astimezone().isoformat())
    save_json(queue / (manifest['id'] + '.json'), manifest)
    for member in members:
        member.update(phase='merged', merged_into=manifest['id'])
        save_json(queue / (member['id'] + '.json'), member)
    return manifest


def unique_path(path):
    path = Path(path)
    if not path.exists():
        return path
    return path.with_name(f'{path.stem}-{uuid.uuid4().hex[:6]}{path.suffix}')


def plan(jobs, *, now, free_bytes, max_seconds_soft, root=None, force=False, only_key=None,
         compact=False):
    if compact and not only_key:
        groups = compact_groups(jobs, now=now, max_seconds=max_seconds_soft, free_bytes=free_bytes,
                                root=root, force=force)
    else:
        groups = group_jobs(jobs, root=root)
    if only_key:
        groups = [group for group in groups if group['key'] == only_key]
    if not force:
        groups = [group for group in groups if due(group, now)]
    groups.sort(key=lambda group: (group['ended_at'] is None,
                                   group['ended_at'] or group['started_at'] or 0, group['key']))
    result = []
    for group in groups:
        mergeable, dropped = [], []
        for member in group['members']:
            try:
                intact = (float(member.get('duration') or 0) >= minimum_member_seconds(member)
                          and Path(member['file']).is_file()
                          and Path(member['file']).stat().st_size == int(member.get('size') or 0))
            except (KeyError, OSError, TypeError, ValueError):
                intact = False
            (mergeable if intact else dropped).append(member)
        result.extend({'id': member['id'], 'promote': member['id']}
                      for member in dropped if member.get('phase') != 'queued')
        if len(mergeable) < 2:
            if (compact and mergeable
                    and int(mergeable[0].get('size') or 0) * FREE_SPACE_FACTOR > free_bytes):
                continue
            result.extend({'id': member['id'], 'promote': member['id']}
                          for member in mergeable if member.get('phase') != 'queued')
            continue
        try:
            parts = split_parts(mergeable, free_bytes=free_bytes, max_seconds_soft=max_seconds_soft)
        except ValueError:
            result.extend({'id': member['id'], 'promote': member['id']} for member in mergeable)
            continue
        name = label(group)
        start = group['started_at'] or timestamp(mergeable[0].get('created'))
        stamp = dt.datetime.fromtimestamp(start, WIB).strftime('%Y%m%d')
        folder = Path(mergeable[0]['file']).parent
        session = group['key'].split(':', 1)[1] if group['key'].startswith('session:') else None
        day = group['key'].split(':', 1)[1] if group['key'].startswith('day:') else None
        prior = group_merge_jobs(jobs, group)
        prior_last = max((int(job.get('part') or 1) for job in prior), default=0)
        prior_total = max((int(job.get('parts') or 1) for job in prior), default=0)
        first_part = max(len(prior), prior_last) + 1
        total_parts = max(prior_total, first_part - 1 + len(parts))
        for offset, part in enumerate(parts):
            index = first_part + offset
            result.append({
                'id': uuid.uuid4().hex, 'kind': 'merge', 'phase': 'merging',
                'session': session, 'day': day, 'label': name,
                'title': title(name, len(part), index, total_parts),
                'session_started_at': start,
                'file': str(unique_path(folder / f'efootball-merge-{stamp}-{index}.mp4')),
                'members': part, 'part': index, 'parts': total_parts,
                'created': dt.datetime.fromtimestamp(now).astimezone().isoformat(),
                'privacy': 'unlisted', 'auto_upload': True, 'delete_after_upload': True, 'attempts': 0,
            })
        break
    return result


def no_checkpoint():
    pass


def delete_members(job, *, queue, directory, checkpoint=no_checkpoint):
    queue = Path(queue)
    deleted, kept = [], []
    for entry in job.get('members') or []:
        path = queue / (str(entry.get('id')) + '.json')
        member = read_json(path)
        if not member:
            continue
        for prefix in ('', 'raw_'):
            if not member.get(prefix + 'file') or member.get(prefix + 'local_deleted'):
                continue
            if prefix == 'raw_' and member.get('raw_file') == member.get('file'):
                member['raw_local_deleted'] = bool(member.get('local_deleted'))
                continue
            target = {'file': member[prefix + 'file'], 'size': member.get(prefix + 'size'),
                      'sha256': member.get(prefix + 'sha256'),
                      'youtube_verified': True, 'delete_after_upload': True}
            try:
                delete_verified_recording(target, directory, checkpoint=checkpoint)
                member[prefix + 'local_deleted'] = True
                deleted.append(Path(member[prefix + 'file']).name)
            except (YouTubeError, OSError, RuntimeError, ValueError) as error:
                member['error'] = str(error)
                kept.append(Path(member[prefix + 'file']).name)
        save_json(path, member)
    return {'deleted': deleted, 'kept': kept}


def fail(merge_id, *, queue, error=None):
    queue = Path(queue)
    path = queue / (str(merge_id) + '.json')
    job = read_json(path)
    if not job:
        return {}
    job['attempts'] = int(job.get('attempts') or 0) + 1
    if error:
        job['error'] = str(error)
    if job['attempts'] >= 3:
        job['phase'] = 'merge_failed'
        for entry in job.get('members') or []:
            member_path = queue / (str(entry.get('id')) + '.json')
            member = read_json(member_path)
            if member:
                member['phase'] = 'queued'
                member.pop('merged_into', None)
                save_json(member_path, member)
        if not Path(job.get('file') or '').exists():
            path.unlink(missing_ok=True)
            return job
    else:
        job['phase'] = 'merging'
        job['retry_at'] = time.time() + 300
    save_json(path, job)
    return job
