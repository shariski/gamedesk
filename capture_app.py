"""Build and drive the signed ScreenCaptureKit helper app."""
import fcntl
import hashlib
import json
import os
import plistlib
from pathlib import Path
import select
import signal
import subprocess
import sys
import threading
import time
import uuid

import recording
from youtube_upload import save_json

CAPTURE_APP = Path.home() / 'Applications/GameDesk Capture.app'
CAPTURE_BIN = CAPTURE_APP / 'Contents/MacOS/GameDeskCapture'
RECEIPT = recording.DIRECTORY / 'capture-build.json'


def own_process(pid, signature):
    if not isinstance(pid, int) or pid <= 1:
        return False
    result = subprocess.run(['/bin/ps', '-p', str(pid), '-o', 'command='], capture_output=True, text=True)
    return result.returncode == 0 and signature in result.stdout


def close_process(process, timeout=5):
    if process and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill(); process.wait()


def digest(path):
    with Path(path).open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def capture_command(args):
    return [sys.executable, str(Path(__file__).resolve()), 'capture', *args]


def capture_bridge(args):
    """Launch through LaunchServices so TCC belongs to GameDesk Capture, not Python.

    A private FIFO carries UI observations without writing idle screenshots to disk.
    """
    os.umask(0o077)
    ipc = recording.DIRECTORY / 'capture-ipc'
    ipc.mkdir(mode=0o700, parents=True, exist_ok=True)
    session = uuid.uuid4().hex
    fifo, stop = ipc / (session + '.fifo'), ipc / (session + '.stop')
    error_log = recording.LOGS / (session + '-capture-app.log')
    recording.LOGS.mkdir(parents=True, exist_ok=True)
    os.mkfifo(fifo, 0o600)
    descriptor = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
    quitting = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGUSR1):
        signal.signal(sig, lambda *_: quitting.set())
    parent = os.getppid()
    owner = os.environ.get('GAMEDESK_PARENT_PID', str(parent))
    launcher = None; native_pid = None; had_error = False; finished = False
    try:
        launcher = subprocess.Popen(['/usr/bin/open', '-n', '-g', '-W', '-a', str(CAPTURE_APP),
            '--stdout', str(fifo), '--stderr', str(error_log),
            '--env', 'GAMEDESK_PARENT_PID=' + owner, '--env', 'GAMEDESK_STOP_FILE=' + str(stop),
            '--args', *args],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        pending = b''; shutdown_at = None
        while True:
            if quitting.is_set() or os.getppid() != parent:
                stop.touch()
                shutdown_at = shutdown_at or time.monotonic()
            readable, _, _ = select.select([descriptor], [], [], .25)
            if readable:
                data = os.read(descriptor, 65536)
                pending += data
                if len(pending) > 200000:
                    raise RuntimeError('Capture protocol line too large')
                while b'\n' in pending:
                    line, pending = pending.split(b'\n', 1)
                    try: event = json.loads(line)
                    except (ValueError, UnicodeError): continue
                    native_pid = event.get('capture_pid', native_pid)
                    had_error = had_error or bool(event.get('error'))
                    finished = finished or event.get('phase') == 'finished'
                    sys.stdout.buffer.write(line + b'\n'); sys.stdout.buffer.flush()
            elif launcher.poll() is not None:
                break
            if shutdown_at and time.monotonic() - shutdown_at > 20:
                raise RuntimeError('Capture app did not close after its stop request')
        if args and args[0] == '--record' and not finished and not had_error:
            raise RuntimeError('Capture app closed before finalizing the video')
        return 1 if had_error or launcher.returncode else 0
    except BrokenPipeError:
        return 0
    except Exception as error:
        try: print(json.dumps({'phase': 'error', 'error': str(error)}), flush=True)
        except BrokenPipeError: pass
        return 1
    finally:
        stop.touch()
        if launcher and launcher.poll() is None:
            try: launcher.wait(timeout=5)
            except subprocess.TimeoutExpired:
                if own_process(native_pid, str(CAPTURE_BIN)):
                    try: os.kill(native_pid, signal.SIGTERM)
                    except ProcessLookupError: pass
                close_process(launcher)
        os.close(descriptor)
        fifo.unlink(missing_ok=True); stop.unlink(missing_ok=True)


def capture_build_receipt():
    sources = [recording.ROOT / 'macos/moonlight-record.swift', recording.ROOT / 'macos/moonlight-observe.swift']
    return {'recipe': 2, 'sources': {path.name: digest(path) for path in sources},
            'binary': digest(CAPTURE_BIN), 'plist': digest(CAPTURE_APP / 'Contents/Info.plist')}


def build_capture_app():
    if CAPTURE_BIN.exists() and RECEIPT.exists():
        if recording.read_json(RECEIPT) == capture_build_receipt():
            subprocess.run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(CAPTURE_APP)], check=True)
            return
    contents = CAPTURE_APP / 'Contents'
    CAPTURE_BIN.parent.mkdir(parents=True, exist_ok=True)
    info = {'CFBundleIdentifier': 'local.gamedesk.capture', 'CFBundleExecutable': 'GameDeskCapture',
            'CFBundleName': 'GameDesk Capture', 'CFBundleDisplayName': 'GameDesk Capture',
            'CFBundlePackageType': 'APPL', 'CFBundleVersion': '1', 'CFBundleShortVersionString': '1.0',
            'LSUIElement': True, 'LSMinimumSystemVersion': '15.0', 'NSHighResolutionCapable': True,
            'NSPrincipalClass': 'NSApplication'}
    with (contents / 'Info.plist').open('wb') as output: plistlib.dump(info, output)
    subprocess.run(['/usr/bin/swiftc', '-swift-version', '5', '-target', 'arm64-apple-macos15.0',
        '-parse-as-library', '-O', str(recording.ROOT / 'macos/moonlight-record.swift'),
        str(recording.ROOT / 'macos/moonlight-observe.swift'), '-o', str(CAPTURE_BIN),
        '-framework', 'ScreenCaptureKit', '-framework', 'AVFoundation', '-framework', 'AppKit',
        '-framework', 'CoreGraphics', '-framework', 'CoreMedia', '-framework', 'CoreVideo'],
        check=True, timeout=90)
    subprocess.run(['/usr/bin/codesign', '--force', '--sign', '-', str(CAPTURE_APP)], check=True, capture_output=True)
    subprocess.run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(CAPTURE_APP)], check=True)
    subprocess.run(['/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister',
                    '-f', str(CAPTURE_APP)], check=True, capture_output=True)
    save_json(RECEIPT, capture_build_receipt())


def ensure_capture_app():
    build_capture_app()


def main(argv):
    if argv and argv[0] == 'capture':
        return capture_bridge(argv[1:])
    if argv and argv[0] == 'build':
        build_capture_app()
        return 0
    print('Use capture_app.py capture|build', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
