const { localScreened, youtubeScreened, phases, opponents, events } = window.patternReview;
const { records } = window.matchLab;
const recordById = new Map(records.map(record => [record.id, record]));
const filters = document.querySelector("#pattern-filters");
const sourceSelect = document.querySelector("#pattern-source");
const patchSelect = document.querySelector("#pattern-patch");
const clips = document.querySelector("#pattern-clips");
const status = document.querySelector("#pattern-status");
let activePhase = "";

const dateFormat = new Intl.DateTimeFormat("id-ID", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

function make(tag, className, content) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content) node.textContent = content;
  return node;
}

function recordingTime(seconds) {
  const minutes = String(Math.floor(seconds / 60)).padStart(2, "0");
  const remaining = String(Math.floor(seconds % 60)).padStart(2, "0");
  return minutes + ":" + remaining;
}

function timeRange(event) {
  return recordingTime(event.start) + "–" + recordingTime(event.end);
}

function imagePath(event) {
  return "assets/" + (event.image || "audit/patterns/" + event.id + ".jpg");
}

function videoPath(event) {
  return "assets/" + (event.video || "audit/patterns/" + event.id + ".mp4");
}

function sourceFor(record) {
  return record.local ? "local" : "youtube";
}

function externalLink(text, href) {
  const node = make("a", "", text);
  node.href = href;
  node.target = "_blank";
  node.rel = "noopener";
  return node;
}

function metric(value, label) {
  const node = make("div", "metric");
  node.append(make("strong", "", value), make("span", "", label));
  return node;
}

function sceneCard(event) {
  const record = recordById.get(event.match);
  const phase = phases[event.phase];
  const date = dateFormat.format(new Date(record.start.slice(0, 10) + "T00:00:00Z"));
  const version = record.patch === "v6.2" ? "v6.2" : "pra-v6.2";
  const origin = record.local ? "Lokal" : "YouTube";
  const card = make("article", "film-card report-card");
  card.id = event.id;

  const header = make("div", "event-header");
  header.append(make("p", "kicker", phase));
  const result = make("p", "event-result", event.result);
  result.dataset.result = event.result;
  header.append(result);
  card.append(header, make("h3", "", event.title));
  card.append(make("p", "event-meta", date + " · " + opponents[event.match] + " · " + version));
  card.append(make("p", "event-timing", origin + " " + timeRange(event) + " · Menit " + event.clock));

  const figure = make("figure");
  const frame = make("div", "film-frame");
  const img = make("img");
  img.src = imagePath(event);
  img.width = 960;
  img.height = 540;
  img.loading = "lazy";
  img.alt = event.title;
  frame.append(img);
  const caption = make("figcaption");
  const keys = make("ol", "film-key");
  event.pins.forEach(([x, y, detail], index) => {
    const pin = make("span", "annotation-pin", index + 1);
    pin.style.left = x + "%";
    pin.style.top = y + "%";
    pin.setAttribute("aria-hidden", "true");
    frame.append(pin);
    keys.append(make("li", "", detail));
  });
  caption.append(keys);
  figure.append(frame, caption);
  card.append(figure, make("p", "", event.observation));
  const decision = make("p");
  decision.append(make("strong", "", "Keputusan. "), event.decision);
  card.append(decision);

  const details = make("details", "audit-details");
  const video = make("video");
  video.controls = true;
  video.playsInline = true;
  video.preload = "metadata";
  video.setAttribute("aria-label", "Cuplikan " + event.title);
  details.append(make("summary", "", "Putar cuplikan · " + timeRange(event)), video);
  details.addEventListener("toggle", () => {
    if (details.open && !video.hasAttribute("src")) video.src = videoPath(event);
    if (!details.open) video.pause();
  });
  card.append(details);

  const links = make("div", "event-actions");
  const permalink = make("a", "", "Tautan adegan");
  permalink.href = "#" + event.id;
  links.append(permalink);
  if (record.youtube && record.ytState === "verified") {
    links.append(externalLink("YouTube asli · " + recordingTime(event.start), "https://youtu.be/" + record.youtube + "?t=" + event.start));
  }
  if (record.local) links.append(make("span", "event-meta", "ID rekaman " + record.id));
  card.append(links);

  return { event, record, card };
}

const scenes = events.map(sceneCard);
const matchCount = new Set(events.map(event => event.match)).size;
document.querySelector("#pattern-metrics").append(
  metric(records.length, "entri di arsip"),
  metric(localScreened, "berkas lokal dipindai"),
  metric(youtubeScreened, "YouTube tambahan dipindai"),
  metric(events.length, "adegan diperiksa · " + matchCount + " laga")
);

for (const [id, name] of [["", "Semua fase"], ...Object.entries(phases)]) {
  const button = make("button", "", name);
  button.type = "button";
  button.dataset.phase = id;
  button.setAttribute("aria-controls", clips.id);
  button.addEventListener("click", () => {
    activePhase = id;
    applyFilters();
  });
  filters.append(button);
}

function applyFilters() {
  let visible = 0;
  for (const { event, record, card } of scenes) {
    const when = !activePhase || activePhase === event.phase;
    const source = !sourceSelect.value || sourceSelect.value === sourceFor(record);
    const version = !patchSelect.value || patchSelect.value === record.patch;
    card.hidden = !(when && source && version);
    if (!card.hidden) visible++;
    else card.querySelector("video").pause();
  }
  for (const button of filters.children) button.setAttribute("aria-pressed", String(button.dataset.phase === activePhase));
  status.textContent = visible ? visible + " dari " + events.length + " adegan" : "Tidak ada adegan untuk filter ini.";
}

function revealLinkedScene() {
  const id = window.location.hash.slice(1);
  const scene = scenes.find(({ event }) => event.id === id);
  if (!scene) return;
  if (scene.card.hidden) {
    activePhase = "";
    sourceSelect.value = "";
    patchSelect.value = "";
    applyFilters();
  }
  scene.card.scrollIntoView();
}

sourceSelect.addEventListener("change", applyFilters);
patchSelect.addEventListener("change", applyFilters);
clips.append(...scenes.map(({ card }) => card));
applyFilters();
if (window.location.hash) requestAnimationFrame(revealLinkedScene);
window.addEventListener("hashchange", revealLinkedScene);
