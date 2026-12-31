import contextlib
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import capture_app
import clip_export
import local_backend
import recording
import recording_merge
import youtube_upload


class UploadFixture(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.queue = self.root/'uploads'
        self.queue.mkdir()
        for field, value in [('DIRECTORY', self.root), ('QUEUE', self.queue),
                             ('LOGS', self.root/'logs'), ('STATE', self.root/'state.json')]:
            self.stack.enter_context(patch.object(recording, field, value))
        self.session = 'a'*32
        self.path = self.queue/(self.session+'.json')
        self.write({'id': self.session, 'phase': 'queued'})

    def write(self, job):
        recording.save_json(self.path, job)


class ManualUploadTests(UploadFixture):
    def test_upload_attempts_newest_recordings_first_and_skips_jobs_in_backoff(self):
        self.write({'phase': 'queued', 'created': '2026-12-05T23:15:00+07:00'})
        newest = self.queue / ('b' * 32 + '.json')
        middle = self.queue / ('c' * 32 + '.json')
        legacy = self.queue / ('d' * 32 + '.json')
        deferred = self.queue / ('e' * 32 + '.json')
        recording.save_json(newest, {'phase': 'queued', 'created': '2026-12-05T18:00:00Z', 'hold_upload': True})
        recording.save_json(middle, {'phase': 'queued', 'created': '2026-12-06T00:15:00+07:00'})
        recording.save_json(legacy, {'phase': 'queued'})
        recording.save_json(deferred, {'phase': 'retry', 'created': '2026-12-06T10:00:00+07:00',
                                       'retry_at': recording.time.time() + 3600})

        with patch.object(recording, 'config', return_value={}), \
             patch.object(recording.subprocess, 'Popen'), \
             patch.object(recording, 'upload_one') as upload:
            self.assertEqual(recording.main(['upload']), 0)

        self.assertEqual([attempt.args[0] for attempt in upload.call_args_list],
                         [newest, middle, self.path, legacy])


class UploadValidationTests(UploadFixture):
    def setUp(self):
        super().setUp()
        self.video = self.root / 'recording.mp4'
        self.video.write_bytes(b'recording')
        self.write({'id': self.session, 'file': str(self.video), 'phase': 'queued', 'duration': 60,
                    'channel_id': 'channel', 'size': self.video.stat().st_size,
                    'sha256': hashlib.sha256(b'recording').hexdigest(),
                    'delete_after_upload': True})
        self.cfg = {'channel_handle': '@sirfalski', 'recordings_directory': str(self.root)}
        self.client = Mock()
        self.client.upload.return_value = 'video'
        self.client.video.return_value = {'snippet': {'channelId': 'channel'},
                                          'status': {'privacyStatus': 'unlisted'}}

    def test_manual_upload_skips_short_video_track_even_with_longer_container(self):
        metadata = {'streams': [{'codec_type': 'video', 'duration': '1', 'nb_frames': '60'}],
                    'format': {'duration': '60'}}
        with patch.object(recording, 'config', return_value=self.cfg), \
             patch.object(recording, 'Client', return_value=self.client), \
             patch.object(recording, 'inspect_video', return_value=metadata) as inspect, \
             patch.object(recording.subprocess, 'Popen') as popen:
            self.assertEqual(recording.main(['upload']), 0)
            self.assertEqual(recording.main(['upload']), 0)
            recording.start_session_upload(self.session)

        inspect.assert_called_once_with(self.video)
        popen.assert_called_once()
        self.client.upload.assert_not_called()
        job = recording.read_json(self.path)
        self.assertEqual(job['phase'], 'skipped_invalid')
        self.assertIn('10 detik', job['error'])
        self.assertNotIn('retry_at', job)
        self.assertTrue(job['local_deleted'])
        self.assertFalse(self.video.exists())

    def test_automatic_match_upload_skips_and_deletes_short_clip(self):
        job = recording.read_json(self.path)
        job.update(net_session='20261229-210155-6479d8')
        self.write(job)
        metadata = {'streams': [{'codec_type': 'video', 'duration': '10.956667', 'nb_frames': '657'}],
                    'format': {'duration': '10.956667'}}
        with patch.object(recording, 'config', return_value=self.cfg), \
             patch.object(recording, 'Client', return_value=self.client), \
             patch.object(recording, 'inspect_video', return_value=metadata):
            recording.upload_one(self.path)
        job = recording.read_json(self.path)
        self.assertEqual(job['phase'], 'skipped_invalid')
        self.assertIn('120 detik', job['error'])
        self.assertTrue(job['local_deleted'])
        self.assertFalse(self.video.exists())
        self.client.upload.assert_not_called()

    def test_automatic_match_upload_accepts_two_minute_clip(self):
        job = recording.read_json(self.path)
        job.update(net_session='20261229-210155-6479d8')
        self.write(job)
        metadata = {'streams': [{'codec_type': 'video', 'duration': '120', 'nb_frames': '7200'}],
                    'format': {'duration': '120'}}
        with patch.object(recording, 'config', return_value=self.cfg), \
             patch.object(recording, 'Client', return_value=self.client), \
             patch.object(recording, 'inspect_video', return_value=metadata):
            recording.upload_one(self.path)
        self.assertEqual(recording.read_json(self.path)['phase'], 'processing')
        self.client.upload.assert_called_once()

    def test_invalid_recording_is_kept_when_delete_after_upload_is_disabled(self):
        job = recording.read_json(self.path)
        job['delete_after_upload'] = False
        self.write(job)
        metadata = {'streams': [{'codec_type': 'video', 'duration': '1', 'nb_frames': '60'}],
                    'format': {'duration': '1'}}
        with patch.object(recording, 'config', return_value=self.cfg), \
             patch.object(recording, 'Client', return_value=self.client), \
             patch.object(recording, 'inspect_video', return_value=metadata), \
             patch.object(recording, 'validated_upload_duration',
                          side_effect=recording.InvalidRecording('terlalu pendek')):
            recording.upload_one(self.path)
        self.assertTrue(self.video.exists())
        self.assertFalse(recording.read_json(self.path).get('local_deleted'))

    def test_automatic_upload_exits_without_retry_for_corrupt_video(self):
        with patch.object(recording, 'config', return_value=self.cfg), \
             patch.object(recording, 'Client', return_value=self.client), \
             patch.object(recording.subprocess, 'run', return_value=Mock(returncode=1)), \
             patch.object(recording.subprocess, 'Popen'), \
             patch.object(recording.time, 'sleep', side_effect=AssertionError('Invalid video retried')):
            recording.upload_session(self.session)

        self.client.upload.assert_not_called()
        job = recording.read_json(self.path)
        self.assertEqual(job['phase'], 'skipped_invalid')
        self.assertTrue(job['local_deleted'])
        self.assertFalse(self.video.exists())

    def test_upload_accepts_video_at_minimum_duration_without_stream_duration(self):
        metadata = {'streams': [{'codec_type': 'video'}], 'format': {'duration': '10'}}
        with patch.object(recording, 'config', return_value=self.cfg), \
             patch.object(recording, 'Client', return_value=self.client), \
             patch.object(recording, 'inspect_video', return_value=metadata) as inspect:
            recording.upload_one(self.path)

        inspect.assert_called_once_with(self.video)
        self.client.upload.assert_called_once()
        self.assertEqual(recording.read_json(self.path)['duration'], 10)
        self.assertEqual(recording.read_json(self.path)['phase'], 'processing')

    def test_daily_limit_defers_new_uploads_without_blocking_verification(self):
        other = self.queue / ('b' * 32 + '.json')
        recording.save_json(other, {**recording.read_json(self.path), 'id': other.stem})
        self.client.upload.side_effect = recording.ChannelUploadLimitReached('Channel upload limit reached')
        with patch.object(recording, 'config', return_value=self.cfg), \
             patch.object(recording, 'Client', return_value=self.client), \
             patch.object(recording, 'validated_upload_duration', return_value=60), \
             patch.object(recording.subprocess, 'Popen'), patch.object(recording, 'notify') as notify, \
             patch.object(recording.time, 'time', return_value=100), \
             patch.object(recording.time, 'sleep') as sleep:
            recording.upload_session(self.session)
            recording.upload_session(self.session)
            recording.upload_session(other.stem)
            for path in (self.path, other):
                job = recording.read_json(path)
                self.assertEqual(job['phase'], 'waiting_upload_limit')
                self.assertEqual(job['retry_at'], 100 + 24 * 60 * 60)
            recording.save_json(other, {**recording.read_json(other), 'video_id': 'video'})
            recording.upload_one(other)

        self.client.upload.assert_called_once()
        self.client.video.assert_called_once_with('video')
        self.assertEqual(recording.read_json(other)['phase'], 'processing')
        notify.assert_not_called()
        sleep.assert_not_called()


class SessionUploadTests(UploadFixture):
    def test_finished_recording_starts_detached_uploader_for_only_its_id(self):
        with patch.object(recording.subprocess, 'Popen', return_value=Mock(pid=42)) as popen:
            self.assertEqual(recording.start_session_upload(self.session), 42)
        self.assertEqual(popen.call_args.args[0][-2:], ['_upload', self.session])
        self.assertTrue(popen.call_args.kwargs['start_new_session'])

    def test_worker_is_not_started_again_while_its_log_is_locked(self):
        recording.LOGS.mkdir()
        path = recording.LOGS / (self.session + '-upload.log')
        with path.open('ab') as log, patch.object(recording.subprocess, 'Popen') as popen:
            recording.fcntl.flock(log, recording.fcntl.LOCK_EX | recording.fcntl.LOCK_NB)
            self.assertIsNone(recording.start_session_upload(self.session))
        popen.assert_not_called()

    def test_missing_held_or_completed_jobs_do_not_start_a_process(self):
        with patch.object(recording.subprocess, 'Popen') as popen:
            for job in ({'hold_upload': True}, {'phase': 'uploaded'}):
                self.write(job)
                recording.start_session_upload(self.session)
            self.path.unlink()
            recording.start_session_upload(self.session)
        popen.assert_not_called()

    def test_rejects_path_traversal_before_opening_a_job(self):
        with self.assertRaises(ValueError):
            recording.start_session_upload('../recording')
        with self.assertRaises(ValueError):
            recording.upload_session('../recording')

    def test_waits_for_processing_and_exits_after_verification_without_scanning_old_jobs(self):
        other = self.queue/('b'*32+'.json')
        other.write_text(json.dumps({'phase': 'queued'}))
        previous = other.read_bytes()
        calls = []
        def upload(path, run):
            calls.append(path)
            self.write({'phase': 'processing'} if len(calls) == 1 else
                       {'phase': 'uploaded', 'youtube_verified': True})
        awake = Mock()
        with patch.object(recording, 'upload_one', side_effect=upload), \
             patch.object(recording.subprocess, 'Popen', return_value=awake), \
             patch.object(recording.UploadRun, 'wait') as wait:
            recording.upload_session(self.session)
        self.assertEqual(calls, [self.path, self.path])
        wait.assert_called_once_with(15)
        self.assertEqual(other.read_bytes(), previous)
        awake.terminate.assert_called_once()
        awake.wait.assert_called_once()

    def test_uploader_backs_off_polling_and_keeps_verifying_after_max_wait(self):
        fake_time = [0.0]
        waits = []
        calls = []

        def wait(seconds):
            waits.append(seconds)
            fake_time[0] += seconds

        def upload(path, run):
            calls.append(path)
            if len(calls) == 1:
                self.write({'id': self.session, 'phase': 'processing', 'auto_upload': True,
                            'video_id': 'video', 'url': 'https://youtu.be/video'})
            elif len(calls) == 2:
                fake_time[0] += 305
            elif len(calls) == 3:
                fake_time[0] += 1600
            elif len(calls) == 4:
                fake_time[0] += 7300
            else:
                self.write({'id': self.session, 'phase': 'uploaded', 'auto_upload': True,
                            'youtube_verified': True, 'local_deleted': True})

        with patch.object(recording, 'upload_one', side_effect=upload), \
             patch.object(recording.subprocess, 'Popen'), \
             patch.object(recording.time, 'monotonic', side_effect=lambda: fake_time[0]), \
             patch.object(recording.UploadRun, 'wait', side_effect=wait):
            recording.upload_session(self.session)
        self.assertEqual(len(calls), 5)
        self.assertEqual(waits, [15, 60, 300, 900])

    def test_new_uploader_resumes_stale_processing_jobs(self):
        stale = 'b' * 32
        recording.save_json(self.queue / (stale + '.json'),
                            {'id': stale, 'phase': 'processing', 'auto_upload': True,
                             'video_id': 'video', 'url': 'https://youtu.be/video'})
        with patch.object(recording.subprocess, 'Popen', return_value=Mock(pid=42)) as popen:
            self.assertEqual(recording.start_session_upload(self.session), 42)
        sessions = sorted(call.args[0][-1] for call in popen.call_args_list)
        self.assertEqual(sessions, sorted([self.session, stale]))

    def test_missing_auth_stops_instead_of_polling_indefinitely(self):
        def upload(path, run): self.write({'phase': 'waiting_auth'})
        with patch.object(recording, 'upload_one', side_effect=upload) as attempt, \
             patch.object(recording.subprocess, 'Popen'), patch.object(recording, 'notify') as notify, \
             patch.object(recording.time, 'sleep') as sleep:
            recording.upload_session(self.session)
        self.assertEqual(attempt.call_args.args[0], self.path)
        attempt.assert_called_once()
        notify.assert_called_once()
        sleep.assert_not_called()
        self.assertTrue(self.path.exists())

    def test_successful_processing_check_after_login_clears_stale_auth_error(self):
        self.write({'id': self.session, 'phase': 'processing', 'video_id': 'video',
                    'channel_id': 'channel', 'error': 'Google OAuth: invalid_grant.', 'retry_at': 1})
        pending = {'snippet': {'channelId': 'channel'}, 'status': {'privacyStatus': 'unlisted'}}
        processed = {**pending, 'status': {'privacyStatus': 'unlisted', 'uploadStatus': 'processed'},
                     'processingDetails': {'processingStatus': 'succeeded'}}
        cfg = {'channel_handle': '@sirfalski', 'recordings_directory': str(self.root)}
        client = Mock()
        client.video.side_effect = [pending, processed]

        with patch.object(recording, 'config', return_value=cfg), \
             patch.object(recording, 'Client', return_value=client), \
             patch.object(recording, 'delete_verified_recording', return_value=False), \
             patch.object(recording.subprocess, 'Popen'), patch.object(recording, 'notify') as notify, \
             patch.object(recording.UploadRun, 'wait') as wait:
            recording.upload_session(self.session)

        wait.assert_called_once_with(15)
        client.upload.assert_not_called()
        notify.assert_called_once_with('Upload Unlisted selesai: https://youtu.be/video')
        self.assertTrue(recording.read_json(self.path)['youtube_verified'])

    def test_second_finished_recording_waits_for_lock_and_is_not_lost(self):
        second = 'b'*32
        second_path = self.queue/(second+'.json')
        recording.save_json(second_path, {'phase': 'queued'})
        entered = threading.Event()
        release = threading.Event()
        calls, errors = [], []
        def upload(path, run):
            calls.append(path)
            if path == self.path:
                entered.set()
                if not release.wait(3): raise RuntimeError('Test upload did not release')
            recording.save_json(path, {'phase': 'uploaded', 'youtube_verified': True})
        def run(session):
            try: recording.upload_session(session)
            except Exception as error: errors.append(error)
        with patch.object(recording, 'upload_one', side_effect=upload), \
             patch.object(recording.subprocess, 'Popen'):
            first = threading.Thread(target=run, args=(self.session,))
            first.start()
            self.assertTrue(entered.wait(3))
            next_upload = threading.Thread(target=run, args=(second,))
            next_upload.start()
            release.set()
            first.join(3)
            next_upload.join(3)
        self.assertFalse(first.is_alive())
        self.assertFalse(next_upload.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(calls, [self.path, second_path])


    def test_login_resumes_automatic_jobs_without_uploading_old_manual_jobs(self):
        self.write({'id': self.session, 'phase': 'waiting_auth', 'auto_upload': True})
        second = self.queue/('b'*32+'.json')
        recording.save_json(second, {'id': 'b'*32, 'phase': 'queued'})
        channel = {'id': 'channel', 'snippet': {'customUrl': '@sirfalski', 'title': 'Game'}}
        client = Mock()
        client.authorize.return_value = channel
        with patch.object(recording, 'config', return_value={'channel_handle': '@sirfalski'}), \
             patch.object(recording, 'Client', return_value=client), \
             patch.object(recording, 'start_session_upload') as start, \
             patch.object(recording, 'queue_service') as service:
            self.assertEqual(recording.main(['youtube-auth']), 0)
        start.assert_called_once_with(self.session)
        service.assert_not_called()


class UploadHoldTests(UploadFixture):
    def test_hold_prevents_new_workers_and_manual_pilot_release(self):
        pilot = self.queue / 'pilot.json'
        recording.save_json(pilot, {'hold_upload': True})
        self.assertEqual(recording.set_upload_hold(True), {'held': True})
        with patch.object(recording.subprocess, 'Popen') as popen:
            self.assertIsNone(recording.start_session_upload(self.session))
            recording.upload_session(self.session)
            self.assertEqual(recording.main(['upload']), 1)
        popen.assert_not_called()
        self.assertTrue(recording.read_json(pilot)['hold_upload'])
        self.assertEqual(recording.read_json(self.path)['phase'], 'queued')

    def test_sync_selects_ready_auto_jobs_newest_first_and_keeps_backoff(self):
        self.write({'phase': 'queued', 'auto_upload': True, 'created': '2026-12-06T00:00:00Z'})
        newest = self.queue / 'processing.json'
        recording.save_json(newest, {'phase': 'processing', 'auto_upload': True, 'video_id': 'video',
                                    'created': '2026-12-07T00:00:00Z'})
        for name, fields in {
            'manual': {},
            'pilot': {'auto_upload': True, 'hold_upload': True},
            'invalid': {'auto_upload': True, 'phase': recording.UPLOAD_SKIPPED},
            'complete': {'auto_upload': True, 'phase': 'uploaded'},
            'deferred': {'auto_upload': True, 'retry_at': recording.time.time() + 60},
        }.items():
            recording.save_json(self.queue / (name + '.json'), {'phase': 'queued', **fields})
        recording.set_upload_hold(True)
        with patch.object(recording, 'config', return_value={'channel_handle': '@sirfalski'}), \
             patch.object(recording.subprocess, 'Popen') as popen, \
             patch.object(recording, 'upload_path') as upload:
            self.assertEqual(recording.set_upload_hold(False), {'held': False, 'scheduled': 2, 'deferred': 1})
            generation = popen.call_args.args[0][-1]
            recording.sync_uploads(generation)
        popen.assert_called_once()
        self.assertEqual([call.args[0] for call in upload.call_args_list], [newest, self.path])

    def test_channel_limit_defers_new_videos_but_allows_existing_video_verification(self):
        self.write({'phase': 'queued', 'auto_upload': True})
        processing = self.queue / 'processing.json'
        recording.save_json(processing, {'phase': 'processing', 'auto_upload': True, 'video_id': 'video'})
        recording.save_json(self.root / recording.UPLOAD_LIMIT_FILE,
                            {'channel': '@sirfalski', 'retry_at': recording.time.time() + 60})
        self.assertEqual(recording.ready_uploads(automatic=True, channel='@sirfalski'), ([processing], 1))

    def test_running_upload_pauses_between_chunks_and_resumes_the_same_session(self):
        video = self.root / 'recording.mp4'
        video.write_bytes(b'012345678')
        self.write({'id': self.session, 'phase': 'queued', 'auto_upload': True,
                    'file': str(video), 'size': 9, 'title': 'Match'})
        cfg = {'channel_handle': '@sirfalski', 'recordings_directory': str(self.root)}
        session_url = youtube_upload.UPLOAD + '?upload_id=fixture'
        ranges = []

        def request(url, method, data=None, headers=None):
            if method == 'POST':
                return 200, {'Location': session_url}, {}
            self.assertEqual(url, session_url)
            chunk_range = headers['Content-Range']
            ranges.append(chunk_range)
            if chunk_range == 'bytes 0-3/9':
                recording.set_upload_hold(True)
                return 308, {}, {}
            if chunk_range == 'bytes */9':
                return 308, {'Range': 'bytes=0-3'}, {}
            if chunk_range == 'bytes 4-7/9':
                return 308, {}, {}
            return 201, {}, {'id': 'video'}

        processed = {'snippet': {'channelId': 'channel'},
                     'status': {'privacyStatus': 'unlisted', 'uploadStatus': 'processed'},
                     'processingDetails': {'processingStatus': 'succeeded'}}
        previous_run = recording.UploadRun()
        with patch.object(recording, 'config', return_value=cfg), \
             patch.object(recording, 'validated_upload_duration', return_value=60), \
             patch.object(recording.Client, 'configured', return_value=True), \
             patch.object(recording.Client, 'channel', return_value={'id': 'channel'}), \
             patch.object(recording.Client, 'video', return_value=processed) as verify, \
             patch.object(recording.Client, 'request', side_effect=request), \
             patch.object(youtube_upload, 'CHUNK_SIZE', 4), \
             patch.object(recording.subprocess, 'Popen') as popen, \
             patch.object(recording, 'notify'):
            recording.upload_session(self.session, run=previous_run)
            self.assertEqual(ranges, ['bytes 0-3/9'])
            verify.assert_not_called()
            popen.return_value.terminate.assert_called_once()
            self.assertEqual(recording.read_json(self.path)['upload_session'], session_url)
            self.assertEqual(recording.read_json(self.path)['bytes_uploaded'], 4)
            self.assertNotIn('error', recording.read_json(self.path))
            self.assertEqual(recording.set_upload_hold(False)['scheduled'], 1)
            with self.assertRaises(recording.UploadPaused):
                previous_run.check()
            recording.sync_uploads(recording.upload_control()['generation'])
        self.assertEqual(ranges, ['bytes 0-3/9', 'bytes */9', 'bytes 4-7/9', 'bytes 8-8/9'])
        self.assertTrue(recording.read_json(self.path)['youtube_verified'])
        self.assertTrue(video.exists())


class ClipRecoveryTests(UploadFixture):
    def write_state(self):
        sid = 'b' * 32
        raw = self.root / 'match.capture.mp4'
        raw.write_bytes(b'video')
        state = {'id': sid, 'pid': 999999, 'phase': 'recording',
                 'started': '2026-12-31T12:00:00+07:00', 'recording_started_at': 1798765205.25,
                 'raw_file': str(raw), 'final_file': str(self.root / 'match.mp4'),
                 'test': False, 'net_session': '20261231-120000-abcdef', 'duration': 60.0,
                 'stop_file': str(self.root / 'stop')}
        sessions = self.root / 'sessions'
        sessions.mkdir()
        state_path = sessions / (sid + '.json')
        recording.save_json(state_path, state)
        return state_path, sessions

    def test_recovery_exports_clips_before_merge_sees_job(self):
        state_path, sessions = self.write_state()
        job_path = self.queue / (recording.read_json(state_path)['id'] + '.json')
        seen = {}
        result = {'status': 'done', 'clips': [{'path': '/tmp/clip.mp4'}], 'errors': []}
        def fake_export(job, cfg=None):
            seen['exists'] = job_path.exists()
            seen['merge'] = merge.call_count
            return result
        with patch.object(local_backend, 'SESSIONS', sessions), \
             patch.object(recording, 'config', return_value={'recordings_directory': str(self.root), 'merge_enabled': True}), \
             patch.object(recording, 'inspect_video', return_value={'format': {'duration': 60}}), \
             patch.object(capture_app, 'own_process', return_value=False), \
             patch.object(clip_export, 'export_clips_for_job', side_effect=fake_export), \
             patch.object(recording, 'start_merge_watcher') as merge:
            local_backend.recover_recordings()
        self.assertFalse(seen['exists'])
        self.assertEqual(seen['merge'], 0)
        job = recording.read_json(job_path)
        self.assertEqual(job['clip_export'], result)
        self.assertEqual(job['phase'], 'pending_merge')
        merge.assert_called_once()

    def test_crash_during_export_lets_recovery_rerun_before_queueing(self):
        state_path, sessions = self.write_state()
        job_path = self.queue / (recording.read_json(state_path)['id'] + '.json')
        calls = []
        def crash_export(job, cfg=None):
            calls.append('crash')
            raise KeyboardInterrupt()
        result = {'status': 'done', 'clips': [{'path': '/tmp/clip.mp4'}], 'errors': []}
        def ok_export(job, cfg=None):
            calls.append('ok')
            return result
        with patch.object(local_backend, 'SESSIONS', sessions), \
             patch.object(recording, 'config', return_value={'recordings_directory': str(self.root)}), \
             patch.object(recording, 'inspect_video', return_value={'format': {'duration': 60}}), \
             patch.object(capture_app, 'own_process', return_value=False), \
             patch.object(recording, 'start_merge_watcher'):
            with patch.object(clip_export, 'export_clips_for_job', side_effect=crash_export):
                with self.assertRaises(KeyboardInterrupt):
                    local_backend.recover_recordings()
            self.assertFalse(job_path.exists())
            with patch.object(clip_export, 'export_clips_for_job', side_effect=ok_export):
                local_backend.recover_recordings()
        self.assertEqual(calls, ['crash', 'ok'])
        job = recording.read_json(job_path)
        self.assertEqual(job['clip_export'], result)

    def test_merge_deletion_preserves_clips_directory(self):
        source = self.root / 'match.mp4'
        source.write_bytes(b'video')
        member_id = 'c' * 32
        recording.save_json(self.queue / (member_id + '.json'), {
            'id': member_id, 'file': str(source), 'raw_file': str(source),
            'size': len(b'video'), 'sha256': hashlib.sha256(b'video').hexdigest()})
        clip = self.root / 'Clips' / 'clip.mp4'
        clip.parent.mkdir()
        clip.write_bytes(b'clip')
        recording_merge.delete_members({'members': [{'id': member_id}]},
                                       queue=self.queue, directory=self.root)
        self.assertFalse(source.exists())
        self.assertEqual(clip.read_bytes(), b'clip')


class RecordingCompletionTests(UploadFixture):
    def run_recording(self, test=False, upload_error=None, capture_failure=None, capture_event=None,
                      net_session=None, metadata_duration='60', **settings):
        cfg = {'backend': 'local', 'recordings_directory': str(self.root),
               'capture_width': 1280, 'capture_height': 720, 'capture_fps': 60,
               'upload_raw': True, **settings}
        script = "from pathlib import Path; import sys; Path(sys.argv[1]).write_bytes(b'closed-video')"
        if capture_event:
            script += ("; import time; print(" + repr(json.dumps(capture_event)) + ", flush=True); time.sleep(.35)")
        if capture_failure:
            script += ("; import json; print(json.dumps({'phase':'recording'}), flush=True)"
                       "; print(" + repr(json.dumps(capture_failure)) + ", flush=True); sys.exit(1)")
        self.root.joinpath('logs').mkdir(exist_ok=True)
        with patch.object(recording, 'config', return_value=cfg), \
             patch.object(local_backend, 'SESSIONS', self.root/'sessions'), \
             patch.object(local_backend.signal, 'signal'), \
             patch.object(local_backend, 'probe', return_value={'game_running': True, 'game_pid': 42, 'window': {'id': 7}}), \
             patch.object(recording, 'inspect_video', return_value={
                 'streams': [{'codec_type': 'video', 'nb_frames': '60'}],
                 'format': {'duration': metadata_duration}}), \
             patch.object(capture_app, 'capture_command', side_effect=lambda args: [sys.executable, '-c', script, args[1]]) as command, \
             patch.object(recording, 'start_session_upload', side_effect=upload_error) as start:
            local_backend.record_worker(self.session, test=test, seconds=1, net_session=net_session)
        self.capture_arguments = command.call_args.args[0]
        return start

    def test_default_buffer_is_five_frames_and_keeps_720p60_without_frame_diagnostics(self):
        self.run_recording(test=True)
        args = self.capture_arguments
        for flag, expected in (('--queue-depth', '5'), ('--fps', '60'), ('--width', '1280'), ('--height', '720')):
            self.assertEqual(args[args.index(flag) + 1], expected)
        self.assertNotIn('--diagnostics', args)
        self.assertEqual(args[args.index('--pacing') + 1], 'display')
        self.assertEqual(recording.read_json(recording.STATE)['queue_depth'], 5)

    def test_buffer_can_be_tuned_within_native_limits(self):
        for depth in (3, 8):
            self.run_recording(test=True, capture_queue_depth=depth)
            args = self.capture_arguments
            self.assertEqual(args[args.index('--queue-depth') + 1], str(depth))

    def test_invalid_buffer_is_rejected_before_capture_or_upload(self):
        for depth in (2, 9):
            with self.subTest(depth=depth), self.assertRaisesRegex(ValueError, 'capture_queue_depth'), \
                 patch.object(capture_app, 'capture_command') as command:
                self.run_recording(capture_queue_depth=depth)
            command.assert_not_called()

    def test_capped_pacing_remains_available_without_a_rebuild(self):
        self.run_recording(test=True, capture_pacing='capped')
        args = self.capture_arguments
        self.assertEqual(args[args.index('--pacing') + 1], 'capped')

    def test_unknown_pacing_is_rejected_before_capture(self):
        with self.assertRaisesRegex(ValueError, 'capture_pacing'), \
             patch.object(capture_app, 'capture_command') as command:
            self.run_recording(capture_pacing='unknown')
        command.assert_not_called()

    def test_effective_native_pacing_is_saved_when_fast_display_falls_back(self):
        self.run_recording(test=True, capture_event={'phase': 'recording', 'pacing': 'capped',
            'display_refresh_rates': [120], 'capture_interval_seconds': 1/60})
        state = recording.read_json(recording.STATE)
        self.assertEqual(state['capture_pacing_requested'], 'display')
        self.assertEqual(state['capture_pacing'], 'capped')
        self.assertEqual(state['display_refresh_rates'], [120])
        self.assertAlmostEqual(state['capture_interval_seconds'], 1/60)

    def test_short_recording_is_skipped_and_deleted_without_queueing(self):
        self.path.unlink()
        start = self.run_recording(merge_enabled=True, net_session='20261211-202128-fe86e5',
                                   metadata_duration='1.3')
        start.assert_not_called()
        self.assertFalse(self.path.exists())
        state = recording.read_json(recording.STATE)
        self.assertEqual(state['phase'], 'skipped_invalid')
        self.assertIn('di bawah minimum', state['error'])
        self.assertTrue(state['local_deleted'])
        self.assertFalse(Path(state['raw_file']).exists())

    def test_completed_manual_recording_automatically_uploads_without_queue_service(self):
        start = self.run_recording()
        start.assert_called_once_with(self.session)
        job = recording.read_json(self.path)
        self.assertEqual(job['phase'], 'queued')
        self.assertFalse(job['normalize_pending'])
        self.assertTrue(job['auto_upload'])
        self.assertTrue(Path(job['file']).exists())

    def test_clip_export_runs_before_merge_sees_job_and_records_result(self):
        self.path.unlink(missing_ok=True)
        self.root.joinpath('logs').mkdir(exist_ok=True)
        cfg = {'backend': 'local', 'recordings_directory': str(self.root),
               'capture_width': 1280, 'capture_height': 720, 'capture_fps': 60,
               'upload_raw': True, 'merge_enabled': True}
        script = ("from pathlib import Path; import sys, time, json; "
                  "Path(sys.argv[1]).write_bytes(b'closed-video'); "
                  "print(json.dumps({'phase':'recording','started_at':1798765205.25}), flush=True); time.sleep(.35)")
        seen = {}
        result = {'status': 'done', 'clips': [{'path': '/tmp/clip.mp4'}], 'errors': []}
        def fake_export(job, cfg=None):
            seen['exists'] = self.path.exists()
            seen['merge'] = merge.call_count
            seen['upload'] = upload.call_count
            seen['job'] = dict(job)
            return result
        with patch.object(recording, 'config', return_value=cfg), \
             patch.object(local_backend, 'SESSIONS', self.root/'sessions'), \
             patch.object(local_backend.signal, 'signal'), \
             patch.object(local_backend, 'probe', return_value={'game_running': True, 'game_pid': 42, 'window': {'id': 7}}), \
             patch.object(recording, 'inspect_video', return_value={
                 'streams': [{'codec_type': 'video', 'nb_frames': '60'}],
                 'format': {'duration': '125'}}), \
             patch.object(capture_app, 'capture_command', side_effect=lambda args: [sys.executable, '-c', script, args[1]]), \
             patch.object(clip_export, 'export_clips_for_job', side_effect=fake_export) as export, \
             patch.object(recording, 'start_merge_watcher') as merge, \
             patch.object(recording, 'start_session_upload') as upload:
            local_backend.record_worker(self.session, seconds=1, net_session='20261231-120000-abcdef')
        export.assert_called_once()
        self.assertEqual(seen['job']['recording_started_at'], 1798765205.25)
        self.assertFalse(seen['exists'])
        self.assertEqual(seen['merge'], 0)
        self.assertEqual(seen['upload'], 0)
        job = recording.read_json(self.path)
        self.assertEqual(job['phase'], 'pending_merge')
        self.assertEqual(job['clip_export'], result)
        merge.assert_called_once()
        upload.assert_not_called()

    def test_clip_export_exception_does_not_block_queue_or_upload(self):
        self.path.unlink(missing_ok=True)
        self.root.joinpath('logs').mkdir(exist_ok=True)
        cfg = {'backend': 'local', 'recordings_directory': str(self.root),
               'capture_width': 1280, 'capture_height': 720, 'capture_fps': 60,
               'upload_raw': True}
        script = "from pathlib import Path; import sys; Path(sys.argv[1]).write_bytes(b'closed-video')"
        with patch.object(recording, 'config', return_value=cfg), \
             patch.object(local_backend, 'SESSIONS', self.root/'sessions'), \
             patch.object(local_backend.signal, 'signal'), \
             patch.object(local_backend, 'probe', return_value={'game_running': True, 'game_pid': 42, 'window': {'id': 7}}), \
             patch.object(recording, 'inspect_video', return_value={
                 'streams': [{'codec_type': 'video', 'nb_frames': '60'}],
                 'format': {'duration': '125'}}), \
             patch.object(capture_app, 'capture_command', side_effect=lambda args: [sys.executable, '-c', script, args[1]]), \
             patch.object(clip_export, 'export_clips_for_job', side_effect=RuntimeError('boom')), \
             patch.object(recording, 'start_session_upload') as upload:
            local_backend.record_worker(self.session, seconds=1, net_session='20261231-120000-abcdef')
        job = recording.read_json(self.path)
        self.assertEqual(job['phase'], 'queued')
        self.assertEqual(job['clip_export']['status'], 'error')
        self.assertEqual(job['clip_export']['errors'], ['boom'])
        self.assertEqual(job['clip_export']['clips'], [])
        upload.assert_called_once_with(self.session)

    def test_local_test_pilot_hold_and_explicit_opt_out_do_not_upload(self):
        self.run_recording(test=True).assert_not_called()
        self.run_recording(pilot_hold_upload=True).assert_not_called()
        self.run_recording(auto_upload=False).assert_not_called()

    def test_short_match_recording_below_two_minutes_is_skipped_and_deleted(self):
        self.path.unlink()
        start = self.run_recording(merge_enabled=True, net_session='20261211-202128-fe86e5',
                                   metadata_duration='60')
        start.assert_not_called()
        self.assertFalse(self.path.exists())
        state = recording.read_json(recording.STATE)
        self.assertEqual(state['phase'], 'skipped_invalid')
        self.assertIn('120 detik', state['error'])
        self.assertTrue(state['local_deleted'])
        self.assertFalse(Path(state['raw_file']).exists())

    def test_completed_match_names_its_session_and_waits_for_merge(self):
        start = self.run_recording(merge_enabled=True, net_session='20261211-202128-fe86e5',
                                   metadata_duration='130')
        job = recording.read_json(self.path)
        self.assertEqual(job['phase'], 'pending_merge')
        self.assertEqual(job['net_session'], '20261211-202128-fe86e5')
        start.assert_not_called()

    def test_merge_disabled_keeps_the_immediate_upload_path(self):
        start = self.run_recording(merge_enabled=False, net_session='20261211-202128-fe86e5',
                                   metadata_duration='130')
        job = recording.read_json(self.path)
        self.assertEqual(job['phase'], 'queued')
        start.assert_called_once_with(self.session)

    def test_failure_to_launch_uploader_keeps_valid_recording_queued(self):
        self.run_recording(upload_error=OSError('Cannot launch uploader'))
        self.assertEqual(recording.read_json(recording.STATE)['phase'], 'queued')
        self.assertTrue(Path(recording.read_json(self.path)['file']).exists())

    def test_storage_error_remains_visible_even_when_partial_video_is_valid(self):
        self.run_recording(capture_failure={'phase': 'error', 'error': 'Insufficient storage',
            'error_domain': 'com.apple.ScreenCaptureKit.SCStreamErrorDomain',
            'error_code': -3822, 'reason': 'low_storage'})
        state = recording.read_json(recording.STATE)
        self.assertEqual(state['phase'], 'queued')
        self.assertEqual(state['stop_reason'], 'low_storage')
        self.assertEqual(state['capture_error_code'], -3822)
        self.assertEqual(state['capture_error'], 'Insufficient storage')
        self.assertTrue(state['capture_started'])
        self.assertTrue(Path(recording.read_json(self.path)['file']).exists())

    def test_unexpected_capture_error_is_kept_for_automatic_continuation(self):
        self.run_recording(capture_failure={'phase': 'error', 'error': 'Stream failed', 'reason': 'capture_error'})
        state = recording.read_json(recording.STATE)
        self.assertEqual(state['phase'], 'queued')
        self.assertEqual(state['stop_reason'], 'capture_error')
        self.assertTrue(state['capture_started'])
        self.assertEqual(state['capture_error'], 'Stream failed')


if __name__ == '__main__':
    unittest.main()
