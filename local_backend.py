"""Record the local macOS eFootball window with ScreenCaptureKit."""
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid

import capture_app
import recording
from youtube_upload import save_json

PROBE = recording.DIRECTORY / 'local-doctor.json'
SESSIONS = recording.DIRECTORY / 'local-sessions'
START_LOCK = recording.DIRECTORY / 'local-start.lock'
STOP_FINALIZE_TIMEOUT = 20


def selector_args(cfg):
    args = []
    if cfg.get('game_window_bundle'):
        args += ['--window-bundle', cfg['game_window_bundle']]
    if cfg.get('game_window_owner'):
        args += ['--window-owner', cfg['game_window_owner']]
    if cfg.get('game_window_title'):
        args += ['--window-title', cfg['game_window_title']]
    return args


def _run_capture(args, timeout=20):
    result = subprocess.run(capture_app.capture_command(args), capture_output=True, text=True, timeout=timeout)
    events = []
    for line in result.stdout.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    event = events[-1] if events else {}
    if result.returncode or event.get('error'):
        raise RuntimeError(event.get('error') or result.stderr[-300:] or 'Capture helper gagal.')
    return event


def probe(seconds=3):
    cfg = recording.config()
    capture_app.ensure_capture_app()
    try:
        event = _run_capture(['--probe', *selector_args(cfg), '--seconds', str(seconds)], timeout=seconds + 20)
    except Exception as error:
        info = {'ok': False, 'error': str(error), 'checked_at': time.time()}
        save_json(PROBE, info)
        return info
    window = {key: event.get(key) for key in ('id', 'owner', 'bundle', 'title', 'pid', 'width', 'height')}
    info = {'ok': bool(event.get('frames') and event.get('audio_buffers') and event.get('mean')
                       and event.get('width', 0) >= 640 and event.get('height', 0) >= 360),
            'game_running': bool(event.get('pid')), 'game_pid': event.get('pid'),
            'window': window, 'frames': event.get('frames', 0),
            'audio_buffers': event.get('audio_buffers', 0), 'audio_bytes': event.get('audio_bytes', 0),
            'mean': event.get('mean', 0), 'checked_at': time.time()}
    save_json(PROBE, info)
    return info


def doctor_fresh(max_age=600):
    info = recording.read_json(PROBE)
    return bool(info.get('ok') and time.time() - info.get('checked_at', 0) < max_age)


def observer_command(game_pid):
    cfg = recording.config()
    return capture_app.capture_command(['--observe', str(game_pid), *selector_args(cfg)])


def apply_recording_event(state, event):
    if event.get('capture_pid'):
        state['capture_pid'] = event['capture_pid']
    if event.get('pacing') in ('display', 'capped'):
        state['capture_pacing'] = event['pacing']
        state['display_refresh_rates'] = event.get('display_refresh_rates', [])
        state['capture_interval_seconds'] = event.get('capture_interval_seconds')
    if isinstance(event.get('started_at'), (int, float)) and event['started_at'] > 0:
        state['recording_started_at'] = float(event['started_at'])
    state.update(phase='recording', capture_started=True)


def record_worker(session, test=False, seconds=0, automatic=False, resume_of=None, net_session=None):
    os.umask(0o077)
    cfg = recording.config()
    width = int(cfg.get('capture_width', 1920))
    height = int(cfg.get('capture_height', 1080))
    fps = int(cfg.get('capture_fps', 60))
    if not 1 <= fps <= 60:
        raise ValueError('capture_fps must be from 1 to 60')
    queue_depth = int(cfg.get('capture_queue_depth', 5))
    if not 3 <= queue_depth <= 8:
        raise ValueError('capture_queue_depth must be from 3 to 8')
    pacing = cfg.get('capture_pacing', 'display')
    if pacing not in ('display', 'capped'):
        raise ValueError('capture_pacing must be display or capped')
    SESSIONS.mkdir(parents=True, exist_ok=True)
    lock = (recording.DIRECTORY / 'recording.lock').open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise RuntimeError('Rekaman lain sedang berjalan.')
    stop = threading.Event()
    for sig in (signal.SIGUSR1, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    now = dt.datetime.now().astimezone()
    directory = recording.recordings_directory(cfg, create=True)
    storage_device = directory.stat().st_dev
    stem = ('test-' if test else 'efootball-') + now.strftime('%Y%m%d-%H%M%S') + '-' + session[:8]
    raw, final = directory / (stem + '.capture.mp4'), directory / (stem + '.mp4')
    stop_file = SESSIONS / (session + '.stop')
    state = {'id': session, 'pid': os.getpid(), 'phase': 'starting', 'backend': 'local',
             'started': now.isoformat(), 'file': str(raw), 'raw_file': str(raw),
             'final_file': str(final), 'test': test, 'automatic': automatic,
             'resume_of': resume_of, 'net_session': net_session, 'stop_file': str(stop_file),
             'width': width, 'height': height, 'fps_target': fps, 'queue_depth': queue_depth,
             'capture_pacing': pacing, 'capture_pacing_requested': pacing}
    def persist():
        save_json(SESSIONS / (session + '.json'), state)
        save_json(recording.STATE, state)
    persist()
    child = None
    try:
        info = probe()
        if not info.get('game_running') or not info.get('window'):
            raise RuntimeError('Jendela eFootball tidak ditemukan.')
        state.update(game_pid=info['game_pid'], window_id=info['window'].get('id'))
        limit = seconds or min(2700, int(cfg.get('max_match_minutes', 45)) * 60)
        if not 1 <= limit <= 2700:
            raise ValueError('Recording duration must be 1-2700 seconds')
        env = dict(os.environ, GAMEDESK_PARENT_PID=str(os.getpid()))
        args = ['--record', str(raw), str(limit), str(stop_file), *selector_args(cfg),
                '--width', str(width), '--height', str(height), '--fps', str(fps),
                '--queue-depth', str(queue_depth), '--pacing', pacing]
        with (recording.LOGS / (session + '-local-capture.log')).open('wb') as log:
            child = subprocess.Popen(capture_app.capture_command(args), stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=log, env=env)
            state['capture_pid'] = child.pid
            persist()
            events = []
            def collect():
                for line in child.stdout:
                    try:
                        events.append(json.loads(line))
                    except ValueError:
                        continue
            reader = threading.Thread(target=collect, daemon=True)
            reader.start()
            start = time.monotonic()
            stopping_since = None
            finalize_timed_out = False
            last_storage_check = 0
            while child.poll() is None:
                for event in list(events):
                    if event.get('phase') == 'recording' and state['phase'] == 'starting':
                        apply_recording_event(state, event)
                        persist()
                        if not test:
                            recording.notify('Rekam pertandingan dimulai di Mac.')
                    if event.get('reason') == 'window_closed':
                        state['stop_reason'] = 'window_closed'
                if stop.is_set() and state['phase'] != 'stopping':
                    state.update(phase='stopping', stop_reason=state.get('stop_reason') or 'stop_requested')
                    persist()
                    stop_file.touch()
                if state['phase'] == 'stopping':
                    if stopping_since is None:
                        stopping_since = time.monotonic()
                    elif not finalize_timed_out and time.monotonic() - stopping_since >= STOP_FINALIZE_TIMEOUT:
                        finalize_timed_out = True
                        state['capture_error'] = (
                            f'Capture helper did not finalize within {STOP_FINALIZE_TIMEOUT:g} seconds.')
                        persist()
                        capture_pid = state.get('capture_pid')
                        signature = str(capture_app.CAPTURE_BIN) + ' --record ' + str(raw)
                        if capture_app.own_process(capture_pid, signature):
                            try:
                                os.kill(capture_pid, signal.SIGTERM)
                            except ProcessLookupError:
                                pass
                        try:
                            child.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            capture_app.close_process(child)
                if state['phase'] == 'starting' and time.monotonic() - start > 18:
                    stop_file.touch()
                    raise RuntimeError('Perekam Mac belum menghasilkan frame.')
                if time.monotonic() - last_storage_check > 5:
                    try:
                        recording.recordings_directory(cfg, verify_volume=False)
                        if directory.stat().st_dev != storage_device:
                            raise RuntimeError('The recording drive changed during capture.')
                    except (OSError, RuntimeError, ValueError) as error:
                        state.update(stop_reason='storage_unavailable', storage_error=str(error))
                        stop.set()
                        last_storage_check = time.monotonic()
                        continue
                    reserve = max(1024**3, (time.monotonic() - start) * 2_000_000 + 512 * 1024**2)
                    if shutil.disk_usage(directory).free < reserve:
                        state['stop_reason'] = 'low_storage'
                        stop.set()
                    last_storage_check = time.monotonic()
                for event in list(events):
                    if event.get('reason') == 'window_closed':
                        state['stop_reason'] = 'window_closed'
                stop.wait(.2) if not stop.is_set() else time.sleep(.1)
            reader.join(timeout=3)
            if not reader.is_alive():
                child.stdout.close()
            state['capture_started'] = bool(state.get('capture_started') or any(
                event.get('phase') == 'recording' for event in events))
            if child.returncode:
                error_event = next((e for e in events if e.get('error')), {})
                error = state.get('capture_error') or error_event.get('error')
                state['capture_error'] = error or f'Capture process exited with code {child.returncode}'
                state['capture_error_domain'] = error_event.get('error_domain')
                state['capture_error_code'] = error_event.get('error_code')
                state['stop_reason'] = state.get('stop_reason') or (
                    'stop_requested' if stop.is_set() else error_event.get('reason') or 'capture_error')
                try:
                    recording.inspect_video(raw)
                except Exception:
                    raise RuntimeError(error or 'Perekam Mac gagal; file dipertahankan.')
                print('Perekam Mac keluar dengan error, tetapi file valid; lanjut antre upload: '
                      + (error or str(child.returncode)), flush=True)
            else:
                reason = next((e.get('reason') for e in reversed(events) if e.get('phase') == 'finished'), None)
                state['stop_reason'] = state.get('stop_reason') or reason or ('stop_requested' if stop.is_set() else 'capture_ended')
        metadata = recording.inspect_video(raw)
        video = next(stream for stream in metadata['streams'] if stream['codec_type'] == 'video')
        if not test:
            try:
                recording.validated_upload_duration(
                    raw, minimum=recording.MIN_MATCH_DURATION if net_session else recording.MIN_UPLOAD_DURATION)
            except recording.InvalidRecording as error:
                state.update(phase='skipped_invalid',
                             finished=dt.datetime.now().astimezone().isoformat(),
                             duration=float(metadata['format']['duration']),
                             frame_count=int(video.get('nb_frames', 0) or 0),
                             error=str(error))
                if cfg.get('delete_after_upload', True):
                    try:
                        recording.discard_invalid_capture(raw, directory)
                        state['local_deleted'] = True
                    except (OSError, RuntimeError, ValueError) as cleanup_error:
                        state['cleanup_error'] = str(cleanup_error)
                persist()
                print(f'Rekaman {session} diabaikan: {error}', flush=True)
                return
        if int(video.get('nb_frames', 0)) < 2:
            raise RuntimeError('Cuplikan tidak memiliki cukup frame; upload ditahan.')
        state.update(phase='local_test' if test else 'queued',
                     finished=dt.datetime.now().astimezone().isoformat(),
                     duration=float(metadata['format']['duration']),
                     frame_count=int(video['nb_frames']))
        if not test:
            import sunshine_backend
            job = sunshine_backend.raw_job(state)
            job.update(backend='local', delete_after_upload=cfg.get('delete_after_upload', True),
                       pilot=bool(cfg.get('pilot_hold_upload')), auto_upload=cfg.get('auto_upload', True))
            if cfg.get('upload_raw'):
                job.update(file=job['raw_file'], size=job['raw_size'], sha256=job['raw_sha256'],
                           normalize_pending=False)
            if cfg.get('pilot_completed_at'):
                job['pilot_completed_at'] = cfg['pilot_completed_at']
            if cfg.get('pilot_hold_upload'):
                job['hold_upload'] = True
            if cfg.get('merge_enabled') is True:
                job['phase'] = 'pending_merge'
            import clip_export
            try:
                job['clip_export'] = clip_export.export_clips_for_job(job, cfg=cfg)
            except Exception as error:
                job['clip_export'] = {'status': 'error', 'clips': [], 'errors': [str(error)]}
            save_json(recording.QUEUE / (session + '.json'), job)
            if job.get('phase') == 'pending_merge':
                try:
                    recording.start_merge_watcher(job)
                except OSError as error:
                    print('Merge watcher belum dimulai; jalankan gamedesk record merge: ' + str(error), flush=True)
            if cfg.get('pilot_one_match'):
                updated = recording.config()
                updated['pilot_one_match'] = False
                save_json(recording.CONFIG, updated)
        persist()
        if (not test and cfg.get('auto_upload', True) and not job.get('hold_upload')
                and job.get('phase') != 'pending_merge'):
            try:
                recording.start_session_upload(session)
            except OSError as error:
                # The video is valid and queued even if starting its uploader fails.
                print('Upload belum dimulai; jalankan gamedesk record upload: ' + str(error), flush=True)
    except Exception as error:
        state.update(phase='error', error=state.get('storage_error') or str(error),
                     stop_reason=state.get('stop_reason') or ('stop_requested' if stop.is_set() else 'capture_error'))
        persist()
        raise
    finally:
        stop_file.touch()
        if child and child.poll() is None:
            try:
                child.wait(timeout=20)
            except subprocess.TimeoutExpired:
                capture_app.close_process(child)
        lock.close()


def recover_recordings():
    for path in SESSIONS.glob('*.json'):
        state = recording.read_json(path)
        if state.get('phase') not in recording.ACTIVE_PHASES:
            continue
        if capture_app.own_process(state.get('pid'), '_record ' + state.get('id', '')):
            continue
        if capture_app.own_process(state.get('capture_pid'), str(capture_app.CAPTURE_BIN) + ' --record ' + str(state.get('raw_file'))):
            Path(state['stop_file']).touch()
            continue
        try:
            recording.inspect_video(Path(state['raw_file']))
            job_path = recording.QUEUE / (state['id'] + '.json')
            if not state.get('test') and not job_path.exists():
                import sunshine_backend
                job = sunshine_backend.raw_job(state)
                cfg = recording.config()
                job.update(backend='local', delete_after_upload=cfg.get('delete_after_upload', True),
                           pilot=bool(cfg.get('pilot_hold_upload')))
                if cfg.get('upload_raw'):
                    job.update(file=job['raw_file'], size=job['raw_size'], sha256=job['raw_sha256'],
                               normalize_pending=False)
                if cfg.get('pilot_completed_at'):
                    job['pilot_completed_at'] = cfg['pilot_completed_at']
                if cfg.get('pilot_hold_upload'):
                    job['hold_upload'] = True
                if cfg.get('merge_enabled') is True:
                    job['phase'] = 'pending_merge'
                import clip_export
                try:
                    job['clip_export'] = clip_export.export_clips_for_job(job, cfg=cfg)
                except Exception as error:
                    job['clip_export'] = {'status': 'error', 'clips': [], 'errors': [str(error)]}
                save_json(job_path, job)
                if job.get('phase') == 'pending_merge':
                    try:
                        recording.start_merge_watcher(job)
                    except OSError:
                        pass
            state['phase'] = 'recovered_local_test' if state.get('test') else 'recovered_queued'
        except Exception as error:
            state.update(phase='interrupted_unreadable', error=str(error))
        save_json(path, state)


def pilot_ready():
    for path in recording.QUEUE.glob('*.json'):
        job = recording.read_json(path)
        if job.get('pilot') and job.get('youtube_verified'):
            return job
    return None


def approve():
    job = pilot_ready()
    if not job:
        raise RuntimeError('Belum ada video pilot yang terverifikasi di YouTube.')
    cfg = recording.config()
    cfg.pop('recording_suspended_reason', None)
    cfg.update(match_auto=True, pilot_one_match=False, pilot_hold_upload=False)
    save_json(recording.CONFIG, cfg)
    return {'approved': True, 'video_id': job.get('video_id'), 'url': job.get('url')}


def status():
    cfg = recording.config()
    return {'backend': cfg.get('backend'), 'doctor': recording.read_json(PROBE),
            'suspended_reason': cfg.get('recording_suspended_reason'),
            'pilot_hold_upload': cfg.get('pilot_hold_upload', False),
            'pilot': pilot_ready() is not None}


def main(argv):
    if not argv or argv[0] not in ('status', 'doctor', 'approve'):
        print('Use: local status|doctor|approve', file=sys.stderr)
        return 2
    try:
        if argv[0] == 'status':
            print(json.dumps(status(), indent=2))
        elif argv[0] == 'doctor':
            print(json.dumps(probe(), indent=2))
        else:
            print(json.dumps(approve(), indent=2))
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
