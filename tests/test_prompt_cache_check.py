"""Typed in the panel: is the cache up to date? A short list of wordings, and only that question."""
from dataclasses import replace

import pytest

from synapse.prompts import reader
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, Known

ONE, TWO, THREE = "/obj/sand/filecache1", "/obj/sand/Pebbles", "/obj/water/filecache1"
SOLO = World(things=(Known(ONE, "filecache", NODE), Known("/obj/sand/grid1", "grid", NODE)), caches=(ONE,))
MANY = replace(SOLO, things=(*SOLO.things, Known(TWO, "filecache", NODE), Known(THREE, "filecache", NODE)),
               caches=(ONE, TWO, THREE))


def asked(line, world):
    got = reader.read(line, world)
    if got.action != "cache_check":
        return None
    assert got.route == reader.ACT and reader.risk(got) == reader.LOOK and reader.might(line)
    return got.values["nodes"]


@pytest.mark.parametrize("line", [
    "is the cache up to date?", "Is the cache up to date", "is the cache still up to date?", "is my sim cache up-to-date?",
    "is the cache out of date?", "is the file cache stale?", "is the cache outdated?", "is the cache still valid?",
    "is the cache still good?", "does the cache still match the scene?", "check if the cache is up to date",
    "can you check whether the cache is out of date?", "please tell me if the cache is still up to date",
    "cache up to date?", "are my caches up to date?", "are all the caches up to date?", "are any of my caches stale?",
    "which caches are out of date?", "which of the caches are stale?", "is the cache up to date with the scene?",
    "is the cache current?", "is my cache uptodate?", "is the cache upto date?",
])
def test_each_plain_wording_checks_every_cache_when_none_is_named(line):
    assert asked(line, SOLO) == (ONE,)
    assert asked(line, MANY) == (ONE, TWO, THREE)


@pytest.mark.parametrize("line, nodes", [
    ("is pebbles up to date?", (TWO,)), ("is the Pebbles cache stale?", (TWO,)),
    ("is /obj/water/filecache1 up to date?", (THREE,)), ("is the cache on /obj/sand/Pebbles still valid?", (TWO,)),
    ("is the cache for pebbles up to date?", (TWO,)),
    ("is filecache1 out of date?", (ONE, THREE)),              # two have that name: both, never one of them
    ("/obj/sand/filecache1 up to date?", (ONE,)), ("does Pebbles still match the scene?", (TWO,)),
])
def test_a_name_or_path_checks_that_cache(line, nodes):
    assert asked(line, MANY) == nodes


def test_this_cache_is_the_selected_one_and_the_cache_is_not():
    picked = replace(MANY, selection=(TWO, "/obj/sand/grid1"))
    assert asked("is this cache up to date?", picked) == (TWO,)
    assert asked("is the selected cache stale?", picked) == (TWO,)
    assert asked("is the cache up to date?", picked) == (ONE, TWO, THREE)
    assert asked("is this cache up to date?", MANY) == (ONE, TWO, THREE)
    assert asked("is that cache up to date?", picked) == (ONE, TWO, THREE)      # "that" may be one just talked about
    for world in (SOLO, MANY, replace(MANY, selection=("/obj/sand/grid1",))):
        assert asked("is the selected cache up to date?", world) is None


@pytest.mark.parametrize("line", [
    "is the sim up to date?", "is synapse up to date?", "is everything up to date?", "is houdini up to date?",
    "is the texture cache up to date?", "is the viewport cache stale?", "is grid1 up to date?",
    "is /obj/sand/grid1 up to date?", "is /obj/gone/filecache1 up to date?", "is the smoke cache up to date?",
    "why is the cache out of date?", "is the cache up to date and if not recache it", "if the cache is out of date, recache it",
    "is the cache up to date? if not, write it again", "make sure the cache is up to date", "bring the cache up to date",
    "the cache is up to date", "the cache is out of date", "cache up to date", "is the cache out of date because of the grid?",
    "how do i know if the cache is up to date?", "would the cache still be valid if i change the seed?",
    "is the cache up to date for frame 40?", "is the cache not up to date?", "are pebbles and filecache1 up to date?",
    "he asked \"is the cache up to date?\"", "don't check if the cache is up to date", "is the cache good?",
    "does the cache match the scene scale?", "what does up to date mean?", "was the cache up to date yesterday?",
    "let me know if the cache is out of date",
])
@pytest.mark.parametrize("world", [SOLO, MANY])
def test_a_line_that_only_looks_like_it_is_not_answered(line, world):
    assert asked(line, world) is None


def test_no_cache_in_the_scene_goes_to_the_model():
    assert asked("is the cache up to date?", replace(SOLO, caches=())) is None


def test_a_scene_not_read_whole_is_said():
    got = reader.read("is the cache up to date?", replace(MANY, read=False))
    assert got.route == reader.ACT and got.values["partly"] is True
    assert reader.read("is pebbles up to date?", replace(MANY, read=False)).values["partly"] is True
    assert "partly" not in reader.read("is /obj/sand/Pebbles up to date?", replace(MANY, read=False)).values


# -- the reply -------------------------------------------------------------------------------

def _checks(monkeypatch, says):
    from synapse.sims import cache_control as C

    def check(path, *, hou_module=None):
        if isinstance(says[path], Exception):
            raise says[path]
        return {"ok": True, "state": "x", "says": says[path]}
    monkeypatch.setattr(C, "check", check)
    monkeypatch.setattr(C, "writing", lambda: ())
    return C


def test_every_cache_is_named_and_one_unread_does_not_hide_the_rest(monkeypatch):
    C = _checks(monkeypatch, {ONE: ONE + ": Up to date.", TWO: ValueError("bad parm"), THREE: "I can only cache SOPs."})
    lines = C.check_each((ONE, TWO, THREE))["says"].splitlines()
    assert [line.split(":")[0] for line in lines] == [ONE, TWO, THREE]
    assert "Can't tell" in lines[1] and "bad parm" in lines[1]


def test_a_cache_being_written_is_not_judged(monkeypatch):
    C = _checks(monkeypatch, {ONE: AssertionError("judged")})
    monkeypatch.setattr(C, "writing", lambda: (ONE,))
    monkeypatch.setattr(C, "status", lambda path: {"says": path + " is caching: 3 of 24 frames."})
    out = C.check_each((ONE,))
    assert "still being written" in out["says"] and "3 of 24" in out["says"] and "judged" not in out["says"]


def test_a_long_list_stops_and_names_what_it_left(monkeypatch):
    C = _checks(monkeypatch, {p: p + ": Up to date." for p in (ONE, TWO, THREE)})
    now = iter((0.0, 4.0, 9.0, 9.0))
    out = C.check_each((ONE, TWO, THREE), clock=lambda: next(now))
    assert out["not_checked"] == [THREE] and "Not checked" in out["says"] and THREE in out["says"].splitlines()[-1]
    now = iter((0.0, 60.0, 60.0))
    assert len(C.check_each((ONE, TWO), clock=lambda: next(now))["caches"]) == 1      # the first is always checked
