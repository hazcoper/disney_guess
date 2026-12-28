"""Downloads random movie frames and keeps a small cache of them on disk."""

import io
import logging
import random
import secrets
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageStat

from random_frame import fetch, random_frame_url, resized

log = logging.getLogger(__name__)

WIDTH = 1280
FRAMES_PER_MOVIE = 8  # once this many are cached, reuse them instead of downloading
ATTEMPTS = 4
SKIP_START = 0.04
SKIP_END = 0.08


def is_usable(image: Image.Image) -> bool:
    """Reject near-black and blank frames."""
    stats = ImageStat.Stat(image.convert("L"))
    return stats.mean[0] >= 25 and stats.stddev[0] >= 12


class FrameStore:
    def __init__(self, folder: Path, workers: int = 3):
        self.folder = folder
        self.pool = ThreadPoolExecutor(workers, thread_name_prefix="frames")

    def prepare(self, movie: dict) -> "Future[Path]":
        """Get a random frame of the movie in the background."""
        return self.pool.submit(self.get, movie)

    def get(self, movie: dict) -> Path:
        folder = self.folder / movie["id"]
        cached = list(folder.glob("*.jpg"))
        if len(cached) >= FRAMES_PER_MOVIE:
            return random.choice(cached)
        for _ in range(ATTEMPTS):
            try:
                url = random_frame_url(movie["link"], SKIP_START, SKIP_END)
                data = fetch(resized(url, WIDTH))
                if not is_usable(Image.open(io.BytesIO(data))):
                    continue
            except (OSError, LookupError) as error:  # URLError is an OSError
                log.warning("Frame download failed for %s: %s", movie["id"], error)
                continue
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"{secrets.token_hex(8)}.jpg"
            path.write_bytes(data)
            return path
        if cached:
            return random.choice(cached)
        raise LookupError(f"no usable frame for {movie['id']}")
