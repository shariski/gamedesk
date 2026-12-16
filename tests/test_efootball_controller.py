"""Controller descriptor, report decoding, and live test behaviour."""
import unittest

from efootball_net import controller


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
        info = controller.describe(FakeLibrary([fake_device()]))
        self.assertTrue(info['available'])
        self.assertEqual(info['device']['product'], 'GameSir Tarantula 8K')
        self.assertEqual(info['device']['interval_us'], 125)
        self.assertEqual(info['device']['max_rate_hz'], 8000.0)
        self.assertEqual(info['device']['vendor_id'], '3537')
        self.assertFalse(info['blocked'])

    def test_describe_reports_full_speed_device(self):
        info = controller.describe(FakeLibrary([fake_device(speed='full', binterval=1)]))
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

    def test_busy_message_names_the_owner(self):
        self.assertIn('winedevice', controller.busy_message('winedevice'))
        self.assertIn('in use', controller.busy_message('winedevice'))
        self.assertIn('in use', controller.busy_message(None))
