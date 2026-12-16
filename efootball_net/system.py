"""macOS adapters. Elevated capture runs only the system tcpdump executable."""
import ipaddress
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shlex
import signal
import subprocess
import time

from .core import parse_nettop


def run(arguments, timeout=6):
    return subprocess.run(arguments, capture_output=True, text=True, timeout=timeout,
                          env={**os.environ, 'LC_ALL': 'C', 'LANG': 'C'})


def process_table():
    result = run(['/bin/ps', '-axo', 'pid=,uid=,comm='])
    rows = []
    for line in result.stdout.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) == 3:
            try:
                rows.append((int(parts[0]), int(parts[1]), parts[2]))
            except ValueError:
                pass
    return rows


def find_game(explicit_pid=None):
    rows = process_table()
    for pid, uid, name in rows:
        if uid != os.getuid():
            continue
        basename = name.replace('\\', '/').rsplit('/', 1)[-1].lower()
        if (explicit_pid is not None and pid == explicit_pid) or (
                explicit_pid is None and basename in ('efootball.exe', 'efootball')):
            return {'pid': pid, 'name': name.rsplit('/', 1)[-1]}
    return None


def local_network():
    route = run(['/sbin/route', '-n', 'get', 'default'])
    interface = re.search(r'^\s*interface:\s*(\S+)', route.stdout, re.M)
    gateway = re.search(r'^\s*gateway:\s*(\S+)', route.stdout, re.M)
    addresses = set()
    for line in run(['/sbin/ifconfig']).stdout.splitlines():
        match = re.match(r'\s+inet6?\s+(\S+)', line)
        if match:
            try:
                addresses.add(str(ipaddress.ip_address(match[1].split('%')[0])))
            except ValueError:
                pass
    return {'interface': interface[1] if interface else None,
            'gateway': gateway[1] if gateway else None,
            'addresses': sorted(addresses)}


def socket_snapshot(pid):
    result = run(['/usr/bin/nettop', '-n', '-x', '-L', '1',
                  '-J', 'bytes_in,bytes_out,rtt_avg', '-p', str(int(pid))], timeout=5)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or 'nettop could not read process statistics.')
    if 'bytes_in' not in result.stdout:
        raise RuntimeError('Unrecognized nettop statistics format.')
    return parse_nettop(result.stdout)


def ping_once(host):
    address = ipaddress.ip_address(host)
    command = (['/sbin/ping', '-n', '-c', '1', '-W', '1000', str(address)]
               if address.version == 4 else ['/sbin/ping6', '-n', '-c', '1', str(address)])
    try:
        result = run(command, timeout=2)
    except subprocess.TimeoutExpired:
        return None
    match = re.search(r'time[=<]\s*([\d.]+)\s*ms', result.stdout)
    return float(match[1]) if result.returncode == 0 and match else None


def trace_route(host, cancel_event=None):
    address = ipaddress.ip_address(host)
    executable = '/usr/sbin/traceroute' if address.version == 4 else '/usr/sbin/traceroute6'
    arguments = [executable, '-n', '-m', '16', '-q', '1', '-w', '1', str(address)]
    if cancel_event is not None:
        process = subprocess.Popen(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   env={**os.environ, 'LC_ALL': 'C', 'LANG': 'C'})
        deadline = time.monotonic() + 25
        while True:
            try:
                stdout, stderr = process.communicate(timeout=.5)
                return parse_route(str(address), (stdout + stderr).decode(errors='replace'), process.returncode)
            except subprocess.TimeoutExpired:
                cancelled = cancel_event.is_set()
                if not cancelled and time.monotonic() < deadline:
                    continue
                process.terminate()
                try:
                    stdout, stderr = process.communicate(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()
                    stdout, stderr = process.communicate()
                result = parse_route(str(address), (stdout + stderr).decode(errors='replace'), process.returncode,
                                     timed_out=not cancelled)
                if cancelled:
                    result['status'] = 'cancelled'
                return result
    try:
        result = run(arguments, timeout=25)
        return parse_route(str(address), (result.stdout + result.stderr).strip()[:12000], result.returncode)
    except subprocess.TimeoutExpired as error:
        raw = error.stdout or b''
        text = raw.decode(errors='replace') if isinstance(raw, bytes) else raw
        return parse_route(str(address), text or '', None, timed_out=True)


def parse_route(host, text, returncode=0, *, timed_out=False):
    target = str(ipaddress.ip_address(host))
    hops = []
    for line in text.splitlines():
        match = re.match(r'^\s*(\d+)\s+(.+)$', line)
        if not match:
            continue
        address = None
        for token in match[2].split():
            try:
                address = str(ipaddress.ip_address(token.strip('()')))
                break
            except ValueError:
                pass
        timing = re.search(r'(\d+(?:\.\d+)?)\s*ms', match[2])
        hops.append({'ttl': int(match[1]), 'ip': address,
                     'rtt_ms': float(timing[1]) if timing else None})
    reached = any(hop['ip'] == target for hop in hops)
    responding = [hop for hop in hops if hop['ip']]
    fingerprint = hashlib.sha256(json.dumps([(h['ttl'], h['ip']) for h in hops]).encode()).hexdigest()[:12] if responding else None
    return {'at': time.time(), 'target': target, 'method': 'UDP traceroute; one probe per hop; 16-hop limit',
            'status': 'complete' if reached else 'timed_out' if timed_out else 'partial' if hops else 'error',
            'reached_destination': reached, 'path_fingerprint': fingerprint, 'hops': hops,
            'returncode': returncode, 'text': text[:12000],
            'note': 'Observed probe hops may differ from the game flow. Silent hops are not game packet loss.'}


def process_health(pid):
    try:
        result = run(['/bin/ps', '-p', str(int(pid)), '-o', '%cpu=,rss='], timeout=2)
        fields = result.stdout.split()
        if result.returncode or len(fields) != 2:
            return None
        cpu, rss = float(fields[0]), int(fields[1])
        if not 0 <= cpu < float('inf') or rss < 0:
            return None
        return {'at': time.time(), 'pid': int(pid), 'cpu_percent': cpu, 'rss_bytes': rss * 1024,
                'source': 'macOS ps process counters', 'fps': None, 'frame_time_ms': None}
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def capture_arguments(pid):
    # Filter in PKTAP by the OS process identity, including effective identity.
    # Quiet output does not decode application payload. No pcap savefile is made.
    return ['/usr/sbin/tcpdump', '-i', 'pktap,all', '-Q', f'pid={int(pid)} or epid={int(pid)}',
            # PKTAP metadata is part of snaplen and can exceed 192 bytes on
            # Ethernet. Leave room for that metadata plus IPv6/TCP/UDP headers.
            '-k', 'NPDI', '-nn', '-tt', '-q', '-l', '-s', '512',
            '-Z', pwd.getpwuid(os.getuid()).pw_name, '(udp or tcp)']


class Capture:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.reader = None
        self.pid = None
        self.prompt = None
        self.buffer = b''
        self.status = 'off'
        self.error = None
        self.direct = None
        self.started = 0

    def start(self, game_pid, admin=False):
        if self.status in ('starting', 'running'):
            return
        self.stop()
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.fifo = self.directory / 'headers.fifo'
        self.errors = self.directory / 'tcpdump.stderr'
        self.fifo.unlink(missing_ok=True)
        os.mkfifo(self.fifo, 0o600)
        self.reader = os.open(self.fifo, os.O_RDONLY | os.O_NONBLOCK)
        args = capture_arguments(game_pid)
        self.started = time.monotonic()
        self.error = None
        if not admin:
            # Works if the user already has BPF permissions; never silently sudo.
            self.error_handle = self.errors.open('w')
            self.direct = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=self.error_handle)
            os.set_blocking(self.direct.stdout.fileno(), False)
            self.status = 'starting'
            return
        # Only Apple tcpdump runs with elevation. It drops back to the current
        # user after opening BPF (-Z). Private FIFO carries text headers only.
        command = (shlex.join(args) + ' > ' + shlex.quote(str(self.fifo)) + ' 2> '
                   + shlex.quote(str(self.errors)) + ' < /dev/null & echo $!')
        script = 'do shell script ' + json.dumps(command, ensure_ascii=False) + ' with administrator privileges'
        self.prompt = subprocess.Popen(['/usr/bin/osascript', '-e', script],
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.status = 'starting'

    def poll(self):
        if self.prompt and self.prompt.poll() is not None:
            output, error = self.prompt.communicate()
            code = self.prompt.returncode
            self.prompt = None
            if code:
                self.error = ('Packet capture permission was canceled.' if '-128' in error else error.strip())
                self.status = 'unavailable'
            else:
                try:
                    self.pid = int(output.strip())
                except ValueError:
                    self.error = 'Invalid collector PID.'
                    self.status = 'unavailable'
        if self.direct:
            if self.direct.poll() is not None:
                self.error = self.errors.read_text(errors='replace')[-1500:]
                self.status = 'unavailable'
            else:
                self.status = 'running'
        elif self.pid:
            try:
                os.kill(self.pid, 0)
                self.status = 'running'
            except ProcessLookupError:
                self.error = self.errors.read_text(errors='replace')[-1500:]
                self.status = 'unavailable'
        elif self.status == 'starting' and not self.prompt and time.monotonic() - self.started > 5:
            self.status = 'unavailable'
        if self.status != 'running':
            return []
        stream = self.direct.stdout.fileno() if self.direct else self.reader
        chunks = []
        # Drain a bounded amount; never monopolize UI updates under heavy traffic.
        for _ in range(64):
            try:
                data = os.read(stream, 65536)
                if not data:
                    break
                chunks.append(data)
            except BlockingIOError:
                break
        self.buffer += b''.join(chunks)
        lines = self.buffer.split(b'\n')
        self.buffer = lines.pop()[-8192:]
        return [line.decode(errors='replace') for line in lines]

    def stop(self):
        if self.prompt:
            if self.prompt.poll() is None:
                # Do not detach a pending authorization dialog from the monitor.
                self.prompt.terminate()
            output, _ = self.prompt.communicate()
            if self.prompt.returncode == 0:
                try:
                    self.pid = int(output.strip())
                except ValueError:
                    pass
            self.prompt = None
        if self.direct:
            if self.direct.poll() is None:
                self.direct.terminate()
            try:
                self.direct.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.direct.kill()
                self.direct.wait()
            self.direct.stdout.close()
            self.error_handle.close()
            self.direct = None
        if self.pid:
            try:
                os.kill(self.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
            self.pid = None
        if self.reader is not None:
            os.close(self.reader)
            self.reader = None
        if hasattr(self, 'fifo'):
            self.fifo.unlink(missing_ok=True)
        self.buffer = b''
        self.status = 'off'
