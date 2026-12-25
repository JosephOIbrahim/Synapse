"""One turn of sight, with a stand-in viewer and a stand-in comparison."""
from __future__ import annotations

import os
import sys
import threading
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from synapse.host import retina_worker  # noqa: E402
from synapse.sight import last, settings, turn  # noqa: E402
from synapse.sight.contract import (  # noqa: E402
    CHANGED, NOT_LOOKED, RECEIPT_LINES, UNCHANGED, UNCLEAR, Finding, Region, Shot, View)

VIEW = View("view1", "persp1", "/stage", "/cam", (1,), (960, 540), 1.0, "GL", "/stage/out")
POINTS = ((.1, .1), (.1, .2), (.2, .2))
BRIGHTER = Finding(CHANGED, share=.12, regions=(Region((0, .4, .2, .6), .12, "brighter", None, POINTS),))


class Viewer:
    def __init__(self, **over):
        self.calls, self.log, self.ms = [], [], 10.0
        self.why = self.differs = ""
        self.show, self.names = True, ["/World/chair"] * 3
        self.__dict__.update(over)

    def take(self, folder, tag, like=None):
        self.log.append(("take", tag, like))
        if self.why:
            return Shot(why=self.why)
        path = os.path.join(folder, tag + ".png")
        Path(path).write_bytes(b"x")
        return Shot(path, VIEW, self.ms)

    def comparable(self, a, b):
        return self.differs

    def shows(self, view, changed):
        self.log.append(("shows", changed))
        return self.show

    def names_at(self, view, points):
        self.log.append(("names", len(points)))
        return self.names


@pytest.fixture(autouse=True)
def on(tmp_path, monkeypatch):
    monkeypatch.setenv(settings.PATH_ENV, str(tmp_path / "sight.json"))
    monkeypatch.setenv(settings.ON_ENV, "1")
    monkeypatch.setenv(retina_worker.ENV_VAR, "C:/tools/python.exe")
    monkeypatch.setattr(settings, "_paused", False)
    for name, value in (("_root", ""), ("_slow_turns", 0)):
        monkeypatch.setattr(turn, name, value)
    monkeypatch.setattr(last, "_note", None)


def off_main(work):
    box = {}
    thread = threading.Thread(target=lambda: box.update(out=work()))
    thread.start()
    thread.join(20)
    return box["out"]


def play(viewer=None, *findings, closing=None, sleeps=None):
    """A whole turn. Returns the note and what the comparison was given."""
    viewer, seen, left = viewer or Viewer(), [], list(findings or [BRIGHTER])

    def compare(before, after, **how):
        seen.append((before, after, how))
        assert all(os.path.isfile(p) for p in before + after)
        finding = left.pop(0)
        if isinstance(finding, Exception):
            raise finding
        Path(how["picture"]).write_bytes(b"side by side")
        return Finding(**{**finding.__dict__, "picture": how["picture"]})

    def work():
        sight = turn.TurnSight(viewer, compare, (sleeps if sleeps is not None else []).append)
        sight.before()
        sight.before()
        return sight.closing(**(closing if closing is not None else {"changed": ("/stage/light",)}))

    return off_main(work), seen


def test_a_change_is_seen_named_and_said():
    viewer, sleeps = Viewer(), []
    note, seen = play(viewer, sleeps=sleeps)
    assert note.status == CHANGED and note.lines == (
        "In the viewport, not a render: brighter on /World/chair, left of the picture (12% of it). "
        "No other clear change, specks aside.",)
    assert [c[1] for c in viewer.log if c[0] == "take"] == ["before1", "before2", "after1", "after2"]
    assert [c[2] for c in viewer.log if c[0] == "take"] == [None, VIEW, VIEW, VIEW]
    assert sleeps == [turn.PAIR_WAIT] * 2
    before, after, how = seen[0]
    assert len(before) == len(after) == 2 and how["mode"] == "viewport"
    assert how["roots"] == [os.path.dirname(before[0])]
    assert last.last_note()["lines"] == list(note.lines) and note.timing["before_ms"] == 20.0


def test_only_the_last_comparison_is_left_on_disk():
    first, seen = play()
    second, _ = play()
    assert os.path.isfile(second.picture) and os.listdir(turn._root) == [os.path.basename(second.picture)]
    assert not os.path.exists(seen[0][2]["roots"][0]) and first.picture == second.picture


@pytest.mark.parametrize("case", ["off", "no python", "paused"])
def test_nothing_happens_when_sight_is_off(monkeypatch, case):
    if case == "off":
        monkeypatch.setenv(settings.ON_ENV, "0")
    elif case == "no python":
        monkeypatch.delenv(retina_worker.ENV_VAR)
    else:
        settings.pause_for_session()
    viewer = Viewer()
    assert play(viewer) == (None, []) and viewer.log == [] and last.last_note()["says"] == last.NOTHING


def test_no_note_without_a_change_or_after_a_stop():
    assert off_main(lambda: turn.TurnSight(Viewer()).closing()) is None
    note, seen = play(closing={"changed": ("/stage/a",), "cancelled": True})
    assert note is None and seen == [] and os.listdir(turn._root) == []


def test_a_dropped_turn_leaves_no_pictures():
    def work():
        turn.TurnSight(Viewer(), None, lambda _s: None).before()
    off_main(work)
    assert os.listdir(turn._root) == []


@pytest.mark.parametrize("over, status, says", [
    ({"why": "playback is running", "differs": "x"}, NOT_LOOKED, "playback is running"),
    ({"differs": "the camera moved", "show": False}, UNCLEAR, "the camera moved"),
    ({"show": False}, NOT_LOOKED, "the viewer shows /stage/out, which does not include this change"),
])
def test_reasons_not_to_compare_in_order(over, status, says):
    note, seen = play(Viewer(**over))
    assert (note.status, seen) == (status, []) and says in note.lines[0]


def test_it_asks_about_the_node_on_show_at_the_end():
    class Moved(Viewer):
        def take(self, folder, tag, like=None):
            shot = super().take(folder, tag, like)
            return replace(shot, view=replace(VIEW, shown="/stage/new")) if tag.startswith("after") else shot

        def shows(self, view, changed):
            return False if view.shown == "/stage/new" else True

    assert "the viewer shows /stage/new" in play(Moved())[0].lines[0]


def test_not_knowing_if_the_viewer_shows_it_is_said():
    assert "may not show" in play(Viewer(show=None), Finding(UNCHANGED))[0].lines[0]
    viewer = Viewer()
    assert "may not show" in play(viewer, Finding(UNCHANGED), closing={})[0].lines[0]
    assert not [c for c in viewer.log if c[0] == "shows"]        # nothing to ask about
    assert "may not show" not in play(Viewer(), Finding(UNCHANGED))[0].lines[0]


def test_one_retry_while_still_loading():
    loading = Finding(UNCLEAR, "the viewer was still loading")
    sleeps = []
    note, seen = play(None, loading, BRIGHTER, sleeps=sleeps)
    assert note.status == CHANGED and turn.SETTLE_WAIT in sleeps
    assert [os.path.basename(p) for p in seen[1][1]] == ["again1.png", "again2.png"]
    note, seen = play(None, loading, loading)
    assert note.status == UNCLEAR and len(seen) == 2
    assert len(play(None, Finding(UNCLEAR, "the worker timed out"))[1]) == 1


@pytest.mark.parametrize("names, removed, expected", [
    (["/World/chair", "/World/chair", "/World/lamp"], (), "brighter on /World/chair"),
    (["/World/chair", "/World/lamp", ""], (), "brighter, left"),
    (["", "", "/World/chair"], (), "brighter, left"),
    (["/World/chair"], (), "brighter, left"),                          # the wrong number came back
    (["/obj/crate/geo"] * 3, ("/obj/crate",), "brighter, left"),
    (["/obj/crate2"] * 3, ("/obj/crate",), "brighter where /obj/crate2 is visible now"),
])
def test_names(names, removed, expected):
    note, _ = play(Viewer(names=names), closing={"changed": ("/obj/lamp",), "removed": removed})
    assert expected in note.lines[0]


@pytest.mark.parametrize("closing", [{}, {"changed": ("/stage/a",), "added": ("/stage/b",)}])
def test_a_name_is_only_visible_now_when_it_may_be_new(closing):
    assert "where /World/chair is visible now" in play(closing=closing)[0].lines[0]


def test_a_crash_in_any_part_is_an_unclear_note():
    def broken(*_a, **_k):
        raise OSError("gone")

    for viewer, finding in ((Viewer(take=broken), BRIGHTER), (Viewer(shows=broken), BRIGHTER),
                            (Viewer(), OSError("gone"))):
        note, _ = play(viewer, finding)
        assert note.status == UNCLEAR and turn.STOPPED in note.lines[0]
    note, _ = play(Viewer(names_at=broken))        # the comparison itself still stands
    assert note.status == CHANGED and "brighter, left" in note.lines[0]
    assert os.listdir(turn._root) == [os.path.basename(note.picture)]


def test_the_main_thread_is_refused():
    viewer = Viewer()
    sight = turn.TurnSight(viewer)
    sight.before()
    note = sight.closing(("/stage/a",))
    assert note.status == NOT_LOOKED and viewer.log == [] and "main thread" in note.lines[0]


def test_slow_twice_turns_it_off_and_says_so_once():
    areas = Finding(CHANGED, share=.4, regions=BRIGHTER.regions * 6)
    slow = Viewer(ms=400.0)
    assert turn.SLOW not in play(slow, areas)[0].lines and not settings.paused()
    play(Viewer(), areas)
    note, _ = play(slow, areas)
    assert note.lines[-1] == turn.SLOW and len(note.lines) == RECEIPT_LINES
    assert "smaller areas" in note.lines[-2]
    assert settings.paused() and play(slow, areas) == (None, [])


def test_the_next_prompt_is_told_what_was_measured():
    note, _ = play(Viewer())
    line = last.context_line()
    assert "after its last change" in line and note.lines[0] in line and len(line) <= last.LIMIT


@pytest.mark.parametrize("over", [{"why": "the viewer is closed"}, {"differs": "the view moved"}])
def test_a_later_turn_that_could_not_tell_drops_the_older_line(over):
    play(Viewer())
    play(Viewer(**over))
    assert last.context_line() == "" and last.last_note()["says"]


def test_a_later_turn_with_sight_off_or_stopped_drops_the_older_line(monkeypatch):
    play(Viewer())
    play(Viewer(), closing={"cancelled": True})
    assert last.context_line() == ""
    play(Viewer())
    monkeypatch.setenv(settings.ON_ENV, "0")
    play(Viewer())
    assert last.context_line() == ""


def test_the_line_keeps_whole_lines_and_its_limit():
    last.remember(turn.SightNote(CHANGED, ("a" * 100 + ".", "b" * 100 + ".")))
    assert "a" * 100 in last.context_line() and "b" not in last.context_line().split(": ", 1)[1]
    last.remember(turn.SightNote(CHANGED, ("c" * 400,)))
    assert len(last.context_line()) == last.LIMIT


# -- switched off while a turn is looking ------------------------------------

@pytest.mark.parametrize("when,taken,compared", [
    ("between the first pictures", ["before1"], 0),
    ("before the change ends", ["before1", "before2"], 0),
    ("while the worker runs", ["before1", "before2", "after1", "after2"], 1),
    ("off and on again", ["before1", "before2"], 0),
])
def test_switched_off_during_a_turn_nothing_more_happens(monkeypatch, tmp_path, when, taken, compared):
    monkeypatch.setenv(settings.PATH_ENV, str(tmp_path / "sight.json"))
    monkeypatch.delenv(settings.ON_ENV, raising=False)
    (tmp_path / "sight.json").write_text('{"on": true}', encoding="utf-8")
    viewer, ran = Viewer(), []

    def click(_seconds=None):
        settings.turn_off()

    def compare(before, after, **how):
        ran.append(how)
        if when == "while the worker runs":
            click()
        Path(how["picture"]).write_bytes(b"side by side")
        return Finding(**{**BRIGHTER.__dict__, "picture": how["picture"]})

    def work():
        sight = turn.TurnSight(viewer, compare, click if when == "between the first pictures" else lambda _s: None)
        sight.before()
        if when == "before the change ends":
            click()
        if when == "off and on again":
            click()
            (tmp_path / "sight.json").write_text('{"on": true}', encoding="utf-8")
        return sight.closing(changed=("/stage/light",))

    assert off_main(work) is None
    assert [c[1] for c in viewer.log if c[0] == "take"] == taken and len(ran) == compared
    assert last.last_note()["says"] == last.NOTHING and os.listdir(turn._root) == []


def test_a_render_is_not_compared_once_sight_is_off(monkeypatch, tmp_path):
    from synapse.panel import render_check
    from synapse.sight import renders
    monkeypatch.setenv(settings.PATH_ENV, str(tmp_path / "sight.json"))
    monkeypatch.delenv(settings.ON_ENV, raising=False)
    looked = []
    monkeypatch.setattr(renders, "look", lambda known: looked.append(known) or ("a line",))
    assert render_check._look({}) == () and looked == []
    (tmp_path / "sight.json").write_text('{"on": true}', encoding="utf-8")
    assert render_check._look({}) == ("a line",)
    monkeypatch.setattr(renders, "look", lambda known: settings.turn_off() and ("late",))
    assert render_check._look({}) == ()
