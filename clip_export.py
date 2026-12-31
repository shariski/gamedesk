"""Cut local clips around eFootball Net Clip markers after a match recording ends."""
import datetime as dt
import json
import math
import os
from pathlib import Path
import subprocess
import uuid

import recording

DEFAULT_BEFORE = 60.0
DEFAULT_AFTER = 10.0
CLIP_LABEL = 'Clip'
FFMPEG = '/opt/homebrew/bin/ffmpeg'
DEFAULT_SESSION_ROOT = (Path.home() / 'Library/Application Support/eFootball Net/sessions')


def _valid_number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value >= 0)


def clip_settings(cfg=None):
    cfg = cfg or {}
    before = cfg.get('clip_before_seconds')
    after = cfg.get('clip_after_seconds')
    return (float(before) if _valid_number(before) else DEFAULT_BEFORE,
            float(after) if _valid_number(after) else DEFAULT_AFTER)


def marker_window(marker_at, recording_start, duration, before, after):
    values = (marker_at, recording_start, duration, before, after)
    if not all(isinstance(value, (int, float)) and not isinstance(value, bool)
               and math.isfinite(value) for value in values):
        return None
    duration = float(duration)
    before = float(before)
    after = float(after)
    if duration <= 0 or before < 0 or after < 0:
        return None
    if marker_at < recording_start or marker_at > recording_start + duration:
        return None
    relative = marker_at - recording_start
    start = max(0.0, relative - before)
    end = min(duration, relative + after)
    if end <= start:
        return None
    return start, end


def clip_output_path(clips_dir, net_session, marker_at, index, local_tz=None):
    safe = ''.join(char for char in str(net_session) if char.isalnum() or char in '-_')[:80] or 'session'
    if local_tz is None:
        stamp = dt.datetime.fromtimestamp(float(marker_at)).astimezone()
    else:
        stamp = dt.datetime.fromtimestamp(float(marker_at), local_tz)
    return Path(clips_dir) / f'{safe}-{stamp.strftime("%Y%m%d-%H%M%S")}-{int(index)}.mp4'


def ffmpeg_clip_command(source, output, start, duration):
    return [FFMPEG, '-hide_banner', '-loglevel', 'error',
            '-ss', f'{start:.3f}', '-i', str(source), '-t', f'{duration:.3f}',
            '-map', '0:v:0', '-map', '0:a:0?', '-c:v', 'libx264', '-preset', 'veryfast',
            '-crf', '18', '-c:a', 'aac', '-b:a', '160k', '-movflags', '+faststart',
            '-n', str(output)]


def _read_markers(session_root, net_session):
    if not isinstance(net_session, str) or not net_session:
        return None
    if Path(net_session).name != net_session or '/' in net_session or '\\' in net_session:
        return None
    summary = Path(session_root) / net_session / 'summary.json'
    try:
        data = json.loads(summary.read_text())
    except (OSError, ValueError):
        return None
    markers = data.get('markers') if isinstance(data, dict) else None
    if not isinstance(markers, list):
        return None
    return markers


def _recording_start(job):
    value = job.get('recording_started_at')
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    created = job.get('created') or job.get('started')
    if isinstance(created, str):
        try:
            return dt.datetime.fromisoformat(created).timestamp()
        except ValueError:
            return None
    if isinstance(created, (int, float)) and not isinstance(created, bool) and math.isfinite(created):
        return float(created)
    return None


def export_clips_for_job(job, *, cfg=None, session_root=None, runner=subprocess.run,
                         notify=recording.notify):
    result = {'status': 'skipped', 'clips': [], 'errors': []}
    if not isinstance(job, dict):
        return result
    net_session = job.get('net_session')
    session_root = DEFAULT_SESSION_ROOT if session_root is None else Path(session_root)
    markers = _read_markers(session_root, net_session)
    if markers is None:
        return result
    clip_markers = [marker for marker in markers
                    if isinstance(marker, dict) and marker.get('label') == CLIP_LABEL]
    if not clip_markers:
        return result
    source_value = job.get('raw_file') or job.get('file')
    if not source_value or not Path(source_value).is_file():
        result['status'] = 'error'
        result['errors'].append('source recording is missing')
        return result
    source = Path(source_value)
    duration = job.get('duration')
    if not isinstance(duration, (int, float)) or isinstance(duration, bool) or not math.isfinite(duration) or duration <= 0:
        result['status'] = 'error'
        result['errors'].append('recording duration is invalid')
        return result
    duration = float(duration)
    recording_start = _recording_start(job)
    if recording_start is None:
        result['status'] = 'error'
        result['errors'].append('recording start time is missing')
        return result
    try:
        if cfg is None:
            cfg = recording.config()
        root = recording.recordings_directory(cfg)
        clips_dir = root / 'Clips'
        clips_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            os.chmod(clips_dir, 0o700)
        except OSError:
            pass
    except (OSError, RuntimeError, ValueError) as error:
        result['status'] = 'error'
        result['errors'].append(str(error))
        return result

    before, after = clip_settings(cfg)
    eligible = []
    for index, marker in enumerate(clip_markers):
        marker_at = marker.get('at')
        if not isinstance(marker_at, (int, float)) or isinstance(marker_at, bool) or not math.isfinite(marker_at):
            continue
        window = marker_window(float(marker_at), recording_start, duration, before, after)
        if window is None:
            continue
        eligible.append((index, float(marker_at), window))
    if not eligible:
        return result

    for index, marker_at, (start, end) in eligible:
        destination = clip_output_path(clips_dir, net_session, marker_at, index)
        if destination.exists():
            continue
        temporary = destination.with_name(
            f'{destination.stem}.{uuid.uuid4().hex[:8]}.tmp{destination.suffix}')
        timeout = max(60.0, duration / 5 + 30)
        try:
            command = ffmpeg_clip_command(source, temporary, start, end - start)
            completed = runner(command, timeout=timeout, capture_output=True, text=True)
            if getattr(completed, 'returncode', 1) != 0:
                detail = (getattr(completed, 'stderr', '') or '').strip()
                raise RuntimeError(detail[-500:] or 'ffmpeg exited with an error')
            if not temporary.is_file() or temporary.stat().st_size == 0:
                raise RuntimeError('ffmpeg did not write the clip')
            temporary.replace(destination)
            result['clips'].append({'marker_at': marker_at, 'index': index,
                                    'path': str(destination), 'start': start, 'end': end})
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            result['errors'].append(f'clip {index}: {error}')
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    if result['clips'] and result['errors']:
        result['status'] = 'partial'
    elif result['clips']:
        result['status'] = 'done'
    elif result['errors']:
        result['status'] = 'error'
    if result['clips']:
        try:
            notify(f'{len(result["clips"])} clips saved to {clips_dir}')
        except Exception:
            pass
    return result
