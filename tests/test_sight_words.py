"""What sight says: true to the pictures, never a cause, never a bare "nothing changed"."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from synapse.sight import contract  # noqa: E402
from synapse.sight.contract import (  # noqa: E402
    CHANGED, NOT_LOOKED, RECEIPT_LINES, UNCHANGED, UNCLEAR, Finding, Region)
from synapse.sight.words import position, render_lines, viewport_lines  # noqa: E402

LEFT, TOP_RIGHT, MIDDLE = (.0, .4, .2, .6), (.8, .0, 1., .2), (.4, .4, .6, .6)


def region(kind="brighter", share=.12, box=LEFT, name="", stops=None):
    return Region(box, share, kind, stops, ((.1, .5),), name)


def changed(*regions, more=0, **extra):
    return Finding(CHANGED, share=sum(r.share for r in regions), regions=regions, more_regions=more, **extra)


@pytest.mark.parametrize("finding, options, expected", [
    (changed(region(name="/World/chair")), {},
     "In the viewport, not a render: brighter on /World/chair, left of the picture (12% of it). "
     "No other clear change, specks aside."),
    (changed(region("darker", .004, TOP_RIGHT)), {},
     "In the viewport, not a render: darker, top right of the picture (under 1% of it). No other clear change, specks aside."),
    (changed(region("color", .3, MIDDLE, "/World/lamp")), {"now_only": True},
     "In the viewport, not a render: a different color where /World/lamp is visible now, "
     "middle of the picture (30% of it). No other clear change, specks aside."),
    (changed(region("shape", name="/World/crate")), {},
     "In the viewport, not a render: a different shape or position where /World/crate is visible now, "
     "left of the picture (12% of it). No other clear change, specks aside."),
    (changed(region("darker", .97), whole_picture=True), {},
     "In the viewport, not a render: the whole picture is darker (97% of it)."),
    (changed(region("darker", .6), region("color", .3), whole_picture=True), {},
     "In the viewport, not a render: the whole picture is different (90% of it)."),
    (Finding(CHANGED, share=.05), {},
     "In the viewport, not a render: part of the picture is different (5% of it)."),
    (Finding(UNCHANGED), {}, "In the viewport, not a render: no visible change in this view."),
    (Finding(UNCHANGED), {"may_not_show": True},
     "In the viewport, not a render: no visible change in this view. The viewer may not show what was changed."),
    (Finding(UNCLEAR, tiny=True), {},
     "In the viewport, not a render: something small may be different, too small to be sure."),
    (Finding(UNCLEAR, "the camera moved."), {},
     "Could not tell if the picture in the viewport changed: the camera moved."),
    (Finding(NOT_LOOKED, "The timeline is playing."), {}, "The viewport was not compared: the timeline is playing."),
    (Finding(NOT_LOOKED, "Houdini was busy."), {}, "The viewport was not compared: Houdini was busy."),
    (Finding(UNCLEAR), {}, "Could not tell if the picture in the viewport changed: no reason was given."),
])
def test_viewport_line(finding, options, expected):
    assert viewport_lines(finding, **options) == (expected,)


def test_the_largest_area_is_first_and_the_rest_are_counted():
    areas = [region(share=s) for s in (.01, .2, .05, .04, .03)]
    lines = viewport_lines(changed(*areas, more=2))
    assert len(lines) == RECEIPT_LINES
    assert "(20% of it)" in lines[0] and "No other" not in "".join(lines)
    assert lines[-1] == "Also in the viewport: 4 smaller areas."
    assert all("viewport" in line for line in lines)


def test_four_areas_need_no_count_and_one_left_over_is_singular():
    assert all("of it)" in line for line in viewport_lines(changed(*[region()] * 4)))
    assert viewport_lines(changed(region(), region()), limit=1)  # never empty
    assert viewport_lines(changed(region(), more=1))[-1] == "Also in the viewport: 1 smaller area."


def test_stops_are_for_renders_only():
    finding = changed(region(stops=.52), ran_on="gpu")
    assert "stop" not in viewport_lines(finding)[0]
    assert render_lines(finding, "beauty.0001.exr from 2:32 PM") == (
        "In the render, compared with beauty.0001.exr from 2:32 PM: brighter by about 0.5 stops, "
        "left of the picture (12% of it). No other clear change, specks aside. Compared on the GPU.",)


@pytest.mark.parametrize("stops, says", [(-1.0, "by about 1 stop,"), (.03, "by under 0.1 stops"),
                                         (float("nan"), "darker, left"), (None, "darker, left")])
def test_stop_sizes(stops, says):
    assert says in render_lines(changed(region("darker", stops=stops)), "a.exr")[0]


@pytest.mark.parametrize("finding, expected", [
    (Finding(UNCHANGED, ran_on="cpu"), "In the render, compared with a.exr: no visible change. Compared on the CPU."),
    (Finding(UNCLEAR, "it timed out"), "Could not tell if the render changed from a.exr: it timed out."),
    (Finding(NOT_LOOKED, "no worker"), "The render was not compared with a.exr: no worker."),
])
def test_render_without_a_change(finding, expected):
    assert render_lines(finding, "a.exr") == (expected,)


def test_shares_never_round_up_to_all_of_it():
    assert "over 99%" in viewport_lines(changed(region(share=.996)))[0]
    assert "(100% of it)" in viewport_lines(changed(region(share=1.0)))[0]


def test_positions():
    assert [position(b) for b in (LEFT, TOP_RIGHT, MIDDLE, (.4, .8, .6, 1), (0, 0, 1, 1))] == [
        "left of the picture", "top right of the picture", "middle of the picture",
        "bottom of the picture", "across the picture"]


def test_a_name_with_a_line_break_stays_on_its_line():
    assert "\n" not in viewport_lines(changed(region(name="/World/a\n### b")))[0]


def _check(name, answer="fault", **facts):
    return contract.Check(name, answer, facts)


def test_checks_become_one_plain_line_each():
    from synapse.sight.words import LINE, check_lines

    assert check_lines(()) == ()
    (fine,) = check_lines([_check(n, "ok") for n in ("empty", "dark", "bright", "noise")], where="the render")
    assert fine == "Checked the render: it is not empty, not too dark or blown out, not noisy."
    assert check_lines([_check("picture", "unsure", why="the picture is too large")]) == (
        "The picture was not checked: the picture is too large.",)
    dark = check_lines([_check("empty"), _check("dark"), _check("subject")], where="the render")
    assert dark == ("No part of the render is brighter than a very dark gray.",)
    many = check_lines([_check("camera"), _check("dark"), _check("bright", share=.4), _check("noise", share=.5),
                        _check("lights", count=0)], limit=3)
    assert len(many) == 3 and many[0] == "No camera is set." and many[-1].startswith("3 more")
    assert all(len(line) <= LINE and "\n" not in line for line in many)
