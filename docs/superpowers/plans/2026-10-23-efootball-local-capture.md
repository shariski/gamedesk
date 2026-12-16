# Rekaman eFootball Lokal di Mac — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Merekam match eFootball yang berjalan di Mac via Bridgeplay, mendeteksi intro/Full Time, lalu mengunggah hasilnya ke YouTube Unlisted.

**Architecture:** Backend `local` baru memakai ScreenCaptureKit untuk observer dan recorder jendela game. Pipeline deteksi, normalisasi, antrean upload, dan verifikasi YouTube yang sudah ada dipakai ulang. Backend `sunshine` tetap ada sebagai fallback historis.

**Tech Stack:** Python 3.14, macOS 27, ScreenCaptureKit, AVFoundation, Swift 6.4, FFmpeg/ffprobe, `unittest`.

## Global Constraints

- Repo `/Users/shariski/Work/gamedesk` belum merupakan git repo. Setiap task diakhiri dengan test + checkpoint, bukan commit.
- Jangan mengubah `match_patterns.json` pada iterasi ini.
- Jendela game: bundle `com.notproton.launcher.1665460`, owner `eFootball™`, proses `eFootball.exe`; pilih jendela area terbesar, bukan overlay 500×500.
- Rekaman: 1920×1080 @60 H.264 + audio 48 kHz stereo, tanpa mikrofon.
- Export: 1920×1080 @60 H.264 High 12 Mbps + AAC.
- `recording_suspended_reason` hanya dihapus oleh `record local approve` setelah upload pilot terverifikasi.
- Semua test dijalankan dari `/Users/shariski/Work/gamedesk` dengan `python3 -m unittest discover -s tests -v`.

---

### Task 1: Generalisasi capture app Swift + probe

**Files:**
- Modify: `macos/moonlight-record.swift`
- Modify: `macos/moonlight-observe.swift`
- Test: live build + `--list-all` / `--probe`

**Interfaces:**
- Produces CLI modes: `--list-all`, `--probe --window-bundle ID --window-owner NAME`, `--record OUT SECONDS [STOP] --window-bundle ID --window-owner NAME --width W --height H`, `--observe PID --window-bundle ID --window-owner NAME`.
- Legacy: `--record` tanpa selector tetap memilih Moonlight `GameDesk Lenovo Trial`; `--observe PID` tanpa selector tetap mode Moonlight.

- [ ] **Step 1: Tambah window selector**

Tambahkan struct berikut di `moonlight-observe.swift`:

```swift
struct WindowSelector {
    let bundle: String?
    let owner: String?
    let title: String?
    let minWidth: CGFloat
    let minHeight: CGFloat
}
```

Fungsi `selectWindow(_ content: SCShareableContent, selector: WindowSelector) -> SCWindow?`
memilih kandidat dengan urutan: bundle cocok, owner/title cocok, lebar >= minWidth,
tinggi >= minHeight, lalu area terbesar. Kandidat dengan area < 640×360 ditolak.

- [ ] **Step 2: Tambah `--list-all`**

`--list-all` mengeluarkan satu baris JSON:

```json
{"windows":[{"id":3419,"owner":"eFootball™","bundle":"com.notproton.launcher.1665460","title":"eFootball™","pid":82731,"width":1920,"height":1080}],"displays":[...]}
```

- [ ] **Step 3: Tambah `--probe` 3 detik**

`--probe` memakai window selector, capture 320×180 @2 fps + audio selama 3 detik,
lalu mengeluarkan:

```json
{"phase":"probe","window_id":3419,"frames":7,"audio_buffers":150,"audio_bytes":1152000,"mean":86,"error":null}
```

- [ ] **Step 4: Generalisasi recorder**

`--record` mem-parsing flag selector/width/height. Untuk selector non-legacy pakai
`SCContentFilter(desktopIndependentWindow:)`; untuk legacy tetap
`SCContentFilter(display:including:)` + `sourceRect` 16:9. Rekaman berhenti bila stop
file, parent mati, atau window ID hilang dari `CGWindowListCopyWindowInfo(.optionAll)`.

- [ ] **Step 5: Build + probe live**

Jalankan:

```sh
swiftc -swift-version 5 -target arm64-apple-macos15.0 -parse-as-library -O \
  macos/moonlight-record.swift macos/moonlight-observe.swift \
  -o /tmp/GameDeskCaptureProbe \
  -framework ScreenCaptureKit -framework AVFoundation -framework AppKit \
  -framework CoreGraphics -framework CoreMedia -framework CoreVideo
/tmp/GameDeskCaptureProbe --list-all
/tmp/GameDeskCaptureProbe --probe --window-bundle com.notproton.launcher.1665460 --window-owner 'eFootball™'
```

Expected: window 1920×1080 ditemukan, `frames > 0`, `audio_bytes > 0`, `mean` bukan 0/255.

---

### Task 2: Ekstrak capture app + job helpers

**Files:**
- Create: `capture_app.py`
- Modify: `sunshine_backend.py`
- Modify: `recording.py`
- Modify: `tests/test_sunshine_backend.py`

**Interfaces:**
- `capture_app.capture_command(args) -> list[str]`
- `capture_app.capture_bridge(args) -> int`
- `capture_app.build_capture_app() -> None`
- `capture_app.capture_build_receipt() -> dict`
- `recording.digest(path) -> str`
- `recording.raw_job(state) -> dict`
- `recording.normalize_job(job, persist=lambda value: None) -> None`

- [ ] **Step 1: Pindahkan fungsi generik**

Pindahkan `capture_command`, `capture_bridge`, `capture_build_receipt`,
`build_capture_app`, `digest` dari `sunshine_backend.py` ke `capture_app.py`.
`sunshine_backend.py` mengimpor dan memakai modul baru; perilaku lama tidak berubah.

- [ ] **Step 2: Pindahkan job helpers**

Pindahkan `raw_job`, `normalize_job`, `digest` ke `recording.py`.
`recording.upload_one` memanggil `recording.normalize_job`, bukan
`sunshine_backend.normalize_job`.

- [ ] **Step 3: Update test**

Ganti patch `sunshine.normalize_job` pada test encode gagal menjadi
`recording.normalize_job`; ganti patch `sunshine.CAPTURE_APP`/`CAPTURE_BIN` menjadi
`capture_app.*`.

- [ ] **Step 4: Jalankan test**

Run: `python3 -m unittest tests.test_sunshine_backend -v`
Expected: semua lulus.

---

### Task 3: `local_backend.py` — discovery, probe, doctor

**Files:**
- Create: `local_backend.py`
- Modify: `recording.py`
- Test: `tests/test_local_backend.py`

**Interfaces:**
- `local_backend.game_pid() -> int | None`
- `local_backend.probe() -> dict` with keys `game_running`, `game_pid`, `window`
- `local_backend.doctor() -> dict` with keys `ok`, `checked_at`, `permission`, `window`, `frames`, `audio_bytes`, `mean`, `error`
- `local_backend.doctor_fresh(max_age=600) -> bool`
- `local_backend.ensure_capture_app() -> None`
- `local_backend.observer_command(game_pid: int) -> list[str]`
- `local_backend.record_worker(session, test=False, seconds=0, automatic=False, resume_of=None)`
- `local_backend.recover_recordings()`
- `local_backend.main(argv)`

- [ ] **Step 1: Tulis test discovery/probe**

```python
def test_probe_ignores_launcher_overlay_and_picks_game_window(self):
    output = {'windows': [
        {'id': 3418, 'owner': 'eFootball™', 'bundle': 'com.notproton.launcher.1665460',
         'title': '', 'pid': 82731, 'width': 500, 'height': 500},
        {'id': 3419, 'owner': 'eFootball™', 'bundle': 'com.notproton.launcher.1665460',
         'title': 'eFootball™', 'pid': 82731, 'width': 1920, 'height': 1080}]}
    with patch.object(local_backend, 'game_pid', return_value=82731), \
         patch.object(local_backend, 'capture_bridge', side_effect=self._bridge(output)):
        result = local_backend.probe()
    self.assertTrue(result['game_running'])
    self.assertEqual(result['window']['id'], 3419)
```

- [ ] **Step 2: Implementasikan `game_pid()` dan `probe()`**

`game_pid()` memakai `/bin/ps -axo pid=,args=` dan hanya menerima proses yang argumen
pertamanya berakhiran `eFootball.exe` (bukan `steam.exe`). `probe()` memanggil
`capture_app.capture_bridge(['--list-all'])` lewat helper yang mengumpulkan baris JSON.
Cache hasil 2 detik.

- [ ] **Step 3: Tulis test doctor**

Mock `capture_bridge` dengan event `{"phase":"probe","frames":7,"audio_bytes":1152000,
"mean":86,"window_id":3419}`. Assert `ok is True` dan report ditulis ke
`recording.DIRECTORY/'local-doctor.json'`.

- [ ] **Step 4: Implementasikan `doctor()` dan `main()`**

`doctor()` memanggil `capture_app.build_capture_app()` lalu `--probe` dengan selector
dari config. `main(['status'|'doctor'|'approve'])` mencetak JSON. `approve` diimplementasi
di Task 6. `ensure_capture_app()` menjadi pintu masuk build yang dipakai doctor, watcher,
dan worker.

- [ ] **Step 5: Jalankan test**

Run: `python3 -m unittest tests.test_local_backend -v`
Expected: lulus.

---

### Task 4: Observer lokal + match watcher

**Files:**
- Modify: `match_recording.py`
- Test: `tests/test_match_recording.py`

**Interfaces:**
- `match_recording.worker()` memakai `local_backend.observer_command()` saat
  `backend=local`, dan `local_backend.probe()` untuk info resume/foreground.
- Frame observer tetap `{timestamp_ms, game_pid, gray}`.

- [ ] **Step 1: Tulis test watcher lokal**

Tambahkan test yang memakai `config={'backend':'local','match_auto':True}`,
`local_backend.probe` mengembalikan `{'game_running':True,'game_pid':42,'window':{...}}`,
`local_backend.observer_command` mengembalikan `['observer']`, dan dua frame
(`opponent_intro`, `post_match`). Assert `start_recording` dan `stop_recording` dipanggil.

- [ ] **Step 2: Implementasikan routing**

Di `worker()`:

```python
if cfg.get('backend') == 'local':
    import local_backend
    info = local_backend.probe()
    if not info.get('game_running') or not info.get('window'):
        raise RuntimeError('Jendela eFootball tidak ditemukan.')
    state['observation_source'] = 'mac_local'
    command = local_backend.observer_command(info['game_pid'])
    game_info = {'game_ready': True, 'game_foreground': True, 'game_pid': info['game_pid']}
elif cfg.get('backend') == 'sunshine':
    import sunshine_backend
    command = sunshine_backend.observer_command()
    state['observation_source'] = 'mac_moonlight'
    game_info = {}
else:
    command = ssh_command(session)
    state['observation_source'] = 'windows_screenshots'
    game_info = {}
```

`game_info` dipakai untuk resume; saat `backend=local` jangan panggil `broker_state`.
Saat pilot selesai, jangan panggil `sunshine_backend.stop_viewer()`.

- [ ] **Step 3: Jalankan test**

Run: `python3 -m unittest tests.test_match_recording -v`
Expected: semua lulus, termasuk test Sunshine lama.

---

### Task 5: Recorder lokal, recovery, dan pilot hold

**Files:**
- Modify: `local_backend.py`
- Modify: `recording.py`
- Test: `tests/test_local_backend.py`

**Interfaces:**
- Job hasil rekam memiliki `backend='local'`, `hold_upload` bila `pilot_hold_upload`.
- `recording.upload_one` menolak job `hold_upload` tanpa menghapus file.

- [ ] **Step 1: Tulis test record_worker**

Mock `capture_bridge`/`subprocess.Popen` agar mengeluarkan event `recording` lalu
`finished`; mock `recording.inspect_video` mengembalikan durasi dan `nb_frames`.
Assert state menjadi `queued`, job queue dibuat, dan `hold_upload` true saat config
`pilot_hold_upload=True`.

- [ ] **Step 2: Implementasikan `record_worker()`**

Ikuti pola `sunshine_backend.record_worker()` tanpa viewer:

```python
raw = directory/(stem+'.capture.mp4')
final = directory/(stem+'.mp4')
limit = seconds or min(2700, int(cfg.get('max_match_minutes',45))*60)
env = dict(os.environ, GAMEDESK_PARENT_PID=str(os.getpid()))
child = subprocess.Popen(capture_app.capture_command([
    '--record', str(raw), str(limit), str(stop_file),
    '--window-bundle', bundle, '--window-owner', owner,
    '--width', str(cfg.get('capture_width',1920)),
    '--height', str(cfg.get('capture_height',1080))]),
    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log, env=env)
```

Simpan state ke `recording.STATE` dan `recording.DIRECTORY/'local-sessions/<session>.json'`.
Setelah `finished`, inspect video, `job = recording.raw_job(state)`, tambahkan
`hold_upload=True` bila config `pilot_hold_upload`, simpan ke `recording.QUEUE`.
Sertakan pemeriksaan disk setiap 5 detik seperti backend Sunshine: jika ruang kosong
kurang dari `max(1 GB, elapsed*2 MB + 512 MB)`, set `stop_reason='low_storage'` dan
hentikan capture tanpa menghapus file.

- [ ] **Step 3: Implementasikan recovery**

`recover_recordings()` membaca `local-sessions/*.json`, memeriksa proses worker dan
capture, menutup child dengan stop file, lalu memasukkan file valid ke antrean.
Panggil dari `recording.queue_service` setiap 30 detik untuk backend local.

- [ ] **Step 4: Tulis test hold**

`recording.upload_one` dengan job `hold_upload=True` harus mengembalikan tanpa memanggil
`Client.upload` dan tanpa menghapus file. `recording.release_pilot_holds()` menghapus
flag dan mengubah phase menjadi `queued`.

- [ ] **Step 5: Jalankan test**

Run: `python3 -m unittest tests.test_local_backend -v`
Expected: lulus.

---

### Task 6: Service, CLI, dan gate pilot

**Files:**
- Modify: `recording.py`
- Modify: `match_recording.py`
- Modify: `local_backend.py`
- Test: `tests/test_local_backend.py`, `tests/test_match_recording.py`

**Interfaces:**
- `gamedesk record local status|doctor|approve`
- `gamedesk record match enable --pilot`
- `gamedesk record upload` melepas hold sebelum upload.
- `record local approve` hanya berhasil bila ada job pilot `youtube_verified` dan
  `pilot_completed_at` terisi.

- [ ] **Step 1: Tulis konfigurasi lokal**

Tulis `~/.config/gamedesk/recording.json` dengan kunci berikut (pertahankan nilai
YouTube yang sudah ada):

```json
{
  "backend": "local",
  "game_window_bundle": "com.notproton.launcher.1665460",
  "game_window_owner": "eFootball™",
  "capture_width": 1920,
  "capture_height": 1080,
  "capture_fps": 60,
  "export_width": 1920,
  "export_height": 1080,
  "export_fps": 60,
  "export_bitrate": "12000k",
  "recording_mode": "per_match",
  "match_auto": false,
  "pilot_one_match": false,
  "pilot_hold_upload": false
}
```

Jangan hapus `channel_handle`, `expected_channel_id`, `recordings_directory`,
`upload_backend`, `delete_after_upload`, dan `recording_suspended_reason` yang sudah ada.

- [ ] **Step 2: Dispatch backend**

Di `recording.record_worker`:

```python
if cfg.get('backend') == 'local':
    import local_backend
    return local_backend.record_worker(session_id, test, seconds, automatic, resume_of)
if cfg.get('backend') == 'sunshine':
    import sunshine_backend
    return sunshine_backend.record_worker(session_id, test, seconds, automatic, resume_of)
```

Di `recording.probe()` dispatch ke `local_backend.probe()`.

- [ ] **Step 3: Service loop lokal**

Saat `match_auto` dan backend local: `info = local_backend.probe()`;
`ready = info['game_running'] and info['window'] and (cfg.get('pilot_one_match') or not
cfg.get('recording_suspended_reason'))`. Jangan panggil `ensure_viewer`. Panggil
`local_backend.recover_recordings()` tiap 30 detik. Skip job `hold_upload` di daftar upload.

- [ ] **Step 4: Gate pilot**

`match_recording.main(['enable','--pilot'])`:

```python
if cfg.get('recording_suspended_reason') and not (
        args.pilot and cfg.get('backend') == 'local' and local_backend.doctor_fresh()):
    print('Pemicu belum diaktifkan: ' + cfg['recording_suspended_reason'], file=sys.stderr)
    return 1
```

`local_backend.doctor_fresh()` membaca `local-doctor.json` dan mensyaratkan `ok` serta
`checked_at` < 600 detik.

- [ ] **Step 5: CLI**

`recording.main` menangani `local` sebelum argparse, memanggil `local_backend.main`.
`record upload` memanggil `release_pilot_holds()` lalu `queue_service(once=True)`.
`record play` membuka `steam://run/1665460` di Mac dan menghapus `recording-suppressed.json`
tanpa SSH atau perpindahan input monitor.

- [ ] **Step 6: Approve**

`approve` memeriksa job queue dengan `pilot`/`youtube_verified`; jika tidak ada, error.
Jika ada, hapus `recording_suspended_reason`, set `match_auto=True`,
`pilot_one_match=False`, `pilot_hold_upload=False`, tulis config.

- [ ] **Step 7: Tulis test gate + service**

- Pilot enable tanpa doctor -> return 1, config tidak berubah.
- Pilot enable dengan doctor segar -> config berubah.
- Service local dengan game running + pilot mengabaikan suspension dan memanggil
  `match_recording.start_watcher`.
- `upload_one` hold skip.
- `approve` tanpa verified pilot -> error.

- [ ] **Step 8: Jalankan semua test**

Run: `python3 -m unittest discover -s tests -v`
Expected: semua lulus.

---

### Task 7: Live doctor + rekaman 30 detik

**Files:** none (runtime checkpoint)

- [ ] **Step 1: Build capture app**

Run: `python3 -c 'import local_backend; local_backend.ensure_capture_app()'`
Expected: `GameDesk Capture.app` ter-build dan `codesign --verify` lulus.

- [ ] **Step 2: Doctor**

Run: `./gamedesk record local doctor`
Expected: `ok: true`, window 1920×1080, `frames > 0`, `audio_bytes > 0`.

- [ ] **Step 3: Rekam 30 detik**

Dengan game terbuka, jalankan:

```sh
./gamedesk record start --test --seconds 30
./gamedesk record status
ffprobe -v error -show_streams -show_format ~/Movies/GameDesk/test-*.mp4
```

Expected: H.264 1920×1080 60 fps, audio AAC, durasi ±30 detik, file bisa diputar.
Jika izin Screen Recording diminta ulang, setujui di System Settings lalu ulangi doctor.

---

### Task 8: Pilot match, upload, approve, README

**Files:**
- Modify: `README.md`
- Runtime: config + queue

- [ ] **Step 1: Aktifkan pilot**

Dengan doctor segar:

```sh
./gamedesk record match enable --pilot
./gamedesk record match status
```

Expected: watcher `watching`, `pilot_one_match: true`, `pilot_hold_upload: true`.

- [ ] **Step 2: Main satu match**

Main sampai Full Time. Setelah stop, cek:

```sh
./gamedesk record status
./gamedesk record open
```

Expected: file ada, durasi match, audio ada, job `pilot_hold`/`hold_upload: true`, tidak
ada upload otomatis.

- [ ] **Step 3: Upload dan verifikasi**

```sh
./gamedesk record upload
./gamedesk record status
```

Expected: upload Unlisted ke `@sirfalski`, `youtube_verified: true`, file lokal dihapus
setelah verifikasi.

- [ ] **Step 4: Approve**

```sh
./gamedesk record local approve
./gamedesk record match status
```

Expected: `suspended_reason` hilang, `match_auto: true`.

- [ ] **Step 5: Update README**

Ganti bagian "Status: capture dan stream ditangguhkan" dengan status alur Mac lokal:
backend `local`, ScreenCaptureKit, perintah doctor/pilot/approve, dan catatan bahwa
Lenovo/Sunshine adalah fallback historis. Jangan menulis klaim performa sebelum pilot
dilewati.

- [ ] **Step 6: Verifikasi akhir**

Run: `python3 -m unittest discover -s tests -v`
Expected: semua lulus.
