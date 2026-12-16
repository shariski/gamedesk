import json
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import Mock, patch

import recording


class RecordingStorageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.mount = Path(self.temporary.name)
        self.destination = self.mount / 'GameDesk'
        self.cfg = {'recordings_directory': str(self.destination), 'channel_handle': '@example',
                    'recordings_volume': {'mount_point': str(self.mount), 'uuid': 'expected-volume'}}

    def disk_info(self, uuid='expected-volume'):
        return Mock(stdout=plistlib.dumps({'VolumeUUID': uuid, 'MountPoint': str(self.mount)}))

    def test_missing_external_drive_never_creates_a_folder_on_internal_disk(self):
        with patch.object(Path, 'is_mount', return_value=False), patch.object(recording.subprocess, 'run') as run:
            with self.assertRaisesRegex(RuntimeError, 'disconnected'):
                recording.recordings_directory(self.cfg, create=True)
        self.assertFalse(self.destination.exists())
        run.assert_not_called()

    def test_different_drive_at_same_mount_name_is_rejected_before_creation(self):
        with patch.object(Path, 'is_mount', return_value=True), \
                patch.object(recording.subprocess, 'run', return_value=self.disk_info('wrong-volume')):
            with self.assertRaisesRegex(RuntimeError, 'expected recording drive'):
                recording.recordings_directory(self.cfg, create=True)
        self.assertFalse(self.destination.exists())

    def test_valid_selected_volume_creates_recording_folder(self):
        with patch.object(Path, 'is_mount', return_value=True), \
                patch.object(recording.subprocess, 'run', return_value=self.disk_info()):
            self.assertEqual(recording.recordings_directory(self.cfg, create=True), self.destination)
        self.assertTrue(self.destination.is_dir())

    def test_symlink_to_a_folder_outside_selected_volume_is_rejected(self):
        with tempfile.TemporaryDirectory() as other:
            self.destination.symlink_to(other)
            with patch.object(Path, 'is_mount', return_value=True):
                with self.assertRaisesRegex(ValueError, 'outside'):
                    recording.recordings_directory(self.cfg, create=True)

    def test_internal_configuration_does_not_require_diskutil(self):
        self.cfg.pop('recordings_volume')
        with patch.object(recording.subprocess, 'run') as run:
            self.assertEqual(recording.recordings_directory(self.cfg, create=True), self.destination)
        run.assert_not_called()

    def test_disconnected_drive_does_not_mark_verified_video_deleted(self):
        job = self.mount / 'job.json'
        job.write_text(json.dumps({'id': 'a' * 32, 'youtube_verified': True,
                                  'file': str(self.destination / 'video.mp4')}))
        with patch.object(recording, 'config', return_value=self.cfg), \
                patch.object(recording, 'Client'), patch.object(Path, 'is_mount', return_value=False), \
                patch.object(recording, 'delete_verified_recording') as delete:
            recording.upload_one(job)
        state = json.loads(job.read_text())
        self.assertIn('disconnected', state['error'])
        self.assertNotIn('local_deleted', state)
        delete.assert_not_called()


if __name__ == '__main__':
    unittest.main()
