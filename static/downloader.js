"use strict";

const $ = (id) => document.getElementById(id);
const KB_PER_FRAME = { 1280: 80, 1920: 160 }; // rough, for the estimate
const TYPICAL_FRAMES = 12000; // for movies whose frames haven't been counted yet
const PLENTY = 30; // more frames than this turns a movie green

let movies = [];
let byId = new Map();
let fuse;
let status = { movies: {}, queue: [], blocked: "" };
let open = null; // ids of the movies the dialog is about
const selected = new Set();

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}
const number = (n) => n.toLocaleString("en");
const count = (n, word) => `${number(n)} ${word}${n === 1 ? "" : "s"}`;
const name = ({ title, year }) => `${title} (${year})`;

async function api(path, body) {
  const response = await fetch(path, body && {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const result = await response.json();
  if (result.error) throw new Error(result.error);
  return result;
}

/** Send a command, then show the new status it returns. */
async function act(path, body = {}) {
  status = await api(path, body);
  render();
}

const isBusy = (id) => (status.movies[id]?.state ?? "idle") !== "idle";
const isStarted = (id) => Boolean(status.movies[id]?.every || status.movies[id]?.saved);
const isUnfinished = (s) => s.state === "idle" && s.every && (!s.wanted || s.done < s.wanted);

// --- pages ------------------------------------------------------------------

function showPage() {
  const page = location.hash === "#downloads" ? "downloads" : "movies";
  for (const id of ["movies", "downloads"]) $(`page-${id}`).hidden = id !== page;
  for (const link of document.querySelectorAll("nav a")) {
    if (link.hash === `#${page}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  scrollTo(0, 0);
}
addEventListener("hashchange", showPage);

// --- movies page ------------------------------------------------------------

const cards = new Map();
let shown = [];

function makeCard(movie) {
  const picture = movie.thumb
    ? el("img", { alt: "", loading: "lazy", src: movie.thumb })
    : el("span", { className: "blank" });
  const progress = el("span", { className: "progress", hidden: true });
  const button = el("button", { type: "button", className: "movie" }, picture,
    el("span", { className: "label" }, movie.title,
      el("span", { className: "year", textContent: movie.year }), progress));
  const tick = el("button", { type: "button", className: "tick", textContent: "✓", ariaLabel: `Select ${name(movie)}` });
  // Once something is selected, the whole card selects.
  button.addEventListener("click", () => (selected.size ? toggle(movie.id) : openDialog([movie.id])));
  tick.addEventListener("click", () => toggle(movie.id));
  cards.set(movie.id, { card: el("div", {}, button, tick), progress, tick });
}

/** Add movies found on the website to the list, so they work like the others. */
function addMovies(list) {
  for (const m of list) {
    if (byId.has(m.id)) continue;
    const movie = { ...m, search: `${m.title} ${m.year}` };
    movies.push(movie);
    byId.set(movie.id, movie);
    fuse.add(movie);
    makeCard(movie);
  }
}

// --- searching the website, for movies that aren't in the list ----------------

let web = { query: "", ids: [], loading: false, error: "" };

async function searchSite() {
  const query = $("search").value.trim();
  if (!query || web.loading) return;
  web = { query, ids: [], loading: true, error: "" };
  showMovies();
  try {
    const found = await api("/api/search", { query });
    addMovies(found);
    if (web.query === query) web.ids = found.map((m) => m.id);
  } catch (error) {
    if (web.query === query) web.error = error.message;
  }
  if (web.query === query) web.loading = false;
  showMovies();
  render();
}

function toggle(id) {
  if (!selected.delete(id)) selected.add(id);
  render();
}

function showMovies() {
  const query = $("search").value.trim();
  shown = query ? fuse.search(query).map((r) => r.item) : movies;
  if ($("only-saved").checked) shown = shown.filter((m) => isStarted(m.id));
  $("movies").replaceChildren(...shown.map((m) => cards.get(m.id).card));
  $("no-movies").hidden = shown.length > 0;
  $("no-movies").textContent = query ? "No movies in the list match. Try searching the website." : "No movies to show.";

  // Website results stay while the search box still says what was searched.
  const searched = query && web.query === query;
  const listed = new Set(shown.map((m) => m.id));
  const extra = searched ? web.ids.filter((id) => !listed.has(id)).map((id) => byId.get(id)) : [];
  $("web-section").hidden = !searched;
  $("web").replaceChildren(...extra.map((m) => cards.get(m.id).card));
  $("web-note").textContent = !searched ? ""
    : web.loading ? "Searching…"
    : web.error || (extra.length ? "" : web.ids.length ? "Nothing more than the movies above." : "Nothing found.");
  $("search-site").disabled = !query || (searched && web.loading);
  shown = [...shown, ...extra];
  $("select-all").disabled = !shown.length;
}
$("search").addEventListener("input", showMovies);
$("search").addEventListener("keydown", (e) => { if (e.key === "Enter") searchSite(); });
$("search-site").addEventListener("click", searchSite);
$("only-saved").addEventListener("change", showMovies);
$("select-all").addEventListener("click", () => { shown.forEach((m) => selected.add(m.id)); render(); });
$("clear").addEventListener("click", () => { selected.clear(); render(); });
$("download-selected").addEventListener("click", () => openDialog([...selected]));

function bar({ done, wanted }) {
  const fill = el("i");
  fill.style.width = `${wanted ? (100 * done) / wanted : 0}%`;
  return el("span", { className: `bar ${wanted && done === wanted ? "complete" : ""}` }, fill);
}

function describe(s) {
  if (s.error) return s.error;
  if (s.state === "queued") return "Waiting";
  const counts = s.wanted ? `${number(s.done)} of ${number(s.wanted)}` : "";
  if (s.state === "downloading") return counts || "Starting";
  if (s.wanted && s.done === s.wanted) return `${count(s.saved, "frame")} saved`;
  return counts ? `Paused at ${counts}` : s.saved ? `${count(s.saved, "frame")} saved` : "Not started";
}

function renderMovies() {
  for (const [id, { card, progress, tick }] of cards) {
    const s = status.movies[id];
    const saved = s?.saved ?? 0;
    const isSelected = selected.has(id);
    card.className = `card ${saved > PLENTY ? "plenty" : saved ? "some" : ""} ${isSelected ? "selected" : ""}`;
    tick.setAttribute("aria-pressed", isSelected);
    progress.hidden = !isStarted(id);
    if (progress.hidden) continue;
    progress.className = `progress ${s.error ? "failed" : ""}`;
    progress.replaceChildren(bar(s), describe(s));
  }
  $("selection").hidden = !selected.size;
  $("selected-count").textContent = `${count(selected.size, "movie")} selected`;
}

// --- downloads page ---------------------------------------------------------

function row(id, label, onClick) {
  const s = status.movies[id];
  const button = el("button", { type: "button", textContent: label });
  button.addEventListener("click", onClick);
  const title = name(byId.get(id));
  button.setAttribute("aria-label", `${label} ${title}`);
  return el("div", {}, el("span", { className: "name", textContent: title, title }), bar(s),
    el("span", { className: `numbers ${s.error ? "failed" : ""}`, textContent: describe(s) }), button);
}

const unfinished = () => movies.map((m) => m.id).filter((id) => status.movies[id] && isUnfinished(status.movies[id]));

function renderDownloads() {
  const current = Object.keys(status.movies).filter((id) => status.movies[id].state === "downloading");
  const active = [...current, ...status.queue];
  $("active").replaceChildren(...active.map((id) =>
    row(id, status.movies[id].state === "queued" ? "Cancel" : "Pause", () => act(`/api/movies/${id}/pause`))));
  $("no-active").hidden = active.length > 0;
  $("pause-all").hidden = !active.length;
  $("badge").hidden = !active.length;
  $("badge").textContent = active.length;
  const rest = unfinished();
  $("unfinished-section").hidden = !rest.length;
  $("unfinished").replaceChildren(...rest.map((id) =>
    row(id, "Continue", () => act("/api/download", { movies: [id] }))));
}
$("pause-all").addEventListener("click", () => act("/api/pause"));
$("continue-all").addEventListener("click", () => act("/api/download", { movies: unfinished() }));

function render() {
  const saved = Object.values(status.movies).reduce((sum, s) => sum + s.saved, 0);
  $("summary").textContent = `${count(saved, "frame")} saved`;
  $("blocked").hidden = !status.blocked;
  $("blocked").textContent = `${status.blocked} Everything is paused. Wait a few hours before trying again.`;
  renderMovies();
  renderDownloads();
  if (open) renderDialog();
}

// --- dialog: settings for one movie or several -------------------------------

$("width").append(...CONFIG.widths.map(([value, textContent]) => el("option", { value, textContent })));

async function openDialog(ids) {
  open = ids;
  const single = ids.length === 1 ? ids[0] : null;
  const s = status.movies[single];
  $("dialog-title").textContent = single ? name(byId.get(single)) : count(ids.length, "movie");
  document.querySelector(".path").textContent = `Saves to ${CONFIG.folder}${single ? `/${single}` : ""}`;
  // Several movies start from the settings used last.
  $("every").value = s?.every || localStorage.getItem("every") || 10;
  $("width").value = s?.saved ? s.width : localStorage.getItem("width") || 1280;
  $("error").textContent = "";
  $("dialog").showModal();
  renderDialog();
  if (!single || s?.total) return;
  try {
    await act(`/api/movies/${single}/index`);
  } catch (error) {
    if (open === ids) $("error").textContent = error.message;
  }
}

function duration(seconds) {
  if (seconds < 90) return `${Math.max(Math.round(seconds / 5) * 5, 5)} seconds`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} minutes`;
  return `${(seconds / 3600).toFixed(1)} hours`;
}

/** Frames still to download for one movie, at 1 in `every`. */
function framesLeft(id, every) {
  const s = status.movies[id];
  // Exact when continuing with the same choice; otherwise some may be saved already.
  if (s?.total && s.every === every) return s.wanted - s.done;
  return Math.ceil((s?.total || TYPICAL_FRAMES) / every);
}

function renderDialog() {
  const every = $("every").valueAsNumber;
  const single = open.length === 1 ? open[0] : null;
  const s = status.movies[single];
  const free = open.filter((id) => !isBusy(id));
  const uncounted = free.filter((id) => !status.movies[id]?.total).length;
  const pausing = single && !free.length;

  const notes = [];
  if (single) {
    notes.push(s?.total ? `${number(s.total)} frames on the site, ${number(s.saved)} saved here` : "Counting frames…");
  } else {
    if (free.length < open.length) notes.push(`${count(open.length - free.length, "movie")} already downloading, left as is.`);
    if (free.some((id) => status.movies[id]?.saved)) notes.push("Movies with saved frames keep their image size.");
  }
  $("dialog-total").textContent = notes.join(" ");
  $("dialog-total").hidden = !notes.length;
  $("width").disabled = pausing || (single && s?.saved > 0); // one size per movie
  $("every").disabled = pausing;
  $("submit").disabled = !pausing && !(every >= 1 && free.length && (!single || s?.total));
  $("submit").textContent = pausing ? "Pause" : single && s?.saved ? "Continue" : "Download";

  let estimate = "";
  if (every >= 1 && free.length && (!single || s?.total)) {
    const left = free.reduce((sum, id) => sum + framesLeft(id, every), 0);
    const kb = KB_PER_FRAME[$("width").value];
    const overlap = single && s.saved && every !== s.every ? " or fewer" : "";
    estimate = left === 0 ? "All of these are saved. Use a smaller number to get more."
      : `${uncounted ? "Roughly " : ""}${count(left, "frame")}${overlap} to download, about ${duration(left / CONFIG.perSecond)}`
        + (kb ? ` and ${number(Math.max(Math.round((left * kb) / 1000), 1))} MB` : "");
  }
  $("estimate").textContent = estimate;
}
$("every").addEventListener("input", renderDialog);
$("width").addEventListener("change", renderDialog);
$("close").addEventListener("click", () => $("dialog").close());
$("dialog").addEventListener("close", () => { open = null; });

$("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("error").textContent = "";
  try {
    if (open.every(isBusy)) return await act(`/api/movies/${open[0]}/pause`);
    const every = $("every").valueAsNumber;
    const width = Number($("width").value);
    await act("/api/download", { movies: open, every, width });
    localStorage.setItem("every", every);
    localStorage.setItem("width", width);
    selected.clear();
    $("dialog").close();
    render();
  } catch (error) {
    $("error").textContent = error.message;
  }
});

// --- start ------------------------------------------------------------------

async function poll() {
  try {
    status = await api("/api/status");
    render();
  } catch { /* the server may be restarting */ }
  setTimeout(poll, 1000);
}

api("/catalog.json").then((list) => {
  movies = list.map((m) => ({ ...m, search: `${m.title} ${m.year}` }));
  byId = new Map(movies.map((m) => [m.id, m]));
  fuse = new Fuse(movies, { ignoreLocation: true, threshold: 0.35, keys: ["search"] });
  movies.forEach(makeCard);
  showMovies();
  showPage();
  poll();
});
