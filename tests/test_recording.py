import hashlib
import json
import io
from pathlib import Path
import tempfile
import unittest
import urllib.error
import urllib.parse
from unittest.mock import Mock, patch

import recording
import youtube_upload as youtube


class VerifiedDeletionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.video = self.root / 'match.mp4'
        self.video.write_bytes(b'completed recorded video')
        self.manifest = {'file': str(self.video), 'size': self.video.stat().st_size,
                         'sha256': hashlib.sha256(self.video.read_bytes()).hexdigest(),
                         'delete_after_upload': True}

    def tearDown(self):
        self.temporary.cleanup()

    def test_unverified_or_processing_upload_does_not_delete_local_recording(self):
        self.assertFalse(youtube.delete_verified_recording(self.manifest, self.root))
        video = {'snippet': {'channelId': 'correct'}, 'status': {'privacyStatus': 'unlisted',
                  'uploadStatus': 'uploaded'}, 'processingDetails': {'processingStatus': 'processing'}}
        self.assertFalse(youtube.verify_video(video, 'correct'))
        self.assertTrue(self.video.exists())

    def test_wrong_channel_or_visibility_is_never_success(self):
        for channel, privacy in [('wrong', 'unlisted'), ('correct', 'public'), ('correct', 'private')]:
            video = {'snippet': {'channelId': channel}, 'status': {'privacyStatus': privacy,
                      'uploadStatus': 'processed'}, 'processingDetails': {'processingStatus': 'succeeded'}}
            with self.assertRaises(youtube.YouTubeError):
                youtube.verify_video(video, 'correct')
        self.assertTrue(self.video.exists())

    def test_verified_unlisted_upload_deletes_only_matching_recording(self):
        video = {'snippet': {'channelId': 'correct'}, 'status': {'privacyStatus': 'unlisted',
                  'uploadStatus': 'processed'}, 'processingDetails': {'processingStatus': 'succeeded'}}
        self.manifest['youtube_verified'] = youtube.verify_video(video, 'correct')
        self.assertTrue(youtube.delete_verified_recording(self.manifest, self.root))
        self.assertFalse(self.video.exists())
        self.assertTrue(youtube.delete_verified_recording(self.manifest, self.root))

    def test_changed_contents_same_size_and_symlinks_are_not_deleted(self):
        self.manifest['youtube_verified'] = True
        self.video.write_bytes(b'x' * self.manifest['size'])
        with self.assertRaises(youtube.YouTubeError):
            youtube.delete_verified_recording(self.manifest, self.root)
        link = self.root / 'link.mp4'
        link.symlink_to(self.video)
        self.manifest['file'] = str(link)
        with self.assertRaises(youtube.YouTubeError):
            youtube.delete_verified_recording(self.manifest, self.root)
        self.assertTrue(self.video.exists())


class ResumableUploadTests(unittest.TestCase):
    def test_tv_client_default_auth_uses_device_code_instead_of_loopback(self):
        with tempfile.TemporaryDirectory() as directory:
            client = youtube.Client(directory)
            youtube.save_json(client.client_path, {'installed': {
                'client_id': 'tv.apps.googleusercontent.com', 'client_secret': 'tv-secret'}})
            opener = Mock()
            def device_login(on_code):
                on_code({'verification_url': 'https://www.google.com/device',
                         'user_code': 'ABCD-EFGH'})
                return {'id': 'correct'}
            with patch.object(client, 'authorize_device', side_effect=device_login), \
                 patch.object(youtube, 'HTTPServer') as loopback, \
                 patch('sys.stdout', new_callable=io.StringIO) as output:
                self.assertEqual(client.authorize(opener), {'id': 'correct'})
            loopback.assert_not_called()
            opener.assert_called_once_with('https://www.google.com/device')
            self.assertIn('ABCD-EFGH', output.getvalue())

    def test_imported_tv_client_uses_device_flow_without_device_flag(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root/'download.json'
            source.write_text(json.dumps({'installed': {
                'client_id': 'tv.apps.googleusercontent.com', 'client_secret': 'tv-secret'}}))
            client = youtube.Client(root/'credentials')
            with patch.object(client, 'authorize_device', return_value={'id': 'correct'}) as device:
                self.assertEqual(client.authorize(Mock(), source), {'id': 'correct'})
            device.assert_called_once()
            self.assertEqual(client.client_config()['client_id'], 'tv.apps.googleusercontent.com')

    def test_desktop_client_keeps_loopback_and_pkce_flow(self):
        with tempfile.TemporaryDirectory() as directory:
            client = youtube.Client(directory)
            youtube.save_json(client.client_path, {'installed': {
                'client_id': 'desktop.apps.googleusercontent.com', 'client_secret': 'desktop-secret',
                'redirect_uris': ['http://localhost']}})
            urls = []
            class Loopback:
                server_port = 12345
                def __init__(self, address, handler):
                    self.handler = handler
                    self.address = address
                def __enter__(self): return self
                def __exit__(self, *_): pass
                def handle_request(self):
                    state = urllib.parse.parse_qs(urllib.parse.urlparse(urls[0]).query)['state'][0]
                    request = self.handler.__new__(self.handler)
                    request.path = '/?' + urllib.parse.urlencode({'state': state, 'code': 'approved-code'})
                    request.send_response = Mock()
                    request.send_header = Mock()
                    request.end_headers = Mock()
                    request.wfile = io.BytesIO()
                    request.do_GET()
            with patch.object(youtube, 'HTTPServer', Loopback), \
                 patch.object(client, 'authorize_device') as device, \
                 patch.object(client, 'token_request', return_value={
                     'access_token': 'access', 'refresh_token': 'refresh', 'expires_in': 3600}) as exchange, \
                 patch.object(client, 'channel', return_value={'id': 'correct'}):
                self.assertEqual(client.authorize(urls.append), {'id': 'correct'})
            device.assert_not_called()
            query = urllib.parse.parse_qs(urllib.parse.urlparse(urls[0]).query)
            self.assertEqual(query['redirect_uri'], ['http://127.0.0.1:12345/'])
            self.assertEqual(query['code_challenge_method'], ['S256'])
            values = exchange.call_args.args[0]
            challenge = youtube.base64.urlsafe_b64encode(hashlib.sha256(
                values['code_verifier'].encode()).digest()).rstrip(b'=').decode()
            self.assertEqual(query['code_challenge'], [challenge])
            self.assertEqual(values['code'], 'approved-code')

    def test_long_video_is_held_before_any_upload_when_phone_verification_is_needed(self):
        client=youtube.Client('/unused')
        response={'items':[{'id':'correct','snippet':{'customUrl':'@sirfalski'},
                            'status':{'longUploadsStatus':'eligible'}}]}
        with patch.object(client,'request',return_value=(200,{},response)) as request:
            with self.assertRaises(youtube.ChannelVerificationRequired):
                client.upload({'duration':954.595},lambda _:None)
        request.assert_called_once()
        self.assertIn('status',urllib.parse.parse_qs(urllib.parse.urlparse(request.call_args.args[0]).query)['part'][0])
        self.assertTrue(request.call_args.args[0].startswith(youtube.API+'channels?'))

    def test_upload_resumes_server_offset(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'video.mp4'
            path.write_bytes(b'0123456789')
            session = youtube.UPLOAD + '?upload_id=existing'
            job = {'file': str(path), 'size': 10, 'title': 'eFootball test', 'duration':954.595,
                   'upload_session': session, 'bytes_uploaded': 2}
            client = youtube.Client(directory)
            calls = []
            def request(url, method='GET', data=None, headers=None):
                calls.append((url, method, data, headers))
                self.assertEqual(url, session)
                self.assertEqual(method, 'PUT')
                if headers['Content-Range'] == 'bytes */10':
                    return 308, {'Range': 'bytes=0-3'}, {}
                if headers['Content-Range'] == 'bytes 4-7/10':
                    self.assertEqual(data, b'4567')
                    return 308, {}, {}
                self.assertEqual(headers['Content-Range'], 'bytes 8-9/10')
                self.assertEqual(data, b'89')
                return 200, {}, {'id': 'completed-video'}
            with patch.object(client, 'channel', return_value={'id': 'expected','status':{'longUploadsStatus':'allowed'}}), \
                 patch.object(client, 'request', side_effect=request), patch.object(youtube, 'CHUNK_SIZE', 4):
                video_id = client.upload(job, lambda value: None)
            self.assertEqual(video_id, 'completed-video')
            self.assertEqual(job['channel_id'], 'expected')
            self.assertEqual(job['bytes_uploaded'], 10)
            self.assertEqual(len(calls), 3)

    def test_expired_session_restarts_as_unlisted_with_a_new_session(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'video.mp4'
            path.write_bytes(b'video')
            expired = youtube.UPLOAD + '?upload_id=expired'
            fresh = youtube.UPLOAD + '?upload_id=fresh'
            job = {'file': str(path), 'size': 5, 'title': 'eFootball test',
                   'upload_session': expired, 'bytes_uploaded': 4}
            client = youtube.Client(directory)
            calls = []

            def request(url, method, data, headers):
                calls.append((url, method))
                if url == expired:
                    return 404, {}, {}
                if method == 'POST':
                    self.assertEqual(json.loads(data)['status']['privacyStatus'], 'unlisted')
                    self.assertIn('notifySubscribers=false', url)
                    return 200, {'Location': fresh}, {}
                self.assertEqual(headers['Content-Range'], 'bytes 0-4/5')
                self.assertEqual(data, b'video')
                return 201, {}, {'id': 'processed-video'}

            with patch.object(client, 'channel', return_value={'id': 'expected'}), \
                 patch.object(client, 'request', side_effect=request):
                self.assertEqual(client.upload(job, lambda _: None), 'processed-video')
            self.assertEqual(calls, [(expired, 'PUT'), (youtube.UPLOAD +
                '?uploadType=resumable&part=snippet,status&notifySubscribers=false', 'POST'), (fresh, 'PUT')])
            self.assertEqual(job['upload_session'], fresh)

    def test_malformed_upload_endpoint_does_not_receive_token(self):
        client = youtube.Client('/unused')
        with patch.object(client, 'token') as token:
            with self.assertRaises(youtube.YouTubeError):
                client.request('https://example.com/steal-upload')
            token.assert_not_called()

    def test_youtube_daily_channel_limit_is_reported_separately(self):
        client = youtube.Client('/unused')
        cases = [{'errors': [{'reason': 'uploadLimitExceeded'}]},
                 {'message': 'The user has exceeded the number of videos they may upload.'}]
        for failure in cases:
            with self.subTest(failure=failure):
                body = io.BytesIO(json.dumps({'error': failure}).encode())
                response = urllib.error.HTTPError(youtube.UPLOAD, 400, 'Bad Request', {}, body)
                with response, patch.object(client, 'token', return_value='access'), \
                     patch.object(youtube.urllib.request, 'urlopen', side_effect=response), \
                     self.assertRaises(youtube.ChannelUploadLimitReached):
                    client.request(youtube.UPLOAD)

    def test_device_flow_exposes_only_user_code_and_verifies_channel(self):
        class Response:
            def __init__(self, value):
                self.value = json.dumps(value).encode()
            def __enter__(self):
                return self
            def __exit__(self, *_):
                pass
            def read(self):
                return self.value
        with tempfile.TemporaryDirectory() as directory:
            client = youtube.Client(directory)
            youtube.save_json(client.client_path, {'installed': {'client_id': 'app.apps.googleusercontent.com', 'client_secret': 'test-client'}})
            device = {'device_code': 'private-device-token', 'user_code': 'ABCD-EFGH',
                      'verification_url': 'https://www.google.com/device', 'expires_in': 100, 'interval': 5}
            token = {'access_token': 'private-access-token', 'refresh_token': 'private-refresh-token', 'expires_in': 3600}
            codes = []
            with patch.object(youtube.urllib.request, 'urlopen', side_effect=[Response(device), Response(token)]) as send, \
                 patch.object(youtube.time, 'sleep'), patch.object(client, 'channel', return_value={'id': 'correct'}):
                result = client.authorize_device(codes.append)
            requested_scope = urllib.parse.parse_qs(send.call_args_list[0].args[0].data.decode())['scope']
            self.assertEqual(requested_scope, ['https://www.googleapis.com/auth/youtube'])
            self.assertEqual(result['id'], 'correct')
            self.assertEqual(codes[0]['user_code'], 'ABCD-EFGH')
            self.assertNotIn('device_code', codes[0])
            self.assertEqual(client.token_path.stat().st_mode & 0o777, 0o600)


class RecordingQueueTests(unittest.TestCase):
    def test_hardware_transport_is_copied_without_reencoding_or_fake_cfr_frames(self):
        for codec in ('h264_nvenc','h264_qsv'):
            args = recording.video_receiver_command({'transport_codec':codec,'fps':60}, Path('video.mkv'), Path('progress.txt'))
            self.assertEqual(args[args.index('-c:v')+1], 'copy')
            self.assertNotIn('-r',args)
            self.assertNotIn('-fps_mode',args)
            self.assertNotIn('h264_videotoolbox',args)

    def test_unknown_transport_is_rejected_instead_of_falling_back_to_cpu(self):
        with self.assertRaises(ValueError):
            recording.video_receiver_command({'transport_codec':'unknown'},Path('video.mkv'),Path('progress.txt'))

    def test_performance_suspension_prevents_automatic_and_manual_recording_before_probe(self):
        with patch.object(recording, 'config', return_value={'recording_suspended_reason':'Performance validation pending'}), \
             patch.object(recording, 'probe') as probe:
            for automatic in (False,True):
                with self.assertRaisesRegex(RuntimeError,'ditangguhkan'):
                    recording.start_recording(automatic=automatic)
            probe.assert_not_called()

    def test_incomplete_progress_write_keeps_last_complete_frame_count(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'progress.txt'
            path.write_text('frame=300\nout_time_us=5000000\nprogress=continue\nframe=')
            self.assertEqual(recording.parse_progress(path)['frame'], '300')

    def test_missing_auth_queues_recording_and_keeps_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            video = root / 'match.mp4'
            video.write_bytes(b'video')
            manifest = root / 'job.json'
            youtube.save_json(manifest, {'id': 'test', 'file': str(video), 'phase': 'queued'})
            cfg = {'channel_handle': '@sirfalski', 'recordings_directory': str(root)}
            with patch.object(recording, 'DIRECTORY', root), patch.object(recording, 'config', return_value=cfg):
                recording.upload_one(manifest)
            self.assertEqual(json.loads(manifest.read_text())['phase'], 'waiting_auth')
            self.assertTrue(video.exists())

    def test_ssh_only_accepts_fixed_actions_and_session_ids(self):
        with patch.object(recording, 'config', return_value={'ssh_host': 'lenovo', 'lan_ip': '192.168.1.13'}):
            with self.assertRaises(ValueError):
                recording.remote_command('arbitrary-command')
            with self.assertRaises(ValueError):
                recording.remote_command('Stop', 'a;remove-files')


if __name__ == '__main__':
    unittest.main()
