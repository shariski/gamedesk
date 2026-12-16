"""Temporary, token-protected YouTube setup page reachable only through Tailscale."""
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import threading
import time
import urllib.parse

from youtube_upload import Client, save_json

DIRECTORY = Path.home() / '.config/gamedesk'
STATE = DIRECTORY / 'youtube-setup.json'


def serve(host, port, token, project):
    import recording
    current = {'phase': 'client_required'}
    active = threading.Lock()
    cfg = recording.config()
    url = f'http://{host}:{port}/setup/{token}'
    save_json(STATE, {'url': url, 'expires_at': time.time() + 3600, 'pid': __import__('os').getpid()})

    def authorize():
        if not active.acquire(blocking=False):
            return
        try:
            current.clear()
            current['phase'] = 'starting'
            client = Client(DIRECTORY, cfg['channel_handle'])
            def on_code(code):
                current.update(phase='awaiting_google', **code)
            channel = client.authorize_device(on_code)
            updated = recording.config()
            updated['upload_backend'] = 'api'
            updated['expected_channel_id'] = channel['id']
            save_json(recording.CONFIG, updated)
            current.clear()
            current.update(phase='ready', channel=channel['snippet']['title'], handle=cfg['channel_handle'])
            recording.notify('YouTube @sirfalski berhasil terhubung. Antrean upload dilanjutkan.')
        except Exception as error:
            current.clear()
            current.update(phase='error', error=str(error))
        finally:
            active.release()

    console = 'https://console.cloud.google.com/auth/clients?project=' + urllib.parse.quote(project)
    page = '''<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>GameDesk — sambungkan YouTube</title><style>
body{font:17px system-ui;max-width:640px;margin:30px auto;padding:0 20px;line-height:1.55;background:#10151e;color:#edf2f7}a{color:#8ac7ff}button,input{font:inherit;margin:10px 0;padding:12px;max-width:100%;box-sizing:border-box}button{background:#7cc4ff;border:0;border-radius:8px;color:#10151e}section{padding:18px;background:#1c2533;border-radius:12px;margin:18px 0}code{font-size:24px;letter-spacing:2px}p{overflow-wrap:anywhere}</style>
<h1>Sambungkan YouTube</h1><p>Channel: <strong>@sirfalski</strong>. Rekaman diupload <strong>Unlisted</strong>, lalu file Mac dihapus setelah video berhasil diproses dan diverifikasi.</p>
<section><h2>1. Daftarkan GameDesk sekali</h2><p>Buka <a href="CONSOLE" target="_blank" rel="noopener">Google Cloud — OAuth clients</a> memakai akun pemilik project <strong>PROJECT</strong>.</p>
<p>Jika diminta menyiapkan Google Auth Platform: gunakan nama <strong>GameDesk</strong>, pilih <strong>External</strong>, dan tambahkan akun Google YouTube-mu sebagai test user.</p>
<p>Pilih <strong>Create client → TVs and Limited Input devices</strong>, nama <strong>GameDesk</strong>, lalu <strong>Create</strong>. Download file JSON client itu ke Files iPhone.</p>
<p>YouTube Data API perlu aktif pada project. Untuk akses yang tetap bekerja setelah 7 hari, ubah publishing status aplikasi menjadi <strong>In production</strong> bila tersedia untuk aplikasi pribadi ini.</p></section>
<section><h2>2. Pasang file client</h2><p>File ini hanya identitas aplikasi GameDesk; login akun YouTube dilakukan langsung di Google pada langkah berikut. Jika file sudah pernah dipasang, langsung tekan Lanjut.</p><input type="file" id="file" accept=".json,application/json"><br><button id="install">Lanjut ke login Google</button><p id="error"></p></section>
<section id="state"><p>Menunggu file OAuth client.</p></section>
<script>
const endpoint=location.pathname;
document.getElementById('install').onclick=async()=>{try{const f=document.getElementById('file').files[0];const text=f?await f.text():JSON.stringify({reuse:true});const r=await fetch(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:text});const d=await r.json();if(!r.ok)throw Error(d.error);document.getElementById('error').textContent='';}catch(e){document.getElementById('error').textContent=e.message;}};
async function poll(){try{const r=await fetch(endpoint+'/status');const d=await r.json();const box=document.getElementById('state');box.replaceChildren();const p=document.createElement('p');if(d.phase==='awaiting_google'){p.textContent='3. Buka Google dan masukkan kode ini:';box.append(p);const c=document.createElement('code');c.textContent=d.user_code;box.append(c);const a=document.createElement('a');a.href=d.verification_url;a.target='_blank';a.rel='noopener';a.textContent='Buka halaman otorisasi Google';const div=document.createElement('p');div.append(a);box.append(div);const note=document.createElement('p');note.textContent='Pilih akun/channel @sirfalski. Google meminta izin kelola YouTube untuk device flow; GameDesk menggunakan akses itu untuk upload dan verifikasi hasil. Kembali ke halaman ini setelah selesai.';box.append(note);}else{p.textContent=d.phase==='ready'?'YouTube '+d.handle+' berhasil tersambung. Antrean upload akan dilanjutkan otomatis.':d.error|| (d.phase==='starting'?'Menyiapkan kode Google…':'Menunggu file OAuth client.');box.append(p);}for(const job of d.uploads||[]){const row=document.createElement('p');row.textContent=job.title+' — '+job.phase+(job.local_deleted?' · file lokal sudah dihapus':'');if(job.url){const a=document.createElement('a');a.href=job.url;a.textContent=' Tonton';a.target='_blank';row.append(a);}box.append(row);}}catch(e){}setTimeout(poll,2500);}poll();</script>
'''.replace('CONSOLE', html.escape(console, quote=True)).replace('PROJECT', html.escape(project))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def valid(self):
            base = '/setup/' + token
            return self.path == base or self.path == base + '/status'

        def reply(self, status, body, content_type='application/json'):
            self.send_response(status)
            self.send_header('Content-Type', content_type + '; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('X-Frame-Options', 'DENY')
            self.end_headers()
            self.wfile.write(body.encode())

        def do_GET(self):
            if not self.valid():
                return self.reply(404, '{}')
            if self.path.endswith('/status'):
                jobs = []
                for file in recording.QUEUE.glob('*.json'):
                    job = recording.read_json(file)
                    jobs.append({key: job[key] for key in ('title', 'phase', 'url', 'local_deleted') if key in job})
                return self.reply(200, json.dumps({**current, 'uploads': jobs}))
            self.reply(200, page, 'text/html')

        def do_POST(self):
            if not self.valid() or self.path.endswith('/status'):
                return self.reply(404, '{}')
            if self.headers.get('Origin') not in (None, 'http://' + host + ':' + str(port)):
                return self.reply(403, '{}')
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 65536:
                    raise ValueError('Ukuran JSON tidak valid.')
                data = json.loads(self.rfile.read(length))
                reuse = data.get('reuse') is True
                if reuse:
                    if not (DIRECTORY / 'youtube-client.json').exists():
                        raise ValueError('Pilih file OAuth client JSON dari Files dahulu.')
                    data = recording.read_json(DIRECTORY / 'youtube-client.json')
                if any(key in data for key in ('refresh_token', 'access_token', 'private_key')):
                    raise ValueError('Gunakan file OAuth client dari halaman Clients, bukan token atau service account.')
                client = data.get('installed') or data.get('web') or data
                if (not str(client.get('client_id', '')).endswith('.apps.googleusercontent.com')
                        or not client.get('client_secret')):
                    raise ValueError('File bukan OAuth client JSON Google.')
                if active.locked():
                    raise ValueError('Login sedang berlangsung. Selesaikan kode Google yang sudah muncul.')
                if not reuse:
                    save_json(DIRECTORY / 'youtube-client.json', data)
                threading.Thread(target=authorize, daemon=True).start()
                self.reply(200, '{"ok":true}')
            except (ValueError, TypeError, AttributeError) as error:
                self.reply(400, json.dumps({'error': str(error)}))

    server = ThreadingHTTPServer((host, port), Handler)
    timer = threading.Timer(3600, server.shutdown)
    timer.daemon = True
    timer.start()
    try:
        server.serve_forever()
    finally:
        timer.cancel()
        server.server_close()


if __name__ == '__main__':
    import sys
    serve(sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4])
