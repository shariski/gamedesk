#!/usr/bin/env python3
"""Install the local cursor workaround while preserving Deskflow's other settings."""
import argparse
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home()
DIRECTORY = HOME / '.config/gamedesk'
BINARY = DIRECTORY / 'cursor-guard'
STATE = DIRECTORY / 'cursor-guard-state.json'
SETTINGS = HOME / 'Library/Deskflow/Deskflow.conf'
LABEL = 'local.gamedesk.cursor-guard'
PLIST = HOME / 'Library/LaunchAgents' / (LABEL + '.plist')
TARGET = f'gui/{os.getuid()}/{LABEL}'
HOOKS = {'enableEnterCommand': 'true', 'enterCommand': f'{BINARY} mac',
         'enableExitCommand': 'true', 'exitCommand': f'{BINARY} client'}


def run(args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def core_settings(text, remove=False):
    marker = '[core]\n'
    start = text.index(marker) + len(marker)
    end = text.find('\n[', start)
    if end < 0:
        end = len(text)
    lines = text[start:end].splitlines()
    existing = dict(line.split('=', 1) for line in lines if '=' in line)
    for key in ('enterCommand', 'exitCommand'):
        if existing.get(key) and existing[key] != HOOKS[key]:
            raise RuntimeError(f'Deskflow already has a custom {key}; settings were not replaced.')
    lines = [line for line in lines if line.split('=', 1)[0] not in HOOKS]
    if not remove:
        lines += [f'{key}={value}' for key, value in HOOKS.items()]
    return text[:start] + '\n'.join(lines).rstrip() + '\n' + text[end:]


def close_deskflow():
    if subprocess.run(['pgrep', '-x', 'Deskflow'], capture_output=True).returncode:
        return False
    run(['osascript', '-e', 'tell application "System Events" to tell process "Deskflow" to '
         'click menu item "Quit Deskflow" of menu 1 of menu bar item "Deskflow" of menu bar 1'])
    deadline = time.monotonic() + 5
    while subprocess.run(['pgrep', '-x', 'Deskflow'], capture_output=True).returncode == 0:
        if time.monotonic() >= deadline:
            raise RuntimeError('Deskflow has not exited; settings were not edited.')
        time.sleep(0.1)
    return True


def private_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_bytes(data)
    temporary.chmod(0o600)
    temporary.replace(path)


def install(uninstall=False):
    # Build and run the state/recovery tests before touching the active setup.
    with tempfile.TemporaryDirectory(prefix='gamedesk-cursor-') as build:
        compiled = Path(build) / 'cursor-guard'
        if not uninstall:
            run(['xcrun', 'swiftc', '-O', str(ROOT / 'macos/cursor-guard.swift'),
                 '-o', str(compiled), '-framework', 'AppKit'])
            run([str(compiled), '--self-test'])
        original = SETTINGS.read_text()
        core_settings(original, remove=uninstall)  # Validate existing hooks first.
        was_running = close_deskflow()
        original = SETTINGS.read_text()  # GUI flushes its latest settings on exit.
        updated = core_settings(original, remove=uninstall)
        backup = SETTINGS.with_name('Deskflow.conf.before-cursor-guard-20261030')
        if not backup.exists():
            shutil.copy2(SETTINGS, backup)
        try:
            if BINARY.exists():
                subprocess.run([str(BINARY), 'mac'], capture_output=True)
            subprocess.run(['launchctl', 'bootout', TARGET], capture_output=True)
            # bootout may return while launchd is still unregistering the job.
            # Re-registering before removal finishes produces bootstrap error 5.
            deadline = time.monotonic() + 8
            while subprocess.run(['launchctl', 'print', TARGET], capture_output=True).returncode == 0:
                if time.monotonic() >= deadline:
                    raise RuntimeError('Previous cursor-guard job has not finished unloading.')
                time.sleep(0.1)
            if uninstall:
                PLIST.unlink(missing_ok=True)
            else:
                DIRECTORY.mkdir(parents=True, exist_ok=True)
                replacement = BINARY.with_suffix('.new')
                shutil.copy2(compiled, replacement)
                replacement.chmod(0o755)
                replacement.replace(BINARY)
                STATE.unlink(missing_ok=True)
                logs = HOME / 'Library/Logs/gamedesk'
                logs.mkdir(parents=True, exist_ok=True)
                payload = {'Label': LABEL, 'ProgramArguments': [str(BINARY), 'run'],
                           'RunAtLoad': True, 'KeepAlive': True, 'ThrottleInterval': 3,
                           'StandardOutPath': str(logs / 'cursor-guard.log'),
                           'StandardErrorPath': str(logs / 'cursor-guard.error.log')}
                private_write(PLIST, plistlib.dumps(payload))
                run(['launchctl', 'bootstrap', f'gui/{os.getuid()}', str(PLIST)])
                deadline = time.monotonic() + 8
                while not STATE.exists():
                    if time.monotonic() >= deadline:
                        raise RuntimeError('Cursor guard did not become ready; Deskflow hooks were not changed.')
                    time.sleep(0.1)
            private_write(SETTINGS, updated.encode())
        except Exception:
            private_write(SETTINGS, original.encode())
            raise
        finally:
            if was_running:
                run(['open', '-a', 'Deskflow'])
    print('Cursor guard removed.' if uninstall else 'Cursor guard ready; Deskflow enter/exit hooks installed.')
    if not uninstall:
        print(json.dumps(json.loads(STATE.read_text()), sort_keys=True))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--uninstall', action='store_true')
    args = parser.parse_args()
    install(args.uninstall)
