"""The lines "In the picture" takes from the closing picture alone.

The darkness sentences are tested on four kinds of picture, because a percentile once
called a night scene with a lit window too dark to make anything out.
"""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT), str(ROOT / "tests")]

from synapse.sight import last, words  # noqa: E402
from synapse.sight.contract import CHANGED, NOT_LOOKED, UNCHANGED, UNCLEAR, Check, Finding  # noqa: E402
from test_sight_turn import BRIGHTER, Viewer, on, play  # noqa: E402,F401 - ``on`` is a fixture

LEAD = "In the closing picture of the viewport, not a render: "
DARK = Check("dark", "fault", {"top": .01})
PLAIN = Check("empty", "fault", {"edges": 0.0})
WHITE = Check("bright", "unsure", {"share": .8})


# -- darkness, on pictures --------------------------------------------------------

def checked(picture, mode="viewport"):
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    if not isinstance(getattr(cv2, "__version__", None), str) or not isinstance(getattr(np, "__version__", None), str):
        pytest.skip("cv2 or numpy is not the real package")
    from retina.picture_checks import look

    got = look(picture, mode=mode, backend="cpu")
    return [Check(c["name"], c["answer"], c) for c in got["checks"]]


def flat(level):
    np = pytest.importorskip("numpy")
    return np.full((540, 960, 3), level, np.float32)


def dark_of(picture):
    (check,) = [c for c in checked(picture) if c.name == "dark"]
    return check.answer, words.closing_lines([check])


def test_an_all_black_picture_is_called_black():
    assert dark_of(flat(0.0)) == ("fault", (LEAD + "the picture is all black.",))
    lines = words.closing_lines(checked(flat(0.0)))
    assert lines == (LEAD + "the picture is all black.",)          # and not also "nothing stands out"


@pytest.mark.parametrize("where", [(slice(200, 240), slice(400, 450)),       # a small window
                                   (slice(100, 103), slice(100, 103)),       # a far lamp
                                   (slice(538, 540), slice(958, 960))])      # in the cropped-off rim
def test_a_night_picture_with_something_lit_gets_no_darkness_line(where):
    picture = flat(.004)
    picture[where] = .8
    answer, lines = dark_of(picture)
    assert (answer, lines) == ("ok", ())


def test_a_dim_gray_picture_that_reads_gets_no_line_and_a_dimmer_one_is_not_called_unreadable():
    picture = flat(.08)
    picture[150:400, 300:600] = .15
    assert dark_of(picture) == ("ok", ())
    picture = flat(.025)
    picture[150:400, 300:600] = .045
    assert dark_of(picture) == ("unsure", (
        LEAD + "no part of the picture is brighter than a dark gray. Could not tell if things can be made out.",))


def test_a_dark_object_on_a_dark_background_is_not_said_to_be_impossible_to_see():
    picture = flat(.004)
    picture[150:400, 300:600] = .015
    answer, lines = dark_of(picture)
    assert answer == "fault" and lines == (LEAD + "no part of the picture is brighter than a very dark gray.",)
    assert "make anything out" not in " ".join(words.closing_lines(checked(picture)))


def test_a_render_with_a_lit_window_is_not_called_dark():
    picture = flat(.004)
    picture[200:240, 400:450] = .8
    got = {c.name: c.answer for c in checked(picture, "render")}
    assert got["dark"] == "ok"


# -- the sentences ----------------------------------------------------------------

def test_all_well_adds_nothing():
    assert words.closing_lines([Check(n, "ok") for n in ("empty", "dark", "bright")]) == ()
    assert words.closing_lines(()) == ()


@pytest.mark.parametrize("answer", ["fault", "unsure"])
def test_nothing_stands_out_is_never_said_of_a_closing_picture(answer):
    assert words.closing_lines([Check("empty", answer, {"edges": 0.0})]) == ()
    assert "stands out" not in " ".join(words.closing_lines([Check("empty", answer), WHITE, DARK]))


def test_the_last_rows_and_columns_are_read():
    for where in ((slice(529, 540), slice(300, 600)), (slice(200, 400), slice(945, 960))):
        picture = flat(.1)
        picture[where] = .8
        got = {c.name: c.answer for c in checked(picture)}
        assert got["empty"] != "fault", where


def test_the_white_share_is_of_the_picture_as_it_came():
    picture = flat(.1)
    picture[270:] = 1.0                      # exactly half, with rows past the last whole block
    (check,) = [c for c in checked(picture) if c.name == "bright"]
    assert check.facts["share"] == .5


def test_at_most_two_lines_and_each_names_the_viewport():
    lines = words.closing_lines([DARK, Check("bright", "fault", {"share": .5}), Check("noise", "fault", {"share": .9})])
    assert lines == (LEAD + "no part of the picture is brighter than a very dark gray.",
                     "Also in the closing picture of the viewport, not a render: "
                     "50% of the picture is pure white or close to it.")


def test_every_closing_line_fits_whole():
    every = [Check(n, a, {"share": .99, "top": t}) for n in ("empty", "dark", "bright") for a in ("fault", "unsure")
             for t in (0.0, .01)]
    for check in every:
        for line in words.closing_lines([check, PLAIN] if check.name == "bright" else [check]):
            assert len(line) <= words.LINE and line.endswith("."), line
            assert not any(w in line.lower() for w in ("broken", "wrong", "\u2014"))


def test_a_subject_on_pure_white_reads_could_not_tell():
    picture = flat(1.0)
    picture[150:450, 380:580] = .3
    (check,) = [c for c in checked(picture) if c.name == "bright"]
    (line,) = words.closing_lines([check])
    assert line.startswith(LEAD + "could not tell if the picture is blown out: ")


def test_a_picture_that_was_not_checked_says_so():
    lines = words.closing_lines([Check("picture", "unsure", {"why": "the picture is too small to check"})])
    assert lines == ("The closing picture was not checked: the picture is too small to check.",)


# -- the turn ---------------------------------------------------------------------

def with_checks(*checks, finding=BRIGHTER):
    return Finding(**{**finding.__dict__, "checks": checks})


def test_a_comparison_gains_the_closing_lines_and_the_model_is_not_told_them():
    note, _ = play(None, with_checks(DARK))
    assert note.status == CHANGED and len(note.lines) == 2
    assert note.lines[1] == LEAD + "no part of the picture is brighter than a very dark gray."
    assert note.closing == note.lines[1:]
    assert "dark gray" not in last.context_line() and "brighter on" in last.context_line()


def test_the_receipt_stays_at_four_lines():
    areas = with_checks(DARK, WHITE, finding=Finding(CHANGED, share=.4, regions=BRIGHTER.regions * 6))
    note, _ = play(Viewer(), areas)
    assert len(note.lines) == 4 and "smaller areas" in note.lines[1] and note.lines[2:] == note.closing


def test_a_picture_still_loading_is_not_checked():
    loading = with_checks(PLAIN, finding=Finding(UNCLEAR, "the viewer was still loading"))
    note, _ = play(None, loading, loading)
    assert note.closing == () and len(note.lines) == 1


class Moved(Viewer):
    def comparable(self, a, b):
        return self.differs or ""


def moved(viewer, checks, closing=None, status=UNCHANGED):
    """A turn whose view changed; returns the note and what the comparison was given.
    ``status`` and ``checks`` are its answer about the two closing pictures."""
    from synapse.sight import turn

    seen, box = [], {}

    def compare(before, after, **how):
        seen.append((before, after, how, all(os.path.isfile(p) for p in before + after)))
        if isinstance(checks, Exception):
            raise checks
        return Finding(status, checks=checks)

    def work():
        sight = turn.TurnSight(viewer, compare, lambda _s: None)
        sight.before()
        box["note"] = sight.closing(**(closing if closing is not None else {"changed": ("/stage/cam",)}))

    thread = threading.Thread(target=work)
    thread.start()
    thread.join(20)
    return box["note"], seen


CAMERA = "the viewer looks through another camera"
CHANGED_VIEW = "The view changed, so the pictures were not compared: %s." % CAMERA


def test_a_moved_camera_still_checks_the_closing_picture():
    note, seen = moved(Moved(differs=CAMERA), (DARK,))
    assert note.status == UNCLEAR and note.lines == (
        CHANGED_VIEW, LEAD + "no part of the picture is brighter than a very dark gray.")
    ((first, last_one, how, there),) = seen       # one worker run, on the two closing pictures
    assert [os.path.basename(p) for p in first + last_one] == ["after1.png", "after2.png"] and there
    assert how["mode"] == "viewport" and how["look"] is True
    assert how["roots"] == [os.path.dirname(last_one[0])] and last.context_line() == ""


@pytest.mark.parametrize("status", [CHANGED, UNCLEAR])
def test_closing_pictures_that_differ_get_no_picture_line(status):
    """The viewport was still drawing: a half-drawn frame is partly black."""
    note, seen = moved(Moved(differs=CAMERA), (DARK, WHITE), status=status)
    assert len(seen) == 1 and note.lines == (CHANGED_VIEW,) and note.closing == ()


def test_a_moved_camera_with_nothing_to_add_says_one_line():
    note, _ = moved(Moved(differs="the view moved"), (PLAIN, Check("dark", "ok")))
    assert note.lines == ("The view changed, so the pictures were not compared: the view moved.",)


def test_a_viewer_that_does_not_show_the_change_is_not_checked():
    note, seen = moved(Moved(differs=CAMERA, show=False), (DARK,))
    assert seen == [] and note.lines == ("Could not tell if the picture in the viewport changed: %s." % CAMERA,)


@pytest.mark.parametrize("why", ["Houdini did not say what the viewport's materials was",
                                 "the two views could not be compared"])
def test_a_setting_that_could_not_be_read_is_not_called_a_change_of_view(why):
    note, seen = moved(Moved(differs=why), (DARK,))
    assert seen == [] and note.lines[0].startswith("Could not tell")


def test_a_check_that_fails_leaves_the_reason():
    note, _ = moved(Moved(differs=CAMERA), OSError("gone"))
    assert note.lines == (CHANGED_VIEW,)


def test_no_picture_means_no_check():
    note, seen = moved(Viewer(why="the timeline is playing"), (DARK,))
    assert note.status == NOT_LOOKED and seen == []


@pytest.mark.parametrize("differs", ["", CAMERA])
def test_sight_switched_off_while_the_worker_runs_reports_nothing(monkeypatch, differs):
    from synapse.sight import settings, turn

    def compare(before, after, **how):
        monkeypatch.setenv(settings.ON_ENV, "0")
        return with_checks(DARK) if not differs else Finding(UNCHANGED, checks=(DARK,))

    def work():
        sight = turn.TurnSight(Moved(differs=differs), compare, lambda _s: None)
        sight.before()
        return sight.closing(changed=("/stage/cam",))

    assert off_main(work) is None
    assert last.context_line() == "" and last.last_note()["lines"] == []


# -- the worker boundary ----------------------------------------------------------

import synapse.host.retina_worker as rw  # noqa: E402
from test_sight_worker import _REAL, answers, off_main, real, run, stand_in  # noqa: E402,F401 - fixtures

LOOK = {"why": "", "ran_on": "cpu", "checks": [{"name": "dark", "answer": "fault", "top": .01}]}


def test_one_request_carries_both(answers, tmp_path):
    answers("base['look'] = %r if req.get('look') else None" % LOOK)
    got = run(tmp_path, look=True)
    assert got.status == CHANGED and got.checks == (Check("dark", "fault", {"top": .01}),)
    assert run(tmp_path).checks == ()


@pytest.mark.parametrize("edit", ["pass", "base['look'] = None", "base['look'] = {'why': '', 'checks': 3}"])
def test_a_missing_or_damaged_look_keeps_the_comparison(answers, tmp_path, edit):
    answers(edit)
    got = run(tmp_path, look=True)
    assert got.status == CHANGED and got.checks == ()


@real
def test_the_real_worker_compares_and_checks_in_one_run(tmp_path, monkeypatch):
    import subprocess

    make = ("import sys, numpy as np, cv2; a = np.zeros((270, 480, 3), np.uint8); b = a.copy(); "
            "b[60:90, 100:140] = 250; cv2.imwrite(sys.argv[1] + '/a.png', a); cv2.imwrite(sys.argv[1] + '/b.png', b)")
    subprocess.run([_REAL, "-E", "-s", "-c", make, str(tmp_path)], check=True, timeout=120)
    monkeypatch.setenv(rw.ENV_VAR, _REAL)
    a, b = str(tmp_path / "a.png"), str(tmp_path / "b.png")

    def go(before, after):
        return off_main(rw.run_change, [before], [after], roots=[str(tmp_path)], mode="viewport", look=True,
                        timeout=60)

    lit, black = go(a, b), go(b, a)
    assert {c.name: c.answer for c in lit.checks}["dark"] == "ok"
    assert words.closing_lines(black.checks) == (LEAD + "the picture is all black.",)


def test_the_worker_refuses_a_look_that_is_not_true_or_false(tmp_path):
    from retina import worker_entrypoint as we

    path = tmp_path / "r.json"
    path.write_text(json.dumps({"protocol": we.PROTOCOL, "request_id": "r1", "op": "change", "look": "yes"}))
    got = we.handle(str(path))
    assert (got["status"], got["code"]) == ("refused", "bad_request")
