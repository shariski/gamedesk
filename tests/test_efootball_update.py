import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('efootball_update', Path(__file__).resolve().parents[1] / 'macos/apply-efootball-update.py')
update = importlib.util.module_from_spec(spec)
spec.loader.exec_module(update)


class SafeUpdateTests(unittest.TestCase):
    def state(self):
        return {'running': True, 'updated_at': 100, 'game': {'pid': 1},
                'session': {'activities': []}, 'flows': []}

    def test_idle_live_monitor_can_update(self):
        self.assertTrue(update.between_matches(self.state(), 101))

    def test_active_interval_prevents_update_even_when_packets_briefly_pause(self):
        state = self.state()
        state['session']['activities'] = [{'end': None}]
        self.assertFalse(update.between_matches(state, 101))

    def test_early_match_traffic_prevents_update_before_detection_matures(self):
        state = self.state()
        state['flows'] = [{'protocol': 'UDP', 'remote_port': 5735, 'candidate': False,
                          'incoming_pps': 10, 'outgoing_pps': 10}]
        self.assertFalse(update.between_matches(state, 101))

    def test_dns_and_closed_intervals_do_not_block_an_update(self):
        state = self.state()
        state['session']['activities'] = [{'end': 90}]
        state['flows'] = [{'protocol': 'UDP', 'remote_port': 53, 'incoming_pps': 20, 'outgoing_pps': 20}]
        self.assertTrue(update.between_matches(state, 101))

    def test_stale_running_state_does_not_establish_a_safe_gap(self):
        self.assertFalse(update.between_matches(self.state(), 120))

    def test_mobile_match_blocks_update_even_when_desktop_is_idle(self):
        mobile = self.state()
        mobile['session']['activities'] = [{'end': None}]
        self.assertFalse(update.monitors_between_matches(self.state(), mobile, 101))

    def test_stale_mobile_monitor_blocks_update(self):
        self.assertFalse(update.monitors_between_matches(self.state(), self.state(), 120))

    def test_missing_mobile_monitor_does_not_block_desktop_update(self):
        self.assertTrue(update.monitors_between_matches(self.state(), None, 101))


if __name__ == '__main__':
    unittest.main()
