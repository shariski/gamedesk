"""iPhone sessions using the existing timeline, activity, and history engine."""
import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import threading
import time

from .core import Packet, ProbeStats
from .monitor import DEFAULT_DIRECTORY, Monitor, read_commands
from .phone_metrics import merge_device, fresh_device
from . import system

IOS_PYTHON = DEFAULT_DIRECTORY / 'ios-support/bin/python3'


class MobileCapture:
    """A bounded, unprivileged metadata pipe from the paired USB device."""
    module = 'efootball_net.ios_capture'
    collector_name = 'ios-capture'
    record_kinds = ('packet', 'source_mismatch')
    isolated_group = False

    def __init__(self, directory, udid=None, transport='wifi'):
        self.directory = Path(directory)
        self.udid = udid
        self.transport = transport
        self.status = 'off'
        self.error = None
        self.process = None
        self.buffer = b''
        self.info = None

    def start(self, game_pid=None, admin=False):
        if self.status in ('starting', 'running'):
            return
        self.stop()
        if not IOS_PYTHON.exists():
            self.error = 'iPhone support is not installed. Run macos/install-efootball-ios.py.'
            self.status = 'unavailable'
            return
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.info = None
        self.error_path = self.directory / f'{self.collector_name}.stderr'
        self.error_handle = self.error_path.open('w')
        command = self.arguments()
        if self.udid:
            command += ['--udid', self.udid]
        try:
            self.process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=self.error_handle,
                                            start_new_session=self.isolated_group)
        except OSError as error:
            self.error_handle.close()
            self.error = str(error)
            self.status = 'unavailable'
            return
        os.set_blocking(self.process.stdout.fileno(), False)
        self.started = time.monotonic()
        self.error = None
        self.status = 'starting'

    def arguments(self):
        return [str(IOS_PYTHON), '-B', '-u', '-m', self.module, 'stream', '--transport', self.transport]

    def poll(self):
        if not self.process:
            return []
        chunks = []
        for _ in range(32):
            try:
                part = os.read(self.process.stdout.fileno(), 65536)
            except BlockingIOError:
                break
            if not part:
                break
            chunks.append(part)
        lines = (self.buffer + b''.join(chunks)).split(b'\n')
        self.buffer = lines.pop()[-8192:]
        records = []
        for line in lines:
            try:
                record = json.loads(line)
                if record.get('kind') == 'ready':
                    self.info = record
                    self.status = 'running'
                elif record.get('kind') in self.record_kinds:
                    records.append(record)
            except (ValueError, AttributeError):
                continue
        if self.process.poll() is not None:
            self.error = self.error_path.read_text(errors='replace')[-1500:].strip() or 'The USB capture ended. Reconnect and unlock the iPhone, then retry.'
            self.status = 'unavailable'
        elif self.status == 'starting' and time.monotonic() - self.started > 30:
            self.stop()
            self.status = 'unavailable'
            self.error = 'iPhone setup timed out. Unlock the iPhone and accept Trust, then retry.'
        return records

    def stop(self):
        if self.process:
            if self.process.poll() is None:
                try:
                    if self.isolated_group:
                        os.killpg(self.process.pid, signal.SIGTERM)
                    else:
                        self.process.terminate()
                except ProcessLookupError:
                    pass
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                try:
                    if self.isolated_group:
                        os.killpg(self.process.pid, signal.SIGKILL)
                    else:
                        self.process.kill()
                except ProcessLookupError:
                    pass
                self.process.wait()
            self.process.stdout.close()
            self.error_handle.close()
            self.process = None
        self.buffer = b''
        self.status = 'off'


class PhoneTelemetry(MobileCapture):
    module = 'efootball_net.ios_telemetry'
    collector_name = 'ios-telemetry'
    record_kinds = ('health', 'graphics', 'process', 'telemetry_status')
    isolated_group = True

    def arguments(self):
        return [str(IOS_PYTHON), '-B', '-u', '-m', self.module]


def baseline_interfaces():
    ports = system.run(['/usr/sbin/networksetup', '-listallhardwareports']).stdout
    result = []
    for name, interface in re.findall(r'Hardware Port: ([^\n]+)\nDevice: (en\d+)', ports):
        address = system.run(['/usr/sbin/ipconfig', 'getifaddr', interface]).stdout.strip()
        try:
            address = ipaddress.IPv4Address(address)
        except ValueError:
            continue
        if address.is_link_local:
            continue
        gateway = system.run(['/usr/sbin/ipconfig', 'getoption', interface, 'router']).stdout.strip().splitlines()
        if not gateway:
            continue
        try:
            target = str(ipaddress.IPv4Address(gateway[0]))
        except ValueError:
            continue
        result.append({'interface': interface, 'name': name, 'address': str(address), 'gateway': target})
    return result


def bound_ping(interface, address, target):
    try:
        result = system.run(['/sbin/ping', '-n', '-b', interface, '-S', address,
                             '-c', '1', '-W', '1000', target], timeout=2)
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r'time[=<]\s*([\d.]+)\s*ms', result.stdout)
    return float(match[1]) if result.returncode == 0 and match else None


class MobileMonitor(Monitor):
    def __init__(self, directory, network_label, udid=None, transport='wifi'):
        self.phone_addresses = set()
        self.network_label = network_label
        self.transport = transport
        super().__init__(directory)
        self.capture = MobileCapture(self.directory / 'collector', udid, transport)
        self.telemetry = PhoneTelemetry(self.directory / 'collector', udid)
        self.telemetry_attempted = False
        self.telemetry_stream = None
        self.telemetry_components = {}
        self.phone_traffic = deque(maxlen=20000)
        self.baseline_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix='mobile-baseline')
        self.baseline_pending = {}
        self.baselines = {}
        self.interfaces = []
        self.last_baseline = 0
        self.last_interfaces = 0
        self.baseline_stream = None
        self.clock_rejected = 0
        self.source_warning = None

    def network_snapshot(self):
        mac = system.local_network()
        return {'interface': 'iPhone USB Ethernet' if self.transport == 'usb' else 'iPhone Wi-Fi via USB',
                'gateway': mac.get('gateway'), 'connection_transport': self.transport,
                'addresses': sorted(self.phone_addresses), 'wifi_label': self.network_label,
                'wifi_label_source': 'User supplied connection label',
                'probe_source': 'Mac default route; not the iPhone network path'}

    def new_session(self, game):
        super().new_session(game)
        connection = 'USB Ethernet' if self.transport == 'usb' else 'Wi-Fi'
        self.tracker.source = f'iPhone {connection} headers / USB pcapd'
        self.session.update(source='iphone_usb', label=f'iPhone · {self.network_label}',
                            wifi_label=self.network_label,
                            connection_transport=self.transport,
                            probe_source='Mac default route; not the iPhone network path',
                            capture_note=f'{connection}; filtered by installed eFootball process or effective process. No payloads retained.')
        self.session['quality_notes'] = [
            f'iPhone {connection} capture over USB; packet timing uses the iPhone clock.',
            'All ICMP RTT, unanswered probes and routes originate on the Mac, not the iPhone.',
            f'Connection label supplied by user: {self.network_label}. Stop and start a new recording after changing networks.',
            'Packet arrival gaps do not establish game packet loss or controller-to-screen delay.']
        self.baseline_stream = (self.history / 'network-baselines.jsonl').open('a', buffering=1)
        self.telemetry_stream = (self.history / 'phone-telemetry.jsonl').open('a', buffering=1)
        self.telemetry_attempted = False
        self.telemetry_components = {}
        self.session['quality_notes'].extend([
            'Display FPS is whole-display Core Animation, GPU utilization is whole-device, and CPU/RSS are filtered to the game process.',
            'Battery temperature is not CPU temperature or a verified thermal-throttling state.',
            'Phone telemetry is sampled approximately every second; battery/Wi-Fi diagnostics every five seconds. No per-frame input latency is measured.'])

    def discover(self, now):
        if not self.game:
            game = {'pid': 0, 'name': 'iPhone eFootball'}
            self.new_session(game)
            self.game = game

    def update_sockets(self, now):
        # There is no Mac game PID or nettop counter in an iPhone session.
        self.socket_flows = []

    def update_capture(self):
        if not self.capture_attempted:
            self.capture_attempted = True
            self.capture.start()
        for record in self.capture.poll():
            if record.get('kind') == 'source_mismatch':
                self.source_warning = record
                self.error = record['message']
                self.log('capture_source_mismatch', warning=record)
                continue
            self.packet_headers_seen += 1
            captured_at = record['at']
            if abs(record['received_at'] - captured_at) > 5:
                self.clock_rejected += 1
                self.error = 'iPhone packet timestamps differ from Mac delivery time by over 5 seconds. Check clock sync and the USB connection.'
                continue
            local = record['source'][0] if record['direction'] == 'out' else record['destination'][0]
            self.phone_addresses.add(local)
            self.tracker.local_addresses.add(local)
            self.tracker.observe(Packet(captured_at, tuple(record['source']), tuple(record['destination']),
                                        record['protocol'], record['length'], record['direction'], record['interface']))
            if (self.source_warning and record['protocol'] == 'UDP' and
                    5735 in (record['source'][1], record['destination'][1])):
                if self.error == self.source_warning['message']:
                    self.error = None
                self.source_warning = None
            self.packet_headers_parsed += 1
            self.phone_traffic.append((captured_at, record['direction'], record['length']))
        if self.capture.info and self.session:
            # Device identifiers and pairing records never enter exported history.
            self.session['capture_source'] = self.capture.info
        if self.capture.error:
            self.error = self.capture.error
        now = time.time()
        recent = [event for event in self.phone_traffic if 0 <= now - event[0] <= 2]
        self.rates = {key: sum(size for _, direction, size in recent if direction == wanted) / 2
                      for key, wanted in [('incoming_bps', 'in'), ('outgoing_bps', 'out')]}

    def update_research(self, now):
        # Read iPhone metrics, never the dummy Mac PID used for session lifecycle.
        if not self.telemetry_attempted:
            self.telemetry_attempted = True
            self.telemetry.start()
        for record in self.telemetry.poll():
            if record['kind'] == 'telemetry_status':
                self.telemetry_components[record['component']] = record
            else:
                self.device = merge_device(self.device, record)
                self.telemetry_components[record['kind']] = {'status': 'running'}
            if self.telemetry_stream:
                self.telemetry_stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + '\n')
        self.device = fresh_device(self.device)

    def update_probes(self, now):
        super().update_probes(now)
        for key, (future, context) in list(self.baseline_pending.items()):
            if not future.done():
                continue
            try:
                value = future.result()
            except Exception:
                value = None
            observed_at = time.time()
            self.baselines.setdefault(key, {'context': context, 'stats': ProbeStats()})['stats'].add(observed_at, value)
            if self.baseline_stream:
                self.baseline_stream.write(json.dumps({'at': observed_at, 'kind': 'mac_network_baseline',
                                                       **context, 'ms': value}) + '\n')
            del self.baseline_pending[key]
        if now - self.last_interfaces >= 15:
            self.interfaces = baseline_interfaces()
            self.last_interfaces = now
        if now - self.last_baseline < 2:
            return
        self.last_baseline = now
        for interface in self.interfaces:
            for scope, target in [('gateway', interface['gateway']), ('internet', '1.1.1.1')]:
                context = {'interface': interface['interface'], 'name': interface['name'],
                           'address': interface['address'], 'target': target, 'scope': scope,
                           'source': 'Mac interface-bound ICMP; not iPhone RTT'}
                key = '|'.join(str(context[field]) for field in ('interface', 'address', 'target', 'scope'))
                if key not in self.baseline_pending:
                    future = self.baseline_executor.submit(bound_ping, context['interface'], context['address'], target)
                    self.baseline_pending[key] = (future, context)

    def snapshot(self):
        state = super().snapshot()
        state.update(source='iphone_usb', wifi_label=self.network_label, connection_transport=self.transport,
                     baselines=[dict(id=key, **value['context'], stats=value['stats'].view())
                                for key, value in self.baselines.items()],
                     capture_source=self.capture.info, clock_rejected=self.clock_rejected,
                     source_warning=self.source_warning,
                     phone_device=fresh_device(self.device),
                     phone_telemetry={'status': self.telemetry.status, 'error': self.telemetry.error,
                                      'components': self.telemetry_components, 'info': self.telemetry.info},
                     auxiliary_port443_pps=sum((flow.get('incoming_pps') or 0) + (flow.get('outgoing_pps') or 0)
                                               for flow in self.flows if flow.get('remote_port') == 443
                                               and flow.get('remote_ip') != self.selection_host),
                     note='Game packet timing is captured on the selected iPhone network. All ICMP and route measurements originate on the Mac.')
        return state

    def end_session(self):
        if self.session:
            self.session['baselines'] = self.snapshot()['baselines']
            self.session['last_phone_device'] = fresh_device(self.device)
        telemetry = getattr(self, 'telemetry', None)
        if telemetry:
            telemetry.stop()
        telemetry_stream = getattr(self, 'telemetry_stream', None)
        if telemetry_stream:
            telemetry_stream.close()
            self.telemetry_stream = None
        stream = getattr(self, 'baseline_stream', None)
        if stream:
            stream.close()
            self.baseline_stream = None
        super().end_session()

    def close(self):
        try:
            super().close()
        finally:
            self.baseline_executor.shutdown(wait=True, cancel_futures=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Monitor iPhone eFootball on Wi-Fi or USB internet from the Mac.')
    parser.add_argument('--directory', type=Path, default=DEFAULT_DIRECTORY / 'mobile')
    parser.add_argument('--network-label', default='Unlabeled connection')
    parser.add_argument('--transport', choices=['wifi', 'usb'], default='wifi')
    parser.add_argument('--udid')
    parser.add_argument('--seconds', type=float, default=0)
    parser.add_argument('--app', action='store_true')
    args = parser.parse_args(argv)
    if not args.network_label.strip() or len(args.network_label) > 100:
        parser.error('--network-label must contain 1–100 characters')
    os.umask(0o077)
    args.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (args.directory / 'monitor.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.exit(2, 'Another iPhone monitor is already running.\n')
        monitor = MobileMonitor(args.directory, args.network_label.strip(), args.udid, args.transport)
        monitor.running = True
        def stop(*_):
            monitor.stopping = True
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        if args.app:
            threading.Thread(target=read_commands, args=(monitor,), daemon=True).start()
        deadline = time.monotonic() + args.seconds if args.seconds else None
        try:
            while not monitor.stopping and (deadline is None or time.monotonic() < deadline):
                monitor.tick()
                time.sleep(.2)
        finally:
            monitor.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
