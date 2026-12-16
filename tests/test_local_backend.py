import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import capture_app
import local_backend
import match_recording
import recording


class LocalDoctorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = {'backend': 'local', 'game_window_bundle': 'com.example.game',
                    'game_window_owner': 'Game', 'recordings_directory': str(self.root)}
        self.patches = [patch.object(local_backend, 'PROBE', self.root/'doctor.json'),
                        patch.object(local_backend, 'SESSIONS', self.root/'sessions'),
                        patch.object(recording, 'DIRECTORY', self.root),
                        patch.object(recording, 'QUEUE', self.root/'uploads'),
                        patch.object(recording, 'CONFIG', self.root/'recording.json'),
                        patch.object(recording, 'config', return_value=self.cfg),
                        patch.object(capture_app, 'ensure_capture_app')]
        for item in self.patches:
            item.start()
        (self.root/'sessions').mkdir()
        (self.root/'uploads').mkdir()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.tmp.cleanup()

    def test_probe_requires_audio_and_a_visible_window(self):
        event = {'id': 7, 'owner': 'Game', 'bundle': 'com.example.game', 'pid': 42,
                 'width': 1920, 'height': 1080, 'frames': 4, 'audio_buffers': 3,
                 'audio_bytes': 4096, 'mean': 80}
        with patch.object(local_backend, '_run_capture', return_value=event):
            info = local_backend.probe(1)
        self.assertTrue(info['ok'])
        self.assertTrue(info['game_running'])
        self.assertEqual(info['game_pid'], 42)
        self.assertEqual(json.loads((self.root/'doctor.json').read_text())['window']['id'], 7)

    def test_missing_audio_is_not_a_healthy_doctor(self):
        event = {'pid': 42, 'width': 1920, 'height': 1080, 'frames': 4,
                 'audio_buffers': 0, 'mean': 80}
        with patch.object(local_backend, '_run_capture', return_value=event):
            self.assertFalse(local_backend.probe(1)['ok'])

    def test_stale_doctor_does_not_unlock_pilot(self):
        (self.root/'doctor.json').write_text(json.dumps({'ok': True, 'checked_at': time.time()-601}))
        self.assertFalse(local_backend.doctor_fresh())

    def test_pilot_enable_requires_a_fresh_doctor(self):
        self.cfg.update(recording_suspended_reason='validasi', match_auto=False,
                        pilot_one_match=False, pilot_hold_upload=False)
        (self.root/'recording.json').write_text(json.dumps(self.cfg))
        with patch.object(local_backend, 'doctor_fresh', return_value=False):
            self.assertEqual(match_recording.main(['enable', '--pilot']), 1)
        self.assertEqual(json.loads((self.root/'recording.json').read_text())['pilot_one_match'], False)
        with patch.object(local_backend, 'doctor_fresh', return_value=True):
            self.assertEqual(match_recording.main(['enable', '--pilot']), 0)
        saved = json.loads((self.root/'recording.json').read_text())
        self.assertTrue(saved['match_auto'])
        self.assertTrue(saved['pilot_one_match'])
        self.assertTrue(saved['pilot_hold_upload'])

    def test_approve_requires_a_verified_pilot_upload(self):
        path = self.root/'uploads'/'pilot.json'
        path.write_text(json.dumps({'id': 'pilot', 'pilot': True, 'hold_upload': True}))
        with self.assertRaisesRegex(RuntimeError, 'pilot'):
            local_backend.approve()
        path.write_text(json.dumps({'id': 'pilot', 'pilot': True, 'youtube_verified': True,
                                    'video_id': 'abc', 'url': 'https://youtu.be/abc'}))
        self.cfg['recording_suspended_reason'] = 'validasi'
        with patch.object(local_backend, 'approve', wraps=local_backend.approve):
            result = local_backend.approve()
        self.assertTrue(result['approved'])
        saved = json.loads((self.root/'recording.json').read_text())
        self.assertNotIn('recording_suspended_reason', saved)
        self.assertTrue(saved['match_auto'])
        self.assertFalse(saved['pilot_hold_upload'])

    def test_held_jobs_are_released_explicitly(self):
        first = self.root/'uploads'/'a.json'
        second = self.root/'uploads'/'b.json'
        first.write_text(json.dumps({'id': 'a', 'hold_upload': True}))
        second.write_text(json.dumps({'id': 'b'}))
        self.assertEqual(recording.release_pilot_holds(['a']), ['a'])
        self.assertFalse(json.loads(first.read_text())['hold_upload'])
        self.assertEqual(recording.release_pilot_holds(), [])


class ManualPilotTests(unittest.TestCase):
    def test_start_pilot_arms_hold_before_checking_suspension(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            cfg={'backend':'local','recordings_directory':str(root),
                 'recording_suspended_reason':'validasi','pilot_one_match':False,
                 'pilot_hold_upload':False}
            config_path=root/'recording.json'
            with patch.object(recording,'CONFIG',config_path),patch.object(recording,'config',return_value=cfg), \
                 patch.object(recording,'live_state',return_value={}), \
                 patch.object(local_backend,'probe',return_value={'game_running':True}), \
                 patch.object(recording.shutil,'disk_usage',return_value=type('D',(),{'free':0})()):
                with self.assertRaisesRegex(RuntimeError,'2 GB'):
                    recording.start_recording(pilot=True)
            saved=json.loads(config_path.read_text())
            self.assertTrue(saved['pilot_one_match'])
            self.assertTrue(saved['pilot_hold_upload'])
            self.assertFalse(saved['match_auto'])

    def test_start_raw_marks_the_recording_for_direct_upload(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            cfg={'backend':'local','recordings_directory':str(root),
                 'recording_suspended_reason':'validasi','pilot_one_match':False,
                 'pilot_hold_upload':False}
            config_path=root/'recording.json'
            with patch.object(recording,'CONFIG',config_path),patch.object(recording,'config',return_value=cfg), \
                 patch.object(recording,'live_state',return_value={}), \
                 patch.object(local_backend,'probe',return_value={'game_running':True}), \
                 patch.object(recording.shutil,'disk_usage',return_value=type('D',(),{'free':0})()):
                with self.assertRaisesRegex(RuntimeError,'2 GB'):
                    recording.start_recording(raw=True)
            saved=json.loads(config_path.read_text())
            self.assertTrue(saved['upload_raw'])
            self.assertTrue(saved['pilot_one_match'])
            self.assertFalse(saved['pilot_hold_upload'])


class LocalDispatchTests(unittest.TestCase):
    def test_record_worker_dispatches_to_local_backend(self):
        with patch.object(recording, 'config', return_value={'backend': 'local'}), \
             patch.object(local_backend, 'record_worker', return_value='local') as worker:
            self.assertEqual(recording.record_worker('abc'), 'local')
        worker.assert_called_once_with('abc', False, 0, False, None, None)
