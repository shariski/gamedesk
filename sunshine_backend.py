"""Warm a stream without video files; capture individual matches only on the Mac."""
import datetime as dt
import fcntl
import hashlib
import json
import os
import plistlib
from pathlib import Path
import re
import select
import signal
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid

import recording
from capture_app import (CAPTURE_APP, CAPTURE_BIN, build_capture_app, capture_bridge,
                         capture_build_receipt, capture_command, close_process, digest,
                         own_process)
from youtube_upload import file_sha256, no_checkpoint, save_json

VIEW = recording.DIRECTORY / 'sunshine-view.json'
SESSIONS = recording.DIRECTORY / 'sunshine-sessions'
TOOLS = Path.home() / 'Library/Application Support/GameDesk/tools'
HOST_ROOT = r'AppData\Local\GameDesk\sunshine-trial\Sunshine'


def viewer_status():
    state = recording.read_json(VIEW)
    if state.get('phase') in ('starting', 'ready', 'stopping'):
        if not own_process(state.get('pid'), 'sunshine_backend.py viewer ' + str(state.get('id'))):
            state['phase'] = 'interrupted'
    return state


def control_host(action):
    if action not in ('heartbeat', 'stop'):
        raise ValueError('Invalid Sunshine host action')
    args = recording.remote_command('Probe')
    args[-1] = HOST_ROOT + r'\sunshine-host.exe ' + action
    result = subprocess.run(args, capture_output=True, timeout=12)
    if result.returncode:
        raise RuntimeError('Kontrol Sunshine Lenovo gagal: ' + result.stderr.decode(errors='replace')[:200])


def start_host():
    import match_calibration
    match_calibration.powershell("$t=Get-ScheduledTask -TaskName 'GameDesk-Sunshine';"
        "if($t.State -ne 'Running'){Start-ScheduledTask -TaskName 'GameDesk-Sunshine'}", timeout=20)


def ensure_viewer(info=None):
    recording.DIRECTORY.mkdir(parents=True, exist_ok=True)
    with (recording.DIRECTORY / 'sunshine-start.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = viewer_status()
        if state.get('phase') in ('starting', 'ready', 'stopping'):
            return state
        if state.get('phase') == 'interrupted' and own_process(state.get('client_pid'), str(TOOLS/'Moonlight.app/Contents/MacOS/Moonlight')):
            # An orphaned GUI client otherwise prevents the new client from connecting.
            active = recording.live_state()
            if (active.get('backend')=='sunshine' and active.get('viewer_id')==state.get('id')
                    and active.get('phase') in recording.ACTIVE_PHASES):
                recording.stop_recording(wait=True, manual=False)
            try: os.kill(state['client_pid'], signal.SIGTERM)
            except ProcessLookupError: pass
            for _ in range(50):
                if not own_process(state.get('client_pid'), str(TOOLS/'Moonlight.app/Contents/MacOS/Moonlight')): break
                time.sleep(.1)
            else: os.kill(state['client_pid'], signal.SIGKILL)
        info = recording.broker_state() if info is None else info
        if not info.get('game_ready') or not info.get('game_pid'):
            raise RuntimeError('Buka eFootball sebelum menyiapkan stream.')
        session = uuid.uuid4().hex
        recording.LOGS.mkdir(parents=True, exist_ok=True)
        with (recording.LOGS / (session + '-sunshine-view.log')).open('ab') as log:
            process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), 'viewer', session,
                                        str(info['game_pid'])], stdin=subprocess.DEVNULL, stdout=log,
                                       stderr=log, start_new_session=True)
        state = {'id': session, 'pid': process.pid, 'game_pid': info['game_pid'], 'phase': 'starting'}
        save_json(VIEW, state)
        return state


def stop_viewer():
    state = viewer_status()
    if state.get('phase') in ('starting', 'ready'):
        try:
            os.kill(state['pid'], signal.SIGUSR1)
        except ProcessLookupError:
            pass


def client_command(cfg):
    return [str(TOOLS / 'Moonlight.app/Contents/MacOS/Moonlight'), 'stream', cfg['lan_ip'], 'Desktop',
            '--resolution', '1280x720', '--fps', '60', '--bitrate', '12000', '--video-codec', 'H.264',
            '--video-decoder', 'hardware', '--display-mode', 'windowed', '--audio-on-host',
            '--no-mute-on-focus-loss', '--capture-system-keys', 'never', '--no-background-gamepad',
            '--no-game-optimization', '--no-hdr', '--no-yuv444', '--no-performance-overlay']


def viewer_worker(session, game_pid):
    os.umask(0o077)
    lock = (recording.DIRECTORY / 'sunshine-view.lock').open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return
    state = {'id': session, 'pid': os.getpid(), 'game_pid': game_pid, 'phase': 'starting'}
    save_json(VIEW, state)
    stop = threading.Event()
    for sig in (signal.SIGUSR1, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    client = awake = None
    try:
        previous_front = None
        try:
            front = subprocess.run([str(CAPTURE_BIN), '--front-pid'], capture_output=True, text=True, timeout=5)
            previous_front = json.loads(front.stdout).get('pid')
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        start_host()
        log_path = recording.LOGS / (session + '-moonlight-launch.log')
        with log_path.open('wb') as log:
            client = subprocess.Popen(client_command(recording.config()), stdin=subprocess.DEVNULL, stdout=log, stderr=log)
            awake = subprocess.Popen(['/usr/bin/caffeinate', '-dims', '-w', str(os.getpid())])
            state['client_pid'] = client.pid
            started = time.monotonic()
            last_lease = last_saved = 0
            missing_since = None
            while not stop.wait(.5):
                now = time.monotonic()
                if client.poll() is not None:
                    raise RuntimeError('Moonlight berhenti; stream akan disiapkan ulang.')
                if now-last_lease >= 20:
                    control_host('heartbeat'); last_lease = now
                info = recording.broker_state()
                if info.get('game_pid') != game_pid or not info.get('game_ready'):
                    missing_since = missing_since or now
                    if now-missing_since >= 6:
                        break
                else:
                    missing_since = None
                if state.get('client_log'):
                    with Path(state['client_log']).open('rb') as source:
                        source.seek(0, os.SEEK_END); source.seek(max(0, source.tell()-16384))
                        tail = source.read().decode(errors='replace')
                    if any(message in tail for message in ('Connection terminated', 'Control stream connection failed', 'Failed to connect to ')):
                        raise RuntimeError('Koneksi video terputus; stream akan disiapkan ulang.')
                if state['phase'] == 'starting':
                    launch = log_path.read_text(errors='replace')
                    match = re.search(r'Redirecting log output to (/tmp/Moonlight-\d+\.log)', launch)
                    if match and Path(match[1]).exists():
                        text = Path(match[1]).read_text(errors='replace')
                        if 'Video stream is 1280x720x60' in text:
                            state.update(phase='ready', client_log=match[1], ready_at=time.time())
                            if previous_front:
                                subprocess.run([str(CAPTURE_BIN), '--restore-focus', str(previous_front)],
                                               capture_output=True, timeout=5)
                    if now-started > 40:
                        raise RuntimeError('Stream belum siap setelah 40 detik.')
                if now-last_saved >= 2:
                    state['updated'] = time.time(); save_json(VIEW, state); last_saved = now
        state['phase'] = 'stopped'
    except Exception as error:
        state.update(phase='error', error=str(error))
        print('Sunshine viewer:', error, flush=True)
    finally:
        active = recording.live_state()
        if (active.get('backend') == 'sunshine' and active.get('phase') in recording.ACTIVE_PHASES
                and active.get('viewer_id') == session):
            try:
                recording.stop_recording(wait=True, manual=False)
            except Exception as error:
                state['recording_stop_error'] = str(error)
        close_process(client)
        close_process(awake)
        try:
            control_host('stop')
        except Exception as error:
            state['host_stop_error'] = str(error)  # The Windows lease also expires without this call.
        state['updated'] = time.time(); save_json(VIEW, state); lock.close()


def observer_command():
    state = viewer_status()
    if state.get('phase') != 'ready':
        raise RuntimeError('Stream Moonlight belum siap untuk deteksi pertandingan.')
    return capture_command(['--observe', str(state['game_pid'])])


def check_background_capture():
    result = subprocess.run(capture_command(['--list']), capture_output=True, text=True, timeout=15)
    try: details = json.loads(result.stdout)
    except ValueError: details = {'error': result.stderr[-500:]}
    status = {'ok': result.returncode==0, 'service_pid': os.getpid(), 'checked_at': time.time(), **details}
    save_json(recording.DIRECTORY/'sunshine-background-check.json', status)
    return status


def raw_job(state):
    raw = Path(state['raw_file'])
    duration = state.get('duration')
    if duration is None:
        duration = float(recording.inspect_video(raw)['format']['duration'])
    job = {'id': state['id'], 'file': state['final_file'], 'raw_file': str(raw), 'raw_size': raw.stat().st_size,
           'raw_sha256': digest(raw), 'normalize_pending': True, 'phase': 'queued', 'duration': duration,
           'title': 'eFootball — ' + dt.datetime.fromisoformat(state['started']).strftime('%d %b %Y %H:%M') +
                    (' (lanjutan)' if state.get('resume_of') else ''),
           'created': state['started'], 'privacy': 'unlisted', 'delete_after_upload': True,
           'net_session': state.get('net_session')}
    if state.get('recording_started_at') is not None:
        job['recording_started_at'] = state['recording_started_at']
    return job


def record_worker(session, test=False, seconds=0, automatic=False, resume_of=None, net_session=None):
    os.umask(0o077)
    SESSIONS.mkdir(parents=True, exist_ok=True)
    lock = (recording.DIRECTORY / 'recording.lock').open('a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    stop = threading.Event()
    for sig in (signal.SIGUSR1, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    cfg = recording.config(); now = dt.datetime.now().astimezone()
    directory = recording.recordings_directory(cfg, create=True)
    stem = ('test-' if test else 'efootball-') + now.strftime('%Y%m%d-%H%M%S') + '-' + session[:8]
    raw, final = directory / (stem + '.capture.mp4'), directory / (stem + '.mp4')
    stop_file = SESSIONS / (session + '.stop')
    state = {'id': session, 'pid': os.getpid(), 'phase': 'starting', 'backend': 'sunshine', 'started': now.isoformat(),
             'file': str(raw), 'raw_file': str(raw), 'final_file': str(final), 'test': test, 'automatic': automatic, 'resume_of': resume_of,
             'stop_file': str(stop_file), 'width': 1280, 'height': 720, 'fps_target': 60}
    def persist():
        save_json(SESSIONS / (session + '.json'), state); save_json(recording.STATE, state)
    persist(); child = None
    try:
        view = ensure_viewer()
        deadline = time.monotonic()+32
        while view.get('phase') != 'ready' and time.monotonic() < deadline and not stop.is_set():
            stop.wait(.2); view = viewer_status()
            if view.get('phase') in ('error', 'interrupted', 'stopped'):
                raise RuntimeError(view.get('error', 'Stream tidak tersedia.'))
        if view.get('phase') != 'ready':
            raise RuntimeError('Stream belum siap; perekaman dibatalkan.')
        state.update(viewer_id=view['id'], game_pid=view['game_pid'])
        limit = seconds or min(2700, int(cfg.get('max_match_minutes', 45))*60)
        if not 1 <= limit <= 2700:
            raise ValueError('Recording duration must be 1–2700 seconds')
        env = dict(os.environ, GAMEDESK_PARENT_PID=str(os.getpid()))
        with (recording.LOGS / (session+'-mac-capture.log')).open('wb') as log:
            child = subprocess.Popen(capture_command(['--record', str(raw), str(limit), str(stop_file)]),
                                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log, env=env)
            state['capture_pid'] = child.pid; persist()
            events = []
            def collect():
                for line in child.stdout:
                    events.append(json.loads(line))
            reader = threading.Thread(target=collect, daemon=True); reader.start()
            start = time.monotonic()
            last_storage_check = 0
            while child.poll() is None:
                for event in list(events):
                    if event.get('phase') == 'recording' and state['phase'] == 'starting':
                        if event.get('capture_pid'): state['capture_pid'] = event['capture_pid']
                        state['phase'] = 'recording'; persist()
                        if not test: recording.notify('Rekam pertandingan dimulai di Mac.')
                if stop.is_set() or viewer_status().get('phase') != 'ready':
                    if state['phase'] != 'stopping':
                        state['phase'] = 'stopping'; persist(); stop_file.touch()
                if state['phase'] == 'starting' and time.monotonic()-start > 18:
                    stop_file.touch(); raise RuntimeError('Perekam Mac belum menghasilkan frame.')
                if time.monotonic()-last_storage_check > 5:
                    # Leave room for the 1080p export instead of filling the disk with capture data.
                    reserve = max(1024**3, (time.monotonic()-start)*2_000_000 + 512*1024**2)
                    if shutil.disk_usage(directory).free < reserve:
                        state['stop_reason'] = 'low_storage'; stop.set()
                    last_storage_check = time.monotonic()
                stop.wait(.2) if not stop.is_set() else time.sleep(.1)
            reader.join(timeout=3)
            if child.returncode:
                raise RuntimeError(next((e.get('error') for e in events if e.get('error')), 'Perekam Mac gagal; file dipertahankan.'))
        metadata = recording.inspect_video(raw)
        video = next(s for s in metadata['streams'] if s['codec_type']=='video')
        if int(video.get('nb_frames', 0)) < 2:
            raise RuntimeError('Cuplikan tidak memiliki cukup frame; upload ditahan.')
        state.update(phase='local_test' if test else 'queued', finished=dt.datetime.now().astimezone().isoformat(),
                     duration=float(metadata['format']['duration']), frame_count=int(video['nb_frames']))
        if not test:
            save_json(recording.QUEUE / (session+'.json'), raw_job(state))
        persist()
    except Exception as error:
        state.update(phase='error', error=str(error)); persist(); raise
    finally:
        stop_file.touch()
        if child and child.poll() is None:
            try: child.wait(timeout=20)
            except subprocess.TimeoutExpired: close_process(child)
        lock.close()


def normalize_job(job, persist=lambda value: None, *, checkpoint=no_checkpoint):
    checkpoint()
    cfg = recording.config(); root = recording.recordings_directory(cfg).resolve()
    raw, final = Path(job['raw_file']), Path(job['file'])
    if raw.is_symlink() or final.is_symlink() or raw.resolve().parent != root or final.resolve().parent != root:
        raise ValueError('Recording path is outside the configured folder')
    temporary = final.with_name(final.stem+'.encoding.mp4')
    ready = job.get('encoding_ready')
    if not ready:
        if final.exists():
            raise ValueError('Final file already exists without an encode proof; preserving it')
        if raw.stat().st_size != job['raw_size'] or file_sha256(raw, checkpoint) != job['raw_sha256']:
            raise ValueError('Raw recording changed; upload held')
        duration = recording.validated_upload_duration(raw, minimum=recording.minimum_upload_duration(job))
        if temporary.exists(): temporary.unlink()  # This job's previous interrupted encode.
        job['duration'] = duration
        if shutil.disk_usage(root).free < duration*2_000_000 + 256*1024**2:
            raise OSError('Storage Mac belum cukup untuk ekspor; rekaman asli dipertahankan.')
        width = int(cfg.get('export_width', 1920)); height = int(cfg.get('export_height', 1080))
        fps = int(cfg.get('export_fps', 60)); bitrate = cfg.get('export_bitrate', '12000k')
        command = ['/opt/homebrew/bin/ffmpeg', '-hide_banner', '-loglevel', 'error', '-i', str(raw),
            '-map', '0:v:0', '-map', '0:a:0', '-vf', f'fps={fps},scale={width}:{height}:flags=lanczos',
            '-c:v', 'h264_videotoolbox', '-allow_sw', '0', '-realtime', '0', '-profile:v', 'high',
            '-b:v', bitrate, '-g', str(max(1, fps*2)), '-bf', '0', '-pix_fmt', 'yuv420p', '-c:a', 'copy',
            '-movflags', '+faststart', '-n', str(temporary)]
        timeout = max(120, duration+60)
        deadline = time.monotonic() + timeout
        checkpoint()
        with subprocess.Popen(command) as encoder:
            try:
                while True:
                    checkpoint()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired(command, timeout)
                    try:
                        code = encoder.wait(timeout=min(.5, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        continue
            finally:
                if encoder.poll() is None:
                    encoder.kill()
        if code:
            raise subprocess.CalledProcessError(code, command)
        checkpoint()
        result = recording.inspect_video(temporary)
        video = next(s for s in result['streams'] if s['codec_type']=='video')
        if video['width'] != width or video['height'] != height or video['avg_frame_rate'] != f'{fps}/1':
            raise RuntimeError('Output upload did not match the selected profile')
        ready = {'size': temporary.stat().st_size, 'sha256': file_sha256(temporary, checkpoint)}
        job['encoding_ready'] = ready
        persist(job)  # Recovery can finish the rename after power/process loss.
    encoded = temporary if temporary.exists() else final
    if (encoded.is_symlink() or encoded.stat().st_size != ready['size']
            or file_sha256(encoded, checkpoint) != ready['sha256']):
        raise ValueError('Encoded recording changed; preserving files')
    if temporary.exists():
        if final.exists():
            if final.stat().st_size != ready['size'] or file_sha256(final, checkpoint) != ready['sha256']:
                raise ValueError('Final recording changed; preserving files')
            temporary.unlink()
        else:
            temporary.replace(final)
    job.update(size=ready['size'], sha256=ready['sha256'], normalize_pending=False, phase='queued')
    job.pop('encoding_ready', None)


def recover_recordings():
    for path in SESSIONS.glob('*.json'):
        state = recording.read_json(path)
        if state.get('phase') not in recording.ACTIVE_PHASES or own_process(state.get('pid'), '_record '+state.get('id', '')):
            continue
        # A live native child closes its MP4 when its parent disappears.
        if own_process(state.get('capture_pid'), str(CAPTURE_BIN)+' --record '+str(state.get('raw_file'))):
            Path(state['stop_file']).touch(); continue
        try:
            recording.inspect_video(Path(state['raw_file']))
            job_path = recording.QUEUE / (state['id']+'.json')
            if not state.get('test') and not job_path.exists():
                save_json(job_path, raw_job(state))
            state['phase'] = 'recovered_local_test' if state.get('test') else 'recovered_queued'
        except Exception as error:
            state.update(phase='interrupted_unreadable', error=str(error))
        save_json(path, state)


def install():
    """Reuse the verified, paired portable host; add only on-demand ownership."""
    import match_calibration as remote
    cfg = recording.config()
    if viewer_status().get('phase') in ('starting', 'ready', 'stopping'):
        raise RuntimeError('Hentikan stream sebelum memperbarui komponen Sunshine.')
    remote.powershell("if(Get-Process sunshine,sunshine-host -ErrorAction SilentlyContinue){throw 'Sunshine masih berjalan'};"
                     "$r=Join-Path $env:LOCALAPPDATA 'GameDesk\\sunshine-trial\\Sunshine';"
                     "if(!(Test-Path (Join-Path $r 'sunshine.exe'))){throw 'Portable Sunshine belum tersedia'}")
    assets = [recording.ROOT/'windows/sunshine-host.cs', recording.ROOT/'windows/run-sunshine.ps1']
    subprocess.run(['scp', '-q', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', *map(str, assets),
                    cfg['ssh_host']+':AppData/Local/GameDesk/sunshine-trial/Sunshine/'], check=True, timeout=30)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
        route.connect((cfg['lan_ip'], 9)); mac_lan = route.getsockname()[0]
    import ipaddress
    if not ipaddress.ip_address(mac_lan).is_private:
        raise ValueError('Sunshine requires the private wired LAN')
    settings = json.dumps({'mac_addresses': [mac_lan]})
    remote.powershell(r"""$r=Join-Path $env:LOCALAPPDATA 'GameDesk\sunshine-trial\Sunshine';
Remove-Item (Join-Path $r 'sunshine-host.exe') -ErrorAction SilentlyContinue;
Add-Type -Path (Join-Path $r 'sunshine-host.cs') -ReferencedAssemblies @('System.dll','System.Core.dll','System.Web.Extensions.dll') -OutputAssembly (Join-Path $r 'sunshine-host.exe') -OutputType WindowsApplication;
[IO.File]::WriteAllText((Join-Path $r 'gamedesk-host.json'),'"""+settings+r"""');
$a=New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "'+(Join-Path $r 'run-sunshine.ps1')+'"');
$p=New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Highest;
$s=New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries;
Register-ScheduledTask -TaskName 'GameDesk-Sunshine' -Action $a -Principal $p -Settings $s -Force|Out-Null;
'On-demand task installed; no login trigger.'
""", timeout=40)
    build_capture_app()
    cfg.update(backend='sunshine', auto_record=False, match_auto=False, calibration_armed=False,
               recording_mode='per_match', recording_suspended_reason='Integrasi Sunshine menunggu validasi pemicu dan lifecycle.')
    save_json(recording.CONFIG, cfg)
    print('Sunshine terpasang sebagai backend; rekaman otomatis tetap mati selama validasi.')


def main(argv):
    import argparse
    parser = argparse.ArgumentParser(description='Backend stream game ke perekam Mac.')
    parser.add_argument('action', choices=('setup', 'status', 'warm', 'stop'))
    args = parser.parse_args(argv)
    if args.action == 'setup': install()
    elif args.action == 'warm': print(json.dumps(ensure_viewer(), indent=2))
    elif args.action == 'stop': stop_viewer()
    else: print(json.dumps({'viewer': viewer_status(), 'profile': recording.read_json(recording.DIRECTORY/'sunshine-profile.json')}, indent=2))
    return 0


if __name__ == '__main__':
    if len(sys.argv)==4 and sys.argv[1]=='viewer' and re.fullmatch('[a-f0-9]{32}', sys.argv[2]):
        viewer_worker(sys.argv[2], int(sys.argv[3]))
    elif len(sys.argv)>=3 and sys.argv[1]=='capture':
        raise SystemExit(capture_bridge(sys.argv[2:]))
    else:
        raise SystemExit('Internal Sunshine viewer worker')
