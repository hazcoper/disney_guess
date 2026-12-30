"use strict";

const $ = (id) => document.getElementById(id);
const socket = io();

let movies = [];
let byId = new Map();
let fuse;
let state = null;

/** Create an element; text goes in as text, never as HTML. */
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children);
  return node;
}

function send(name, data = {}) {
  return new Promise((resolve) => socket.emit(name, data, resolve));
}

function showScreen(id) {
  for (const screen of document.querySelectorAll(".screen")) screen.hidden = screen.id !== id;
}

// --- seat: remembered per tab, so a refresh puts you back -------------------

const seat = {
  get: () => JSON.parse(sessionStorage.getItem("seat") || "null"),
  set: (value) => sessionStorage.setItem("seat", JSON.stringify(value)),
  clear: () => sessionStorage.removeItem("seat"),
};

function goToJoin(message = "") {
  seat.clear();
  state = null;
  stopRound();
  minigame.stop();
  $("join-error").textContent = message;
  showScreen("join");
}

async function leave() {
  await send("leave");
  history.replaceState(null, "", "/");
  $("join-code").value = "";
  goToJoin();
}

socket.on("connect", async () => {
  $("offline").hidden = true;
  const saved = seat.get();
  if (!saved) return showScreen("join");
  const result = await send("rejoin", saved);
  if (result.error) goToJoin(result.error);
});
socket.on("disconnect", () => { $("offline").hidden = false; });

// --- characters -------------------------------------------------------------

function characterPicker(container, onPick) {
  const buttons = CONFIG.characters.map((character) => {
    const button = el("button", { type: "button", textContent: character, "aria-label": `Character ${character}` });
    button.addEventListener("click", () => { picker.set(character); onPick?.(character); });
    return button;
  });
  container.append(...buttons);
  const picker = {
    value: null,
    set(character) {
      picker.value = character;
      for (const b of buttons) b.setAttribute("aria-pressed", b.textContent === character);
    },
    disable(taken) {
      for (const b of buttons) b.disabled = taken.includes(b.textContent);
    },
  };
  return picker;
}

// --- join -------------------------------------------------------------------

const joinCharacter = characterPicker($("join-characters"));
joinCharacter.set(
  localStorage.getItem("character") ||
  CONFIG.characters[Math.floor(Math.random() * CONFIG.characters.length)]
);
$("join-name").value = localStorage.getItem("name") || "";
$("join-code").value = new URLSearchParams(location.search).get("room") || "";

async function enterRoom(event, extra = {}) {
  if (!$("join-form").reportValidity()) return;
  const name = $("join-name").value;
  const result = await send(event, { name, character: joinCharacter.value, ...extra });
  $("join-error").textContent = result.error || "";
  if (result.error) return result;
  localStorage.setItem("name", name);
  localStorage.setItem("character", joinCharacter.value);
  seat.set({ code: result.code, token: result.token });
  history.replaceState(null, "", `/?room=${result.code}`);
}
$("join-form").addEventListener("submit", (e) => {
  e.preventDefault();
  if (!$("join-code").value.trim()) {
    $("join-error").textContent = "Enter a room code, or create a new room";
    return;
  }
  enterRoom("join", { code: $("join-code").value });
});
$("create").addEventListener("click", () => {
  if (!$("join-form").reportValidity()) return;
  const defaults = Object.fromEntries(
    Object.entries(CONFIG.settings).map(([name, [, , value]]) => [name, value]));
  openSettings("Create room", defaults, (settings) => enterRoom("create", { settings }));
});

// --- settings dialog: used to create a room, and by the host in the lobby ---

let saveSettings = null;

function openSettings(action, values, onSave) {
  saveSettings = onSave;
  for (const [name, [min, max]] of Object.entries(CONFIG.settings)) {
    Object.assign($("settings-form").elements[name], { min, max, value: values[name] });
  }
  $("settings-save").textContent = action;
  $("settings-error").textContent = "";
  $("settings").showModal();
}
$("settings-cancel").addEventListener("click", () => $("settings").close());
$("settings-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fields = e.target.elements;
  const settings = Object.fromEntries(
    Object.keys(CONFIG.settings).map((name) => [name, fields[name].valueAsNumber]));
  if (settings.minPicks > settings.maxPicks) {
    $("settings-error").textContent = "\"At least\" can't be more than \"At most\"";
    return;
  }
  const result = await saveSettings(settings);
  if (result?.error) $("settings-error").textContent = result.error;
  else $("settings").close();
});

// --- lobby ------------------------------------------------------------------

const cards = new Map();
const profileCharacter = characterPicker($("profile-characters"));
let picks = [];
let lobbyError = "";
let local = null; // ids of movies with saved frames, once loaded

const available = (id) => !state?.localOnly || !local || local.has(id);

/** Which movies have saved frames can change while the game is running. */
async function loadLocal() {
  const response = await fetch("/local.json");
  local = new Set(await response.json());
  if ([...local].some((id) => !byId.has(id))) await loadCatalog();
  filterCards();
  if (state?.phase === "lobby") renderLobby();
}

function buildCards() {
  for (const movie of movies) {
    if (cards.has(movie.id)) continue;
    const picture = movie.thumb
      ? el("img", { src: "", alt: "", loading: "lazy" })
      : el("span", { className: "blank" });
    if (movie.thumb) picture.src = movie.thumb;
    const card = el("button", { type: "button", className: "movie", "aria-pressed": "false" },
      picture,
      el("span", { className: "label" }, movie.title, el("span", { className: "year", textContent: movie.year })));
    card.addEventListener("click", () => togglePick(movie.id));
    cards.set(movie.id, card);
  }
  filterCards();
}

function filterCards() {
  const query = $("pick-search").value.trim();
  const all = query ? fuse.search(query).map((r) => r.item) : movies;
  const found = all.filter((m) => available(m.id));
  $("movies").replaceChildren(...found.map((m) => cards.get(m.id)));
  $("no-movies").hidden = found.length > 0;
  $("no-movies").textContent = !all.length ? "No movies match that search."
    : query ? "No local movies match that search." : "No movies have saved frames yet.";
}
$("pick-search").addEventListener("input", filterCards);

/** The player who picked a movie. Our own picks are ahead of the server while clicking. */
function picker(id) {
  const by = picks.includes(id) ? state.you.id : state?.pickedBy[id];
  return by === state.you.id && !picks.includes(id) ? null : state.players.find((p) => p.id === by);
}
const isTaken = (id) => Boolean(picker(id)) && !picks.includes(id);

async function togglePick(id) {
  if (state?.you.ready || isTaken(id)) return;
  lobbyError = "";
  if (picks.includes(id)) picks = picks.filter((p) => p !== id);
  else if (picks.length < state.settings.maxPicks) picks = [...picks, id];
  else lobbyError = `You can pick up to ${state.settings.maxPicks} movies. Remove one first.`;
  renderPicks();
  if (!lobbyError) await lobbyAction("picks", { picks });
}

async function lobbyAction(name, data) {
  const result = await send(name, data);
  lobbyError = result.error || "";
  // Someone may have picked the same movie a moment earlier: go back to what the server has.
  if (result.error && name === "picks" && state?.phase === "lobby") picks = state.you.picks;
  if (state?.phase === "lobby") renderLobby();
}

function renderPicks() {
  const { minPicks, maxPicks } = state.settings;
  const fits = picks.length >= minPicks && picks.length <= maxPicks && picks.every(available);
  $("pick-count").textContent = `${picks.length} of ${maxPicks}`;
  $("chosen").replaceChildren(...picks.map((id) => {
    const { title } = byId.get(id);
    const chip = el("button", { type: "button", className: available(id) ? "" : "unavailable", textContent: `${title} ✕`, disabled: state.you.ready, "aria-label": `Remove ${title}` });
    chip.addEventListener("click", () => togglePick(id));
    return chip;
  }));
  for (const [id, card] of cards) {
    const taken = isTaken(id);
    card.setAttribute("aria-pressed", picks.includes(id));
    const by = picker(id);
    card.classList.toggle("taken", taken);
    card.title = by ? `Picked by ${by.id === state.you.id ? "you" : by.name}` : "";
    card.querySelector(".picker")?.remove();
    if (by) card.prepend(el("span", { className: "picker", textContent: by.character, "aria-hidden": "true" }));
    card.disabled = state.you.ready || taken;
  }
  $("lobby-note").textContent = lobbyError || lobbyHint();
  $("lobby-note").classList.toggle("error", Boolean(lobbyError));
  $("ready").disabled = !fits;
  $("solo").disabled = !fits;
}

const count = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

function lobbyHint() {
  const { minPicks, maxPicks } = state.settings;
  const gone = picks.filter((id) => !available(id)).length;
  if (gone) return `Remove ${count(gone, "movie")} without saved frames to get ready.`;
  if (picks.length > maxPicks) return `Remove ${count(picks.length - maxPicks, "movie")} to get ready.`;
  if (picks.length < minPicks) return `Pick at least ${count(minPicks - picks.length, "more movie")} to get ready.`;
  const here = state.players.filter((p) => p.connected);
  const waiting = here.filter((p) => !p.ready).length;
  if (here.length < 2) return "Share the room code. The game starts when everyone is ready.";
  if (state.you.ready) return `Waiting for ${count(waiting, "more player")} to be ready.`;
  return "The game starts when everyone is ready. Each movie can be picked by one player.";
}

function renderLobby() {
  const me = state.players.find((p) => p.id === state.you.id);
  const isHost = state.hostId === me.id;
  $("lobby-code").textContent = state.code;
  $("lobby-players").replaceChildren(...state.players.map((p) => playerRow(p,
    !p.connected ? "Away" : p.ready ? "Ready" : `${p.picks} picked`, p.ready)));
  if (!$("profile-form").contains(document.activeElement)) {
    $("profile-name").value = me.name;
    profileCharacter.set(me.character);
  }
  profileCharacter.disable(state.players.filter((p) => p !== me).map((p) => p.character));
  const { minPicks, maxPicks, roundSeconds, rounds } = state.settings;
  $("rules").replaceChildren(...[
    minPicks === maxPicks ? `${count(maxPicks, "movie")} each` : `${minPicks} to ${maxPicks} movies each`,
    `${count(roundSeconds, "second")} per round`,
    `Up to ${count(rounds, "round")}`,
  ].map((text) => el("li", { textContent: text })));
  $("edit-settings").hidden = !isHost;
  $("local-only").checked = state.localOnly;
  $("local-only").disabled = !isHost;
  $("local-note").textContent = state.localOnly
    ? `${local ? count(local.size, "movie") : "Movies"} with saved frames.`
    : "Other movies come from the website, and are skipped if it doesn't respond.";
  $("solo").hidden = state.players.filter((p) => p.connected).length > 1;
  $("ready").hidden = !$("solo").hidden;
  $("ready").textContent = me.ready ? "Change picks" : "I'm ready";
  $("ready").classList.toggle("primary", !me.ready);
  renderPicks();
}

function playerRow(p, status, good) {
  return el("li", { className: `${good ? "good" : ""} ${p.connected ? "" : "away"}` },
    el("span", { className: "face", textContent: p.character }),
    el("span", { className: "who", textContent: p.id === state.you.id ? `${p.name} (you)` : p.name }),
    el("span", { className: "status", textContent: status }));
}

$("local-only").addEventListener("change", (e) => lobbyAction("local_only", { localOnly: e.target.checked }));
$("edit-settings").addEventListener("click", () =>
  openSettings("Save", state.settings, (settings) => send("settings", settings)));
$("ready").addEventListener("click", () => lobbyAction("ready", { ready: !state.you.ready }));
$("solo").addEventListener("click", () => lobbyAction("start_solo"));
$("leave").addEventListener("click", leave);
$("profile-form").addEventListener("submit", (e) => {
  e.preventDefault();
  document.activeElement.blur();
  lobbyAction("profile", { name: $("profile-name").value, character: profileCharacter.value });
});
$("copy-link").addEventListener("click", async (e) => {
  const link = `${location.origin}/?room=${state.code}`;
  try {
    await navigator.clipboard.writeText(link);
    e.target.textContent = "Copied";
    setTimeout(() => { e.target.textContent = "Copy invite link"; }, 1500);
  } catch {
    prompt("Copy this link", link); // the clipboard needs https or localhost
  }
});

// --- loading ----------------------------------------------------------------

function renderLoading() {
  const { loaded, total } = state;
  stopRound();
  $("loading-text").textContent = loaded < total
    ? `${loaded} of ${count(total, "frame")} ready`
    : "All frames ready. Starting…";
  const reel = $("reel");
  if (reel.children.length !== total) {
    reel.replaceChildren(...Array.from({ length: total }, () => el("i")));
  }
  [...reel.children].forEach((cell, i) => cell.classList.toggle("ready", i < loaded));
  minigame.start();
}

// --- round ------------------------------------------------------------------

/** What this browser knows about the current frame. `start` is when it was painted. */
let round = null;

function stopRound() {
  clearInterval(round?.ticker);
  round = null;
}

function newRound(frame) {
  stopRound();
  const img = $("frame");
  img.hidden = true;
  img.src = `/frame/${state.code}/${frame}`;
  round = { frame, start: null, revealing: false, solved: false, loaded: img.decode().catch(() => {}) };
  $("guess-input").value = "";
  $("guess-input").disabled = true;
  setFeedback("");
  hideOptions();
  setTimer(0);
  const current = round;
  round.loaded.then(() => {
    if (round === current) socket.emit("preloaded", { frame });
  });
}

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** Resolves once the browser has painted. Hidden tabs never paint, hence the timeout. */
const painted = () => Promise.race([
  new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
  wait(150),
]);

async function reveal({ delay = 0, elapsed = 0 }) {
  if (round.revealing) return;
  round.revealing = true;
  const current = round;
  const end = performance.now() + delay * 1000;
  for (let left; (left = end - performance.now()) > 0;) {
    curtain(Math.ceil(left / 1000), "count");
    await wait(Math.min(left, left % 1000 || 1000));
    if (round !== current || round.over) return;
  }
  await current.loaded;
  if (round !== current || round.over) return;
  curtain("");
  $("frame").hidden = false;
  await painted();
  if (round !== current || round.over) return;
  round.start = performance.now() - elapsed * 1000;
  round.ticker = setInterval(tick, 100);
  if (!round.solved) {
    $("guess-input").disabled = false;
    $("guess-input").focus();
  }
}

const secondsTaken = () => (performance.now() - round.start) / 1000;

function tick() {
  const seconds = Math.min(secondsTaken(), state.settings.roundSeconds);
  setTimer(seconds);
  if (seconds >= state.settings.roundSeconds) {
    clearInterval(round.ticker);
    $("guess-input").disabled = true;
    hideOptions();
    if (!round.solved) setFeedback("Time's up");
  }
}

function setTimer(seconds) {
  const total = state?.settings.roundSeconds ?? 30;
  $("timer-bar").style.transform = `scaleX(${1 - seconds / total})`;
  $("clock").textContent = `${Math.ceil(total - seconds)} s`;
}

function curtain(text, className = "") {
  $("curtain").textContent = text;
  $("curtain").className = `curtain ${className}`;
  $("curtain").hidden = text === "";
}

function setFeedback(text, className = "") {
  $("feedback").textContent = text;
  $("feedback").className = className;
}

function renderGame() {
  const { phase, frame } = state;
  $("round-label").textContent = state.number ? `Round ${state.number} of ${state.total}` : "";
  if (frame && round?.frame !== frame) newRound(frame);
  const me = state.players.find((p) => p.id === state.you.id);
  if (round && me.time !== null) solved(me.time, me.points);

  if (phase === "preload") {
    curtain("Get ready…");
  } else if (phase === "countdown") {
    reveal({ delay: state.startsIn });
  } else if (phase === "round") {
    reveal({ elapsed: state.elapsed });
  } else if (phase === "reveal") {
    round.over = true;
    clearInterval(round.ticker);
    $("frame").hidden = false;
    $("guess-input").disabled = true;
    hideOptions();
    const movie = byId.get(state.answer);
    curtain(movie ? `${movie.title} (${movie.year})` : state.answer, "answer");
    if (!round.solved) setFeedback("Nobody can win them all");
  }

  const over = phase === "reveal";
  const players = [...state.players].sort((a, b) => b.score - a.score);
  $("game-players").replaceChildren(...players.map((p) => {
    const correct = p.time !== null;
    const status = over ? `${p.score}${p.points ? ` (+${p.points})` : ""}`
      : correct ? `✓ ${p.time.toFixed(1)} s`
      : !p.connected ? "Away"
      : phase === "round" ? "Guessing…" : `${p.score}`;
    return playerRow(p, status, correct);
  }));
}

function solved(time, points) {
  if (round.solved) return;
  round.solved = true;
  $("guess-input").disabled = true;
  hideOptions();
  setFeedback(`Correct in ${time.toFixed(1)} s, +${points} points`, "good");
}

// --- guessing ---------------------------------------------------------------

let options = [];
let selected = 0;

function hideOptions() {
  options = [];
  $("options").hidden = true;
  $("guess-input").setAttribute("aria-expanded", "false");
  $("guess-input").removeAttribute("aria-activedescendant");
}

function renderOptions() {
  $("options").hidden = !options.length;
  $("guess-input").setAttribute("aria-expanded", options.length > 0);
  $("options").replaceChildren(...options.map((movie, i) => {
    const row = el("li", { id: `option-${i}`, role: "option", "aria-selected": i === selected },
      el("span", { textContent: movie.title }),
      el("span", { className: "year", textContent: movie.year }));
    // mousedown, so the input keeps its focus
    row.addEventListener("mousedown", (e) => { e.preventDefault(); guess(movie); });
    return row;
  }));
  if (options.length) {
    $("guess-input").setAttribute("aria-activedescendant", `option-${selected}`);
    $(`option-${selected}`).scrollIntoView({ block: "nearest" });
  } else {
    $("guess-input").removeAttribute("aria-activedescendant");
  }
}

$("guess-input").addEventListener("input", (e) => {
  const query = e.target.value.trim();
  options = query ? fuse.search(query, { limit: 8 }).map((r) => r.item) : [];
  selected = 0;
  renderOptions();
});
$("guess-input").addEventListener("keydown", (e) => {
  if (!options.length || e.isComposing) return;
  if (e.key === "ArrowDown") selected = (selected + 1) % options.length;
  else if (e.key === "ArrowUp") selected = (selected - 1 + options.length) % options.length;
  else if (e.key === "Enter") { e.preventDefault(); return guess(options[selected]); }
  else if (e.key === "Escape") return hideOptions();
  else return;
  e.preventDefault();
  renderOptions();
});

async function guess(movie) {
  const current = round;
  if (!current?.start || current.solved || current.busy) return;
  current.busy = true;
  const seconds = secondsTaken();
  const input = $("guess-input");
  const result = await send("guess", { movie: movie.id, frame: current.frame, seconds });
  if (round !== current) return;
  if (result.correct) {
    solved(result.time, result.points);
    effects.correct();
    if (result.first) {
      setFeedback(`First! Correct in ${result.time.toFixed(1)} s, +${result.points} points`, "good");
      effects.fireworks();
    }
  } else if (!current.solved && !current.over) {
    setFeedback(result.error || `Not ${movie.title} (${movie.year})`, "bad");
    if (result.correct === false) effects.wrong();
    input.value = "";
    hideOptions();
    input.classList.remove("wrong");
    void input.offsetWidth; // restart the animation
    input.classList.add("wrong");
    await wait(state.cooldown * 1000);
    input.classList.remove("wrong");
  }
  current.busy = false;
}

const muteButtons = document.querySelectorAll(".mute");
function renderMute() {
  for (const button of muteButtons) {
    button.textContent = effects.muted ? "Sound off" : "Sound on";
    button.setAttribute("aria-pressed", effects.muted);
  }
}
for (const button of muteButtons) {
  button.addEventListener("click", () => { effects.toggleMute(); renderMute(); });
}
renderMute();

// --- results ----------------------------------------------------------------

function renderResults() {
  stopRound();
  const isHost = state.hostId === state.you.id;
  $("results-note").textContent = state.message;
  $("again").hidden = !isHost;
  $("results-wait").hidden = isHost;
  const players = [...state.players].sort((a, b) => b.score - a.score);
  $("ranking").replaceChildren(...players.map((p) => {
    const place = players.findIndex((other) => other.score === p.score) + 1; // ties share a place
    return el("li", { className: place === 1 && p.score ? "first" : "" },
      el("span", { className: "place", textContent: place }),
      el("span", { className: "face", textContent: p.character }),
      el("span", { className: "who", textContent: p.name }),
      el("span", { className: "score", textContent: p.score.toLocaleString() }));
  }));
}
$("again").addEventListener("click", () => send("play_again"));
$("results-leave").addEventListener("click", leave);

// --- start ------------------------------------------------------------------

function render() {
  if (!state || !movies.length) return;
  // Someone else may have started the game while the host had settings open.
  if (state.phase !== "lobby" && $("settings").open) $("settings").close();
  if (state.phase !== "loading") minigame.stop();
  if (state.phase === "lobby") {
    showScreen("lobby");
    renderLobby();
  } else if (state.phase === "finished") {
    showScreen("results");
    renderResults();
  } else if (state.phase === "loading") {
    showScreen("loading");
    renderLoading();
  } else {
    showScreen("game");
    renderGame();
  }
}

socket.on("state", (next) => {
  // Our own picks are ahead of the server while we're clicking; only take its
  // list when entering the lobby.
  if (next.phase === "lobby" && state?.phase !== "lobby") {
    picks = next.you.picks;
    lobbyError = "";
  }
  const localChanged = next.phase === "lobby"
    && (state?.phase !== "lobby" || state.localOnly !== next.localOnly);
  // Someone may have picked a movie downloaded since this page loaded.
  if (state?.phase === "lobby" && next.phase === "loading") loadCatalog();
  state = next;
  render();
  if (localChanged) loadLocal();
});

/** The catalog grows when the downloader saves movies found by searching the site. */
async function loadCatalog() {
  const list = await (await fetch("/catalog.json")).json();
  movies = list.map((m) => byId.get(m.id) || { ...m, search: `${m.title} ${m.year}` });
  byId = new Map(movies.map((m) => [m.id, m]));
  if (fuse) fuse.setCollection(movies);
  else fuse = new Fuse(movies, { ignoreLocation: true, threshold: 0.35, keys: ["search"] });
  buildCards();
  render();
}
loadCatalog();
