"""The small choice put to the local model: which lines pay for it, and what of its answer is believed."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tests")]
from synapse.prompts import dive, dive_pick as P  # noqa: E402
from synapse.prompts.world import World  # noqa: E402
from synapse.scene_recipes.names import NODE, Known  # noqa: E402

DATA = ROOT / "tests/data/prompts"
W = World(things=(Known("/obj/a/wall3", "color", NODE), Known("/obj/a/OUT", "null", NODE), Known("/obj/b/wall3", "box", NODE),
                  Known("/obj/a/onnx1", "onnx", NODE)),
          selection=("/obj/a/OUT",), network="/obj/c", network_known=True,
          panes={p: frozenset({"tint", "sizex"}) for p in ("/obj/a/wall3", "/obj/a/OUT", "/obj/b/wall3")}, carries={"/obj/a/OUT": ("Cd", "heat")})


def pick(question, node=None, what=None):
    return {"question": question, "node": node, "what": what}


def test_questions_are_worth_it_and_orders_are_not():
    rows = [json.loads(line) for name in ("dive_plain_a.jsonl", "dive_plain_b.jsonl") for line in (DATA / name).read_text(encoding="utf-8").splitlines()]
    asks, others = [r["line"] for r in rows if r["kind"] != "other"], [r["line"] for r in rows if r["kind"] == "other"]
    assert sum(map(P.worth, asks)) >= 0.95 * len(asks)
    assert sum(map(P.worth, others)) <= 0.25 * len(others)      # they only wait: the pick is checked


@pytest.mark.parametrize("line", ["make wall3 redder", "bring the key exposure down by one stop", "can you delete wall3?", "how do I make a pyro sim?", "hello",
                                  "/why tint", "why is it red and fix it", "add a light. what do you think?", "would you move the box up?", "", "why\nis it red",
                                  "set sizex to 3 on wall3, then tell me what it reaches"])
def test_an_order_or_small_talk_never_waits(line):
    assert not P.worth(line)


@pytest.mark.parametrize("answer, line, action, values", [
    (pick("why", "/obj/a/wall3", "tint"), "the tint on /obj/a/wall3 is doing jack", dive.WHY, {"node": "/obj/a/wall3", "what": "tint"}),
    (pick("trace", "OUT", "Cd"), "Cd at OUT, who's behind that", dive.TRACE, {"node": "/obj/a/OUT", "what": "Cd"}),
    (pick("trace", None, "heat"), "this heat, whose is it", dive.TRACE, {"node": "/obj/a/OUT", "what": "heat"}),
    (pick("reach", "this", None), "who cares about this", dive.REACH, {"node": "/obj/a/OUT"}),
    (pick("trace", None, "tint"), "this tint, whose is it", dive.TRACE, {"node": "/obj/a/OUT", "what": "tint", "setting": True}),
    (pick("model", "onnx1", None), "onnx1 fine with that?", dive.MODEL, {"node": "/obj/a/onnx1"}),
])
def test_a_pick_the_scene_bears_out(answer, line, action, values):
    got = P.reading(answer, line, W)
    assert got and got.action == action and dict(got.values) == values and not got.asks, got


@pytest.mark.parametrize("answer, line", [
    (pick("none"), "is it red"),
    (pick("why", "wall4", "tint"), "the tint on wall4 is doing jack"),            # not in the scene
    (pick("why", "wall3", "tint"), "the tint is doing jack"),                     # not in the line
    (pick("trace", "OUT", None), "OUT, who's behind that"),                       # nothing to follow
    (pick("trace", None, "sky"), "who made the sky"),                             # no such setting or value... of one word
    (pick("reach", None, "the whole mood"), "what does the whole mood reach"),
    (pick("model", None, None), "is the model fine"),                             # OUT reads no model file
    (pick("edit", "wall3", None), "wall3"), ("trace", "x"), (None, "x"), ({}, "x"), ({"question": ["why"]}, "x"),
    ({"question": "why", "node": 3, "what": None}, "why 3"),
])
def test_a_pick_nothing_bears_out_goes_to_the_chat(answer, line):
    if isinstance(answer, dict) and isinstance(answer.get("question"), list):
        with pytest.raises(TypeError):
            hash(answer["question"])
        answer = {"question": "?"}
    got = P.reading(answer, line, W)
    assert got is None or got.values.get("what") == "sky", got


def test_two_nodes_of_that_name_are_asked_about():
    got = P.reading(pick("why", "wall3", "tint"), "the tint on wall3 is doing jack", W)
    assert got.asks == "node" and set(got.options) == {"/obj/a/wall3", "/obj/b/wall3"} and "node" not in got.values


@pytest.mark.parametrize("answer, line", [
    (pick("why"), "onnx1 does jack, any idea"), (pick("reach", "this"), "onnx1, who cares about this"), (pick("trace", None, "Cd"), "Cd at onnx1, who is behind that")])
def test_the_selected_node_is_not_answered_for_another_the_line_names(answer, line):
    assert P.reading(answer, line, W) is None


def test_a_name_is_found_as_a_word_and_two_names_are_asked_about():
    world = World(things=tuple(Known("/obj/g/" + n, "box", NODE) for n in ("monkey", "key", "part1", "part2")), selection=("/obj/g/part1",), network="/obj/g")
    assert P.reading(pick("why", "key"), "is monkey the reason key does nothing", world).values["node"] == "/obj/g/key"
    both = P.reading(pick("why", "part1 and part2"), "part1 and part2 do nothing", world)
    assert both.asks == "node" and set(both.options) == {"/obj/g/part1", "/obj/g/part2"}


def test_without_a_selection_a_line_that_names_nothing_has_no_subject():
    bare = World(things=W.things)
    assert not P.has_subject("why is it red", bare) and P.has_subject("why is wall3 red", bare)
    assert P.reading(pick("why"), "why is it red", bare) is None


def test_the_question_as_it_was_understood():
    assert P.words(dive.WHY, {"node": "/stage/key"}) == "Why does /stage/key have no visible effect?"
    assert P.words(dive.TRACE, {"node": "/a/OUT", "what": "Cd"}) == "Where does Cd on /a/OUT come from?"
    assert P.words(dive.REACH, {"node": "/a/OUT", "what": "gain"}) == "What does gain on /a/OUT reach?"


@pytest.mark.parametrize("line", ["nuke wall3?", "wall3 redder?", "kill the noise on wall3?", "get rid of wall3?", "why don't you delete wall3"])
def test_an_order_that_ends_in_a_question_mark_does_not_wait(line):
    assert not P.worth(line)
    assert P.worth("would killing wall3 hurt anything") and P.worth("kill wall3, what breaks?")


@pytest.mark.parametrize("answer", [{"question": ["why"]}, {"question": {}}, {"question": 3}])
def test_an_odd_pick_is_no_pick(answer):
    assert P.reading(answer, "why is this doing nothing", W) is None


def test_a_name_that_is_not_here_is_not_answered_for_the_selected_node():
    for line in ("why is pyrosolver1 doing nothing", "why is /obj/a/gone doing nothing"):
        assert P.reading(pick("why"), line, W) is None
    assert P.reading(pick("why"), "why is this doing nothing", W).values["node"] == "/obj/a/OUT"


def test_a_name_that_starts_like_an_order_is_still_a_question():
    for line in ("drop off on light1 does nothing, why", "drop on wall3 does nothing"):
        assert P.worth(line), line
    assert not P.worth("pls nuke box1?") and not P.worth("go ahead and remove wall3?")
