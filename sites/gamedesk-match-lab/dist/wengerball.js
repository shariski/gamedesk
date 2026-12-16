"use strict";

const matches = window.matchLab.records.filter(record => record.matchStats?.report?.startsWith("wengerball.html#"));
const latest = matches.filter(record => record.matchStats.series === "latest");
const preceding = matches.filter(record => record.matchStats.series === "preceding");
const clips = [
  {
    id: "forlan", match: "ab65e36e", clock: "35′", start: 288, end: 301,
    title: "Forlán menyamakan dengan satu-satunya tembakanmu",
    note: "Forlán menerima di depan blok, menjaga bola saat bek mendekat, lalu menembak dari sekitar tepi D. Ia menyamakan 1–1. Layar akhir mencatat satu tembakan untuk Club América.",
    pins: [[39, 44, "Forlán masih menghadap gawang di depan kotak."], [57, 52, "Rice lawan mengisi jalur di depan CB."]],
  },
  {
    id: "suarez", match: "ab65e36e", clock: "87′", start: 737, end: 750,
    title: "WengerBall_ menyerang lagi setelah bola keluar dari duel",
    note: "Conceição muncul dekat sisi kotak. Bola keluar menuju tepi area setelah duel dengan Marcelo. Hakimi lawan mengambil alih dan tekanan berlanjut sampai Suárez menyelesaikan dari dalam kotak untuk 1–2.",
    pins: [[46, 49, "Hakimi lawan menerima bola yang keluar ke tepi D."], [71, 34, "Ada penerima lain yang tetap berada di dalam kotak."]],
  },
  {
    id: "wirtz", match: "d19504fe", clock: "27′", start: 251, end: 263,
    title: "Marcelo membuka jalur dari kiri, Wirtz menyelesaikan",
    note: "Messi terlibat sebelum Marcelo mendapat akses di kiri. Wirtz menerima di kanal dalam dan melindungi bola dari beberapa penjaga sebelum menembak. Gol dari dalam kotak ini memperkecil skor menjadi 1–2.",
    pins: [[37, 27, "Marcelo berada di luar Wirtz setelah menyalurkan bola."], [46, 47, "Wirtz sudah di dalam kotak saat Bassey merapat."]],
  },
  {
    id: "mckennie", match: "d19504fe", clock: "53′", start: 478, end: 489,
    title: "McKennie memanfaatkan ruang di belakang tekanan sisi",
    note: "McKennie mendapat bola sebelum bentuk lawan kembali rapat. Ia membawa dari kanan dalam hingga masuk ke kotak dan menyamakan skor 2–2.",
    pins: [[52, 40, "McKennie sudah menghadap kotak saat dua pemain lawan mengejar."], [63, 23, "Rekan mengisi jalur lebar di sisi yang sama."]],
  },
  {
    id: "auba-equal", match: "d19504fe", clock: "87′", start: 779, end: 797,
    title: "Aubameyang dan Yamal mengembalikan skor menjadi 3–3",
    note: "Setelah gol Messi lawan pada 85′, Club América menemukan akses lagi lewat kombinasi pemain pengganti. Yamal ikut memberi sudut dari kanan dalam. Aubameyang masuk kotak dan menyamakan dua menit pertandingan kemudian.",
    pins: [[79, 36, "Yamal menawarkan jalur umpan di kanan dalam."], [59, 46, "Aubameyang berada di depan kotak sebelum masuk."]],
  },
  {
    id: "saka-penalty", match: "30e2451a", clock: "71′", start: 597, end: 616,
    title: "Saka menyerang celah sampai mendapat penalti",
    note: "Saka menerima dalam gerak di jalur dalam kanan. Kedua bek mengejar dari belakang dan Casillas keluar menutup sudut. Wasit memberi penalti. Cuplikan berikutnya menunjukkan penyelesaian Messi.",
    pins: [[53, 43, "Saka sudah berada di depan Bassey."], [14, 57, "Casillas bersiap keluar saat Saka menuju kotak."]],
    next: ["messi-penalty", "Lihat penalti Messi"],
  },
  {
    id: "messi-penalty", match: "30e2451a", clock: "71′", start: 648, end: 661,
    title: "Messi mengonversi peluang Saka",
    note: "Messi mencetak gol penjuru yang menjadi pembeda pada satu-satunya kemenangan di lima laga terbaru. Pada babak akhir, tim masih harus menghadapi beberapa ancaman WengerBall_.",
    pins: [[34, 41, "Bola menuju sisi gawang."], [48, 38, "Casillas menjangkau ke arah tembakan."]],
    next: ["hold", "Lihat cara bertahan saat unggul"],
  },
  {
    id: "hold", match: "30e2451a", clock: "86–87′", start: 773, end: 785,
    title: "Huijsen tetap dekat ketika Messi lawan masuk ke tepi D",
    note: "Saat unggul 1–0, tim bertahan menghadapi Messi lawan. Huijsen mengejar dari dekat dan ada bek yang menjaga ruang di kotak. Bola akhirnya bisa dibawa keluar melalui pemain sisi.",
    pins: [[39, 47, "Huijsen membayangi Messi saat ia sampai di busur kotak."], [52, 48, "Bek lain sudah mengisi ruang dekat pelari kedua."]],
  },
  {
    id: "messi", match: "78def4c7", clock: "29′", start: 244, end: 255,
    title: "Messi menghadap gawang dan menyerang ruang kiri dalam",
    note: "Messi meneruskan serangan melalui ruang di dalam sisi kiri. Ia membawa bola sampai kotak dan menyamakan skor 1–1. Arah badan saat menerima membuatnya bisa langsung menyerang jarak antarbek.",
    pins: [[40, 46, "Messi masuk kotak dengan bola di depannya."], [49, 58, "Van Hecke bergerak dari dalam untuk menutup."]],
  },
  {
    id: "madueke", match: "78def4c7", clock: "16′", start: 149, end: 160,
    title: "Madueke masuk dari sisi saat perhatian tertarik ke tengah",
    note: "Suárez terlibat di area yang ramai di sekitar kotak. Madueke muncul di jalur kanan lawan dekat gawang dan membuka skor. Perhatikan pelari yang berada jauh dari duel pertama.",
    pins: [[45, 33, "Madueke tiba dari kanan lawan."], [50, 53, "Beberapa bek Club América berada di jalur dalam."]],
  },
  {
    id: "auba-comeback", match: "581d976d", clock: "82′", start: 729, end: 744,
    title: "Yamal mengubah arah serangan, Aubameyang menyamakan",
    note: "Pada 1–2, Yamal membawa bola menghadap garis lawan. Aubameyang menawarkan lari di dalam, menerima, dan mengubah skor menjadi 2–2. Ia juga mencetak gol Club América sebelumnya pada 75′.",
    pins: [[60, 40, "Yamal membawa bola dengan ruang untuk melihat ke depan."], [33, 55, "Aubameyang menawarkan lari di sekitar garis terakhir."]],
  },
  {
    id: "injury-time", match: "581d976d", clock: "90+1′", start: 801, end: 813,
    title: "Messi membuka jalur untuk gol penentu Suárez",
    note: "Bola diperebutkan di tengah saat skor 2–2. WengerBall_ menguasai lagi dan Messi berlari ke arah kotak. Suárez mendapat bola di jalur berikutnya dan menyelesaikan. Perhatikan jarak antara pengejar bola dan pelari kedua.",
    pins: [[50, 42, "Messi mencapai depan kotak dengan Huijsen mengejar."], [50, 54, "Pelari kedua menyerang ruang di bawah jalur Messi."]],
  },
  {
    id: "youtube-auba", match: "c484711a", clock: "5′", start: 112, end: 127,
    title: "Hakimi lawan membuka jalur untuk pelari di belakang",
    note: "Pada 0–0, Hakimi lawan maju dengan bola. Aubameyang berlari di sela garis dan akhirnya membuka skor pada 5′. Club América mengakhiri laga dengan dua tembakan dari 163 umpan.",
    pins: [[56, 33, "Hakimi punya sudut untuk mengalirkan bola ke depan."], [28, 38, "Pelari menyerang kedalaman saat CB mulai berbalik."]],
  },
  {
    id: "yt-auba-second", match: "c484711a", clock: "35′", start: 332, end: 344,
    title: "Alajbegović masuk dari kiri, Aubameyang mengisi depan gawang",
    note: "WengerBall_ mengalirkan bola dari tengah ke Alajbegović yang sudah masuk di sisi kiri kotak. Aubameyang bergerak ke depan gawang untuk menyelesaikan. Setelah gol pertamanya dari lari di belakang, gol ini memperlihatkan cara lain memanfaatkan CF.",
    pins: [[60, 51, "Alajbegović menerima di kiri serangan lawan."], [55, 29, "Aubameyang bergerak di sisi jauh dari pembawa bola."]],
  },
  {
    id: "youtube-narrow", match: "d0dc7c17", clock: "16′", start: 211, end: 227,
    title: "Forlán menerima di kotak yang sudah tertutup",
    note: "Saat tertinggal 0–1, tim membawa bola ke tepi kotak. Forlán dan bek lawan mengejar bola di jalur sempit. Serangan selesai tanpa tembakan tepat sasaran. Layar akhir mencatat satu tembakan dari 167 umpan.",
    pins: [[38, 51, "Forlán berada di tengah beberapa penjaga."], [42, 45, "Bassey bergerak menutup sisi dalam."]],
  },
  {
    id: "yt-suarez-hat", match: "d0dc7c17", clock: "53′", start: 543, end: 556,
    title: "Aubameyang menarik penjaga, Suárez datang dari jalur lain",
    note: "Setelah bola lepas dari area serang Club América, Aubameyang mengejar umpan ke belakang garis dan mencapai sisi gawang. Suárez datang dari kanal yang berbeda dan menyelesaikan untuk gol ketiganya. Prioritasnya menahan pelari kedua saat bek terdekat sudah mengejar bola.",
    pins: [[67, 46, "Aubameyang sudah mencapai sisi area enam yard."], [49, 85, "Suárez menyusul dari kanal seberang."]],
  },
  {
    id: "yt-messi-open", match: "9dd9ecc2", clock: "10′", start: 104, end: 117,
    title: "Messi menyerang dari dalam pada percobaan 3-2-3-2",
    note: "Messi menerima bola di jalur dalam kiri dan membawa sampai kotak untuk membuka skor. Susunan awal memakai Marcelo di LMF, Messi di AMF, dan Gullit di SS. Di adegan ini, pemain yang mulai di luar memberi lebar sementara Messi menyerang celah dalam.",
    pins: [[51, 38, "Messi membawa bola ke dalam kotak."], [50, 22, "Satu rekan tetap tinggi di sisi luar."]],
  },
  {
    id: "yt-cancelo", match: "9dd9ecc2", clock: "85′", start: 761, end: 773,
    title: "Cancelo menyamakan dari jalur kanan dalam",
    note: "Serangan bergerak dari sisi kiri melalui Wirtz dan Messi, lalu masuk lewat tengah. João Cancelo menerima di kanan dalam, berlari ke kotak, dan menyamakan skor menjadi 2–2.",
    pins: [[60, 42, "Cancelo sudah menghadap gawang."], [62, 53, "Brunetti mengejar dari sisi dalam."]],
  },
  {
    id: "yt-messi-winner", match: "9dd9ecc2", clock: "90+3′", start: 832, end: 847,
    title: "Messi lawan tetap mendapat ruang untuk menembak di 90+3′",
    note: "WengerBall_ maju melalui sisi kiri dengan Mbappé. Bola kembali ke jalur dalam, Messi menerima di kerumunan dan menyelesaikan untuk 2–3. Beberapa bek sudah ada di kotak, tetapi jalur umpan ke Messi masih terbuka.",
    pins: [[55, 52, "Messi lawan menguasai bola di tengah kotak."], [59, 50, "Huijsen menempel dari belakang."]],
  },
  {
    id: "yt-saka-link", match: "d27c6df7", clock: "21′", start: 215, end: 227,
    title: "Wirtz menarik blok kiri, Saka menyamakan dari kanan dalam",
    note: "Serangan melibatkan Wirtz di kiri dan kembali ke dalam lewat McKennie. Wirtz menghubungkan ke Saka yang membawa dari kanan menuju kotak. Saka menyamakan sebelum WengerBall_ sempat membentuk ulang bloknya.",
    pins: [[46, 53, "Saka masih punya ruang membawa bola di kanan dalam."], [48, 44, "Van Hecke mengejar setelah Saka sudah dekat kotak."]],
  },
  {
    id: "youtube-90plus", match: "d27c6df7", clock: "90+2′", start: 817, end: 833,
    asset: "assets/audit/patterns/yt-late-loss",
    title: "Keunggulan 2–1 lepas pada 90+2′",
    note: "WengerBall_ keluar dari tekanan di sisi bola dan mengirim ke belakang garis. Suárez menyamakan. Kasus ini menjadi pembanding untuk gol penentu 90+1′ pada laga lokal 23:29.",
    pins: [[28, 41, "Lawan menyerang ruang di belakang Campbell."], [17, 68, "Pemain kedua juga ikut berlari ke depan."]],
  },
  {
    id: "yt-wirtz-open", match: "ec0186be", clock: "3′", start: 67, end: 77,
    title: "Wirtz membuka skor setelah menerima dari jalur kiri",
    note: "Forlán terlibat di dalam sebelum bola sampai ke Wirtz di kiri. Wirtz masuk ke kotak ketika Zubimendi masih mengejar. Ia menggeser bola sebelum menembak dan membuka skor. Rangkaian ini memperlihatkan perubahan arah dan penyelesaian dari dalam kotak.",
    pins: [[42, 41, "Wirtz sudah berada di sisi kiri kotak."], [35, 46, "Zubimendi mengejar dari belakang."]],
  },
  {
    id: "yt-eze", match: "ec0186be", clock: "23′", start: 229, end: 240,
    title: "Suárez mengikat McKennie, Eze menyelesaikan fase berikutnya",
    note: "Setelah bergerak dari sisi kanan, WengerBall_ menemukan Suárez di dalam kotak. McKennie menghadangnya, tetapi bola tetap berada di daerah berbahaya dan Eze mencetak gol untuk membalikkan skor menjadi 1–2.",
    pins: [[55, 54, "Suárez membawa bola di depan McKennie."], [58, 65, "Pemain lain sudah mengisi jalur yang berbeda di dalam kotak."]],
  },
  {
    id: "yt-wirtz-second", match: "ec0186be", clock: "64′", start: 574, end: 583,
    title: "Wirtz mencetak gol kedua setelah lari ke sisi jauh",
    note: "Bola bergerak dari kanan ke tengah lalu menuju Wirtz yang sudah berlari ke kiri kotak. Ia mencapai bola lebih dulu dan memperkecil skor menjadi 2–3. Dua gol Wirtz di laga ini adalah dua tembakan Club América yang tercatat.",
    pins: [[42, 58, "Wirtz sudah lebih maju di kiri kotak."], [54, 55, "Hakimi lawan mengejar dari belakang."]],
  },
];

const base = "assets/wengerball/";
const byId = id => document.getElementById(id);
const matchById = new Map(matches.map(match => [match.id, match]));
const dateFormat = new Intl.DateTimeFormat("id-ID", { day: "numeric", month: "short", timeZone: "UTC" });

function node(tag, text = "", className = "") {
  const element = document.createElement(tag);
  element.textContent = text;
  if (className) element.className = className;
  return element;
}

function link(text, href) {
  const element = node("a", text);
  element.href = href;
  return element;
}

function image(source, alt, width = 960, height = 540) {
  const element = node("img");
  element.src = source;
  element.alt = alt;
  element.width = width;
  element.height = height;
  element.loading = "lazy";
  return element;
}

function dateLabel(match) {
  const [date, time] = match.start.split("T");
  return dateFormat.format(new Date(date + "T00:00:00Z")) + " · " + time.slice(0, 5);
}

function videoTime(seconds) {
  return [Math.floor(seconds / 60), seconds % 60].map(value => String(value).padStart(2, "0")).join(":");
}

function youtubeLink(match, second = 0) {
  return "https://youtu.be/" + match.youtube + (second ? "?t=" + second : "");
}

function pair(values) {
  return values.join("–");
}

function renderMatches(records, rows, proof) {
  for (const match of records) {
    const stats = match.matchStats;
    const row = node("tr");
    row.id = "laga-" + match.id;
    const when = node("th", dateLabel(match));
    when.scope = "row";
    const score = node("td", pair(stats.score), stats.score[0] > stats.score[1] ? "win" : stats.score[0] < stats.score[1] ? "loss" : "draw");
    const note = node("td", stats.summary);
    if (match.youtube) {
      note.append(" ", link("YouTube", youtubeLink(match)));
    }
    row.append(when, score, node("td", pair(stats.shots)), node("td", pair(stats.onTarget)),
      node("td", stats.possession + "%"), node("td", pair(stats.passes)), note);
    rows.append(row);

    const frame = base + match.id + "-stats.jpg";
    const figure = node("figure");
    const title = dateLabel(match) + " · " + pair(stats.score);
    const picture = link("", frame);
    picture.append(image(frame, "Layar Full Time " + title, 1280, 720));
    figure.append(picture, node("figcaption", title));
    proof.append(figure);
  }
}

function total(records, field) {
  return records.reduce(([own, opponent], match) => {
    const [a, b] = match.matchStats[field];
    return [own + a, opponent + b];
  }, [0, 0]);
}

function renderMetrics(records, container, label) {
  const wins = records.filter(({ matchStats: { score: [own, opponent] } }) => own > opponent).length;
  const draws = records.filter(({ matchStats: { score: [own, opponent] } }) => own === opponent).length;
  const losses = records.length - wins - draws;
  const metrics = [
    [records.length, label + " · " + wins + " menang, " + draws + " seri, " + losses + " kalah"],
    [pair(total(records, "score")), "gol"],
    [pair(total(records, "shots")), "tembakan"],
    [pair(total(records, "onTarget")), "tepat sasaran"],
  ];
  for (const [value, label] of metrics) {
    const metric = node("div", "", "metric");
    metric.append(node("strong", value), node("span", label));
    container.append(metric);
  }
}

function renderClip(clip) {
  const match = matchById.get(clip.match);
  const group = match.matchStats.series === "latest" ? "local" : "youtube";
  const asset = clip.asset || base + clip.id;
  const timeRange = videoTime(clip.start) + "–" + videoTime(clip.end);
  const card = node("article", "", "film-card report-card");
  card.id = clip.id;
  card.append(
    node("p", dateLabel(match) + " WIB · " + pair(match.matchStats.score) + " · " + clip.clock, "kicker"),
    node("h3", clip.title)
  );

  const figure = node("figure");
  const frame = node("div", "", "film-frame");
  frame.append(image(asset + ".jpg", clip.title));
  const key = node("ol", "", "film-key");
  clip.pins.forEach(([x, y, label], index) => {
    const pin = node("span", index + 1, "annotation-pin");
    pin.style.left = x + "%";
    pin.style.top = y + "%";
    pin.setAttribute("aria-hidden", "true");
    frame.append(pin);
    key.append(node("li", label));
  });
  const caption = node("figcaption");
  caption.append(key);
  figure.append(frame, caption);
  card.append(figure, node("p", clip.note));

  const details = node("details", "", "audit-details");
  const video = node("video");
  video.controls = true;
  video.preload = "metadata";
  video.playsInline = true;
  video.setAttribute("aria-label", "Cuplikan " + clip.title);
  details.append(node("summary", "Putar cuplikan · " + timeRange), video);
  details.addEventListener("toggle", () => {
    if (details.open && !video.hasAttribute("src")) video.src = asset + ".mp4";
    if (!details.open) video.pause();
  });
  card.append(details);

  const links = node("div", "", "event-actions");
  if (match.youtube) links.append(link("YouTube asli · " + videoTime(clip.start), youtubeLink(match, clip.start)));
  if (clip.next) links.append(link(clip.next[1], "#" + clip.next[0]));
  if (links.childElementCount) card.append(links);
  byId("wengerball-" + group + "-clips").append(card);
}

function downloadStats() {
  const columns = ["id", "mulai_wib", "lingkup", "lawan", "gol_sendiri", "gol_lawan", "tembakan_sendiri", "tembakan_lawan",
    "tepat_sasaran_sendiri", "tepat_sasaran_lawan", "penguasaan_sendiri", "umpan_sendiri", "umpan_lawan",
    "crosses_sendiri", "crosses_lawan", "taktik_sendiri", "taktik_lawan", "youtube", "catatan"];
  const rows = [...latest, ...preceding].map(match => {
    const stats = match.matchStats;
    return [match.id, match.start + "+07:00", stats.series === "latest" ? "Lima terbaru" : "Lima sebelumnya",
      stats.opponent, ...stats.score, ...stats.shots, ...stats.onTarget, stats.possession, ...stats.passes,
      ...stats.crosses, stats.ownTactic, stats.opponentTactic, match.youtube ? youtubeLink(match) : "", stats.summary];
  });
  const csv = "\ufeff" + [columns, ...rows].map(row => row.map(value => '"' + String(value).replaceAll('"', '""') + '"').join(",")).join("\r\n") + "\r\n";
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const download = link("Unduh statistik", url);
  download.download = "wengerball-laga.csv";
  download.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

renderMetrics(latest, byId("wengerball-metrics"), "laga terbaru");
renderMetrics(preceding, byId("wengerball-preceding-metrics"), "laga sebelumnya");
renderMatches(latest, byId("wengerball-latest"), byId("wengerball-latest-proof"));
renderMatches(preceding, byId("wengerball-youtube"), byId("wengerball-youtube-proof"));
clips.forEach(renderClip);
byId("wengerball-download").addEventListener("click", downloadStats);
if (location.hash) requestAnimationFrame(() => byId(location.hash.slice(1))?.scrollIntoView());
