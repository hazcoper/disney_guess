#!/usr/bin/env python3
"""Build data/catalog.json, the list of movies players can pick and guess."""

import html
import json
import re
import urllib.parse
from pathlib import Path

from random_frame import DISNEY_CATEGORY, SITE, fetch, normalize, resized

CATALOG = Path(__file__).parent / "data" / "catalog.json"
PAGE_SIZE = 100
THUMB_WIDTH = 320


def fetch_posts() -> list[dict]:
    posts, page = [], 1
    while True:
        params = urllib.parse.urlencode({
            "categories[terms]": DISNEY_CATEGORY,
            "categories[include_children]": "true",
            "per_page": PAGE_SIZE,
            "page": page,
            "_fields": "title,link,jetpack_featured_media_url",
        })
        batch = json.loads(fetch(f"{SITE}/wp-json/wp/v2/posts?{params}"))
        posts += batch
        if len(batch) < PAGE_SIZE:
            return posts
        page += 1


def build(posts: list[dict], report=print) -> list[dict]:
    """Turn posts into movies, merging HD and 4K versions (4K wins)."""
    movies: dict[str, dict] = {}
    for post in posts:
        raw = html.unescape(post["title"]["rendered"])
        year = re.search(r"\((\d{4})\)", raw)
        if not year:
            report(f"Skipped, no year: {raw}")
            continue
        movie_id = f"{normalize(raw).replace(' ', '-')}-{year[1]}"
        is_4k = "[4k]" in raw.lower()
        known = movies.get(movie_id)
        thumb = post.get("jetpack_featured_media_url") or ""
        if known and (known["is_4k"] or not is_4k):
            known["thumb"] = known["thumb"] or (thumb and resized(thumb, THUMB_WIDTH))
            continue
        movies[movie_id] = {
            "id": movie_id,
            "title": re.sub(r"\s*(\[.*?\]|\(\d{4}\))", "", raw).strip(),
            "year": int(year[1]),
            "link": post["link"],
            "thumb": resized(thumb, THUMB_WIDTH) if thumb else (known or {}).get("thumb", ""),
            "is_4k": is_4k,
        }
    for movie in movies.values():
        del movie["is_4k"]
    return sorted(movies.values(), key=lambda m: (normalize(m["title"]), m["year"]))


def main() -> None:
    posts = fetch_posts()
    movies = build(posts)
    CATALOG.parent.mkdir(exist_ok=True)
    CATALOG.write_text(json.dumps(movies, indent=1, ensure_ascii=False) + "\n")
    print(f"{len(movies)} movies from {len(posts)} posts -> {CATALOG}")


if __name__ == "__main__":
    main()
