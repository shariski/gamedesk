#!/opt/homebrew/bin/python3
"""Migrate this Mac/Lenovo setup from the removed Tailscale GUI node to its CLI node.

Run as shariski in a local Mac Terminal. SSH uses the existing Lenovo identity and
known_hosts, with a numeric HostName so it does not require MagicDNS. No sudo needed.
"""
import base64
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
OLD_IP = '100.118.145.10'
MAC_IP = '100.97.34.128'
LENOVO_IP = '100.104.91.107'
HOME_DIR = Path.home()
DESK_CONF = HOME_DIR / 'Library/Deskflow/Deskflow.conf'
GAME_CONF = HOME_DIR / '.config/gamedesk/config.json'
SSH_CONF = HOME_DIR / '.ssh/config'
SSH_OPTIONS = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'ConnectionAttempts=1',
               '-o', 'StrictHostKeyChecking=yes']


def run(args, **kwargs):
    return subprocess.run([str(a) for a in args], check=True, text=True, **kwargs)


def windows(phase, port):
    # Send the script on stdin: a full UTF-16 EncodedCommand can exceed Windows' command limit.
    bootstrap = '$ProgressPreference="SilentlyContinue"; & ([scriptblock]::Create([Console]::In.ReadToEnd()))'
    encoded = base64.b64encode(bootstrap.encode('utf-16-le')).decode('ascii')
    source = (f"$Phase='{phase}'; $MacIP='{MAC_IP}'; $OldIP='{OLD_IP}'; $Port={port}\n"
              + (ROOT / 'windows/repair-cli-tailnet.ps1').read_text())
    result = run(['/usr/bin/ssh', *SSH_OPTIONS, '-o', f'Hostname={LENOVO_IP}', 'lenovo',
                  'powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                  '-EncodedCommand', encoded], input=source, capture_output=True, timeout=90)
    marker = 'GAMEDESK_REPAIR_JSON:'
    for line in result.stdout.splitlines():
        if line.startswith(marker):
            return json.loads(line[len(marker):])
    raise RuntimeError(f'Lenovo tidak mengembalikan hasil {phase}: {result.stderr.strip()}')


def status(config):
    request = urllib.request.Request(f'http://127.0.0.1:{config["port"]}/status',
                                     headers={'Authorization': 'Bearer ' + config['cli_token']})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=3) as response:
        return json.load(response)


def private_write(path, text):
    temporary = path.with_name(path.name + '.tailnet-repair.tmp')
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as stream:
        stream.write(text)
    temporary.replace(path)


def deskflow_pids():
    """Match this user's exact app executables, including an orphaned core."""
    executables = {'/Applications/Deskflow.app/Contents/MacOS/Deskflow',
                   '/Applications/Deskflow.app/Contents/MacOS/deskflow-core'}
    result = run(['/bin/ps', '-ww', '-U', str(os.getuid()), '-o', 'pid=,comm='],
                 capture_output=True, timeout=5)
    processes = set()
    for line in result.stdout.splitlines():
        fields = line.strip().split(None, 1)
        if len(fields) == 2 and fields[1] in executables:
            processes.add(int(fields[0]))
    return processes


def stop_deskflow():
    if not deskflow_pids():
        return
    print('Menghentikan Deskflow Mac sebelum mengganti alamat...', flush=True)
    try:
        run(['/usr/bin/osascript', '-e', 'tell application "Deskflow" to quit'],
            capture_output=True, timeout=5)
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError):
        print('Quit tidak merespons; menghentikan proses Deskflow milik pengguna ini.', flush=True)
    # A GUI quit can leave the core alive. Stop both before touching its settings.
    for stop_signal in (signal.SIGTERM, signal.SIGKILL):
        for pid in deskflow_pids():
            try:
                os.kill(pid, stop_signal)
            except ProcessLookupError:
                pass
        deadline = time.monotonic() + 4
        while deskflow_pids():
            if time.monotonic() >= deadline:
                break
            time.sleep(.2)
        else:
            return
    raise RuntimeError('Proses Deskflow belum berhenti; konfigurasi belum diubah.')


def main():
    if os.getuid() == 0 or os.environ.get('SSH_CONNECTION'):
        raise RuntimeError('Jalankan tanpa sudo dari Terminal lokal Mac sebagai shariski.')
    if HOME_DIR != Path('/Users/shariski'):
        raise RuntimeError('Skrip migrasi ini khusus akun shariski pada Mac mini ini.')
    config = json.loads(GAME_CONF.read_text())
    if config.get('tailscale_ip') not in (OLD_IP, MAC_IP):
        raise RuntimeError('IP pada konfigurasi GameDesk berbeda dari setup yang diperiksa.')
    desk_text = DESK_CONF.read_text()
    if not re.search(r'(?m)^interface=' + re.escape(OLD_IP) + r'\s*$', desk_text) and not re.search(
            r'(?m)^interface=' + re.escape(MAC_IP) + r'\s*$', desk_text):
        raise RuntimeError('Bind Deskflow berbeda dari setup yang diperiksa; belum ada perubahan.')
    with socket.socket() as probe:
        probe.bind((MAC_IP, 0))
    print('Memeriksa SSH Lenovo dan konfigurasi Windows sebelum mengubah apa pun...', flush=True)
    remote = windows('Preflight', config['port'])
    print(f'SSH berhasil: {remote["computer"]}, {remote["user"]}; agent: {remote["agentServer"]}', flush=True)

    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    backup = GAME_CONF.parent / ('tailnet-backup-' + stamp)
    backup.mkdir(mode=0o700)
    for path in (GAME_CONF, DESK_CONF, SSH_CONF):
        shutil.copy2(path, backup / path.name)
        (backup / path.name).chmod(0o600)
    print(f'Cadangan Mac: {backup}', flush=True)
    try:
        stop_deskflow()
        # Quit may save settings, so re-read before changing just the endpoint.
        current = DESK_CONF.read_text()
        updated, matches = re.subn(r'(?m)^interface=' + re.escape(OLD_IP) + r'(?=\s*$)',
                                   'interface=' + MAC_IP, current)
        if matches == 0 and not re.search(r'(?m)^interface=' + re.escape(MAC_IP) + r'\s*$', current):
            raise RuntimeError('Bind Deskflow berubah saat aplikasi keluar; periksa cadangan.')
        private_write(DESK_CONF, updated)
        # Use GameDesk's existing configuration interface; it preserves monitor settings/tokens.
        run(['/opt/homebrew/bin/python3', ROOT / 'gamedesk', 'configure', '--network', 'tailscale',
             '--tailscale-ip', MAC_IP], timeout=15)
        ssh_text = SSH_CONF.read_text()
        # Change only the existing Lenovo Host block, preserving its user/key/options.
        lines = ssh_text.splitlines(keepends=True)
        in_lenovo = False
        replaced = 0
        for index, line in enumerate(lines):
            host = re.match(r'^\s*Host\s+(.+)', line, re.IGNORECASE)
            if host:
                in_lenovo = 'lenovo' in host.group(1).split()
            elif re.match(r'^\s*Match\s+', line, re.IGNORECASE):
                in_lenovo = False
            elif in_lenovo and re.match(r'^\s*HostName\s+', line, re.IGNORECASE):
                lines[index] = re.sub(r'(?i)(HostName\s+)\S+', lambda m: m[1] + LENOVO_IP, line)
                replaced += 1
        if not replaced:
            raise RuntimeError('HostName pada blok SSH lenovo tidak ditemukan; periksa cadangan.')
        private_write(SSH_CONF, ''.join(lines))
    finally:
        run(['/usr/bin/open', '-a', 'Deskflow'], timeout=15)
    run(['/opt/homebrew/bin/python3', ROOT / 'gamedesk', 'service', 'restart'], timeout=25)
    # Verify the server is listening on the new tailnet address before updating Lenovo.
    deadline = time.monotonic() + 15
    while True:
        try:
            with socket.create_connection((MAC_IP, 24800), timeout=2):
                break
        except OSError:
            if time.monotonic() >= deadline:
                raise RuntimeError('Deskflow belum mendengarkan di IP CLI; periksa aplikasi Deskflow.')
            time.sleep(.5)
    print('Server Mac siap. Memperbarui endpoint dan memulai ulang aplikasi Lenovo...', flush=True)
    remote = windows('Apply', config['port'])
    print(f'Cadangan Lenovo: {remote["backup"]}', flush=True)
    config = json.loads(GAME_CONF.read_text())
    print('Menunggu heartbeat agent dan koneksi Deskflow...', flush=True)
    deadline = time.monotonic() + 45
    last = {}
    remote = {}
    while time.monotonic() < deadline:
        last = status(config)
        if last.get('lenovo_agent') == 'online':
            remote = windows('Verify', config['port'])
            if remote['deskflowEstablished'] and remote['agentDesktopProcess']:
                break
        time.sleep(1)
    if not remote:
        remote = windows('Verify', config['port'])
    run(['/usr/bin/ssh', *SSH_OPTIONS, 'lenovo', 'hostname'], timeout=20)
    print(json.dumps({'mac_endpoint': MAC_IP, 'ssh_lenovo': 'ok',
                      'lenovo_agent': last.get('lenovo_agent', 'unknown'),
                      'agent_url': last.get('agent_url'), **remote}, indent=2))
    if last.get('lenovo_agent') != 'online' or not remote['deskflowEstablished'] or not remote['agentDesktopProcess']:
        raise RuntimeError('Migrasi tersimpan, tetapi belum semua koneksi terverifikasi. Kirim hasil di atas.')
    print('OK: ssh lenovo, Deskflow tersambung, dan agent monitor online di desktop Windows.')


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError as error:
        print(f'Gagal (exit {error.returncode}): {(error.stderr or "").strip()}', file=sys.stderr)
        sys.exit(1)
    except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError) as error:
        print(f'Gagal: {error}', file=sys.stderr)
        sys.exit(1)
