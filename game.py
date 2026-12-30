"""Room and round logic. Knows nothing about Flask or sockets."""

import logging
import random
import secrets
import threading
import time
from concurrent.futures import Future
from concurrent.futures import wait as wait_for_all
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

CHARACTERS = list("🦁🐭🧜🐘🧞🦊🤖🐠👸🐻🦌🐉🏹🧸🚗🐼🐸🦀🧚🐯")
CODE_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ"
MAX_PLAYERS = 12
MAX_NAME = 16

# Room settings the host can change: name -> (lowest, highest, default)
SETTINGS = {
    "minPicks": (1, 20, 1),
    "maxPicks": (1, 20, 10),
    "roundSeconds": (5, 120, 30),
    "rounds": (1, 50, 15),
}


class GameError(Exception):
    """A rule was broken; the message is shown to the player."""


def clean_settings(data: dict) -> dict[str, int]:
    """Check settings sent by a browser; missing ones get their default."""
    settings = {}
    for name, (low, high, default) in SETTINGS.items():
        value = data.get(name, default)
        if type(value) is not int or not low <= value <= high:
            raise GameError(f"Use whole numbers from {low} to {high}")
        settings[name] = value
    if settings["minPicks"] > settings["maxPicks"]:
        raise GameError("The fewest movies can't be more than the most")
    return settings


@dataclass
class Timing:
    round: float = 30
    grace: float = 1.5      # for guesses still on their way when time runs out
    preload: float = 8      # longest wait for slow browsers to load the frame
    countdown: float = 3
    reveal: float = 6
    cooldown: float = 1     # after a wrong guess
    max_lag: float = 2      # how far a browser's time may be ahead of ours
    min_loading: float = 6  # so the loading mini game doesn't just flash by
    start_pause: float = 1  # with all frames loaded, before round one
    frame_wait: float = 120  # longest wait for all of a game's frames
    abandoned: float = 60   # stop a game nobody is connected to


@dataclass
class Player:
    name: str
    character: str
    id: str = field(default_factory=lambda: secrets.token_hex(4))
    token: str = field(default_factory=lambda: secrets.token_urlsafe(16))  # secret, for rejoining
    connected: bool = True
    ready: bool = False
    picks: list[str] = field(default_factory=list)
    score: int = 0
    time: float | None = None  # seconds taken this round, once correct
    points: int = 0
    last_wrong: float = float("-inf")


def points_for(seconds: float, round_seconds: float) -> int:
    return round(1000 - 900 * min(max(seconds / round_seconds, 0), 1))


def draw_rounds(picks: list[list[str]], limit: int) -> list[str]:
    """Take picks from each player in turn, without duplicates, then shuffle."""
    piles = [random.sample(p, len(p)) for p in picks]
    random.shuffle(piles)
    drawn: list[str] = []
    while any(piles) and len(drawn) < limit:
        for pile in piles:
            while pile:
                movie = pile.pop()
                if movie not in drawn:
                    drawn.append(movie)
                    break
            if len(drawn) == limit:
                break
    random.shuffle(drawn)
    return drawn


class Room:
    """One game room. Public methods are safe to call from any thread."""

    def __init__(
        self,
        code: str,
        movies: dict[str, dict],
        prepare_frame: Callable[[dict, bool], "Future[Path]"],
        on_change: Callable[["Room"], None] = lambda room: None,
        timing: Timing | None = None,
        is_local: Callable[[str], bool] = lambda movie_id: True,
        local_only: bool = False,
    ):
        self.code = code
        self.movies = movies
        self.prepare_frame = prepare_frame
        self.on_change = on_change
        self.timing = timing or Timing()
        self.lock = threading.RLock()
        self.players: dict[str, Player] = {}  # by token, in joining order
        self.phase = "lobby"
        self.settings = clean_settings({})
        self.is_local = is_local
        self.local_only = local_only  # only movies with saved frames; never use the website
        self.message = ""
        self.last_active = time.monotonic()
        self._clear_round()
        self.number = self.total = self.loaded = 0

    def _clear_round(self) -> None:
        self.answer: str | None = None
        self.frame_path: Path | None = None
        self.frame_token: str | None = None
        self.phase_started = time.monotonic()
        self.preloaded: set[str] = set()
        self.all_preloaded = threading.Event()
        self.round_over = threading.Event()
        for player in self.players.values():
            player.time, player.points = None, 0
            player.last_wrong = float("-inf")

    # --- players ---------------------------------------------------------

    def connected(self) -> list[Player]:
        return [p for p in self.players.values() if p.connected]

    def host(self) -> Player | None:
        return next(iter(self.connected()), None)

    def _clean_profile(self, name: str, character: str, me: Player | None = None) -> tuple[str, str]:
        name = " ".join(str(name).split())[:MAX_NAME]
        if not name:
            raise GameError("Enter a name first")
        others = [p for p in self.players.values() if p is not me]
        if any(p.name.lower() == name.lower() for p in others):
            raise GameError("Someone in this room already has that name")
        free = [c for c in CHARACTERS if c not in {p.character for p in others}]
        if character not in free:
            if me:
                raise GameError("That character is taken")
            character = random.choice(free)
        return name, character

    def join(self, name: str, character: str) -> Player:
        with self.lock:
            if len(self.players) >= MAX_PLAYERS:
                gone = next((p for p in self.players.values() if not p.connected), None)
                if not gone:
                    raise GameError("This room is full")
                del self.players[gone.token]
            player = Player(*self._clean_profile(name, character))
            self.players[player.token] = player
            self._changed()
            return player

    def set_connected(self, player: Player, connected: bool) -> None:
        with self.lock:
            player.connected = connected
            self._changed()

    def leave(self, player: Player) -> None:
        with self.lock:
            self.players.pop(player.token, None)
            self.settle()
            self._changed()

    def settle(self) -> None:
        """Move on if the game was only waiting for someone who has now left."""
        with self.lock:
            self._maybe_start()
            self._check_preloaded()
            self._check_round_over()

    # --- lobby -----------------------------------------------------------

    def _require_lobby(self) -> None:
        if self.phase != "lobby":
            raise GameError("The game has already started")

    def _require_host(self, player: Player) -> None:
        if self.host() is not player:
            raise GameError("Only the host can do that")

    def set_profile(self, player: Player, name: str, character: str) -> None:
        with self.lock:
            self._require_lobby()
            player.name, player.character = self._clean_profile(name, character, player)
            self._changed()

    def set_picks(self, player: Player, picks: list[str]) -> None:
        with self.lock:
            self._require_lobby()
            if player.ready:
                raise GameError("Press Change picks first")
            if not isinstance(picks, list) or not all(
                isinstance(m, str) and m in self.movies for m in picks
            ):
                raise GameError("Unknown movie")
            picks = list(dict.fromkeys(picks))
            most = self.settings["maxPicks"]
            # Removing is always fine: the host may have lowered the maximum.
            if len(picks) > most and len(picks) >= len(player.picks):
                raise GameError(f"You can pick up to {most} movies")
            if self.local_only and any(m not in player.picks and not self.is_local(m) for m in picks):
                raise GameError("That movie has no saved frames")
            if any(m not in player.picks for m in picks) and set(picks) & self._taken_by_others(player):
                raise GameError("Someone else already picked that movie")
            player.picks = picks
            self._changed()

    def _taken_by_others(self, player: Player) -> set[str]:
        """Each movie can be picked by one player only."""
        return {m for p in self.players.values() if p is not player for m in p.picks}

    def set_ready(self, player: Player, ready: bool) -> None:
        with self.lock:
            self._require_lobby()
            if ready:
                self._require_enough_picks(player)
            player.ready = bool(ready)
            self._maybe_start()
            self._changed()

    def _picks_fit(self, player: Player) -> bool:
        return (
            self.settings["minPicks"] <= len(player.picks) <= self.settings["maxPicks"]
            and self._picks_available(player)
        )

    def _picks_available(self, player: Player) -> bool:
        return not self.local_only or all(self.is_local(m) for m in player.picks)

    def _require_enough_picks(self, player: Player) -> None:
        if not self._picks_available(player):
            raise GameError("Remove the movies without saved frames first")
        if not self._picks_fit(player):
            low, high = self.settings["minPicks"], self.settings["maxPicks"]
            wanted = str(low) if low == high else f"{low} to {high}"
            raise GameError(f"Pick {wanted} movies first")

    def apply_settings(self, settings: dict[str, int]) -> None:
        """Use settings from clean_settings()."""
        with self.lock:
            self.settings = settings
            self.timing.round = settings["roundSeconds"]
            self._recheck_ready()

    def set_local_only(self, player: Player, local_only: bool) -> None:
        with self.lock:
            self._require_lobby()
            self._require_host(player)
            self.local_only = bool(local_only)
            self._recheck_ready()

    def _recheck_ready(self) -> None:
        for p in self.players.values():
            p.ready = p.ready and self._picks_fit(p)
        self._changed()

    def change_settings(self, player: Player, settings: dict[str, int]) -> None:
        with self.lock:
            self._require_lobby()
            self._require_host(player)
            self.apply_settings(settings)

    def start_solo(self, player: Player) -> None:
        with self.lock:
            self._require_lobby()
            if self.connected() != [player]:
                raise GameError("The game starts when everyone is ready")
            self._require_enough_picks(player)
            self._start()

    def play_again(self, player: Player) -> None:
        with self.lock:
            self._require_host(player)
            if self.phase != "finished":
                raise GameError("The game isn't over yet")
            self.players = {t: p for t, p in self.players.items() if p.connected}
            for p in self.players.values():
                p.ready, p.picks, p.score = False, [], 0
            self._clear_round()
            self.number = self.total = 0
            self.message = ""
            self.phase = "lobby"
            self._changed()

    def _maybe_start(self) -> None:
        here = self.connected()
        if self.phase == "lobby" and len(here) >= 2 and all(p.ready for p in here):
            self._start()

    def _start(self) -> None:
        rounds = draw_rounds([p.picks for p in self.connected()], self.settings["rounds"])
        self.total = len(rounds)
        self.loaded = 0
        self.phase = "loading"
        threading.Thread(target=self._run, args=(rounds,), daemon=True).start()
        self._changed()

    # --- rounds ----------------------------------------------------------

    def _run(self, rounds: list[str]) -> None:
        try:
            frames = self._load_frames(rounds)
            for number, (movie, path) in enumerate(frames, 1):
                if self._abandoned():
                    break
                self._play_round(number, movie, path)
        except Exception:
            log.exception("Game in room %s crashed", self.code)
            self.message = "Something went wrong, so the game ended early."
        self._enter("finished")

    def _load_frames(self, rounds: list[str]) -> list[tuple[str, Path]]:
        """Get every frame before the first round, leaving out any that fail."""
        started = time.monotonic()
        loading = True

        def one_done(_):
            with self.lock:
                if loading:
                    self.loaded += 1
                    self._changed()

        futures = [(m, self.prepare_frame(self.movies[m], self.local_only)) for m in rounds]
        for _, future in futures:
            future.add_done_callback(one_done)
        wait_for_all([f for _, f in futures], timeout=self.timing.frame_wait)
        spent = time.monotonic() - started
        time.sleep(max(self.timing.min_loading - spent, self.timing.start_pause))

        with self.lock:
            loading = False
            frames = []
            for movie, future in futures:
                if future.done() and not future.exception():
                    frames.append((movie, future.result()))
                else:
                    future.cancel()
                    log.warning("Skipping %s: its frame didn't load", movie)
            if len(frames) < len(rounds):
                self.message = "Some movies were skipped because their frame didn't load."
            self.total = len(frames)
        return frames

    def _play_round(self, number: int, movie: str, path: Path) -> None:
        with self.lock:
            self._clear_round()
            self.number = number
            self.frame_path = path
            self.frame_token = secrets.token_urlsafe(12)
            self.answer = movie
            self._enter("preload")
        self.all_preloaded.wait(self.timing.preload)
        self._enter("countdown")
        time.sleep(self.timing.countdown)
        self._enter("round")
        self.round_over.wait(self.timing.round + self.timing.grace)
        self._enter("reveal")
        time.sleep(self.timing.reveal)

    def _enter(self, phase: str) -> None:
        with self.lock:
            self.phase = phase
            self.phase_started = time.monotonic()
            self._changed()

    def _abandoned(self) -> bool:
        return not self.connected() and time.monotonic() - self.last_active > self.timing.abandoned

    def mark_preloaded(self, player: Player, frame_token: str) -> None:
        with self.lock:
            if self.phase == "preload" and frame_token == self.frame_token:
                self.preloaded.add(player.token)
                self._check_preloaded()

    def _check_preloaded(self) -> None:
        here = self.connected()
        if self.phase == "preload" and here and all(p.token in self.preloaded for p in here):
            self.all_preloaded.set()

    def _check_round_over(self) -> None:
        here = self.connected()
        if self.phase == "round" and here and all(p.time is not None for p in here):
            self.round_over.set()

    def guess(self, player: Player, movie: str, frame_token: str, seconds: float) -> dict:
        """Check a guess. `seconds` is the time measured by the player's browser."""
        with self.lock:
            if self.phase != "round" or frame_token != self.frame_token:
                raise GameError("This round is over")
            if player.time is not None:
                raise GameError("You already got it")
            now = time.monotonic()
            if now - player.last_wrong < self.timing.cooldown:
                raise GameError("Wait a moment before guessing again")
            if movie != self.answer:
                player.last_wrong = now
                return {"correct": False}
            fastest = now - self.phase_started - self.timing.max_lag
            if not isinstance(seconds, (int, float)) or seconds != seconds:
                seconds = self.timing.round
            seconds = min(max(seconds, fastest, 0), self.timing.round)
            first = all(p.time is None or seconds < p.time for p in self.players.values())
            player.time = round(seconds, 2)
            player.points = points_for(seconds, self.timing.round)
            player.score += player.points
            self._check_round_over()
            self._changed()
            return {"correct": True, "time": player.time, "points": player.points, "first": first}

    # --- what browsers see -----------------------------------------------

    def _changed(self) -> None:
        if self.connected():
            self.last_active = time.monotonic()
        self.on_change(self)

    def state_for(self, me: Player) -> dict:
        with self.lock:
            host = self.host()
            since = time.monotonic() - self.phase_started
            state = {
                "code": self.code,
                "phase": self.phase,
                "message": self.message,
                "settings": {**self.settings, "roundSeconds": self.timing.round},
                "cooldown": self.timing.cooldown,
                "localOnly": self.local_only,
                "number": self.number,
                "total": self.total,
                "frame": self.frame_token,
                "hostId": host.id if host else None,
                "players": [
                    {
                        "id": p.id,
                        "name": p.name,
                        "character": p.character,
                        "connected": p.connected,
                        "ready": p.ready,
                        "picks": len(p.picks),
                        "score": p.score,
                        "time": p.time,
                        "points": p.points,
                    }
                    for p in self.players.values()
                ],
                "you": {"id": me.id, "picks": me.picks, "ready": me.ready},
                # Who picked each movie, so nobody picks it again.
                "pickedBy": {m: p.id for p in self.players.values() for m in p.picks}
                if self.phase == "lobby" else {},
            }
            if self.phase == "loading":
                state["loaded"] = self.loaded
            elif self.phase == "countdown":
                state["startsIn"] = max(self.timing.countdown - since, 0)
            elif self.phase == "round":
                state["elapsed"] = since
            elif self.phase == "reveal" and self.answer:
                state["answer"] = self.answer
            return state


class Rooms:
    """All open rooms, by code."""

    def __init__(self, make_room: Callable[[str], Room], max_idle: float = 1800):
        self.make_room = make_room
        self.max_idle = max_idle
        self.rooms: dict[str, Room] = {}
        self.lock = threading.Lock()

    def create(self) -> Room:
        with self.lock:
            now = time.monotonic()
            for code, room in list(self.rooms.items()):
                if not room.connected() and now - room.last_active > self.max_idle:
                    del self.rooms[code]
            while True:
                code = "".join(secrets.choice(CODE_LETTERS) for _ in range(4))
                if code not in self.rooms:
                    break
            self.rooms[code] = self.make_room(code)
            return self.rooms[code]

    def get(self, code: str) -> Room:
        room = self.rooms.get(str(code).strip().upper())
        if not room:
            raise GameError("There's no room with that code")
        return room
