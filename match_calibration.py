"""Bounded, opt-in collection of UI frames and UDP metadata for match detection."""
import argparse
import base64
import datetime as dt
import fcntl
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
import zipfile

import recording
from youtube_upload import save_json

STATE = recording.DIRECTORY / 'match-calibration.json'
DATA = Path.home() / 'Library/Application Support/GameDesk/calibration'
ACTIVE = ('starting', 'collecting', 'collecting_files')


def ssh_args():
    cfg = recording.config()
    args = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', '-o', 'StrictHostKeyChecking=yes']
    if cfg.get('lan_ip'):
        args += ['-o', 'HostName=' + cfg['lan_ip'], '-o', 'HostKeyAlias=' + cfg['ssh_host']]
    return args + [cfg['ssh_host']]


def powershell(script, timeout=25):
    source = "$ProgressPreference='SilentlyContinue';$ErrorActionPreference='Stop';" + script
    code = base64.b64encode(source.encode('utf-16le')).decode()
    result = subprocess.run(ssh_args() + ['powershell.exe -NoProfile -EncodedCommand ' + code],
                            capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors='replace')[:600])
    return result.stdout.decode('utf-8-sig', errors='replace')


def control(action, session):
    if action not in ('status', 'stop') or len(session) != 32 or any(c not in '0123456789abcdef' for c in session):
        raise ValueError('Invalid calibration command')
    for attempt in range(3):
        try:
            result = subprocess.run(ssh_args() + [r'AppData\Local\GameDesk\recording\match-control.exe ' + action + ' ' + session],
                                    capture_output=True, timeout=15)
            if result.returncode:
                raise RuntimeError(result.stderr.decode(errors='replace')[:500])
            return json.loads(result.stdout.decode('utf-8-sig')) if action == 'status' else {}
        except (RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError):
            if attempt == 2:
                raise
            time.sleep(.25)


def status():
    state = recording.read_json(STATE)
    if state.get('phase') in ACTIVE:
        command = subprocess.run(['/bin/ps', '-p', str(state.get('pid', 0)), '-o', 'command='],
                                 capture_output=True, text=True)
        if 'match_calibration.py worker ' + state['id'] not in command.stdout:
            state.update(phase='interrupted', error='Observer controller berhenti; data Windows dipertahankan.')
    return state


def install():
    cfg = recording.config()
    if status().get('phase') in ACTIVE:
        raise RuntimeError('Hentikan kalibrasi sebelum memperbarui observer.')
    with tempfile.TemporaryDirectory(prefix='gamedesk-observer-') as temporary:
        folder = Path(temporary)
        packages = [('microsoft.diagnostics.tracing.traceevent', '2.0.77', 'lib/net45/'),
                    ('system.runtime.compilerservices.unsafe', '4.5.2', 'lib/netstandard1.0/')]
        for package, version, prefix in packages:
            url = f'https://api.nuget.org/v3-flatcontainer/{package}/{version}/{package}.{version}.nupkg'
            with urllib.request.urlopen(url, timeout=30) as response:
                data = response.read()
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for name in archive.namelist():
                    if name.startswith(prefix) and name.endswith('.dll'):
                        (folder / Path(name).name).write_bytes(archive.read(name))
        assets = list(folder.glob('*.dll')) + [recording.ROOT / 'windows/match-observer.cs',
                                               recording.ROOT / 'windows/install-match-observer.ps1']
        subprocess.run(['scp', '-o', 'BatchMode=yes', *map(str, assets),
                        cfg['ssh_host'] + ':AppData/Local/GameDesk/recording/'], check=True, timeout=60)
    powershell("& (Join-Path $env:LOCALAPPDATA 'GameDesk\\recording\\install-match-observer.ps1')", timeout=45)


def arm(minutes=30):
    if not 1 <= minutes <= 40:
        raise ValueError('Durasi kalibrasi harus 1–40 menit.')
    if status().get('phase') in ACTIVE:
        raise RuntimeError('Kalibrasi sedang berjalan; hentikan dahulu sebelum memasang ulang pemicu.')
    cfg = recording.config()
    cfg.update(auto_record=False, match_auto=False, recording_mode='match_calibration', calibration_armed=True, calibration_minutes=minutes)
    save_json(recording.CONFIG, cfg)
    save_json(STATE, {'phase': 'armed', 'minutes': minutes,
                     'instruction': 'Buka eFootball, main satu match online sampai hasil dan menu, lalu keluar game.'})
    return status()


def start(minutes=30, test=False):
    existing = status()
    if existing.get('phase') in ACTIVE:
        return existing
    if not 1 <= minutes <= 40:
        raise ValueError('Durasi kalibrasi harus 1–40 menit.')
    if recording.live_state().get('phase') in recording.ACTIVE_PHASES:
        raise RuntimeError('Hentikan rekaman video sebelum kalibrasi.')
    cfg = recording.config()
    cfg.update(auto_record=False, match_auto=False, recording_mode='match_calibration', calibration_armed=False)
    save_json(recording.CONFIG, cfg)
    session = uuid.uuid4().hex
    recording.LOGS.mkdir(parents=True, exist_ok=True)
    args = [sys.executable, str(Path(__file__).resolve()), 'worker', session, '--minutes', str(minutes)]
    if test:
        args += ['--test']
    with (recording.LOGS / ('calibration-' + session + '.log')).open('ab') as log:
        process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    end = time.monotonic() + 25
    while time.monotonic() < end:
        current = recording.read_json(STATE)
        if current.get('id') == session and current.get('phase') == 'collecting':
            return current
        if process.poll() is not None:
            raise RuntimeError(current.get('error', 'Observer gagal dimulai.'))
        time.sleep(.2)
    raise RuntimeError('Observer belum siap; lihat calibrate status.')


def stop():
    cfg = recording.config()
    cfg['calibration_armed'] = False
    save_json(recording.CONFIG, cfg)
    state = status()
    if state.get('phase') in ACTIVE:
        os.kill(state['pid'], signal.SIGUSR1)
        return {'phase': 'stopping', 'id': state['id']}
    if state.get('phase') == 'armed':
        save_json(STATE, {'phase': 'disarmed'})
    return status()


def write_gallery(directory):
    frames = sorted((directory / 'frames').glob('*.jpg'))
    items = [{'file': 'frames/' + p.name, 'time': dt.datetime.fromtimestamp(int(p.stem)/1000).astimezone().strftime('%H:%M:%S')}
             for p in frames if p.stem.isdecimal()]
    data = json.dumps(items).replace('<', '\\u003c')
    (directory / 'index.html').write_text('''<!doctype html><meta charset="utf-8"><title>GameDesk match calibration</title>
<style>body{font:16px system-ui;background:#121820;color:#eee;padding:20px}main{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:15px}img{width:100%}a{color:#9cf}figure{margin:0}</style>
<h1>Match calibration</h1><p>Patokan awal: layar kedua klub dengan Collective Strength dan rank/rating, sebelum pengaturan tim. Popup Matchmaking Successful belum menjadi pemicu karena kedua pihak masih bisa tidak melanjutkan. Urutan berikut mencakup persiapan, pertandingan, dan hasil.</p><main></main>
<script>for(const f of DATA){const figure=document.createElement('figure');const a=document.createElement('a');a.href=f.file;a.target='_blank';const img=document.createElement('img');img.src=f.file;img.loading='lazy';a.append(img);figure.append(a);const label=document.createElement('figcaption');label.textContent=f.time;figure.append(label);document.querySelector('main').append(figure);}</script>'''.replace('DATA', data))


def collect_files(session, state, test=False, controller_error=None):
    state['phase'] = 'collecting_files'
    save_json(STATE, state)
    DATA.mkdir(parents=True, exist_ok=True)
    DATA.chmod(0o700)
    cfg = recording.config()
    source = cfg['ssh_host'] + ':AppData/Local/GameDesk/recording/calibrations/' + session
    subprocess.run(['scp', '-q', '-r', '-o', 'BatchMode=yes', source, str(DATA)], check=True, timeout=180)
    directory = DATA / session
    summary = recording.read_json(directory / 'summary.json')
    write_gallery(directory)
    phase = 'self_test' if test else 'ready_for_review'
    if controller_error or summary.get('phase') == 'error':
        phase = 'error'
    elif not summary.get('frames'):
        phase = 'needs_retry'
    state.update(summary, phase=phase, directory=str(directory), gallery=str(directory / 'index.html'))
    if controller_error:
        state['error'] = str(controller_error)
    save_json(STATE, state)
    return phase


def worker(session, minutes, test):
    lock = (recording.DIRECTORY / 'match-calibration.lock').open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise RuntimeError('Observer kalibrasi lain sedang berjalan.')
    stop_event = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGUSR1):
        signal.signal(sig, lambda *_: stop_event.set())
    state = {'id': session, 'pid': os.getpid(), 'phase': 'starting', 'test': test,
             'started': dt.datetime.now().astimezone().isoformat()}
    save_json(STATE, state)
    cfg_data = base64.b64encode(json.dumps({'seconds': 6 if test else minutes*60, 'test': test}).encode()).decode()
    task = 'GameDesk-Calibrate-' + session
    awake = subprocess.Popen(['/usr/bin/caffeinate', '-i', '-w', str(os.getpid())])
    try:
        powershell("$d=Join-Path $env:LOCALAPPDATA 'GameDesk\\recording\\calibrations\\" + session + "';" +
            "New-Item -ItemType Directory -Path $d -Force|Out-Null;" +
            "[IO.File]::WriteAllText((Join-Path $d 'session.json'),[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('"+cfg_data+"')));"+
            "$a=New-ScheduledTaskAction -Execute (Join-Path $env:LOCALAPPDATA 'GameDesk\\recording\\match-observer.exe') -Argument 'observe "+session+"';"+
            "$p=New-ScheduledTaskPrincipal -UserId ($env:COMPUTERNAME+'\\'+$env:USERNAME) -LogonType Interactive -RunLevel Highest;"+
            "$s=New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 45) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries;"+
            "Register-ScheduledTask -TaskName '"+task+"' -Action $a -Principal $p -Settings $s|Out-Null;Start-ScheduledTask '"+task+"'")
        deadline = time.monotonic() + (minutes*60 if not test else 6) + 45
        stop_sent = False
        failures = 0
        while time.monotonic() < deadline:
            if stop_event.is_set() and not stop_sent:
                control('stop', session)
                stop_sent = True
            try:
                remote = control('status', session)
            except (RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError) as error:
                failures += 1
                state.update(control_warning=str(error), consecutive_control_failures=failures)
                save_json(STATE, state)
                if failures >= 5:
                    raise RuntimeError('Observer tidak dapat dihubungi setelah beberapa percobaan: ' + str(error))
                stop_event.wait(2)
                continue
            failures = 0
            state.pop('control_warning', None)
            state.pop('consecutive_control_failures', None)
            state.update(remote)
            save_json(STATE, state)
            if remote['phase'] in ('complete', 'error'):
                break
            if stop_sent:
                time.sleep(2)
            else:
                stop_event.wait(2)
        else:
            control('stop', session)
            raise RuntimeError('Observer melewati batas waktu. Data Windows dipertahankan.')
        phase = collect_files(session, state, test)
        if not test and phase == 'ready_for_review':
            recording.notify('Kalibrasi match selesai. Gambar dan metadata siap diperiksa di Mac.')
    except Exception as error:
        state.update(phase='error', error=str(error))
        save_json(STATE, state)
        try:
            control('stop', session)
            for _ in range(5):
                if control('status', session).get('phase') in ('complete', 'error'):
                    collect_files(session, state, test, controller_error=error)
                    break
                time.sleep(1)
        except Exception as collection_error:
            state.update(phase='error', collection_error=str(collection_error))
            save_json(STATE, state)
        raise
    finally:
        try:
            control('stop', session)
            powershell("Stop-ScheduledTask -TaskName '"+task+"' -ErrorAction SilentlyContinue;Unregister-ScheduledTask -TaskName '"+task+"' -Confirm:$false -ErrorAction SilentlyContinue")
        except Exception:
            pass
        awake.terminate()
        awake.wait()
        lock.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description='Kalibrasi UI matchmaking dan metadata UDP tanpa video/upload.')
    sub = parser.add_subparsers(dest='action', required=True)
    sub.add_parser('setup')
    for name in ('arm', 'start'):
        command = sub.add_parser(name)
        command.add_argument('--minutes', type=int, default=30)
        if name == 'start':
            command.add_argument('--test', action='store_true')
    sub.add_parser('stop')
    sub.add_parser('status')
    sub.add_parser('open')
    internal = sub.add_parser('worker')
    internal.add_argument('session')
    internal.add_argument('--minutes', type=int, default=30)
    internal.add_argument('--test', action='store_true')
    args = parser.parse_args(argv)
    try:
        if args.action == 'setup':
            install(); print('Observer kalibrasi dipasang.')
        elif args.action == 'arm':
            print(json.dumps(arm(args.minutes), indent=2))
        elif args.action == 'start':
            print(json.dumps(start(args.minutes, args.test), indent=2))
        elif args.action == 'stop':
            print(json.dumps(stop(), indent=2))
        elif args.action == 'status':
            print(json.dumps(status(), indent=2))
        elif args.action == 'open':
            gallery = status().get('gallery')
            if not gallery:
                raise RuntimeError('Belum ada hasil kalibrasi. Main satu match setelah observer di-arm.')
            subprocess.run(['/usr/bin/open', gallery], check=True)
        elif args.action == 'worker':
            worker(args.session, args.minutes, args.test)
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print('GameDesk calibration: ' + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
