"""Typed in the panel: where does it come from, why did nothing change, what does it reach.

Two lists hold the wordings. ``dive_asked.txt`` was written before the reader, so the number caught
is an honest one. ``dive_not_asked.txt`` must stay at zero."""
import json
from dataclasses import replace
from pathlib import Path

import pytest

from synapse.prompts import dive, reader
from synapse.prompts.conversation import MODEL, RUN, SHOW, Conversation
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, PRIM, Known

DATA = Path(__file__).parent / "data" / "prompts"
NODES = ("/obj/geo1", "/obj/geo2", "/obj/geo1/OUT", "/obj/geo2/OUT", "/obj/geo1/noise1", "/obj/geo1/ctrl",
         "/obj/geo1/hero_look", "/obj/geo1/scatter1", "/stage/key", "/stage/fill", "/stage/assign")
PICKED = "/obj/geo1/scatter1"
SCENE = World(things=(*(Known(p, "x", NODE) for p in NODES), Known("/hero/body", "Mesh", PRIM), Known("/lights/key", "RectLight", PRIM)),
              selection=(PICKED,))
#: A scene whose nodes are called what the near misses talk about.
AWKWARD = replace(SCENE, things=(*SCENE.things, *(Known("/obj/odd/" + n, "x", NODE) for n in (
    "color", "noise", "render", "camera", "light", "smoke", "geometry", "exposure", "curve", "gpu", "memory", "file",
    "lighting", "houdini", "roughness", "pscale", "karma", "scene", "vex", "python", "car", "viewport"))))


def lines(name):
    text = (DATA / name).read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line.strip() and not line.startswith("#")]


ASKED = [tuple(part.strip() for part in line.split(" | ")) for line in lines("dive_asked.txt")]
NOT_ASKED = lines("dive_not_asked.txt")
#: Wordings of the first list that go to the model. Each is a known miss, not a wrong answer.
MISSED = 2


def got(line, world=SCENE):
    found = reader.read(line, world)
    return found if found.action in dive.ACTIONS else None


def wanted(action, node, found):
    if found is None or found.action != "dive_" + action:
        return False
    if node == "?":
        return found.route == reader.ASK and found.asks == "node" and len(found.options) > 1
    return found.route == reader.ACT and found.values["node"] == (PICKED if node == "*" else node)


def test_what_a_supervisor_types_is_caught():
    assert len(ASKED) >= 80
    missed = [row for row in ASKED if not wanted(row[0], row[2], got(row[1]))]
    print("caught %d of %d" % (len(ASKED) - len(missed), len(ASKED)))
    # What isn't caught goes to the model. It is never answered as something else.
    assert [row for row in missed if got(row[1]) is not None] == []
    assert len(missed) <= MISSED, "\n".join(" | ".join(row) for row in missed)


def test_every_line_that_is_caught_makes_the_panel_look():
    assert [row[1] for row in ASKED if got(row[1]) and not reader.might(row[1])] == []


@pytest.mark.parametrize("world", [SCENE, AWKWARD, replace(SCENE, selection=()), World(read=False)])
def test_no_other_question_is_taken(world):
    assert len(NOT_ASKED) >= 120
    assert [line for line in NOT_ASKED if got(line, world)] == []
    assert [line for line in NOT_ASKED if got(line.capitalize() + "?", world)] == []


def test_the_second_list_too():
    rows = [tuple(part.strip() for part in line.split(" | ")) for line in lines("dive_asked_fresh.txt")]
    missed = [row for row in rows if not wanted(row[0], row[2], got(row[1]))]
    assert len(rows) == 40 and len(missed) <= 1 and all(got(row[1]) is None for row in missed)


@pytest.mark.parametrize("name", ["practice.jsonl", "plainer.jsonl", "fresh_a.jsonl", "fresh_b.jsonl", "fresh_traps.jsonl"])
def test_the_panels_other_requests_are_left_alone(name):
    texts = [json.loads(line)["text"] for line in (DATA / name).read_text(encoding="utf-8").splitlines()]
    assert len(texts) > 10 and [t for t in texts if dive.form(t)] == []


def test_a_name_on_several_nodes_is_asked_about_and_never_picked():
    found = got("where does Cd come from on OUT")
    assert found.route == reader.ASK and found.asks == "node" and found.options == ("/obj/geo1/OUT", "/obj/geo2/OUT")
    assert "node" not in found.values and found.values["what"] == "Cd"
    # Not even when one of them is selected.
    assert got("where does Cd come from on OUT", replace(SCENE, selection=("/obj/geo1/OUT",))).options == found.options


def test_nothing_or_several_selected_asks():
    none = got("why did nothing change", replace(SCENE, selection=()))
    assert (none.route, none.asks, none.options) == (reader.ASK, "node", ())
    two = got("trace Cd", replace(SCENE, selection=("/obj/geo1/noise1", "/obj/geo1/ctrl")))
    assert two.asks == "node" and two.options == ("/obj/geo1/noise1", "/obj/geo1/ctrl")


def test_a_name_that_is_not_there():
    found = got("where does Cd come from on nowhere1")
    assert found.asks == "node" and found.left == ("nowhere1",) and not found.options
    assert got("what does nowhere1 reach") is None and got("why does nowhere1 do nothing") is None


def test_a_path_is_taken_as_typed():
    """It may be inside a locked asset, which nobody read for names."""
    assert got("where does Cd come from on /obj/geo1/hero_look/shade/tint").values["node"] == "/obj/geo1/hero_look/shade/tint"


@pytest.mark.parametrize("line, what", [
    ("trace N", "N"), ("trace n", "N"), ("trace P", "P"), ("what sets @Tint", "Tint"), ("what sets v@Cd", "Cd"), ("what made the prim color", "primitive Cd"),
    ("trace the primvar tint", "tint"), ("what made group top", "group top"), ("trace the top group", "group top"),
    ("where does this colour come from", "color"), ("what sets the shader on key", "material"), ("trace cd", "Cd")])
def test_the_attribute_keeps_its_own_letters(line, what):
    assert got(line).values["what"] == what


def test_the_setting_that_was_changed_is_kept():
    assert got("I changed the exposure on key and nothing happened").values == {"what": "exposure", "node": "/stage/key"}
    assert got("why does changing the noise amplitude on noise1 do nothing").values["what"] == "noise amplitude"
    assert got("what does the amount slider on ctrl drive").values["what"] == "amount"
    assert got("what does this slider drive").values["slider"] is True


def test_two_requests_in_one_line_are_the_models():
    for line in [row[1] for row in ASKED if "?" not in row[1]][:60]:
        for more in (" and make it red", ", then fix it", " and tell me how to change it"):
            found = got(line + more)
            assert found is None, line + more


def test_learning_is_off_until_it_is_switched_on(monkeypatch):
    asks = {"what do these sliders do": "xray", "which sliders matter": "xray", "learn this node": "learn", "learn noise1": "learn",
            "make a fast copy of this": "learn", "make a fast copy of noise1": "learn"}
    monkeypatch.delenv("SYNAPSE_LEARN", raising=False)
    assert [line for line in asks if got(line)] == []
    monkeypatch.setenv("SYNAPSE_LEARN", "1")
    for line, mode in asks.items():
        found = got(line)
        assert found.action == "dive_learn" and found.values["mode"] == mode, line
        assert reader.waits(found)                      # a plan and a yes come first
    assert [line for line in ("learn houdini", "learn vex with me", "copy noise1", "what does this slider do") if got(line)] == []


# -- the question that waits --------------------------------------------------------------

def test_a_waiting_question_takes_the_node_and_then_runs():
    talk = Conversation()
    step = talk.take("where does Cd come from on OUT", SCENE)
    assert step.kind == SHOW and step.question.asks == "node"
    done = talk.take("2", SCENE)
    assert done.kind == RUN and done.values == {"what": "Cd", "node": "/obj/geo2/OUT"}


def test_a_look_is_run_at_once_and_anything_else_goes_to_the_model():
    assert Conversation().take("what does noise1 reach", SCENE).kind == RUN
    assert Conversation().take("why is my render noisy", SCENE).kind == MODEL


def test_the_answer_may_be_a_name_a_path_or_the_selection():
    options = ("/obj/geo1/OUT", "/obj/geo2/OUT")
    asked = {"what": "Cd"}
    assert dive.answer("the one on geo2", asked, options, SCENE) is None
    assert dive.answer("fill", asked, (), SCENE) == {"what": "Cd", "node": "/stage/fill"}
    assert dive.answer("this one", asked, (), SCENE)["node"] == PICKED
    assert dive.answer("/obj/geo1/hero_look/tint", asked, (), SCENE)["node"] == "/obj/geo1/hero_look/tint"
    assert dive.answer("OUT", asked, (), SCENE).options == options
    assert dive.answer("make it red", asked, options, SCENE) is None and dive.answer("no", asked, (), SCENE) is None


@pytest.mark.parametrize("line, action, values", [
    ("/trace Cd on /obj/geo1/OUT", "dive_trace", {"what": "Cd", "node": "/obj/geo1/OUT"}),
    ("/trace hero_look Cd", "dive_trace", {"what": "Cd", "node": "/obj/geo1/hero_look"}),
    ("/trace color", "dive_trace", {"what": "color", "node": PICKED}), ("/trace @myMask", "dive_trace", {"what": "myMask", "node": PICKED}),
    ("/trace exposure key", "dive_trace", {"what": "exposure", "node": "/stage/key"}),
    ("/why", "dive_why", {"node": PICKED}), ("/why noise1", "dive_why", {"node": "/obj/geo1/noise1"}),
    ("/why exposure on key", "dive_why", {"what": "exposure", "node": "/stage/key"}),
    ("/reach", "dive_reach", {"node": PICKED}), ("/reach ctrl", "dive_reach", {"node": "/obj/geo1/ctrl"}),
    ("/Reach /obj/geo1/ctrl/amount", "dive_reach", {"node": "/obj/geo1/ctrl/amount"})])
def test_the_slash_commands(line, action, values):
    found = dive.slash(line, SCENE)
    assert (found.action, found.asks) == (action, None) and dict(found.values) == values


def test_a_slash_command_without_enough_asks():
    assert dive.slash("/trace", SCENE).asks == "what"
    assert dive.slash("/trace Cd on OUT", SCENE).options == ("/obj/geo1/OUT", "/obj/geo2/OUT")
    assert dive.slash("/why", replace(SCENE, selection=())).asks == "node"
    assert dive.slash("/report", SCENE) is None and dive.slash("/tracer", SCENE) is None


def test_the_commands_list_offers_each_question_and_the_panel_answers_it():
    from synapse.panel.command_palette import COMMAND_PROMPTS, PANEL_ANSWERED_COMMANDS
    for command, action in (("/trace", "dive_trace"), ("/why", "dive_why"), ("/reach", "dive_reach")):
        assert command in PANEL_ANSWERED_COMMANDS
        assert dive.slash(command, SCENE).action == action
    assert got(COMMAND_PROMPTS["/models"][1]).action == "dive_model"


def test_where_does_this_come_from_is_trace_alone_on_the_selected_node():
    for line in ("where does this come from", "Where does this node come from?"):
        found = got(line)
        assert found.asks == "what" and dict(found.values) == {"node": PICKED} == dict(dive.slash("/trace", SCENE).values)
        assert got(line, replace(SCENE, selection=())) is not None


def test_what_feeds_a_node_is_asked_the_other_way_round():
    assert dict(got("what feeds noise1").values) == {"node": "/obj/geo1/noise1", "up": True}
    assert dict(got("what is feeding this node").values) == {"node": PICKED, "up": True}
    which = got("what feeds OUT")
    assert which.asks == "node" and which.options == ("/obj/geo1/OUT", "/obj/geo2/OUT") and which.values == {"up": True}
    assert "up" not in got("what does noise1 feed").values and got("what feeds the machine") is None
