#!/usr/bin/env python3
"""A page for saving movie frames to a folder: python downloader.py"""

import argparse
import json
import logging
import socket
from pathlib import Path

from flask import Flask, abort, jsonify, render_template, request, send_file

from library import TYPICAL_PER_SECOND, WIDTHS, Library, LibraryError
from random_frame import normalize

ROOT = Path(__file__).parent


def create_app(library: Library) -> Flask:
    app = Flask(__name__)

    @app.errorhandler(LibraryError)
    def show_error(error):
        return jsonify(error=str(error)), 400

    @app.get("/")
    def index():
        return render_template("downloader.html", config={
            "widths": list(WIDTHS.items()),
            "perSecond": TYPICAL_PER_SECOND,
            "folder": str(library.root),
        })

    def entry(info: dict) -> dict:
        movie = library.movies.get(info["id"])
        local = movie and movie.thumbnail.exists()
        return {**{k: info[k] for k in ("id", "title", "year", "thumb")},
                **({"thumb": f"/thumbnail/{info['id']}"} if local else {})}

    @app.get("/catalog.json")
    def catalog():
        movies = sorted(list(library.movies.values()), key=lambda m: (normalize(m.info["title"]), m.info["year"]))
        return jsonify([entry(m.info) for m in movies])

    @app.get("/thumbnail/<movie_id>")
    def thumbnail(movie_id):
        path = library.movie(movie_id).thumbnail
        return send_file(path.resolve()) if path.exists() else abort(404)

    @app.get("/api/status")
    def status():
        return jsonify(library.status())

    # These need a JSON body, which other websites can't send here.
    @app.post("/api/search")
    def search():
        return jsonify([entry(info) for info in library.search(request.get_json().get("query"))])

    @app.post("/api/download")
    def download_many():
        data = request.get_json()
        library.start_many(data["movies"], data.get("every"), data.get("width"))
        return jsonify(library.status())

    @app.post("/api/pause")
    def pause_all():
        request.get_json()
        library.pause_all()
        return jsonify(library.status())

    @app.post("/api/movies/<movie_id>/<action>")
    def act(movie_id, action):
        data = request.get_json()
        if action == "index":
            library.index(movie_id)
        elif action == "download":
            library.start(movie_id, data.get("every"), data.get("width"))
        elif action == "pause":
            library.pause(movie_id)
        else:
            abort(404)
        return jsonify(library.status())

    return app


def network_address() -> str:
    """This computer's address on the local network, for opening the page from a phone."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 80))  # sends nothing; only picks the outgoing interface
            return probe.getsockname()[0]
        except OSError:
            return socket.gethostname()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=ROOT / "movies", help="where to save the movies")
    parser.add_argument("--host", default="0.0.0.0", help="use 127.0.0.1 to allow only this computer")
    parser.add_argument("--port", type=int, default=5070)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    catalog = json.loads((ROOT / "data" / "catalog.json").read_text())
    app = create_app(Library(args.folder.expanduser().resolve(), catalog))
    print(f"Saving to {args.folder}")
    print(f"Open http://localhost:{args.port}")
    if args.host == "0.0.0.0":
        print(f"From other devices: http://{network_address()}:{args.port}")
    app.run(host=args.host, port=args.port, threaded=True)
