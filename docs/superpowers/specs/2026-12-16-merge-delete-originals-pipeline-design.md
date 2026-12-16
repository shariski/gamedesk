# Merge: hapus originals setelah merge sukses + pipeline in-flight 3

Date: 2026-12-16
Status: implemented 2026-12-16 (supersedes the deletion/parallelism parts of
`2026-12-12-youtube-session-merge-design.md`)

## Intent

Rekaman mentah semua match dari satu sesi eFootball Net sudah digabung menjadi
satu video. Saat ini file asli anggota merge tetap disimpan sampai video merged
terverifikasi di YouTube, sehingga selama upload dan pemrosesan YouTube ada dua
salinan penuh di external drive. Ditambah `MERGE_IN_FLIGHT_LIMIT = 2` dan
`merge_watch` yang menganggap job upload/processing sebagai "busy", sesi
berikutnya tertahan walaupun kapasitas disk masih cukup.

Tujuan perubahan:

1. File asli anggota merge dihapus segera setelah video merged lolos verifikasi
   lokal dan manifest-nya tersimpan; tidak perlu menunggu upload YouTube.
2. Proses merge berikutnya bisa berjalan sementara video sebelumnya masih
   diupload/diproses YouTube, dengan batas in-flight default 3.
3. Keamanan data tetap: merge gagal tidak pernah menghapus file asli, dan file
   merged tetap disimpan sampai terverifikasi di YouTube.

## Non-goals

- Upload jaringan paralel; upload ke YouTube tetap diserialkan oleh
  `upload-worker.lock`.
- Mengubah limit upload harian, chapter, privacy, atau format video.
- Menghapus file merged sebelum YouTube terverifikasi.
- Menghapus file anggota yang berubah/tidak cocok size atau SHA-256.

## Approaches

1. **Chosen — hapus originals setelah merge terverifikasi lokal + pipeline
   in-flight 3.** Peak storage saat build tetap ~2x (originals + output
   sementara), tapi setelah build selesai originals langsung dibebaskan.
   Merge berikutnya boleh build selama upload/processing berjalan; upload
   jaringan tetap satu per satu.
2. Hapus originals setelah merge + upload paralel 2+. Lebih cepat secara
   throughput kalau jaringan/YouTube mendukung, tapi bandwidth terbagi dan
   locking/retry lebih kompleks.
3. Hapus originals setelah merge saja tanpa mengubah pipeline. Paling kecil
   risikonya, tapi backlog tetap tertahan di in-flight/maksimal 2.

Opsi 1 dipilih karena menghasilkan penghematan storage terbesar tanpa membagi
bandwidth upload dan tetap menjaga file merged sampai terverifikasi YouTube.

## Design

### Deletion after verified merge

- `recording_merge.build()` tetap memverifikasi output sebelum rename atomik.
  Verifikasi diperkuat dengan scan paket/container `ffmpeg -v error -i <merge>
  -map 0 -c copy -f null -` setelah pengecekan stream/durasi `ffprobe`.
  Merge yang gagal verifikasi tidak pernah menyentuh file asli.
- Setelah `build()` sukses (manifest merge tersimpan, semua member ditandai
  `merged` + `merged_into`), `merge_worker` memanggil
  `recording_merge.delete_members(...)` sebelum memulai uploader.
- `delete_members` tetap memakai pemeriksaan path di dalam recordings directory,
  size, dan SHA-256 member; member yang berubah di-keep dan dicatat errornya.
  File `raw_file` yang berbeda ikut dihapus; yang sama dihitung sekali.
- Setelah YouTube verifikasi sukses, `upload_one` tetap menghapus file merged
  lalu memanggil `delete_members` sekali lagi secara idempoten untuk cleanup
  sisa jika proses sebelumnya terputus.
- Crash setelah merge sukses sebelum delete: originals masih ada; cleanup
  berjalan saat verifikasi upload atau pemanggilan berikutnya. Merge failure
  sebelum sukses tidak menghapus apa pun.

### Pipeline parallelism

- `merge_inflight_limit` dapat diatur di `recording.json`; default **3**,
  dibatasi 1..8.
- Job merge yang dihitung sebagai in-flight adalah job yang sudah/ sedang
  melewati build sampai menunggu YouTube: `queued`, `uploading`,
  `waiting_auth`, `waiting_upload_limit`, `retry`, `processing`,
  `waiting_channel_verification`.
- `merge_due` hanya menunggu job yang sedang `merging` (build/backoff). Bila
  slot in-flight masih ada, ia boleh membuat dan menjalankan build merge
  berikutnya walaupun video lain sedang upload/processing.
- `merge_watch` hanya menganggap busy bila ada job `merging`; batas in-flight
  ditangani `merge_due`. Semua merge build tetap diserialkan oleh
  `merge-worker.lock`.
- Upload ke YouTube tetap diserialkan `upload-worker.lock`. Menunggu lock
  upload tidak memakan timeout upload/verifikasi (deadline dihitung setelah
  lock didapat), sehingga uploader yang mengantre tidak keluar sebelum sempat
  upload.
- `merge_status` melaporkan alasan blocked sesuai aturan baru.

### Safety / invariants

- Member tidak pernah dihapus bila file merged belum ada dan lolos verifikasi.
- Tidak ada file yang dihapus bila size/SHA-256 tidak cocok manifest.
- Merge gagal / verifikasi gagal / disk penuh → originals tetap utuh; job merge
  gagal degrade ke upload per-member seperti sebelumnya.
- File merged tetap disimpan sampai `youtube_verified` lalu dihapus sesuai
  `delete_after_upload`.

## Tests

- Merge sukses menghapus member file + raw capture; manifest member menandai
  `local_deleted` / `raw_local_deleted`; file merged tetap ada.
- Merge gagal/verifikasi scan gagal tidak menghapus originals.
- Setelah upload terverifikasi, file merged dihapus dan `delete_members`
  idempoten.
- Member yang berubah tetap di-keep dan dilaporkan.
- `merge_inflight_limit` default 3 dan config dihormati; `merge_due`/
  `merge_watch` boleh memulai build saat job lain `uploading`/`processing`,
  tetapi tetap ditahan saat batas tercapai atau ada build `merging`.
- Uploader kedua menunggu lock upload tanpa timeout sebelum lock didapat.
- Update dokumen desain merge sebelumnya agar tidak bertentangan.
