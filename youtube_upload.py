"""YouTube OAuth and resumable uploads. Credentials never leave this Mac."""
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

API = 'https://www.googleapis.com/youtube/v3/'
UPLOAD = 'https://www.googleapis.com/upload/youtube/v3/videos'
SCOPES = ['https://www.googleapis.com/auth/youtube.upload',
          'https://www.googleapis.com/auth/youtube.readonly']
CHUNK_SIZE = 8 * 1024 * 1024


def no_checkpoint():
    pass


def file_sha256(path, checkpoint=no_checkpoint):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        while chunk := stream.read(CHUNK_SIZE):
            checkpoint()
            digest.update(chunk)
    return digest.hexdigest()


def save_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    temporary = path.with_suffix(path.suffix + '.tmp')
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(value, stream, indent=2)
        stream.write('\n')
    temporary.chmod(0o600)
    temporary.replace(path)


class YouTubeError(RuntimeError):
    pass


class ChannelVerificationRequired(YouTubeError):
    pass


class ChannelUploadLimitReached(YouTubeError):
    pass


class Client:
    def __init__(self, directory, expected_handle='@sirfalski', *, checkpoint=no_checkpoint):
        self.directory = Path(directory)
        self.client_path = self.directory / 'youtube-client.json'
        self.token_path = self.directory / 'youtube-token.json'
        self.expected_handle = expected_handle.lower().lstrip('@')
        self.checkpoint = checkpoint

    def configured(self):
        return self.client_path.is_file() and self.token_path.is_file()

    def client_config(self):
        if not self.client_path.exists():
            raise YouTubeError('OAuth client GameDesk belum dipasang. Jalankan gamedesk record youtube-link.')
        source = json.loads(self.client_path.read_text())
        data = source.get('installed') or source.get('web') or source
        if not data.get('client_id') or not data.get('client_secret'):
            raise YouTubeError('Gunakan JSON OAuth client dari Google Cloud.')
        return data

    def token_request(self, values):
        request = urllib.request.Request('https://oauth2.googleapis.com/token',
                                         data=urllib.parse.urlencode(values).encode())
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            detail = json.loads(error.read()).get('error', 'OAuth gagal')
            raise YouTubeError('Google OAuth: ' + str(detail) + '. Jalankan youtube-auth lagi bila akses dicabut.') from error

    def token(self):
        if not self.token_path.exists():
            raise YouTubeError('Login YouTube belum selesai. Jalankan gamedesk record youtube-auth.')
        token = json.loads(self.token_path.read_text())
        if token.get('expires_at', 0) > time.time() + 90:
            return token['access_token']
        client = self.client_config()
        refreshed = self.token_request({'client_id': client['client_id'], 'client_secret': client['client_secret'],
                                        'refresh_token': token['refresh_token'], 'grant_type': 'refresh_token'})
        token.update(refreshed)
        token['expires_at'] = time.time() + refreshed.get('expires_in', 3600)
        save_json(self.token_path, token)
        return token['access_token']

    def request(self, url, method='GET', data=None, headers=None):
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme != 'https' or parsed.hostname != 'www.googleapis.com':
            raise YouTubeError('Endpoint upload Google tidak valid.')
        for attempt in range(2):
            self.checkpoint()
            request_headers = {'Authorization': 'Bearer ' + self.token(), **(headers or {})}
            self.checkpoint()
            request = urllib.request.Request(url, data=data, method=method, headers=request_headers)
            try:
                with urllib.request.urlopen(request, timeout=120) as response:
                    body = response.read()
                    return response.status, dict(response.headers), json.loads(body) if body else {}
            except urllib.error.HTTPError as error:
                if error.code == 308:
                    return 308, dict(error.headers), {}
                if (error.code == 404 and method == 'PUT'
                        and (headers or {}).get('Content-Range', '').startswith('bytes */')):
                    return 404, {}, {}
                if error.code == 401 and attempt == 0:
                    token = json.loads(self.token_path.read_text())
                    token['expires_at'] = 0
                    save_json(self.token_path, token)
                    continue
                try:
                    failure = json.loads(error.read()).get('error', {})
                    detail = failure.get('message', '')
                    reasons = {item.get('reason') for item in failure.get('errors', [])}
                except (ValueError, AttributeError, TypeError):
                    detail, reasons = '', set()
                if ('uploadLimitExceeded' in reasons or
                        (error.code == 400 and detail == 'The user has exceeded the number of videos they may upload.')):
                    raise ChannelUploadLimitReached('Batas unggahan harian channel YouTube tercapai.') from error
                raise YouTubeError(f'YouTube HTTP {error.code}: {detail[:400]}') from error
        raise YouTubeError('Google menolak token akses.')

    def channel(self):
        _, _, data = self.request(API + 'channels?part=id,snippet,status&mine=true')
        for channel in data.get('items', []):
            handle = channel.get('snippet', {}).get('customUrl', '').lower().lstrip('@')
            if handle == self.expected_handle:
                return channel
        raise YouTubeError(f'Akun yang login tidak memiliki channel @{self.expected_handle}. Pilih channel yang benar saat youtube-auth.')

    def authorize_device(self, on_code, client_file=None):
        """Phone-friendly authorization for an OAuth TV/limited-input client."""
        if client_file:
            save_json(self.client_path, json.loads(Path(client_file).expanduser().read_text()))
        client = self.client_config()
        request = urllib.request.Request('https://oauth2.googleapis.com/device/code',
            data=urllib.parse.urlencode({'client_id': client['client_id'],
                # Google device flow supports youtube and youtube.readonly, not youtube.upload.
                'scope': 'https://www.googleapis.com/auth/youtube'}).encode())
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                device = json.load(response)
        except urllib.error.HTTPError as error:
            raise YouTubeError('Google menolak device flow. Buat OAuth client bertipe TVs and Limited Input devices.') from error
        on_code({'verification_url': device['verification_url'], 'user_code': device['user_code'],
                 'expires_at': time.time() + device['expires_in']})
        interval = max(5, device.get('interval', 5))
        deadline = time.monotonic() + device['expires_in']
        while time.monotonic() < deadline:
            time.sleep(interval)
            request = urllib.request.Request('https://oauth2.googleapis.com/token',
                data=urllib.parse.urlencode({'client_id': client['client_id'], 'client_secret': client['client_secret'],
                    'device_code': device['device_code'],
                    'grant_type': 'urn:ietf:params:oauth:grant-type:device_code'}).encode())
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    token = json.load(response)
            except urllib.error.HTTPError as error:
                code = json.loads(error.read()).get('error')
                if code == 'authorization_pending':
                    continue
                if code == 'slow_down':
                    interval += 5
                    continue
                raise YouTubeError('Otorisasi Google dibatalkan/kedaluwarsa: ' + str(code)) from error
            if not token.get('refresh_token'):
                raise YouTubeError('Google tidak memberikan akses offline; ulangi otorisasi.')
            token['expires_at'] = time.time() + token.get('expires_in', 3600)
            save_json(self.token_path, token)
            try:
                return self.channel()
            except Exception:
                self.token_path.unlink(missing_ok=True)
                raise
        raise YouTubeError('Kode login Google kedaluwarsa. Buat link baru.')

    def authorize(self, opener, client_file=None, timeout=900):
        if client_file:
            data = json.loads(Path(client_file).expanduser().read_text())
            if not data.get('installed', {}).get('client_id'):
                raise YouTubeError('Gunakan JSON OAuth client Desktop atau TVs and Limited Input devices.')
            save_json(self.client_path, data)
        client = self.client_config()
        # Google's installed TV client export has no redirect URIs. Sending it
        # through the Desktop loopback flow produces invalid_request in Google.
        # Device authorization also works when an exported TV client is supplied
        # with --client, without requiring the user to remember --device.
        if not client.get('redirect_uris'):
            def on_code(device):
                print('Buka ' + device['verification_url'] + ' dan masukkan kode ' + device['user_code'], flush=True)
                opener(device['verification_url'])
            return self.authorize_device(on_code)
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
        result = {}

        class Callback(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass  # OAuth codes must not appear in access logs.

            def do_GET(self):
                query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                valid = secrets.compare_digest(query.get('state', [''])[0], state)
                if valid:
                    result.update({key: value[0] for key, value in query.items()})
                self.send_response(200 if valid else 400)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.end_headers()
                self.wfile.write(('Login diterima. Kembali ke GameDesk.' if valid else 'OAuth state tidak cocok.').encode())

        with HTTPServer(('127.0.0.1', 0), Callback) as server:
            server.timeout = 1
            redirect = f'http://127.0.0.1:{server.server_port}/'
            url = 'https://accounts.google.com/o/oauth2/v2/auth?' + urllib.parse.urlencode({
                'client_id': client['client_id'], 'redirect_uri': redirect,
                'response_type': 'code', 'scope': ' '.join(SCOPES),
                'access_type': 'offline', 'prompt': 'consent', 'state': state,
                'code_challenge': challenge, 'code_challenge_method': 'S256'})
            opener(url)
            deadline = time.monotonic() + timeout
            while not result and time.monotonic() < deadline:
                server.handle_request()
            if not result.get('code'):
                raise YouTubeError('Login belum selesai atau dibatalkan; rekaman lokal tetap aman.')
            token = self.token_request({'client_id': client['client_id'], 'client_secret': client['client_secret'],
                                        'code': result['code'], 'redirect_uri': redirect,
                                        'grant_type': 'authorization_code', 'code_verifier': verifier})
        if not token.get('refresh_token'):
            raise YouTubeError('Google tidak memberikan refresh token. Ulangi login dengan persetujuan akses offline.')
        token['expires_at'] = time.time() + token.get('expires_in', 3600)
        save_json(self.token_path, token)
        try:
            channel = self.channel()
        except Exception:
            self.token_path.unlink(missing_ok=True)
            raise
        return channel

    def upload(self, manifest, persist):
        """Resume the same upload session after failure; never default to public."""
        channel = self.channel()
        if manifest.get('channel_id') and manifest['channel_id'] != channel['id']:
            raise YouTubeError('Channel antrean berbeda dari channel yang terhubung.')
        manifest['channel_id'] = channel['id']
        if float(manifest.get('duration') or 0) > 900:
            status = channel.get('status', {}).get('longUploadsStatus')
            if status != 'allowed':
                detail = ('Verifikasi nomor di https://www.youtube.com/verify.' if status == 'eligible'
                          else 'Periksa kelayakan fitur channel di YouTube Studio.')
                raise ChannelVerificationRequired('Channel belum mengizinkan video di atas 15 menit. ' + detail)
        path = Path(manifest['file'])
        total = path.stat().st_size
        if total != manifest['size']:
            raise YouTubeError('Ukuran rekaman berubah; upload dibatalkan.')
        offset = 0
        if manifest.get('upload_session'):
            # The server's byte count is authoritative after a pause or disconnect.
            code, headers, data = self.request(manifest['upload_session'], 'PUT', b'',
                {'Content-Range': f'bytes */{total}', 'Content-Length': '0'})
            if code in (200, 201) and data.get('id'):
                return data['id']
            if code == 404:
                manifest.pop('upload_session')
                manifest.pop('bytes_uploaded', None)
                persist(manifest)
            else:
                received = headers.get('Range') or headers.get('range')
                offset = int(received.rsplit('-', 1)[1]) + 1 if received else 0
        if not manifest.get('upload_session'):
            payload = {'snippet': {'title': manifest['title'][:100],
                                   'description': (manifest.get('description') or
                                                   'Rekaman eFootball untuk evaluasi permainan pribadi. GameDesk.'),
                                   'categoryId': '20'},
                       'status': {'privacyStatus': 'unlisted', 'selfDeclaredMadeForKids': False}}
            _, headers, _ = self.request(UPLOAD + '?uploadType=resumable&part=snippet,status&notifySubscribers=false',
                'POST', json.dumps(payload).encode(), {'Content-Type': 'application/json; charset=UTF-8',
                'X-Upload-Content-Type': 'video/mp4', 'X-Upload-Content-Length': str(total)})
            manifest['upload_session'] = headers.get('Location') or headers.get('location')
            if not manifest['upload_session']:
                raise YouTubeError('Google tidak memberikan URL sesi upload.')
            persist(manifest)
        with path.open('rb') as stream:
            stream.seek(offset)
            while offset < total:
                self.checkpoint()
                chunk = stream.read(min(CHUNK_SIZE, total - offset))
                code, _, data = self.request(manifest['upload_session'], 'PUT', chunk,
                    {'Content-Type': 'video/mp4', 'Content-Length': str(len(chunk)),
                     'Content-Range': f'bytes {offset}-{offset + len(chunk) - 1}/{total}'})
                offset += len(chunk)
                manifest['bytes_uploaded'] = offset
                persist(manifest)
                if code in (200, 201) and data.get('id'):
                    return data['id']
        raise YouTubeError('Upload belum mengembalikan ID video; sesi disimpan untuk dilanjutkan.')

    def video(self, video_id):
        _, _, data = self.request(API + 'videos?' + urllib.parse.urlencode({
            'part': 'snippet,status,processingDetails', 'id': video_id}))
        if not data.get('items'):
            raise YouTubeError('Video belum dapat diverifikasi di YouTube.')
        return data['items'][0]


def verify_video(video, channel_id):
    """Only this success state authorizes deletion of the local recording."""
    if video.get('snippet', {}).get('channelId') != channel_id:
        raise YouTubeError('Channel video tidak cocok; file lokal dipertahankan.')
    status = video.get('status', {})
    if status.get('privacyStatus') != 'unlisted':
        raise YouTubeError('Video belum berstatus Unlisted; file lokal dipertahankan.')
    processing = video.get('processingDetails', {}).get('processingStatus')
    if processing in ('failed', 'terminated') or status.get('uploadStatus') in ('failed', 'rejected', 'deleted'):
        raise YouTubeError('Pemrosesan video gagal di YouTube; file lokal dipertahankan.')
    return processing == 'succeeded' and status.get('uploadStatus') == 'processed'


def delete_verified_recording(manifest, recordings_directory, *, checkpoint=no_checkpoint):
    if not manifest.get('youtube_verified') or not manifest.get('delete_after_upload'):
        return False
    path = Path(manifest['file'])
    root = Path(recordings_directory).resolve()
    if path.is_symlink() or path.resolve().parent != root:
        raise YouTubeError('Lokasi file tidak sesuai direktori rekaman; penghapusan dibatalkan.')
    if not path.exists():
        return True
    if path.stat().st_size != manifest['size']:
        raise YouTubeError('File berubah setelah upload; penghapusan dibatalkan.')
    if file_sha256(path, checkpoint) != manifest['sha256']:
        raise YouTubeError('Isi file berubah setelah upload; penghapusan dibatalkan.')
    checkpoint()
    path.unlink()
    return True
