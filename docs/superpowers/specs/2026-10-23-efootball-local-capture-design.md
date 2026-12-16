# GameDesk: Rekaman eFootball Lokal di Mac

Tanggal: 2026-10-23
Status: disetujui untuk implementasi

## Konteks

eFootball sekarang dimainkan di Mac melalui Bridgeplay (Steam + Wine/CX + GPTK). Pipeline
lama memakai Lenovo sebagai mesin game, Sunshine untuk capture, Moonlight untuk decode,
lalu ScreenCaptureKit merekam jendela Moonlight. Pipeline itu gagal karena Lenovo tidak
kuat memainkan game sambil melakukan capture/stream.

Probe pada 2026-10-23 membuktikan jalur lokal layak:

- Jendela game terdeteksi sebagai `eFootball™`, bundle `com.notproton.launcher.1665460`,
  PID proses Wine `eFootball.exe`, fullscreen 1920×1080.
- ScreenCaptureKit menangkap jendela tersebut: 7 frame dalam 3 detik pada 320×180,
  tidak hitam.
- Audio mengalir: 150 buffer / 1,15 MB dalam 3 detik.
- Frame splash diklasifikasikan `other` oleh classifier lama, sesuai harapan.
- Layar Mac sempat terkunci saat probe; capture jendela tetap berjalan. Interaksi menu
  belum diuji dan menjadi bagian dari pilot.

## Tujuan

1. Menjalankan seluruh alur rekam eFootball di Mac: deteksi match, capture jendela +
   audio, normalisasi 1080p60, upload YouTube Unlisted.
2. Menghilangkan ketergantungan pada Lenovo, SSH, Sunshine, Moonlight, dan broker agent
   Windows untuk alur rekam.
3. Mempertahankan perilaku lama: rekam per match dari layar kedua klub sampai Full Time,
   berhenti juga saat kembali ke menu, batas 45 menit.
4. Menjaga FPS game: capture tidak boleh menurunkan pengalaman bermain seperti pipeline
   Lenovo.
5. Menyediakan pilot satu match yang menahan upload sampai hasilnya direview.

## Non-tujuan

- Mengubah controller, Bridgeplay, atau konfigurasi Steam.
- Mengganti channel/YouTube OAuth yang sudah ada.
- Menghapus backend Sunshine; backend itu tetap ada tetapi tidak dipakai.
- Capture card eksternal atau capture seluruh layar.

## Arsitektur

Backend baru `local` berjalan di Mac dan memakai ScreenCaptureKit. Backend `sunshine`
tetap tersedia untuk fallback historis, tetapi konfigurasi aktif memakai `local`.

Komponen baru/berubah:

- `capture_app.py` (baru): kepemilikan `GameDesk Capture.app`, build receipt, kompilasi
  Swift, peluncuran lewat LaunchServices, command bridge/FIFO, serta mode `--list` dan
  `--probe` (3 detik frame + audio). Fungsi generik ini dipindahkan dari
  `sunshine_backend.py` agar tidak ada ketergantungan `local` ke `sunshine`.
- `local_backend.py` (baru): deteksi proses/jendela, `probe()`, `doctor()`,
  `observer_command()`, `record_worker()`, `recover_recordings()`.
- `recording.py`: dispatch `backend=local`, helper job bersama (`raw_job`,
  `normalize_job`, digest) dipindahkan ke sini, service readiness lokal, `record play`
  membuka Steam di Mac, subcommand `local`.
- `match_recording.py`: sumber observasi `mac_local`, foreground dari visibilitas
  jendela, pilot hanya mematikan watcher.
- `macos/moonlight-record.swift` dan `macos/moonlight-observe.swift`: digeneralisasi
  menjadi recorder/observer jendela game. Nama file dipertahankan agar perubahan path
  minimal; build receipt tetap dihitung dari isi file. Mode lama
  (`--observe <game_pid>` dan `--record` tanpa selector) tetap memilih jendela Moonlight
  `GameDesk Lenovo Trial` agar backend `sunshine` masih berfungsi. Backend lokal memakai
  selector eksplisit (`--window-bundle ...`), `--list`, dan `--probe`.
- `match_patterns.json`: tidak diubah pada iterasi ini. Validasi template menjadi gate
  pilot.

`GameDesk Capture.app` tetap memakai bundle identifier `local.gamedesk.capture` dan
diluncurkan lewat LaunchServices supaya TCC Screen Recording dimiliki aplikasi, bukan
Python. Rebuild karena source berubah dapat meminta persetujuan izin sekali lagi; ini
dideteksi `doctor`.

## Alur data

1. LaunchAgent `local.gamedesk.recording` menjalankan `recording.py _service`.
2. Service membaca `recording.json` dengan `backend=local`.
3. Saat `match_auto` aktif, service memeriksa keberadaan proses `eFootball.exe` dan
   jendela game. Jika ada, service memulai `match_recording.start_watcher()`. Service
   mengizinkan pilot meskipun `recording_suspended_reason` masih ada, selama
   `pilot_one_match=true` dan doctor segar.
4. Watcher menjalankan observer ScreenCaptureKit pada jendela game, 320×180 @2 fps,
   grayscale, tanpa audio.
5. `Classifier` memakai template lama. `opponent_intro` memulai rekaman.
6. Worker rekaman menjalankan recorder ScreenCaptureKit pada jendela yang sama,
   1920×1080 @60, H.264, audio 48 kHz stereo, tanpa mikrofon.
7. `post_match` menghentikan rekaman setelah 6 detik. `home_menu`/`league_menu` selama
   1 detik juga menghentikan. Batas cadangan 45 menit.
8. File MP4 final diperiksa, dinormalisasi ke 1920×1080 @60 H.264 High 12 Mbps + AAC,
   lalu masuk antrean upload Unlisted.
9. Upload diverifikasi channel dan privasi sebelum file lokal dihapus.

Pemilihan jendela:

- Kandidat utama: bundle `com.notproton.launcher.1665460` dengan owner/title mengandung
  `eFootball`, area terbesar, dan rasio konten 16:9.
- Overlay launcher 500×500 diabaikan.
- Windowed dan fullscreen didukung. Title bar/letterbox dipotong agar konten 16:9;
  jika rasio tidak dapat dipastikan, rekaman ditolak dengan pesan jelas.
- `desktopIndependentWindow` dipakai agar capture hanya jendela game, bukan desktop.

## Mode pilot dan gate keamanan

`recording_suspended_reason` yang lama tetap dipertahankan sampai pilot lolos.

- `gamedesk record local doctor` menjalankan probe 3 detik: proses, jendela, izin,
  frame, dan audio. Hasil ditulis ke
  `~/.config/gamedesk/local-doctor.json` dengan timestamp.
- `gamedesk record match enable --pilot` diizinkan meskipun ada
  `recording_suspended_reason`, asalkan `backend=local` dan doctor sukses dalam 10 menit
  terakhir. Pilot merekam satu match lalu berhenti otomatis.
- Job hasil pilot ditandai `hold_upload=true`. Service tidak mengunggahnya.
- Setelah review file, `gamedesk record upload` menghapus hold dan menjalankan upload
  sekali; verifikasi YouTube tetap berlaku.
- Setelah upload terverifikasi, `gamedesk record local approve` menghapus
  `recording_suspended_reason` dan mengaktifkan `match_auto` reguler. `approve` menolak
  jika belum ada job pilot yang `youtube_verified` dan `pilot_completed_at` belum terisi.
- Jika template tidak cocok saat pilot, alur berhenti. Frame 320×180 dan screenshot
  mentah disimpan di
  `~/Library/Application Support/GameDesk/calibration-local/<timestamp>` untuk menurunkan
  patch baru; pilot tidak diulang sampai classifier lolos pada frame menu/intro/post-match
  dari Mac.

## Konfigurasi

`~/.config/gamedesk/recording.json`:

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

Nilai lama yang tidak lagi relevan (`ssh_host`, `lan_ip`, `transport_codec`) dibiarkan
agar rollback ke `sunshine` tetap mungkin, tetapi tidak dibaca oleh backend `local`.
`pilot_one_match` dan `pilot_hold_upload` dipakai oleh gate pilot.

## Perubahan CLI

Baru:

- `gamedesk record local status` — backend, proses/jendela, izin, doctor terakhir,
  service, dan job yang ditahan.
- `gamedesk record local doctor` — probe 3 detik dan laporan JSON.
- `gamedesk record local approve` — hapus suspension dan aktifkan match otomatis.

Tetap:

- `gamedesk record match enable --pilot`
- `gamedesk record match enable`
- `gamedesk record match disable`
- `gamedesk record start`, `stop`, `status`, `open`, `upload`
- `gamedesk record play` sekarang membuka `steam://run/1665460` di Mac; tidak lagi
  memakai SSH atau memindah input monitor.

## Error handling dan pemulihan

- Jendela hilang atau game keluar saat rekaman: recorder menutup MP4, worker memeriksa
  file, file valid masuk antrean. Watcher berhenti. Service menyalakan watcher lagi saat
  game dibuka.
- Tidak ada frame observer selama 15 detik: watcher error, rekaman aktif dihentikan dan
  diselamatkan.
- Izin Screen Recording hilang: `doctor` dan command capture gagal dengan pesan yang
  menyebut System Settings; tidak ada rekaman menggantung.
- Build app gagal atau signature berubah: build receipt tidak diperbarui, service tidak
  memakai binary yang belum terverifikasi.
- Disk kurang dari batas: service menghentikan rekaman dan mempertahankan file; upload
  yang belum selesai dicoba lagi.
- Proses worker mati mendadak: `recover_recordings()` memeriksa session aktif, menutup
  child capture, dan memasukkan file valid ke antrean.
- Upload gagal/terputus: file dipertahankan, sesi resumable dipakai lagi.
- Pilot: upload ditahan; tidak ada penghapusan file sebelum verifikasi.

## Testing

Unit test:

- Pemilihan jendela: menolak overlay 500×500, memilih 1920×1080, menolak rasio aneh.
- `probe()`/`doctor()` dengan output capture app yang dimock.
- `record_worker` lokal: event recording, stop, finalize, antrean, `hold_upload`.
- Recovery session lokal dan file yang tidak terbaca.
- Pilot gate: enable ditolak tanpa doctor, diizinkan dengan doctor segar, approve
  membersihkan suspension.
- 59 test lama tetap lulus, termasuk backend Sunshine.

Test live:

1. `doctor` + rekam 30 detik di menu: cek H.264, AAC, 1920×1080, 60 fps, audio ada.
2. Satu match pilot: cek start dari layar kedua klub, stop Full Time, tidak ada stop
   halftime, FPS game tetap 60 menurut pengguna, file bisa diputar.
3. Review file, `record upload`, verifikasi channel `@sirfalski`, privasi Unlisted,
   dan pemrosesan YouTube.
4. `record local approve`, lalu satu match reguler untuk memastikan otomatis penuh.
5. Uji game ditutup saat rekaman dan saat watcher idle; pastikan recovery/stop bersih.

## Kriteria sukses

- Tidak ada Lenovo/SSH/Sunshine/Moonlight yang dibutuhkan untuk merekam.
- Capture dan audio berasal dari jendela eFootball di Mac.
- Deteksi match memulai dan menghentikan rekaman pada momen yang benar.
- Game tetap 60 FPS dan terasa tidak lag bagi pengguna.
- Upload Unlisted terverifikasi sebelum file lokal dihapus.
- Pilot menahan upload sampai review manual selesai.

## Rollout

1. Implementasi backend + test unit.
2. Doctor dan rekam 30 detik.
3. Pilot satu match dengan upload ditahan.
4. Review, upload, verifikasi.
5. Approve dan aktifkan match otomatis.
6. Update README: hapus bagian yang menyatakan capture ditangguhkan, jelaskan alur Mac
   lokal, dan tandai jalur Lenovo/Sunshine sebagai fallback historis.
