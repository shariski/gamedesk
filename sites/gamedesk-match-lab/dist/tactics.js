"use strict";

window.matchLabTactics = {
  positions: {
    GK: ["Goalkeeper", "Kiper"],
    LB: ["Left Back", "Bek kiri"],
    CB: ["Centre Back", "Bek tengah"],
    RB: ["Right Back", "Bek kanan"],
    DMF: ["Defensive Midfielder", "Gelandang bertahan"],
    CMF: ["Central Midfielder", "Gelandang tengah"],
    LMF: ["Left Midfielder", "Gelandang kiri"],
    AMF: ["Attacking Midfielder", "Gelandang serang"],
    RMF: ["Right Midfielder", "Gelandang kanan"],
    LWF: ["Left Wing Forward", "Penyerang sayap kiri"],
    SS: ["Second Striker", "Penyerang pendamping"],
    RWF: ["Right Wing Forward", "Penyerang sayap kanan"],
    CF: ["Centre Forward", "Penyerang tengah"]
  },
  lineup: [
    { id: "forlan", name: "Forlán", attack: ["CF", 50, 12, "Pertahankan ancaman di antara dua CB dan siapkan pantulan satu sentuhan ketika jalur ke sayap ditutup."], defend: ["CF", 50, 27, "Tinggal di depan sebagai outlet. Arahkan pres pertama agar umpan lawan keluar dari tengah."] },
    { id: "wirtz", name: "Wirtz", attack: ["LWF", 16, 28, "Mulai lebar di kiri dan bawa bola ke kaki kanan untuk cut inside. Jika bek menutup jalan ke dalam, temukan Marcelo atau Rabiot sebagai pantulan."], defend: ["LMF", 16, 45, "Turun untuk membantu Marcelo. Saat bola di kanan, rapatkan sisi dalam sambil tetap bisa menjangkau fullback lawan."] },
    { id: "saka", name: "Saka", attack: ["RWF", 84, 28, "Terima lebar. Kalau bek sudah dekat, pakai Gullit di dalam atau Hakimi di belakang untuk memantulkan bola."], defend: ["RMF", 84, 45, "Turun di kanan saat Formasi Fleksi berlaku. Tutup jalur luar dan siapkan posisi menerima setelah tim merebut bola."] },
    { id: "gullit", name: "Gullit", attack: ["AMF", 60, 39, "Berdiri di jalur dalam sebagai opsi pendek. Atur kedalaman berbeda dari Forlán agar satu bek sulit menutup keduanya."], defend: ["AMF", 50, 39, "Jaga akses umpan awal ke pivot lawan. Saat kotak tengah padat, turun cukup dekat untuk membantu Rice dan Rabiot."] },
    { id: "rabiot", name: "Rabiot", attack: ["CMF", 37, 55, "Sambungkan bek dan AMF. Terima dalam posisi bisa mengalihkan bola ke salah satu sisi."], defend: ["CMF", 36, 59, "Ambil gelandang atau bola kedua di sisi bola ketika Rice menjaga jalur di depan CB."] },
    { id: "rice", name: "Rice", attack: ["DMF", 61, 60, "Beri umpan balik yang aman dan jaga tengah jika Hakimi atau Rabiot naik."], defend: ["DMF", 62, 62, "Jaga jalur umpan ke AMF atau striker yang turun. Usahakan kedua CB tetap bisa mengikuti pelari di belakangnya."] },
    { id: "marcelo", name: "Marcelo", attack: ["LB", 12, 73, "Dukung Wirtz dari bawah atau masuk melalui jalur yang ia kosongkan. Saat ikut maju, pastikan Rice dan Hakimi menjaga ruang setelah bola lepas."], defend: ["LB", 12, 76, "Tutup sisi kiri. Biarkan Wirtz membantu menerima pelari luar sebelum keluar terlalu jauh."] },
    { id: "campbell", name: "Campbell", attack: ["CB", 38, 77, "Tetap tersedia sebagai arah balik jika pivot tertutup."], defend: ["CB", 38, 77, "Jaga kedalaman kiri. Saat Rice menahan penerima di depan, ikuti lari striker yang masuk ke kanal belakang."] },
    { id: "huijsen", name: "Huijsen", attack: ["CB", 64, 77, "Jadi titik perpindahan sisi dalam build-up. Tetap di belakang bola bersama Campbell."], defend: ["CB", 64, 77, "Jaga jarak dengan Campbell. Ambil runner yang menyerang ruang kanan saat Hakimi menghadapi winger."] },
    { id: "hakimi", name: "Hakimi", attack: ["RB", 85, 69, "Sediakan umpan balik di bawah Saka. Susul dari luar hanya jika Rice dan bek sisi jauh sudah menjaga transisi."], defend: ["RB", 85, 76, "Hadapi ancaman kanan secara bertahap. Pastikan CB kanan masih menjaga lari ke dalam sebelum keluar menekan."] },
    { id: "vandersar", name: "Van der Sar", attack: ["GK", 50, 91, "Restart lewat CB atau fullback yang punya ruang. Pilih umpan langsung jika penerima punya dukungan untuk bola kedua."], defend: ["GK", 50, 91, "Siapkan posisi untuk menghadapi umpan di belakang garis dan amankan bola sebelum memilih outlet."] }
  ],
  plans: {
    left: {
      label: "Pola utama · kiri",
      caseId: "4ccfbf4f",
      patternLink: "pola.html#serangan-kiri",
      attack: {
        title: "Mulai dari kiri, beri Saka penghubung di kanan",
        style: "Wenger Quick Counter 89 · Wirtz lebar, Marcelo menyusul di dalam, Gullit dekat Saka",
        route: [["LWF", "Wirtz lebar"], ["LB", "Marcelo menusuk"], ["CMF", "Rabiot sebagai pantulan"], ["AMF", "Gullit di kanan dalam"], ["RWF", "Saka di lebar kanan"]],
        focus: ["wirtz", "marcelo", "gullit"], support: ["rabiot", "saka", "rice", "hakimi"],
        layout: { wirtz: [16, 28], marcelo: [13, 53], rabiot: [34, 57], gullit: [64, 40], rice: [59, 61], hakimi: [85, 75] },
        tip: "Wirtz dan Marcelo bertukar jalur di kiri. Di kanan, Gullit siap menerima diagonal dari Saka atau lebih dulu dari Rice.",
        roles: {
          wirtz: "Kalau bek pertama sendirian dan jalur dalam terbuka, pakai Special Double Touch untuk menciptakan sudut tembak kaki kanan. Jika bek kedua sudah datang, pantulkan lebih cepat.",
          marcelo: "Mulai dari LB di bawah Wirtz. Ketika Wirtz menahan lebar, baca lari alami Full-back Finisher di sebelah dalamnya. Beri umpan saat Marcelo bisa masuk ke celah antara fullback dan CB. Saat Wirtz membawa bola ke dalam, Marcelo bisa memberi jalur luar bila tersedia.",
          rabiot: "Ambil jalur dalam kiri sedikit di belakang bola saat Marcelo menusuk. Dari sana kamu bisa menerima pantulan, memutar ke Rice, atau menunda counter di belakang Marcelo.",
          gullit: "Mulai di kanan dalam, diagonal dan sedikit di belakang Saka. Tawarkan diri ke Rice jika Saka sudah ditempel. Jika Saka menerima lalu menarik bek keluar, cari ruang di sebelah dalam bek itu. Dari sana Gullit bisa menerima pendek atau berlari ke kotak.",
          saka: "Jaga lebar di kanan. Saat bek keluar setelah kamu menerima, segera cari Gullit di dalam. Jika Gullit sudah berlari ke kotak dan jalur umpannya tertutup, pantulkan ke Hakimi.",
          hakimi: "Jaga transisi saat Marcelo melewati garis bola. Di kanan, tetap di bawah Saka sebagai pilihan umpan balik saat Gullit menyusul ke kotak."
        },
        steps: [
          ["Buka jalur kiri untuk Wirtz dan Marcelo", "Wirtz mulai lebar. Saat ia menarik fullback, Marcelo bisa menusuk dari LB lewat dalam seperti saat mencetak gol melawan Lampard. Kalau Wirtz sendiri punya ruang untuk cut inside, ia bisa mencari Controlled Shot atau umpan tarik."],
          ["Sisakan pantulan dan penjaga tengah", "Rabiot bergeser ke kiri sedikit di belakang bola saat Marcelo naik. Jika bek kedua datang, putar lewat Rabiot dan Rice. Rice menjaga depan kedua CB."],
          ["Pilih umpan kanan dari posisi penjaga", "Jika Saka sudah ditempel sebelum menerima, oper dari Rice ke Gullit dulu. Jika Saka menerima dan menarik bek keluar, alirkan dari Saka ke Gullit. Forlán tetap mengikat CB. Jika Gullit sudah berlari ke kotak, Hakimi siap menjadi pantulan di bawah Saka."]
        ]
      },
      defend: {
        title: "Lindungi sisi yang ditinggal Marcelo",
        style: "Formasi Fleksi · 4-2-3-1 bertahan dengan Rice di depan CB",
        route: [["CMF", "Rabiot dekat kehilangan bola"], ["DMF", "Rice saring dalam"], ["CB kiri", "Jaga belakang Marcelo"]],
        focus: ["rice", "campbell"], support: ["wirtz", "rabiot", "hakimi"],
        layout: { rabiot: [33, 57], rice: [56, 61] },
        tip: "Saat Marcelo masih di depan, Rabiot membantu menunda di kiri dan Rice menahan umpan cepat ke tengah.",
        roles: {
          rabiot: "Dekati penerima pertama ketika kehilangan bola di kiri. Tunda serangan jika Marcelo masih di depan dan Rice sedang menjaga jalur dalam.",
          campbell: "Jaga ruang di belakang Marcelo. Keluar ke pembawa bola jika Huijsen dan Rice sudah mengisi jalur berikutnya."
        },
        steps: [
          ["Bentuk pelindung sebelum kehilangan bola", "Ketika Marcelo naik, siapkan dua CB, Hakimi di sisi jauh, dan Rice di depan mereka."],
          ["Jaga dalam dulu", "Jika Wirtz kehilangan bola saat masuk ke tengah, gunakan Rabiot untuk menunda dan Rice untuk menyaring umpan ke AMF atau CF."],
          ["Siapkan penerima setelah rebut", "Wirtz bisa menerima kembali di kiri bila ada ruang. Jika lawan masih mengunci sisi itu, alihkan ke Saka sebelum mereka bertahan rapat."]
        ]
      }
    },
    diamond: {
      label: "4-3-1-2 LBC",
      caseId: "7fb40d24",
      attack: {
        title: "Geser diamond, lalu pindah ke sayap jauh",
        style: "Quick Counter 89 · Possession 90 saat blok sudah turun",
        route: [["LWF", "Wirtz"], ["CMF", "Rabiot"], ["DMF", "Rice"], ["RWF", "Saka"]],
        focus: ["saka", "rice"], support: ["wirtz", "rabiot"],
        layout: { gullit: [54, 39], rice: [57, 59] },
        tip: "Wirtz menarik perhatian di kiri. Rice menerima menghadap ke kanan dan mencari Saka yang tetap lebar.",
        roles: { rice: "Terima dengan badan terbuka. Begitu CMF sisi lawan condong ke Wirtz, alihkan sebelum fullback jauh keluar ke Saka." },
        steps: [
          ["Tarik gelandang sisi", "Awali di kiri dengan Wirtz dan Rabiot. Pertahankan Saka di lebar kanan selama blok lawan bergeser."],
          ["Pindah satu jalur lebih awal", "Kembalikan ke Rice atau CB yang menghadap lapangan. Oper ke Saka ketika bek terdekat masih berada di dalam."],
          ["Masuk setelah bek bergerak", "Saat Saka menarik fullback, cari Gullit atau Forlán di ruang depan bek. Teruskan lebar jika opsi di dalam masih tertutup."]
        ]
      },
      defend: {
        title: "Tutup AMF, jaga lari dua CF",
        style: "Formasi Fleksi · 4-2-3-1 sebagai bentuk bertahan",
        route: [["DMF", "Tutup AMF"], ["CMF", "Ambil bola kedua"], ["CB + CB", "Ikuti dua CF"]],
        focus: ["rice", "campbell", "huijsen"], support: ["rabiot"],
        layout: { rice: [55, 61], rabiot: [36, 58] },
        tip: "Rice menyaring jalur ke AMF. Campbell dan Huijsen membagi pelari di belakangnya.",
        steps: [
          ["Pilih Rice saat bola lepas", "Ambil posisi di antara bola dan AMF yang menghubungkan serangan. Arahkan lawan menuju jalur luar jika dia belum mengirim umpan."],
          ["Pertahankan pasangan CB", "Jika salah satu striker turun, biarkan pivot mendekatinya selama CB yang lain masih berhadapan dengan runner."],
          ["Beri ruang untuk bola kedua", "Rabiot berada sedikit di sisi bola. Saka dan Wirtz turun bila fullback lawan ikut naik."]
        ]
      }
    },
    box: {
      label: "4-2-2-2 LBC",
      caseId: "8ef4507d",
      attack: {
        title: "Beri Saka dua jalur umpan pendek",
        style: "Quick Counter 89 · Possession 90 saat lawan sudah menetap",
        route: [["RWF", "Saka"], ["AMF", "Gullit di dalam"], ["RB", "Hakimi di bawah"]],
        focus: ["saka", "gullit"], support: ["hakimi", "rice"],
        layout: { gullit: [68, 42], hakimi: [86, 58], rice: [57, 61] },
        tip: "Saka menjaga lebar. Gullit masuk ke jalur dalam kanan. Hakimi siap menerima umpan kembali.",
        roles: { gullit: "Ambil ruang antara gelandang sisi dan pivot lawan, sedikit di bawah Saka. Prioritasnya memberi Saka umpan pendek sebelum bek kedua tiba." },
        steps: [
          ["Baca posisi dua AMF", "Mourinho menaruh dua AMF di dalam. Manado memasang Best sebagai RMF. Periksa dari mana lawan bisa keluar saat mereka merebut bola."],
          ["Bangun segitiga kanan", "Tempatkan Gullit sedikit ke kanan. Kalau umpan ke Gullit ditutup, pakai Hakimi untuk memutar bola lewat Rice."],
          ["Naikkan satu fullback", "Saat Hakimi melewati Saka, Marcelo tetap di belakang dan Rice menjaga sentral. Tahan overlap jika Rice ikut maju."]
        ]
      },
      defend: {
        title: "Saring dua jalur ke penyerang",
        style: "Formasi Fleksi · gelandang sisi sejajar dengan blok tengah",
        route: [["LMF/RMF", "Ikuti sisi"], ["CMF + DMF", "Saring dalam"], ["CB + CB", "Jaga dua depan"]],
        focus: ["rabiot", "rice"], support: ["wirtz", "saka"],
        layout: { rabiot: [33, 58], rice: [62, 59], gullit: [52, 39] },
        tip: "Rabiot dan Rice menjaga jalur dalam pada sisi berbeda. Wirtz dan Saka siap membantu fullback.",
        steps: [
          ["Geser pivot terdekat", "Kalau AMF menerima di kanan, dekatkan Rice. Rabiot tetap berada di jalur balik ke tengah."],
          ["Tahan lari striker kedua", "Jaga kedalaman CB saat satu penyerang turun. Tekan penerima yang membelakangi gawang dari depan atau samping."],
          ["Hormati ancaman sayap", "Jika lawan memang memakai RMF atau LMF, turunkan winger di sisi itu untuk menghindari situasi dua lawan satu terhadap fullback."]
        ]
      }
    },
    overload: {
      label: "Overload",
      caseId: "ac6dbca7",
      patternLink: "pola.html#duel-arteta",
      attack: {
        title: "Lewati penjagaan dengan pemain ketiga",
        style: "Quick Counter 89 · pendekkan jarak umpan pertama",
        route: [["LWF/LB", "Tarik Timber"], ["CMF/DMF", "Pantulkan"], ["RWF/RB", "Tarik penjaga luar"], ["AMF/CF", "Isi kanal dalam"]],
        focus: ["gullit", "rabiot"], support: ["wirtz", "marcelo", "saka", "hakimi"],
        layout: { forlan: [48, 15], gullit: [62, 42], hakimi: [83, 61], saka: [89, 28], rabiot: [38, 52], marcelo: [18, 61] },
        tip: "Lawan menjaga jalur potong dari kedua sisi. Pakai Wirtz atau Saka untuk menarik bek, lalu cari CMF atau AMF di belakang arah tekan.",
        roles: {
          saka: "Kalau Gabriel mengikuti sebelum bola datang, tahan lebar untuk menariknya. Begitu ia keluar, cari Gullit di jalur dalam atau Hakimi di bawah bola.",
          hakimi: "Berada di bawah Saka sebagai opsi pantul. Susul dari luar saat Gabriel tertarik ke dalam dan Rice sudah menjaga ruang counter.",
          wirtz: "Kalau Timber tetap menghadap dan menjaga jarak, alirkan lebih cepat ke Rabiot atau Marcelo. Cari umpan balik setelah penjaga mengubah arah."
        },
        steps: [
          ["Baca lapis kedua", "Jika Timber menjaga dalam dan Cubarsí sudah dekat, pantulkan ke Rabiot sebelum Wirtz atau Marcelo masuk kotak."],
          ["Cari ruang saat Gabriel melebar", "Jika Saka menarik Calafiori atau Gabriel ke luar, Gullit mengisi kanal dalam. Hakimi tetap memberi sudut umpan balik."],
          ["Alihkan sebelum bantuan datang", "Saat dua bek bergeser ke sisi bola, kembali ke Rice atau CB yang menghadap sisi jauh."]
        ]
      },
      defend: {
        title: "Bagi siapa menekan dan siapa melindungi",
        style: "Formasi Fleksi · pertahankan isi sisi jauh",
        route: [["RMF", "Tekan di sisi"], ["DMF", "Tutup umpan dalam"], ["LB/LMF", "Jaga sisi jauh"]],
        focus: ["saka", "rice"], support: ["marcelo", "wirtz"],
        layout: { saka: [84, 48], rice: [63, 59], wirtz: [20, 44] },
        tip: "Pemain terdekat dekati bola. Rice jaga akses ke tengah dan pemain sisi jauh tetap memberi lebar.",
        steps: [
          ["Pilih satu penekan", "Saat Overload mengumpulkan pemain di satu sisi, dekati pembawa bola dengan pemain terdekat dan lindungi jalur balik dari dalam."],
          ["Isi tengah saat bek keluar", "Jika Hakimi menghadapi winger, Huijsen menjaga runner dalam dan Rice menutup umpan pendek ke pemain yang menyusul."],
          ["Siapkan jalan keluar", "Sisi jauh bisa menjadi penerima umpan pertama setelah tim merebut bola. Wirtz atau Saka menyesuaikan posisi dengan sisi bola."]
        ]
      }
    },
    five: {
      label: "Blok lima bek",
      caseId: "bce50618",
      attack: {
        title: "Tarik bek sisi keluar sebelum masuk ke kotak",
        style: "Possession 90 jika lawan bertahan rendah · Quick Counter 89 untuk transisi terbuka",
        route: [["LWF/RWF", "Tarik bek sisi"], ["AMF", "Ruang depan kotak"], ["CF", "Serang kotak"]],
        focus: ["saka", "wirtz"], support: ["gullit", "forlan"],
        layout: { saka: [86, 31], wirtz: [14, 31], gullit: [58, 43], hakimi: [86, 64] },
        tip: "Dua winger tetap lebar. Forlán mengikat CB, Gullit beri opsi umpan tarik di depan kotak.",
        steps: [
          ["Pastikan fase bertahannya", "Como berubah dari 3-2-3-2 ke 5-2-1-2 tanpa bola. Baca dua bentuk sebelum memilih jalur serangan."],
          ["Gunakan winger dan umpan balik", "Saka bisa membuka sudut dengan umpan pendek ke Hakimi, seperti di 02:22. Ulangi ke sisi seberang jika lima bek masih sejajar."],
          ["Cari dua kedalaman di tengah", "Forlán serang garis terakhir saat Gullit tersedia di depan kotak untuk umpan tarik. Sisakan Rice di belakang serangan."]
        ]
      },
      defend: {
        title: "Amankan bola pertama setelah serangan gagal",
        style: "Formasi Fleksi · pivot tetap di depan garis belakang",
        route: [["DMF", "Potong umpan pertama"], ["CB", "Jaga ruang belakang"], ["CMF", "Amankan pantulan"]],
        focus: ["rice", "huijsen"], support: ["rabiot", "campbell"],
        layout: { rice: [58, 62], gullit: [52, 39] },
        tip: "Bentuk lima bek bisa berubah menjadi tiga saat lawan menyerang. Rice dan dua CB menjaga jalur keluar mereka.",
        steps: [
          ["Antisipasi outlet ketika serangan berjalan", "Jaga Rice di belakang bola. Kenali dua pemain terdepan yang bisa menerima clearance atau umpan pendek."],
          ["Mundur lewat tengah", "Jaga akses ke gawang sebelum mengejar penerima ke sisi luar. Jika bek sudah keluar, pemain lain menutup jalur di belakangnya."],
          ["Bangun lagi dengan kontrol", "Setelah merebut bola kedua, lihat sayap jauh atau pantulkan lewat AMF sebelum menyerang ulang."]
        ]
      }
    },
    press: {
      label: "4-2-2-2 QC",
      caseId: "32b4993d",
      attack: {
        title: "Pendekkan outlet saat dipres tinggi",
        style: "Quick Counter 89 · gunakan ruang di belakang saat pres pecah",
        route: [["RB", "Hakimi rendah"], ["DMF/CMF", "Opsi di dalam"], ["CF/RWF", "Serang ruang"]],
        focus: ["rice", "rabiot", "hakimi"], support: ["forlan"],
        layout: { rabiot: [37, 59], rice: [60, 64], gullit: [56, 42], hakimi: [85, 74] },
        tip: "Dekatkan kaki pertama ke bek dan pivot. Forlán dan winger siap setelah satu garis pres terlewati.",
        steps: [
          ["Buat dua opsi di belakang tekanan", "Hakimi tetap rendah dan Rice tampil sedikit lebih dalam. Jika AMF lawan menutup Rice, gunakan Rabiot atau CB sisi jauh."],
          ["Temukan bola kedua", "Pada laga BlueFin, Forlán turun dan McKennie datang untuk bola kedua. Rabiot bisa mengisi tugas pendukung itu di skema ini."],
          ["Serang ruang setelah lolos", "Begitu penerima menghadap ke depan, pilih lari Forlán atau Saka di belakang garis. Tahan bola jika penerimanya masih membelakangi gawang."]
        ]
      },
      defend: {
        title: "Lindungi kanal di belakang fullback",
        style: "Formasi Fleksi · kembali ke blok sebelum mengejar",
        route: [["DMF", "Lindungi tengah"], ["RB/LB", "Tahan jalur luar"], ["CB", "Ikuti runner"]],
        focus: ["rice", "hakimi", "marcelo"], support: ["huijsen", "campbell"],
        layout: { rice: [56, 63], rabiot: [38, 59] },
        tip: "Fullback menahan arah lari dari dalam ke luar. Rice membantu sebelum CB tertarik meninggalkan garis.",
        steps: [
          ["Jaga jalur umpan diagonal", "BlueFin menghubungkan Gullit dari dalam ke Messi di luar. Perhatikan pemain yang melepas umpan, lalu jaga pelari berikutnya."],
          ["Tunda tekanan bila tertinggal posisi", "Gunakan pivot atau fullback yang masih berada di depan penyerang. Mundurkan CB yang paling dekat dengan lari ke kotak."],
          ["Baca cuplikan terhenti sebagai urutan", "Laga BlueFin berhenti saat skor di lapangan 4–5. Momen build-up dan transisi tetap terlihat sebelum koneksi putus."]
        ]
      }
    }
  },
  replayPlans: {
    "7fb40d24": { plan: "diamond", frames: [
      ["Kamu", "4-2-1-3 · Quick Counter", 34, "Saka dan Wirtz di RWF/LWF, Messi di AMF, Forlán di CF."],
      ["Lawan menyerang", "4-3-1-2 · Long Ball Counter", 19, "Henry dan Mbappé di CF. James Rodríguez berada di AMF."],
      ["Lawan bertahan", "5-2-1-2 · Long Ball Counter", 23, "Gattuso beralih dari DMF ke CB untuk membentuk lima bek."]
    ] },
    "8ef4507d": { plan: "box", frames: [
      ["Kamu", "4-2-1-3 · Possession Game", 42, "Wirtz dan Saka memberi lebar, Messi mendukung Forlán dari AMF."],
      ["Lawan", "4-2-2-2 · Long Ball Counter", 15, "Henry dan Gullit di CF. George Best di RMF memberi jalur luar."]
    ] },
    "78cf576a": { plan: "box", frames: [
      ["Kamu", "4-2-1-3 · Possession Game", 55, "Messi di AMF dan McKennie di CMF. Saka dan Wirtz mengisi dua sisi."],
      ["Lawan", "4-2-2-2 · Long Ball Counter", 57, "Kane di SS mendampingi Henry di CF. Del Piero dan Yamal berposisi AMF."]
    ] },
    "ac6dbca7": { plan: "overload", frames: [
      ["Kamu", "4-2-1-3 · Quick Counter", 39, "Gullit di AMF, Rabiot di CMF, dan Rice di DMF. Saka memulai di RWF."],
      ["Lawan", "4-2-4 · Overload", 37, "Gabriel di CB kiri, Calafiori di LB, dan Timber di RB. Gabriel beberapa kali membantu menutup jalur Saka."]
    ] },
    "899d49ff": { plan: "box", frames: [
      ["Kamu", "3-2-3-2 · Possession Game", 81, "Marcelo dan Hakimi menjaga lebar ketika menyerang dengan tiga bek di belakang."],
      ["Lawan menyerang", "4-2-2-2 · Long Ball Counter", 34, "Henry dan Ibrahimović berada paling depan, dengan Gullit di sisi kiri serangan."],
      ["Lawan bertahan", "4-3-1-2 · Long Ball Counter", 82, "Angka formasi pada layar Defense berbeda dari bentuk menyerang."]
    ] },
    "bce50618": { plan: "five", frames: [
      ["Kamu", "4-2-1-3 · Quick Counter", 40, "Saka dan Wirtz sebagai winger. McKennie dan Rice menopang dari tengah."],
      ["Lawan menyerang", "3-2-3-2 · Long Ball Counter", 29, "Como memakai tiga pemain di garis belakang pada tampilan Attack."],
      ["Lawan bertahan", "5-2-1-2 · Long Ball Counter", 33, "Tampilan Defense memperlihatkan lima pemain di garis belakang."]
    ] },
    "929a6ba9": { plan: "diamond", frames: [
      ["Kamu saat jeda", "4-2-1-3 · Possession Game", 440, "Game Plan saat jeda. Bentuk ini tercatat saat pertandingan masih 0–0."],
      ["Lawan", "4-3-3 · Long Ball Counter", 22, "Posisi dua CF dan satu SS berada di tengah meski label formasinya 4-3-3."]
    ] },
    "4ccfbf4f": { plan: "overload", frames: [
      ["Kamu", "4-2-1-3 · Quick Counter", 54, "Saka dan Wirtz memulai dari sayap, dengan Messi di belakang Forlán."],
      ["Lawan menyerang", "4-3-1-2 · Overload", 46, "Dua pemain depan berdampingan, dengan satu AMF di belakangnya."],
      ["Lawan bertahan", "5-3-2 · Overload", 42, "Bentuk Defense menambah satu pemain ke garis belakang."]
    ] },
    "32b4993d": { plan: "press", frames: [
      ["Kamu", "4-2-1-3 · Quick Counter", 38, "McKennie dan Rice di tengah. Messi menjadi penghubung di AMF."],
      ["Lawan", "4-2-2-2 · Quick Counter", 30, "Del Piero dan Gullit berada di depan. Messi menjadi salah satu opsi di belakang mereka."]
    ] }
  }
};
