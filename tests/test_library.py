import json
import sys
import time
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from library import Library, LibraryError, Site

INFO = {"id": "film-2000", "title": "Film", "year": 2000, "link": "https://s/film/", "thumb": "https://i0.wp.com/t.jpg"}
JPEG = b"\xff\xd8data"


class FakeSite:
    """A movie with `total` frames, 20 per page."""

    def __init__(self, total=50, delay=0):
        self.total, self.delay, self.asked, self.special = total, delay, [], {}

    def __call__(self, url):
        time.sleep(self.delay)
        if url.startswith("https://s/film/"):
            page = int(url.rstrip("/").rsplit("/", 1)[1]) if "/page/" in url else 1
            last = -(-self.total // 20)
            numbers = range((page - 1) * 20 + 1, min(page * 20, self.total) + 1)
            return "".join([f'<a href="https://s/film/page/{last}">'] + [
                f'<a href="https://i0.wp.com/x/full/film-4k-{n}.jpg?ssl=1">' for n in numbers]).encode()
        if "/full/" not in url:
            return JPEG
        n = int(url.split("film-4k-")[1].split(".")[0])
        self.asked.append(n)
        special = self.special.get(n)
        if isinstance(special, int):
            raise urllib.error.HTTPError(url, special, "no", {}, None)
        return special or JPEG


def library(tmp_path, fake):
    return Library(tmp_path, [INFO], Site(fake, per_second=5000, retry_wait=0))


def finish(lib, timeout=5):
    end = time.monotonic() + timeout
    while lib.current or lib.queue:
        assert time.monotonic() < end
        time.sleep(0.01)
    return lib.status()


def saved(tmp_path):
    return json.loads((tmp_path / "film-2000" / "movie.json").read_text())


def test_decimation_then_more(tmp_path):
    fake = FakeSite(50)
    lib = library(tmp_path, fake)
    lib.start("film-2000", 10, 1280)
    assert finish(lib)["movies"]["film-2000"]["done"] == 5
    folder = tmp_path / "film-2000"
    assert sorted(p.name for p in (folder / "frames").iterdir()) == [
        f"{n:06}.jpg" for n in (1, 11, 21, 31, 41)]
    assert (folder / "thumbnail.jpg").read_bytes() == JPEG
    data = saved(tmp_path)
    assert (data["total_frames"], data["every"], data["complete"]) == (50, 10, True)

    fake.asked.clear()
    lib = library(tmp_path, fake)  # as after a restart
    lib.start("film-2000", 5, 1280)
    finish(lib)
    assert sorted(fake.asked) == [6, 16, 26, 36, 46]  # only the new ones
    assert len(saved(tmp_path)["downloaded"]) == 10


def test_pause_and_resume_after_restart(tmp_path):
    fake = FakeSite(60, delay=0.01)
    lib = library(tmp_path, fake)
    lib.start("film-2000", 1, 1280)
    while len(lib.movies["film-2000"].frames) < 5:
        time.sleep(0.005)
    lib.pause("film-2000")
    finish(lib)
    data = saved(tmp_path)
    assert 5 <= len(data["downloaded"]) < 60 and not data["complete"]
    first = set(data["downloaded"])

    fake.asked.clear()
    lib = library(tmp_path, fake)
    lib.start("film-2000", 1, 1280)
    finish(lib)
    assert set(fake.asked) == set(range(1, 61)) - first
    assert saved(tmp_path)["complete"]


@pytest.mark.parametrize("answer", [403, 429, b"<html><title>Bot Verification</title>"])
def test_stops_when_refused(tmp_path, answer):
    fake = FakeSite(50)
    fake.special = {n: answer for n in range(5, 51)}
    lib = library(tmp_path, fake)
    lib.start("film-2000", 1, 1280)
    status = finish(lib)
    assert status["blocked"] and len(fake.asked) <= 8  # no hammering
    assert saved(tmp_path)["downloaded"][:4] == [1, 2, 3, 4]


def test_missing_and_failing_frames(tmp_path):
    fake = FakeSite(10)
    fake.special = {3: 404, 7: 520, 8: b"<html>oops"}
    lib = library(tmp_path, fake)
    lib.start("film-2000", 1, 1280)
    status = finish(lib)["movies"]["film-2000"]
    assert status["error"].startswith("2 frames failed") and status["done"] == 7
    assert saved(tmp_path)["missing"] == [3]
    fake.special = {}
    lib.start("film-2000", 1, 1280)
    assert finish(lib)["movies"]["film-2000"]["error"] == "" and saved(tmp_path)["complete"]


def test_bad_requests(tmp_path):
    lib = library(tmp_path, FakeSite())
    for args in (("nope", 1, 1280), ("film-2000", 0, 1280), ("film-2000", 1.5, 1280), ("film-2000", 1, 99)):
        with pytest.raises(LibraryError):
            lib.start(*args)


def test_many_at_once(tmp_path):
    fake = FakeSite(50, delay=0.005)
    catalog = [{**INFO, "id": f"film-{n}"} for n in range(4)]
    lib = Library(tmp_path, catalog, Site(fake, per_second=5000, retry_wait=0))
    lib.start("film-0", 25, 1920)
    finish(lib)
    lib.start_many(["film-0", "film-1", "film-2", "film-1"], 10, 1280)
    lib.start_many(["film-1", "film-2"], 1, 1280)  # already on their way: unchanged
    movies = finish(lib)["movies"]
    assert {i: (m["every"], m["width"], m["saved"]) for i, m in movies.items()} == {
        "film-0": (10, 1920, 6), "film-1": (10, 1280, 5), "film-2": (10, 1280, 5)}
    with pytest.raises(LibraryError):
        lib.start_many(["film-3", "nope"], 10, 1280)
    assert not lib.queue and not lib.current  # all or nothing

    lib.start_many(["film-1", "film-2"], 1, 1280)
    lib.pause_all()
    assert not finish(lib)["queue"]
    lib = Library(tmp_path, catalog, Site(fake, per_second=5000, retry_wait=0))  # restarted
    lib.start_many(["film-1", "film-2"])  # continue with their own settings
    movies = finish(lib)["movies"]
    assert movies["film-1"]["saved"] == movies["film-2"]["saved"] == 50


SHREK_POSTS = [
    {"title": {"rendered": "Shrek 2 (2004)"}, "link": "https://s/film/", "jetpack_featured_media_url": ""},
    {"title": {"rendered": "Shrek (2001) [4K]"}, "link": "https://s/shrek-4k/", "jetpack_featured_media_url": ""},
    {"title": {"rendered": "Shrek (2001)"}, "link": "https://s/shrek/", "jetpack_featured_media_url": ""},
    {"title": {"rendered": "Some TV episode"}, "link": "https://s/tv/", "jetpack_featured_media_url": ""},
]


def test_search_the_whole_site_then_download(tmp_path):
    fake = FakeSite(30)
    asked = []

    def site(url):
        if "/wp-json/" in url:
            asked.append(url)
            return json.dumps(SHREK_POSTS).encode()
        return fake(url)

    lib = Library(tmp_path, [INFO], Site(site, per_second=5000, retry_wait=0))
    found = lib.search("shrek")
    assert "categories" not in asked[0]  # every studio, not only Disney
    assert [m["id"] for m in found] == ["shrek-2001", "shrek-2-2004"]  # best match first, no TV
    assert found[0]["link"] == "https://s/shrek-4k/"  # 4K wins
    with pytest.raises(LibraryError):
        lib.search("  ")

    lib.start("shrek-2-2004", 10, 1280)
    finish(lib)
    data = json.loads((tmp_path / "shrek-2-2004" / "movie.json").read_text())
    assert (data["title"], data["year"], len(data["downloaded"])) == ("Shrek 2", 2004, 3)

    lib = Library(tmp_path, [INFO], Site(site, per_second=5000, retry_wait=0))  # as after a restart
    assert lib.status()["movies"]["shrek-2-2004"]["saved"] == 3
    assert "shrek-2001" not in lib.movies  # only searched, never downloaded
