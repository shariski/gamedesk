"""GameDesk recording controller: desktop capture over SSH, encoding on the Mac."""
import argparse
import base64
import datetime as dt
import fcntl
import hashlib
import importlib.machinery
import ipaddress
import json
import math
import os
from pathlib import Path
import plistlib
import signal
import shutil
import subprocess
import sys
import threading
import time
import uuid
import tempfile
import urllib.request
import zipfile

import recording_merge
from youtube_upload import (ChannelUploadLimitReached, ChannelVerificationRequired, Client, YouTubeError,
                            delete_verified_recording, save_json, verify_video)

ROOT = Path(__file__).resolve().parent
DIRECTORY = Path.home() / '.config/gamedesk'
CONFIG = DIRECTORY / 'recording.json'
STATE = DIRECTORY / 'recording-state.json'
QUEUE = DIRECTORY / 'uploads'
LOGS = Path.home() / 'Library/Logs/gamedesk/recording'
LABEL = 'local.gamedesk.recording'
PYTHON = sys.executable
ACTIVE_PHASES = ('starting', 'recording', 'stopping')
MIN_UPLOAD_DURATION = 10
MIN_MATCH_DURATION = 120
UPLOAD_SKIPPED = 'skipped_invalid'
UPLOAD_LIMIT_PHASE = 'waiting_upload_limit'
UPLOAD_LIMIT_FILE = 'youtube-upload-limit.json'
UPLOAD_LIMIT_WAIT = 24 * 60 * 60
# This build uses the NVENC API supported by Lenovo's 581.29 driver. Newer
# unpinned builds can require API 13.1 / driver 610 and cannot encode here.
WINDOWS_FFMPEG_URL = 'https://github.com/GyanD/codexffmpeg/releases/download/8.0/ffmpeg-8.0-essentials_build.zip'
WINDOWS_FFMPEG_SHA256 = '647e467caf82b9fa200a562769b5ff4d736aaf725804ed2c64ea9752106fa569'


def config():
    if not CONFIG.exists():
        raise RuntimeError('Jalankan gamedesk record setup dahulu.')
    return json.loads(CONFIG.read_text())


def recordings_directory(cfg=None, *, create=False, verify_volume=True):
    """Resolve the selected storage without creating a missing external mount."""
    cfg = config() if cfg is None else cfg
    directory = Path(cfg['recordings_directory']).expanduser()
    volume = cfg.get('recordings_volume')
    if volume:
        mount = Path(volume['mount_point'])
        if not mount.is_absolute() or mount.is_symlink() or not mount.is_mount():
            raise RuntimeError(f'Recording drive is disconnected: {mount}. Connect it before recording or uploading.')
        if not directory.is_absolute() or not directory.resolve().is_relative_to(mount.resolve()):
            raise ValueError('The recording folder is outside the selected external drive.')
        if verify_volume:
            result = subprocess.run(['/usr/sbin/diskutil', 'info', '-plist', str(mount)],
                                    capture_output=True, check=True, timeout=5)
            info = plistlib.loads(result.stdout)
            if info.get('VolumeUUID') != volume['uuid'] or info.get('MountPoint') != str(mount):
                raise RuntimeError(f'The expected recording drive is not mounted at {mount}.')
            if info.get('ReadOnlyVolume'):
                raise RuntimeError(f'The recording drive is read-only: {mount}.')
        if directory.exists() and directory.stat().st_dev != mount.stat().st_dev:
            raise RuntimeError('The recording folder is on a different storage device.')
    if create:
        directory.mkdir(parents=True, exist_ok=True)
    return directory


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {} if default is None else default


def upload_control():
    return read_json(DIRECTORY / 'upload-control.json')


class UploadPaused(Exception):
    pass


class UploadRun:
    def __init__(self, generation=None):
        self.generation = upload_control().get('generation', '') if generation is None else generation

    def check(self):
        state = upload_control()
        if state.get('held') or state.get('generation', '') != self.generation:
            raise UploadPaused

    def wait(self, seconds):
        deadline = time.monotonic() + seconds
        while (remaining := deadline - time.monotonic()) > 0:
            self.check()
            time.sleep(min(.5, remaining))


def remote_command(action, session_id=None, desktop=False):
    cfg = config()
    if action not in ('Stream', 'Audio', 'Stop', 'Probe'):
        raise ValueError('Invalid remote action')
    if session_id and (len(session_id) != 32 or any(c not in '0123456789abcdef' for c in session_id)):
        raise ValueError('Invalid recording session')
    command = "& (Join-Path $env:LOCALAPPDATA 'GameDesk\\recording\\record-stream.ps1') -Action " + action
    if session_id:
        command += ' -SessionId ' + session_id
    if desktop:
        command += ' -AllowDesktop'
    encoded = base64.b64encode(command.encode('utf-16le')).decode()
    args = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', '-o', 'Compression=no',
            '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=3',
            '-o', 'StrictHostKeyChecking=yes']
    if cfg.get('lan_ip'):
        address = ipaddress.IPv4Address(cfg['lan_ip'])
        if not address.is_private or address.is_loopback:
            raise ValueError('Recording requires a private LAN IP')
        args += ['-o', 'HostName=' + str(address), '-o', 'HostKeyAlias=' + cfg['ssh_host']]
    if action in ('Stream', 'Audio', 'Stop'):
        mode = {'Stream': 'video', 'Audio': 'audio', 'Stop': 'stop'}[action]
        command = r'AppData\Local\GameDesk\recording\record-bridge.exe ' + mode + ' ' + session_id
        if desktop:
            command += ' --desktop'
        return args + [cfg['ssh_host'], command]
    return args + [cfg['ssh_host'], 'powershell.exe -NoProfile -ExecutionPolicy Bypass -EncodedCommand ' + encoded]


def probe():
    if config().get('backend') == 'local':
        import local_backend
        return local_backend.probe()
    result = subprocess.run(remote_command('Probe'), capture_output=True, timeout=20)
    if result.returncode:
        raise RuntimeError('Lenovo belum terhubung: ' + result.stderr.decode(errors='replace')[:300])
    return json.loads(result.stdout.decode('utf-8-sig'))


def live_state():
    state = read_json(STATE)
    if state.get('phase') in ACTIVE_PHASES:
        pid = state.get('pid', 0)
        command = subprocess.run(['/bin/ps', '-p', str(pid), '-o', 'command='], capture_output=True, text=True)
        if command.returncode or f'_record {state.get("id")}' not in command.stdout:
            state['phase'] = 'interrupted'
            state['error'] = ('Proses rekaman terputus; file akan diperiksa untuk pemulihan.' if state.get('backend')=='sunshine'
                              else 'Proses rekaman berhenti; file parsial tidak diupload otomatis.')
    return state


def notify(message):
    # Use a file-safe fixed AppleScript string; no shell or AppleScript interpolation.
    script = 'on run argv\ndisplay notification (item 1 of argv) with title "GameDesk"\nend run'
    try:
        subprocess.Popen(['/usr/bin/osascript', '-e', script, message], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    except OSError:
        pass


def start_recording(test=False, seconds=0, automatic=False, resume_of=None, pilot=False, raw=False,
                    session_id=None, net_session=None):
    if session_id is not None and (len(session_id) != 32 or any(c not in '0123456789abcdef' for c in session_id)):
        raise ValueError('Invalid recording session ID')
    if net_session is not None:
        parts = net_session.split('-')
        if (len(parts) != 3 or len(parts[0]) != 8 or not parts[0].isdigit()
                or len(parts[1]) != 6 or not parts[1].isdigit()
                or len(parts[2]) != 6 or any(c not in '0123456789abcdef' for c in parts[2])):
            raise ValueError('Invalid eFootball Net session ID')
    cfg = config()
    if pilot and not test:
        cfg.update(match_auto=False, pilot_one_match=True, pilot_hold_upload=True)
        save_json(CONFIG, cfg)
    elif raw and not test:
        cfg.update(match_auto=False, pilot_one_match=True, pilot_hold_upload=False, upload_raw=True)
        save_json(CONFIG, cfg)
    pilot_local = cfg.get('backend') == 'local' and cfg.get('pilot_one_match')
    if not test and cfg.get('recording_suspended_reason') and not pilot_local:
        raise RuntimeError('Rekaman ditangguhkan: ' + cfg['recording_suspended_reason'])
    current = live_state()
    if current.get('phase') in ACTIVE_PHASES:
        return current
    if cfg.get('recordings_volume'):
        recordings_directory(cfg)
    if not test:
        if cfg.get('backend') == 'local':
            import local_backend
            info = local_backend.probe()
            running = bool(info.get('game_running'))
            if not running and info.get('error'):
                raise RuntimeError(info['error'])
        else:
            running = broker_state().get('game_ready') if cfg.get('backend')=='sunshine' else probe()['game_running']
        if not running:
            raise RuntimeError('Buka eFootball dahulu; atau gunakan record play untuk membukanya.')
    path = recordings_directory(cfg, create=True)
    free = shutil.disk_usage(path).free
    if free < 2 * 1024**3:
        raise RuntimeError('Recording storage has less than 2 GB free. Free space before recording.')
    session_id = session_id or uuid.uuid4().hex
    LOGS.mkdir(parents=True, exist_ok=True)
    args = [PYTHON, str(ROOT / 'recording.py'), '_record', session_id]
    if test:
        args += ['--test']
    if seconds:
        args += ['--seconds', str(seconds)]
    if automatic:
        args += ['--automatic']
    if resume_of:
        if len(resume_of)!=32 or any(c not in '0123456789abcdef' for c in resume_of):
            raise ValueError('Invalid prior recording ID')
        args += ['--resume-of', resume_of]
    if net_session:
        args += ['--net-session', net_session]
    with (LOGS / f'{session_id}-worker.log').open('ab') as log:
        worker = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline:
        state = read_json(STATE)
        if state.get('id') == session_id:
            if state.get('phase') == 'recording':
                return state
            if state.get('phase') not in ACTIVE_PHASES:
                raise RuntimeError(state.get('error', 'Rekaman berhenti sebelum siap.'))
        if worker.poll() is not None:
            raise RuntimeError('Worker rekaman gagal. Periksa gamedesk record status.')
        time.sleep(.2)
    os.kill(worker.pid, signal.SIGUSR1)
    raise RuntimeError('Capture belum siap setelah 35 detik. Periksa log rekaman.')


def stop_recording(wait=True, manual=True, expected_id=None):
    state = live_state()
    if state.get('phase') not in ACTIVE_PHASES or (expected_id is not None and state.get('id') != expected_id):
        return state
    if manual:
        save_json(DIRECTORY / 'recording-suppressed.json', {'game_pid': state.get('game_pid'),
                                                          'recording_id': state.get('id')})
    os.kill(state['pid'], signal.SIGUSR1)
    if wait:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            state = live_state()
            if state.get('phase') not in ACTIVE_PHASES or (expected_id is not None and state.get('id') != expected_id):
                return state
            time.sleep(.2)
        raise RuntimeError('Rekaman masih menyelesaikan file; periksa record status.')
    return state


def parse_progress(path):
    pairs = {}
    try:
        with path.open('rb') as stream:
            stream.seek(0, os.SEEK_END)
            offset = max(0, stream.tell() - 16384)
            stream.seek(offset)
            lines = stream.read().decode(errors='replace').splitlines(keepends=True)
        if offset:
            lines = lines[1:]
        for line in lines:
            if not line.endswith('\n'):
                continue  # FFmpeg may be in the middle of writing its next update.
            if '=' in line:
                key, value = line.strip().split('=', 1)
                pairs[key] = value
    except FileNotFoundError:
        pass
    return pairs


class InvalidRecording(RuntimeError):
    pass


def inspect_video(path):
    result = subprocess.run(['/opt/homebrew/bin/ffprobe', '-v', 'error', '-show_streams', '-show_format',
                             '-of', 'json', str(path)], capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise InvalidRecording('File rekaman tidak dapat dibaca sebagai video.')
    data = json.loads(result.stdout)
    video = next((s for s in data['streams'] if s['codec_type'] == 'video'), None)
    try:
        duration = float(data['format'].get('duration', 0))
    except (TypeError, ValueError) as error:
        raise InvalidRecording('Durasi rekaman tidak dapat ditentukan.') from error
    if not video or not math.isfinite(duration) or duration < .1:
        raise InvalidRecording('File rekaman tidak memiliki video yang valid.')
    return data


def minimum_upload_duration(job=None):
    return MIN_MATCH_DURATION if job and job.get('net_session') else MIN_UPLOAD_DURATION


def validated_upload_duration(path, minimum=MIN_UPLOAD_DURATION):
    # Opening the file first lets missing or inaccessible storage use the normal retry path.
    with path.open('rb'):
        metadata = inspect_video(path)
    video = next((s for s in metadata['streams'] if s['codec_type'] == 'video'
                  and not s.get('disposition', {}).get('attached_pic')), None)
    if video is None:
        raise InvalidRecording('File rekaman tidak memiliki trek video.')
    frame_count = video.get('nb_frames')
    if frame_count not in (None, 'N/A') and int(frame_count) < 2:
        raise InvalidRecording('Trek video memiliki kurang dari dua frame.')
    duration = float(metadata['format']['duration'])
    stream_duration = video.get('duration')
    video_duration = duration if stream_duration in (None, 'N/A') else float(stream_duration)
    if not math.isfinite(video_duration) or video_duration <= 0:
        raise InvalidRecording('Durasi trek video tidak valid.')
    playback_duration = min(video_duration, duration)
    if playback_duration < minimum:
        raise InvalidRecording(f'Durasi video {playback_duration:.2f} detik di bawah minimum '
                               f'{minimum} detik.')
    return duration


def video_receiver_command(cfg, partial, progress):
    codec = cfg.get('transport_codec', 'h264_nvenc')
    if codec not in ('h264_nvenc', 'h264_qsv', 'utvideo'):
        raise ValueError('Invalid transport codec')
    args = ['/opt/homebrew/bin/ffmpeg', '-hide_banner', '-loglevel', 'warning']
    if codec in ('h264_nvenc', 'h264_qsv'):
        args += ['-f', 'nut', '-probesize', '32768', '-analyzeduration', '100000', '-fpsprobesize', '0']
    args += ['-i', 'pipe:0', '-map', '0:v:0', '-an']
    if codec in ('h264_nvenc', 'h264_qsv'):
        args += ['-c:v', 'copy']
    else:
        args += ['-c:v', 'h264_videotoolbox', '-allow_sw', '0', '-b:v', cfg.get('video_bitrate', '8M'),
                 '-pix_fmt', 'yuv420p', '-fps_mode', 'cfr', '-r', str(cfg['fps'])]
    return args + ['-progress', str(progress), '-stats_period', '0.5', '-n', str(partial)]


def record_worker(session_id, test=False, seconds=0, automatic=False, resume_of=None, net_session=None):
    if config().get('backend') == 'local':
        import local_backend
        return local_backend.record_worker(session_id, test, seconds, automatic, resume_of, net_session)
    if config().get('backend') == 'sunshine':
        import sunshine_backend
        return sunshine_backend.record_worker(session_id, test, seconds, automatic, resume_of, net_session)
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)
    lock = (DIRECTORY / 'recording.lock').open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise RuntimeError('Rekaman lain sedang berjalan.')
    stop = threading.Event()
    for sig in (signal.SIGUSR1, signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    cfg = config()
    now = dt.datetime.now().astimezone()
    stem = ('test-' if test else 'efootball-') + now.strftime('%Y%m%d-%H%M%S') + '-' + session_id[:8]
    directory = recordings_directory(cfg, create=True)
    partial = directory / (stem + '.partial.mkv')
    audio = directory / (stem + '.partial.wav')
    final = directory / (stem + '.mp4')
    progress = LOGS / (session_id + '-progress.txt')
    state = {'id': session_id, 'pid': os.getpid(), 'phase': 'starting', 'started': now.isoformat(),
             'file': str(partial), 'test': test, 'automatic': automatic,
             'transport_codec': cfg.get('transport_codec', 'h264_nvenc')}
    try:
        state['game_pid'] = probe().get('game_pid')
    except Exception:
        state['game_pid'] = None
    save_json(STATE, state)
    caffeinate = subprocess.Popen(['/usr/bin/caffeinate', '-i', '-w', str(os.getpid())])
    source = encoder = audio_source = None
    started_clock = time.monotonic()
    try:
        with (LOGS / (session_id + '-windows.log')).open('wb') as windows_log, \
             (LOGS / (session_id + '-encoder.log')).open('wb') as encoder_log, \
             audio.open('xb') as audio_file, \
             (LOGS / (session_id + '-audio.log')).open('wb') as audio_log:
            source = subprocess.Popen(remote_command('Stream', session_id, test), stdout=subprocess.PIPE,
                                      stderr=windows_log, stdin=subprocess.DEVNULL)
            audio_source = subprocess.Popen(remote_command('Audio', session_id), stdout=audio_file,
                                            stderr=audio_log, stdin=subprocess.DEVNULL)
            ffmpeg = video_receiver_command(cfg, partial, progress)
            encoder = subprocess.Popen(ffmpeg, stdin=source.stdout, stdout=subprocess.DEVNULL, stderr=encoder_log)
            source.stdout.close()
            ready_time = None
            while encoder.poll() is None:
                current = parse_progress(progress)
                if int(current.get('frame', '0')) > 0 and state['phase'] == 'starting':
                    ready_time = time.monotonic()
                    state['phase'] = 'recording'
                    state['width'], state['height'], state['fps'] = cfg['width'], cfg['height'], cfg['fps']
                    save_json(STATE, state)
                    if not test:
                        notify(f'Rekam eFootball {cfg["width"]}×{cfg["height"]} {cfg["fps"]} FPS dimulai.')
                if stop.is_set() or (seconds and ready_time and time.monotonic() - ready_time >= seconds):
                    state['phase'] = 'stopping'
                    save_json(STATE, state)
                    subprocess.run(remote_command('Stop', session_id), capture_output=True, timeout=15)
                    break
                if state['phase'] == 'starting' and time.monotonic() - started_clock > 32:
                    raise RuntimeError('Tidak ada frame dari Windows; periksa log capture.')
                stop.wait(.2)
            encoder.wait(timeout=15)
            source.wait(timeout=15)
            audio_source.wait(timeout=10)
            if encoder.returncode or source.returncode or audio_source.returncode:
                raise RuntimeError('Capture atau encoder berhenti dengan error; file parsial dipertahankan.')
        # Matroska protects the recording if power/network drops. Only finalized MP4s enter the upload queue.
        metadata = inspect_video(partial)
        subprocess.run(['/opt/homebrew/bin/ffmpeg', '-hide_banner', '-loglevel', 'error', '-i', str(partial),
                        '-i', str(audio), '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'copy',
                        '-c:a', 'aac', '-b:a', '160k', '-af', 'aresample=async=1:first_pts=0,apad',
                        '-shortest', '-movflags', '+faststart', '-n', str(final)], check=True,
                       timeout=max(120, float(metadata['format']['duration']) / 20 + 60))
        inspect_video(final)
        partial.unlink()
        audio.unlink()
        state.update(phase='local_test' if test else 'queued', file=str(final),
                     finished=dt.datetime.now().astimezone().isoformat(),
                     duration=float(metadata['format']['duration']))
        if not test:
            with final.open('rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            manifest = {'id': session_id, 'file': str(final), 'size': final.stat().st_size,
                        'sha256': digest, 'title': 'eFootball — ' + now.strftime('%d %b %Y %H:%M'),
                        'phase': 'queued', 'created': now.isoformat(), 'privacy': 'unlisted',
                        'duration': state['duration'],
                        'delete_after_upload': cfg.get('delete_after_upload', True)}
            save_json(QUEUE / (session_id + '.json'), manifest)
            notify('Rekaman selesai. Upload Unlisted masuk antrean.')
        save_json(STATE, state)
    except Exception as error:
        state.update(phase='error', error=str(error))
        save_json(STATE, state)
        notify('Rekaman tertahan: ' + str(error)[:130])
        raise
    finally:
        if source and source.poll() is None:
            try:
                subprocess.run(remote_command('Stop', session_id), capture_output=True, timeout=10)
                source.wait(timeout=8)
            except (subprocess.SubprocessError, OSError):
                source.kill()
        for process in (encoder, source, audio_source):
            if process and process.poll() is None:
                process.kill()
                process.wait()
        caffeinate.terminate()
        caffeinate.wait()
        lock.close()


def mark_pilot_completed(recording_id):
    path = QUEUE / (str(recording_id) + '.json')
    job = read_json(path)
    if job:
        job['pilot_completed_at'] = dt.datetime.now().astimezone().isoformat()
        save_json(path, job)


def release_pilot_holds(ids=None):
    released = []
    wanted = set(ids) if ids is not None else None
    for path in QUEUE.glob('*.json'):
        job = read_json(path)
        if job.get('hold_upload') and (wanted is None or job.get('id') in wanted):
            job['hold_upload'] = False
            save_json(path, job)
            released.append(job.get('id'))
    return released


def discard_invalid_capture(path, directory):
    path = Path(path)
    root = Path(directory).resolve()
    if path.is_symlink() or path.resolve().parent != root:
        raise ValueError('Lokasi rekaman tidak sesuai direktori rekaman; penghapusan dibatalkan.')
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    return True


def delete_invalid_job_files(job, directory):
    for prefix in ('', 'raw_'):
        path = job.get(prefix + 'file')
        if not path or job.get(prefix + 'local_deleted'):
            continue
        if prefix == 'raw_' and job.get('raw_file') == job.get('file'):
            job['raw_local_deleted'] = bool(job.get('local_deleted'))
            continue
        target = {'file': path, 'size': job.get(prefix + 'size'),
                  'sha256': job.get(prefix + 'sha256'),
                  'youtube_verified': True, 'delete_after_upload': True}
        try:
            job[prefix + 'local_deleted'] = delete_verified_recording(target, directory)
        except (YouTubeError, OSError, RuntimeError, ValueError) as error:
            job[prefix + 'cleanup_error'] = str(error)


def upload_one(path, run=None):
    run = run or UploadRun()
    run.check()
    cfg = config()
    job = read_json(path)
    if job.get('phase') in ('merging', 'merge_failed', UPLOAD_SKIPPED) or (
            job.get('hold_upload') and not job.get('youtube_verified')):
        return
    persist = lambda value: save_json(path, value)
    client = Client(DIRECTORY, cfg['channel_handle'], checkpoint=run.check)
    def delete_local_files():
        run.check()
        directory = recordings_directory(cfg)
        job['local_deleted'] = delete_verified_recording(job, directory, checkpoint=run.check)
        if job.get('raw_file'):
            raw = {'file': job['raw_file'], 'size': job['raw_size'], 'sha256': job['raw_sha256'],
                   'youtube_verified': job.get('youtube_verified'), 'delete_after_upload': job.get('delete_after_upload')}
            job['raw_local_deleted'] = delete_verified_recording(raw, directory, checkpoint=run.check)
    if job.get('youtube_verified'):
        try:
            delete_local_files()
            if job.get('kind') == 'merge':
                recording_merge.delete_members(job, queue=QUEUE, directory=recordings_directory(cfg),
                                               checkpoint=run.check)
            job.pop('error', None)
            job.pop('retry_at', None)
        except (YouTubeError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            job.update(error=str(error), retry_at=time.time()+60)
        persist(job)
        return
    if not client.configured():
        job['phase'] = 'waiting_auth'
        job['retry_at'] = time.time() + 15
        persist(job)
        return
    try:
        limit_path = DIRECTORY / UPLOAD_LIMIT_FILE
        limit = read_json(limit_path)
        if (not job.get('video_id') and limit.get('channel') == cfg['channel_handle']
                and limit.get('retry_at', 0) > time.time()):
            job.update(phase=UPLOAD_LIMIT_PHASE, error=limit['error'], retry_at=limit['retry_at'])
            persist(job)
            return
        if job.get('normalize_pending'):
            import sunshine_backend
            sunshine_backend.normalize_job(job, persist, checkpoint=run.check)
            persist(job)
        if not job.get('video_id'):
            run.check()
            recordings_directory(cfg)
            job['duration'] = validated_upload_duration(Path(job['file']),
                                                       minimum=minimum_upload_duration(job))
            run.check()
            job['phase'] = 'uploading'
            persist(job)
            job['video_id'] = client.upload(job, persist)
            job['url'] = 'https://youtu.be/' + job['video_id']
            job['phase'] = 'processing'
            job.pop('upload_session', None)
            persist(job)
        job.setdefault('url', 'https://youtu.be/' + job['video_id'])
        run.check()
        video = client.video(job['video_id'])
        if verify_video(video, job['channel_id']):
            job.update(phase='uploaded', youtube_verified=True, verified_at=dt.datetime.now().astimezone().isoformat())
            job.pop('error', None)
            job.pop('retry_at', None)
            persist(job)  # Commit verification before the separately authorized local deletion.
            delete_local_files()
            if job.get('kind') == 'merge':
                recording_merge.delete_members(job, queue=QUEUE, directory=recordings_directory(cfg),
                                               checkpoint=run.check)
            persist(job)
            state = read_json(STATE)
            if state.get('id') == job['id']:
                state.update(phase='uploaded', url=job['url'], local_deleted=job['local_deleted'])
                save_json(STATE, state)
            notify('Upload Unlisted selesai: ' + job['url'])
        elif job.get('phase') != 'processing' or 'error' in job or 'retry_at' in job:
            job['phase'] = 'processing'
            job.pop('error', None)
            job.pop('retry_at', None)
            persist(job)
    except InvalidRecording as error:
        job.update(phase=UPLOAD_SKIPPED, error=str(error))
        job.pop('retry_at', None)
        if job.get('delete_after_upload', True):
            try:
                delete_invalid_job_files(job, recordings_directory(cfg))
            except (OSError, RuntimeError, ValueError, YouTubeError) as cleanup_error:
                job['cleanup_error'] = str(cleanup_error)
        persist(job)
        print(f'Rekaman {job.get("id")} dilewati. {error}', flush=True)
    except ChannelUploadLimitReached as error:
        retry_at = time.time() + UPLOAD_LIMIT_WAIT
        save_json(limit_path, {'channel': cfg['channel_handle'], 'retry_at': retry_at, 'error': str(error)})
        job.update(phase=UPLOAD_LIMIT_PHASE, error=str(error), retry_at=retry_at)
        persist(job)
        print(f'{error} Rekaman yang mengantre tetap disimpan.', flush=True)
    except ChannelVerificationRequired as error:
        job.update(phase='waiting_channel_verification', error=str(error), retry_at=time.time()+60)
        persist(job)
    except (YouTubeError, OSError, ValueError, TimeoutError, subprocess.SubprocessError, RuntimeError) as error:
        job['error'] = str(error)
        job['retry_at'] = time.time() + 60
        if job.get('phase') != 'processing':
            job['phase'] = 'retry'
        persist(job)
        print(f'Upload {job.get("id")}: {error}', flush=True)


def broker_state():
    desk = importlib.machinery.SourceFileLoader('gamedesk_record_broker', str(ROOT / 'gamedesk')).load_module()
    state = desk.api(desk.load_config(), '/status')
    return state.get('agent_info', {}) if state.get('lenovo_agent') == 'online' else {}


def upload_session_path(session_id):
    if len(session_id) != 32 or any(c not in '0123456789abcdef' for c in session_id):
        raise ValueError('Invalid recording ID')
    return QUEUE / (session_id + '.json')


def pending_session_upload(job):
    if not job or job.get('hold_upload') or job.get('phase') in (
            'pending_merge', 'merged', 'merging', 'merge_failed', UPLOAD_SKIPPED):
        return False
    return (job.get('phase') != 'uploaded' or bool(job.get('error')) or
            (job.get('youtube_verified') and job.get('delete_after_upload') and
             (not job.get('local_deleted') or (job.get('raw_file') and not job.get('raw_local_deleted')))))


def note_recording(session_id, note):
    raw = str(note)
    if '\n' in raw or '\r' in raw:
        raise ValueError('Catatan tidak boleh berisi baris baru.')
    note = ' '.join(raw.split())
    if not note or len(note) > 60:
        raise ValueError('Catatan pertandingan harus 1-60 karakter.')
    path = upload_session_path(session_id)
    job = read_json(path)
    if not job:
        raise RuntimeError('Rekaman tidak ditemukan.')
    if job.get('phase') == 'merged':
        raise RuntimeError('Rekaman sudah digabung ke video lain.')
    job['note'] = note
    save_json(path, job)
    return job


def latest_note_target():
    state = read_json(STATE)
    if state.get('id'):
        return state['id']
    newest = None
    for path in QUEUE.glob('*.json'):
        job = read_json(path)
        if job.get('phase') in ('queued', 'retry', 'waiting_upload_limit', 'pending_merge'):
            try:
                created = dt.datetime.fromisoformat(job.get('created', '')).timestamp()
            except (TypeError, ValueError):
                continue
            if newest is None or created > newest[0]:
                newest = (created, job['id'])
    return newest[1] if newest else None


MERGE_BUILD_PHASES = ('merging',)
MERGE_IN_FLIGHT_PHASES = ('queued', 'uploading', 'waiting_auth', 'waiting_upload_limit',
                          'retry', 'processing', 'waiting_channel_verification')
MERGE_IN_FLIGHT_LIMIT = 3
MERGE_IN_FLIGHT_MAX = 8


def merge_inflight_limit(cfg=None):
    cfg = config() if cfg is None else cfg
    try:
        value = int(cfg.get('merge_inflight_limit', MERGE_IN_FLIGHT_LIMIT))
    except (TypeError, ValueError):
        return MERGE_IN_FLIGHT_LIMIT
    return max(1, min(MERGE_IN_FLIGHT_MAX, value))


def start_merge(merge_id):
    if live_state().get('phase') in ACTIVE_PHASES:
        return None
    LOGS.mkdir(parents=True, exist_ok=True)
    lock = (LOGS / 'merge-worker.lock').open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        return None
    args = [PYTHON, str(ROOT / 'recording.py'), '_merge', merge_id]
    try:
        with (LOGS / (merge_id + '-merge.log')).open('ab') as log:
            worker = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                      start_new_session=True, pass_fds=[lock.fileno()])
    finally:
        lock.close()
    return worker.pid


def merge_worker(merge_id):
    job = read_json(upload_session_path(merge_id))
    if not job:
        return 1
    cfg = config()
    try:
        directory = recordings_directory(cfg)
        manifest = recording_merge.build(
            job, queue=QUEUE, runner=subprocess.run,
            free_bytes=shutil.disk_usage(directory).free)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        recording_merge.fail(merge_id, queue=QUEUE, error=str(error))
        return 1
    try:
        recording_merge.delete_members(manifest, queue=QUEUE, directory=directory)
    except (OSError, RuntimeError, ValueError, YouTubeError) as error:
        print(f'Merge {merge_id}: original cleanup failed: {error}', flush=True)
    start_session_upload(merge_id)
    return 0


def merge_due(now=None, *, force=False, only_key=None, compact=True):
    now = time.time() if now is None else now
    if live_state().get('phase') in ACTIVE_PHASES:
        return []
    cfg = config()
    jobs = [read_json(path) for path in QUEUE.glob('*.json')]
    merging = sorted((job.get('part') or 1, job.get('created') or '', job['id'])
                     for job in jobs if job.get('kind') == 'merge' and job.get('phase') == 'merging'
                     and job.get('retry_at', 0) <= now)
    if merging:
        merge_id = merging[0][2]
        return [merge_id] if start_merge(merge_id) else []
    if any(job.get('kind') == 'merge' and job.get('phase') in MERGE_BUILD_PHASES for job in jobs):
        return []
    in_flight = sum(1 for job in jobs if job.get('kind') == 'merge'
                    and job.get('phase') in MERGE_IN_FLIGHT_PHASES)
    if in_flight >= merge_inflight_limit(cfg):
        return []
    directory = recordings_directory(cfg)
    planned = recording_merge.plan(
        jobs, now=now, free_bytes=shutil.disk_usage(directory).free,
        max_seconds_soft=float(cfg.get('merge_max_hours', 4)) * 3600,
        force=force, only_key=only_key, compact=compact)
    started = []
    for manifest in planned:
        target = manifest.get('promote')
        if target:
            path = upload_session_path(target)
            job = read_json(path)
            if job:
                job.update(phase='queued')
                job.pop('merged_into', None)
                save_json(path, job)
            continue
        save_json(upload_session_path(manifest['id']), manifest)
        if start_merge(manifest['id']):
            started.append(manifest['id'])
            break
    return started


def start_merge_watcher(job):
    """Spawn one detached watcher per session/day; it exits after starting the merge."""
    key = recording_merge.group_key(job)
    safe = key.replace(':', '-')
    LOGS.mkdir(parents=True, exist_ok=True)
    lock = (LOGS / f'{safe}-merge-watch.lock').open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        return None
    try:
        with (LOGS / f'{safe}-merge-watch.log').open('ab') as log:
            child = subprocess.Popen(
                [PYTHON, str(ROOT / 'recording.py'), '_merge-watch', key],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                start_new_session=True, pass_fds=[lock.fileno()])
    finally:
        lock.close()
    return child.pid


def merge_watch(key):
    """Wait until the group key is due, then merge it (or upload its single member)."""
    while True:
        if live_state().get('phase') in ACTIVE_PHASES:
            time.sleep(60)
            continue
        jobs = [read_json(path) for path in QUEUE.glob('*.json')]
        groups = {group['key']: group for group in recording_merge.group_jobs(jobs)}
        group = groups.get(key)
        if not group:
            return 0
        mine = {str(member['id']) for member in group['members']}
        degraded = any(job.get('kind') == 'merge' and job.get('phase') == 'merge_failed'
                       and any(str(entry.get('id')) in mine for entry in job.get('members') or [])
                       for job in jobs)
        if degraded:
            for member in group['members']:
                current = read_json(QUEUE / (str(member['id']) + '.json'))
                if current and pending_session_upload(current):
                    start_session_upload(current['id'])
            return 0
        busy = any(job.get('kind') == 'merge' and job.get('phase') in MERGE_BUILD_PHASES
                   for job in jobs)
        if recording_merge.due(group, time.time()) and not busy:
            started_ours = False
            for merge_id in merge_due(now=time.time()):
                manifest = read_json(upload_session_path(merge_id))
                if any(str(entry.get('id')) in mine for entry in manifest.get('members') or []):
                    started_ours = True
            if started_ours:
                jobs = [read_json(path) for path in QUEUE.glob('*.json')]
                covered = {str(entry.get('id'))
                           for job in jobs
                           if job.get('kind') == 'merge' and job.get('phase') != 'merge_failed'
                           for entry in job.get('members') or []}
                if mine <= covered:
                    return 0
                time.sleep(30)
                continue
            promoted = []
            for member in group['members']:
                current = read_json(QUEUE / (str(member['id']) + '.json'))
                if (current and current.get('phase') in ('queued', 'retry', 'waiting_upload_limit')
                        and pending_session_upload(current)):
                    promoted.append(current)
            if promoted:
                for current in promoted:
                    start_session_upload(current['id'])
                return 0
        time.sleep(30)


MERGE_ACTIVE_PHASES = ('merging', 'queued', 'uploading', 'processing', 'waiting_auth',
                       'waiting_channel_verification', 'waiting_upload_limit', 'retry')


def merge_status(now=None):
    now = time.time() if now is None else now
    cfg = config()
    directory = recordings_directory(cfg)
    usage = shutil.disk_usage(directory)
    jobs = [read_json(path) for path in QUEUE.glob('*.json')]
    limit = read_json(DIRECTORY / UPLOAD_LIMIT_FILE)
    limit_active = (limit.get('channel') == cfg.get('channel_handle')
                    and limit.get('retry_at', 0) > now)
    merges = [job for job in jobs if job.get('kind') == 'merge']
    active = []
    for job in sorted(merges, key=lambda job: job.get('created') or ''):
        phase = job.get('phase')
        if phase not in MERGE_ACTIVE_PHASES:
            continue
        size = int(job.get('size') or 0)
        uploaded = int(job.get('bytes_uploaded') or 0)
        active.append({
            'id': job.get('id'), 'title': job.get('title'), 'phase': phase, 'url': job.get('url'),
            'members': len(job.get('members') or []), 'bytes': size, 'uploaded_bytes': uploaded,
            'percent': round(100 * uploaded / size) if size else None, 'error': job.get('error')})
    groups = recording_merge.group_jobs(jobs)
    members = [member for group in groups for member in group['members']
               if member.get('phase') != 'queued']
    failed = [{'id': job.get('id'), 'title': job.get('title'), 'error': job.get('error')}
              for job in merges if job.get('phase') == 'merge_failed']
    completed = []
    for job in merges:
        if not job.get('youtube_verified'):
            continue
        members_deleted = all(
            bool((read_json(QUEUE / (str(entry.get('id')) + '.json')) or {}).get('local_deleted'))
            for entry in job.get('members') or [])
        completed.append({'id': job.get('id'), 'title': job.get('title'), 'url': job.get('url'),
                          'duration': job.get('duration'), 'members': len(job.get('members') or []),
                          'verified_at': job.get('verified_at'), 'members_deleted': members_deleted})
    completed.sort(key=lambda item: item.get('verified_at') or '')
    max_seconds = float(cfg.get('merge_max_hours', 4)) * 3600
    chunks = recording_merge.compact_groups(jobs, now=now, max_seconds=max_seconds,
                                            free_bytes=usage.free, force=True)
    packs = []
    for chunk in chunks:
        if not chunk['key'].startswith('pack:'):
            continue
        kept = [member for member in chunk['members']
                if float(member.get('duration') or 0) >= recording_merge.minimum_member_seconds(member)]
        if kept:
            packs.append(dict(chunk, members=kept))
    next_pack = None
    if packs:
        first = packs[0]
        next_pack = {'label': recording_merge.label(first), 'members': len(first['members']),
                     'duration': sum(float(member.get('duration') or 0) for member in first['members']),
                     'bytes': sum(int(member.get('size') or 0) for member in first['members'])}
    blocked = None
    if live_state().get('phase') in ACTIVE_PHASES:
        blocked = 'rekaman sedang aktif'
    elif any(job.get('kind') == 'merge' and job.get('phase') in MERGE_BUILD_PHASES for job in jobs):
        blocked = 'video lain sedang digabung'
    elif sum(1 for job in merges
             if job.get('phase') in MERGE_IN_FLIGHT_PHASES) >= merge_inflight_limit(cfg):
        blocked = 'slot in-flight penuh'
    return {
        'time': dt.datetime.fromtimestamp(now).astimezone().isoformat(timespec='seconds'),
        'channel': cfg.get('channel_handle'), 'uploads_held': bool(upload_control().get('held')),
        'merge_enabled': cfg.get('merge_enabled') is True,
        'max_hours': cfg.get('merge_max_hours', 4),
        'limit': ({'retry_at': limit.get('retry_at'), 'error': limit.get('error')} if limit_active else None),
        'disk': {'path': str(directory), 'free': usage.free, 'total': usage.total},
        'active': active,
        'pending': {'recordings': len(members),
                    'duration': sum(float(member.get('duration') or 0) for member in members),
                    'bytes': sum(int(member.get('size') or 0) for member in members)},
        'next_pack': next_pack, 'blocked': blocked, 'failed': failed, 'completed': completed}


def merge_status_text(data):
    moment = dt.datetime.fromisoformat(data['time'])
    lines = [f"Antrean merge · {moment.day:02d} {recording_merge.MONTHS[moment.month - 1]} {moment.year} "
             f"{moment:%H:%M} · {data.get('channel') or '-'}"]
    flags = [f"merge otomatis: {'aktif' if data['merge_enabled'] else 'nonaktif'}",
             f"upload: {'ditahan' if data['uploads_held'] else 'berjalan'}"]
    if data.get('limit'):
        when = dt.datetime.fromtimestamp(data['limit']['retry_at']).astimezone()
        flags.append(f"batas harian: tunggu sampai {when:%d %b %H:%M}")
    else:
        flags.append('batas harian: bebas')
    flags.append(f"disk: {data['disk']['free'] / 1024**3:.1f} GiB bebas")
    lines.append(' · '.join(flags))
    lines.append('')
    if data['active']:
        lines.append(f"Aktif ({len(data['active'])})")
        for item in data['active']:
            detail = item['phase']
            if item['phase'] == 'uploading' and item['percent'] is not None:
                detail = (f"uploading {item['uploaded_bytes'] / 1024**3:.1f}/"
                          f"{item['bytes'] / 1024**3:.1f} GiB ({item['percent']}%)")
            elif item['phase'] == 'processing':
                detail = 'processing · menunggu YouTube'
            elif item.get('error'):
                detail = f"{item['phase']} · {item['error']}"
            tail = f" · {item['url']}" if item.get('url') else ''
            lines.append(f"  {item['title']} · {detail}{tail}")
    else:
        lines.append('Aktif: tidak ada')
    lines.append('')
    pending = data['pending']
    lines.append(f"Menunggu digabung: {pending['recordings']} rekaman · "
                 f"{recording_merge.clock(pending['duration'])} · {pending['bytes'] / 1024**3:.1f} GiB")
    pack = data.get('next_pack')
    if pack:
        lines.append(f"  Pack berikutnya: {pack['label']} · {pack['members']} match · "
                     f"{recording_merge.clock(pack['duration'])} · {pack['bytes'] / 1024**3:.1f} GiB")
    if data.get('blocked'):
        lines.append(f"  Tertahan: {data['blocked']}")
    elif pack:
        lines.append('  Siap dijalankan: gamedesk record merge --all-pending')
    if data.get('failed'):
        lines.append('')
        lines.append(f"Gagal ({len(data['failed'])})")
        for item in data['failed']:
            lines.append(f"  {item['title']} · {item.get('error') or '-'}")
    if data.get('completed'):
        lines.append('')
        lines.append(f"Selesai ({len(data['completed'])})")
        for item in data['completed'][-10:]:
            lines.append(f"  {item.get('url') or '-'} · {item['title']} · "
                         f"{recording_merge.clock(item.get('duration') or 0)}")
    return '\n'.join(lines)


def _spawn_session_upload(session_id, state):
    job = read_json(upload_session_path(session_id))
    if state.get('held') or not pending_session_upload(job):
        return None
    LOGS.mkdir(parents=True, exist_ok=True)
    with (LOGS / (session_id + '-upload.log')).open('ab') as log:
        # The child inherits this lock through stdout and stderr until it exits.
        try:
            fcntl.flock(log, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        child = subprocess.Popen([PYTHON, str(ROOT / 'recording.py'), '_upload', session_id],
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
                                 env={**os.environ, 'GAMEDESK_UPLOAD_GENERATION': state.get('generation', '')})
    return child.pid


def start_session_upload(session_id):
    """Start a finite uploader for one finished recording, without an idle service."""
    state = upload_control()
    pid = _spawn_session_upload(session_id, state)
    if state.get('held'):
        return None
    job = read_json(upload_session_path(session_id))
    if pending_session_upload(job):
        # Any new upload is also a chance to resume verification workers that were
        # interrupted (for example by a reboot) after YouTube finished uploading.
        for path in QUEUE.glob('*.json'):
            other = read_json(path)
            other_id = other.get('id') or path.stem
            if (other_id == session_id or other.get('auto_upload') is not True
                    or other.get('phase') != 'processing' or other.get('youtube_verified')):
                continue
            _spawn_session_upload(other_id, state)
    return pid


UPLOAD_POLL_SECONDS = 15
UPLOAD_POLL_WINDOWS = (
    (5 * 60, UPLOAD_POLL_SECONDS),
    (30 * 60, 60),
    (2 * 3600, 5 * 60),
    (float('inf'), 15 * 60),
)


def upload_poll_interval(elapsed):
    for limit, seconds in UPLOAD_POLL_WINDOWS:
        if elapsed < limit:
            return seconds
    return UPLOAD_POLL_WINDOWS[-1][1]


def upload_session(session_id, max_wait=3600, run=None):
    """Upload/verify this session, then exit; never discover games or other jobs."""
    upload_path(upload_session_path(session_id), max_wait, run, verify_after_deadline=True)


def upload_path(path, max_wait=3600, run=None, *, verify_after_deadline=False):
    run = run or UploadRun()
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    keep_awake = None
    failures = 0
    past_deadline = False
    processing_since = None
    try:
        deadline = time.monotonic() + max_wait
        while True:
            run.check()
            job = read_json(path)
            if not pending_session_upload(job):
                return
            if job.get('phase') == 'processing' and job.get('video_id'):
                if processing_since is None:
                    processing_since = time.monotonic()
            else:
                processing_since = None
            if not past_deadline and time.monotonic() >= deadline:
                if verify_after_deadline and processing_since is not None:
                    # YouTube processing can outlast the uploader's one-hour window.
                    # Keep this same finite worker checking with backoff until verification ends.
                    past_deadline = True
                else:
                    return
            delay = max(0, job.get('retry_at', 0) - time.time())
            if delay and job.get('phase') == UPLOAD_LIMIT_PHASE:
                return
            if delay:
                limit = min(delay, 60)
                if not past_deadline:
                    limit = min(limit, max(0, deadline - time.monotonic()))
                run.wait(limit)
                continue
            try:
                with (DIRECTORY / 'upload-worker.lock').open('a') as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    current = read_json(path)
                    if not pending_session_upload(current):
                        return
                    if keep_awake is None and current.get('phase') != 'processing':
                        keep_awake = subprocess.Popen(['/usr/bin/caffeinate', '-i', '-w', str(os.getpid())])
                    upload_one(path, run)
            except BlockingIOError:
                wait_started = time.monotonic()
                run.wait(2)
                if not past_deadline:
                    deadline += time.monotonic() - wait_started
                continue
            job = read_json(path)
            print(json.dumps({k: job.get(k) for k in ('id', 'phase', 'url', 'error')}), flush=True)
            if job.get('phase') == UPLOAD_LIMIT_PHASE or not pending_session_upload(job):
                return
            if job.get('phase') == 'processing' and keep_awake:
                keep_awake.terminate()
                keep_awake.wait()
                keep_awake = None
            if job.get('phase') == 'waiting_auth' or 'invalid_grant' in str(job.get('error', '')):
                notify('Upload menunggu login YouTube. Jalankan gamedesk record youtube-auth.')
                return
            if job.get('error'):
                failures += 1
                if failures >= 3:
                    notify('Upload tertunda; file tetap disimpan. Jalankan gamedesk record upload untuk mencoba lagi.')
                    return
            if job.get('phase') == 'processing' and job.get('video_id'):
                if processing_since is None:
                    processing_since = time.monotonic()
            else:
                processing_since = None
            if not past_deadline and time.monotonic() >= deadline:
                if verify_after_deadline and processing_since is not None:
                    past_deadline = True
                else:
                    return
            wait = (upload_poll_interval(time.monotonic() - processing_since)
                    if processing_since is not None else UPLOAD_POLL_SECONDS)
            if not past_deadline:
                wait = min(wait, max(0, deadline - time.monotonic()))
            run.wait(wait)
    except UploadPaused:
        return
    finally:
        if keep_awake:
            keep_awake.terminate()
            keep_awake.wait()


def ready_uploads(*, only_ids=None, automatic=False, channel=None):
    now = time.time()
    limit = read_json(DIRECTORY / UPLOAD_LIMIT_FILE) if automatic else {}
    limit_until = limit.get('retry_at', 0) if limit.get('channel') == channel else 0
    jobs = {}
    deferred = 0
    for path in QUEUE.glob('*.json'):
        job = read_json(path)
        if not job or job.get('hold_upload') or job.get('phase') in (
                'pending_merge', 'merged', 'merging', 'merge_failed', UPLOAD_SKIPPED):
            continue
        if only_ids is not None and job.get('id') not in only_ids:
            continue
        if automatic:
            if job.get('auto_upload') is not True or not pending_session_upload(job):
                continue
        elif (job.get('phase') == 'uploaded' and job.get('local_deleted')
              and (not job.get('raw_file') or job.get('raw_local_deleted'))):
            continue
        if (job.get('retry_at', 0) > now
                or (limit_until > now and not job.get('video_id') and not job.get('youtube_verified'))):
            deferred += 1
            continue
        try:
            created = dt.datetime.fromisoformat(job.get('created', '')).timestamp()
        except (TypeError, ValueError, OverflowError, OSError):
            created = float('-inf')
        if job.get('kind') == 'merge':
            jobs[path] = (0, float(job.get('session_started_at') or 0), -created, path.name)
        else:
            jobs[path] = (1, -created, -created, path.name)
    return sorted(jobs, key=jobs.get), deferred


def sync_uploads(generation):
    run = UploadRun(generation)
    try:
        run.check()
        with (DIRECTORY / 'upload-sync.lock').open('a') as lock:
            while True:
                run.check()
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    run.wait(.5)
            paths, _ = ready_uploads(automatic=True, channel=config()['channel_handle'])
            for path in paths:
                run.check()
                upload_path(path, run=run)
    except UploadPaused:
        return


def set_upload_hold(held):
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    with (DIRECTORY / 'upload-control.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = upload_control()
        if held:
            state = {'held': True, 'generation': uuid.uuid4().hex}
            save_json(DIRECTORY / 'upload-control.json', state)
            return {'held': True}
        channel = config()['channel_handle']
        state = {'held': False, 'generation': state.get('generation', '')}
        save_json(DIRECTORY / 'upload-control.json', state)
        paths, deferred = ready_uploads(automatic=True, channel=channel)
        if paths:
            LOGS.mkdir(parents=True, exist_ok=True)
            with (LOGS / 'upload-sync.log').open('ab') as log:
                subprocess.Popen([PYTHON, str(ROOT / 'recording.py'), '_sync-uploads', state['generation']],
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        return {'held': False, 'scheduled': len(paths), 'deferred': deferred}


def queue_service(once=False, only_ids=None, release_holds=False):
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    if once and upload_control().get('held'):
        return
    upload_thread = None
    last_auto_error = 0
    last_auto_attempt = 0
    last_recovery = 0
    background_check = None
    while True:
        cfg = config()
        if not once and cfg.get('backend')=='sunshine' and (background_check is None or
                (not background_check.get('ok') and time.time()-background_check.get('checked_at',0)>30)):
            import sunshine_backend
            try:
                background_check = sunshine_backend.check_background_capture()
            except Exception as error:
                background_check = {'ok':False,'checked_at':time.time(),'error':str(error)}
                save_json(DIRECTORY/'sunshine-background-check.json',background_check)
        if cfg.get('backend') in ('sunshine', 'local') and time.time()-last_recovery>30:
            try:
                if cfg.get('backend') == 'sunshine':
                    import sunshine_backend
                    sunshine_backend.recover_recordings()
                else:
                    import local_backend
                    local_backend.recover_recordings()
            except Exception as error:
                print('Recording recovery: ' + str(error), flush=True)
            last_recovery = time.time()
        if cfg.get('calibration_armed') and not once:
            try:
                info = broker_state()
                if info.get('game_ready') and time.time() - last_auto_attempt > 60:
                    import match_calibration
                    if match_calibration.status().get('phase') not in match_calibration.ACTIVE:
                        last_auto_attempt = time.time()
                        match_calibration.start(cfg.get('calibration_minutes', 30))
                        updated = config()
                        updated['calibration_armed'] = False
                        save_json(CONFIG, updated)
            except Exception as error:
                if time.time() - last_auto_error > 60:
                    print('Match calibration: ' + str(error), flush=True)
                    last_auto_error = time.time()
        # The existing Windows agent supplies game presence, avoiding repeated SSH/PowerShell polling.
        elif cfg.get('match_auto') and not once:
            try:
                if cfg.get('backend') == 'local':
                    import local_backend
                    info = local_backend.probe()
                    ready = bool(info.get('game_running') and info.get('window')
                                 and (cfg.get('pilot_one_match') or not cfg.get('recording_suspended_reason')))
                else:
                    info = broker_state()
                    ready = (info.get('game_ready') and not cfg.get('recording_suspended_reason')
                             and (cfg.get('backend')!='sunshine' or (background_check or {}).get('ok')))
                    if cfg.get('backend') == 'sunshine':
                        import sunshine_backend
                        if ready:
                            view = sunshine_backend.ensure_viewer(info)
                            ready = view.get('phase') == 'ready'
                        else:
                            sunshine_backend.stop_viewer()
                if ready and time.time() - last_auto_attempt > 15:
                    import match_recording
                    last_auto_attempt = time.time()
                    match_recording.start_watcher()
            except Exception as error:
                if time.time() - last_auto_error > 60:
                    print('Match watcher: ' + str(error), flush=True)
                    last_auto_error = time.time()
        elif cfg.get('auto_record') and not once:
            try:
                info = broker_state()
                state = live_state()
                suppressed = read_json(DIRECTORY / 'recording-suppressed.json').get('game_pid')
                if not info.get('game_pid'):
                    (DIRECTORY / 'recording-suppressed.json').unlink(missing_ok=True)
                if (info.get('game_ready') and info.get('game_pid') != suppressed
                        and state.get('phase') not in ACTIVE_PHASES and time.time() - last_auto_attempt > 60):
                    last_auto_attempt = time.time()
                    start_recording(automatic=True)
            except Exception as error:
                if time.time() - last_auto_error > 60:
                    print('Auto record: ' + str(error), flush=True)
                    last_auto_error = time.time()
        if cfg.get('merge_enabled') is True:
            try:
                merge_due()
            except Exception as error:
                if time.time() - last_auto_error > 60:
                    print('Merge: ' + str(error), flush=True)
                    last_auto_error = time.time()
        if not upload_control().get('held') and (upload_thread is None or not upload_thread.is_alive()):
            def upload_batch():
                run = UploadRun()
                lock = (DIRECTORY / 'upload-worker.lock').open('a')
                try:
                    with lock:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        run.check()
                        if release_holds:
                            release_pilot_holds(only_ids)
                        paths, _ = ready_uploads(only_ids=only_ids)
                        if not paths:
                            return
                        keep_awake = subprocess.Popen(['/usr/bin/caffeinate', '-i', '-w', str(os.getpid())])
                        try:
                            for job_path in paths:
                                upload_one(job_path, run)
                        finally:
                            keep_awake.terminate()
                            keep_awake.wait()
                except (BlockingIOError, UploadPaused):
                    return
            if once:
                upload_batch()
            else:
                upload_thread = threading.Thread(target=upload_batch, daemon=True)
                upload_thread.start()
        if once:
            return
        time.sleep(3)


def setup():
    existing = read_json(CONFIG)
    defaults = {'ssh_host': 'lenovo', 'lan_ip': '192.168.1.13', 'width': 1600, 'height': 900, 'fps': 60,
                'video_bitrate': '8M', 'transport_codec': 'h264_nvenc', 'recordings_directory': str(Path.home() / 'Movies/GameDesk'),
                'channel_handle': '@sirfalski', 'auto_record': False, 'delete_after_upload': True,
                'recording_mode': 'match_calibration'}
    save_json(CONFIG, {**defaults, **existing})
    install_windows()
    recordings_directory(create=True)
    QUEUE.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)
    plist = Path.home() / 'Library/LaunchAgents' / (LABEL + '.plist')
    payload = {'Label': LABEL, 'ProgramArguments': [PYTHON, str(ROOT / 'recording.py'), '_service'],
               'WorkingDirectory': str(ROOT), 'RunAtLoad': True, 'KeepAlive': True, 'ThrottleInterval': 10,
               'StandardOutPath': str(LOGS / 'service.log'), 'StandardErrorPath': str(LOGS / 'service-error.log')}
    plist.write_bytes(plistlib.dumps(payload))
    domain = 'gui/' + str(os.getuid())
    subprocess.run(['/bin/launchctl', 'bootout', domain + '/' + LABEL], capture_output=True)
    subprocess.run(['/bin/launchctl', 'bootstrap', domain, str(plist)], check=True, capture_output=True)
    print('Profil rekaman 1600×900 60 FPS dan antrean upload dipasang.')
    print('Channel: @sirfalski · Unlisted · hapus lokal setelah verifikasi sukses.')


def install_windows():
    """Deploy only user-local tools. No drivers, firewall rules, or admin install."""
    if live_state().get('phase') in ACTIVE_PHASES:
        raise RuntimeError('Hentikan rekaman sebelum menjalankan setup.')
    cfg = config()
    ssh = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', cfg['ssh_host']]
    def ps(script):
        code = base64.b64encode(("$ProgressPreference='SilentlyContinue';$ErrorActionPreference='Stop';" + script).encode('utf-16le')).decode()
        return subprocess.run(ssh + ['powershell.exe -NoProfile -EncodedCommand ' + code],
                              check=True, capture_output=True, text=True, timeout=30)
    ps("New-Item -ItemType Directory -Force -Path (Join-Path $env:LOCALAPPDATA 'GameDesk\\recording')|Out-Null")
    exists = ps("Test-Path (Join-Path $env:LOCALAPPDATA 'GameDesk\\recording\\ffmpeg.exe')").stdout.strip() == 'True'
    if exists and cfg.get('transport_codec', 'h264_nvenc') == 'h264_nvenc':
        version = ps("& (Join-Path $env:LOCALAPPDATA 'GameDesk\\recording\\ffmpeg.exe') -version | Select-Object -First 1").stdout
        exists = version.startswith('ffmpeg version 8.0-')
    destination = cfg['ssh_host'] + ':AppData/Local/GameDesk/recording/'
    if not exists:
        with tempfile.TemporaryDirectory(prefix='gamedesk-ffmpeg-') as temporary:
            folder = Path(temporary)
            url = WINDOWS_FFMPEG_URL
            archive = folder / 'ffmpeg.zip'
            with urllib.request.urlopen(url, timeout=120) as response, archive.open('wb') as stream:
                shutil.copyfileobj(response, stream, 1024 * 1024)
            with archive.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != WINDOWS_FFMPEG_SHA256:
                    raise RuntimeError('Checksum FFmpeg tidak cocok; instalasi dibatalkan.')
            with zipfile.ZipFile(archive) as bundle:
                name = next(n for n in bundle.namelist() if n.endswith('/bin/ffmpeg.exe'))
                executable = folder / 'ffmpeg.exe'
                with bundle.open(name) as source, executable.open('wb') as target:
                    shutil.copyfileobj(source, target, 1024 * 1024)
            subprocess.run(['scp', '-o', 'BatchMode=yes', str(executable), destination], check=True, timeout=120)
    assets = ['record-stream.ps1', 'record-bridge.cs', 'record-capture.cs', 'loopback-audio.cs', 'install-recording.ps1', 'match-frames.cs']
    subprocess.run(['scp', '-o', 'BatchMode=yes', *[str(ROOT / 'windows' / n) for n in assets], destination],
                   check=True, timeout=60)
    remote_cfg = {key: cfg[key] for key in ('width', 'height', 'fps')}
    remote_cfg['transport_codec'] = cfg.get('transport_codec', 'h264_nvenc')
    cfg_data = base64.b64encode(json.dumps(remote_cfg).encode()).decode()
    ps("[IO.File]::WriteAllText((Join-Path $env:LOCALAPPDATA 'GameDesk\\recording\\record-config.json')," +
       "[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + cfg_data + "')));")
    subprocess.run(ssh + [r'powershell.exe -NoProfile -ExecutionPolicy Bypass -File AppData\Local\GameDesk\recording\install-recording.ps1'],
                   check=True, capture_output=True, timeout=45)


def youtube_link():
    existing = read_json(DIRECTORY / 'youtube-setup.json')
    if existing.get('expires_at', 0) > time.time():
        check = subprocess.run(['/bin/ps', '-p', str(existing.get('pid', 0)), '-o', 'command='],
                               capture_output=True, text=True)
        if 'youtube_setup.py' in check.stdout:
            return existing['url']
    host = read_json(DIRECTORY / 'config.json').get('tailscale_ip')
    if not host or ipaddress.IPv4Address(host) not in ipaddress.IPv4Network('100.64.0.0/10'):
        raise RuntimeError('Alamat Tailscale Mac diperlukan untuk halaman setup dari iPhone.')
    token = __import__('secrets').token_urlsafe(32)
    cfg = config()
    project = cfg.get('google_project', 'shariski-playground')
    LOGS.mkdir(parents=True, exist_ok=True)
    with (LOGS / 'youtube-setup.log').open('ab') as log:
        process = subprocess.Popen([PYTHON, str(ROOT / 'youtube_setup.py'), host, '48733', token, project],
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        state = read_json(DIRECTORY / 'youtube-setup.json')
        if state.get('pid') == process.pid:
            return state['url']
        if process.poll() is not None:
            raise RuntimeError('Halaman setup belum dapat dimulai. Periksa youtube-setup.log.')
        time.sleep(.1)
    raise RuntimeError('Halaman setup belum siap.')


def play_game():
    cfg = config()
    if cfg.get('backend') == 'local':
        subprocess.run(['/usr/bin/open', 'steam://run/1665460'], check=True)
        (DIRECTORY / 'recording-suppressed.json').unlink(missing_ok=True)
        print('eFootball dibuka lewat Steam di Mac.')
        return
    script = r"""+$ProgressPreference='SilentlyContinue';$ErrorActionPreference='Stop'
$n='GameDesk-Launch-eFootball-'+[guid]::NewGuid().ToString('N')
$a=New-ScheduledTaskAction -Execute 'explorer.exe' -Argument 'steam://rungameid/1665460'
$p=New-ScheduledTaskPrincipal -UserId ($env:COMPUTERNAME+'\'+$env:USERNAME) -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $n -Action $a -Principal $p|Out-Null
try { Start-ScheduledTask $n; Start-Sleep -Seconds 2 }
finally { Unregister-ScheduledTask $n -Confirm:$false }
"""
    encoded = base64.b64encode(script.encode('utf-16le')).decode()
    subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', cfg['ssh_host'],
                    'powershell.exe -NoProfile -EncodedCommand ' + encoded], check=True, capture_output=True, timeout=20)
    (DIRECTORY / 'recording-suppressed.json').unlink(missing_ok=True)
    subprocess.run([str(ROOT / 'gamedesk'), 'lenovo'], check=True)
    if cfg.get('calibration_armed'):
        print('eFootball dibuka. Observer kalibrasi dimulai saat jendela game siap.')
    elif cfg.get('match_auto'):
        print('eFootball dibuka. Rekaman dimulai saat layar kedua klub dan rank/rating terdeteksi.')
    elif cfg.get('auto_record'):
        print('eFootball dibuka. Rekaman otomatis dimulai saat jendela game siap.')
    else:
        print('eFootball dibuka. Gunakan gamedesk record start untuk merekam manual.')


def main(argv=None):
    arguments = sys.argv[1:] if argv is None else argv
    if arguments[:1] == ['calibrate']:
        import match_calibration
        return match_calibration.main(arguments[1:])
    if arguments[:1] == ['sunshine']:
        import sunshine_backend
        return sunshine_backend.main(arguments[1:])
    if arguments[:1] == ['local']:
        import local_backend
        return local_backend.main(arguments[1:])
    if arguments[:1] == ['match']:
        import match_recording
        return match_recording.main(arguments[1:])
    parser = argparse.ArgumentParser(description='Rekam eFootball di Mac dan upload Unlisted.')
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('setup', help='Konfigurasi awal direktori rekaman, channel YouTube, dan backend')
    start = commands.add_parser('start', help='Mulai rekaman manual')
    start.add_argument('--test', action='store_true', help='Rekam tanpa upload (file tetap disimpan)')
    start.add_argument('--seconds', type=int, default=0, help='Durasi rekaman dalam detik (0 = sampai di-stop manual)')
    start.add_argument('--pilot', action='store_true', help='Rekam satu match dengan upload ditahan')
    start.add_argument('--raw', action='store_true', help='Upload file rekaman asli tanpa normalisasi')
    commands.add_parser('stop', help='Hentikan rekaman yang sedang berjalan')
    commands.add_parser('end', help='Hentikan rekaman yang sedang berjalan')
    commands.add_parser('status', help='Tampilkan status rekaman, antrean upload, dan koneksi YouTube')
    commands.add_parser('open', help='Buka rekaman terakhir atau file di Finder')
    commands.add_parser('upload', help='Upload rekaman yang memenuhi syarat ke YouTube')
    merge_status_cmd = commands.add_parser('merge-status', help='Tampilkan status antrean merge dan upload')
    merge_status_cmd.add_argument('--json', action='store_true')
    merge_status_cmd.add_argument('--watch', nargs='?', type=float, const=10.0, default=None,
                                  help='Segarkan tiap N detik (default 10)')
    merge = commands.add_parser('merge', help='Gabungkan rekaman satu sesi atau tanggal menjadi satu video')
    group = merge.add_mutually_exclusive_group(required=True)
    group.add_argument('--session')
    group.add_argument('--day')
    group.add_argument('--all-pending', action='store_true')
    note = commands.add_parser('note', help='Simpan hasil pertandingan untuk chapter video gabungan')
    note.add_argument('session_id', nargs='?')
    note.add_argument('--last', action='store_true', help='Pakai rekaman terbaru')
    note.add_argument('text', nargs='?')
    upload_mode = commands.add_parser('upload-control', help='Tahan atau lanjutkan antrean upload YouTube')
    upload_mode.add_argument('operation', choices=['status', 'hold', 'resume'])
    commands.add_parser('play', help='Jalankan game eFootball lewat Steam')
    commands.add_parser('calibrate', help='Kalibrasi pemicu matchmaking tanpa merekam video')
    commands.add_parser('match', help='Aktifkan/nonaktifkan deteksi otomatis per pertandingan')
    auth = commands.add_parser('youtube-auth', help='Hubungkan akun YouTube untuk upload')
    auth.add_argument('--client', help='Path file client_secret.json kustom')
    auth.add_argument('--device', action='store_true', help='Paksa device code tanpa membuka browser (default: pilih alur dari client JSON)')
    commands.add_parser('youtube-link', help='Tampilkan URL YouTube rekaman terakhir yang terverifikasi')
    commands.add_parser('youtube-status', help='Cek status kanal YouTube (verifikasi, upload panjang)')
    internal = commands.add_parser('_record')
    internal.add_argument('session_id')
    internal.add_argument('--test', action='store_true')
    internal.add_argument('--seconds', type=int, default=0)
    internal.add_argument('--automatic', action='store_true')
    internal.add_argument('--resume-of')
    internal.add_argument('--net-session')
    internal_merge = commands.add_parser('_merge')
    internal_merge.add_argument('merge_id')
    internal_watch = commands.add_parser('_merge-watch')
    internal_watch.add_argument('key')
    pending = commands.add_parser('_upload')
    pending.add_argument('session_id')
    sync = commands.add_parser('_sync-uploads', help=argparse.SUPPRESS)
    sync.add_argument('generation')
    network = commands.add_parser('_network', help=argparse.SUPPRESS)
    network.add_argument('operation', choices=['start', 'stop'])
    network.add_argument('session_id')
    network.add_argument('--resume-of')
    network.add_argument('--session')
    commands.add_parser('_service')
    args = parser.parse_args(argv)
    try:
        if args.action == 'setup':
            setup()
        elif args.action == 'start':
            print(json.dumps(start_recording(args.test, args.seconds, pilot=args.pilot, raw=args.raw), indent=2))
        elif args.action in ('stop', 'end'):
            print(json.dumps(stop_recording(), indent=2))
        elif args.action == 'status':
            cfg = config()
            print(json.dumps({'recording': live_state(), 'youtube_authorized': Client(DIRECTORY).configured(),
                              'channel': cfg['channel_handle'], 'auto_record': cfg.get('auto_record'),
                              'auto_upload': cfg.get('auto_upload', cfg.get('backend') == 'local'),
                              'uploads_held': bool(upload_control().get('held')),
                              'recording_mode': cfg.get('recording_mode'), 'match_auto': cfg.get('match_auto', False),
                              'transport_codec': cfg.get('transport_codec'),
                              'suspended_reason': cfg.get('recording_suspended_reason'),
                              'uploads': [read_json(p) | {'upload_session': '[hidden]'} for p in sorted(QUEUE.glob('*.json'))]}, indent=2))
        elif args.action == 'open':
            jobs = [read_json(p) for p in QUEUE.glob('*.json')]
            links = sorted((j for j in jobs if j.get('youtube_verified') and not j.get('internal_validation')),
                           key=lambda j: j['created'])
            destination = links[-1]['url'] if links else live_state().get('file', config()['recordings_directory'])
            subprocess.run(['/usr/bin/open', destination], check=True)
        elif args.action == 'note':
            target = latest_note_target() if args.last else args.session_id
            if not target:
                raise ValueError('Sebutkan ID rekaman atau pakai --last.')
            if not args.text:
                raise ValueError('Tulis hasil pertandingan, misalnya "vs Budi 2-1".')
            print(json.dumps(note_recording(target, args.text), indent=2))
        elif args.action == 'merge-status':
            while True:
                data = merge_status()
                print(json.dumps(data, indent=2, ensure_ascii=False) if args.json
                      else merge_status_text(data), flush=True)
                if not args.watch:
                    break
                try:
                    time.sleep(args.watch)
                except KeyboardInterrupt:
                    break
                if not args.json and sys.stdout.isatty():
                    print('\033[2J\033[H', end='', flush=True)
        elif args.action == 'merge':
            key = ('session:' + args.session if args.session else
                   'day:' + args.day if args.day else None)
            started = merge_due(force=True, only_key=key, now=time.time())
            print(json.dumps({'started': started}, indent=2))
        elif args.action == 'upload':
            if upload_control().get('held'):
                raise RuntimeError('Upload ditahan. Jalankan gamedesk record upload-control resume.')
            queue_service(once=True, release_holds=True)
        elif args.action == 'upload-control':
            if args.operation == 'status':
                print(json.dumps({'held': bool(upload_control().get('held'))}))
            else:
                print(json.dumps(set_upload_hold(args.operation == 'hold')))
        elif args.action == 'youtube-auth':
            client = Client(DIRECTORY, config()['channel_handle'])
            if args.device:
                channel = client.authorize_device(lambda code: print(json.dumps(code), flush=True), args.client)
            else:
                channel = client.authorize(lambda url: subprocess.run(['/usr/bin/open', url], check=True), args.client)
            print(json.dumps({'authorized': True, 'channel': channel['snippet'].get('customUrl') or channel['snippet']['title'],
                              'channel_id': channel['id']}, indent=2))
            print('YouTube terhubung: ' + channel['snippet']['title'] + ' (' + channel['snippet'].get('customUrl', '') + ')')
            for path in QUEUE.glob('*.json'):
                job = read_json(path)
                if job.get('auto_upload'):
                    start_session_upload(job['id'])
        elif args.action == 'youtube-link':
            print(youtube_link())
        elif args.action == 'youtube-status':
            channel = Client(DIRECTORY, config()['channel_handle']).channel()
            status = channel.get('status', {})
            print(json.dumps({'channel': channel['snippet'].get('customUrl') or channel['snippet']['title'],
                              'channel_id': channel['id'],
                              'long_uploads': status.get('longUploadsStatus'),
                              'verified_for_over_15_minutes': status.get('longUploadsStatus') == 'allowed'}, indent=2))
        elif args.action == '_record':
            record_worker(args.session_id, args.test, args.seconds, args.automatic, args.resume_of,
                          args.net_session)
        elif args.action == '_merge':
            return merge_worker(args.merge_id)
        elif args.action == '_merge-watch':
            return merge_watch(args.key)
        elif args.action == '_upload':
            upload_session(args.session_id, run=UploadRun(os.environ.get('GAMEDESK_UPLOAD_GENERATION')))
        elif args.action == '_sync-uploads':
            sync_uploads(args.generation)
        elif args.action == '_network':
            identifier = args.session_id
            if len(identifier) != 32 or any(c not in '0123456789abcdef' for c in identifier):
                raise ValueError('Invalid recording session ID')
            if args.operation == 'start':
                if config().get('backend') != 'local':
                    raise RuntimeError('Automatic network recording requires the local capture backend.')
                options = {'resume_of': args.resume_of} if args.resume_of else {}
                if args.session:
                    options['net_session'] = args.session
                state = start_recording(automatic=True, session_id=identifier, **options)
            else:
                state = stop_recording(manual=False, expected_id=identifier)
            print(json.dumps({k: state.get(k) for k in ('id', 'phase', 'error')}))
        elif args.action == '_service':
            queue_service()
        elif args.action == 'play':
            play_game()
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as error:
        print('gamedesk record: ' + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
