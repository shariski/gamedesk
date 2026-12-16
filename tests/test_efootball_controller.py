"""Controller descriptor, report decoding, and live test behaviour."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from efootball_net import controller
from efootball_net import monitor as monitor_module


class ReportTests(unittest.TestCase):
    def test_high_speed_interval_one_is_eight_kilohertz(self):
        self.assertEqual(controller.polling_interval_us('high', 1), 125)
        self.assertEqual(controller.polling_interval_us('high', 4), 1000)
        self.assertEqual(controller.polling_interval_us('super', 3), 500)

    def test_full_speed_interval_is_in_milliseconds(self):
        self.assertEqual(controller.polling_interval_us('full', 1), 1000)
        self.assertEqual(controller.polling_interval_us('full', 8), 8000)

    def test_report_decodes_buttons_triggers_and_sticks(self):
        payload = bytes([0x00, 0x14, 0x11, 0x12, 200, 0,
                         0xFC, 0xFF, 0x00, 0x00, 0xFF, 0x7F, 0x00, 0x80,
                         0, 0, 0, 0, 0, 0])
        state = controller.decode_report(payload)
        self.assertIsNotNone(state)
        self.assertTrue(state['buttons']['a'])
        self.assertFalse(state['buttons']['b'])
        self.assertTrue(state['buttons']['start'])
        self.assertFalse(state['buttons']['back'])
        self.assertTrue(state['dpad']['up'])
        self.assertFalse(state['dpad']['down'])
        self.assertEqual(state['triggers'], {'left': 200, 'right': 0})
        self.assertAlmostEqual(state['axes']['left_x'], -4 / 32767, places=3)
        self.assertEqual(state['axes']['right_x'], 1.0)
        self.assertEqual(state['axes']['right_y'], -1.0)

    def test_short_and_foreign_payloads_are_ignored(self):
        self.assertIsNone(controller.decode_report(b'\x00' * 19))
        self.assertIsNone(controller.decode_report(b'\x00' * 21))
        foreign = bytes([0x01, 0x14]) + bytes(18)
        self.assertIsNone(controller.decode_report(foreign))

    def test_known_product_name_and_generic_fallback(self):
        self.assertEqual(controller.product_name(0x3537, 0x103D), 'GameSir Tarantula 8K')
        self.assertEqual(controller.product_name(0x045E, 0x028E), 'Xbox 360 Controller for Windows')
        self.assertEqual(controller.product_name(0x1234, 0x5678), 'XInput controller 1234:5678')


class StatisticsTests(unittest.TestCase):
    def test_rolling_window_ignores_idle_gaps(self):
        start = 100.0
        stamps = [start + index * 0.000125 for index in range(200)]
        stamps.append(stamps[-1] + 0.500)          # idle / resume
        stamps += [stamps[-1] + index * 0.000125 for index in range(1, 100)]
        stats = controller.summarize(stamps, now=stamps[-1] + 0.001)
        self.assertEqual(stats['reports'], 300)
        self.assertAlmostEqual(stats['interval_median_ms'], 0.125, places=3)
        self.assertLess(stats['interval_max_ms'], 1.0)
        self.assertAlmostEqual(stats['last_report_age_ms'], 1.0, places=3)
        self.assertAlmostEqual(stats['rate_hz'], 300.0, places=3)

    def test_empty_and_single_sample_windows(self):
        empty = controller.summarize([], now=5.0)
        self.assertEqual(empty['reports'], 0)
        self.assertIsNone(empty['interval_median_ms'])
        single = controller.summarize([5.0], now=5.5)
        self.assertIsNone(single['interval_median_ms'])
        self.assertAlmostEqual(single['last_report_age_ms'], 500.0, places=3)

    def test_jitter_is_successive_difference(self):
        stamps = [0.0, 0.001, 0.001, 0.003]        # intervals 1, 0, 2 ms
        stats = controller.summarize(stamps, now=0.003)
        self.assertAlmostEqual(stats['jitter_ms'], 1.5, places=3)


IoregSample = '''
  +-o IOUSBHostInterface@0  <class IOUSBHostInterface, id 0x1000bb4f5, registered, matched>
    | {
    |   "idVendor" = 13623
    |   "idProduct" = 4157
    |   "bInterfaceClass" = 255
    |   "bInterfaceNumber" = 0
    |   "UsbExclusiveOwner" = "winedevice"
    | }
  +-o IOUSBHostInterface@1  <class IOUSBHostInterface, id 0x1000bb4f6, registered, matched>
    | {
    |   "idVendor" = 13623
    |   "idProduct" = 4157
    |   "bInterfaceNumber" = 1
    |   "UsbExclusiveOwner" = "AppleUserUSBHostHIDDevice"
    | }
'''


def fake_device(vid=0x3537, pid=0x103D, speed='high', binterval=1, endpoints=None):
    return {'vendor_id': vid, 'product_id': pid, 'speed': speed,
            'interface_number': 0, 'interface_class': 0xFF,
            'interface_subclass': 0x5D, 'interface_protocol': 0x01,
            'endpoint': 0x82, 'packet_size': 32, 'binterval': binterval,
            'endpoints': endpoints or [0x82]}


class FakeLibrary:
    def __init__(self, devices=None, error=None):
        self.found = list(devices or [])
        self.error = error

    def available(self):
        return True

    def devices(self):
        if self.error:
            raise self.error
        return self.found

    def speed(self, device):
        return device['speed']

    def open(self, device, interface_number):
        return FakeHandle()


class FakeHandle:
    def __init__(self):
        self.closed = False

    def read(self, timeout_ms):
        return None

    def close(self):
        self.closed = True


class DescriptorTests(unittest.TestCase):
    def test_describe_reports_high_speed_eight_kilohertz(self):
        info = controller.describe(FakeLibrary([fake_device()]), owner_reader=lambda *_: None)
        self.assertTrue(info['available'])
        self.assertEqual(info['device']['product'], 'GameSir Tarantula 8K')
        self.assertEqual(info['device']['interval_us'], 125)
        self.assertEqual(info['device']['max_rate_hz'], 8000.0)
        self.assertEqual(info['device']['vendor_id'], '3537')
        self.assertFalse(info['blocked'])

    def test_describe_reports_full_speed_device(self):
        info = controller.describe(FakeLibrary([fake_device(speed='full', binterval=1)]),
                                   owner_reader=lambda *_: None)
        self.assertEqual(info['device']['max_rate_hz'], 1000.0)

    def test_problem_and_absent_library_never_raise(self):
        broken = controller.describe(FakeLibrary(error=controller.ControllerUnavailable('x')))
        self.assertFalse(broken['available'])
        self.assertIsNone(broken['device'])
        self.assertTrue(broken['error'])

        class Missing(FakeLibrary):
            def available(self):
                return False

        missing = controller.describe(Missing())
        self.assertFalse(missing['available'])
        self.assertIn('libusb', missing['error'])

    def test_thousands_separator_is_not_a_device_number(self):
        info = controller.describe(FakeLibrary([fake_device(vid=0x045E, pid=0x028E)]))
        self.assertEqual(info['device']['product'], 'Xbox 360 Controller for Windows')
        self.assertEqual(info['device']['vendor_id'], '045e')
        self.assertEqual(info['device']['product_id'], '028e')

    def test_owner_is_read_only_for_the_xinput_interface(self):
        self.assertEqual(controller.interface_owner(0x3537, 0x103D, 0, IoregSample), 'winedevice')
        self.assertIsNone(controller.interface_owner(0x3537, 0x103D, 2, IoregSample))

    def test_describe_marks_a_blocked_interface(self):
        info = controller.describe(FakeLibrary([fake_device()]), owner_reader=lambda *_: 'winedevice')
        self.assertTrue(info['blocked'])
        self.assertEqual(info['owner'], 'winedevice')
        self.assertIn('winedevice', info['message'])

    def test_own_process_owner_is_not_blocked(self):
        self.assertTrue(controller.self_owned('pid 123, Python', pid=123))
        self.assertFalse(controller.self_owned('pid 124, Python', pid=123))
        self.assertFalse(controller.self_owned('winedevice', pid=123))
        self.assertFalse(controller.self_owned(None, pid=123))

    def test_describe_ignores_its_own_claimed_interface(self):
        import os
        own = f'pid {os.getpid()}, Python'
        info = controller.describe(FakeLibrary([fake_device()]), owner_reader=lambda *_: own)
        self.assertFalse(info['blocked'])
        self.assertIsNone(info['owner'])
        self.assertIsNone(info['message'])

    def test_describe_reuses_one_libusb_library_between_polls(self):
        class CountingLibrary(FakeLibrary):
            created = 0

            def __init__(self):
                CountingLibrary.created += 1
                super().__init__([fake_device()])

        with patch.object(controller, 'Library', CountingLibrary), \
                patch.object(controller, '_describe_library', None):
            first = controller.describe(owner_reader=lambda *_: None)
            second = controller.describe(owner_reader=lambda *_: None)
        self.assertTrue(first['available'])
        self.assertTrue(second['available'])
        self.assertEqual(CountingLibrary.created, 1)

    def test_busy_message_names_the_owner(self):
        self.assertIn('winedevice', controller.busy_message('winedevice'))
        self.assertIn('in use', controller.busy_message('winedevice'))
        self.assertIn('in use', controller.busy_message(None))


class ScriptedHandle:
    """Returns queued payloads, then None (timeout) forever."""

    def __init__(self, payloads=(), error=None):
        self.payloads = list(payloads)
        self.error = error
        self.closed = False
        self.reads = 0

    def read(self, timeout_ms):
        self.reads += 1
        if self.error:
            raise self.error
        if self.payloads:
            return self.payloads.pop(0)
        return None

    def close(self):
        self.closed = True


class ScriptedLibrary(FakeLibrary):
    def __init__(self, handle, devices=None):
        super().__init__(devices if devices is not None else [fake_device()])
        self.handle = handle

    def open(self, device, interface_number):
        return self.handle


def press_a_report():
    return bytes([0x00, 0x14, 0x10, 0x10, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0])


class TesterTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary.name)
        self.live = self.directory / 'controller-live.json'

    def tearDown(self):
        self.temporary.cleanup()

    def wait_for(self, predicate, timeout=2.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.01)
        return False

    def test_start_publishes_live_state_and_stop_clears_running(self):
        handle = ScriptedHandle([press_a_report()])
        tester = controller.ControllerTester(self.directory, ScriptedLibrary(handle))
        self.addCleanup(tester.close)
        tester.start()
        self.assertTrue(self.wait_for(lambda: self.live.exists()))
        self.assertTrue(self.wait_for(lambda: (json.loads(self.live.read_text())['stats']['reports'] >= 1)))
        data = json.loads(self.live.read_text())
        self.assertTrue(data['running'])
        self.assertTrue(data['state']['buttons']['a'])
        self.assertTrue(any(change['control'] == 'A' for change in data['changes']))
        tester.stop()
        self.assertFalse(json.loads(self.live.read_text())['running'])
        self.assertTrue(handle.closed)
        self.assertFalse(tester.snapshot()['running'])
        tester.close()

    def test_busy_interface_publishes_message_and_never_runs(self):
        class Busy(FakeLibrary):
            def open(self, device, interface_number):
                raise controller.ControllerBusy('busy')

        tester = controller.ControllerTester(self.directory, Busy([fake_device()]))
        self.addCleanup(tester.close)
        tester.start()
        self.assertTrue(self.wait_for(lambda: self.live.exists()))
        data = json.loads(self.live.read_text())
        self.assertFalse(data['running'])
        self.assertIn('in use', tester.snapshot()['error'])
        tester.close()

    def test_disconnect_stops_and_publishes_one_error(self):
        handle = ScriptedHandle([press_a_report()],
                                controller.ControllerUnavailable('The controller was disconnected.'))
        tester = controller.ControllerTester(self.directory, ScriptedLibrary(handle))
        self.addCleanup(tester.close)
        tester.start()
        self.assertTrue(self.wait_for(lambda: not tester.snapshot()['running']))
        self.assertIn('disconnected', tester.snapshot()['error'])
        data = json.loads(self.live.read_text())
        self.assertFalse(data['running'])
        self.assertTrue(handle.closed)
        tester.close()

    def test_repeated_start_does_not_create_a_second_reader(self):
        handle = ScriptedHandle([])
        tester = controller.ControllerTester(self.directory, ScriptedLibrary(handle))
        self.addCleanup(tester.close)
        tester.start()
        tester.start()
        self.assertEqual(sum(1 for thread in threading.enumerate()
                             if thread.name.startswith('controller')), 1)
        tester.close()


class MonitorControllerTests(unittest.TestCase):
    def make_monitor(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        monitor = monitor_module.Monitor(temporary.name)
        self.addCleanup(monitor.close)
        return monitor

    def test_snapshot_carries_the_cached_controller_block(self):
        monitor = self.make_monitor()
        with patch('efootball_net.controller.describe',
                   return_value={'available': True, 'error': None, 'blocked': False,
                                 'owner': None, 'message': None,
                                 'device': {'product': 'GameSir Tarantula 8K'}}):
            monitor.update_controller(1000.0)
            state = monitor.snapshot()
        self.assertTrue(state['controller']['available'])
        self.assertEqual(state['controller']['device']['product'], 'GameSir Tarantula 8K')
        self.assertIn('test', state['controller'])

    def test_controller_status_is_cached_between_ticks(self):
        monitor = self.make_monitor()
        with patch('efootball_net.controller.describe',
                   return_value={'available': True, 'device': None, 'error': None}) as describe:
            monitor.update_controller(1000.0)
            monitor.update_controller(1000.5)
            self.assertEqual(describe.call_count, 1)
            monitor.update_controller(1003.0)
            self.assertEqual(describe.call_count, 2)

    def test_command_starts_and_stops_the_test(self):
        monitor = self.make_monitor()
        monitor.controller = MagicMock(spec=controller.ControllerTester)
        monitor.controller.snapshot.return_value = {'running': False}
        monitor.commands.put({'action': 'controller_test', 'enabled': True})
        monitor.handle_commands()
        monitor.controller.set_enabled.assert_called_once_with(True)
        monitor.commands.put({'action': 'controller_test', 'enabled': 'yes'})
        monitor.handle_commands()
        self.assertEqual(monitor.controller.set_enabled.call_count, 1)


class CommandLineTests(unittest.TestCase):
    def test_controller_command_prints_descriptor_json(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        info = {'available': True, 'error': None, 'blocked': False, 'owner': None,
                'message': None, 'device': {'product': 'GameSir Tarantula 8K'}}
        output = io.StringIO()
        with patch('efootball_net.controller.describe', return_value=info), \
             contextlib.redirect_stdout(output):
            code = monitor_module.main(['controller', '--directory', temporary.name])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())['device']['product'], 'GameSir Tarantula 8K')

    def test_bounded_controller_test_prints_final_snapshot(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        output = io.StringIO()
        with patch('efootball_net.controller.ControllerTester') as tester, \
             contextlib.redirect_stdout(output):
            tester.return_value.snapshot.return_value = {'running': False, 'stats': {'reports': 12}}
            code = monitor_module.main(['controller', '--directory', temporary.name, '--seconds', '0.1'])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())['stats']['reports'], 12)
        tester.return_value.start.assert_called_once()
        tester.return_value.close.assert_called_once()
