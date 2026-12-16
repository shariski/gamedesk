# GameDesk

CLI untuk memindahkan monitor antara Mac mini dan Lenovo, serta merekam eFootball.
Xiaomi A27Ui memakai DDC; Arzopa dapat memakai auto-switch saat sinyal asal dilepas.
Perintah sehari-hari tetap sama, tanpa SSH manual.

```sh
gamedesk lenovo    # Siapkan output Lenovo, lalu lepaskan sinyal Arzopa dari Mac
gamedesk mac       # Sambungkan Arzopa di Mac, lalu standby-kan display Windows
gamedesk status    # Koneksi service dan agent, bukan input monitor yang sedang aktif
```

Shortcut keyboard Mac yang terpasang:

| Shortcut | Tombol | Run Shell Script |
|---|---|---|
| GameDesk Mac | Control+Command+1 | `/Users/shariski/.local/bin/gamedesk mac` |
| GameDesk Lenovo | Control+Command+2 | `/Users/shariski/.local/bin/gamedesk lenovo` |

Pada Details di aplikasi Shortcuts, aktifkan **Use as Quick Action → Services Menu**
dan nonaktifkan **Provide Output**. Pada 28 Oktober 2026, Lenovo mempunyai binding
tombol tetapi tidak muncul di menu Services karena Provide Output aktif. Menonaktifkannya
membuat kedua shortcut tersedia dan penekanan tombol kembali mencapai broker GameDesk.
Binding tetap sama; Option/Alt bukan bagian dari kombinasi yang tersimpan.

Deskflow pada Mac memakai `~/Library/Deskflow/Deskflow.conf`. Untuk client Lenovo
`[computer_DESKTOP-FHTLRP8]`, `modifierSuper=ctrl` dan `modifierCtrl=super`
menukar Command → Ctrl Windows serta Control → Windows. Mapping komputer Mac
tetap seperti semula. Perubahan ini diterapkan pada input melalui Deskflow;
keyboard fisik Lenovo tidak di-remap melalui registry Windows. Backup sebelum
perubahan ada di `Deskflow.conf.before-modifier-swap-20261028` pada direktori yang sama.

Pengecualian shortcut Mac di Lenovo ditangani `deskflow-switcher.exe` pada
`%LOCALAPPDATA%\GameDesk`, otomatis berjalan dari shortcut Startup
`GameDesk Deskflow Switcher.lnk`:

- Tahan Command dan tekan Tab: buka pemilih aplikasi Windows; Tab berikutnya maju.
- Sambil tetap menahan Command setelah Tab, tekan backtick (**`**): mundur.
- Lepaskan Command: pilih jendela yang disorot dan lepaskan Alt sintetis.
- Escape membatalkan pemilih. Backtick tanpa sesi Command+Tab tidak diubah oleh helper.
- Macro keyboard **LGui+LCtrl+LShift, tap 4**, lalu melepas ketiganya, diterjemahkan
  ke **Windows+Shift+S** untuk memilih area screenshot dan menyalin hasil ke clipboard.
  Setelah modifier dasar ditukar, macro tersebut tiba sebagai Ctrl+Win+Shift+4;
  tanpa pengecualian ini Windows menjalankan aplikasi taskbar nomor 4 sebagai admin.
  Helper menahan event digit 4 termasuk duplikatnya, mengirim Ctrl-up lalu tap S,
  dan mempertahankan Ctrl dalam keadaan dilepas sampai macro melepas Command.
  Ctrl tidak dikembalikan di tengah macro karena dapat memicu shortcut administrator.
  Jika pengguna tetap menahan Command dan melanjutkan ke kombinasi lain, Ctrl baru
  dikembalikan sebelum tombol berikutnya. Keyboard Mac dan firmware macro tetap
  memakai kombinasi semula. Pengguna sudah mengonfirmasi screenshot Lenovo masuk
  clipboard dan Steam tidak lagi ikut terbuka setelah perbaikan urutan modifier.

Helper memproses keyboard sintetis dengan extraInfo=0 saat client Deskflow berjalan,
sesuai format injeksi Deskflow 1.27. Keyboard fisik Lenovo tetap memakai Ctrl+Tab
standar. Output helper diberi marker sendiri untuk mencegah pemrosesan ulang.
Tidak ada pencatatan teks ketikan; `deskflow-switcher-state.json` hanya berisi status,
hitungan maju/mundur/screenshot, dan error. Perilaku app switcher dan Command+backtick pada Mac
tetap native.

Ketika koneksi Deskflow terputus atau diganti setelah server Mac restart, helper
Lenovo melepas Alt sintetis dan membersihkan status kombinasi tombol dari sesi lama.

Kalau Command+Tab atau macro screenshot berhenti merespons di Lenovo, jalankan dari Terminal Mac:

```sh
gamedesk restart-shortcuts
```

Perintah ini memakai alias SSH `lenovo` dan memulai ulang helper Deskflow di desktop Windows.
Akun Windows yang dipakai SSH perlu sedang login di desktop Lenovo.

Untuk memasang ulang, salin `windows/deskflow-switcher.cs` dan
`windows/install-deskflow-switcher.ps1` serta `windows/clipboard-image-repair.cs`
ke folder GameDesk Windows, lalu jalankan
installer tersebut di PowerShell. Hapus pengecualian dengan
`& "$env:LOCALAPPDATA\GameDesk\install-deskflow-switcher.ps1" -Uninstall`.
Mapping modifier dasar pada konfigurasi Deskflow tetap tersedia setelah helper dihentikan.

Helper yang sama menormalisasi screenshot Mac yang diterima Deskflow di Windows.
Pada pemeriksaan 1 November, gambar 3388×1538 sampai lengkap sebagai CF_DIB
dengan header V5/BI_BITFIELDS, tetapi Windows mengiklankan CF_DIBV5 tanpa data;
`Clipboard.ContainsImage()` bernilai true sementara `GetImage()` mengembalikan null.
Perbaikan menerbitkan bitmap BI_RGB dengan header 40 byte, HBITMAP, dan PNG standar agar
browser seperti WhatsApp Web dapat memakai PNG. Ukuran gambar dan warna piksel
dipertahankan; gambar tidak diperkecil dan payload tidak ditulis ke log/disk.

`clipboard-image-repair.cs` hanya memproses gambar yang masih dimiliki proses
Deskflow dan mempunyai marker `Deskflow Ownership`. Konversi berjalan di worker
terpisah dari hook keyboard, memeriksa clipboard sequence sebelum menulis, dan
mempertahankan marker untuk menghindari loop sinkronisasi balik. Marker
`GameDesk Normalized Image 1` mencegah normalisasi berulang, termasuk setelah helper
restart; teks tidak ditulis ulang. Status hasilnya ada pada objek
`clipboard` di `deskflow-switcher-state.json`. Unit test konversinya berada pada
`tests/test_clipboard_image_repair.cs`; regresi shortcut tetap diuji terpisah.
Readback native mengonfirmasi PNG clipboard dapat didekode pada ukuran 3388×1538
(185761 byte PNG), dengan satu perbaikan dan tanpa error/loop. Pembacaan bitmap
melalui `Windows.Forms.Clipboard.GetImage()` pada probe tetap null; PNG adalah
representasi yang tersedia untuk aplikasi browser pada perbaikan ini. Konfirmasi
preview WhatsApp Web tetap menjadi pemeriksaan akhir di aplikasi pengguna.

Deskflow sejak perbaikan 28 Oktober 2026 memakai jalur Tailscale langsung:
server hanya bind ke `100.118.145.10:24800`, client Lenovo memakai
`remoteHost=100.118.145.10`. `clipboardSize=32` dan `enableClipboard=true` dipertahankan.
Transfer clipboard gambar besar menyebabkan jalur TLS Deskflow berhenti merespons,
diikuti `server is dead` di client dan kursor macet. Masalah tetap terjadi ketika helper
keyboard dihentikan dan ketika TLS memakai jalur Tailscale. Pengguna mengonfirmasi
kursor normal setelah TLS internal Deskflow dilewati melalui tunnel Tailscale.

`[security] tlsEnabled=false` pada kedua ujung berlaku bersama bind server khusus
IP Tailscale; enkripsi transport ditangani WireGuard/Tailscale. Jangan memindahkan
listener ini ke `0.0.0.0`/LAN tanpa mengembalikan TLS atau transport terenkripsi lain.
Saat pengujian koneksi Tailscale langsung memakai endpoint LAN kedua komputer.
Helper Command+Tab sudah diaktifkan kembali setelah masalah transfer teratasi.
Backup sebelum migrasi ada di `Deskflow.conf.before-cursor-repair-20261028` (Mac)
dan `Deskflow.conf.before-transport-fix-20261028` (Lenovo).

Jika aplikasi Tailscale GUI dihapus dan Mac memakai daemon CLI, alamat yang dipakai
adalah `100.97.34.128`; `100.118.145.10` di atas milik node GUI lama. Deskflow dan
GameDesk harus dimigrasikan pada kedua komputer. Jalankan dari Terminal lokal Mac
sebagai `shariski` tanpa sudo, dengan desktop Windows akun `falah` sudah login:

```sh
/opt/homebrew/bin/python3 /Users/shariski/Work/gamedesk/tools/repair-cli-tailnet.py
```

Skrip memeriksa SSH Lenovo lewat IP Tailscale `100.104.91.107` sebelum mengubah
konfigurasi. Cadangan disimpan di `~/.config/gamedesk/tailnet-backup-*` pada Mac dan
`%LOCALAPPDATA%\GameDesk\tailnet-backup-*` pada Lenovo. Skrip memperbarui bind
Deskflow, endpoint GameDesk, dan `HostName` pada blok SSH Lenovo; kemudian memulai
ulang aplikasi pada sesi desktop masing-masing. Hasil akhir memeriksa SSH,
koneksi TCP Deskflow yang established, dan heartbeat agent GameDesk. Perpindahan
input monitor fisik tetap perlu dicoba memakai shortcut yang biasa.

Deskflow 1.27 juga mempunyai bug kursor Mac tetap terlihat/bergerak saat input
sebenarnya berada di client ([issue #10225](https://github.com/deskflow/deskflow/issues/10225)).
Workaround lokal `macos/cursor-guard.swift` menyediakan panel transparan dengan
kursor kosong selama event keluar dari Mac, lalu menghapusnya saat kembali.
Pendekatan visual ini mengikuti [perbaikan upstream yang masih draft](https://github.com/deskflow/deskflow/pull/10231).
Helper tidak mengubah posisi mouse, mengalihkan input, atau mengakses clipboard.

Versi awal panel saja belum andal: `NSCursor.set()` dapat hanya mengubah kursor
aplikasi helper saat aplikasi Mac lain aktif. Versi 2 mengaktifkan property
WindowServer `SetsCursorInBackground` khusus koneksi helper (SPI privat, dimuat
dinamis), dengan readback sebelum dianggap tersedia. Gambar cursor kosong mempunyai
bitmap RGBA transparan eksplisit. Helper memeriksa alpha gambar `NSCursor.currentSystem`,
sehingga panel aktif saja tidak dianggap sebagai bukti cursor sistem sudah kosong.
Pengujian native 30 Oktober memverifikasi property aktif, gambar cursor sistem
transparan pada dua display, lalu property/panel dilepas saat kembali ke Mac.
Hasil penggunaan visual tetap perlu dikonfirmasi pengguna.

Probe A/B pada sesi yang sama mereproduksi kegagalan versi awal: cursor aplikasi
transparan (`true`), tetapi cursor sistem tidak transparan (`false`) ketika
background control dimatikan. Mengaktifkan property tersebut mengubah cursor sistem
menjadi transparan (`true`) tanpa menjadikan helper aplikasi foreground. Probe
mengembalikan gambar cursor sebelumnya dan menonaktifkan property saat selesai.

`cursor-guard-state.json` memuat `version`, `background_cursor`,
`system_cursor_blank`, dan jumlah reassertion. Riwayat transisi serta perubahan
cursor tersimpan di `cursor-guard-events.jsonl` (rotasi 512 KB, satu backup), tanpa
rekaman ketikan atau screenshot. Workspace/foreground changes memicu pemeriksaan
ulang. Installer menunggu job launchd lama benar-benar terlepas sebelum bootstrap
ulang untuk menghindari race error 5 saat upgrade.

Pasang atau hapus dengan:

```sh
python3 macos/install-cursor-guard.py
python3 macos/install-cursor-guard.py --uninstall
```

Installer memasang LaunchAgent `local.gamedesk.cursor-guard`, serta hook
`[core] enableEnterCommand/enterCommand` dan `enableExitCommand/exitCommand` pada
Deskflow. Binary dan status ada di `~/.config/gamedesk/cursor-guard*`.
Panel otomatis dilepas bila proses Deskflow pemilik event berakhir. Urutan event
memakai waktu mulai proses pengirim agar event terlambat tidak menutupi Mac yang
sudah dimasuki lagi. Pengaturan modifier, clipboard 32 MB, dan bind Tailscale
dipertahankan. Backup sebelum pemasangan adalah
`~/Library/Deskflow/Deskflow.conf.before-cursor-guard-20261030`.

Pada susunan Xiaomi semula, Mac memakai HDMI 2 dan Lenovo memakai USB-C. Video,
audio dan controller tidak melewati broker. Agent Windows memeriksa permintaan
setiap satu detik. Windows harus sudah login, Lenovo harus menyala, dan kedua komputer
harus bisa saling menjangkau lewat LAN atau Tailscale.

## Arzopa tanpa DDC (27 Oktober 2026)

Arzopa pada setup ini teridentifikasi sebagai GWD2160, 2560×1600. Pembacaan DDC
brightness, input `0x60`, versi VCP dan capabilities gagal dari Windows; pembacaan
dari Mac juga gagal. Pengguna sudah mengonfirmasi pergantian fisik **Mac → Windows
dan Windows → Mac** melalui alur sinyal GameDesk. Xiaomi saat ini hanya tersambung
ke Mac sehingga tidak perlu dipindahkan; hanya Arzopa yang berganti komputer.

Aktifkan jalur sinyal pada konfigurasi Mac, lalu perbarui agent Windows seperti biasa:

```sh
gamedesk configure --signal-display-uuid 95CB11B9-EF93-4BF9-921C-4EB6C16A64E2
gamedesk service restart
gamedesk windows-setup --copy
```

Setup yang terpasang sudah memakai agent versi 10 dan endpoint Mac saat ini
`http://100.118.145.10:48732` (LAN `192.168.1.16`). Konfigurasi pada kedua komputer
sudah diperbarui langsung. Agent tetap dimulai melalui shortcut Startup yang sama.
Jangan menyalin IP historis pada bagian migrasi di bawah tanpa mengecek `gamedesk status`.

`gamedesk lenovo` membangunkan display Windows dan menunggu respons agent sebelum
menonaktifkan Arzopa pada Mac. `gamedesk mac` mengaktifkan Arzopa pada Mac sebelum
agent meminta display Windows masuk standby. Ini tidak menidurkan komputer Windows.
Xiaomi tetap memakai DDC jika identifier-nya terdeteksi pada Lenovo; bila tidak ada,
perintahnya dilewati. Gunakan identifier model `XMI27A1` untuk deteksi Xiaomi ini.

Agent 9 memperbaiki kondisi ketika `SC_MONITORPOWER=-1` diterima tetapi display
Windows tetap OFF, sehingga monitor masuk No Signal setelah Mac dilepas. Wake sekarang
mereset timer display melalui `SetThreadExecutionState`, dengan gerak mouse berlawanan
tanpa klik sebagai fallback. Agent membaca `GUID_SESSION_DISPLAY_STATUS` dan baru
mengakui permintaan setelah Windows melaporkan ON. Standby juga ditunggu sampai OFF.
Bila wake gagal, broker memulihkan sinyal Mac. Status daya ini adalah status OS Windows,
bukan pembacaan sumber input fisik Arzopa.

Perbaikan 2 November menangani kegagalan kembali ke Mac setelah service hidup
berhari-hari. Broker lama masih melihat Arzopa nonaktif dan berulang kali mendapat
error 1001, sementara proses CoreGraphics baru melihat display yang sama sudah aktif.
`display_signal.py` sekarang melakukan query dan perubahan native dalam proses
pendek terpisah pada main thread, lalu memeriksa hasil melalui proses baru lagi.
Error 1001 hanya dianggap selesai bila readback baru membuktikan kondisi tujuan
sudah tercapai; kegagalan yang tidak mengubah status tetap dilaporkan. Service broker
tidak memuat framework CoreGraphics ke proses yang hidup lama. Agent 10 juga
mendaftarkan ulang callback daya sebelum tiap perintah untuk menyegarkan status
awal setelah uptime panjang/pergantian desktop. Uji proses segar dan siklus Lenovo
→ Mac telah lulus; status akhir Mac aktif dan display Windows OFF.

Windows standby berlaku untuk seluruh display pada sesi pengguna. Input keyboard/mouse
Windows dapat membangunkannya lagi. Auto-switch dan waktu perpindahan tetap mengikuti
firmware monitor; respons CLI menunjukkan perintah OS selesai, bukan pembacaan input
fisik Arzopa. Verifikasi dua arah secara visual setelah kabel/topologi berubah.
Mac menyimpan identitas display yang dinonaktifkan agar dapat mengaktifkannya lagi;
logout/reboot mengembalikan koneksi default. Xiaomi harus tetap menjadi layar utama Mac.

Nonaktifkan jalur Arzopa dengan `gamedesk configure --signal-display-uuid ''`, restart
service, lalu perbarui agent. Alur DDC Xiaomi semula tetap tersedia.

Referensi: [DDC Arzopa dapat dipengaruhi jalur/driver](https://github.com/rockowitz/ddcutil/issues/307),
[input-select terpisah dari dukungan brightness](https://betterdisplay.pro/guide/faq/connections/missing-input-source/),
[API disconnection yang dipakai displayplacer](https://github.com/jakehilborn/displayplacer/blob/master/src/DisplayPlacer.c),
[Windows display execution state](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-setthreadexecutionstate),
[Windows session display notifications](https://learn.microsoft.com/en-us/windows/win32/power/power-setting-guids).

## Mac

Python 3 dan m1ddc dari Homebrew sudah tersedia pada setup ini. Tidak ada dependency pip.

```sh
chmod +x /Users/shariski/Work/gamedesk/gamedesk
mkdir -p ~/.local/bin
ln -s /Users/shariski/Work/gamedesk/gamedesk ~/.local/bin/gamedesk
gamedesk init --mac-input 18 --lenovo-input 16 --display-uuid 8B97506A-F70D-4C8B-A41E-BFCF7A02B898
gamedesk service install
gamedesk status
```

`init` mendeteksi IP LAN Mac. Jika diperlukan: `gamedesk init --lan-ip 192.168.1.8`.
Service berupa LaunchAgent pengguna dan aktif otomatis saat login Mac. LaunchAgent juga
tetap berjalan saat terminal ditutup atau ada sesi SSH, selama sesi login Mac masih aktif.

Konfigurasi dan token disimpan dengan permission `600` di `~/.config/gamedesk/`.
Log service ada di `~/Library/Logs/gamedesk/`.

## Pasang agent Lenovo sekali

Di Mac:

```sh
gamedesk windows-setup --copy
```

Perintah instalasi disalin ke clipboard Mac; salin **teks perintah yang sama** ke Lenovo
(misalnya melalui chat pribadi atau aplikasi clipboard yang sudah kamu gunakan).
Teks juga disimpan di `~/.config/gamedesk/windows-setup.txt`.
Jalankan di **Windows PowerShell sebagai pengguna biasa**, bukan Administrator.
Windows tidak memerlukan Python, SSH server, Tailscale, atau port masuk baru.

Installer mengunduh dua skrip kecil beserta konfigurasi dari service Mac melalui LAN.
Jika path ControlMyMonitor belum diisi, dialog akan meminta kamu memilih exe yang sudah ada.
Installer meminta:

1. Angka input untuk Mac yang berhasil di ControlMyMonitor. Setup sekarang memakai
   HDMI 2 (`18`); susunan lama memakai USB-C (`16`).
2. Monitor identifier. Default serial Xiaomi `6638000001448`; gunakan identifier unik
   dari **Ctrl+M** di ControlMyMonitor jika berbeda. `Primary` dapat berubah saat konfigurasi
   layar berubah, sehingga serial atau device name lebih cocok.

Agent disimpan di `%LOCALAPPDATA%\GameDesk`. Shortcut `GameDesk.lnk` di folder Startup
menjalankannya tanpa jendela saat login. Tugasnya hanya menjalankan perintah input Mac
yang disimpan di konfigurasi lokal, bukan menjalankan perintah shell dari jaringan.

Agent versi `6` otomatis membuka instance GUI ControlMyMonitor dalam keadaan minimized
saat mulai berjalan. Sebelum setiap permintaan, agent mengecek proses dari path exe yang
sama pada sesi Windows pengguna ini. Jika aplikasinya ditutup, agent membukanya kembali
dan menunggu siap sebelum menjalankan command line. Instance yang sudah berjalan dipakai
tanpa membukanya lagi. Path kerja command line sama dengan folder ControlMyMonitor.

Untuk memperbarui agent yang sudah terpasang, jalankan `gamedesk windows-setup --copy`
di Mac dan jalankan teksnya di PowerShell Lenovo seperti sebelumnya. Konfirmasi input
`18` dan identifier `XMI27A1`. `gamedesk status` akan menunjukkan
`agent_version: "6"` setelah pembaruan aktif.

Jika ingin ControlMyMonitor masuk tray tanpa jendela utama saat mulai, aplikasi mempunyai
opsi **Put Icon On Tray** dan **Start As Hidden**. Aktifkan keduanya melalui menu Options
pada aplikasi. Agent tidak menulis atau mengganti konfigurasi ControlMyMonitor milikmu.
Referensi opsi ini ada di [riwayat versi NirSoft](https://www.nirsoft.net/utils/control_my_monitor.html).

Setelah installer selesai, di Mac jalankan `gamedesk status`: agent Lenovo seharusnya `online`.
Uji `gamedesk lenovo` lalu `gamedesk mac`, sambil memastikan monitor benar-benar berpindah.
Respons selesai dari m1ddc/ControlMyMonitor **bukan** verifikasi input fisik panel.
Agent memeriksa input melalui `/GetValue` sebelum menulis. Pembacaan `0` dicoba ulang
maksimal dua kali dengan jeda 500 ms selama batas waktu permintaan masih cukup.
Gunakan ID model unik `XMI27A1` pada setup ini; nomor device `Monitor0/Monitor1` dapat berubah. Jika identifier tidak
terbaca atau tidak menunjuk input yang dikenal (16/18/27), permintaan gagal dengan
pesan yang meminta pencocokan identifier Windows, bukan melaporkan sukses.

### Mengubah konfigurasi

Sebelum setup atau ketika ingin mengganti pengaturan:

```sh
gamedesk configure --windows-exe 'C:\Tools\ControlMyMonitor.exe' --mac-input 18 --lenovo-input 16
gamedesk configure --display-uuid 8B97506A-F70D-4C8B-A41E-BFCF7A02B898
gamedesk configure --windows-monitor '6638000001448'
gamedesk service restart
gamedesk windows-setup --copy
```

Ulangi setup Windows setelah perubahan agar konfigurasi baru dipakai agent.
Installer akan menghentikan instance agent lama dan menjalankan penggantinya.
Nilai yang kamu pilih saat instalasi Windows tersimpan di Windows, dan terlihat lewat
`gamedesk status`. Nilai tersebut tidak otomatis mengubah konfigurasi Mac.

Perpindahan ke USB-C pada 19 Oktober 2026 tidak menghubungkan monitor langsung ke
NVIDIA: probe native masih menempatkan Xiaomi XMI27A1 pada Intel HD Graphics 630.
Windows sempat memilih 3840×2160 sekitar 60 Hz, kemudian terbaca 2560×1440 sebelum
dipulihkan ke 1600×900 60 Hz. Mode baru lolos CDS_TEST dan disimpan ke registry;
pengguna mengonfirmasi FPS latihan kembali 60. Capture tetap dimatikan.
Pembacaan input dari ControlMyMonitor dapat mengembalikan `0` saat sambungan
USB-C Windows tidak aktif setelah panel dipindah ke HDMI Mac. Karena itu, jangan
menganggap pembacaan dari sambungan tidak aktif sebagai bukti bahwa switch gagal.

## Kontrol dari luar rumah

SSH ke Mac melalui Tailscale yang sudah kamu gunakan:

```sh
ssh shariski@100.97.34.128 '~/.local/bin/gamedesk lenovo'
ssh shariski@100.97.34.128 '~/.local/bin/gamedesk mac'
ssh shariski@100.97.34.128 '~/.local/bin/gamedesk status'
```

Gunakan username/address Mac yang memang bekerja pada konfigurasi SSH milikmu.
Path absolut diperlukan jika PATH sesi SSH tidak memuat `~/.local/bin`.
Tidak ada web app atau service GameDesk yang perlu dibuka ke internet.

## Pindah dari LAN ke Tailscale

Dukungan Tailscale sudah disiapkan di service Mac pada `100.97.34.128:48732`.
Agent tetap bisa menggunakan LAN sampai kamu menyelesaikan migrasi berikut.
Alamat Tailscale node tetap sama selama node terdaftar; perubahan DHCP LAN tidak
mengubah alamat ini. Instalasi ini menggunakan koneksi Tailscale untuk agent,
sementara game memakai rute internet normal jika Exit Node = None.

### 1. Instal Tailscale di Lenovo

1. Download installer `.exe` dari [download Windows resmi](https://tailscale.com/download/windows).
2. Jalankan installer dan setujui permintaan Windows untuk instalasi.
3. Klik panah tray dekat jam Windows, klik kanan ikon Tailscale, pilih **Log in**.
4. Login ke akun/tailnet yang sama dengan Mac. Pastikan **Mac mini** terlihat dalam
   daftar **Network devices** atau pada [Machines](https://login.tailscale.com/admin/machines).
5. Pada menu Tailscale, pilih **Use exit node → None**. Jika submenu exit node tidak
   muncul karena tidak tersedia exit node, biarkan konfigurasi default.
6. Pada **Preferences**, aktifkan **Run unattended** dan setujui dialog aplikasi.
   Ini menjaga koneksi Tailscale Windows setelah restart/logout. Agent GameDesk
   sendiri tetap berjalan saat pengguna Windows login, karena membutuhkan sesi layar.

Referensi: [instalasi Windows](https://tailscale.com/docs/install/windows),
[Run unattended](https://tailscale.com/docs/how-to/run-unattended),
[pengaturan exit node](https://tailscale.com/docs/features/exit-nodes/how-to/setup?tab=windows).

### 2. Uji koneksi dari Lenovo

Di Windows PowerShell biasa:

```powershell
& 'C:\Program Files\Tailscale\tailscale.exe' status
& 'C:\Program Files\Tailscale\tailscale.exe' ping 100.97.34.128
Test-NetConnection 100.97.34.128 -Port 48732
```

`status` harus menampilkan Mac mini dalam tailnet. `ping` harus mendapat balasan
dan pemeriksaan port harus menunjukkan **TcpTestSucceeded: True**. Ping lewat relay
tetap dapat bekerja untuk kontrol monitor; rute internet game tidak dialihkan olehnya.

### 3. Ubah endpoint instalasi agent dari Mac

```sh
gamedesk configure --network tailscale --tailscale-ip 100.97.34.128
gamedesk service restart
gamedesk windows-setup --copy
```

Perintah setup sekarang menggunakan Tailscale. Pindahkan teks yang disalin ke
PowerShell Lenovo dan jalankan sebagai pengguna biasa. Installer memperbarui agent,
config, dan startup yang sudah ada. Pada prompt gunakan **16** dan
**`XMI27A1`**; ini nilai yang sudah berhasil pada setup saat ini.

Setelah migrasi, `%LOCALAPPDATA%\GameDesk\config.json` di Lenovo harus berisi:

```json
"server": "http://100.97.34.128:48732"
```

HTTP ini berada di dalam tunnel Tailscale yang mengenkripsi koneksi antarperangkat.
Endpoint LAN lama tetap tersedia selama transisi. Keberhasilan agent di LAN belum
membuktikan migrasi, sehingga periksa endpoint agent pada langkah berikut.

### 4. Uji kontrol dan restart

Di Mac:

```sh
gamedesk status
```

Service dan agent harus **online**. Di informasi agent, `server` harus
`http://100.97.34.128:48732` dan `source_ip` merupakan IP Tailscale Lenovo (100.x).
Baris endpoint setup saja bukan bukti bahwa agent sudah diperbarui.

Lalu jalankan satu per satu dan amati panel:

```sh
gamedesk lenovo
gamedesk mac
```

Perintah pertama harus menampilkan Lenovo; kedua harus kembali ke Mac. Untuk menguji
restart, simpan pekerjaan, restart Lenovo dan login, lalu ulangi `gamedesk status`
dan kedua perintah. Ulangi setelah restart dan login Mac. Beri beberapa detik untuk
koneksi dan agent startup; listener eksternal Mac mencoba ulang tiap 15 detik jika
interface jaringan belum siap saat login.

### Jika ada langkah gagal

| Gejala | Langkah berikut |
| --- | --- |
| Mac tidak terlihat di `tailscale status` | Cocokkan akun/tailnet dan pastikan kedua perangkat tersambung; lihat Machines jika perangkat menunggu approval. |
| Tailscale ping berhasil tetapi TCP port gagal | Di Mac jalankan `gamedesk service restart`; pastikan Tailscale Mac aktif dan firewall mengizinkan Python service. |
| Port berhasil tetapi agent masih LAN/offline | Ulangi setup baru dari `windows-setup --copy`; cek field `server` pada config Windows. |
| Agent online tetapi monitor tidak pindah | Kirim output `gamedesk mac` dan `gamedesk status`; cek angka 16 dan device name yang dipakai. |
| Setelah restart agent belum online | Login pengguna Windows yang memasang agent; pastikan shortcut GameDesk pada `shell:startup` dan Tailscale terhubung. |

Jika perlu kembali ke LAN:

```sh
gamedesk configure --network lan --lan-ip IP_LAN_MAC_SAAT_INI
gamedesk service restart
gamedesk windows-setup --copy
```

Jalankan ulang setup itu di Windows agar endpoint agent juga kembali ke LAN.

## Koneksi dan timeout

Broker mendengarkan `127.0.0.1:48732` untuk CLI dan IP LAN Mac pada port yang sama untuk
agent Windows. Jika dikonfigurasi, IP Tailscale Mac juga didengarkan pada port yang sama.
Perintah switch hanya diterima dari loopback dengan token CLI.
Agent menggunakan token terpisah untuk mengambil dan mengakui permintaan. Jaringan
agent menggunakan HTTP pada LAN pribadi; akses remote ke CLI menggunakan SSH/Tailscale.

Permintaan menunggu maksimal 18 detik. Perintah yang belum diambil dan sudah kedaluwarsa
tidak akan dikirim setelah Lenovo kembali online. Permintaan yang sudah diambil tidak
dikirim ulang jika respons hilang. Jika timeout terjadi setelah pengambilan, CLI menyebutkan
bahwa hasil fisik belum diketahui. Restart service juga menghapus permintaan yang tertunda.

Jika IP Mac berubah setelah pindah dari Wi-Fi ke LAN, perbarui:

```sh
gamedesk configure --lan-ip IP_LAN_MAC_BARU
gamedesk service restart
gamedesk windows-setup --copy
```

IP reservation di router dapat menjaga alamat tetap sama.
Dalam mode Tailscale, perubahan IP LAN tidak memerlukan pembaruan agent. Loopback dan
listener Tailscale tidak tergantung pada ketersediaan IP LAN lama; listener jaringan
yang belum siap dicoba ulang setiap 15 detik.

Jika agent offline, cek apakah kedua device di jaringan yang sama, service Mac berjalan,
dan alamat Mac benar. Jika firewall macOS memblokir koneksi, izinkan Python yang menjalankan
service pada jaringan rumah. Jangan mematikan firewall seluruhnya.
Di Lenovo, lihat `%LOCALAPPDATA%\GameDesk\agent.log` atau jalankan agent secara terlihat:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\GameDesk\agent.ps1"
```

Agent hanya boleh berjalan sekali. Untuk debugging, hentikan instance background dari
Task Manager sebelum menjalankannya secara terlihat.

## Menghentikan / menghapus

Mac:

```sh
gamedesk service stop
rm ~/Library/LaunchAgents/local.gamedesk.plist
rm ~/.local/bin/gamedesk
```

Windows:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\GameDesk\uninstall.ps1"
```

Setelah agent berhenti dan shortcut startup dihapus, folder `%LOCALAPPDATA%\GameDesk`
dapat dihapus. ControlMyMonitor tetap ada.

## Verifikasi pengembangan

```sh
python3 -m unittest discover -s tests -v
pwsh -NoProfile -File tests/test_agent_startup.ps1
```

Tes menggunakan agent simulasi dan m1ddc yang dimock: autentikasi, pemisahan token,
pengiriman dan acknowledgment, timeout/expiry, serta penolakan perintah bersamaan.
Tes ini tidak membuktikan kemampuan perangkat keras Windows atau monitor.
Tes PowerShell memeriksa parsing script dan alur membuka GUI yang belum berjalan,
memakai instance yang ada, membuka ulang setelah ditutup, dan meneruskan error startup.
Penemuan/launch proses Windows dimock pada tes tersebut; uji akhir perlu dilakukan
dengan ControlMyMonitor di Lenovo setelah agent diperbarui.

Referensi command line: [ControlMyMonitor / NirSoft](https://www.nirsoft.net/utils/control_my_monitor.html),
[m1ddc](https://github.com/waydabber/m1ddc).

## Controller Fantech USB pada Bridgeplay

Perbaikan 14 November 2026 untuk Fantech Shooter II USB (`0f00:0570`):
mapping lama menempatkan Start di `b7`, padahal itu tombol digital R2 pada
descriptor USB dengan 14 tombol. Mapping USB yang benar memakai Select `b8`,
Start `b9`, L3 `b10`, R3 `b11`, serta trigger analog L2 `a3` dan R2 `a4`.
Mapping dongle `0f0d:0162` memiliki urutan berbeda dan tetap dipertahankan.

Untuk memasang ulang setelah database Bridgeplay berubah:

```sh
python3 macos/fix-fantech-usb.py
```

Script mencadangkan `~/Library/Application Support/bridgeplay/gamecontrollerdb.txt`
sebelum menggantinya secara atomik. Jalankan ulang tanpa perubahan tidak membuat
backup tambahan. Tetap gunakan Steam Input nonaktif dan launch options
`BRIDGEPLAY_RAW_CONTROLLERS=1 %command%`. Setelah pertandingan selesai, tutup
eFootball sepenuhnya dan buka lagi agar Wine memuat mapping baru.

Verifikasi menggunakan SDL2 dari runner Wine yang sama, dengan controller virtual
yang mengirim semua 14 tombol mentah, 6 sumbu (termasuk tombol digital trigger),
dan 16 kombinasi D-pad:

```sh
xcrun clang -arch x86_64 -Wall -Wextra tests/test_fantech_usb.c -o /tmp/test-fantech-usb
/tmp/test-fantech-usb \
  "$HOME/Library/Application Support/bridgeplay/runners/crossover-winecx-11.17/CrossOver/lib/libSDL2-2.0.0.dylib" \
  "$HOME/Library/Application Support/bridgeplay/gamecontrollerdb.txt"
```

Mapping lama menghasilkan 10 kegagalan, termasuk R2 memicu Start; mapping baru
lulus. Pembacaan controller USB fisik juga menunjukkan R2 mengubah sumbu trigger
tanpa mengaktifkan Start pada mapping baru. Verifikasi di game tetap membutuhkan
restart game, karena proses Wine yang sudah berjalan menyimpan mapping lama.

## Rekaman manual lokal di macOS

Profil lokal saat ini memakai **1280×720, target 60 FPS, H.264 dan audio game**.
`gamedesk record start` dan `gamedesk record stop` tersedia sebagai kontrol manual.
`match_auto`, `auto_record`, dan `calibration_armed` nonaktif. Rekaman langsung
memakai `GameDesk Capture.app`, binary Swift ARM64 yang dikompilasi dengan `-O`,
ScreenCaptureKit, dan `SCRecordingOutput`; tidak melewati Sunshine/Moonlight atau
encoder video Python. Python menangani kontrol proses dan antrean file.

Worker `local.gamedesk.recording` dinonaktifkan secara persisten melalui
`launchctl disable gui/$(id -u)/local.gamedesk.recording`, sehingga tidak hidup
kembali saat login. Rekaman manual tetap berfungsi. Upload dilakukan secara
otomatis setelah perekam menutup dan memvalidasi file:

```sh
gamedesk record start
gamedesk record stop
gamedesk record upload  # Opsional: mencoba ulang antrean secara manual
```

`auto_upload=true` mengaktifkan uploader khusus untuk ID rekaman yang baru selesai.
Uploader hanya hidup selama upload, retry terbatas, dan verifikasi YouTube, lalu
keluar; tidak ada service yang memeriksa game atau antrean ketika tidak ada pekerjaan.
Start/stop juga dapat dipicu oleh aktivitas UDP di eFootball Net (lihat di bawah).
Rekaman tes, pilot yang ditahan, dan profil dengan
`auto_upload=false` tidak memulai uploader. File tetap disimpan bila login diperlukan
atau upload gagal. Dua uploader diserialkan melalui lock agar tidak mengunggah
bersamaan. Uploader menunggu pemrosesan YouTube sampai satu jam, atau berhenti
setelah tiga kegagalan. `gamedesk record upload` mencoba antrean yang siap dari
rekaman terbaru ke terlama.

Upload manual dan otomatis memeriksa file dengan `ffprobe`. Rekaman harus punya
trek video yang dapat dibaca dengan durasi minimal 10 detik. GameDesk menandai
rekaman yang gagal validasi sebagai `skipped_invalid` di `gamedesk record status`
dan menyimpan file lokalnya.

`upload_raw=true` memakai MP4 hasil capture tanpa normalisasi/transcode tambahan.
Saat merekam, pemeriksaan stop, proses induk, jendela game, dan storage tetap
berjalan untuk menutup file dengan aman. Ini berbeda dari deteksi match otomatis.
Saat tidak merekam, proses capture dan pendamping rekaman tidak berjalan; uploader
dapat tetap hidup sampai upload/verifikasi rekaman yang baru selesai berakhir.
Broker perpindahan monitor adalah service terpisah.

### Automatic video from eFootball Net

Enable **Automatically record match video** in eFootball Net's **Live monitor**
or **Monitor** menu, or run `efootball-net recording --enable` once. Keep the app
open with **packet details** enabled while playing on the Mac. The existing
local recorder starts when sustained match UDP is detected and stops after more
than 15 seconds of quiet traffic, an endpoint change, game exit, disabling the
setting, or monitor shutdown. Initial detection takes at least five seconds;
these are connection boundaries rather than exact kickoff/full-time detection.

This bridge uses the current capture and automatic-upload configuration, without
requiring the old recording LaunchAgent or UI watcher. It never takes ownership
of an existing manual capture, and manual stop suppresses restart for the same
detected match. The setting persists and applies only to desktop gameplay.
Use `efootball-net recording --disable` to return to manual control.
If an established capture stream fails during the same match, the bridge can
record a continuation file after a three-second delay, with at most three recovery
attempts. Manual stop, storage limits and permission errors do not restart capture.
Capture failures retain their native error code and stop reason even when the
partial video is valid and queued for upload. ScreenCaptureKit error `-3822`
means macOS stopped recording because of insufficient storage; it does not mean
the UDP match ended. Footage after a stopped capture cannot be recovered.
See [eFootball Net instructions](efootball_net/README.md#automatic-match-video).

### Session batching and per-match chapters

YouTube limits how many videos a channel can publish per day. When
`"merge_enabled": true` is set in `~/.config/gamedesk/recording.json`, finished
matches stop uploading on their own and wait in the `pending_merge` phase. All
matches from one eFootball Net session are merged into a single Unlisted video
with a chapter per match.

A session closes when monitoring stops, after 60 minutes without a new match, or
when you press **Close session & upload** in the Live monitor. A session with a
single match is uploaded directly instead of being merged. Because the recording
LaunchAgent is intentionally disabled, every finished match in a merge-enabled
profile starts a small watcher process for its session (one per session, guarded
by a lock). The watcher checks every 30 seconds until the session ends or goes
idle, then starts the merge and exits; it also starts the single upload for a
one-match session, and falls back to per-match uploads after a failed merge. Use
`gamedesk record merge --session <id>`, `--day YYYY-MM-DD`, or `--all-pending`
from the terminal for the same operation.

Check the queue from a terminal with `gamedesk record merge-status`. Add
`--watch` to refresh every 10 seconds and `--json` for scripting. It shows what
is merging or uploading (with upload progress), what is still waiting to be
packed, whether the next pack is blocked, and the URLs of finished videos.

Recordings made before this feature have no `net_session`. Instead of one video
per calendar day, `--all-pending` and the automatic scheduler pack those legacy
files into blocks of up to `merge_max_hours` (four hours by default) without
respecting day boundaries. Short days therefore share one video and get a proper
chapter list, and the 77-file backlog becomes a handful of uploads instead of
one per day. A block never spans two sessions, and a recording shorter than ten
seconds is not merged; it is left to the normal uploader, which marks it
`skipped_invalid`.

Enter the result while it is still fresh with
`gamedesk record note <recording-id|--last> "vs Budi 2-1"`, or through the
**Result** field in the Live monitor. Notes are accepted up to 15 minutes after
the last match; a note is refused once its recording has been merged.

Parts are sized from the free space on the recording volume (at most 11 hours and
200 GB per part, with a 2.2x encode reserve), and the default soft cap is four
hours per part (`merge_max_hours`). Merging is serial: build, upload, verify, and
only then delete the originals and the per-match raw captures. A group that fails
three times degrades to ordinary per-match uploads instead of retrying forever.
YouTube needs at least three timestamps for a chapter list; two-match videos list
their matches as plain description lines.

### External recording storage

This Mac stores game videos in `/Volumes/External/GameDesk`. Both capture files
and any optional video export are written to the selected recording folder;
the existing upload queue points to those files. Small configuration files,
session manifests and logs remain on the Mac.

The configuration in `~/.config/gamedesk/recording.json` binds
`recordings_directory` to `recordings_volume.mount_point` and the drive's
`recordings_volume.uuid`. Before capture, export, upload or verified deletion,
the recorder checks that the expected volume is mounted. A missing drive, or a
different volume using the same name, produces an error instead of creating a
replacement folder on the internal disk. Local capture also checks for storage
disconnection while recording and stops with `storage_unavailable`.

Keep the external drive connected throughout recording and upload. Existing
videos were copied with size and SHA-256 verification, upload/session paths were
updated, and internal originals were removed only after verification. Migration
receipts and metadata backups are kept under
`~/.config/gamedesk/storage-migration-*/`.

Mulai 22 November, profil lokal memakai `capture_queue_depth=5` dan
`capture_pacing=display`. Pada display yang refresh rate-nya diketahui tidak
melebihi target rekaman, capture mengikuti cadence display tanpa throttle
`1/fps` kedua. Display lebih cepat, campuran yang melampaui target, atau refresh
rate tidak diketahui memakai batas FPS biasa. Resolusi/target tetap 720p60.
Buffer lima frame menambah kapasitas dua surface dibanding tiga frame, sekitar
7 MiB untuk gambar BGRA 1280×720, di luar alokasi codec/WindowServer lain.

Statistik setiap frame hanya dihitung bila helper dijalankan dengan
`--diagnostics`. Format capture normal tetap BGRA;
format YUV `420v` belum layak dipakai pada jalur ini. Pemeriksaan keberadaan
jendela meminta informasi hanya untuk window ID yang direkam. `capture_fps`
sekarang diteruskan ke perekam; profil terpasang tetap 60.

Uji sintetis 22 November membandingkan mode lama, buffer lima saja, dan cadence
display pada binary yang sama. Buffer saja tidak memperbaiki cadence. Mode
display mencapai 60 FPS pada sampel pendek dan sekitar 58,95 FPS pada sampel
20 detik, dibanding 55–56 FPS sebelumnya. CPU helper tetap sekitar 3% dari satu
core dan RSS sekitar 37 MiB. Satu jeda sekitar 335 ms masih muncul pada uji lebih
panjang, sehingga ini belum menjamin tidak ada stutter pada gameplay nyata.
Memori/GPU sistem belum terisolasi dari aktivitas desktop. 74 tes Python dan
uji native untuk batas refresh rate lulus. [Hasil pengukuran](analysis/capture-cadence-improvement-20261122.json).

Parameter buffer 3–8 dan pacing `capped`/`display` diteruskan ke helper tanpa
build ulang. State sesi menyimpan pacing efektif, refresh rate sumber, dan
interval capture untuk membedakan fallback dari setting yang diminta.

Validasi 18 November: 47 tes regresi lulus. Dua capture sintetis 12 detik
menghasilkan MP4 H.264 1280×720 dengan track audio. Pengaturan baru menghasilkan
675 frame/12,13 detik; pengaturan lama pada binary yang sama 667 frame/12 detik.
Sumber uji sekitar 56 FPS, sehingga ini tidak membuktikan output/game konstan
60 FPS. CPU helper native sekitar 2,92% vs 3,01% dari satu core, RSS puncak
36,58 vs 36,55 MiB. Selisih ini belum membuktikan penghematan CPU/RAM total;
worker kontrol Python, GPU, dan alokasi video bersama belum tercakup penuh.
Rincian dan batas pengukuran: [laporan JSON](analysis/recording-performance-20261118.json).

RSS di atas berbeda dari kolom Memory di Activity Monitor. Pengukuran lanjutan
`top MEM` menemukan WindowServer tetap sekitar 1 GB saat semua capture mati:
1018 MiB sebelum jendela uji dibuka, 1050 MiB dengan jendela uji saja,
1032–1044 MiB selama capture, dan 1052 MiB setelah semua proses uji ditutup.
Angka WindowServer berubah mengikuti seluruh desktop; hasil ini tidak mengisolasi
alokasi khusus perekam atau membuktikan tidak ada cache yang tertahan. Jangan
menjumlahkan RSS helper dengan seluruh memori WindowServer sebagai biaya rekaman.
Snapshot lengkap: [memori sistem](analysis/recording-memory-footprint-20261118.json).

Perubahan ini mengurangi pekerjaan yang tidak diperlukan, tetapi capture,
konversi warna, encoding, dan penulisan file tetap memakai resource. Belum ada
jaminan bebas lag atau bukti bahwa batas optimasi telah tercapai. Pengujian
jendela sintetis tidak menggantikan perbandingan frame time eFootball dengan
rekaman mati dan menyala dalam kondisi pertandingan yang sama.

Build ulang binary yang ditandatangani ad-hoc mengubah signature. Bila macOS
tetap menolak capture setelah toggle izin dinyalakan ulang, reset hanya izin
aplikasi ini, jalankan permintaan izin, lalu setujui kembali di Settings:

```sh
tccutil reset ScreenCapture local.gamedesk.capture
python3 capture_app.py capture --request-permission
```

Jika status tetap `Denied`, hapus entri lama dengan tombol − dan tambahkan ulang
`~/Applications/GameDesk Capture.app` lewat + pada bagian Screen & System Audio
Recording, lalu aktifkan. Langkah tambah ulang inilah yang memulihkan akses pada
validasi tersebut; toggle saja tidak cukup.

## Riwayat rekaman eFootball ke Mac dan YouTube

**Status: capture dan stream ditangguhkan; kedua pilot online gagal performa.**
Pengguna melaporkan lag parah sekitar 40 FPS, lalu kembali 60 FPS setelah seluruh
capture dan stream dihentikan. `match_auto`, `pilot_one_match`, `auto_record`, dan
`calibration_armed` mati; guard menolak start normal. Profil yang sempat diterima
pada percobaan pendek tidak layak diaktifkan otomatis untuk match online.

Tes berikutnya menurunkan **layar dan client game** ke 1280×720@60 Hz,
sementara stream tetap 720p60. Uji 90 detik dinilai nyaman; setelah uji satu match
berikutnya selama 15 menit 55 detik, pengguna menyatakan masih terlalu lag.
Sampel HUD gameplay berkisar 37–54 FPS. Pemicu intro terlewat pada uji 720p,
sehingga perekam dimulai secara manual dari persiapan tim; Full Time berhasil
dikenali dan rekaman berhenti otomatis. Pemicu reguler tetap mati, dan guard
menolak enable agar stream yang gagal tidak menyala lagi. **Layar dan client game
sudah dikembalikan ke 1600×900@60 Hz** setelah tes. Perubahan selama tes bersifat
sementara tanpa update registry Windows. Helper `windows/display-trial.cs` hanya mengubah monitor Xiaomi
yang sudah diidentifikasi, menguji dukungan mode, dan mencatat ukuran client game
sebelum/sesudah. Hasil di `display-720p-trial.json` dan
`display-720p-capture-trial.json` dalam folder konfigurasi GameDesk.

### Alur sehari-hari

1. Gunakan shortcut GameDesk Lenovo, Deskflow, dan controller seperti biasa.
2. Saat eFootball siap, Mac menyiapkan stream Sunshine → Moonlight lewat Ethernet.
   Pengamat UI di Mac memeriksa frame grayscale 320×180 dua kali per detik tanpa
   menyimpan screenshot atau video idle.
3. Layar kedua klub dengan Collective Strength dan rank/rating memulai rekaman.
   Popup Matchmaking Successful/Proceed tidak memulai rekaman. Persiapan tim,
   formasi, gameplay, halftime, pause, dan replay masuk rekaman yang sama.
4. Full Time mengakhiri rekaman setelah tambahan enam detik. Kembali ke menu
   selama sedikitnya satu detik juga mengakhirinya; batas cadangan 45 menit.
   Ada beberapa detik startup capture setelah intro dikenali.
5. Mac menyiapkan video dan mengupload ke **@sirfalski** sebagai **Unlisted**.
   Rekaman asli dan hasil ekspor dihapus hanya setelah channel, privasi, dan
   pemrosesan YouTube berhasil diverifikasi. Upload gagal tetap menyimpan file.

Tidak perlu binding Vial atau shortcut Windows baru. Laptop Lenovo dapat tetap
tertutup dengan monitor eksternal. Stream terus berjalan ketika game terbuka agar
intro singkat tidak terlewat; idle tidak membuat file video, tetapi encoder,
Ethernet, dan decoder masih bekerja. Tutup game atau nonaktifkan pemicu untuk
menghentikan stream. Mac harus menyala dan login.

### Profil percobaan terakhir (tidak aktif)

| Bagian | Pengaturan |
| --- | --- |
| Layar/game Lenovo | 1600×900, 60 Hz; pengaturan game tidak diubah oleh capture |
| Capture Lenovo | Sunshine portable v2025.122.141614, Desktop Duplication, Intel Quick Sync veryfast |
| Prioritas Sunshine | CPU Normal dan GPU Normal, hanya proses milik GameDesk |
| Stream Ethernet | H.264 1280×720, target 60 FPS, 12 Mbps |
| Klien Mac | Moonlight 6.2.0, decode hardware, windowed, input remote dimatikan |
| Rekaman Mac | ScreenCaptureKit, jendela Moonlight saja beserta audio, tanpa mikrofon |
| Ekspor YouTube | 1920×1080 60 FPS, Lanczos, VideoToolbox H.264 High 12 Mbps, AAC asli |

### Arah lanjutan: capture eksternal ke Mac

Rekomendasi setelah kedua pilot gagal adalah input HDMI melalui capture card
yang USB-nya terhubung ke Mac. Lenovo mengeluarkan sinyal layar ke HDMI IN;
HDMI OUT/passthrough meneruskannya ke monitor. Capture, encoding rekaman,
pengamatan UI, dan upload kemudian berjalan di Mac tanpa Sunshine/OBS capture
di Lenovo. Ini masih usulan; belum ada perangkat capture video terdeteksi pada Mac.

Pilih berdasarkan **capture 60 FPS** dan dukungan macOS/Apple Silicon, HDMI
passthrough, serta penerimaan input 1600×900@60 yang dipakai game. Jangan
menganggap semua kartu 1080p60 menerima 900p: tabel resmi
[Elgato Neo](https://help.elgato.com/hc/en-us/articles/26438781217933-Elgato-Game-Capture-Neo-Supported-passthrough-and-capture-resolution)
tidak mencantumkan 900p. Manual
[koneksi HDMI/USB](https://www.elgato.com/us/en/s/user-manual/game-capture-neo)
menunjukkan skema passthrough ke monitor dan USB ke Mac, bukan konfirmasi
kompatibilitas Neo dengan mode 900p pemasangan ini. Model belum dipilih.

Kabel sekarang Lenovo USB-C → DisplayPort dan Mac HDMI2. Dengan capture HDMI,
jalur Lenovo perlu memakai HDMI (langsung atau adapter USB-C → HDMI) lalu
passthrough ke HDMI1 monitor; shortcut GameDesk Lenovo perlu disesuaikan dari
input DP (16) ke HDMI1 (17). Jangan mengubah shortcut sebelum kabel dipindahkan.
Mac tetap HDMI2 (18). Integrasi sumber capture card, pemicu intro, dan uji nyata
masih harus dilakukan setelah perangkat tersedia; bukan sistem yang sudah aktif.

Contoh kualitas yang diterima pengguna: <https://youtu.be/ocpMxMMdLBM>.
File upload dan perantaranya sudah dihapus setelah verifikasi YouTube.
Detail sumber tetap 720p; pembesaran bukan detail asli 1080p. Normalisasi 60 FPS
mengulang frame bila diperlukan dan tidak mengembalikan frame sumber yang hilang.
Pada percobaan pendek stream diterima sekitar 58,59 FPS dan dinilai nyaman.
Hasil tersebut tidak bertahan saat uji online penuh; profil ini dinyatakan gagal
berdasarkan pengalaman pengguna, bukan hanya angka FPS stream.

Sunshine tidak memasang driver audio/virtual gamepad, mengubah resolusi otomatis,
atau menangani keyboard/mouse/controller; Deskflow tetap menangani input.
Sunshine adalah capture layar Lenovo: aplikasi lain yang ditampilkan di depannya
ketika rekaman sedang berjalan juga dapat masuk video.

### Kendali dan pemulihan

```sh
gamedesk record match status          # Status deteksi dan match terakhir
gamedesk record match enable --pilot  # Uji satu match lalu nonaktif otomatis
gamedesk record match enable          # Aktifkan pemicu reguler
gamedesk record match disable         # Hentikan pengamat dan stream
gamedesk record status                # Rekaman dan antrean upload
gamedesk record open                  # Video terverifikasi terbaru di Mac
gamedesk record stop                  # Hentikan match sekarang, antrekan upload
gamedesk record start                 # Rekam manual saat game berjalan
gamedesk record start --test --seconds 10  # Tes lokal, tidak diupload
gamedesk record sunshine status       # Status viewer dan profil
gamedesk record sunshine stop         # Hentikan stream saat pemicu mati
```

Sesudah stop manual, pemulihan tidak memulai ulang match yang sama. Intro match
berikutnya tetap dapat memulai rekaman. `record open` mengecualikan upload tes
internal dari hasil terbaru; perintah ini membuka browser di Mac.

LaunchAgent `local.gamedesk.recording` berjalan setelah login Mac dan dimulai
ulang jika prosesnya berhenti. Agent Windows versi **7** mengirim kehadiran game,
PID, dan status foreground melalui broker yang sudah ada. Pengamatan UI tidak
lagi menjalankan screenshot/PowerShell berulang di Lenovo.

Task Windows `GameDesk-Sunshine` berjalan sesuai kebutuhan, tanpa trigger login
atau service Sunshine. Host berhenti saat game ditutup atau heartbeat Mac hilang
lebih dari 90 detik. Viewer terputus disiapkan ulang. Aturan firewall khusus
Sunshine hanya mengizinkan IP LAN Mac dan dibersihkan saat host berhenti normal.
Jaringan stream memakai LAN; SSH mengatur lifecycle, dan GameDesk monitor tetap
menggunakan endpoint Tailscale yang ada. Sesuaikan `lan_ip` dan pengaturan host
jika alamat DHCP berubah.

Saat worker rekaman berhenti mendadak, aplikasi native mencoba menutup MP4 dan
layanan memeriksa hasilnya. Rekaman valid diteruskan ke antrean; match yang masih
berjalan dapat dilanjutkan dalam file terpisah bertanda `(lanjutan)`. Listrik mati
mendadak dapat meninggalkan MP4 yang belum selesai dan tidak terbaca; file itu
ditahan untuk pemeriksaan, tanpa penghapusan atau upload otomatis. Upload
resumable dan ekspor yang terputus dicoba lagi setelah layanan kembali.

Izin **GameDesk Capture** harus aktif pada System Settings → Privacy & Security
→ Screen & System Audio Recording. Aplikasi ada di `~/Applications/GameDesk Capture.app`
dan diluncurkan lewat LaunchServices agar izin juga berlaku dari background.
Setup melewati build ulang apabila sumber dan bundle masih sama supaya identitas
aplikasi serta izin tidak berubah. Layanan mengecek izin dari konteks background
sebelum menjalankan detektor.

Konfigurasi ada di `~/.config/gamedesk/recording.json`; `backend=sunshine`,
`recording_mode=per_match`, `match_auto` mengontrol pemicu baru. `auto_record`
(perekam seluruh sesi lama) dan `calibration_armed` tetap mati. Profil terpilih
ada di `sunshine-profile.json` dalam folder yang sama.

Komponen host ada di `%LOCALAPPDATA%\GameDesk\sunshine-trial\Sunshine` dan klien
Mac di `~/Library/Application Support/GameDesk/tools/Moonlight.app`. Nama folder
trial dipertahankan karena sertifikat pairing dan konfigurasi menggunakan path itu.
`gamedesk record sunshine setup` memperbarui helper host dan aplikasi capture dari
pemasangan Sunshine/Moonlight yang sudah dipairing, lalu menonaktifkan pemicu
hingga validasi. `record setup` adalah pemasang jalur capture lama; jangan gunakan
untuk memperbarui backend Sunshine.

Rekaman sementara: `~/Movies/GameDesk`. Log: `~/Library/Logs/gamedesk/recording`.
Riwayat upload: `~/.config/gamedesk/uploads`. SHA256, ukuran, dan lokasi file
diperiksa sebelum penghapusan. Cadangan ruang disk dijaga untuk hasil ekspor;
ruang tidak cukup menahan upload atau mengakhiri capture tanpa menghapus sumber.
Service dapat dihentikan dengan `launchctl bootout gui/$(id -u)/local.gamedesk.recording`.

### Kalibrasi dan verifikasi

Pola UI memakai label/tata letak, bukan nama klub, angka kekuatan, atau ranking
tertentu. Perubahan besar UI, bahasa, atau aspect ratio game memerlukan kalibrasi
ulang. Data asli berada di `~/Library/Application Support/GameDesk/calibration`.

```sh
gamedesk record calibrate setup
gamedesk record calibrate arm
gamedesk record calibrate status
gamedesk record calibrate stop
gamedesk record calibrate open
```

Kalibrasi terpisah dari pengamat sehari-hari: JPEG 1280 piksel sekali per detik dan
metadata UDP per proses dari ETW, tanpa payload atau upload otomatis. Batas default
30 menit, maksimum 40 menit atau sekitar 200 MiB. Jangan mengaktifkannya bersamaan
dengan pemicu match; arm kalibrasi menggantikan pemicu otomatis.

Verifikasi integrasi: 59 unit test mencakup pemicu intro/akhir, resume watcher,
pilot satu match, upload resumable, channel/privasi, penghapusan yang diverifikasi,
pemulihan ekspor, dan tidak membangun ulang aplikasi yang sama. Replay 836 frame
kalibrasi setelah simulasi kompresi stream 720p menghasilkan satu start intro dan
satu stop full time tanpa stop halftime. Tes live aplikasi background merekam
343 frame dalam 6,05 detik; tes mematikan worker menghasilkan MP4 tertutup yang
berhasil dipulihkan. Lease host kedaluwarsa dan koneksi ulang juga telah diuji.
Pilot online berhasil mulai dari intro kedua klub; frame pertama rekaman
memuat Collective Strength dan rank/rating. Pilot dihentikan setelah 271,71 detik
karena lag, sehingga stop Full Time belum diuji pada jalur live. Frame terakhir
menampilkan HUD 30 FPS; pengguna melaporkan sekitar 40 FPS dan mengonfirmasi
60 FPS setelah stop. Statistik Moonlight: 0% network drop, 0,01% jitter drop,
latency 1 ms, decode 1,98 ms. Data ini menunjukkan beban jalur capture/stream,
tetapi belum mengisolasi bottleneck CPU/GPU/memori. Laporan tersimpan sebagai
`sunshine-pilot-validation.json`, `sunshine-detector-replay.json`,
`sunshine-background-check.json`, dan `sunshine-recovery-validation.json`.

### Login YouTube dari iPhone

`record youtube-link` membuka server setup sementara pada IP Tailscale Mac,
port `48733`, dengan URL acak yang berlaku satu jam. Aktifkan Tailscale iPhone
untuk membuka link tersebut. Server tidak mendengarkan di internet publik.

Untuk pemasangan pertama, Google membutuhkan OAuth client milik aplikasi:

1. Aktifkan YouTube Data API pada project Google Cloud. Project pemasangan ini
   adalah `shariski-playground`.
2. Di Google Auth Platform, buat client **TVs and Limited Input devices** bernama
   GameDesk. Bila aplikasi masih Testing, tambahkan akun YouTube sebagai test user.
3. Download JSON client di iPhone dan pilih file itu pada halaman setup GameDesk.
4. Halaman menampilkan link Google dan user code. Otorisasi langsung di Google,
   pilih channel **@sirfalski**, lalu kembali ke halaman GameDesk untuk melihat
   status upload dan link hasilnya.

Device flow Google memerlukan scope `youtube` untuk upload; scope `youtube.upload`
tidak tersedia pada flow ini. GameDesk menggunakannya untuk upload, pengecekan
channel, dan verifikasi video. Token disimpan dengan permission `600` di Mac;
halaman setup tidak menerima password Google atau menampilkan token akses.

Refresh token aplikasi Google berstatus Testing dapat kedaluwarsa setelah tujuh
hari. Gunakan publishing status In production untuk penggunaan pribadi berkelanjutan
bila sesuai konfigurasi aplikasi, atau ulangi `record youtube-link` jika akses habis.
File client yang sudah dipasang dapat dipakai lagi tanpa diunduh ulang.

`gamedesk record youtube-auth` memilih alur dari JSON client: client TV/limited
input tanpa `redirect_uris` memakai device code, sedangkan Desktop client memakai
callback localhost dan PKCE. Kode ditampilkan di Terminal dan halaman Google dibuka.
`--device` tetap tersedia untuk menampilkan kode tanpa membuka browser. Mengirim
client TV ke alur localhost dapat menghasilkan `Error 400: invalid_request`.
Nama aplikasi pada halaman Google mengikuti branding OAuth project (misalnya
Rain Radar), sehingga dapat berbeda dari nama CLI GameDesk. Setelah login,
GameDesk memverifikasi channel `@sirfalski`; jalankan `gamedesk record upload`
untuk mencoba ulang antrean secara manual bila perlu. Login juga memulai ulang
uploader untuk job yang ditandai `auto_upload`, tanpa mengunggah semua rekaman lama.

Untuk rekaman lebih dari 15 menit, channel juga harus mengaktifkan upload panjang
melalui [verifikasi nomor](https://www.youtube.com/verify). Ini terpisah dari OAuth.
`longUploadsStatus=eligible` berarti fitur belum diaktifkan; `allowed` mengizinkan
video panjang. Uploader memeriksa status owner channel sebelum mengirim video
lebih dari 900 detik, lalu menahan antrean dalam `waiting_channel_verification`
dan mengecek lagi setiap 60 detik. File lokal tetap dipertahankan.

Uji online 720p menghasilkan rekaman 954,595 detik. Upload awal diterima, tetapi
video tidak tersedia melalui API owner dan channel masih `eligible`. Antrean
sudah disiapkan untuk upload ulang setelah verifikasi, sesuai
[panduan YouTube](https://support.google.com/youtube/answer/71673?hl=en), tanpa
menghapus rekaman. Jangan menandainya berhasil atau menghapus file sampai
verifikasi video pada percobaan baru selesai.

Upload yang gagal atau terputus tidak menghapus rekaman. Sesi resumable disimpan
dan dicoba lagi. Video yang masih diproses, salah channel, atau tidak Unlisted
juga tidak mengizinkan penghapusan lokal. Sebelum penghapusan, ukuran dan SHA256
file dicocokkan agar file yang berubah tidak ikut dihapus.

### Riwayat pengujian performa

UTVideo mentah, FFmpeg NVENC desktop, dan FFmpeg QSV desktop menurunkan FPS game
menjadi sekitar 30, 41, dan 46 pada uji masing-masing. OBS Game Capture/NVENC
menggunakan shared texture dan HUD tetap 60 FPS, tetapi pengguna merasakan
patah-patah; keempat jalur ini dihentikan. OBS portable tidak ada di Startup.

Pada Sunshine, Windows Graphics Capture dan CPU BelowNormal terasa lebih buruk.
Desktop Duplication dengan prioritas CPU/GPU Normal dipilih setelah mencoba
900p, 720p, 648p, dan 540p. Contoh lama 540p: <https://youtu.be/Hx6He1dfaGo>;
648p: <https://youtu.be/tmgMgX12PQI>. File lokal kedua contoh sudah dihapus setelah
verifikasi. Angka FPS stream tidak boleh dianggap sebagai FPS game.

Audit pengujian OBS menemukan skrip awal memakai `New-Item -Force` pada registry
`HKCU\Software\Microsoft\DirectX\UserGpuPreferences`. Pada PowerShell 5.1 di
Lenovo, perintah itu menghapus nilai yang sudah ada jika key sebelumnya ada;
hal ini diverifikasi memakai key uji terpisah. Tidak ada snapshot sebelum setup,
sehingga entri lama aplikasi lain tidak dapat dipastikan atau dipulihkan otomatis.
Skrip sudah diganti ke API `RegistryKey.CreateSubKey` dan `SetValue` yang hanya
mengubah preferensi OBS. Setelah percobaan dihentikan, preferensi OBS dihapus dan
eFootball secara eksplisit disetel kembali ke NVIDIA/high performance untuk
pembukaan berikutnya. Driver dan resolusi tidak diubah oleh perbaikan ini.

## Standalone network monitor

[eFootball Net](efootball_net/README.md) is an independent macOS network utility.
Open `~/Applications/eFootball Net.app` to observe game connections, probe RTT,
packet arrival gaps, and local session history. It does not require the GameDesk
service or recording pipeline, and it does not change routing. The interface,
CLI, and exported labels are in English.
