"""A built-in answer about the scene speaks only when it is all of the answer.

The lines are from writers who had not seen the code: 600 that only tell something, 500 that ask two things and
600 that ask one. Set 4 was scored once, unread, by the code as it is; the others served the repairs.
"""
import json
from collections import Counter
from pathlib import Path

import pytest

from synapse.prompts import reader, whole
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, PRIM, Known

ROWS = [json.loads(line) for line in (Path(__file__).parent / "data/prompts/whole_lines.jsonl").read_text(encoding="utf-8").splitlines()]


def _nodes(under, **types):
    return [Known(under + name, kind, NODE) for name, kind in types.items()]


THINGS = tuple(
    _nodes("/stage/", key="light", rim="light", fill="light", dome="domelight", shotcam="camera", rendersettings1="karmarendersettings",
           usdrender1="usdrender_rop", assignmaterial1="assignmaterial", oak_mtl="subnet", brass_mtl="subnet")
    + _nodes("/obj/", desk="geo", lamp="geo", floor="geo")
    + _nodes("/obj/desk/", CTRL="null", scatter1="scatter", noise1="attribnoise", tint="color", OUT="null", smoke_cache="filecache", cloth_cache="filecache")
    + [Known("/lights/" + n, "RectLight", PRIM) for n in ("key", "rim", "fill")]
    + [Known("/lights/dome", "DomeLight_1", PRIM), Known("/cameras/shotcam", "Camera", PRIM)]
    + [Known("/set/" + n, "Mesh", PRIM) for n in ("desk", "lamp", "floor")])
_LIGHT = frozenset("exposure intensity color colortemperature softness".split())
_SHADER = frozenset("basecolor roughness metalness".split())
PANES = {
    **{"/stage/" + n: _LIGHT for n in ("key", "rim", "fill", "dome")}, "/stage/oak_mtl": _SHADER, "/stage/brass_mtl": _SHADER,
    "/stage/shotcam": frozenset("focallength aperture focusdistance fstop".split()),
    "/stage/rendersettings1": frozenset("resolution samplesperpixel engine camera".split()),
    "/stage/usdrender1": frozenset("framerange outputpicture".split()), "/stage/assignmaterial1": frozenset(),
    "/obj/desk/CTRL": frozenset("height seed density".split()), "/obj/desk/scatter1": frozenset("count seed npts".split()),
    "/obj/desk/noise1": frozenset("amplitude elementsize".split()), "/obj/desk/tint": frozenset("color colorr".split()),
    "/obj/desk/OUT": frozenset(), "/obj/desk": frozenset()}
SCENE = dict(
    things=THINGS, panes=PANES, carries={"/obj/desk/" + n: ("Cd", "pscale", "N", "mask", "P") for n in ("CTRL", "scatter1", "noise1", "tint", "OUT")},
    caches=("/obj/desk/smoke_cache", "/obj/desk/cloth_cache"), cameras=("/cameras/shotcam",),
    lights=tuple("/lights/" + n for n in ("key", "rim", "fill", "dome")), render_settings=True)
WORLDS = (World(network="/obj/desk", selection=("/obj/desk/scatter1",), **SCENE),
          World(network="/stage", selection=("/stage/key",), running=("/obj/desk/smoke_cache",), cache_news=True, **SCENE),
          World(network="/stage", selection=(), **SCENE))
ANSWERS = {"dive_trace": "trace", "dive_why": "why", "dive_reach": "reach", "cache_check": "cache", "cache_status": "cache",
           "render_status": "render_status", "spatial_read": "camera_path", "scene_report": "report", "identify_selected": "selected"}


def _answered(line):
    got = [reader.read(line, world) for world in WORLDS]
    return {ANSWERS.get(one.action, one.action) for one in got if one.route != reader.PASS}


def _of(kind):
    return [row for row in ROWS if row["kind"] == kind]


def test_a_line_that_only_tells_gets_no_answer_about_the_scene():
    hits = [(row["line"], _answered(row["line"])) for row in _of("said")]
    about_the_scene = [line for line, got in hits if got & set(ANSWERS.values())]
    assert len(hits) >= 595 and len(about_the_scene) <= 1, about_the_scene
    assert sum(bool(got) for _, got in hits) <= 8


def test_a_line_that_asks_two_things_gets_no_half_answer():
    hits = {row["line"]: _answered(row["line"]) for row in _of("two")}
    assert len(hits) >= 495 and sum(bool(got) for got in hits.values()) <= 14


def test_one_plain_question_keeps_its_answer():
    right = Counter(row["set"] for row in _of("one") if row["want"] in _answered(row["line"]))
    assert all(right[name] >= at_least for name, at_least in {"practice": 66, "1": 61, "2": 42, "3": 44, "4": 35}.items()), right


@pytest.mark.parametrize("line", (
    "the key stays at 3", "the desk height is final, nobody touches it", "keep the fill where it is", "nothing else moves on the rim from here on"))
def test_told(line):
    assert whole.states(line) and not whole.asks(line) and not _answered(line)


@pytest.mark.parametrize("line", (
    "i moved the key and nothing changed", "the noise is wired in but the desk looks the same", "changed the seed, no difference"))
def test_a_complaint_is_a_question(line):
    assert not whole.states(line)


@pytest.mark.parametrize("line", (
    "which camera does it use and at what size", "where is the height set, and who else uses it", "samples and resolution, what are they"))
def test_asked_twice(line):
    assert whole.asks_twice(line) or whole.asks_how_it_is(line)


@pytest.mark.parametrize("line", (
    "is it driven by something, and by what", "can i delete noise1, what breaks", "check smoke_cache, is it up to date",
    "i changed the seed and nothing moved, why", "does it come from somewhere or is it typed in", "where are the inputs and outputs from"))
def test_one_question_in_two_breaths(line):
    assert not whole.asks_twice(line)
