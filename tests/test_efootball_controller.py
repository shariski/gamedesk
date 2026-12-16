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
