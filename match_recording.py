"""Lightweight UI observations on Windows; match decisions and recording on Mac."""
import argparse
import base64
import datetime as dt
import fcntl
import json
import math
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import threading
import time
import uuid

import recording
from youtube_upload import save_json

STATE = recording.DIRECTORY / 'match-watch.json'
PATTERNS = recording.ROOT / 'match_patterns.json'


class Classifier:
    def __init__(self, path=PATTERNS):
        data = json.loads(Path(path).read_text())
        self.width, self.height = data['width'], data['height']
        self.patterns = []
        for pattern in data['patterns']:
            patches = []
            for patch in pattern['patches']:
                left, top, right, bottom = patch['rect']
                indices = [y*self.width+x for y in range(top, bottom) for x in range(left, right)]
                values = base64.b64decode(patch['gray'], validate=True)
                if len(values) != len(indices) or not values:
                    raise ValueError('Invalid match template')
                mean = sum(values)/len(values)
                centered = [x-mean for x in values]
                patches.append((indices, values, centered, sum(x*x for x in centered)))
            self.patterns.append((pattern, patches))

    def classify(self, pixels):
        if len(pixels) != self.width*self.height:
            raise ValueError('Invalid match frame dimensions')
        for pattern, patches in self.patterns:
            matched = True
            for indices, reference, centered, variance in patches:
                values = [pixels[i] for i in indices]
                mean = sum(values)/len(values)
                energy = sum((x-mean)**2 for x in values)
                correlation = sum((x-mean)*r for x, r in zip(values, centered))/math.sqrt(energy*variance) if energy*variance else 0
                error = sum(abs(a-b) for a, b in zip(values, reference))/len(values)
                if correlation < pattern['min_correlation'] or error > pattern['max_error']:
                    matched = False
                    break
            if matched:
                return pattern['name']
        return 'other'


class MatchState:
    def __init__(self, tail_seconds=6, max_seconds=2700):
        self.tail_seconds = tail_seconds
        self.max_seconds = max_seconds
        self.active = False
        self.started = None
        self.stop_at = None
        self.end_reason = None
        self.last_intro = None
        self.menu_since = None

    def observe(self, stage, now):
        if stage == 'opponent_intro':
            if not self.active and (self.last_intro is None or now-self.last_intro > 15):
                self.active, self.started = True, now
                self.stop_at = self.end_reason = self.menu_since = None
                self.last_intro = now
                return 'start', 'opponent_intro'
            self.last_intro = now
        if not self.active:
            return None
        if stage == 'post_match' and self.stop_at is None:
            self.stop_at, self.end_reason = now+self.tail_seconds, 'full_time'
        if stage in ('home_menu', 'league_menu'):
            if self.menu_since is None:
                self.menu_since = now
            if now-self.menu_since >= 1:
                self.stop_at, self.end_reason = now, 'returned_to_menu'
        else:
            self.menu_since = None
        if now-self.started >= self.max_seconds:
            self.stop_at, self.end_reason = now, 'duration_limit'
        if self.stop_at is not None and now >= self.stop_at:
            self.active = False
            return 'stop', self.end_reason
        return None


def resumable_match(previous, info, now, max_seconds):
    """Resume only a previously owned match in the same live game process."""
    started = previous.get('match_started_at')
    if (previous.get('last_action') != 'start' or not previous.get('recording_id')
            or not isinstance(started, (int, float)) or not info.get('game_foreground') or not info.get('game_ready')
            or not isinstance(info.get('game_pid'), int) or info['game_pid'] <= 0
            or previous.get('game_pid') != info.get('game_pid')):
        return None
    age = now-started
    return max(1, int(max_seconds-age)) if 0 <= age < max_seconds else None


def status():
    state = recording.read_json(STATE)
    if state.get('phase') in ('starting', 'watching', 'recording'):
        result = subprocess.run(['/bin/ps', '-p', str(state.get('pid', 0)), '-o', 'command='],
                                capture_output=True, text=True)
        if 'match_recording.py worker ' + str(state.get('id')) not in result.stdout:
            state.update(phase='interrupted')
    return state


def start_watcher():
    if status().get('phase') in ('starting', 'watching', 'recording'):
        return
    session = uuid.uuid4().hex
    recording.LOGS.mkdir(parents=True, exist_ok=True)
    with (recording.LOGS / ('match-' + session + '.log')).open('ab') as log:
        process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), 'worker', session],
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    save_json(STATE, {'id': session, 'pid': process.pid, 'phase': 'starting'})


def ssh_command(session):
    args = recording.remote_command('Stop', session)
    args[-1] = r'AppData\Local\GameDesk\recording\record-bridge.exe watch ' + session
    return args


def worker(session):
    lock = (recording.DIRECTORY / 'match-watch.lock').open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGUSR1):
        signal.signal(sig, lambda *_: stop.set())
    context_path = recording.DIRECTORY/'match-context.json'
    previous = recording.read_json(context_path)
    state = {'id': session, 'pid': os.getpid(), 'phase': 'starting', 'matches_started': 0,
             'started': dt.datetime.now().astimezone().isoformat()}
    save_json(STATE, state)
    classifier = Classifier()
    cfg = recording.config()
    detector = MatchState(max_seconds=cfg.get('max_match_minutes', 45)*60)
    frames = queue.Queue(maxsize=128)
    source = awake = None
    owned_recording = None
    checked_resume = False
    last_saved = 0
    try:
        awake = subprocess.Popen(['/usr/bin/caffeinate', '-i', '-w', str(os.getpid())])
        if cfg.get('backend') == 'local':
            import local_backend
            info = local_backend.probe()
            if not info.get('game_running') or not info.get('window'):
                raise RuntimeError('Jendela eFootball tidak ditemukan.')
            command = local_backend.observer_command(info['game_pid'])
            state['observation_source'] = 'mac_local'
        elif cfg.get('backend') == 'sunshine':
            import sunshine_backend
            command = sunshine_backend.observer_command()
            state['observation_source'] = 'mac_moonlight'
        else:
            command = ssh_command(session)
            state['observation_source'] = 'windows_screenshots'
        source = subprocess.Popen(command, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
        def read_frames():
            try:
                for line in source.stdout:
                    if len(line) > 100000:
                        raise ValueError('Oversized UI observation')
                    frames.put(json.loads(line))
            except Exception as error:
                frames.put({'error': str(error)})
            finally:
                frames.put(None)
        threading.Thread(target=read_frames, daemon=True).start()
        last_frame = time.monotonic()
        state['phase'] = 'watching'
        save_json(STATE, state)
        while not stop.is_set():
            now = time.monotonic()
            try:
                frame = frames.get(timeout=.5)
            except queue.Empty:
                if now-last_frame > 15:
                    raise RuntimeError('Tidak ada observasi UI selama 15 detik.')
                frame = {}
            if frame is None:
                if source.wait(timeout=15):
                    raise RuntimeError('Pengamat UI terputus; lihat log match.')
                break
            if frame.get('error'):
                raise RuntimeError(frame['error'])
            stage = 'other'
            if frame:
                last_frame = now
                state['game_pid'] = frame.get('game_pid')
                info = recording.broker_state() if cfg.get('backend') == 'sunshine' else {}
                if cfg.get('backend') == 'sunshine' and not info.get('game_foreground'):
                    frame = dict(frame, gray=None)
                state['foreground'] = bool(frame.get('gray'))
                state['observations'] = state.get('observations', 0)+1
                if frame.get('gray'):
                    # Reject stale backlog after recorder startup instead of acting on old menu frames.
                    if abs(time.time()*1000-frame['timestamp_ms']) < 5000:
                        stage = classifier.classify(base64.b64decode(frame['gray'], validate=True))
                        state['last_ui_frame'] = frame['timestamp_ms']
                state['stage'] = stage
                if cfg.get('backend') == 'sunshine' and frame.get('gray') and not checked_resume:
                    checked_resume = True
                    remaining = resumable_match(previous, info, time.time(), detector.max_seconds)
                    suppressed = recording.read_json(recording.DIRECTORY/'recording-suppressed.json').get('game_pid')
                    if remaining and suppressed != info.get('game_pid'):
                        current = recording.live_state()
                        if current.get('phase') in recording.ACTIVE_PHASES:
                            if current.get('id') == previous.get('recording_id'):
                                owned_recording = current['id']
                        elif stage not in ('post_match', 'home_menu', 'league_menu'):
                            current = recording.start_recording(automatic=True, seconds=remaining,
                                                                resume_of=previous['recording_id'])
                            owned_recording = current['id']
                        if owned_recording:
                            detector.active = True
                            detector.started = now-(time.time()-previous['match_started_at'])
                            state.update(phase='recording', recording_id=owned_recording, last_action='start',
                                         reason='resumed_after_interruption', match_started_at=previous['match_started_at'])
                            save_json(context_path, state)
            action = detector.observe(stage, now)
            if action:
                print(dt.datetime.now().astimezone().isoformat(), *action, flush=True)
                state.update(last_action=action[0], reason=action[1])
                if action[0] == 'start':
                    current = recording.live_state()
                    if current.get('phase') in recording.ACTIVE_PHASES:
                        state['error'] = 'Rekaman lain sedang aktif; tidak mengambil alih rekaman manual.'
                    else:
                        try:
                            current = recording.start_recording(automatic=True)
                            owned_recording = current['id']
                            state.update(phase='recording', recording_id=owned_recording,
                                         match_started_at=time.time(),
                                         matches_started=state['matches_started']+1)
                            (recording.DIRECTORY/'recording-suppressed.json').unlink(missing_ok=True)
                            save_json(context_path, state)
                            state.pop('error', None)
                        except Exception as error:
                            state['error'] = str(error)
                elif owned_recording:
                    save_json(context_path, state)
                    if recording.live_state().get('id') == owned_recording:
                        recording.stop_recording(wait=False, manual=False)
                    owned_recording = None
                    state['phase'] = 'watching'
                    if cfg.get('pilot_one_match'):
                        updated = recording.config()
                        updated.update(match_auto=False, pilot_one_match=False, pilot_completed_at=time.time())
                        save_json(recording.CONFIG, updated)
                        state['pilot_completed'] = True
                        stop.set()
                        if cfg.get('backend') == 'sunshine':
                            import sunshine_backend
                            sunshine_backend.stop_viewer()
                        recording.mark_pilot_completed(owned_recording)
            if now-last_saved >= 1 or action:
                state['updated'] = dt.datetime.now().astimezone().isoformat()
                save_json(STATE, state)
                last_saved = now
        state['phase'] = 'stopped'
    except Exception as error:
        state.update(phase='error', error=str(error))
        raise
    finally:
        if owned_recording and recording.live_state().get('id') == owned_recording:
            try:
                recording.stop_recording(wait=False, manual=False)
            except (OSError, RuntimeError) as error:
                state['stop_error'] = str(error)
        if source and source.poll() is None:
            try:
                if cfg.get('backend') in ('sunshine', 'local'):
                    source.terminate()
                else:
                    subprocess.run(recording.remote_command('Stop', session), capture_output=True, timeout=12)
                source.wait(timeout=5)
            except (OSError, subprocess.SubprocessError):
                source.kill()
                source.wait()
        if awake:
            awake.terminate()
            awake.wait()
        save_json(STATE, state)
        lock.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description='Pemicu rekaman per pertandingan eFootball.')
    sub = parser.add_subparsers(dest='action', required=True)
    sub.add_parser('status')
    enable = sub.add_parser('enable')
    enable.add_argument('--pilot', action='store_true', help='Berhenti otomatis setelah satu pertandingan uji')
    sub.add_parser('disable')
    internal = sub.add_parser('worker')
    internal.add_argument('session')
    args = parser.parse_args(argv)
    if args.action == 'worker':
        worker(args.session)
    elif args.action == 'status':
        cfg = recording.config()
        print(json.dumps({'enabled': cfg.get('match_auto', False),
                          'suspended_reason': cfg.get('recording_suspended_reason'),
                          'watcher': status()}, indent=2))
    else:
        cfg = recording.config()
        pilot = args.action == 'enable' and getattr(args, 'pilot', False)
        if args.action == 'enable' and cfg.get('recording_suspended_reason'):
            allowed = False
            if pilot and cfg.get('backend') == 'local':
                import local_backend
                allowed = local_backend.doctor_fresh()
            if not allowed:
                print('Pemicu belum diaktifkan: ' + cfg['recording_suspended_reason'], file=sys.stderr)
                return 1
        cfg.update(auto_record=False, calibration_armed=False, match_auto=args.action == 'enable', recording_mode='per_match',
                   pilot_one_match=pilot)
        if pilot:
            cfg['pilot_hold_upload'] = True
        save_json(recording.CONFIG, cfg)
        if args.action == 'disable':
            current = status()
            if current.get('phase') in ('starting', 'watching', 'recording'):
                os.kill(current['pid'], signal.SIGUSR1)
            if cfg.get('backend') == 'sunshine':
                import sunshine_backend
                sunshine_backend.stop_viewer()
        print('Pemicu per match ' + ('aktif.' if cfg['match_auto'] else 'dinonaktifkan.'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
