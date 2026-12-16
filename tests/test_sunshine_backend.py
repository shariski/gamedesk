import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import capture_app
import recording
import sunshine_backend as sunshine
from youtube_upload import save_json, ChannelVerificationRequired


class SunshineFileLifecycleTests(unittest.TestCase):
    def test_recovery_runs_even_when_automatic_match_recording_is_disabled(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            with patch.object(recording,'DIRECTORY',root),patch.object(recording,'QUEUE',root/'uploads'), \
                 patch.object(recording,'config',return_value={'backend':'sunshine','match_auto':False}), \
                 patch.object(sunshine,'recover_recordings') as recover:
                recording.queue_service(once=True)
            recover.assert_called_once_with()

    def test_unchanged_capture_app_is_not_rebuilt_or_resigned(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); app=root/'Capture.app'; binary=app/'Contents/MacOS/GameDeskCapture'
            binary.parent.mkdir(parents=True); binary.write_bytes(b'unchanged signed binary')
            (app/'Contents/Info.plist').write_bytes(b'unchanged bundle identity')
            (root/'macos').mkdir()
            for name in ('moonlight-record.swift','moonlight-observe.swift'):
                (root/'macos'/name).write_text('source')
            with patch.object(recording,'DIRECTORY',root),patch.object(recording,'ROOT',root), \
                 patch.object(capture_app,'CAPTURE_APP',app),patch.object(capture_app,'CAPTURE_BIN',binary), \
                 patch.object(capture_app,'RECEIPT',root/'capture-build.json'), \
                 patch.object(sunshine.subprocess,'run') as run:
                save_json(root/'capture-build.json',capture_app.capture_build_receipt())
                sunshine.build_capture_app()
            run.assert_called_once_with(['/usr/bin/codesign','--verify','--deep','--strict',str(app)],check=True)

    def test_offline_agent_does_not_supply_stale_game_presence(self):
        desk=Mock();desk.api.return_value={'lenovo_agent':'offline','agent_info':{'game_ready':True,'game_pid':42}}
        loader=Mock();loader.load_module.return_value=desk
        with patch.object(recording.importlib.machinery,'SourceFileLoader',return_value=loader):
            self.assertEqual(recording.broker_state(),{})
            desk.api.return_value['lenovo_agent']='online'
            self.assertEqual(recording.broker_state()['game_pid'],42)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.raw = self.root/'match.capture.mp4'
        self.final = self.root/'match.mp4'
        self.raw.write_bytes(b'original raw capture')
        self.cfg = {'recordings_directory': str(self.root), 'channel_handle': '@sirfalski'}
        self.job = {'id': 'match', 'file': str(self.final), 'raw_file': str(self.raw),
                    'raw_size': self.raw.stat().st_size, 'raw_sha256': sunshine.digest(self.raw),
                    'normalize_pending': True, 'delete_after_upload': True, 'phase': 'queued', 'channel_id': 'correct'}

    def tearDown(self):
        self.tmp.cleanup()

    def test_changed_raw_capture_is_held_before_encoding_or_upload(self):
        self.raw.write_bytes(b'x'*self.job['raw_size'])
        with patch.object(recording, 'config', return_value=self.cfg), patch.object(sunshine.subprocess, 'run') as encode:
            with self.assertRaisesRegex(ValueError, 'Raw recording changed'):
                sunshine.normalize_job(self.job)
        encode.assert_not_called()
        self.assertTrue(self.raw.exists())

    def test_recovery_finishes_proven_encode_without_reencoding(self):
        temporary = self.root/'match.encoding.mp4'
        temporary.write_bytes(b'verified encoded video')
        self.job['encoding_ready'] = {'size': temporary.stat().st_size, 'sha256': sunshine.digest(temporary)}
        with patch.object(recording, 'config', return_value=self.cfg), patch.object(sunshine.subprocess, 'run') as encode:
            sunshine.normalize_job(self.job)
        encode.assert_not_called()
        self.assertFalse(self.job['normalize_pending'])
        self.assertEqual(self.final.read_bytes(), b'verified encoded video')
        self.assertTrue(self.raw.exists())

    def test_recovery_does_not_overwrite_an_existing_changed_final(self):
        temporary = self.root/'match.encoding.mp4'
        temporary.write_bytes(b'expected video')
        self.final.write_bytes(b'user changed file')
        self.job['encoding_ready'] = {'size': temporary.stat().st_size, 'sha256': sunshine.digest(temporary)}
        with patch.object(recording, 'config', return_value=self.cfg):
            with self.assertRaisesRegex(ValueError, 'Final recording changed'):
                sunshine.normalize_job(self.job)
        self.assertEqual(self.final.read_bytes(), b'user changed file')
        self.assertTrue(temporary.exists())

    def test_failed_encode_retains_raw_and_sets_retry_instead_of_uploading(self):
        path = self.root/'job.json'; save_json(path, self.job)
        client = Mock(); client.configured.return_value = True
        with patch.object(recording, 'config', return_value=self.cfg), patch.object(recording, 'Client', return_value=client), \
             patch.object(sunshine, 'normalize_job', side_effect=subprocess.CalledProcessError(1, ['ffmpeg'])):
            recording.upload_one(path)
        result = json.loads(path.read_text())
        self.assertIn('retry_at', result)
        self.assertTrue(self.raw.exists())
        client.upload.assert_not_called()

    def test_short_raw_capture_is_skipped_before_encoding(self):
        path = self.root / 'job.json'
        save_json(path, self.job)
        metadata = {'streams': [{'codec_type': 'video'}], 'format': {'duration': '1'}}
        client = Mock()
        with patch.object(recording, 'config', return_value=self.cfg), \
             patch.object(recording, 'Client', return_value=client), \
             patch.object(recording, 'inspect_video', return_value=metadata), \
             patch.object(sunshine.subprocess, 'run') as encode:
            recording.upload_one(path)

        encode.assert_not_called()
        client.upload.assert_not_called()
        job = recording.read_json(path)
        self.assertEqual(job['phase'], 'skipped_invalid')
        self.assertTrue(job['local_deleted'])
        self.assertTrue(job['raw_local_deleted'])
        self.assertFalse(self.raw.exists())

    def test_both_files_wait_for_processing_then_delete_after_verification(self):
        self.final.write_bytes(b'encoded file')
        self.job.update(normalize_pending=False, size=self.final.stat().st_size,
                        sha256=sunshine.digest(self.final), video_id='video', error='Transient verification delay', retry_at=1)
        path = self.root/'job.json'; save_json(path, self.job)
        client = Mock(); client.configured.return_value = True
        video = {'snippet': {'channelId': 'correct'}, 'status': {'privacyStatus': 'unlisted', 'uploadStatus': 'uploaded'},
                 'processingDetails': {'processingStatus': 'processing'}}
        client.video.return_value = video
        with patch.object(recording, 'config', return_value=self.cfg), patch.object(recording, 'Client', return_value=client), \
             patch.object(recording, 'notify'):
            recording.upload_one(path)
            self.assertTrue(self.raw.exists()); self.assertTrue(self.final.exists())
            video['status']['uploadStatus'] = 'processed'; video['processingDetails']['processingStatus'] = 'succeeded'
            recording.upload_one(path)
        self.assertFalse(self.raw.exists()); self.assertFalse(self.final.exists())
        result = json.loads(path.read_text())
        self.assertTrue(result['local_deleted']); self.assertTrue(result['raw_local_deleted'])
        self.assertNotIn('error',result);self.assertNotIn('retry_at',result)

    def test_channel_verification_holds_both_files_then_retry_uploads_and_deletes_them(self):
        self.final.write_bytes(b'encoded file')
        self.job.update(normalize_pending=False,size=self.final.stat().st_size,sha256=sunshine.digest(self.final),duration=954.595)
        path=self.root/'job.json';save_json(path,self.job)
        client=Mock();client.configured.return_value=True
        client.upload.side_effect=ChannelVerificationRequired('Phone verification required')
        client.video.return_value={'snippet':{'channelId':'correct'},'status':{'privacyStatus':'unlisted','uploadStatus':'processed'},
                                   'processingDetails':{'processingStatus':'succeeded'}}
        metadata = {'streams': [{'codec_type': 'video'}], 'format': {'duration': '954.595'}}
        with patch.object(recording,'config',return_value=self.cfg),patch.object(recording,'Client',return_value=client), \
             patch.object(recording, 'inspect_video', return_value=metadata), \
             patch.object(recording,'notify'):
            recording.upload_one(path)
            held=json.loads(path.read_text())
            self.assertEqual(held['phase'],'waiting_channel_verification')
            self.assertNotIn('video_id',held)
            self.assertTrue(self.raw.exists());self.assertTrue(self.final.exists())
            client.upload.side_effect=None;client.upload.return_value='new-video'
            recording.upload_one(path)
        done=json.loads(path.read_text())
        self.assertTrue(done['youtube_verified']);self.assertTrue(done['local_deleted']);self.assertTrue(done['raw_local_deleted'])
        self.assertNotIn('error',done);self.assertNotIn('retry_at',done)

    def test_modified_raw_is_preserved_even_when_youtube_is_verified(self):
        self.final.write_bytes(b'encoded file')
        self.job.update(youtube_verified=True, size=self.final.stat().st_size, sha256=sunshine.digest(self.final))
        self.raw.write_bytes(b'x'*self.job['raw_size'])
        path = self.root/'job.json'; save_json(path, self.job)
        with patch.object(recording, 'config', return_value=self.cfg):
            recording.upload_one(path)
        self.assertTrue(self.raw.exists())
        result = json.loads(path.read_text())
        self.assertIn('error', result)
        self.assertFalse(result.get('raw_local_deleted', False))


if __name__ == '__main__':
    unittest.main()
