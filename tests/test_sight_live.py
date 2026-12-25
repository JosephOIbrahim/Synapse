"""The shot in the receipt: which network is read, when it is not, and what is said."""
from __future__ import annotations

import re
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "python"), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from synapse.panel import look  # noqa: E402
from synapse.sight import live, shot, words  # noqa: E402
from synapse.sight.shot import Light, Shot, Thing  # noqa: E402
from test_worker_round_cap import claude_worker_module  # noqa: E402,F401


def thing(path, material="bound", view="in", **more):
    return Thing(path, 1, material, view=view, **more)


FULL = Shot(
    things=(thing("/set/chair", "bare"), thing("/set/crate", view="clipped", cut="near"), thing("/set/lamp", view="out"),
            thing("/b/door/geo"), thing("/a/door/geo", "broken", why="/mtl/x")),
    lights=(Light("/lights/key", "RectLight", True, aims="/set/chair"), Light("/lights/rim", "RectLight", True, misses=True),
            Light("/lights/dome", "DomeLight", untouched=True)),
    stand_ins=(("/set/lamp", "box"), ("/set/tree", "unloaded")), camera="/cameras/hero", cameras=("/cameras/hero",))


def test_the_lines_state_what_the_scene_holds():
    assert words.shot_lines(FULL) == (
        '6 objects, 5 checked. No material on "chair"; a material that does not work on "a/door/geo".',
        '/cameras/hero sees 4 of the 5 checked. Cut by near clipping: "crate". Out of view: "lamp".',
        '3 lights: "rim" faces away from every checked object; "key" points at "chair"; 1 at default brightness.',
        'Not the real asset: "lamp" (as a box), "tree" (not loaded).')
    assert words.shot_headline(FULL) == ("In the scene now: 6 objects, 5 checked: 2 without a working material, 4 in view, "
                                         "1 cut by clipping, 1 light facing away, 2 stand-ins")


def test_a_good_shot_is_short_and_an_empty_one_says_so():
    good = Shot((thing("/chair"),), (Light("/key", "RectLight", True, aims="/chair"),), (), "/cam", ("/cam",))
    assert words.shot_lines(good) == ("1 object, with a material.", "/cam sees 1 of 1.", '1 light: "key" points at "chair".')
    assert words.shot_headline(good) == "In the scene now: 1 object, with a material, 1 in view"
    assert words.shot_lines(Shot()) == ("There are no objects in the scene, or they are hidden.", "There is no camera.", "There is no light, or it is hidden.")
    two = Shot((thing("/chair", view=""),), (), (), "", ("/a", "/b"))
    assert "no render settings name one" in words.shot_lines(two)[1] and "no camera chosen" in words.shot_headline(two)


def test_what_could_not_be_told_is_never_said_as_known():
    unsure = Shot((thing("/chair", view="out", sure=False), thing("/crate", view="clipped", cut="far", sure=False, whole=True)),
                  (), (), "/cam", ("/cam",))
    assert words.shot_lines(unsure)[1] == '/cam sees 0 to 2 of 2. Maybe removed whole by far clipping: "crate". Maybe out of view: "chair".'
    assert words.shot_lines(Shot(why="it took too long.")) == ("The shot was not read: it took too long.",)
    assert "not read" in words.shot_headline(Shot(why="x"))


def test_long_scenes_still_fit():
    many = Shot(tuple(thing("/set/%s_%d" % ("n" * 60, i), "bare", "out") for i in range(400)),
                tuple(Light("/l/%s%d" % ("k" * 50, i), "RectLight", True, misses=True) for i in range(40)), (), "/cam", ("/cam",))
    assert all(len(line) <= words.LINE for line in (*words.shot_lines(many), words.shot_headline(many)))


# -- the reader ---------------------------------------------------------------------

class Node:
    def __init__(self, path, kind=None, display=None, stage=None, errors=(), masks=None):
        self._path, self._kind, self._display, self._stage = path, kind, display, stage
        self._errors, self._masks, self.asked = errors, masks, 0

    path = lambda self: self._path  # noqa: E731
    childTypeCategory = lambda self: NS(name=lambda: self._kind) if self._kind else None  # noqa: E731
    displayNode = lambda self: self._display  # noqa: E731
    errors = lambda self: self._errors  # noqa: E731
    viewportLoadMasks = lambda self: self._masks  # noqa: E731

    def stage(self):
        self.asked += 1
        return self._stage


@pytest.fixture
def scene(monkeypatch):
    shown = Node("/stage/out", stage="THE STAGE")
    nodes = {"/stage": Node("/stage", "Lop", shown), "/stage/sub": Node("/stage/sub", "Lop"), "/obj": Node("/obj", "Object"),
             "/obj/box1": Node("/obj/box1", "Sop")}
    hou = NS(node=nodes.get, updateModeSetting=lambda: "auto", updateMode=NS(Manual="manual"), frame=lambda: 12.0)
    monkeypatch.setitem(sys.modules, "hou", hou)
    from synapse.server import main_thread
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, **_: fn())
    monkeypatch.setattr(live, "_slow", 0)
    calls = []
    monkeypatch.setattr(shot, "read", lambda stage, **how: calls.append((stage, how)) or FULL)
    return NS(hou=hou, nodes=nodes, shown=shown, calls=calls)


def test_it_reads_the_displayed_stage_at_this_frame(scene):
    assert live.read(["/obj/box1", "/stage/sub/gone/deeper"]) is FULL
    assert scene.calls == [("THE STAGE", {"frame": 12.0, "loaded": None})]
    live.read()
    assert len(scene.calls) == 2


def test_a_change_outside_solaris_reads_nothing(scene):
    assert live.read(["/obj/box1"]) is None
    scene.nodes["/stage"]._display = None
    assert live.read() is None
    assert not scene.calls and not scene.shown.asked


def test_manual_update_is_never_cooked(scene):
    scene.hou.updateModeSetting = lambda: "manual"
    assert "manual" in live.read().why and not scene.shown.asked


def test_an_error_or_a_busy_houdini_is_said(scene, monkeypatch):
    scene.shown._errors = ("bad",)
    assert live.read().why == "/stage/out has an error" and not scene.calls
    scene.hou.node = lambda _p: 1 / 0
    assert live.read().why


def test_payloads_the_viewport_leaves_out(scene):
    scene.nodes["/stage"]._masks = NS(loadAll=lambda: False, isPathLoaded=lambda path, exact: (path, exact) == ("/a", False))
    live.read()
    loaded = scene.calls[0][1]["loaded"]
    assert loaded("/a") and not loaded("/b")


def test_two_slow_reads_end_it_for_the_session(scene, monkeypatch):
    _clock(monkeypatch, 0, 1.5, 10, 11.5)
    assert not live.read().why and not live.read().why
    assert live.read().why == live.SLOW and live.read() is None


# -- the receipt --------------------------------------------------------------------

def test_the_block_and_the_one_line(monkeypatch):
    monkeypatch.setattr(live, "read", lambda paths, scene="", *more: FULL)
    text, line = look.shot(["/stage/x"])
    assert text.startswith("### In the scene when this finished\n- 6 objects") and line == words.shot_headline(FULL)
    assert re.search("a/door/geo", text)
    monkeypatch.setattr(live, "read", lambda paths, scene="", *more: None)
    assert look.shot() == ("", "")
    monkeypatch.setattr(live, "read", lambda paths, scene="", *more: 1 / 0)
    assert look.shot() == ("", "")


def test_a_typed_change_gets_it_too_and_a_failed_one_does_not(monkeypatch):
    asked = []
    monkeypatch.setattr(live, "read", lambda paths, scene="", *more: asked.append(list(paths)) or FULL)
    where = {"added": ["/stage/x"], "removed": [], "changed": []}
    assert look.around(lambda: ("done", None), lambda _r: where)[2].startswith("### In the scene when this finished")
    assert look.around(lambda: (None, "no"), lambda _r: where)[2] == "" and look.around(lambda: ("n", None), lambda _r: None)[2] == ""
    assert asked == [["/stage/x"]]


def test_the_worker_reads_only_after_a_turn_that_could_change_something(claude_worker_module, monkeypatch):  # noqa: F811
    monkeypatch.setattr(live, "read", lambda paths, scene="", *more: FULL)
    after = claude_worker_module.ClaudeWorker._shot_after
    me = NS(_abort=False)
    assert after(me, None) is None and after(me, NS(changing=False, changes=())) is None and me.last_shot == ""
    assert after(me, NS(changing=True, changes=(), shot_scene=lambda: "")).startswith("### In the scene when this finished") and me.last_shot
    me._abort = True
    assert after(me, NS(changing=True, changes=(), shot_scene=lambda: "")) is None and me.last_shot == ""


def _clock(monkeypatch, *seconds):
    """What the timer says at the start and end of each read."""
    ticks = iter(seconds)
    monkeypatch.setattr(live, "time", NS(perf_counter=lambda: next(ticks)))


def test_two_slow_cooks_of_the_stage_end_it_too(scene, monkeypatch):
    _clock(monkeypatch, 0, 3, 10, 14)       # the facts themselves are quick
    scene.shown._errors = ("bad",)
    assert "error" in live.read().why
    scene.shown._errors = ()
    assert live.read() is FULL
    assert live.read().why == live.SLOW and live.read() is None and scene.shown.asked == 2


def test_a_hold_nobody_waited_for_still_counts(scene, monkeypatch):
    from synapse.server import main_thread

    def gave_up(fn, **_):
        fn()
        raise main_thread.MainThreadTimeout("Houdini did not answer in time")
    monkeypatch.setattr(main_thread, "run_on_main", gave_up)
    _clock(monkeypatch, 0, 12, 20, 32)
    assert "busy" in live.read().why and "busy" in live.read().why
    assert live.read().why == live.SLOW


@pytest.mark.parametrize("value, on", [("0", False), ("off", False), ("", True), ("1", True)])
def test_the_shot_can_be_switched_off(scene, monkeypatch, value, on):
    monkeypatch.setenv("SYNAPSE_SHOT_FACTS", value)
    assert (live.read() is not None) is on and scene.shown.asked == int(on)
