#!/usr/bin/env python3
"""Grab a random frame of a Disney movie from animationscreencaps.com.

    python3 random_frame.py hercules
    python3 random_frame.py "toy story 5" --open
"""

import argparse
import difflib
import html
import json
import random
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SITE = "https://animationscreencaps.com"
DISNEY_CATEGORY = 156  # /category/disney/
USER_AGENT = "random-frame/0.1"
FRAME_LINK = re.compile(r'href="(https?://[^"]*/full/[^"]+\.jpe?g[^"]*)"', re.I)


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def normalize(title: str) -> str:
    """'The Lion King (1994) [4K]' -> 'lion king'"""
    title = re.sub(r"\[.*?\]|\(\d{4}\)", "", title.lower().replace("’", "'"))
    title = re.sub(r"[^\w\s]", "", title)
    return re.sub(r"^(the|a|an)\s+", "", " ".join(title.split()))


def search_movies(query: str) -> list[dict]:
    """Return Disney movies matching the query as {title, link}, best match first."""
    params = urllib.parse.urlencode({
        "search": query,
        "categories[terms]": DISNEY_CATEGORY,
        "categories[include_children]": "true",
        "orderby": "relevance",
        "per_page": 20,
        "_fields": "title,link",
    })
    posts = json.loads(fetch(f"{SITE}/wp-json/wp/v2/posts?{params}"))
    movies = [
        {"title": html.unescape(p["title"]["rendered"]), "link": p["link"]}
        for p in posts
    ]
    # The site's own ranking puts "Mufasa: The Lion King" first for "lion king".
    # Ties (remakes, 4K versions) keep the site's order.
    wanted = normalize(query)
    return sorted(
        movies,
        key=lambda m: difflib.SequenceMatcher(None, wanted, normalize(m["title"])).ratio(),
        reverse=True,
    )


def random_frame_url(movie_link: str, skip_start: float = 0, skip_end: float = 0) -> str:
    """Pick a random gallery page of the movie, then a random frame on it.

    skip_start and skip_end are the fractions of the movie to leave out, for
    avoiding title cards and credits.
    """
    base = movie_link.rstrip("/")
    page = fetch(base + "/").decode("utf-8", "replace")
    page_numbers = re.findall(re.escape(base) + r"/page/(\d+)", page)
    last_page = max(map(int, page_numbers), default=1)

    number = random.randint(1 + int(last_page * skip_start), last_page - int(last_page * skip_end))
    if number > 1:
        page = fetch(f"{base}/page/{number}/").decode("utf-8", "replace")

    frames = sorted(set(FRAME_LINK.findall(page)))
    if not frames:
        raise LookupError(f"no frames found on page {number} of {movie_link}")
    return html.unescape(random.choice(frames))


def resized(url: str, width: int) -> str:
    """Ask the i0.wp.com image proxy for a smaller version; other URLs are unchanged."""
    parts = urllib.parse.urlsplit(url)
    if not parts.netloc.endswith(".wp.com"):
        return url
    return parts._replace(query=urllib.parse.urlencode({"ssl": 1, "w": width})).geturl()


def download(url: str, width: int, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / Path(urllib.parse.urlsplit(url).path).name
    path.write_bytes(fetch(resized(url, width)))
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("movie", help="movie title to search for")
    parser.add_argument("--width", type=int, default=1280, help="image width in pixels")
    parser.add_argument("--out", type=Path, default=Path("frames"), help="output folder")
    parser.add_argument("--open", action="store_true", help="open the image (macOS)")
    args = parser.parse_args()

    try:
        movies = search_movies(args.movie)
        if not movies:
            sys.exit(f"No Disney movie found for {args.movie!r}")
        movie = movies[0]
        print(f"Movie: {movie['title']}")
        if len(movies) > 1:
            print("Other matches: " + ", ".join(m["title"] for m in movies[1:]))
        path = download(random_frame_url(movie["link"]), args.width, args.out)
    except (urllib.error.URLError, TimeoutError, LookupError) as error:
        sys.exit(f"Failed: {error}")

    print(f"Frame: {path}")
    if args.open:
        subprocess.run(["open", str(path)], check=False)


if __name__ == "__main__":
    main()
