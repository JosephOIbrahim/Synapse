"""Typed in the panel: what a .onnx model expects, why its node fails, which models a scene uses."""
from dataclasses import replace

import pytest

from synapse.prompts import dive, reader
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, Known
from test_prompt_dive import AWKWARD, SCENE, lines

ASKED = [tuple(part.strip() for part in line.split(" | ")) for line in lines("dive_model_asked.txt")]
PICKED = "/obj/geo1/onnx9"
WORLD = replace(SCENE, things=(*SCENE.things, *(Known("/obj/geo1/" + n, "x", NODE) for n in ("onnx1", "onnx9", "face_infer"))), selection=(PICKED,))
HARD = replace(AWKWARD, things=(*AWKWARD.things, *(Known("/obj/odd/" + n, "x", NODE) for n in ("model", "onnx", "node", "models", "inference"))))


def got(line, world=WORLD):
    found = reader.read(line, world)
    return found if found.action in dive.ACTIONS else None


def test_what_is_typed_about_a_model_is_caught():
    missed = []
    for mode, line, node in ASKED:
        found = got(line)
        want = {"node": {"*": PICKED, "-": "/"}.get(node, node), **({"what": mode} if mode != "why" else {})}
        if found is None or found.action != dive.MODEL or dict(found.values) != want:
            missed.append((line, found and (found.action, dict(found.values), found.asks)))
    assert len(ASKED) >= 60 and not missed, missed


def test_every_line_that_is_caught_makes_the_panel_look():
    assert [row[1] for row in ASKED if not reader.might(row[1])] == []


@pytest.mark.parametrize("world", [WORLD, HARD, World(read=False)])
def test_no_other_question_is_taken(world):
    rest = lines("dive_not_asked.txt")
    assert len(rest) >= 330
    assert [line for line in rest if got(line, world)] == []
    assert [line for line in rest if got(line.capitalize() + "?", world)] == []


def test_two_requests_in_one_line_are_the_models():
    for _, line, _ in ASKED:
        for more in (" and fix it", ", then make it work", " and tell me how to train it", " because I need it today"):
            assert got(line.rstrip("?") + more) is None, line + more


def test_with_nothing_selected_the_whole_scene_is_looked_through():
    empty = replace(WORLD, selection=())
    for line in ("why doesn't this onnx node work", "what does this model expect"):
        found = got(line, empty)
        assert found.route == reader.ACT and found.values["node"] == "/"


def test_several_selected_are_asked_about():
    found = got("what does this model expect", replace(WORLD, selection=("/obj/geo1/onnx1", PICKED)))
    assert found.asks == "node" and found.options == ("/obj/geo1/onnx1", PICKED)


def test_a_node_that_is_not_there_is_said():
    found = got("why doesn't onnx7 work")
    assert found.asks == "node" and found.left == ("onnx7",)
