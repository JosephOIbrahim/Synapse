"""A detail at a setup's yes or no question, and a line that goes on about the thing just worked on."""
import json
from pathlib import Path

import pytest

from synapse.prompts import detail, follow
from synapse.prompts.conversation import MODEL, RUN, SAY, SHOW, Conversation, Question
from synapse.prompts.world import World
from synapse.scene_recipes.names import PRIM, Known
from test_prompt_panel import panel  # noqa: F401 -- fixture

ROWS = [json.loads(line) for line in (Path(__file__).parent / "data/prompts/setup_details.jsonl").read_text(encoding="utf-8").splitlines()]
WORLD = {n: "/world/" + n for n in ("chair", "table", "lamp", "ground", "crate")}
CAMERAS = {n: "/cameras/" + n for n in ("cam_wide", "cam_detail")}
SCENE = World(tuple(Known(p, "Mesh", PRIM) for p in WORLD.values()) + tuple(Known(p, "Camera", PRIM) for p in CAMERAS.values()) +
              tuple(Known("/lights/" + n, "SphereLight", PRIM) for n in ("key_light", "fill_light", "rim_light")), cameras=tuple(CAMERAS.values()))
SIZES = {"hd": (1920, 1080), "4k": (3840, 2160), "720p": (1280, 720), "2k": (2048, 1080)}
MATERIAL = {"target": "/world/chair", "base_color": "red", "roughness": .5, "metalness": 0}


def value(slot, v):
    if slot == "resolution" and v not in ("up", "down"):
        low = v.lower().replace(" ", "")
        return SIZES.get(low) or tuple(int(x) for x in low.split("x"))
    if slot in ("subject", "look_at", "target", "object", "surface", "camera"):
        return {**WORLD, **CAMERAS}.get(v, v)
    return {"grey": "gray"}.get(v, v) if slot == "base_color" else v


def answer(action, shown, line):
    talk, asked = Conversation(), Question(action, shown)
    talk.ask(asked)
    step = talk.take(line, SCENE)
    if step.confirmed is not None and step.confirmed.id == asked.id:
        return "yes"
    if step.kind == SAY and step.text.startswith("Dropped"):
        return "no"
    now = step.values if step.kind == RUN and step.action == action else (
        step.question.values if step.kind == SHOW and step.question.action == action and step.question.line != line else None)
    return "other" if now is None else {k: v for k, v in now.items() if shown.get(k) != v}


def fits(want, got, shown):
    if not isinstance(want, dict) or not isinstance(got, dict):
        return want == got
    area = lambda v: v[0] * v[1] if isinstance(v, (tuple, list)) else v
    return want.keys() == got.keys() and all(
        (area(got[k]) > area(shown[k]) if v == "up" else area(got[k]) < area(shown[k])) if v in ("up", "down") else got[k] == value(k, v)
        for k, v in want.items())


def test_the_outside_lines_read_as_when_they_were_scored():
    missed, wrong = [], []
    for row in (r for r in ROWS if r["kind"] == "detail"):
        shown = {k: value(k, v) for k, v in row["shown"].items()}
        got = answer(row["action"], shown, row["line"])
        if not fits(row["want"], got, shown):
            (wrong if isinstance(got, dict) or got == "yes" else missed).append((row["line"], got))
    assert len(wrong) <= 1 and len(missed) <= 23, (wrong, missed)        # "make the table blue too" is a new request


def test_a_follow_up_is_about_the_thing_just_worked_on():
    wrong = []
    for row in (r for r in ROWS if r["kind"] == "after"):
        done = row["done"]
        on = follow.goes_on(row["line"], done["on"], SCENE.things, rig=done["action"] == "light_rig",
                            many=done["action"] == "scatter_copies")
        if on != (row["about"] == "it"):
            wrong.append((on, row["line"]))
    assert len(wrong) <= 18 and not any(on for on, _line in wrong), wrong


def test_a_number_builds_at_once_and_a_step_is_shown_first():
    talk = Conversation()
    talk.ask(Question("material", MATERIAL))
    step = talk.take("grey, and roughness should be more like 0.8", SCENE)
    assert step.kind == RUN and step.values["roughness"] == .8 and step.values["base_color"] == "gray"
    talk.ask(Question("material", MATERIAL))
    step = talk.take("softer, and grey", SCENE)
    assert step.kind == SHOW and step.question.values["roughness"] == .7 and step.question.values["base_color"] == "gray"
    step = talk.take("yes", SCENE)
    assert step.kind == RUN and step.values["roughness"] == .7


@pytest.mark.parametrize("line", ["make it wet leather", "why is the chair so dark?", "undo that", "brighten the key a stop"])
def test_what_no_setup_value_holds_closes_the_question(line):
    talk = Conversation()
    talk.ask(Question("material", MATERIAL))
    step = talk.take(line, SCENE)
    assert step.kind == MODEL and step.dropped.action == "material" and talk.waiting is None


def test_a_colour_the_setup_does_not_have_keeps_the_question():
    talk = Conversation()
    talk.ask(Question("material", MATERIAL))
    step = talk.take("teal and shinier", SCENE)
    assert step.kind == SAY and "no value for teal" in step.text and "0 to 1" in step.text and talk.waiting is not None
    step = talk.take("0, 0.5, 0.5 and shinier", SCENE)
    assert step.kind == SHOW and step.question.values["base_color"] == (0, .5, .5) and step.question.values["roughness"] == .3


def test_a_wish_for_another_thing_is_not_half_taken():
    assert detail.read("the chair and the table", Question("material", MATERIAL), SCENE)[0] == "several"
    assert detail.read("grey, and hide the lamp", Question("material", MATERIAL), SCENE)[0] is None


# -- in the panel --------------------------------------------------------------------------------

@pytest.fixture
def built(panel):
    """The chair's material was built a moment ago."""
    from dataclasses import replace
    panel.world = replace(panel.world, things=SCENE.things)
    panel._messages = []
    panel._last_edits = [{"op": "set_parm", "node": "/stage/fill_light", "parm": "exposure", "value": 1}]
    panel._recipe_admission, panel._recipe_prompted = None, True
    panel._recipe_chat = (getattr(panel, "_conversation_path", None), panel._messages)
    receipt = {"outcome": "built", "made": ["/stage/chair_metal", "/stage/assign_chair_metal"]}
    panel._recipe_done("material", {"target": "/world/chair", "metalness": 1.0}, "/stage", {"receipt": receipt, "receipt_text": "Built."}, None)
    return panel


def test_the_model_is_told_what_a_nameless_line_is_about(built):
    from synapse.panel import worked_on
    said = worked_on.context(built, "softer, and grey")
    assert "/world/chair" in said and "/stage/chair_metal" in said and "leave everything else" in said and "[" not in said
    assert built._last_edits == []                      # the fill light from before is not "it"
    assert worked_on.context(built, "now make the fill grey") == ""
    assert worked_on.context(built, "scatter 40 crates over the ground") == ""


def test_only_right_after_the_work(built):
    from synapse.panel import worked_on
    built._messages.append({"role": "user", "content": "how many lights are there?"})
    assert worked_on.context(built, "softer, and grey") == ""
    built._messages = []
    assert worked_on.context(built, "softer, and grey") == ""


def test_an_edit_that_set_nothing_new_does_not_point_at_an_older_one(built):
    from synapse.panel import worked_on
    built._last_edits = [{"op": "set_parm", "node": "/stage/key_light", "parm": "exposure", "value": 2}]
    worked_on.edited(built, ())
    assert worked_on.context(built, "a bit softer") == ""
    worked_on.edited(built)
    assert "key_light (exposure 2)" in worked_on.context(built, "a bit softer")


@pytest.mark.parametrize("line", ["roughness 0.45", "off white, bit creamy", "not metal, painted", "darker", "darken slightly pls", "softer, and grey"])
def test_a_follow_up_opens_no_second_material_and_no_light(built, monkeypatch, line):
    from synapse.panel import exposure_offer
    from test_exposure_offer import lights
    from test_prompt_panel import NO_MODEL
    monkeypatch.setattr(exposure_offer, "_scene_lights", lambda: lights())
    built.said.clear()
    assert built._send(line) is False and built.said == [NO_MODEL]


@pytest.mark.parametrize("line", ["make the lights darker", "one stop down", "make the key light darker"])
def test_a_light_that_is_named_is_still_a_light(built, monkeypatch, line):
    from synapse.panel import exposure_offer
    from test_exposure_offer import lights
    monkeypatch.setattr(exposure_offer, "_scene_lights", lambda: lights())
    built.said.clear()
    assert built._send(line) is True and "Exposure" in built.said[-1]
