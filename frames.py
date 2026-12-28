"""Finds a random frame of a movie for the game.

Looks in the folder filled by downloader.py first, then among frames saved from
earlier games, and only then on the website.
"""

import io
import logging
import random
import secrets
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageStat

from library import Blocked, LibraryError, Missing, Site, read_index
from random_frame import resized

log = logging.getLogger(__name__)

WIDTH = 1280
FRAMES_PER_MOVIE = 8  # once this many are cached, reuse them instead of downloading
ATTEMPTS = 4
SKIP_START = 0.04  # title cards
SKIP_END = 0.08  # credits
BLOCKED_PAUSE = 3600  # seconds to leave the website alone after it refuses


def is_usable(image: Image.Image) -> bool:
    """Reject near-black and blank frames."""
    stats = ImageStat.Stat(image.convert("L"))
    return stats.mean[0] >= 25 and stats.stddev[0] >= 12


class FrameStore:
    def __init__(self, movies: Path, cache: Path, site: Site | None = None, workers: int = 3):
        self.movies = movies
        self.cache = cache
        self.site = site or Site(retry_wait=1)
        self.indexes: dict[str, tuple[str, int]] = {}
        self.blocked_until = 0.0
        self.pool = ThreadPoolExecutor(workers, thread_name_prefix="frames")

    def prepare(self, movie: dict, local_only: bool = False) -> "Future[Path]":
        """Get a random frame of the movie in the background."""
        return self.pool.submit(self.get, movie, local_only)

    def is_local(self, movie_id: str) -> bool:
        """Whether a frame of this movie is saved here."""
        folders = (self.movies / movie_id / "frames", self.cache / movie_id)
        return any(next(folder.glob("*.jpg"), None) for folder in folders)

    def get(self, movie: dict, local_only: bool = False) -> Path:
        path = self._from_folder(movie)
        if path:
            return path
        cached = list((self.cache / movie["id"]).glob("*.jpg"))
        if len(cached) < FRAMES_PER_MOVIE and not local_only:
            path = self._from_website(movie)
            if path:
                return path
        if cached:
            return random.choice(cached)
        raise LookupError(f"no usable frame for {movie['id']}")

    def _from_folder(self, movie: dict) -> Path | None:
        frames = {
            int(p.stem): p
            for p in (self.movies / movie["id"] / "frames").glob("*.jpg")
            if p.stem.isdigit()
        }
        if not frames:
            return None
        last = max(frames)
        middle = [p for n, p in frames.items() if last * SKIP_START <= n <= last * (1 - SKIP_END)]
        choices = middle or list(frames.values())
        for path in random.sample(choices, min(len(choices), 10)):
            try:
                with Image.open(path) as image:
                    if is_usable(image):
                        return path
            except OSError as error:
                log.warning("Can't read %s: %s", path, error)
        return None

    def _from_website(self, movie: dict) -> Path | None:
        if time.monotonic() < self.blocked_until:
            return None
        try:
            if movie["id"] not in self.indexes:
                self.indexes[movie["id"]] = read_index(self.site, movie["link"])
            pattern, total = self.indexes[movie["id"]]
            for _ in range(ATTEMPTS):
                number = random.randint(1 + int(total * SKIP_START), total - int(total * SKIP_END))
                data = self.site.image(resized(pattern.replace("{n}", str(number)), WIDTH))
                if is_usable(Image.open(io.BytesIO(data))):
                    folder = self.cache / movie["id"]
                    folder.mkdir(parents=True, exist_ok=True)
                    path = folder / f"{secrets.token_hex(8)}.jpg"
                    path.write_bytes(data)
                    return path
        except Blocked as error:
            self.blocked_until = time.monotonic() + BLOCKED_PAUSE
            log.warning("%s Not using the website for an hour.", error)
        except (OSError, LibraryError, Missing) as error:
            log.warning("No frame from the website for %s: %s", movie["id"], error)
        return None
