import json
import ipaddress
from pathlib import Path
import socket
import struct
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch, MagicMock

from efootball_net.ios_capture import packet_record, parse_tethered_network, source_mismatch, transport_header
from efootball_net.mobile import MobileMonitor, bound_ping
from efootball_net.history import load_report


def ipv4_frame(source='192.168.1.5', destination='34.50.64.1', protocol=17, fragmented=False):
    transport = struct.pack('!HHHH', 5730, 5735, 12, 0) + b'test'
    if protocol == 6:
        transport = struct.pack('!HHIIBBHHH', 5730, 443, 0, 0, 0x50, 0x10, 0, 0, 0) + b'test'
    ip = struct.pack('!BBHHHBBH4s4s', 0x45, 0, 20 + len(transport), 0,
                     0x2000 if fragmented else 0, 64, protocol, 0,
                     socket.inet_aton(source), socket.inet_aton(destination))
    return bytes.fromhex('0000000000010000000000020800') + ip + transport


class MobileHeaderTests(unittest.TestCase):
    def packet(self, **changes):
        fields = dict(comm='PESmobile', ecomm='', interface_name='en', unit=0, io=1,
                      data=ipv4_frame(), seconds=1794814090, microseconds=123456, pid=321)
        return SimpleNamespace(**(fields | changes))

    def test_ipv4_udp_and_tcp_metadata_excludes_payload(self):
        for protocol in (6, 17):
            header = transport_header(ipv4_frame(protocol=protocol))
            self.assertEqual(header['source'], ['192.168.1.5', 5730])
            self.assertEqual(header['length'], 4)
            self.assertEqual(header['protocol'], 'UDP' if protocol == 17 else 'TCP')
            self.assertNotIn('test', json.dumps(header))

    def test_original_device_timestamp_and_direction_survive_usb_delivery(self):
        record = packet_record(self.packet(), 'PESmobile')
        self.assertAlmostEqual(record['at'], 1794814090.123456)
        self.assertEqual(record['direction'], 'out')
        self.assertEqual(packet_record(self.packet(io=16), 'PESmobile')['direction'], 'in')
        self.assertNotIn('data', record)

    def test_effective_process_is_supported_and_other_apps_and_interfaces_are_excluded(self):
        self.assertIsNotNone(packet_record(self.packet(comm='nsurlsessiond', ecomm='PESmobile'), 'PESmobile'))
        for packet in (self.packet(comm='MobileSafari'), self.packet(unit=2),
                       self.packet(interface_name='pdp_ip'), self.packet(io=0), self.packet(io=17), self.packet(seconds=0)):
            self.assertIsNone(packet_record(packet, 'PESmobile'))

    def test_truncation_fragments_and_malformed_lengths_are_rejected(self):
        frame = ipv4_frame()
        for size in (0, 13, 25, 33, 41):
            self.assertIsNone(transport_header(frame[:size]))
        self.assertIsNone(transport_header(ipv4_frame(fragmented=True)))
        bad = bytearray(frame)
        bad[38:40] = b'\xff\xff'
        self.assertIsNone(transport_header(bad))

    def test_snaplen_truncation_does_not_change_declared_udp_payload_size(self):
        self.assertEqual(transport_header(ipv4_frame()[:-4])['length'], 4)

    def test_ipv6_extension_header_and_vlan(self):
        udp = struct.pack('!HHHH', 5730, 5735, 12, 0) + b'test'
        extension = bytes([17, 0]) + b'\0' * 6
        ip = struct.pack('!IHBB16s16s', 6 << 28, len(extension + udp), 0, 64,
                         socket.inet_pton(socket.AF_INET6, '2404:c0::5'),
                         socket.inet_pton(socket.AF_INET6, '2606:4700::1'))
        ethernet = bytes.fromhex('0000000000010000000000028100000186dd')
        header = transport_header(ethernet + ip + extension + udp)
        self.assertEqual(header['destination'], ['2606:4700::1', 5735])
        self.assertEqual(header['length'], 4)

    def test_mac_probe_explicitly_binds_interface_and_source_address(self):
        with patch('efootball_net.mobile.system.run', return_value=SimpleNamespace(returncode=0, stdout='time=7.4 ms')) as run:
            self.assertEqual(bound_ping('en1', '192.168.1.8', '192.168.1.1'), 7.4)
        arguments = run.call_args.args[0]
        self.assertEqual(arguments[arguments.index('-b') + 1], 'en1')
        self.assertEqual(arguments[arguments.index('-S') + 1], '192.168.1.8')

    def test_usb_transport_keeps_cable_subnet_and_excludes_wifi_and_other_apps(self):
        network = ipaddress.IPv4Network('192.168.234.0/24')
        packet = self.packet(unit=2, data=ipv4_frame('192.168.234.2', '34.101.227.186'))
        record = packet_record(packet, 'PESmobile', 'usb', network)
        self.assertEqual(record['interface'], 'en2')
        self.assertEqual(record['source'][0], '192.168.234.2')
        self.assertEqual(record['transport'], 'usb')
        self.assertIsNone(packet_record(packet, 'PESmobile'))
        self.assertIsNone(packet_record(self.packet(), 'PESmobile', 'usb', network))
        self.assertIsNone(packet_record(self.packet(comm='MobileSafari', unit=2), 'PESmobile', 'usb', network))
        self.assertIsNone(packet_record(packet, 'PESmobile', 'usb'))

    def test_actual_usb_game_traffic_warns_instead_of_silently_waiting_in_wifi_mode(self):
        network = ipaddress.IPv4Network('192.168.234.0/24')
        packet = self.packet(unit=2, data=ipv4_frame('192.168.234.2', '43.218.15.254'))
        self.assertIsNone(packet_record(packet, 'PESmobile', 'wifi', network))
        warning = source_mismatch(packet, 'PESmobile', 'wifi', network)
        self.assertEqual(warning['observed_transport'], 'usb')
        self.assertEqual(warning['observed_interface'], 'en2')
        self.assertIn('USB internet from Mac', warning['message'])
        self.assertIsNone(source_mismatch(packet, 'PESmobile', 'usb', network))

    def test_wrong_source_warning_requires_attributed_game_udp_not_background_https(self):
        network = ipaddress.IPv4Network('192.168.234.0/24')
        self.assertIsNone(source_mismatch(self.packet(comm='MobileSafari', unit=2), 'PESmobile', 'wifi', network))
        self.assertIsNone(source_mismatch(self.packet(unit=2, data=ipv4_frame(protocol=6)), 'PESmobile', 'wifi', network))
        self.assertIsNone(source_mismatch(self.packet(), 'PESmobile', 'wifi', network))

    def usb_status(self):
        return {'Active': True, 'Primary Interface': {'Wired': True, 'IP Address': '192.168.1.16'},
                'Device Roster': [{'Bridged': True, 'Paired': True, 'Checked In': True}]}

    def usb_interfaces(self):
        return ('en0: flags=UP\n\tinet 192.168.1.16 netmask 0xffffff00\n\tstatus: active\n'
                'bridge0: flags=UP\n\tmember: en2\n\tstatus: inactive\n'
                'bridge100: flags=UP\n\tinet 192.168.234.1 netmask 0xffffff00\n'
                '\tmember: en11\n\tstatus: active\n')

    def test_usb_subnet_is_discovered_from_active_apple_sharing_and_bridge(self):
        network = parse_tethered_network(self.usb_status(), self.usb_interfaces())
        self.assertEqual(str(network), '192.168.234.0/24')

    def test_inactive_or_wireless_or_unpaired_sharing_cannot_be_labeled_usb(self):
        for key in ['inactive', 'wireless', 'unpaired', 'unchecked']:
            status = self.usb_status()
            if key == 'inactive': status['Active'] = False
            if key == 'wireless': status['Primary Interface']['Wired'] = False
            if key == 'unpaired': status['Device Roster'][0]['Paired'] = False
            if key == 'unchecked': status['Device Roster'][0]['Checked In'] = False
            with self.assertRaises(RuntimeError):
                parse_tethered_network(status, self.usb_interfaces())

    def test_ambiguous_usb_bridges_are_not_silently_guessed(self):
        interfaces = self.usb_interfaces() + ('bridge101: flags=UP\n\tinet 192.168.235.1 netmask 0xffffff00\n'
                                              '\tmember: en12\n\tstatus: active\n')
        with self.assertRaises(RuntimeError):
            parse_tethered_network(self.usb_status(), interfaces)


class MobileSessionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.network = patch('efootball_net.mobile.system.local_network', return_value={
            'interface': 'en0', 'gateway': '192.168.1.1', 'addresses': ['192.168.1.16']})
        self.network.start()
        self.monitor = MobileMonitor(self.temporary.name, 'Room Wi-Fi')
        self.monitor.telemetry = MagicMock(status='off', error=None, info=None)
        self.monitor.telemetry.poll.return_value = []
        self.monitor.capture = MagicMock(status='running', error=None, info=None)
        self.monitor.capture.poll.return_value = []
        self.monitor.running = True
        self.monitor.discover(time.monotonic())

    def tearDown(self):
        self.monitor.close()
        self.network.stop()
        self.temporary.cleanup()

    def test_ending_mobile_session_keeps_capture_and_close_stops_it(self):
        self.monitor.end_session()
        self.monitor.capture.stop.assert_not_called()
        self.monitor.close()
        self.monitor.capture.stop.assert_called()

    def test_phone_addresses_and_packet_timing_do_not_use_mac_addresses(self):
        now = time.time()
        self.monitor.capture.poll.return_value = [
            dict(at=now - .02, received_at=now, source=['192.168.1.5', 5730],
                 destination=['34.50.64.1', 5735], protocol='UDP', length=42, direction='out', interface='en0'),
            dict(at=now - .01, received_at=now, source=['34.50.64.1', 5735],
                 destination=['192.168.1.5', 5730], protocol='UDP', length=42, direction='in', interface='en0')]
        self.monitor.update_capture()
        self.assertEqual(self.monitor.phone_addresses, {'192.168.1.5'})
        self.assertNotIn('192.168.1.16', self.monitor.tracker.local_addresses)
        flow = self.monitor.tracker.view(now)[0]
        self.assertEqual(flow['packets_in'], 1)
        self.assertEqual(flow['packets_out'], 1)
        self.assertIn('iPhone', flow['source'])
        self.assertIsNone(flow['game_loss_percent'])

    def test_observed_pcapd_direction_codes_keep_phone_local_and_cloud_remote(self):
        # Actual USB observations, Nov 16: io=1, phone 192.168.0.101 ->
        # 13.248.162.144; io=16 on its reply. Do not infer io from PKTAP flags.
        now = time.time()
        records = []
        for io, source, destination in [(1, '192.168.0.101', '13.248.162.144'),
                                        (16, '13.248.162.144', '192.168.0.101')]:
            packet = SimpleNamespace(comm='PESmobile', ecomm='', interface_name='en', unit=0,
                                     io=io, data=ipv4_frame(source, destination),
                                     seconds=int(now), microseconds=0, pid=321)
            records.append(packet_record(packet, 'PESmobile'))
        self.monitor.capture.poll.return_value = records
        self.monitor.update_capture()
        self.assertEqual(self.monitor.phone_addresses, {'192.168.0.101'})
        flows = self.monitor.tracker.view(now)
        self.assertTrue(flows)
        self.assertTrue(all(flow['local_ip'] == '192.168.0.101' and
                            flow['remote_ip'] == '13.248.162.144' for flow in flows))
        self.assertEqual(sum(flow['packets_in'] for flow in flows), 1)
        self.assertEqual(sum(flow['packets_out'] for flow in flows), 1)

    def test_missing_capture_and_old_device_times_do_not_fabricate_metrics(self):
        now = time.time()
        self.monitor.capture.poll.return_value = [dict(at=now - 15, received_at=now)]
        self.monitor.update_capture()
        self.assertEqual(self.monitor.clock_rejected, 1)
        self.assertEqual(self.monitor.packet_headers_parsed, 0)
        self.assertEqual(self.monitor.tracker.view(now), [])

    def test_source_warning_does_not_count_unselected_packets_as_recorded_game_traffic(self):
        warning = {'kind': 'source_mismatch', 'message': 'Game UDP is on USB, recording selects Wi-Fi.',
                   'observed_transport': 'usb', 'observed_interface': 'en2', 'at': time.time()}
        self.monitor.capture.poll.return_value = [warning]
        self.monitor.update_capture()
        self.assertEqual(self.monitor.error, warning['message'])
        self.assertEqual(self.monitor.packet_headers_seen, 0)
        self.assertEqual(self.monitor.packet_headers_parsed, 0)
        self.assertEqual(self.monitor.snapshot()['source_warning']['observed_transport'], 'usb')

    def test_console_socket_and_health_collectors_are_never_used(self):
        with patch('efootball_net.mobile.system.socket_snapshot') as sockets, \
             patch('efootball_net.mobile.system.process_health') as health:
            self.monitor.update_sockets(time.monotonic())
            self.monitor.update_research(time.monotonic())
        sockets.assert_not_called()
        health.assert_not_called()

    def test_phone_telemetry_is_retained_separately_from_packet_counters(self):
        now = time.time()
        self.monitor.telemetry.poll.return_value = [
            {'kind': 'process', 'at': now, 'cpu_percent': 45, 'rss_bytes': 400000000,
             'pid': 524, 'source': 'iPhone DVT'},
            {'kind': 'graphics', 'at': now, 'display_fps': 59, 'gpu_device_percent': 20,
             'source': 'iPhone DVT'}]
        self.monitor.update_research(time.monotonic())
        self.assertEqual(self.monitor.device['display_fps'], 59)
        self.assertEqual(self.monitor.device['cpu_percent'], 45)
        self.assertEqual(self.monitor.packet_headers_seen, 0)
        records = [json.loads(line) for line in (self.monitor.history / 'phone-telemetry.jsonl').read_text().splitlines()]
        self.assertEqual([record['kind'] for record in records], ['process', 'graphics'])
        self.assertEqual(self.monitor.snapshot()['phone_device']['pid'], 524)

    def test_network_label_provenance_and_history_remain_durable(self):
        identifier = self.monitor.session['id']
        self.monitor.end_session()
        report = load_report(Path(self.temporary.name), identifier)
        self.assertEqual(report['session']['source'], 'iphone_usb')
        self.assertEqual(report['session']['wifi_label'], 'Room Wi-Fi')
        self.assertIn('Mac', report['session']['probe_source'])
        self.assertEqual(report['session']['activities'], [])

    def test_partial_capture_note_is_visible_in_reports_without_changing_source_logs(self):
        identifier = self.monitor.session['id']
        (self.monitor.history / 'capture-notes.json').write_text(json.dumps({'notes': ['Capture began during an existing match after correcting the source.']}))
        self.monitor.end_session()
        report = load_report(Path(self.temporary.name), identifier)
        self.assertIn('Capture began during an existing match after correcting the source.', report['coverage']['notes'])


if __name__ == '__main__':
    unittest.main()
