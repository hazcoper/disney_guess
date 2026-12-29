"""Downloads a movie's frames into a folder, and can pick up where it left off.

    movies/<movie id>/movie.json       what was asked for and what is saved
    movies/<movie id>/thumbnail.jpg
    movies/<movie id>/frames/000001.jpg
"""

import difflib
import html
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Callable

from build_catalog import build
from random_frame import FRAME_LINK, SITE, fetch, normalize, resized

log = logging.getLogger(__name__)

WIDTHS = {1280: "1280 px wide", 1920: "1920 px wide", 0: "Original size"}
REQUESTS_PER_SECOND = 3  # the most we ask for
TYPICAL_PER_SECOND = 1.5  # what the image server managed when measured; for estimates
PARALLEL = 3
ATTEMPTS = 3
MAX_FAILURES_IN_A_ROW = 10
SAVE_EVERY = 2  # seconds between updates of movie.json while downloading
SEARCH_RESULTS = 30


class Blocked(Exception):
    """The site refuses automated downloads. Everything stops: retrying makes it worse."""


class LibraryError(Exception):
    """Shown to the user."""


class Missing(Exception):
    """This frame doesn't exist on the site."""


class Site:
    """Polite access to the site: limited speed, and it notices being refused."""

    def __init__(self, get: Callable[[str], bytes] = fetch, per_second: float = REQUESTS_PER_SECOND,
                 retry_wait: float = 3):
        self._get = get
        self.gap = 1 / per_second
        self.retry_wait = retry_wait
        self.lock = threading.Lock()
        self.next_slot = 0.0

    def get(self, url: str) -> bytes:
        for attempt in range(1, ATTEMPTS + 1):
            with self.lock:
                slot = max(self.next_slot, time.monotonic())
                self.next_slot = slot + self.gap
            time.sleep(max(slot - time.monotonic(), 0))
            try:
                data = self._get(url)
            except urllib.error.HTTPError as error:
                if error.code in (401, 403, 429):
                    raise Blocked(f"The site refused the download (error {error.code}).") from error
                if error.code in (404, 410):
                    raise Missing(url) from error
                if attempt == ATTEMPTS:
                    raise
            except OSError:  # timeouts and connection problems
                if attempt == ATTEMPTS:
                    raise
            else:
                if b"<title>Bot Verification</title>" in data[:5000]:
                    raise Blocked("The site is asking for a robot check.")
                return data
            time.sleep(self.retry_wait * attempt)
        raise AssertionError("unreachable")

    def page(self, url: str) -> str:
        return self.get(url).decode("utf-8", "replace")

    def image(self, url: str) -> bytes:
        data = self.get(url)
        if not data.startswith(b"\xff\xd8"):
            raise OSError(f"not a JPEG: {url}")
        return data


def search_site(site: Site, query: str) -> list[dict]:
    """Movies of any studio on the site matching the query, best match first."""
    params = urllib.parse.urlencode({
        "search": query,
        "orderby": "relevance",
        "per_page": SEARCH_RESULTS,
        "_fields": "title,link,jetpack_featured_media_url",
    })
    try:
        posts = json.loads(site.page(f"{SITE}/wp-json/wp/v2/posts?{params}"))
    except Missing:
        return []
    wanted = normalize(query)
    return sorted(build(posts, report=log.debug), reverse=True,
                  key=lambda m: difflib.SequenceMatcher(None, wanted, normalize(m["title"])).ratio())


def saved_movies(root: Path, skip=()) -> list[dict]:
    """The movies in a folder of downloads, as catalog entries, from their movie.json.

    Folders named in `skip` aren't read.
    """
    found = []
    for path in sorted(root.glob("*/movie.json")):
        if path.parent.name in skip:
            continue
        try:
            data = json.loads(path.read_text())
            found.append({"id": path.parent.name, "title": data["title"], "year": data["year"],
                          "link": data["link"], "thumb": data.get("thumb", "")})
        except (OSError, ValueError, KeyError) as error:
            log.warning("Can't read %s: %s", path, error)
    return found


def frame_links(page: str) -> list[tuple[str, int]]:
    """The frames on a gallery page, as (address with {n} for the number, number)."""
    found = []
    for link in dict.fromkeys(FRAME_LINK.findall(page)):
        match = re.match(r"(.*\D)(\d+)(\.jpe?g.*)$", html.unescape(link), re.I)
        if match:
            found.append((f"{match[1]}{{n}}{match[3]}", int(match[2])))
    return found


def read_index(site: Site, link: str) -> tuple[str, int]:
    """Find the address pattern and number of frames from the first and last pages."""
    base = link.rstrip("/")
    page = site.page(base + "/")
    last_page = max(map(int, re.findall(re.escape(base) + r"/page/(\d+)", page)), default=1)
    links = frame_links(page)
    if last_page > 1:
        links += frame_links(site.page(f"{base}/page/{last_page}/"))
    if not links or len({pattern for pattern, _ in links}) != 1 or links[0][1] != 1:
        raise LibraryError("This movie's frames are numbered in a way I don't understand.")
    return links[0][0], max(number for _, number in links)


class Movie:
    """One movie's folder. The saved files are the truth; movie.json describes them."""

    def __init__(self, root: Path, info: dict):
        self.info = info
        self.folder = root / info["id"]
        self.json_path = self.folder / "movie.json"
        self.lock = threading.RLock()
        saved = json.loads(self.json_path.read_text()) if self.json_path.exists() else {}
        self.pattern: str | None = saved.get("frame_url")
        self.total: int | None = saved.get("total_frames")
        self.every: int | None = saved.get("every")
        self.width: int = saved.get("width", 1280)
        self.missing: set[int] = set(saved.get("missing", []))
        self.frames = {int(p.stem) for p in (self.folder / "frames").glob("*.jpg") if p.stem.isdigit()}

    @property
    def thumbnail(self) -> Path:
        return self.folder / "thumbnail.jpg"

    def frame_path(self, number: int) -> Path:
        return self.folder / "frames" / f"{number:06}.jpg"

    def wanted(self) -> list[int]:
        """Every frame asked for that exists: 1, 1+N, 1+2N..."""
        if not self.total or not self.every:
            return []
        return [n for n in range(1, self.total + 1, self.every) if n not in self.missing]

    def to_do(self) -> list[int]:
        with self.lock:
            return [n for n in self.wanted() if n not in self.frames]

    def save(self) -> None:
        with self.lock:
            self.folder.mkdir(parents=True, exist_ok=True)
            data = {
                "id": self.info["id"],
                "title": self.info["title"],
                "year": self.info["year"],
                "link": self.info["link"],
                "thumb": self.info.get("thumb", ""),
                "frame_url": self.pattern,
                "total_frames": self.total,
                "every": self.every,
                "width": self.width,
                "complete": bool(self.every) and not self.to_do(),
                "updated": datetime.now().isoformat(timespec="seconds"),
                "missing": sorted(self.missing),
                "downloaded": sorted(self.frames),
            }
            write_safely(self.json_path, (json.dumps(data, ensure_ascii=False) + "\n").encode())


def write_safely(path: Path, data: bytes) -> None:
    """Never leave a half-written file behind if we're stopped midway."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_bytes(data)
    part.replace(path)


class Library:
    """All movies, and a queue that downloads one movie at a time."""

    def __init__(self, root: Path, catalog: list[dict], site: Site | None = None):
        self.root = root
        self.site = site or Site()
        self.movies = {m["id"]: Movie(root, m) for m in catalog}
        # Movies found by searching the site, kept once their folder exists.
        for info in saved_movies(root, skip=self.movies):
            self.movies[info["id"]] = Movie(root, info)
        self.found: dict[str, dict] = {}  # search results not downloaded yet
        self.lock = threading.RLock()
        self.wake = threading.Condition(self.lock)
        self.queue: list[str] = []
        self.current: str | None = None
        self.stop = threading.Event()
        self.errors: dict[str, str] = {}
        self.blocked = ""
        threading.Thread(target=self._work, daemon=True).start()

    def movie(self, movie_id: str) -> Movie:
        with self.lock:
            if movie_id not in self.movies and movie_id in self.found:
                self.movies[movie_id] = Movie(self.root, self.found[movie_id])
            if movie_id not in self.movies:
                raise LibraryError("Unknown movie")
            return self.movies[movie_id]

    def search(self, query: str) -> list[dict]:
        """Search the whole site, not only the catalog. Results can then be downloaded."""
        query = query.strip() if isinstance(query, str) else ""
        if not query:
            raise LibraryError("Type something to search for")
        try:
            results = search_site(self.site, query)
        except Blocked as error:
            self.blocked = str(error)
            raise LibraryError(str(error)) from error
        except (OSError, ValueError) as error:
            raise LibraryError(f"Couldn't search the site: {error}") from error
        with self.lock:
            for info in results:
                if info["id"] not in self.movies:
                    self.found[info["id"]] = info
        return results

    def index(self, movie_id: str) -> Movie:
        """Look up how many frames a movie has, once."""
        movie = self.movie(movie_id)
        if not movie.total:
            try:
                pattern, total = read_index(self.site, movie.info["link"])
            except Blocked as error:
                self.blocked = str(error)
                raise LibraryError(str(error)) from error
            except (OSError, Missing) as error:
                raise LibraryError(f"Couldn't read the movie's page: {error}") from error
            with movie.lock:
                movie.pattern, movie.total = pattern, total
        return movie

    def start(self, movie_id: str, every: int, width: int) -> None:
        movie = self.movie(movie_id)
        if type(every) is not int or every < 1:
            raise LibraryError("Use a whole number of 1 or more")
        if width not in WIDTHS:
            raise LibraryError("Unknown image size")
        with self.lock:
            if movie_id == self.current or movie_id in self.queue:
                raise LibraryError("This movie is already downloading. Pause it first.")
            if movie.frames and width != movie.width:
                raise LibraryError("This movie's saved frames have another size")
            movie.every, movie.width = every, width
            movie.save()
            self.blocked = ""
            self.errors.pop(movie_id, None)
            self.queue.append(movie_id)
            self.wake.notify()

    def start_many(self, movie_ids: list[str], every: int | None = None, width: int | None = None) -> None:
        """Queue several movies, leaving out any already downloading.

        Without `every` each continues with its own settings. Movies that have
        saved frames always keep their image size.
        """
        with self.lock:
            movies = [self.movie(movie_id) for movie_id in dict.fromkeys(movie_ids)]
            for movie in movies:
                movie_id = movie.info["id"]
                if movie_id == self.current or movie_id in self.queue:
                    continue
                own_size = every is None or movie.frames
                self.start(movie_id, movie.every if every is None else every,
                           movie.width if own_size else width)

    def pause_all(self) -> None:
        with self.lock:
            self.queue.clear()
            if self.current:
                self.stop.set()

    def pause(self, movie_id: str) -> None:
        with self.lock:
            if movie_id in self.queue:
                self.queue.remove(movie_id)
            elif movie_id == self.current:
                self.stop.set()

    def status(self) -> dict:
        with self.lock:
            movies = {}
            for movie_id, m in self.movies.items():
                if not (m.total or m.every or m.frames or movie_id in self.errors):
                    continue
                with m.lock:
                    wanted = m.wanted()
                    movies[movie_id] = {
                        "total": m.total,
                        "every": m.every,
                        "width": m.width,
                        "saved": len(m.frames),
                        "wanted": len(wanted),
                        "done": sum(n in m.frames for n in wanted),
                        "state": "downloading" if movie_id == self.current
                        else "queued" if movie_id in self.queue else "idle",
                        "error": self.errors.get(movie_id, ""),
                    }
            return {"movies": movies, "queue": list(self.queue), "blocked": self.blocked}

    # --- downloading -----------------------------------------------------

    def _work(self) -> None:
        while True:
            with self.lock:
                while not self.queue:
                    self.wake.wait()
                movie_id = self.current = self.queue.pop(0)
                self.stop.clear()
            error = ""
            try:
                self._download(self.index(movie_id))
            except Blocked as problem:
                self.blocked = str(problem)
            except LibraryError as problem:
                error = str(problem)
            except Exception as problem:
                log.exception("Download of %s failed", movie_id)
                error = f"Stopped: {problem}"
            with self.lock:
                self.current = None
                if error and not self.blocked:
                    self.errors[movie_id] = error
                if self.blocked:
                    self.queue.clear()

    def _download(self, movie: Movie) -> None:
        if movie.info["thumb"] and not movie.thumbnail.exists():
            try:
                write_safely(movie.thumbnail, self.site.image(movie.info["thumb"]))
            except (OSError, Missing) as error:
                log.warning("No thumbnail for %s: %s", movie.info["id"], error)

        to_do = iter(movie.to_do())
        lock = threading.Lock()
        problem: list[Exception] = []
        failed_in_a_row = failures = 0

        def fetch_frames() -> None:
            nonlocal failed_in_a_row, failures
            while not self.stop.is_set() and not problem:
                with lock:
                    number = next(to_do, None)
                if number is None:
                    return
                url = movie.pattern.replace("{n}", str(number))
                try:
                    data = self.site.image(resized(url, movie.width) if movie.width else url)
                    write_safely(movie.frame_path(number), data)
                    with movie.lock:
                        movie.frames.add(number)
                    failed_in_a_row = 0
                except Missing:
                    with movie.lock:
                        movie.missing.add(number)
                except OSError as error:
                    log.warning("Frame %s of %s failed: %s", number, movie.info["id"], error)
                    with lock:
                        failures += 1
                        failed_in_a_row += 1
                        if failed_in_a_row >= MAX_FAILURES_IN_A_ROW:
                            problem.append(LibraryError(f"Too many downloads failed in a row: {error}"))
                except Exception as error:
                    problem.append(error)

        try:
            with ThreadPoolExecutor(PARALLEL) as pool:
                running = [pool.submit(fetch_frames) for _ in range(PARALLEL)]
                while not all(r.done() for r in running):
                    self.stop.wait(0.2) if not self.stop.is_set() else time.sleep(0.1)
                    if time.monotonic() - getattr(movie, "saved_at", 0) > SAVE_EVERY:
                        movie.save()
                        movie.saved_at = time.monotonic()
        finally:
            movie.save()
        if problem:
            raise problem[0]
        if failures and not self.stop.is_set():
            raise LibraryError(f"{failures} frames failed. Download again to retry them.")
