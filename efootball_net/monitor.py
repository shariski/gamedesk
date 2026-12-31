"""Session lifecycle, bounded probes, local history, and commands from the app."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import threading
import time
import uuid

from .core import (CloudRanges, FlowTracker, ProbeStats, connection_role,
                   group_connections, parse_packet, remote_allowed)
from . import controller as controller_module
from . import drill as drill_module
from . import system
from . import __version__
from .video_recording import VideoRecorder, configure as configure_video_recording
from .history import (ActivityDetector, export_csv, load_match_report, load_report,
                      set_match_mode, set_match_experience)


DEFAULT_DIRECTORY = Path.home() / 'Library/Application Support/eFootball Net'


def capture_permission_denied(error):
    text = (error or '').lower()
    return 'permission' in text or 'permitted' in text


def save_json(path, data):
    path = Path(path)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n')
    temporary.chmod(0o600)
    temporary.replace(path)


class Monitor:
    def __init__(self, directory, explicit_pid=None, auto_admin=False):
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.explicit_pid = explicit_pid
        self.auto_admin = auto_admin
        self.cloud = CloudRanges()
        self.network = self.network_snapshot()
        self.tracker = FlowTracker(self.network['addresses'], self.cloud)
        self.capture = system.Capture(self.directory / 'collector')
        self.capture_pid = None
        self.capture_attempted = False
        self.capture_admin_requested = False
        self.capture_disabled = False
        self.commands = queue.Queue()
        self.executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix='probe')
        self.probes = {}
        self.pending = {}
        self.route_future = None
        self.route = None
        self.route_context = None
        self.route_cancel = None
        self.route_counts = {}
        self.route_last = {}
        self.last_auto_trace = 0
        self.device_future = None
        self.device_context = None
        self.device = None
        self.last_device_check = 0
        self.research_revision = 0
        self.game = None
        self.session = None
        self.history = None
        self.events = None
        self.measurements = None
        self.timeline = None
        self.activity_log = None
        self.activity_detector = ActivityDetector()
        self.video_recorder = VideoRecorder(self.directory)
        self.controller = controller_module.ControllerTester(self.directory)
        self.drill = drill_module.ControllerDrill(self.directory)
        self.controller_status = {'available': False, 'error': None, 'blocked': False,
                                  'owner': None, 'message': None, 'device': None}
        self.last_controller_check = 0
        self.last_totals = None
        self.last_tick = None
        self.last_network_check = 0
        self.last_discovery = 0
        self.last_socket_check = 0
        self.last_probe = 0
        self.last_save = 0
        self.flows = []
        self.selected = None
        self.selection_host = None
        self.manual_host = None
        self.socket_flows = []
        self.rates = {'incoming_bps': 0, 'outgoing_bps': 0}
        self.error = None
        self.stopping = False
        self.running = False
        self.packet_headers_seen = 0
        self.packet_headers_parsed = 0
        self.packet_headers_truncated = 0

    def network_snapshot(self):
        return system.local_network()

    def log(self, kind, **fields):
        if self.events:
            if self.events.tell() > 16 * 1024 * 1024:
                path = Path(self.events.name)
                self.events.close()
                path.replace(path.with_name('events.previous.jsonl'))
                self.events = path.open('a', buffering=1)
            event = {'at': time.time(), 'kind': kind, **fields}
            encoded = json.dumps(event, ensure_ascii=False, allow_nan=False) + '\n'
            self.events.write(encoded)
            self.events.flush()
            if kind == 'icmp' and self.measurements:
                self.measurements.write(encoded)
                self.measurements.flush()
            elif kind == 'sample' and self.timeline:
                compact_flows = []
                for flow in event.get('flows', []):
                    compact_flows.append({key: flow.get(key) for key in (
                        'id', 'protocol', 'remote_ip', 'remote_port', 'role', 'candidate',
                        'incoming_pps', 'outgoing_pps', 'incoming_gap_p95_ms', 'incoming_gap_max_ms',
                        'connection_type', 'connection_evidence',
                        'first_seen', 'last_seen', 'interface')})
                    compact_flows[-1]['location'] = {key: flow.get('location', {}).get(key)
                                                     for key in ('provider', 'region', 'city')}
                compact = {'at': event['at'], 'kind': kind, 'selected_host': event.get('selected_host'),
                           'traffic': event.get('traffic'), 'flows': compact_flows,
                           'capture_status': self.capture.status, 'capture_health': event.get('capture_health'),
                           'network': event.get('network'), 'device': event.get('device')}
                self.timeline.write(json.dumps(compact, separators=(',', ':')) + '\n')
                self.timeline.flush()
            elif kind.startswith('activity_') and self.activity_log:
                self.activity_log.write(encoded)
                self.activity_log.flush()

    def activity_event(self, event):
        if not event or not self.session:
            return
        self.log(event['kind'], at=event['at'], activity=event['activity'])
        activity = event['activity']
        activities = self.session.setdefault('activities', [])
        activities[:] = [previous for previous in activities if previous['id'] != activity['id']]
        activities.append(activity)
        save_json(self.history / 'summary.json', self.session)

    def new_session(self, game):
        self.end_session()
        identifier = dt.datetime.now().strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex[:6]
        self.history = self.directory / 'sessions' / identifier
        self.history.mkdir(mode=0o700, parents=True)
        self.events = (self.history / 'events.jsonl').open('a', buffering=1)
        self.measurements = (self.history / 'measurements.jsonl').open('a', buffering=1)
        self.timeline = (self.history / 'timeline.jsonl').open('a', buffering=1)
        self.activity_log = (self.history / 'activity.jsonl').open('a', buffering=1)
        self.activity_detector = ActivityDetector()
        self.session = {'id': identifier, 'started_at': time.time(), 'game': game,
                        'label': 'Game session with automatically detected connection activity', 'markers': [],
                        'network': self.network, 'ended_at': None, 'data_format': 3,
                        'app_version': __version__, 'activities': []}
        self.tracker = FlowTracker(self.network['addresses'], self.cloud)
        self.probes = {}
        for future in self.pending.values():
            future.cancel()
        self.pending = {}
        self.selected = self.selection_host = self.manual_host = None
        self.route = None
        self.packet_headers_seen = 0
        self.packet_headers_parsed = 0
        self.packet_headers_truncated = 0
        self.last_totals = None
        self.device = None
        self.route_counts = {}
        self.route_last = {}
        self.error = None
        self.log('session_started', game=game)
        save_json(self.history / 'summary.json', self.session)

    def end_session(self):
        for future in self.pending.values():
            future.cancel()
        self.pending = {}
        if self.session:
            self.activity_event(self.activity_detector.finish(time.time(), 'Monitoring stopped'))
            self.session['ended_at'] = time.time()
            self.session['last_flows'] = self.flows
            self.session['probes'] = {host: probe.view() for host, probe in self.probes.items()}
            self.log('session_ended')
            save_json(self.history / 'summary.json', self.session)
        if self.events:
            self.events.close()
        for stream in (self.measurements, self.timeline, self.activity_log):
            if stream:
                stream.close()
        self.measurements = self.timeline = self.activity_log = None
        self.events = self.session = self.history = None
        self.flows = self.socket_flows = []
        self.rates = {'incoming_bps': 0, 'outgoing_bps': 0}
        self.selected = self.selection_host = self.manual_host = None
        self.probes = {}
        self.last_totals = None
        self.route = None

    def handle_commands(self):
        while True:
            try:
                command = self.commands.get_nowait()
            except queue.Empty:
                return
            action = command.get('action')
            if action == 'stop':
                self.stopping = True
            elif action == 'capture' and self.game:
                pid = self.game['pid']
                if self.capture_pid != pid:
                    self.capture.stop()
                    self.capture_pid = pid
                self.capture_disabled = False
                self.capture_attempted = True
                self.capture_admin_requested = True
                self.capture.start(pid, admin=True)
                self.log('capture_requested')
            elif action == 'capture_off':
                self.capture.stop()
                self.capture_pid = self.game['pid'] if self.game else None
                self.capture_attempted = True
                self.capture_disabled = True
            elif action == 'close_session':
                if self.game:
                    self.new_session(self.game)
                else:
                    self.end_session()
            elif action == 'controller_test' and isinstance(command.get('enabled'), bool):
                if command['enabled']:
                    self.drill.stop()
                self.controller.set_enabled(command['enabled'])
            elif action == 'controller_drill' and isinstance(command.get('enabled'), bool):
                if command['enabled']:
                    self.controller.stop()
                self.drill.set_enabled(command['enabled'])
            elif action == 'auto_record' and isinstance(command.get('enabled'), bool):
                configure_video_recording(self.directory, command['enabled'])
            elif action == 'mark' and self.session:
                marker = {'at': time.time(), 'label': str(command.get('label', 'Felt lag'))[:100],
                          'target': self.selection_host,
                          'source': str(command.get('source', 'app'))[:32]}
                if len(self.session['markers']) < 500:
                    self.session['markers'].append(marker)
                    self.log('marker', **marker)
                    save_json(self.history / 'summary.json', self.session)
            elif action == 'select':
                host = command.get('host')
                known = {flow['remote_ip'] for flow in self.flows}
                if host is None or host in known:
                    self.manual_host = host
                    self.route = None
            elif action == 'trace' and self.selection_host and self.route_future is None:
                self.request_route(self.selection_host, reason='User requested')

    def request_route(self, host, *, reason, match_id=None):
        if self.route_future is not None or not self.session or not self.history:
            return False
        if host not in {flow['remote_ip'] for flow in self.flows}:
            return False
        activity = self.activity_detector.current
        if match_id is None and activity and activity.get('host') == host:
            match_id = activity['id']
        self.route_context = {'folder': str(self.history), 'session_id': self.session['id'],
                              'match_id': match_id, 'requested_at': time.time(), 'reason': reason,
                              'network': {k: self.network.get(k) for k in ('interface', 'gateway')}}
        self.route_cancel = threading.Event()
        self.route_future = self.executor.submit(system.trace_route, host, self.route_cancel)
        self.route_context['target'] = host
        self.log('trace_requested', target=host, match_id=match_id, reason=reason)
        return True

    def finish_route(self):
        if self.route_future is None or not self.route_future.done():
            return
        context = self.route_context
        try:
            try:
                route = self.route_future.result()
            except Exception as error:
                route = {'at': time.time(), 'target': context['target'], 'status': 'error',
                         'text': str(error)[:1000], 'note': 'Route measurement did not complete.', 'hops': []}
            record = {**route, **{k: v for k, v in context.items() if k not in ('folder', 'target')},
                      'kind': 'route_snapshot', 'id': uuid.uuid4().hex}
            folder = Path(context['folder'])
            if folder.is_dir() and folder.resolve().parent == (self.directory / 'sessions').resolve():
                descriptor = os.open(folder / 'routes.jsonl', os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
                with os.fdopen(descriptor, 'a') as stream:
                    stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + '\n')
                self.research_revision += 1
            if self.session and context['session_id'] == self.session['id']:
                self.log('trace', result=record)
                if record['target'] == self.selection_host:
                    self.route = record
        except (OSError, ValueError) as error:
            self.error = f'Could not save route snapshot: {error}'
        finally:
            self.route_future = self.route_context = self.route_cancel = None

    def update_research(self, now):
        if self.device_future and self.device_future.done():
            if self.game and self.device_context == (self.session or {}).get('id'):
                try:
                    self.device = self.device_future.result()
                except Exception:
                    self.device = None
            self.device_future = None
        if self.game and self.device_future is None and now - self.last_device_check >= 5:
            self.last_device_check = now
            self.device_context = (self.session or {}).get('id')
            self.device_future = self.executor.submit(system.process_health, self.game['pid'])
        activity = self.activity_detector.current
        if not activity or self.route_future is not None:
            return
        key = activity['id']
        previous = self.route_last.get(key)
        network_key = (self.network.get('interface'), self.network.get('gateway'))
        due = previous is None or now - previous[0] >= 300 or previous[1] != network_key
        if due and self.route_counts.get(key, 0) < 4 and (not self.last_auto_trace or now - self.last_auto_trace >= 60):
            reason = 'Match detected' if previous is None else 'Network changed' if previous[1] != network_key else 'Periodic snapshot'
            if self.request_route(activity['host'], reason=reason, match_id=key):
                self.route_counts[key] = self.route_counts.get(key, 0) + 1
                self.route_last[key] = (now, network_key)
                self.last_auto_trace = now

    def update_controller(self, now):
        if now - self.last_controller_check < 1:
            return
        self.last_controller_check = now
        try:
            self.controller_status = controller_module.describe()
        except Exception as error:
            self.controller_status = {'available': False, 'error': str(error), 'blocked': False,
                                      'owner': None, 'message': None, 'device': None}

    def discover(self, now):
        if now - self.last_discovery < 2:
            return
        self.last_discovery = now
        game = system.find_game(self.explicit_pid)
        if game != self.game:
            if self.game and (not game or game['pid'] != self.game['pid']):
                self.capture.stop()
                self.capture_pid = None
                self.capture_attempted = False
                self.capture_admin_requested = False
                self.capture_disabled = False
            if game:
                self.new_session(game)
            else:
                self.end_session()
            self.game = game

    def update_sockets(self, now):
        if not self.game or now - self.last_socket_check < 2:
            return
        self.last_socket_check = now
        try:
            totals, rows = system.socket_snapshot(self.game['pid'])
            self.error = None
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            self.error = str(error)
            return
        if self.last_totals:
            previous_at, previous = self.last_totals
            duration = max(.1, now - previous_at)
            self.rates = {'incoming_bps': max(0, totals['bytes_in'] - previous['bytes_in']) / duration,
                          'outgoing_bps': max(0, totals['bytes_out'] - previous['bytes_out']) / duration}
        self.last_totals = (now, totals)
        result = []
        for row in rows:
            remote = row['endpoint']
            if not remote or not remote_allowed(remote[0]):
                continue
            result.append({'id': f"{row['protocol']}|{row['local']}|{remote[0]}|{remote[1]}",
                           'protocol': row['protocol'], 'local': row['local'],
                           'remote_ip': remote[0], 'remote_port': remote[1],
                           'location': self.cloud.lookup(remote[0]), 'source': 'macOS nettop',
                           'role': connection_role(row['protocol'], remote[0], remote[1], self.cloud.lookup(remote[0])),
                           'bytes_in': row['bytes_in'], 'bytes_out': row['bytes_out'],
                           'kernel_tcp_rtt_ms': row['kernel_tcp_rtt_ms'],
                           'incoming_pps': None, 'outgoing_pps': None, 'candidate': False,
                           'candidate_reason': 'Process socket; not identified as a match',
                           'game_loss_percent': None})
        self.socket_flows = result[:64]

    def update_capture(self):
        if not self.game:
            return
        pid = self.game['pid']
        if pid != self.capture_pid:
            self.capture.stop()
            self.capture_pid = pid
            self.capture_attempted = False
            self.capture_admin_requested = False
            self.capture_disabled = False
        if not self.capture_attempted and not self.capture_disabled:
            self.capture_attempted = True
            self.capture.start(pid, admin=False)
        for line in self.capture.poll():
            self.packet_headers_seen += 1
            if '[|' in line:
                self.packet_headers_truncated += 1
            packet = parse_packet(line)
            if packet:
                self.packet_headers_parsed += 1
                self.tracker.observe(packet)
        if (self.auto_admin and not self.capture_disabled and not self.capture_admin_requested
                and self.capture.status == 'unavailable'
                and capture_permission_denied(self.capture.error)):
            self.capture_admin_requested = True
            self.capture.start(pid, admin=True)

    def update_probes(self, now):
        for host, future in list(self.pending.items()):
            if future.done():
                try:
                    value = future.result()
                except Exception:
                    value = None
                self.probes.setdefault(host, ProbeStats()).add(time.time(), value)
                self.log('icmp', target=host, ms=value,
                         scope='gateway' if host == self.network.get('gateway') else 'destination')
                del self.pending[host]
        self.finish_route()
        if now - self.last_probe < 2 or not self.game:
            return
        self.last_probe = now
        # At most two simultaneous, numeric-only targets: selected flow and LAN
        # gateway. No scan, no blanket probing of every server or friend IP.
        targets = [self.selection_host, self.network.get('gateway')]
        for host in dict.fromkeys(host for host in targets if host):
            if host not in self.pending:
                self.pending[host] = self.executor.submit(system.ping_once, host)

    def snapshot(self):
        selected_probe = self.probes.get(self.selection_host)
        gateway_probe = self.probes.get(self.network.get('gateway'))
        capture_error = self.capture.error
        if capture_error and capture_permission_denied(capture_error):
            capture_error = 'UDP packet details require macOS permission. Basic statistics remain available.'
        return {'version': 1, 'updated_at': time.time(), 'monitor_pid': os.getpid(),
                'running': self.running, 'game': self.game, 'session': self.session,
                'network': self.network, 'traffic': self.rates,
                'capture': {'status': self.capture.status, 'error': capture_error,
                            'headers_seen': self.packet_headers_seen,
                            'headers_parsed': self.packet_headers_parsed,
                            'headers_truncated': self.packet_headers_truncated},
                'flows': self.flows, 'selected_host': self.selection_host,
                'selected_flow': self.selected,
                'probe': selected_probe.view() if selected_probe else None,
                'gateway_probe': gateway_probe.view() if gateway_probe else None,
                'route': self.route, 'tracing': self.route_future is not None,
                'error': self.error, 'cloud_ranges_updated': self.cloud.updated,
                'aws_ranges_updated': self.cloud.aws_updated,
                'research_revision': self.research_revision,
                'video_recording': self.video_recorder.snapshot(),
                'controller': {**self.controller_status, 'test': self.controller.snapshot(),
                               'drill': self.drill.snapshot()},
                'note': 'ICMP probe RTT and loss differ from game packets. Location is an IP region estimate.'}

    def tick(self):
        now = time.monotonic()
        self.handle_commands()
        if self.stopping:
            return
        if now - self.last_network_check > 15:
            self.network = self.network_snapshot()
            self.tracker.local_addresses = set(self.network['addresses'])
            self.last_network_check = now
        self.discover(now)
        self.update_controller(now)
        self.update_sockets(now)
        self.update_capture()
        captured = self.tracker.view(time.time()) if self.game else []
        keys = {(f['protocol'], f['remote_ip'], f['remote_port']) for f in captured}
        self.flows = group_connections(captured + [flow for flow in self.socket_flows
                                 if (flow['protocol'], flow['remote_ip'], flow['remote_port']) not in keys])
        for event in self.activity_detector.update(time.time(), self.flows):
            self.activity_event(event)
        self.video_recorder.tick((self.session or {}).get('id'), self.activity_detector.current)
        available = [f for f in self.flows if not f.get('last_seen') or time.time() - f['last_seen'] < 5]
        if self.manual_host:
            self.selected = next((flow for flow in available if flow['remote_ip'] == self.manual_host), None)
        else:
            # Probe only likely match UDP automatically. Login TCP/CDN endpoints
            # remain visible but never silently become the 'match server'.
            self.selected = next((flow for flow in available if flow['candidate']), None)
        host = self.selected['remote_ip'] if self.selected else None
        if host != self.selection_host:
            self.log('target_changed', target=host, automatic=self.manual_host is None)
            self.selection_host = host
            self.route = None
        self.update_probes(now)
        self.update_research(now)
        if now - self.last_save >= 1:
            state = self.snapshot()
            save_json(self.directory / 'status.json', state)
            if self.session:
                # Each individual probe is already logged once. Do not duplicate
                # the complete rolling chart in every history sample.
                compact = lambda probe: ({key: value for key, value in probe.items() if key != 'series'}
                                         if probe else None)
                self.log('sample', selected_host=self.selection_host, traffic=self.rates,
                         flows=self.flows[:16], probe=compact(state['probe']),
                         gateway_probe=compact(state['gateway_probe']), capture_health=state['capture'],
                         network={k: self.network.get(k) for k in ('interface', 'gateway')}, device=self.device)
            self.last_save = now

    def close(self):
        self.running = False
        if self.route_cancel:
            self.route_cancel.set()
        self.end_session()
        self.capture.stop()
        self.controller.close()
        self.drill.close()
        self.video_recorder.close()
        self.game = None
        save_json(self.directory / 'status.json', self.snapshot())
        self.executor.shutdown(wait=True, cancel_futures=True)
        self.finish_route()


def read_commands(monitor):
    for line in sys.stdin:
        try:
            command = json.loads(line)
            if isinstance(command, dict):
                monitor.commands.put(command)
        except ValueError:
            continue
    monitor.commands.put({'action': 'stop'})


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] == 'mobile':
        from .mobile import main as mobile_main
        return mobile_main(arguments[1:])
    parser = argparse.ArgumentParser(description='Independent eFootball connection monitor for macOS.')
    parser.add_argument('command', choices=['watch', 'status', 'history', 'doctor', 'report', 'label',
                                           'experience', 'insights', 'recording', 'controller'])
    parser.add_argument('--directory', type=Path, default=DEFAULT_DIRECTORY)
    parser.add_argument('--pid', type=int, help='A user-owned process PID for diagnostics or testing.')
    parser.add_argument('--seconds', type=float, default=0, help='CLI session duration; 0 runs until Ctrl+C.')
    parser.add_argument('--app', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--session', help='Session identifier for a historical report.')
    parser.add_argument('--match', help='Match activity identifier within the selected session.')
    parser.add_argument('--mode', choices=['Division', 'Friend Match', 'Friend / Quick Match', 'Unlabeled match'], help='Explicit game-mode label.')
    parser.add_argument('--rating', choices=['Unrated', 'Smooth', 'Slight delay', 'Heavy'])
    parser.add_argument('--onset', choices=['From start', 'Later', 'Intermittent'])
    parser.add_argument('--notes', default='', help='Optional experience notes, at most 1000 characters.')
    parser.add_argument('--output', type=Path, help='Write a historical report to this file.')
    parser.add_argument('--format', choices=['json', 'csv'], default='json')
    recording_settings = parser.add_mutually_exclusive_group()
    recording_settings.add_argument('--enable', action='store_true', help='Enable automatic local match video recording.')
    recording_settings.add_argument('--disable', action='store_true', help='Disable automatic local match video recording.')
    args = parser.parse_args(argv)
    if args.command == 'recording':
        if args.enable or args.disable:
            configure_video_recording(args.directory, args.enable)
        from .video_recording import read_json
        print(json.dumps({'enabled': read_json(args.directory / 'video-recording.json').get('enabled') is True}))
        return 0
    if args.command == 'experience':
        if not args.session or not args.match or not args.rating:
            parser.error('experience requires --session, --match, and --rating')
        try:
            set_match_experience(args.directory, args.session, args.match, args.rating, args.onset, args.notes)
        except (OSError, ValueError) as error:
            print(f'Could not save match experience: {error}', file=sys.stderr)
            return 1
        return 0
    if args.command == 'insights':
        from .research import build_insights
        if args.format != 'json':
            parser.error('insights exports JSON; filtered CSV export is available in the app')
        os.umask(0o077)
        report = build_insights(args.directory)
        if args.output:
            save_json(args.output, report)
        else:
            print(json.dumps(report, ensure_ascii=False, allow_nan=False))
        return 0
    if args.command == 'label':
        if not args.session or not args.match or not args.mode:
            parser.error('label requires --session, --match, and --mode')
        try:
            set_match_mode(args.directory, args.session, args.match, args.mode)
        except (OSError, ValueError) as error:
            print(f'Could not update match label: {error}', file=sys.stderr)
            return 1
        return 0
    if args.command == 'report':
        if not args.session:
            parser.error('report requires --session')
        try:
            report = (load_match_report(args.directory, args.session, args.match) if args.match
                      else load_report(args.directory, args.session))
            if args.output:
                os.umask(0o077)
                if args.format == 'csv':
                    args.output.write_text(export_csv(report))
                    args.output.chmod(0o600)
                else:
                    save_json(args.output, report)
            elif args.format == 'csv':
                print(export_csv(report), end='')
            else:
                print(json.dumps(report, ensure_ascii=False, allow_nan=False))
        except (OSError, ValueError) as error:
            print(f'Could not read historical session: {error}', file=sys.stderr)
            return 1
        return 0
    if args.command == 'doctor':
        game = system.find_game(args.pid)
        print(json.dumps({'network': system.local_network(), 'game': game,
                          'tools': {path: Path(path).exists() for path in
                                    ['/usr/bin/nettop', '/usr/sbin/tcpdump', '/sbin/ping']},
                          'cloud_ranges_updated': CloudRanges().updated,
                          'capture_note': 'BPF access may require administrator permission when packet details are enabled.'},
                         ensure_ascii=False, indent=2))
        return 0
    if args.command == 'status':
        path = args.directory / 'status.json'
        if not path.exists():
            print('The monitor has not been started.')
            return 1
        state = json.loads(path.read_text())
        if time.time() - state.get('updated_at', 0) > 10:
            state['running'] = False
            state['stale'] = True
        print(json.dumps(state, ensure_ascii=False, indent=2))
        return 0
    if args.command == 'history':
        for path in sorted((args.directory / 'sessions').glob('*/summary.json'), reverse=True)[:50]:
            data = json.loads(path.read_text())
            print(json.dumps({'id': data['id'], 'started_at': data['started_at'],
                              'ended_at': data.get('ended_at'), 'markers': len(data.get('markers', [])),
                              'path': str(path.parent)}, ensure_ascii=False))
        return 0
    if args.command == 'controller':
        if not args.seconds:
            print(json.dumps(controller_module.describe(), ensure_ascii=False, allow_nan=False))
            return 0
        args.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        tester = controller_module.ControllerTester(args.directory)
        tester.start()
        try:
            deadline = time.monotonic() + args.seconds
            while time.monotonic() < deadline:
                time.sleep(.1)
            print(json.dumps(tester.snapshot(), ensure_ascii=False, allow_nan=False))
        finally:
            tester.close()
        return 0
    os.umask(0o077)
    args.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (args.directory / 'monitor.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('Another monitor is already running.', file=sys.stderr)
            return 2
        monitor = Monitor(args.directory, args.pid, auto_admin=args.app)
        monitor.running = True
        def stop(*_):
            monitor.stopping = True
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        if args.app:
            threading.Thread(target=read_commands, args=(monitor,), daemon=True).start()
        deadline = time.monotonic() + args.seconds if args.seconds else None
        if not args.app:
            print(f'Monitor started. Status: {args.directory / "status.json"}. Ctrl+C to stop.', flush=True)
        try:
            while not monitor.stopping and (deadline is None or time.monotonic() < deadline):
                monitor.tick()
                time.sleep(.2)
        finally:
            monitor.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
