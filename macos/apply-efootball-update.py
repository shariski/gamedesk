#!/usr/bin/env python3
"""Apply a prebuilt app update after observed match traffic has ended."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import plistlib
import shutil
import signal
import subprocess
import time

APP = Path.home() / 'Applications/eFootball Net.app'
DATA = Path.home() / 'Library/Application Support/eFootball Net'


def between_matches(state, now):
    if state.get('running') and now - state.get('updated_at', 0) > 10:
        return False
    if not state.get('running') or not state.get('game'):
        return True
    if any(activity.get('end') is None for activity in (state.get('session') or {}).get('activities', [])):
        return False
    for flow in state.get('flows', []):
        if flow.get('candidate'):
            return False
        if (flow.get('protocol') == 'UDP' and flow.get('remote_port') not in (53, 123, 3478, 5349)
                and (flow.get('incoming_pps') or 0) >= 5 and (flow.get('outgoing_pps') or 0) >= 5):
            return False
    return True


def read_state():
    try:
        return json.loads((DATA / 'status.json').read_text())
    except (OSError, ValueError):
        return {'running': True, 'updated_at': 0}


def read_mobile_state():
    path = DATA / 'mobile/status.json'
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {'running': True, 'updated_at': 0}


def monitors_between_matches(desktop, mobile, now):
    return between_matches(desktop, now) and (mobile is None or between_matches(mobile, now))


def monitors_running():
    return read_state().get('running') or (read_mobile_state() or {}).get('running')


def save_status(phase, **fields):
    path = DATA / 'updates/update-status.json'
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps({'phase': phase, 'at': time.time(), 'updater_pid': os.getpid(), **fields}) + '\n')
    temporary.chmod(0o600)
    temporary.replace(path)


def app_info(path):
    return plistlib.loads((path / 'Contents/Info.plist').read_bytes())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--staged-app', type=Path, required=True)
    parser.add_argument('--timeout', type=float, default=7200)
    parser.add_argument('--mobile', action='store_true', help='Open the iPhone workspace after installation.')
    args = parser.parse_args()
    os.umask(0o077)
    (DATA / 'updates').mkdir(mode=0o700, parents=True, exist_ok=True)
    with (DATA / 'updates/apply.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('An app update is already pending.', flush=True)
            return 2
        staged = args.staged_app.resolve()
        info = app_info(staged)
        if info.get('CFBundleIdentifier') != 'local.efootball-net.monitor':
            raise ValueError('The staged app has a different bundle identifier.')
        subprocess.run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(staged)], check=True)
        if APP.exists() and int(app_info(APP)['CFBundleVersion']) >= int(info['CFBundleVersion']):
            save_status('complete', version=app_info(APP)['CFBundleShortVersionString'], already_installed=True)
            return 0
        save_status('waiting_for_match_end', version=info['CFBundleShortVersionString'])
        print('Signed update ready; waiting for a completed match and quiet traffic.', flush=True)
        deadline = time.monotonic() + args.timeout
        quiet_since = None
        while time.monotonic() < deadline:
            state = read_state()
            mobile_state = read_mobile_state()
            if monitors_between_matches(state, mobile_state, time.time()):
                quiet_since = quiet_since or time.monotonic()
                if time.monotonic() - quiet_since >= 3:
                    break
            else:
                quiet_since = None
            time.sleep(1)
        else:
            save_status('timed_out', version=info['CFBundleShortVersionString'])
            print('Update not applied: no safe gap between matches was observed.', flush=True)
            return 1
        state = read_state()
        mobile_state = read_mobile_state()
        if not monitors_between_matches(state, mobile_state, time.time()):
            raise RuntimeError('Match traffic resumed before installation; leave the current app running.')
        # A newer update may have been installed while this one was waiting.
        # Recheck before stopping anything so a queued build cannot downgrade it.
        if APP.exists() and int(app_info(APP)['CFBundleVersion']) >= int(info['CFBundleVersion']):
            save_status('complete', version=app_info(APP)['CFBundleShortVersionString'], already_installed=True)
            return 0
        restore = state.get('capture', {}).get('status') == 'running'
        restore_mobile = bool((mobile_state or {}).get('running'))
        game_pid = (state.get('game') or {}).get('pid')
        save_status('installing', version=info['CFBundleShortVersionString'])
        executable = str(APP / 'Contents/MacOS/eFootballNet')
        rows = subprocess.check_output(['/bin/ps', '-axo', 'pid=,uid=,comm='], text=True)
        for line in rows.splitlines():
            parts = line.strip().split(None, 2)
            if len(parts) == 3 and int(parts[1]) == os.getuid() and parts[2] == executable:
                os.kill(int(parts[0]), signal.SIGTERM)
        stop_deadline = time.monotonic() + 12
        while monitors_running() and time.monotonic() < stop_deadline:
            time.sleep(.2)
        if monitors_running():
            raise RuntimeError('The monitor has not stopped; the installed app was not replaced.')
        replacement = APP.with_name('eFootball Net.new.app')
        backup = APP.with_name('eFootball Net.previous.app')
        if replacement.exists():
            shutil.rmtree(replacement)
        shutil.copytree(staged, replacement)
        if backup.exists():
            shutil.rmtree(backup)
        if APP.exists():
            APP.rename(backup)
        try:
            replacement.rename(APP)
        except OSError:
            if backup.exists() and not APP.exists():
                backup.rename(APP)
            raise
        command = ['/usr/bin/open', '-g', '-a', str(APP)]
        launch_arguments = ['--mobile'] if args.mobile else []
        if restore_mobile:
            launch_arguments += ['--resume-mobile-recording']
        if restore and game_pid:
            try:
                os.kill(game_pid, 0)
                launch_arguments += ['--resume-packet-details']
            except ProcessLookupError:
                pass
        if launch_arguments:
            command += ['--args', *launch_arguments]
        subprocess.run(command, check=True)
        subprocess.run(['/usr/bin/osascript', '-e',
                        'tell application id "local.efootball-net.monitor" to reopen'], check=True, timeout=8)
        save_status('complete', version=info['CFBundleShortVersionString'], capture_restore_requested=restore,
                    mobile_recording_restore_requested=restore_mobile)
        print(f"Installed {info['CFBundleShortVersionString']} between matches; capture restore requested: {restore}", flush=True)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        save_status('error', message=str(error))
        raise
