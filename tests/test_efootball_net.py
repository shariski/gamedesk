import io
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

from efootball_net.core import (CloudRanges, FlowTracker, Packet, ProbeStats, endpoint,
                               group_connections, parse_nettop, parse_packet, percentile)
from efootball_net.monitor import Monitor
from efootball_net.system import Capture, capture_arguments, find_game, ping_once


class ScriptedCapture:
    def __init__(self, direct_succeeds=False):
        self.calls = []
        self.status = 'off'
        self.error = None
        self.direct_succeeds = direct_succeeds
        self.pending = None

    def start(self, pid, admin=False):
        if self.status in ('starting', 'running'):
            return
        self.calls.append((pid, admin))
        self.error = None
        self.status = 'starting'
        self.pending = admin

    def poll(self):
        if self.pending is None:
            return []
        admin = self.pending
        self.pending = None
        if not admin and self.direct_succeeds:
            self.status = 'running'
        elif admin:
            self.status = 'unavailable'
            self.error = 'Packet capture permission was canceled.'
        else:
            self.status = 'unavailable'
            self.error = 'tcpdump: BIOCSETIF: Operation not permitted'
        return []

    def stop(self):
        self.pending = None
        self.status = 'off'
        self.error = None


class NetworkParsingTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'darwin', 'Exercises the actual Apple tcpdump formatter')
    def test_pktap_metadata_fits_capture_limit_and_transport_ports_survive(self):
        # A valid extended v1 PKTAP header is already larger than the old 192
        # byte snapshot. Its reported length must precede Ethernet/IP/UDP.
        metadata = bytearray(200)
        struct.pack_into('<III', metadata, 0, 200, 1, 1)
        metadata[12:16] = b'en0\0'
        struct.pack_into('<IIIIi', metadata, 36, 2, 2, 14, 0, 123)
        metadata[56:61] = b'game\0'
        udp = struct.pack('!HHHH', 5730, 5500, 12, 0) + b'test'
        ip = struct.pack('!BBHHHBBH4s4s', 0x45, 0, 32, 0, 0, 64, 17, 0,
                         socket.inet_aton('192.168.1.16'), socket.inet_aton('34.50.64.1'))
        frame = bytes(metadata) + bytes.fromhex('0000000000010000000000020800') + ip + udp
        args = capture_arguments(123)
        actual_limit = int(args[args.index('-s') + 1])
        with tempfile.TemporaryDirectory() as folder:
            outputs = {}
            for limit in [192, actual_limit]:
                captured = frame[:limit]
                path = Path(folder) / f'{limit}.pcap'
                path.write_bytes(struct.pack('<IHHIIII', 0xa1b2c3d4, 2, 4, 0, 0, limit, 149)
                                 + struct.pack('<IIII', 1794200000, 123456, len(captured), len(frame))
                                 + captured)
                result = subprocess.run(['/usr/sbin/tcpdump', '-r', str(path), '-nn', '-tt',
                                         '-q', '-k', 'NPDI'], capture_output=True, text=True, check=True)
                outputs[limit] = result.stdout
            self.assertIn('[|pktap]', outputs[192])
            packet = parse_packet(outputs[actual_limit])
            self.assertIsNotNone(packet)
            self.assertEqual(packet.destination, ('34.50.64.1', 5500))
            self.assertEqual(packet.length, 4)

    def test_aws_regions_and_global_cdn_do_not_claim_a_match_server(self):
        with tempfile.TemporaryDirectory() as folder:
            google = Path(folder) / 'google.json'
            aws = Path(folder) / 'aws.json'
            google.write_text('{"prefixes": []}')
            aws.write_text(json.dumps({'createDate': 'test', 'prefixes': [
                {'prefix': '54.184.0.0/13', 'region': 'us-west-2', 'services': ['EC2']},
                {'prefix': '13.35.0.0/16', 'region': 'GLOBAL', 'services': ['CLOUDFRONT']}]}))
            ranges = CloudRanges(google, aws)
            self.assertEqual(ranges.lookup('54.190.64.166')['city'], 'Oregon')
            self.assertEqual(ranges.lookup('13.35.0.170')['city'], 'Global edge network')
            self.assertEqual(ranges.lookup('100.100.100.100')['provider'], 'Tailscale DNS')
            self.assertIn('does not establish', ranges.lookup('54.190.64.166')['confidence'])

    def test_duplicate_remote_endpoints_group_local_sockets(self):
        tracker = FlowTracker({'192.168.1.16'})
        for port in [5000, 5001]:
            tracker.observe(Packet(1000, ('192.168.1.16', port), ('100.100.100.100', 53), 'UDP', 20))
        grouped = group_connections(tracker.view(1001))
        self.assertEqual(len(grouped), 1)
        self.assertEqual(grouped[0]['role'], 'DNS')
        self.assertEqual(grouped[0]['connection_count'], 2)
        self.assertEqual(grouped[0]['packets_out'], 2)
        self.assertEqual(len(grouped[0]['local_endpoints']), 2)

    def test_unconnected_udp_is_preserved_without_inventing_remote(self):
        totals, flows = parse_nettop(',bytes_in,bytes_out,rtt_avg,\n'
            'eFootball.exe.123,12000,9000,,\n'
            'udp4 *:5730<->*:*,10000,8000,,\n'
            'tcp4 192.168.1.16:50100<->34.50.64.1:443,2000,1000,12.50 ms,\n')
        self.assertEqual(totals['bytes_in'], 12000)
        self.assertIsNone(flows[0]['endpoint'])
        self.assertEqual(flows[1]['endpoint'], ('34.50.64.1', 443))
        self.assertEqual(flows[1]['kernel_tcp_rtt_ms'], 12.5)

    def test_latest_nettop_snapshot_and_ipv6(self):
        text = ',bytes_in,bytes_out,rtt_avg,\ngame.4,1,2,,\n' \
               ',bytes_in,bytes_out,rtt_avg,\ngame.4,30,50,,\n' \
               'udp6 2404:c0::16.12345<->2606:4700:4700::1111.53,30,50,,\n'
        totals, flows = parse_nettop(text)
        self.assertEqual(totals['bytes_out'], 50)
        self.assertEqual(flows[0]['endpoint'], ('2606:4700:4700::1111', 53))

    def test_endpoint_rejects_wildcards_names_and_invalid_ports(self):
        for text in ['*:*', '*.*', 'example.com:443', '1.1.1.1:0', '1.1.1.1:65536']:
            self.assertIsNone(endpoint(text), text)
        self.assertEqual(endpoint('[2001:db8::1]:5730'), ('2001:db8::1', 5730))

    def test_packet_headers_with_and_without_apple_metadata(self):
        packet = parse_packet('1794200000.123456 (en0, proc eFootball.exe:123, out) '
                              'IP 192.168.1.16.5730 > 34.50.64.1.5500: UDP, length 42')
        self.assertEqual(packet.source, ('192.168.1.16', 5730))
        self.assertEqual(packet.direction, 'out')
        self.assertEqual(packet.interface, 'en0')
        self.assertEqual(packet.length, 42)
        packet = parse_packet('1794200001.200000 IP6 2001:db8::2.5730 > '
                              '2001:db8::1.5500: UDP, length 32')
        self.assertEqual(packet.protocol, 'UDP')
        self.assertEqual(packet.destination, ('2001:db8::1', 5500))
        self.assertIsNone(parse_packet('tcpdump: listening on pktap'))
        self.assertIsNone(parse_packet('1794200001.20 IP 1.1.1.1 > 192.168.1.16: ICMP echo reply'))

    def test_tcp_quiet_output_is_not_udp(self):
        packet = parse_packet('1794200001.123 IP 1.1.1.1.443 > 192.168.1.16.5000: tcp 100')
        self.assertEqual(packet.protocol, 'TCP')
        self.assertEqual(packet.length, 100)

    def test_cloud_uses_longest_prefix_and_handles_unavailable_data(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'ranges.json'
            path.write_text(json.dumps({'creationTime': 'test', 'prefixes': [
                {'ipv4Prefix': '34.0.0.0/8', 'scope': 'global'},
                {'ipv4Prefix': '34.50.64.0/18', 'scope': 'asia-southeast2'}]}))
            cloud = CloudRanges(path)
            self.assertEqual(cloud.lookup('34.50.64.1')['city'], 'Jakarta')
            self.assertIsNone(cloud.lookup('1.1.1.1')['city'])
            self.assertEqual(cloud.lookup('192.168.1.1')['provider'], 'Local / private')
            self.assertEqual(CloudRanges(Path(folder) / 'missing').entries, [])


class MeasurementTests(unittest.TestCase):
    def test_p2p_inference_requires_shared_nat_traversal_socket_not_just_unknown_provider(self):
        local, peer = ('2404:c0:1::1234', 5000), ('2404:c0::1234', 5500)
        tracker = FlowTracker({local[0]})
        for i in range(301):
            at = 1000 + i / 50
            tracker.observe(Packet(at, local, peer, 'UDP', 20))
            tracker.observe(Packet(at + .005, peer, local, 'UDP', 20))
        result = next(f for f in tracker.view(1006.01) if f['remote_ip'] == peer[0])
        self.assertTrue(result['candidate'])
        self.assertEqual(result['connection_type'], 'unknown')
        tracker.observe(Packet(1006, (local[0], 6000), ('34.50.64.2', 3478), 'UDP', 20))
        result = next(f for f in tracker.view(1006.01) if f['remote_ip'] == peer[0])
        self.assertEqual(result['connection_type'], 'unknown')
        tracker.observe(Packet(1006, local, ('34.50.64.2', 3478), 'UDP', 20))
        result = next(f for f in tracker.view(1006.01) if f['remote_ip'] == peer[0])
        self.assertEqual(result['connection_type'], 'likely_p2p')
        self.assertTrue(result['connection_evidence'])

    def test_known_cloud_destination_does_not_become_p2p_from_nat_traversal(self):
        tracker = FlowTracker({'192.168.1.16'})
        local, server = ('192.168.1.16', 5000), ('34.50.64.1', 5735)
        for i in range(301):
            at = 1000 + i / 50
            tracker.observe(Packet(at, local, server, 'UDP', 20))
            tracker.observe(Packet(at + .005, server, local, 'UDP', 20))
        tracker.observe(Packet(1006, local, ('54.64.79.140', 3478), 'UDP', 20))
        result = next(f for f in tracker.view(1006.01) if f['remote_ip'] == server[0])
        self.assertEqual(result['connection_type'], 'likely_client_server')

    def test_busy_dns_cannot_become_a_match_candidate(self):
        tracker = FlowTracker({'192.168.1.16'})
        for i in range(301):
            at = 1000 + i / 50
            tracker.observe(Packet(at, ('192.168.1.16', 5000), ('100.100.100.100', 53), 'UDP', 20))
            tracker.observe(Packet(at + .005, ('100.100.100.100', 53), ('192.168.1.16', 5000), 'UDP', 20))
        flow = tracker.view(1006.01)[0]
        self.assertFalse(flow['candidate'])
        self.assertEqual(flow['role'], 'DNS')

    def test_probe_timeout_is_not_zero_latency_and_does_not_create_jitter_pair(self):
        probe = ProbeStats()
        for at, value in [(1, 10), (2, 20), (3, None), (4, 100)]:
            probe.add(at, value)
        view = probe.view()
        self.assertEqual(view['median_ms'], 20)
        self.assertEqual(view['unanswered_percent'], 25)
        self.assertEqual(view['rtt_variation_ms'], 10)
        self.assertEqual(view['samples'], 4)
        self.assertEqual(percentile([10, 20, 100], 95), 92)

    def test_probe_window_bounded_and_no_response_has_no_rtt(self):
        probe = ProbeStats()
        for i in range(130):
            probe.add(i, None)
        self.assertEqual(probe.view()['samples'], 120)
        self.assertIsNone(probe.view()['median_ms'])
        self.assertEqual(probe.view()['unanswered_percent'], 100)

    def test_candidate_needs_sustained_bidirectional_udp_and_expires(self):
        tracker = FlowTracker({'192.168.1.16'})
        for i in range(301):
            at = 1000 + i / 50
            tracker.observe(Packet(at, ('192.168.1.16', 5000), ('34.50.64.1', 5500), 'UDP', 20))
            tracker.observe(Packet(at + .005, ('34.50.64.1', 5500), ('192.168.1.16', 5000), 'UDP', 20))
        flow = tracker.view(1006.01)[0]
        self.assertTrue(flow['candidate'])
        self.assertAlmostEqual(flow['incoming_gap_p95_ms'], 20, places=5)
        self.assertIsNone(flow['game_loss_percent'])
        self.assertFalse(tracker.view(1010)[0]['candidate'])
        self.assertEqual(tracker.view(1070), [])

    def test_sparse_checks_and_tcp_cannot_become_match_candidates(self):
        tracker = FlowTracker({'192.168.1.16'})
        for i in range(10):
            for protocol in ['TCP', 'UDP']:
                tracker.observe(Packet(1000 + i, ('192.168.1.16', 5000), ('34.50.64.1', 5500), protocol, 20))
                tracker.observe(Packet(1000.1 + i, ('34.50.64.1', 5500), ('192.168.1.16', 5000), protocol, 20))
        self.assertFalse(any(flow['candidate'] for flow in tracker.view(1009.2)))

    def test_tunnel_observation_does_not_double_count(self):
        tracker = FlowTracker({'192.168.1.16'})
        tracker.observe(Packet(1, ('192.168.1.16', 5000), ('34.50.64.1', 5500), 'UDP', 20, 'out', 'utun1'))
        tracker.observe(Packet(1.001, ('192.168.1.16', 5000), ('34.50.64.1', 5500), 'UDP', 20, 'out', 'en0'))
        self.assertEqual(tracker.view(2)[0]['packets_out'], 1)


class SystemBoundaryTests(unittest.TestCase):
    @patch('efootball_net.system.process_table')
    def test_discovery_ignores_steam_and_other_users(self, table):
        table.return_value = [(1, os.getuid(), '/Steam/steam_osx'),
                              (2, 0, '/wine/eFootball.exe'),
                              (3, os.getuid(), '/wine/eFootball.exe')]
        self.assertEqual(find_game()['pid'], 3)
        self.assertIsNone(find_game(2))

    def test_capture_scope_is_numeric_pid_and_system_binary_only(self):
        args = capture_arguments(123)
        self.assertEqual(args[0], '/usr/sbin/tcpdump')
        self.assertEqual(args[args.index('-Q') + 1], 'pid=123 or epid=123')
        self.assertIn('-Z', args)
        self.assertNotIn('-w', args)
        self.assertNotIn('-A', args)
        self.assertNotIn('-X', args)

    @patch('efootball_net.system.os.kill')
    def test_stop_collects_a_completed_authorization_before_killing_collector(self, kill):
        with tempfile.TemporaryDirectory() as folder:
            capture = Capture(folder)
            prompt = MagicMock()
            prompt.poll.return_value = 0
            prompt.returncode = 0
            prompt.communicate.return_value = ('12345\n', '')
            capture.prompt = prompt
            capture.stop()
            self.assertEqual(kill.call_args.args[0], 12345)
            self.assertIsNone(capture.pid)
            self.assertIsNone(capture.prompt)

    @patch('efootball_net.system.run')
    def test_ping_parses_replies_and_rejects_shell_text(self, run):
        run.return_value = MagicMock(returncode=0, stdout='64 bytes: icmp_seq=0 ttl=57 time=12.425 ms')
        self.assertEqual(ping_once('1.1.1.1'), 12.425)
        with self.assertRaises(ValueError):
            ping_once('1.1.1.1; whoami')
        self.assertEqual(run.call_count, 1)

    @patch('efootball_net.system.local_network', return_value={
        'interface': 'en0', 'gateway': '192.168.1.1', 'addresses': ['192.168.1.16']})
    def test_session_markers_and_cleanup_persist_without_recording_dependencies(self, _):
        with tempfile.TemporaryDirectory() as folder:
            monitor = Monitor(folder)
            monitor.new_session({'pid': 123, 'name': 'eFootball.exe'})
            monitor.game = {'pid': 123, 'name': 'eFootball.exe'}
            monitor.commands.put({'action': 'mark', 'label': 'Felt lag'})
            monitor.handle_commands()
            self.assertEqual(len(monitor.session['markers']), 1)
            summary = monitor.history / 'summary.json'
            monitor.close()
            self.assertIsNotNone(json.loads(summary.read_text())['ended_at'])
            status = json.loads((Path(folder) / 'status.json').read_text())
            self.assertFalse(status['running'])
            self.assertIsNone(status['selected_host'])
            self.assertEqual(os.stat(summary).st_mode & 0o777, 0o600)

    @patch('efootball_net.system.local_network', return_value={
        'interface': 'en0', 'gateway': '192.168.1.1', 'addresses': ['192.168.1.16']})
    def test_mark_stores_source_and_keeps_existing_fields(self, _):
        with tempfile.TemporaryDirectory() as folder:
            monitor = Monitor(folder)
            monitor.new_session({'pid': 123, 'name': 'eFootball.exe'})
            monitor.game = {'pid': 123, 'name': 'eFootball.exe'}
            monitor.commands.put({'action': 'mark', 'label': 'Clip', 'source': 'controller'})
            monitor.commands.put({'action': 'mark', 'label': 'Felt lag'})
            monitor.handle_commands()
            markers = monitor.session['markers']
            self.assertEqual([m['label'] for m in markers], ['Clip', 'Felt lag'])
            self.assertEqual(markers[0]['source'], 'controller')
            self.assertEqual(markers[1]['source'], 'app')
            self.assertIn('target', markers[0])
            self.assertIsInstance(markers[0]['at'], float)
            monitor.close()

    @patch('efootball_net.system.local_network', return_value={
        'interface': 'en0', 'gateway': '192.168.1.1', 'addresses': ['192.168.1.16']})
    def test_close_session_command_ends_current_session_and_starts_a_new_one(self, _):
        with tempfile.TemporaryDirectory() as folder:
            monitor = Monitor(folder)
            game = {'pid': 123, 'name': 'eFootball.exe'}
            monitor.game = game
            monitor.new_session(game)
            previous_id = monitor.session['id']
            previous_summary = monitor.history / 'summary.json'
            monitor.capture_pid = game['pid']
            monitor.capture_attempted = True
            monitor.capture_admin_requested = True
            monitor.capture_disabled = True
            with patch.object(monitor.capture, 'stop') as stop:
                monitor.commands.put({'action': 'close_session'})
                monitor.handle_commands()
                stop.assert_not_called()
            self.assertEqual(monitor.capture_pid, game['pid'])
            self.assertTrue(monitor.capture_attempted)
            self.assertTrue(monitor.capture_admin_requested)
            self.assertTrue(monitor.capture_disabled)
            self.assertIsNotNone(json.loads(previous_summary.read_text())['ended_at'])
            self.assertNotEqual(monitor.session['id'], previous_id)
            self.assertEqual(monitor.game, game)
            self.assertEqual(monitor.session['game'], game)
            self.assertIsNone(monitor.session['ended_at'])
            self.assertNotEqual(monitor.history.parent, previous_summary.parent)
            monitor.close()

    @patch('efootball_net.system.local_network', return_value={
        'interface': 'en0', 'gateway': '192.168.1.1', 'addresses': ['192.168.1.16']})
    def test_discover_stops_and_resets_capture_when_game_changes_or_exits(self, _):
        with tempfile.TemporaryDirectory() as folder:
            monitor = Monitor(folder)
            old = {'pid': 123, 'name': 'eFootball.exe'}
            monitor.game = old
            monitor.new_session(old)
            monitor.capture_pid = 123
            monitor.capture_attempted = True
            monitor.capture_admin_requested = True
            monitor.capture_disabled = True
            new = {'pid': 456, 'name': 'eFootball.exe'}
            now = time.monotonic() + 10
            monitor.last_discovery = now - 10
            with patch.object(monitor.capture, 'stop') as stop, \
                 patch('efootball_net.monitor.system.find_game', return_value=new):
                monitor.discover(now)
                stop.assert_called_once()
            self.assertEqual(monitor.game, new)
            self.assertEqual(monitor.session['game'], new)
            self.assertIsNone(monitor.capture_pid)
            self.assertFalse(monitor.capture_attempted)
            self.assertFalse(monitor.capture_admin_requested)
            self.assertFalse(monitor.capture_disabled)
            now += 10
            monitor.last_discovery = now - 10
            with patch.object(monitor.capture, 'stop') as stop, \
                 patch('efootball_net.monitor.system.find_game', return_value=None):
                monitor.discover(now)
                stop.assert_called()
            self.assertIsNone(monitor.game)
            self.assertIsNone(monitor.session)
            monitor.close()

    @patch('efootball_net.system.local_network', return_value={
        'interface': 'en0', 'gateway': '192.168.1.1', 'addresses': ['192.168.1.16']})
    def test_close_stops_capture(self, _):
        with tempfile.TemporaryDirectory() as folder:
            monitor = Monitor(folder)
            game = {'pid': 123, 'name': 'eFootball.exe'}
            monitor.game = game
            monitor.new_session(game)
            with patch.object(monitor.capture, 'stop') as stop:
                monitor.end_session()
                stop.assert_not_called()
                monitor.close()
                stop.assert_called_once()

    @patch('efootball_net.system.local_network', return_value={
        'interface': 'en0', 'gateway': '192.168.1.1', 'addresses': ['192.168.1.16']})
    def test_new_game_auto_prompts_once_then_manual_retry(self, _):
        with tempfile.TemporaryDirectory() as folder:
            monitor = Monitor(folder, auto_admin=True)
            monitor.capture = ScriptedCapture()
            game = {'pid': 123, 'name': 'eFootball.exe'}
            monitor.game = game
            monitor.new_session(game)
            monitor.update_capture()
            self.assertEqual(monitor.capture.calls, [(123, False), (123, True)])
            self.assertTrue(monitor.capture_admin_requested)
            monitor.commands.put({'action': 'capture'})
            monitor.handle_commands()
            self.assertEqual(monitor.capture.calls, [(123, False), (123, True)])
            monitor.update_capture()
            self.assertEqual(monitor.capture.calls, [(123, False), (123, True)])
            monitor.commands.put({'action': 'capture'})
            monitor.handle_commands()
            self.assertEqual(monitor.capture.calls[-1], (123, True))
            self.assertEqual(len(monitor.capture.calls), 3)
            monitor.close()

    @patch('efootball_net.system.local_network', return_value={
        'interface': 'en0', 'gateway': '192.168.1.1', 'addresses': ['192.168.1.16']})
    def test_direct_capture_success_does_not_request_admin(self, _):
        with tempfile.TemporaryDirectory() as folder:
            monitor = Monitor(folder)
            monitor.capture = ScriptedCapture(direct_succeeds=True)
            game = {'pid': 123, 'name': 'eFootball.exe'}
            monitor.game = game
            monitor.new_session(game)
            monitor.update_capture()
            self.assertEqual(monitor.capture.calls, [(123, False)])
            self.assertEqual(monitor.capture.status, 'running')
            monitor.close()

    @patch('efootball_net.system.local_network', return_value={
        'interface': 'en0', 'gateway': '192.168.1.1', 'addresses': ['192.168.1.16']})
    def test_without_app_context_does_not_auto_prompt_admin(self, _):
        with tempfile.TemporaryDirectory() as folder:
            monitor = Monitor(folder)
            monitor.capture = ScriptedCapture()
            game = {'pid': 123, 'name': 'eFootball.exe'}
            monitor.game = game
            monitor.new_session(game)
            monitor.update_capture()
            self.assertEqual(monitor.capture.calls, [(123, False)])
            self.assertFalse(monitor.capture_admin_requested)
            monitor.close()

    @patch('efootball_net.system.local_network', return_value={
        'interface': 'en0', 'gateway': '192.168.1.1', 'addresses': ['192.168.1.16']})
    def test_disabled_capture_survives_session_split_and_resets_for_new_game(self, _):
        with tempfile.TemporaryDirectory() as folder:
            monitor = Monitor(folder, auto_admin=True)
            monitor.capture = ScriptedCapture()
            game = {'pid': 123, 'name': 'eFootball.exe'}
            monitor.game = game
            monitor.new_session(game)
            monitor.commands.put({'action': 'capture_off'})
            monitor.handle_commands()
            self.assertTrue(monitor.capture_disabled)
            monitor.update_capture()
            self.assertEqual(monitor.capture.calls, [])
            monitor.commands.put({'action': 'close_session'})
            monitor.handle_commands()
            monitor.update_capture()
            self.assertEqual(monitor.capture.calls, [])
            new_game = {'pid': 456, 'name': 'eFootball.exe'}
            now = time.monotonic() + 10
            monitor.last_discovery = now - 10
            with patch('efootball_net.monitor.system.find_game', return_value=new_game):
                monitor.discover(now)
            monitor.update_capture()
            self.assertEqual(monitor.capture.calls, [(456, False), (456, True)])
            monitor.close()

    def test_native_app_has_no_stale_resume_capture_command(self):
        source = (Path(__file__).resolve().parents[1] / 'macos/efootball-net.swift').read_text()
        self.assertNotIn('resumePacketDetails', source)
        self.assertNotIn('send("capture")', source)

    @patch('efootball_net.system.local_network', return_value={
        'interface': 'en0', 'gateway': None, 'addresses': ['192.168.1.16']})
    def test_arbitrary_unobserved_host_cannot_be_selected(self, _):
        with tempfile.TemporaryDirectory() as folder:
            monitor = Monitor(folder)
            monitor.commands.put({'action': 'select', 'host': '1.1.1.1'})
            monitor.handle_commands()
            self.assertIsNone(monitor.manual_host)
            monitor.close()


if __name__ == '__main__':
    unittest.main()
