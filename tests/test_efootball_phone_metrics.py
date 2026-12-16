import math
from types import SimpleNamespace
import unittest

from efootball_net.phone_metrics import graphics_record, process_record, health_record, merge_device, fresh_device
from efootball_net.research import metric_summary


class PhoneMetricTests(unittest.TestCase):
    def test_graphics_scope_and_missing_values_and_idle_zero_are_distinct(self):
        record = graphics_record({'CoreAnimationFramesPerSecond': 0, 'Device Utilization %': 20,
                                  'IOGLBundleName': 'private unrelated field'}, at=100)
        self.assertEqual(record['display_fps'], 0)
        self.assertEqual(record['gpu_device_percent'], 20)
        self.assertNotIn('IOGLBundleName', record)
        self.assertIn('whole-display', record['source'])
        self.assertIsNone(graphics_record({'Device Utilization %': float('nan')}))
        self.assertIsNone(graphics_record({'CoreAnimationFramesPerSecond': True}))

    def test_process_filter_keeps_game_only_and_cpu_is_percent_of_a_core(self):
        raw = {'name': 'PESmobile', 'pid': 524, 'cpuUsage': 145.3, 'memResidentSize': 400000000,
               'physFootprint': 900000000, 'timestamp': '2026-11-16T18:46:05+00:00', 'unrelated': 'not retained'}
        record = process_record(raw, 'PESmobile')
        self.assertEqual(record['cpu_percent'], 145.3)
        self.assertEqual(record['rss_bytes'], 400000000)
        self.assertEqual(record['memory_footprint_bytes'], 900000000)
        self.assertNotIn('unrelated', record)
        self.assertIsNone(process_record(raw, 'MobileSafari'))
        self.assertIsNone(process_record(raw | {'timestamp': '2026-11-16T18:46:05'}, 'PESmobile'))

    def test_health_does_not_invent_redacted_ssid_rssi_or_cpu_temperature(self):
        record = health_record({'IO80211SSID': '<SSID Redacted>', 'IO80211Channel': 161,
                                'IO80211ChannelBandwidth': 80},
                               SimpleNamespace(temperature=36.89, level=89, is_charging=False,
                                               external_connected=True), True, at=100)
        self.assertEqual(record['battery_temperature_c'], 36.89)
        self.assertEqual(record['wifi_channel'], 161)
        self.assertNotIn('cpu_temperature_c', record)
        self.assertNotIn('rssi', record)
        self.assertNotIn('IO80211SSID', record)
        self.assertIsNone(health_record({}, None, False)['battery_temperature_c'])

    def test_out_of_order_updates_and_stale_sources_are_handled_independently(self):
        device = merge_device(None, {'kind': 'process', 'at': 100, 'cpu_percent': 45})
        device = merge_device(device, {'kind': 'graphics', 'at': 103, 'display_fps': 60})
        device = merge_device(device, {'kind': 'health', 'at': 104, 'battery_temperature_c': 32})
        self.assertEqual(merge_device(device, {'kind': 'process', 'at': 99, 'cpu_percent': 999}), device)
        current = fresh_device(device, now=108)
        self.assertIsNone(current['cpu_percent'])
        self.assertEqual(current['display_fps'], 60)
        self.assertEqual(current['battery_temperature_c'], 32)
        self.assertIsNone(fresh_device(device, now=121)['battery_temperature_c'])

    def test_history_deduplicates_held_values_and_keeps_game_fps_unavailable(self):
        samples = []
        for at in (1, 2, 3):
            samples.append({'at': at, 'device': {'at': at, 'process_at': 1, 'graphics_at': 1,
                                               'health_at': 1, 'cpu_percent': 20, 'display_fps': 60,
                                               'gpu_device_percent': 20, 'battery_temperature_c': 32,
                                               'rss_bytes': 400000000}, 'auxiliary_port443_pps': 2})
        samples.append({'at': 4, 'device': {'at': 4, 'process_at': 4, 'graphics_at': 4,
                                          'health_at': 4, 'cpu_percent': 40, 'display_fps': 30,
                                          'gpu_device_percent': 40, 'battery_temperature_c': 34,
                                          'rss_bytes': 600000000}, 'auxiliary_port443_pps': 0})
        report = {'start': 0, 'end': 6, 'duration_seconds': 6, 'points': [], 'samples': samples, 'session': {}}
        metrics, quality = metric_summary(report, trim_seconds=0)
        self.assertEqual(metrics['process_cpu_percent'], 30)
        self.assertEqual(metrics['process_memory_mb'], 500)
        self.assertEqual(metrics['display_fps'], 45)
        self.assertEqual(metrics['display_fps_min'], 30)
        self.assertEqual(metrics['battery_temperature_c'], 33)
        self.assertEqual(quality['phone_display_observations'], 2)
        self.assertEqual(metrics['auxiliary_port443_active_percent'], 75)
        self.assertIsNone(metrics['fps'])
        self.assertIsNone(metrics['frame_time_ms'])
        self.assertIsNone(metrics['game_loss_percent'])


if __name__ == '__main__':
    unittest.main()
