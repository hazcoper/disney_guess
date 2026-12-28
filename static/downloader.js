"use strict";

const $ = (id) => document.getElementById(id);
const KB_PER_FRAME = { 1280: 80, 1920: 160 }; // rough, for the estimate

let movies = [];
let byId = new Map();
let fuse;
let status = { movies: {}, blocked: "" };
let open = null; // the movie shown in the dialog

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}
const number = (n) => n.toLocaleString("en");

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

// --- grid -------------------------------------------------------------------

const cards = new Map();

function buildCards() {
  for (const movie of movies) {
    const picture = movie.thumb
      ? el("img", { alt: "", loading: "lazy", src: movie.thumb })
      : el("span", { className: "blank" });
    const progress = el("span", { className: "progress", hidden: true });
    const card = el("button", { type: "button", className: "movie" }, picture,
      el("span", { className: "label" }, movie.title,
        el("span", { className: "year", textContent: movie.year }), progress));
    card.addEventListener("click", () => openMovie(movie));
    cards.set(movie.id, { card, progress });
  }
}

const started = (id) => Boolean(status.movies[id]?.every);

function showMovies() {
  const query = $("search").value.trim();
  let found = query ? fuse.search(query).map((r) => r.item) : movies;
  if ($("only-saved").checked) found = found.filter((m) => started(m.id));
  $("movies").replaceChildren(...found.map((m) => cards.get(m.id).card));
  $("no-movies").hidden = found.length > 0;
}
$("search").addEventListener("input", showMovies);
$("only-saved").addEventListener("change", showMovies);

function bar({ done, wanted }) {
  const fill = el("i");
  fill.style.width = `${wanted ? (100 * done) / wanted : 0}%`;
  return el("span", { className: `bar ${wanted && done === wanted ? "complete" : ""}` }, fill);
}

function describe(s) {
  if (s.error) return s.error;
  if (s.state === "queued") return "Waiting";
  const counts = s.wanted ? `${number(s.done)} of ${number(s.wanted)}` : "Starting";
  const extra = s.saved > s.done ? `, ${number(s.saved)} saved in all` : "";
  if (s.state === "downloading") return counts;
  return s.done === s.wanted ? `${number(s.saved)} frames saved` : `Paused at ${counts}${extra}`;
}

function render() {
  for (const [id, { progress }] of cards) {
    const s = status.movies[id];
    progress.hidden = !started(id);
    if (!s || progress.hidden) continue;
    progress.className = `progress ${s.error ? "failed" : ""}`;
    progress.replaceChildren(bar(s), describe(s));
  }
  const all = Object.values(status.movies);
  $("summary").textContent = `${number(all.reduce((sum, s) => sum + s.saved, 0))} frames saved`;
  $("blocked").hidden = !status.blocked;
  $("blocked").textContent = `${status.blocked} Everything is paused. Wait a few hours before trying again.`;
  $("active").replaceChildren(...Object.entries(status.movies)
    .filter(([, s]) => s.state !== "idle")
    .sort(([, a], [, b]) => (a.state === "queued") - (b.state === "queued"))
    .map(([id, s]) => {
      const pause = el("button", { type: "button", textContent: s.state === "queued" ? "Cancel" : "Pause" });
      pause.addEventListener("click", () => act(id, "pause"));
      const { title, year } = byId.get(id);
      return el("div", {}, el("span", { className: "name", textContent: `${title} (${year})` }),
        bar(s), el("span", { className: "numbers", textContent: describe(s) }), pause);
    }));
  if (open) renderDialog();
}

async function act(id, action, body = {}) {
  status = await api(`/api/movies/${id}/${action}`, body);
  render();
}

// --- dialog -----------------------------------------------------------------

$("width").append(...CONFIG.widths.map(([value, textContent]) => el("option", { value, textContent })));

async function openMovie(movie) {
  open = movie;
  const s = status.movies[movie.id];
  $("dialog-title").textContent = `${movie.title} (${movie.year})`;
  document.querySelector(".path").textContent = `Saves to ${CONFIG.folder}/${movie.id}`;
  $("every").value = s?.every || 10;
  $("width").value = s?.width ?? 1280;
  $("error").textContent = "";
  $("dialog").showModal();
  renderDialog();
  if (s?.total) return;
  try {
    await act(movie.id, "index");
  } catch (error) {
    if (open === movie) $("error").textContent = error.message;
  }
}

function duration(seconds) {
  if (seconds < 90) return `${Math.max(Math.round(seconds / 5) * 5, 5)} seconds`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} minutes`;
  return `${(seconds / 3600).toFixed(1)} hours`;
}

function renderDialog() {
  const s = status.movies[open.id];
  const every = $("every").valueAsNumber;
  const busy = s && s.state !== "idle";
  $("dialog-total").textContent = s?.total
    ? `${number(s.total)} frames on the site, ${number(s.saved)} saved here`
    : "Counting frames…";
  $("width").disabled = busy || s?.saved > 0; // one size per movie
  $("every").disabled = busy;
  $("submit").disabled = !busy && !(s?.total && every >= 1);
  $("submit").textContent = busy ? "Pause" : s?.saved ? "Continue" : "Download";
  let estimate = "";
  if (s?.total && every >= 1) {
    const wanted = Math.ceil(s.total / every);
    // Exact when continuing with the same choice; otherwise some may be saved already.
    const left = every === s.every ? s.wanted - s.done : wanted;
    const kb = KB_PER_FRAME[$("width").value];
    estimate = left === 0 ? "All of these are saved. Use a smaller number to get more."
      : `${number(left)} frames${every !== s.every && s.saved ? " or fewer" : ""} to download, about ${duration(left / CONFIG.perSecond)}`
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
  const busy = status.movies[open.id]?.state !== "idle";
  $("error").textContent = "";
  try {
    if (busy) await act(open.id, "pause");
    else {
      await act(open.id, "download", { every: $("every").valueAsNumber, width: Number($("width").value) });
      $("dialog").close();
    }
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
  buildCards();
  showMovies();
  poll();
});
