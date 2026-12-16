"use strict";

const { series, players, profiles, candidates } = window.squadAudit;
const byId = id => document.getElementById(id);
const playerMap = new Map(players.map(player => [player.key, player]));
const profileMap = new Map(profiles.map(profile => [profile.id, profile]));
const candidateMap = new Map(candidates.map(candidate => [candidate.name, candidate]));
const formatPair = values => values.join("–");

function el(tag, className, content) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content !== undefined) node.textContent = content;
  return node;
}

function link(label, destination, className = "") {
  const anchor = el("a", className, label);
  anchor.href = destination;
  if (destination.startsWith("https://")) {
    anchor.target = "_blank";
    anchor.rel = "noopener noreferrer";
  }
  return anchor;
}

function button(label, className, action) {
  const node = el("button", className, label);
  node.type = "button";
  node.addEventListener("click", action);
  return node;
}

function entries(items) {
  const list = el("ul", "skill-tags");
  list.append(...items.map(item => el("li", "skill-tag", item)));
  return list;
}

function plays(attack, defence) {
  const info = el("dl", "play-pair");
  for (const [key, value] of [["Menyerang", attack], ["Bertahan", defence]]) {
    const item = el("div");
    item.append(el("dt", "", key), el("dd", "", value));
    info.append(item);
  }
  return info;
}

function seriesResults() {
  const totals = series.reduce((acc, match) => {
    for (const key of ["score", "shots", "target"]) {
      acc[key][0] += match[key][0];
      acc[key][1] += match[key][1];
    }
    return acc;
  }, { score: [0, 0], shots: [0, 0], target: [0, 0] });
  byId("audit-metrics").replaceChildren(...[
    [series.length, "Laga selesai yang dicek"],
    [formatPair(totals.score), "Gol"],
    [formatPair(totals.shots), "Tembakan"],
    [formatPair(totals.target), "Tembakan tepat sasaran"]
  ].map(([value, label]) => {
    const metric = el("div", "metric");
    metric.append(el("strong", "", value), el("span", "", label));
    return metric;
  }));
  for (const match of series) {
    const row = el("tr");
    for (const entry of [match.time, formatPair(match.score), formatPair(match.shots), formatPair(match.target),
      match.possession.map(value => value + "%").join("–"), formatPair(match.crosses)]) {
      row.append(el("td", "", entry));
    }
    byId("series-rows").append(row);
    const proof = el("figure");
    const destination = "assets/audit/" + match.image;
    const anchor = link("", destination);
    const img = el("img");
    img.src = destination;
    img.alt = "Layar Full Time Dortmund melawan Arsenal pukul " + match.time + " WIB";
    img.loading = "lazy";
    img.width = 1280;
    img.height = 720;
    anchor.append(img);
    proof.append(anchor, el("figcaption", "", match.time + " WIB · " + formatPair(match.score)));
    byId("series-proof").append(proof);
  }
}

function selectPlayer(key) {
  const player = playerMap.get(key);
  for (const node of byId("player-list").children) {
    node.setAttribute("aria-pressed", String(node.dataset.player === key));
  }
  const box = byId("player-detail");
  const body = el("div", "audit-card-body");
  body.append(el("p", "kicker", player.slot + " di Game Plan"), el("h3", "audit-card-title", player.name),
    el("p", "case-meta", player.version), plays(player.attack, player.defence));
  const stats = el("dl", "card-stats");
  for (const [name, value] of player.stats) {
    const item = el("div");
    item.append(el("dt", "", name), el("dd", "", value));
    stats.append(item);
  }
  const all = el("details", "audit-details");
  all.append(el("summary", "", "Semua skill bawaan (" + player.skills.length + ")"), entries(player.skills));
  const profileHref = { vandersar: "gk", marcelo: "lb", campbell: "lcb", huijsen: "rcb", hakimi: "rb",
    rice: "dmf", rabiot: "cmf", gullit: "amf", wirtz: "lwf", saka: "rwf", forlan: "cf" }[key];
  const profileLink = link("Profil yang dicari di posisi ini", "#kandidat", "button");
  profileLink.addEventListener("click", () => selectProfile(profileHref));
  const actions = el("div", "source-actions");
  actions.append(profileLink, link("Buka kartu eFHUB", "https://efhub.com/players/" + player.id, "button"));
  body.append(stats, el("h4", "", "Apa yang berguna"), el("p", "", player.usage),
    el("h4", "", "Kaitannya ke skema"), el("p", "", player.recommendation),
    el("h4", "", "Skill yang paling relevan"), entries(player.skillFocus), all, actions);
  box.replaceChildren(body);
}

function selectPlayerFromHash() {
  const key = window.location.hash.startsWith("#kartu-") ? window.location.hash.slice(7) : "";
  if (!playerMap.has(key)) return false;
  selectPlayer(key);
  byId("xi").scrollIntoView();
  return true;
}

function initPlayers() {
  for (const player of players) {
    const option = button("", "case-select roster-select", () => selectPlayer(player.key));
    option.dataset.player = player.key;
    option.append(el("strong", "", player.name), el("span", "roster-position", player.slot),
      el("small", "", player.attack + " · " + player.defence));
    byId("player-list").append(option);
  }
  if (!selectPlayerFromHash()) selectPlayer("huijsen");
  window.addEventListener("hashchange", selectPlayerFromHash);
}

function exampleCard(candidate) {
  const note = el("article", "example-card");
  note.append(el("h5", "", candidate.name), el("p", "case-meta", candidate.version),
    plays(candidate.attack, candidate.defence), entries(candidate.skills),
    el("p", "", candidate.proof), el("p", "", candidate.tradeoff),
    link("Rujukan kartu atau peran", candidate.url));
  return note;
}

function selectProfile(id) {
  const profile = profileMap.get(id);
  const board = byId("profile-lineup");
  for (const option of board.querySelectorAll("[data-profile]")) {
    option.setAttribute("aria-pressed", String(option.dataset.profile === id));
  }
  const panel = el("div", "audit-card-body");
  const cards = el("details", "audit-details");
  const number = profile.current.length + profile.alternatives.length;
  cards.append(el("summary", "", "Contoh kartu dan opsi (" + number + ")"));
  const examples = el("div", "example-list");
  for (const key of profile.current) {
    const player = playerMap.get(key);
    const row = el("article", "example-card");
    const current = link("Lihat audit kartu " + player.name, "#xi");
    current.addEventListener("click", () => selectPlayer(key));
    row.append(el("h5", "", player.name), el("p", "case-meta", "Kartu di XI acuan · " + player.version),
      plays(player.attack, player.defence), entries(player.skillFocus), current);
    examples.append(row);
  }
  for (const name of profile.alternatives) examples.append(exampleCard(candidateMap.get(name)));
  cards.append(examples);
  panel.append(el("p", "kicker", profile.slot), el("h3", "audit-card-title", profile.title),
    plays(profile.attack, profile.defence), el("h4", "", "Tugas"), el("p", "", profile.task),
    el("h4", "", "Cocok dipasangkan dengan"), el("p", "", profile.pair),
    el("h4", "", "Skill inti"), entries(profile.required), el("h4", "", "Skill tambahan"), entries(profile.bonus), cards);
  byId("profile-detail").replaceChildren(panel);
}

function initProfiles() {
  for (const group of [["cf"], ["lwf", "amf", "rwf"], ["cmf", "dmf"], ["lb", "lcb", "rcb", "rb"], ["gk"]]) {
    const row = el("div", "profile-row");
    for (const id of group) {
      const profile = profileMap.get(id);
      const node = button("", "profile-slot", () => selectProfile(id));
      node.dataset.profile = id;
      node.setAttribute("aria-label", profile.slot + " " + profile.label);
      node.append(el("strong", "", profile.slot), el("span", "", profile.label));
      row.append(node);
    }
    byId("profile-lineup").append(row);
  }
  selectProfile("dmf");
}

seriesResults();
initPlayers();
initProfiles();
