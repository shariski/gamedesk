import json
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import match_calibration as calibration
import recording
from youtube_upload import save_json


class CalibrationTests(unittest.TestCase):
    def test_status_retries_file_contention_and_incomplete_reply(self):
        replies = [subprocess.CompletedProcess([], 1, b'', b'file is being used by another process'),
                   subprocess.CompletedProcess([], 0, b'{', b''),
                   subprocess.CompletedProcess([], 0, b'{"phase":"collecting"}', b'')]
        with patch.object(calibration, 'ssh_args', return_value=['ssh', 'lenovo']), \
             patch.object(calibration.subprocess, 'run', side_effect=replies) as run, \
             patch.object(calibration.time, 'sleep'):
            self.assertEqual(calibration.control('status', 'a'*32), {'phase': 'collecting'})
        self.assertEqual(run.call_count, 3)

    def test_permanent_control_failure_is_bounded(self):
        with patch.object(calibration, 'ssh_args', return_value=['ssh', 'lenovo']), \
             patch.object(calibration.subprocess, 'run', side_effect=subprocess.TimeoutExpired('ssh', 15)) as run, \
             patch.object(calibration.time, 'sleep'):
            with self.assertRaises(subprocess.TimeoutExpired):
                calibration.control('status', 'a'*32)
        self.assertEqual(run.call_count, 3)

    def test_recovered_frames_keep_original_controller_failure_visible(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / 'data'
            session = 'b'*32
            frames = data / session / 'frames'
            frames.mkdir(parents=True)
            (frames / '1792333757303.jpg').write_bytes(b'fixture')
            save_json(data / session / 'summary.json', {'phase': 'complete', 'frames': 1})
            with patch.object(calibration, 'DATA', data), patch.object(calibration, 'STATE', root/'state.json'), \
                 patch.object(recording, 'config', return_value={'ssh_host': 'lenovo'}), \
                 patch.object(calibration.subprocess, 'run'):
                state = {'id': session}
                phase = calibration.collect_files(session, state, controller_error='status failed')
            self.assertEqual(phase, 'error')
            self.assertEqual(state['error'], 'status failed')
            self.assertEqual(state['frames'], 1)
            self.assertTrue(Path(state['gallery']).exists())

    def test_arming_replaces_process_trigger_and_preserves_upload_preferences(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cfg = root / 'recording.json'
            state = root / 'calibration.json'
            save_json(cfg, {'auto_record': True, 'channel_handle': '@sirfalski', 'delete_after_upload': True})
            with patch.object(recording, 'CONFIG', cfg), patch.object(calibration, 'STATE', state):
                result = calibration.arm(30)
            saved = json.loads(cfg.read_text())
            self.assertEqual(result['phase'], 'armed')
            self.assertFalse(saved['auto_record'])
            self.assertTrue(saved['calibration_armed'])
            self.assertTrue(saved['delete_after_upload'])
            self.assertEqual(saved['channel_handle'], '@sirfalski')

    def test_duration_limits_reject_unbounded_collection(self):
        for minutes in (0, -1, 41, 1000):
            with self.assertRaises(ValueError):
                calibration.arm(minutes)

    def test_calibration_control_rejects_invalid_session_before_ssh(self):
        with patch.object(calibration.subprocess, 'run') as run:
            with self.assertRaises(ValueError):
                calibration.control('stop', 'bad;session')
            with self.assertRaises(ValueError):
                calibration.control('shell', 'a'*32)
            run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
