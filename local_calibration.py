"""Collect 320x180 game frames from the local Mac window for template calibration."""
import argparse
import base64
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import signal
import struct
import subprocess
import sys
import threading
import time
import uuid
import zlib

import capture_app
import local_backend
import recording
from youtube_upload import save_json

STATE = recording.DIRECTORY / 'local-calibration.json'
DATA = Path.home() / 'Library/Application Support/GameDesk/calibration-local'
ACTIVE = ('starting', 'collecting')


def write_png(path, width, height, gray):
    raw = b''.join(b'\x00' + gray[y*width:(y+1)*width] for y in range(height))
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 0, 0, 0, 0)) +
           chunk(b'IDAT', zlib.compress(raw, 6)) + chunk(b'IEND', b''))
    path.write_bytes(png)


def status():
    state = recording.read_json(STATE)
    if state.get('phase') in ACTIVE:
        result = subprocess.run(['/bin/ps', '-p', str(state.get('pid', 0)), '-o', 'command='],
                                capture_output=True, text=True)
        if 'local_calibration.py worker ' + str(state.get('id')) not in result.stdout:
            state['phase'] = 'interrupted'
    return state


def start(minutes=30):
    if status().get('phase') in ACTIVE:
        return status()
    if recording.live_state().get('phase') in recording.ACTIVE_PHASES:
        raise RuntimeError('Hentikan rekaman video sebelum kalibrasi.')
    info = local_backend.probe()
    if not info.get('game_running') or not info.get('window'):
        raise RuntimeError('Jendela eFootball tidak ditemukan.')
    minutes = max(1, min(40, int(minutes)))
    session = dt.datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:8]
    directory = DATA / session
    (directory / 'frames').mkdir(parents=True, exist_ok=True)
    recording.LOGS.mkdir(parents=True, exist_ok=True)
    with (recording.LOGS / ('local-calibration-' + session + '.log')).open('ab') as log:
        process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), 'worker',
                                    session, str(info['game_pid']), str(minutes)],
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    state = {'id': session, 'pid': process.pid, 'phase': 'collecting',
             'started': dt.datetime.now().astimezone().isoformat(), 'minutes': minutes,
             'directory': str(directory), 'game_pid': info['game_pid'],
             'window': info.get('window'), 'frames': 0}
    save_json(STATE, state)
    return state


def stop():
    state = status()
    if state.get('phase') in ACTIVE:
        Path(state['directory'], 'stop').touch()
        state['phase'] = 'stopping'
        save_json(STATE, state)
    return state


def worker(session, game_pid, minutes):
    lock = (recording.DIRECTORY / 'local-calibration.lock').open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGUSR1):
        signal.signal(sig, lambda *_: stop.set())
    state = recording.read_json(STATE)
    directory = Path(state.get('directory') or DATA / session)
    frames_dir = directory / 'frames'
    frames_dir.mkdir(parents=True, exist_ok=True)
    stop_file = directory / 'stop'
    cfg = recording.config()
    command = capture_app.capture_command(['--observe', str(game_pid), *local_backend.selector_args(cfg)])
    source = subprocess.Popen(command, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
    index = 0
    started = time.monotonic()
    awake = subprocess.Popen(['/usr/bin/caffeinate', '-i', '-w', str(os.getpid())])
    try:
        state['phase'] = 'collecting'
        save_json(STATE, state)
        for line in source.stdout:
            if stop.is_set() or stop_file.exists() or time.monotonic() - started > minutes * 60:
                break
            try:
                event = json.loads(line)
            except ValueError:
                continue
            gray = event.get('gray')
            if not gray:
                continue
            try:
                pixels = base64.b64decode(gray, validate=True)
            except (ValueError, TypeError):
                continue
            if len(pixels) != 320 * 180:
                continue
            index += 1
            name = frames_dir / f'{index:06d}.png'
            (frames_dir / f'{index:06d}.gray').write_bytes(pixels)
            write_png(name, 320, 180, pixels)
            with (directory / 'frames.jsonl').open('a') as log:
                log.write(json.dumps({'index': index, 'timestamp_ms': event.get('timestamp_ms'),
                                      'file': str(name.relative_to(directory)),
                                      'gray': str((frames_dir / f'{index:06d}.gray').relative_to(directory))}) + '\n')
            if index % 5 == 0:
                state.update(frames=index, updated=dt.datetime.now().astimezone().isoformat())
                save_json(STATE, state)
        state.update(phase='collected', frames=index, stopped=dt.datetime.now().astimezone().isoformat(),
                     directory=str(directory), gallery=str(directory / 'index.html'))
        save_json(STATE, state)
    except Exception as error:
        state.update(phase='error', error=str(error), frames=index)
        save_json(STATE, state)
        raise
    finally:
        stop_file.touch()
        if source.poll() is None:
            try:
                source.terminate(); source.wait(timeout=5)
            except subprocess.TimeoutExpired:
                source.kill(); source.wait()
        awake.terminate(); awake.wait()
        lock.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description='Kalibrasi template dari jendela eFootball Mac.')
    sub = parser.add_subparsers(dest='action', required=True)
    begin = sub.add_parser('start'); begin.add_argument('--minutes', type=int, default=30)
    sub.add_parser('stop')
    sub.add_parser('status')
    args = parser.parse_args(argv)
    try:
        if args.action == 'start':
            print(json.dumps(start(args.minutes), indent=2))
        elif args.action == 'stop':
            print(json.dumps(stop(), indent=2))
        else:
            print(json.dumps(status(), indent=2))
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    if len(sys.argv) == 5 and sys.argv[1] == 'worker':
        worker(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
    else:
        sys.exit(main())
