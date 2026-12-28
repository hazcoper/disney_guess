import sys
import time
from concurrent.futures import Future
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from build_catalog import build
from game import CHARACTERS, GameError, Room, Timing, clean_settings, draw_rounds, points_for

MOVIES = {f"m{i}": {"id": f"m{i}"} for i in range(30)}
FAST = dict(round=0.6, grace=0.05, preload=0.1, countdown=0.02, reveal=0.05, cooldown=0.05,
            min_loading=0.02, start_pause=0.01)


def frame_ok(movie, local_only=False):
    future = Future()
    future.set_result(Path(movie["id"]))
    return future


def make_room(prepare=frame_ok, **timing):
    return Room("ABCD", MOVIES, prepare, timing=Timing(**{**FAST, **timing}))


def wait_for(room, phase, timeout=3):
    end = time.monotonic() + timeout
    while room.phase != phase:
        assert time.monotonic() < end, f"stuck in {room.phase}, wanted {phase}"
        time.sleep(0.002)


def two_ready(room, a=("m1",), b=("m1",)):
    ann, bob = room.join("Ann", CHARACTERS[0]), room.join("Bob", CHARACTERS[1])
    room.set_picks(ann, list(a))
    room.set_picks(bob, list(b))
    room.set_ready(ann, True)
    assert room.phase == "lobby"
    room.set_ready(bob, True)
    return ann, bob


def test_points():
    assert [points_for(s, 30) for s in (0, 15, 30, 99)] == [1000, 550, 100, 100]


def test_draw_is_even_and_unique():
    a, b = [f"m{i}" for i in range(10)], [f"m{i}" for i in range(10, 13)]
    drawn = draw_rounds([a, b], 6)
    assert len(set(drawn)) == 6 and len(set(drawn) & set(b)) == 3
    assert sorted(draw_rounds([["m1", "m2"], ["m1"]], 15)) == ["m1", "m2"]


def test_profile_rules():
    room = make_room()
    ann = room.join(" Ann ", CHARACTERS[0])
    assert ann.name == "Ann"
    with pytest.raises(GameError):
        room.join("ann", CHARACTERS[1])
    bob = room.join("Bob", CHARACTERS[0])
    assert bob.character != CHARACTERS[0]
    with pytest.raises(GameError):
        room.set_profile(bob, "Bob", CHARACTERS[0])


def test_pick_rules():
    room = make_room()
    ann = room.join("Ann", "")
    for bad in (["nope"], [f"m{i}" for i in range(11)], None, [{}]):
        with pytest.raises(GameError):
            room.set_picks(ann, bad)
    with pytest.raises(GameError):
        room.set_ready(ann, True)


def test_settings_are_checked():
    assert clean_settings({"rounds": 3})["rounds"] == 3
    for bad in ({"rounds": 0}, {"rounds": "5"}, {"roundSeconds": 5.5}, {"rounds": True},
                {"minPicks": 5, "maxPicks": 4}, {"maxPicks": 21}):
        with pytest.raises(GameError):
            clean_settings(bad)


def test_changing_settings():
    room = make_room()
    ann, bob = room.join("Ann", ""), room.join("Bob", "")
    room.set_picks(ann, ["m1", "m2", "m3", "m4"])
    room.set_ready(ann, True)
    tight = clean_settings({"minPicks": 2, "maxPicks": 2, "roundSeconds": 45})
    with pytest.raises(GameError):
        room.change_settings(bob, tight)
    room.change_settings(ann, tight)
    assert not ann.ready and len(ann.picks) == 4 and room.timing.round == 45
    room.set_picks(ann, ["m1", "m2", "m3"])  # still too many, but going down
    with pytest.raises(GameError):
        room.set_picks(ann, ["m1", "m2", "m5"])
    with pytest.raises(GameError):
        room.set_ready(ann, True)
    room.set_picks(ann, ["m1", "m2"])
    room.set_ready(ann, True)
    room.set_picks(bob, ["m1"])
    with pytest.raises(GameError):
        room.set_ready(bob, True)


def test_local_only():
    asked = []
    def prepare(movie, local_only):
        asked.append((movie["id"], local_only))
        return frame_ok(movie)
    room = Room("ABCD", MOVIES, prepare, timing=Timing(**FAST), is_local=lambda m: m in ("m1", "m2"))
    ann, bob = room.join("Ann", ""), room.join("Bob", "")
    room.set_picks(ann, ["m1", "m5"])
    room.set_ready(ann, True)
    with pytest.raises(GameError):
        room.set_local_only(bob, True)
    room.set_local_only(ann, True)
    assert not ann.ready and ann.picks == ["m1", "m5"]
    for action in (lambda: room.set_ready(ann, True), lambda: room.set_picks(bob, ["m6"])):
        with pytest.raises(GameError):
            action()
    room.set_picks(ann, ["m1"])
    room.set_picks(bob, ["m2"])
    room.set_ready(ann, True)
    room.set_ready(bob, True)
    wait_for(room, "finished", 5)
    assert sorted(asked) == [("m1", True), ("m2", True)]


def test_picks_and_answer_stay_secret():
    room = make_room()
    ann, bob = two_ready(room)
    wait_for(room, "round")
    state = room.state_for(bob)
    ann_view = next(p for p in state["players"] if p["id"] == ann.id)
    assert ann_view["picks"] == 1
    assert "answer" not in state and ann.token not in str(state)
    wait_for(room, "reveal")
    assert room.state_for(bob)["answer"] == "m1"


def test_full_round_scoring():
    room = make_room(cooldown=0.05)
    ann, bob = two_ready(room)
    wait_for(room, "round")
    frame = room.frame_token
    assert room.guess(ann, "m2", frame, 0.1) == {"correct": False}
    with pytest.raises(GameError):
        room.guess(ann, "m1", frame, 0.1)  # still cooling down
    assert room.guess(bob, "m1", frame, 0.3) == {
        "correct": True, "time": 0.3, "points": 550, "first": True}
    time.sleep(0.06)
    assert room.guess(ann, "m1", frame, 0.06)["correct"]
    with pytest.raises(GameError):
        room.guess(ann, "m1", frame, 0.06)
    wait_for(room, "finished", 0.4)  # ended early: everyone was correct
    assert ann.score > bob.score == 550


def test_impossible_time_is_raised():
    room = make_room(max_lag=0.05)
    ann, _ = two_ready(room)
    wait_for(room, "round")
    time.sleep(0.25)
    assert room.guess(ann, "m1", room.frame_token, 0)["time"] >= 0.19
    

def test_round_times_out_and_leaver_is_not_waited_for():
    room = make_room()
    two_ready(room)
    wait_for(room, "finished")

    room = make_room(round=5)
    ann, bob = two_ready(room)
    wait_for(room, "round")
    room.guess(ann, "m1", room.frame_token, 0.1)
    room.set_connected(bob, False)
    room.settle()
    wait_for(room, "finished", 1)


def test_all_frames_load_before_round_one():
    futures = {}
    def prepare(movie, local_only):
        return futures.setdefault(movie["id"], Future())
    room = make_room(prepare)
    ann, _ = two_ready(room, ("m1", "m2"), ("m3",))
    wait_for(room, "loading")
    while len(futures) < 3:
        time.sleep(0.002)
    futures["m1"].set_result(Path("m1"))
    futures["m2"].set_exception(LookupError("no frame"))
    time.sleep(0.1)
    state = room.state_for(ann)
    assert (state["phase"], state["loaded"], state["total"]) == ("loading", 2, 3)
    futures["m3"].set_result(Path("m3"))
    wait_for(room, "round")
    assert room.total == 2 and room.number == 1
    wait_for(room, "finished")


def test_failed_frame_skips_round():
    def prepare(movie, local_only):
        future = Future()
        future.set_exception(LookupError("no frame"))
        return future
    room = make_room(prepare)
    two_ready(room)
    wait_for(room, "finished")
    assert "skipped" in room.message


def test_play_again_resets():
    room = make_room()
    ann, bob = two_ready(room)
    wait_for(room, "finished")
    with pytest.raises(GameError):
        room.play_again(bob)
    room.play_again(ann)
    assert room.phase == "lobby" and not ann.picks and not ann.ready


def test_catalog_merges_4k():
    def post(title, link, thumb=""):
        return {"title": {"rendered": title}, "link": link, "jetpack_featured_media_url": thumb}
    movies = build([
        post("Tarzan (1999)", "hd", "http://x/t.jpg"),
        post("Tarzan (1999) [4K]", "4k"),
        post("Aladdin (1992)", "a92"),
        post("Aladdin (2019)", "a19"),
    ])
    assert [(m["id"], m["link"]) for m in movies] == [
        ("aladdin-1992", "a92"), ("aladdin-2019", "a19"), ("tarzan-1999", "4k")]
    assert movies[2]["thumb"] == "http://x/t.jpg"
