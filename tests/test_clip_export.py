import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sunshine_backend import raw_job


class JobRecordingStartTests(unittest.TestCase):
    def test_raw_job_copies_recording_started_at(self):
        with tempfile.TemporaryDirectory() as folder:
            raw = Path(folder) / 'r.mp4'
            raw.write_bytes(b'x')
            state = {'id': 'a' * 32, 'final_file': str(Path(folder) / 'f.mp4'),
                     'raw_file': str(raw), 'duration': 10.0,
                     'started': '2026-12-31T10:00:00+07:00',
                     'recording_started_at': 1798765205.25}
            with patch('sunshine_backend.digest', return_value='x'):
                job = raw_job(state)
            self.assertEqual(job['recording_started_at'], 1798765205.25)


class RecordingEventTests(unittest.TestCase):
    def test_recording_event_persists_started_at_and_pacing(self):
        from local_backend import apply_recording_event
        state = {'phase': 'starting'}
        event = {'phase': 'recording', 'started_at': 1798765205.25,
                 'capture_pid': 123, 'pacing': 'capped',
                 'display_refresh_rates': [60], 'capture_interval_seconds': 0.016}
        apply_recording_event(state, event)
        self.assertEqual(state['phase'], 'recording')
        self.assertTrue(state['capture_started'])
        self.assertEqual(state['recording_started_at'], 1798765205.25)
        self.assertEqual(state['capture_pid'], 123)
        self.assertEqual(state['capture_pacing'], 'capped')
        self.assertEqual(state['capture_interval_seconds'], 0.016)

    def test_recording_event_without_valid_started_at_omits_field(self):
        from local_backend import apply_recording_event
        state = {'phase': 'starting'}
        apply_recording_event(state, {'phase': 'recording', 'started_at': 0})
        self.assertEqual(state['phase'], 'recording')
        self.assertNotIn('recording_started_at', state)
