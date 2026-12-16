"use strict";

const { records, cases, insights } = window.matchLab;
const { positions, lineup, plans, replayPlans } = window.matchLabTactics;
const byId = id => document.getElementById(id);
const reviewIndex = new Map(cases.map(item => [item.id, item]));
const recordIndex = new Map(records.map(item => [item.id, item]));
const pageSize = 15;
const state = { caseId: "", scenario: "left", phase: "attack", player: "", page: 0, localUrl: "", jumpTo: 0 };
const months = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"];

function el(tag, className, content) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content !== undefined) node.textContent = content;
  return node;
}

function link(label, href, className = "") {
  const node = el("a", className, label);
  node.href = href;
  if (href.startsWith("https://")) {
    node.target = "_blank";
    node.rel = "noopener noreferrer";
  }
  return node;
}

function button(label, className, callback) {
  const node = el("button", className, label);
  node.type = "button";
  node.addEventListener("click", callback);
  return node;
}

function dateLabel(value, includeTime = true) {
  const [day, time] = value.split("T");
  const [year, month, date] = day.split("-");
  const readable = Number(date) + " " + months[Number(month) - 1] + " " + year;
  return includeTime ? readable + " · " + time.slice(0, 5) : readable;
}

function youtube(id, seconds = 0) {
  return "https://youtu.be/" + id + (seconds ? "?t=" + seconds : "");
}

function scoreClass(item) {
  if (item.unfinished || !item.score) return "";
  return item.score[0] > item.score[1] ? "win" : item.score[0] < item.score[1] ? "loss" : "draw";
}

function displayScore(item) {
  return item.score ? item.score.join("–") : "—";
}

function timeLabel(seconds) {
  const minutes = Math.floor(seconds / 60);
  const remainder = Math.floor(seconds % 60);
  return String(minutes).padStart(2, "0") + ":" + String(remainder).padStart(2, "0");
}

function renderMetrics() {
  const values = [
    [records.length, "Rekaman terindeks"],
    [records.filter(item => item.local).length, "Ada file lokal"],
    [records.filter(item => item.youtube).length, "Ada tautan YouTube"],
    [cases.length, "Laga dibedah"]
  ];
  byId("metrics").replaceChildren(...values.map(([value, label]) => {
    const metric = el("div", "metric");
    metric.append(el("strong", "", value), el("span", "", label));
    return metric;
  }));
}

function jumpLocal(seconds) {
  state.jumpTo = seconds;
  const chooser = byId("local-chooser");
  chooser.hidden = false;
  const player = byId("local-video");
  if (player.readyState >= 1 && !player.hidden) {
    player.currentTime = Math.min(seconds, player.duration);
    player.scrollIntoView({ block: "nearest" });
    player.play().catch(() => {});
  } else {
    byId("local-file").focus();
  }
}

function localChooser(fileName) {
  const pane = el("div", "local-chooser");
  pane.id = "local-chooser";
  pane.hidden = true;
  const label = el("label", "", "Pilih file " + fileName);
  label.htmlFor = "local-file";
  const input = el("input");
  input.type = "file";
  input.accept = "video/mp4,video/*";
  input.id = "local-file";
  const hint = el("p", "case-caption", "File diputar dari perangkat ini.");
  hint.setAttribute("role", "status");
  const player = el("video");
  player.id = "local-video";
  player.controls = true;
  player.playsInline = true;
  player.hidden = true;
  input.addEventListener("change", () => {
    const file = input.files[0];
    if (!file) return;
    if (state.localUrl) URL.revokeObjectURL(state.localUrl);
    state.localUrl = URL.createObjectURL(file);
    player.src = state.localUrl;
    player.hidden = false;
    hint.textContent = file.name === fileName
      ? "Rekaman siap diputar."
      : "File yang dipilih " + file.name + ". Timestamp memakai rekaman asli.";
  });
  player.addEventListener("loadedmetadata", () => {
    player.currentTime = Math.min(state.jumpTo, player.duration);
  });
  player.addEventListener("error", () => {
    hint.textContent = "Browser tidak dapat memutar file ini. Pilih rekaman MP4 yang sesuai.";
  });
  pane.append(label, input, hint, player);
  return pane;
}

function caseMedia(item, record) {
  const media = el("figure", "case-media");
  const frame = el("div", "case-frame");
  const cover = el("img", "case-cover");
  cover.src = "assets/" + item.image;
  cover.alt = item.imageAlt;
  const overlay = el("div", "annotation-overlay");
  const key = el("ol", "annotation-key");
  const controls = el("figcaption", "media-controls");
  const toggles = el("div", "segments small media-toggles");
  const video = el("video", "case-clip");
  video.controls = true;
  video.playsInline = true;
  video.preload = "none";
  video.hidden = true;
  const stamp = el("span", "media-time");
  const annotation = item.annotation;

  if (annotation) {
    for (const [index, [x, y, note]] of annotation.marks.entries()) {
      const pin = el("span", "annotation-pin", index + 1);
      pin.style.left = x + "%";
      pin.style.top = y + "%";
      pin.setAttribute("aria-hidden", "true");
      overlay.append(pin);
      key.append(el("li", "", note));
    }
    if (annotation.arrow) {
      const [x1, y1, x2, y2] = annotation.arrow;
      const arrow = el("div", "annotation-arrow");
      arrow.style.left = x1 + "%";
      arrow.style.top = y1 + "%";
      arrow.style.width = Math.hypot(x2 - x1, (y2 - y1) * 9 / 16) + "%";
      arrow.style.transform = "rotate(" + Math.atan2((y2 - y1) * 9 / 16, x2 - x1) + "rad)";
      arrow.setAttribute("aria-hidden", "true");
      overlay.prepend(arrow);
    }
  }
  frame.append(cover, overlay);
  const stillMode = button("Screenshot", "", () => setMediaMode(false));
  const clipMode = button("Cuplikan", "", () => setMediaMode(true));
  let showMarkers = true;
  const markerMode = button("Anotasi", "", () => {
    showMarkers = !showMarkers;
    overlay.hidden = !showMarkers;
    key.hidden = !showMarkers;
    markerMode.setAttribute("aria-pressed", String(showMarkers));
  });

  function setMediaMode(playClip) {
    frame.hidden = playClip;
    video.hidden = !playClip;
    key.hidden = playClip || !annotation || !showMarkers;
    markerMode.disabled = playClip;
    stillMode.setAttribute("aria-pressed", String(!playClip));
    clipMode.setAttribute("aria-pressed", String(playClip));
    markerMode.setAttribute("aria-pressed", String(!playClip && showMarkers));
    if (playClip) {
      if (!video.getAttribute("src")) video.src = "assets/" + item.clip.file;
      stamp.textContent = item.clip.sourceTime + " di rekaman";
      video.play().catch(() => {});
    } else {
      video.pause();
      stamp.textContent = annotation ? timeLabel(annotation.second) + " di video · " + annotation.clock + " di laga" : "";
    }
  }
  if (item.clip) {
    toggles.append(stillMode, clipMode);
  } else if (record.youtube && annotation) {
    toggles.append(link("Putar momen di YouTube", youtube(record.youtube, item.moments.find(moment => moment.start <= annotation.second && (moment.end ?? moment.start) >= annotation.second)?.start ?? annotation.second), "button"));
  }
  if (annotation) toggles.append(markerMode);
  controls.append(toggles, stamp);
  media.append(frame, video, controls, key);
  setMediaMode(false);
  return media;
}

function replayGamePlan(item, record) {
  const { plan, frames } = replayPlans[item.id];
  const details = el("details", "recorded-plan");
  const heading = el("summary", "", "Lihat Game Plan di rekaman");
  const content = el("div", "recorded-plan-body");
  const tabs = el("div", "segments small");
  tabs.setAttribute("role", "group");
  tabs.setAttribute("aria-label", "Game Plan yang ditampilkan");
  const figure = el("figure", "recorded-plan-figure");
  const image = el("img");
  image.loading = "lazy";
  const description = el("figcaption");
  figure.append(image, description);
  const go = link("Buka rencana main terkait", "#taktik", "button");
  go.addEventListener("click", () => choosePlan(plan, "attack"));
  const controls = frames.map(([label], index) => button(label, "", () => showFrame(index)));

  function showFrame(index) {
    const [label, formation, second, note] = frames[index];
    for (const [position, control] of controls.entries()) {
      control.setAttribute("aria-pressed", String(position === index));
    }
    image.src = "assets/game-plan/" + item.id + "-" + index + ".jpg";
    image.alt = label + ", " + formation + ". " + note;
    const stamp = timeLabel(second);
    const jump = record.youtube && record.ytState === "verified"
      ? link(stamp + " di YouTube", youtube(record.youtube, second), "time")
      : button(stamp + " di video", "time", () => jumpLocal(second));
    description.replaceChildren(el("strong", "", formation), jump, el("p", "", note));
  }
  tabs.append(...controls);
  showFrame(0);
  content.append(tabs, figure, go);
  details.append(heading, content);
  return details;
}

function renderCase(id) {
  const item = reviewIndex.get(id);
  const record = recordIndex.get(id);
  if (!item || !record) return;
  if (state.localUrl) URL.revokeObjectURL(state.localUrl);
  state.caseId = id;
  state.localUrl = "";
  state.jumpTo = 0;
  for (const option of byId("case-list").children) {
    option.setAttribute("aria-pressed", String(option.dataset.caseId === id));
  }
  const media = caseMedia(item, record);
  const body = el("div", "case-body");
  body.append(
    el("h3", "", item.team + " " + displayScore(item) + " " + item.opponent),
    el("p", "case-meta", [dateLabel(record.start), item.mode, item.unfinished ? "Berhenti sebelum full time" : "", item.opponentTactic].filter(Boolean).join(" · ")),
    el("p", "case-summary", item.summary)
  );
  const labels = [item.ownTactic];
  if (item.shots) labels.push("Tembakan " + item.shots.join("–"));
  if (item.onTarget) labels.push("Tepat sasaran " + item.onTarget.join("–"));
  if (item.possession) labels.push("Penguasaan " + item.possession + "%");
  const statline = el("div", "statline");
  statline.append(...labels.filter(Boolean).map(label => el("span", "", label)));
  body.append(statline, replayGamePlan(item, record));

  const moments = el("div", "moments");
  for (const moment of item.moments) {
    const row = el("div", "moment");
    const stamp = timeLabel(moment.start) + (moment.end ? "–" + timeLabel(moment.end) : "");
    let time;
    if (record.youtube && record.ytState === "verified") {
      time = link(stamp, youtube(record.youtube, moment.start), "time");
      time.setAttribute("aria-label", "Buka YouTube di " + stamp + ", " + moment.title);
    } else if (record.local) {
      time = button(stamp, "time", () => jumpLocal(moment.start));
      time.setAttribute("aria-label", "Putar rekaman lokal di " + stamp + ", " + moment.title);
    } else {
      time = el("span", "time", stamp);
    }
    const description = el("div");
    description.append(el("strong", "", moment.title), el("p", "", moment.note));
    row.append(time, description);
    moments.append(row);
  }
  body.append(moments);
  const actions = el("div", "source-actions");
  if (record.youtube) actions.append(link("Buka rekaman YouTube", youtube(record.youtube), "button"));
  if (record.local) actions.append(button("Pilih video lokal", "button", () => jumpLocal(0)));
  if (actions.childElementCount) body.append(actions);
  if (record.local) body.append(localChooser(record.local));
  byId("case-detail").replaceChildren(media, body);
}

function renderCaseList() {
  const nodes = cases.map(item => {
    const record = recordIndex.get(item.id);
    const choice = button("", "case-select", () => renderCase(item.id));
    choice.dataset.caseId = item.id;
    choice.setAttribute("aria-pressed", "false");
    choice.append(
      el("strong", "", item.opponent),
      el("span", "score " + scoreClass(item), displayScore(item)),
      el("small", "", dateLabel(record.start, false) + " · " + (record.youtube ? "YouTube" : "Lokal") + (item.unfinished ? " · Terhenti" : ""))
    );
    return choice;
  });
  byId("case-list").replaceChildren(...nodes);
  renderCase(cases[0].id);
}

function activate(group, name, value) {
  for (const option of byId(group).querySelectorAll("button")) {
    option.setAttribute("aria-pressed", String(option.dataset[name] === value));
  }
}

function renderRole() {
  const phase = plans[state.scenario][state.phase];
  const player = lineup.find(entry => entry.id === state.player);
  const [code, , , defaultRole] = player[state.phase];
  for (const marker of byId("pitch").querySelectorAll("[data-player]")) {
    marker.setAttribute("aria-pressed", String(marker.dataset.player === state.player));
  }
  const card = byId("role-card");
  const name = el("div", "role-name");
  name.append(el("strong", "", code + " · " + player.name), el("span", "", positions[code][1]));
  const note = el("div");
  note.append(el("p", "", phase.roles?.[player.id] ?? defaultRole),
    link("Lihat audit kartu", "audit.html#kartu-" + player.id, "role-audit-link"));
  card.replaceChildren(name, note);
}

function renderPitch() {
  const phase = plans[state.scenario][state.phase];
  const attack = state.phase === "attack";
  byId("phase-heading").textContent = attack ? "4-2-1-3 · Menyerang" : "4-2-3-1 · Bertahan";
  const pitch = byId("pitch");
  for (const marker of pitch.querySelectorAll(".marker")) marker.remove();
  for (const player of lineup) {
    const [code, defaultX, defaultY] = player[state.phase];
    const [x, y] = phase.layout[player.id] ?? [defaultX, defaultY];
    const emphasis = phase.focus.includes(player.id) ? " key" : phase.support.includes(player.id) ? " support" : "";
    const marker = button("", "marker" + emphasis, () => {
      state.player = player.id;
      renderRole();
    });
    marker.dataset.player = player.id;
    marker.style.left = x + "%";
    marker.style.top = y + "%";
    marker.setAttribute("aria-label", code + " " + player.name + ", " + positions[code][1]);
    marker.append(el("span", "marker-code", code), el("span", "marker-name", player.name));
    pitch.append(marker);
  }
  byId("pitch-tip").textContent = phase.tip;
  renderRole();
}

function renderPlanDetails() {
  const plan = plans[state.scenario];
  const phase = plan[state.phase];
  const article = byId("scenario-detail");
  const route = el("ol", "plan-route");
  route.setAttribute("aria-label", "Urutan dan pembagian tugas");
  for (const [code, name] of phase.route) {
    const step = el("li");
    step.append(el("span", "position-code", code), el("span", "", name));
    route.append(step);
  }
  const steps = el("ol", "plan-steps");
  for (const [title, description] of phase.steps) {
    const step = el("li");
    step.append(el("strong", "", title), el("p", "", description));
    steps.append(step);
  }
  const source = link("Lihat bukti di " + reviewIndex.get(plan.caseId).opponent, "#rekaman", "button");
  source.addEventListener("click", () => renderCase(plan.caseId));
  const reviewActions = el("div", "source-actions");
  reviewActions.append(source);
  if (plan.patternLink) reviewActions.append(link("Buka cuplikan pola main", plan.patternLink, "button"));
  article.replaceChildren(
    el("h3", "", phase.title), el("p", "plan-style", phase.style),
    el("h4", "", state.phase === "attack" ? "Jalur serangan" : "Pembagian tugas"), route, steps, reviewActions
  );
}

function choosePlan(scenario, phase = state.phase) {
  state.scenario = scenario;
  state.phase = phase;
  state.player = plans[scenario][phase].focus[0];
  activate("opponent-select", "scenario", scenario);
  activate("phase-select", "phase", phase);
  renderPitch();
  renderPlanDetails();
}

function initPlans() {
  for (const [scenario, plan] of Object.entries(plans)) {
    const option = button(plan.label, "", () => choosePlan(scenario));
    option.dataset.scenario = scenario;
    byId("opponent-select").append(option);
  }
  const glossary = byId("position-glossary");
  for (const [code, [english, indonesia]] of Object.entries(positions)) {
    const row = el("div");
    row.append(el("dt", "position-code", code), el("dd", "", indonesia + " · " + english));
    glossary.append(row);
  }
  choosePlan(state.scenario);
}

function renderLbcResults() {
  const completed = cases.filter(item => item.lbc && !item.unfinished);
  const counts = { win: 0, draw: 0, loss: 0 };
  for (const item of completed) counts[scoreClass(item)] += 1;
  byId("lbc-summary").textContent = counts.win + " menang, " + counts.draw + " imbang, " + counts.loss +
    " kalah dari " + completed.length + " laga terpilih. Batang memakai tembakan tepat sasaran jika statistik kedua tim tersedia.";
  const chart = byId("shot-chart");
  const legend = el("div", "chart-legend");
  legend.append(el("span", "", "Club América"), el("span", "", "Lawan"));
  const maxShots = Math.max(1, ...completed.flatMap(item => item.onTarget ?? []));
  const rows = completed.map(item => {
    const row = el("div", "chart-row");
    const opponent = el("strong", "", item.opponent);
    const score = el("span", "chart-score " + scoreClass(item), displayScore(item));
    const series = el("div", "chart-series");
    if (item.onTarget) {
      const bars = el("div", "chart-bars");
      bars.setAttribute("aria-hidden", "true");
      for (const shots of item.onTarget) {
        const bar = el("span", "chart-bar");
        bar.style.width = (100 * shots / maxShots) + "%";
        bars.append(bar);
      }
      series.append(bars, el("strong", "", item.onTarget.join("–")));
      series.setAttribute("aria-label", "Tembakan tepat sasaran " + item.onTarget.join(" lawan "));
    } else {
      series.append(el("span", "case-caption", "Data lawan belum tercatat"));
    }
    row.append(opponent, score, series);
    return row;
  });
  chart.replaceChildren(legend, ...rows);
}

function renderInsights() {
  byId("report-grid").replaceChildren(...insights.map(item => {
    const card = el("article", "report-card");
    card.append(el("h3", "", item.title), el("p", "", item.body));
    if (item.link) {
      const p = el("p");
      p.append(link(item.link.label, item.link.url));
      card.append(p);
    }
    return card;
  }));
}

function normalize(value) {
  return value.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
}

function filtered() {
  const query = normalize(byId("search").value.trim());
  const source = byId("source").value;
  const patch = byId("patch").value;
  const review = byId("review").value;
  return records.filter(record => {
    const item = reviewIndex.get(record.id);
    const searchable = normalize([record.id, record.start, dateLabel(record.start), record.local, record.youtube, item?.opponent, item?.team, item?.opponentTactic, record.matchStats?.opponent, record.matchStats?.opponentTactic].filter(Boolean).join(" "));
    const coverage = item ? "reviewed" : record.matchStats ? "stats" : "indexed";
    return (!query || searchable.includes(query))
      && (source === "all" || source === "local" && record.local || source === "youtube" && record.youtube || source === "both" && record.local && record.youtube)
      && (patch === "all" || patch === record.patch)
      && (review === "all" || review === coverage);
  });
}

function renderArchive() {
  const entries = filtered();
  const pages = Math.max(1, Math.ceil(entries.length / pageSize));
  state.page = Math.min(state.page, pages - 1);
  const offset = state.page * pageSize;
  const rows = entries.slice(offset, offset + pageSize).map(record => {
    const item = reviewIndex.get(record.id);
    const row = el("tr");
    const when = el("td", "", dateLabel(record.start));
    const opponent = el("td");
    if (item) {
      opponent.append(button(item.opponent, "inline-button", () => {
        renderCase(record.id);
        byId("rekaman").scrollIntoView({ block: "start" });
      }), el("div", "case-meta", item.opponentTactic || item.mode));
    } else if (record.matchStats) {
      opponent.append(link(record.matchStats.opponent, record.matchStats.report || "audit.html#hasil"), el("div", "case-meta", record.matchStats.opponentTactic));
    } else {
      opponent.textContent = "Rekaman " + record.id;
    }
    const result = item ?? record.matchStats;
    const score = el("td", result ? scoreClass(result) : "", result ? displayScore(result) : "—");
    const source = el("td");
    if (record.local) {
      const badge = el("span", "source-label", record.short ? "Lokal · pendek" : "Lokal");
      badge.title = record.local;
      source.append(badge);
    }
    if (record.youtube) source.append(link(record.ytState === "verified" ? "YouTube" : "YouTube · proses", youtube(record.youtube)));
    if (!record.local && !record.youtube && record.matchStats?.report) {
      source.append(link("Cuplikan", record.matchStats.report));
    }
    row.append(when, opponent, score, source, el("td", "", item ? (item.unfinished ? "Dibedah · terhenti" : "Dibedah") : record.matchStats ? "Statistik dicek" : "Terindeks"));
    return row;
  });
  if (!rows.length) {
    const row = el("tr");
    const cell = el("td", "", "Tidak ada rekaman yang cocok dengan filter.");
    cell.colSpan = 5;
    row.append(cell);
    rows.push(row);
  }
  byId("records").replaceChildren(...rows);
  byId("result-count").textContent = entries.length + " dari " + records.length + " rekaman";
  byId("page-label").textContent = entries.length ? "Halaman " + (state.page + 1) + " dari " + pages : "0 hasil";
  byId("prev").disabled = state.page < 1;
  byId("next").disabled = state.page >= pages - 1;
  byId("export").disabled = !entries.length;
}

function csvCell(value) {
  let safe = value == null ? "" : String(value);
  if (/^[+@=\-\t\r]/.test(safe)) safe = "'" + safe;
  return '"' + safe.replaceAll('"', '""') + '"';
}

function downloadCsv() {
  const columns = ["id", "waktu_rekam_wib", "periode_patch", "tim", "lawan", "status", "mode", "taktik_sendiri", "taktik_lawan", "gol_sendiri", "gol_lawan", "tembakan_sendiri", "tembakan_lawan", "tepat_sasaran_sendiri", "tepat_sasaran_lawan", "penguasaan_persen", "file_lokal", "youtube", "status_youtube", "catatan"];
  const lines = [columns, ...filtered().map(record => {
    const reviewed = reviewIndex.get(record.id);
    const item = reviewed ?? record.matchStats;
    return [
      record.id, record.start + "+07:00", record.patch, item?.team, item?.opponent,
      reviewed ? (reviewed.unfinished ? "dibedah_terhenti" : "dibedah") : item ? "statistik_dicek" : "terindeks", item?.mode, item?.ownTactic, item?.opponentTactic,
      item?.score?.[0], item?.score?.[1], item?.shots?.[0], item?.shots?.[1], item?.onTarget?.[0], item?.onTarget?.[1],
      item?.possession, record.local, record.youtube ? youtube(record.youtube) : "", record.ytState, item?.summary
    ];
  })];
  const csv = "\ufeff" + lines.map(row => row.map(csvCell).join(",")).join("\r\n");
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const anchor = link("Unduh CSV", url);
  anchor.download = "gamedesk-arsip.csv";
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 500);
}

byId("filters").addEventListener("submit", event => event.preventDefault());
for (const key of ["search", "source", "patch", "review"]) {
  byId(key).addEventListener(key === "search" ? "input" : "change", () => {
    state.page = 0;
    renderArchive();
  });
}
byId("prev").addEventListener("click", () => { state.page -= 1; renderArchive(); });
byId("next").addEventListener("click", () => { state.page += 1; renderArchive(); });
byId("export").addEventListener("click", downloadCsv);
byId("phase-select").addEventListener("click", event => {
  const phase = event.target.dataset.phase;
  if (phase) choosePlan(state.scenario, phase);
});
renderMetrics();
renderCaseList();
renderLbcResults();
initPlans();
renderInsights();
renderArchive();
