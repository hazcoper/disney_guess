# Guess the Disney movie: plan

A simple online game: friends join a room with a code, each picks a few
movies, and everyone races to name the movie from a single frame.

## Stack
- **Backend:** Flask + Flask-SocketIO, one process, rooms held in memory.
  A restart ends active games.
- **Frontend:** one page of plain HTML/JS with four screens (join, lobby,
  round, results). No build step.
- **Search:** the catalog is sent to the browser once; Fuse.js does the fuzzy
  matching there.
- **HTTPS:** a proxy such as Caddy in front of Flask, or a host with built-in
  HTTPS and WebSocket support.
- **Data:** animationscreencaps.com, through its WordPress API.
  The game offers exactly the movies in `movies/` (filled by `downloader.py`)
  that have frames, read from each `movie.json`. `data/catalog.json` lists the
  Disney movies for the downloader.

## Game flow
1. **Join:** enter a room code, or create a room and choose its settings; pick a name and character
   (both can be changed in the lobby).
2. **Lobby:** pick movies (1-10 unless the host changed it) from a searchable list with name, year and
   thumbnail, then press Ready. Each movie can be picked by one player only: its card shows
   the picker's character, so everyone sees who chose what. Leaving the room frees your picks.
3. **Start:** automatic once everyone (2+ players) is ready. The host can start
   alone. Rounds are drawn evenly from each
   player's picks and shuffled. The server then gets every frame for the game
   while players see the progress and a popcorn-catching mini game (just for fun,
   no points). Movies whose frame fails to load are left out.
4. **Round:** browsers preload the frame, a 3-2-1 countdown runs, the frame
   appears. Players search all the game's movies, with unlimited guesses. The corner
   shows each player as guessing or correct. The screen edges flash red or green
   with a sound for each guess, and the first correct player gets fireworks.
5. **End of round:** everyone is correct or time runs out; the answer and
   scores are shown, then the next round starts.
6. **Results:** final ranking; the host can start a new game in the same room.

## Timing and scoring
- Each browser times itself from the moment the frame is painted and sends the
  elapsed time with the guess, so a slow connection doesn't cost points.
- The server checks the answer. If the reported time is more than 2 seconds
  faster than the server's own clock allows, it is raised to that limit. This
  stops obvious cheating, not a determined cheater.
- A correct answer scores 1000 points at 0 s, falling evenly to 100 when
  the round time runs out.

## Rules and defaults
| Rule | Value |
|---|---|
| Movies per player | 1 to 10 (host can set each from 1 to 20) |
| Round length | 30 seconds (host can set 5 to 120) |
| Rounds per game | up to 15 (host can set 1 to 50) |
| Cooldown after a wrong guess | 1 second |
| Players per room | 12 |

- **Remakes** are separate answers, so the year is always shown.
- **Spoilers:** frame URLs are random, and search during rounds is text only.
- **Frames** skip the start and end of each movie, and near-black or blank
  images are rejected.
- **Disconnects:** refreshing puts you back in your seat, and the game doesn't
  wait for people who left.
- **Local movies only** (host, in the lobby) limits picks to movies with saved
  frames and never uses the website. It starts on if `movies/` has any.
- **Own picks** give a small edge; accepted, since everyone gets it.

## Build order
- [x] 1. Catalog script and frame downloader
- [x] 2. Rooms, lobby and movie picking
- [x] 3. Rounds, timing and scoring
- [ ] 4. Final styling and deployment with HTTPS

## Running it locally
```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py              # http://localhost:5050
```
- Several players on one computer: open a tab for each; every tab is its own player.
- Friends on the same Wi-Fi: add `--host 0.0.0.0` and share your computer's IP address.
- Refresh the movie list: `python3 build_catalog.py`
- Tests: `.venv/bin/pip install pytest`, then `.venv/bin/python -m pytest tests`

## Files
- `app.py`: pages and socket events
- `game.py`: rooms, rounds and scoring
- `frames.py`: frame downloads and cache
- `build_catalog.py`, `random_frame.py`: the site's data
- `templates/`, `static/`: the browser side

## Notes
- The frames are Disney's copyright and the site's terms of use haven't been
  checked. Keep the game private among friends.
