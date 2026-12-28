import io
import random
import sys
import urllib.error
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent.parent))

from frames import FrameStore
from library import Site

MOVIE = {"id": "film-2000", "link": "https://s/film/"}


def jpeg(black=False):
    image = Image.new("L", (32, 32))
    if not black:
        image.putdata([random.randrange(256) for _ in range(1024)])
    out = io.BytesIO()
    image.save(out, "JPEG")
    return out.getvalue()


class Web:
    def __init__(self, refuse=False):
        self.refuse, self.asked = refuse, []

    def __call__(self, url):
        self.asked.append(url)
        if self.refuse:
            raise urllib.error.HTTPError(url, 403, "no", {}, None)
        if url.startswith("https://s/"):
            return "".join(f'<a href="https://i0.wp.com/x/full/f-{n}.jpg?ssl=1">' for n in range(1, 101)).encode()
        return jpeg()


def make(tmp_path, web):
    return FrameStore(tmp_path / "movies", tmp_path / "cache", Site(web, per_second=5000, retry_wait=0))


def save(tmp_path, number, black=False):
    folder = tmp_path / "movies" / "film-2000" / "frames"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{number:06}.jpg").write_bytes(jpeg(black))


def test_folder_comes_first(tmp_path):
    web = Web()
    for n in (1, 50, 60, 100):
        save(tmp_path, n, black=n == 60)
    store = make(tmp_path, web)
    # Not 1 or 100 (titles and credits), nor 60 (black).
    assert {store.get(MOVIE).name for _ in range(20)} == {"000050.jpg"}
    assert not web.asked


def test_website_when_not_in_folder(tmp_path):
    web = Web()
    store = make(tmp_path, web)
    assert store.get(MOVIE).parent == tmp_path / "cache" / "film-2000"
    store.get(MOVIE)
    assert len(web.asked) == 3  # the movie's page is only read once


def test_leaves_website_alone_when_refused(tmp_path):
    web = Web(refuse=True)
    store = make(tmp_path, web)
    for _ in range(3):
        with pytest.raises(LookupError):
            store.get(MOVIE)
    assert len(web.asked) == 1
    save(tmp_path, 5)  # frames added while running are picked up
    assert store.get(MOVIE).name == "000005.jpg"


def test_local_only_never_uses_website(tmp_path):
    web = Web()
    store = make(tmp_path, web)
    assert not store.is_local("film-2000")
    with pytest.raises(LookupError):
        store.get(MOVIE, local_only=True)
    cache = tmp_path / "cache" / "film-2000"
    cache.mkdir(parents=True)
    (cache / "a.jpg").write_bytes(jpeg())
    assert store.is_local("film-2000") and store.get(MOVIE, local_only=True).name == "a.jpg"
    assert not web.asked
