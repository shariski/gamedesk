import json
import subprocess
import unittest
from unittest.mock import Mock, patch

import display_signal as signal


class DisplaySignalTests(unittest.TestCase):
    def setUp(self):
        self.display = signal.MacDisplaySignal('95CB11B9-EF93-4BF9-921C-4EB6C16A64E2', '/tmp/display-signal-test.json')

    def test_long_lived_controller_reads_changed_os_state_on_every_request(self):
        self.display._worker = Mock(side_effect=[{'active': True}, {'code': 0}, {'active': False},
                                                 {'active': False}, {'code': 1001}, {'active': True},
                                                 {'active': True}])
        with patch.object(signal.time, 'sleep'):
            self.display.set_enabled(False)
            self.display.set_enabled(True)
            self.display.set_enabled(True)
        self.assertEqual([call.args for call in self.display._worker.call_args_list if call.args[0] == 'apply'],
                         [('apply', False), ('apply', True)])
        self.assertEqual(self.display._worker.call_count, 7)

    def test_1001_with_fresh_successful_readback_is_not_reported_as_failure(self):
        self.display._worker = Mock(side_effect=[{'active': False}, {'code': 1001}, {'active': True}])
        self.display.set_enabled(True)
        self.assertEqual(self.display._worker.call_count, 3)

    def test_1001_without_state_change_still_fails_after_bounded_retries(self):
        self.display._worker = Mock(side_effect=lambda op, *args: {'code': 1001} if op == 'apply' else {'active': False})
        with patch.object(signal.time, 'sleep'), self.assertRaisesRegex(RuntimeError, '1001'):
            self.display.set_enabled(True)
        self.assertEqual(sum(c.args[0] == 'apply' for c in self.display._worker.call_args_list), 2)

    def test_success_return_without_observed_change_is_not_success(self):
        self.display._worker = Mock(side_effect=lambda op, *args: {'code': 0} if op == 'apply' else {'active': False})
        with patch.object(signal.time, 'sleep'), self.assertRaisesRegex(RuntimeError, 'belum menerapkan'):
            self.display.set_enabled(True)

    def test_main_display_cannot_be_disabled(self):
        self.display._worker = Mock(return_value={'active': True, 'main': True})
        with self.assertRaisesRegex(RuntimeError, 'layar utama'):
            self.display.set_enabled(False)
        self.assertEqual(self.display._worker.call_count, 1)

    def test_native_framework_is_not_loaded_into_the_broker_process(self):
        result = subprocess.CompletedProcess([], 0, json.dumps({'active': True}), '')
        with patch.object(signal.C, 'CDLL', side_effect=AssertionError('must run in child')), \
                patch.object(signal.subprocess, 'run', return_value=result) as run:
            self.display.set_enabled(True)
        self.assertIn('--worker', run.call_args.args[0])
        self.assertEqual(run.call_args.args[0][-3], 'query')

    def test_worker_timeout_is_a_clear_failure(self):
        with patch.object(signal.subprocess, 'run', side_effect=subprocess.TimeoutExpired('worker', 5)), \
                self.assertRaisesRegex(RuntimeError, 'batas waktu'):
            self.display.set_enabled(True)


if __name__ == '__main__':
    unittest.main()
