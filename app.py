#!/usr/bin/env python3
"""Web server for the game: python app.py [--port 5050]"""

import argparse
import functools
import json
import logging
import os
import threading
import time
from pathlib import Path

from flask import Flask, abort, jsonify, render_template, request, send_file
from flask_socketio import SocketIO

from frames import FrameStore
from game import CHARACTERS, SETTINGS, GameError, Player, Room, Rooms, clean_settings
from library import saved_movies
from random_frame import normalize

ROOT = Path(__file__).parent
LEAVE_GRACE = 5  # seconds a refreshing player has before the game stops waiting for them

log = logging.getLogger(__name__)

app = Flask(__name__)
socketio = SocketIO(app, async_mode="threading")

# Only for thumbnails of movies downloaded before movie.json kept one.
catalog = {m["id"]: m for m in json.loads((ROOT / "data" / "catalog.json").read_text())}
movies: dict[str, dict] = {}  # every movie seen in the downloads folder, by id
frame_store = FrameStore(
    movies=Path(os.environ.get("MOVIES_DIR") or ROOT / "movies"),
    cache=ROOT / "data" / "frames",
)

seats: dict[str, tuple[Room, Player]] = {}  # by socket id
seats_lock = threading.Lock()


def broadcast(room: Room) -> None:
    with seats_lock:
        here = [(sid, player) for sid, (r, player) in seats.items() if r is room]
    for sid, player in here:
        socketio.emit("state", room.state_for(player), to=sid)


def folder_movies() -> list[dict]:
    """The game offers exactly the movies in the downloads folder that have frames.

    Read again on every call, so new downloads appear without a restart.
    """
    for info in saved_movies(frame_store.movies, skip=movies):
        folder = frame_store.movies / info["id"]
        info["thumb"] = (f"/thumbnail/{info['id']}" if (folder / "thumbnail.jpg").exists()
                         else info["thumb"] or catalog.get(info["id"], {}).get("thumb", ""))
        movies.setdefault(info["id"], info)
    here = [m for m in list(movies.values())
            if next((frame_store.movies / m["id"] / "frames").glob("*.jpg"), None)]
    return sorted(here, key=lambda m: (normalize(m["title"]), m["year"]))


def local_movies() -> list[str]:
    return [m["id"] for m in folder_movies()]


def make_room(code: str) -> Room:
    # Only movies with saved frames, never the website.
    return Room(code, movies, frame_store.prepare, broadcast, is_local=frame_store.is_local, local_only=True)


rooms = Rooms(make_room)


# --- pages ---------------------------------------------------------------

@app.get("/")
def index():
    config = {"characters": CHARACTERS, "settings": SETTINGS}
    return render_template("index.html", config=config)


@app.get("/catalog.json")
def catalog_json():
    """Changes as movies are downloaded, so never cached."""
    response = jsonify([{k: m[k] for k in ("id", "title", "year", "thumb")} for m in folder_movies()])
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/thumbnail/<movie_id>")
def thumbnail(movie_id: str):
    path = frame_store.movies / movie_id / "thumbnail.jpg"
    if movie_id not in movies or not path.exists():
        abort(404)
    return send_file(path.resolve(), max_age=86400)


@app.get("/local.json")
def local_json():
    """Movies with saved frames. Changes as movies are added, so never cached."""
    response = jsonify(local_movies())
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/frame/<code>/<token>")
def frame(code: str, token: str):
    try:
        room = rooms.get(code)
    except GameError:
        abort(404)
    with room.lock:
        path = room.frame_path if token == room.frame_token else None
    if not path:
        abort(404)
    response = send_file(path, mimetype="image/jpeg")
    response.headers["Cache-Control"] = "private, max-age=600"
    return response


# --- socket events -------------------------------------------------------

def event(name: str):
    """Register a handler whose return value, or error, goes back to the caller."""
    def decorate(handler):
        @socketio.on(name)
        @functools.wraps(handler)
        def wrapped(data=None):
            try:
                return {"ok": True, **(handler(data if isinstance(data, dict) else {}) or {})}
            except GameError as error:
                return {"error": str(error)}
            except Exception:
                log.exception("Event %s failed", name)
                return {"error": "Something went wrong"}
        return wrapped
    return decorate


def seated() -> tuple[Room, Player]:
    seat = seats.get(request.sid)
    if not seat:
        raise GameError("You're not in a room")
    return seat


def take_seat(room: Room, player: Player) -> dict:
    with seats_lock:
        seats[request.sid] = (room, player)
    room.set_connected(player, True)
    return {"code": room.code, "token": player.token}


def leave_seat() -> None:
    with seats_lock:
        seat = seats.pop(request.sid, None)
    if seat:
        seat[0].leave(seat[1])


@event("create")
def on_create(data):
    settings = clean_settings(data.get("settings") or {})
    leave_seat()
    room = rooms.create()
    room.apply_settings(settings)
    return take_seat(room, room.join(data.get("name", ""), data.get("character", "")))


@event("join")
def on_join(data):
    room = rooms.get(data.get("code", ""))
    leave_seat()
    return take_seat(room, room.join(data.get("name", ""), data.get("character", "")))


@event("rejoin")
def on_rejoin(data):
    room = rooms.get(data.get("code", ""))
    player = room.players.get(str(data.get("token", "")))
    if not player:
        raise GameError("Your seat in that room is gone")
    return take_seat(room, player)


@event("leave")
def on_leave(data):
    leave_seat()


@event("profile")
def on_profile(data):
    room, player = seated()
    room.set_profile(player, data.get("name", ""), data.get("character", ""))


@event("picks")
def on_picks(data):
    room, player = seated()
    room.set_picks(player, data.get("picks"))


@event("ready")
def on_ready(data):
    room, player = seated()
    room.set_ready(player, bool(data.get("ready")))


@event("settings")
def on_settings(data):
    room, player = seated()
    room.change_settings(player, clean_settings(data))


@event("start_solo")
def on_start_solo(data):
    room, player = seated()
    room.start_solo(player)


@event("play_again")
def on_play_again(data):
    room, player = seated()
    room.play_again(player)


@event("preloaded")
def on_preloaded(data):
    room, player = seated()
    room.mark_preloaded(player, data.get("frame"))


@event("guess")
def on_guess(data):
    room, player = seated()
    return room.guess(player, data.get("movie"), data.get("frame"), data.get("seconds"))


@socketio.on("disconnect")
def on_disconnect(*_):
    with seats_lock:
        seat = seats.pop(request.sid, None)
        # The same player may already be back on a new connection.
        if not seat or any(p is seat[1] for _, p in seats.values()):
            return
    room, player = seat
    room.set_connected(player, False)
    time.sleep(LEAVE_GRACE)
    room.settle()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Guess the Disney movie server")
    parser.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to allow other devices")
    parser.add_argument("--port", type=int, default=5050)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    print(f"Playing at http://{'localhost' if args.host == '127.0.0.1' else args.host}:{args.port}")
    socketio.run(app, host=args.host, port=args.port, allow_unsafe_werkzeug=True)
