"""What the model gets when a line goes through the panel itself: the notes beside an order, and what never gets there.

A test that hands the line straight to the chat worker leaves the panel's own steps out.
"""
import pytest

from synapse.panel import decision_action
from synapse.prompts import reader
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, PRIM, Known
from test_decisions_said import EXPOSURE, moved, standing, studio  # noqa: F401 -- fixtures
from test_prompt_panel import NO_MODEL, panel  # noqa: F401 -- fixture

ABOUT = "It is about the exposure of /stage/key, 5.5. It says nothing about the intensity of /stage/key"


@pytest.fixture
def decided(moved):     # noqa: F811
    moved._send("The key stays at 5.5, the client signed it off")
    moved._send("exposure")
    moved.said[:] = []
    return moved


def test_the_note_beside_an_order_has_the_confirmed_setting(decided):
    decided._send("relight this for the evening version, but the key goes to what the client signed off")
    assert NO_MODEL in decided.said
    (told,) = decision_action.context(decided)
    assert "\u201cThe key stays at 5.5\u201d" in told.replace(" (decided by the client)", "").replace(" (why: the client signed it off)", "").replace(", the client signed it off", "")
    assert ABOUT in told


def test_the_note_says_when_nobody_said_which_setting(moved):     # noqa: F811
    moved._send("The key stays at 5.5, the client signed it off")
    moved._decision_hint = None
    decision_action.about(moved, "relight this, but the key goes to what the client signed off")
    assert "hasn't said which setting its number is for. Ask, and set nothing from it" in moved._decision_hint


@pytest.mark.parametrize("line", ["which setting of the key did the client approve, and at what value?", "what did we decide about the key, and which setting is it?"])
def test_a_question_about_it_is_answered_from_the_record(decided, line):
    assert decided._send(line) is True
    assert NO_MODEL not in decided.said and "exposure: 5.5" in decided.said[-1]


@pytest.mark.parametrize("line", ["the key has the wrong level, use the one we agreed on", "use the key level we agreed on", "the key drifted, go back to what the client approved"])
def test_an_order_that_only_points_back_is_never_saved(decided, line):
    before = [d["id"] for d in standing(decided)]
    decided._send(line)
    decided.scene.nodes["/stage/key"].values[EXPOSURE] = 5.5        # now there is nothing to put back either
    decided._send("no")
    decided._send(line)
    assert [d["id"] for d in standing(decided)] == before


@pytest.mark.parametrize("line", ["use the one we agreed on", "use the lens we agreed on", "the key is too dark, use the exposure we agreed on"])
def test_with_nothing_decided_it_is_not_saved_either(studio, line):     # noqa: F811
    studio._send(line)
    assert standing(studio) == []


@pytest.mark.parametrize("line", ["denoiser off on finals, use the sampling we agreed on", "cryptomatte on everything too, keep the naming we agreed on",
                                  "we moved to nuke, use the naming we agreed on", "we changed studios, keep the naming we agreed on", "everything off the farm, use the cache we agreed on",
                                  "no denoiser on finals, use the sampling we agreed on", "keep the lens the client approved"])
def test_a_rule_beside_it_is_still_saved(studio, line):     # noqa: F811
    studio._send(line)
    assert len(standing(studio)) == 1


@pytest.mark.parametrize("line,goes_on", [
    ("i need a new camera looking at the base of the vase", True), ("add a camera on the vase, near the base", True), ("add a camera on the back of the vase", True),
    ("add a 35mm camera on the vase", False), ("put a camera back on the vase", False),
    ("add a camera on the vase's back", True), ("add a camera on the vase and let's back it off a bit", False)])
def test_a_camera_card_never_drops_the_part(line, goes_on):
    world = World((Known("/shot/vase", "Mesh", PRIM), Known("/cameras/shot_cam", "Camera", PRIM), Known("/stage/shot_cam", "camera", NODE)),
                  "/stage", (), ("/cameras/shot_cam",), (), {}, True)
    assert (reader.read(line, world).route == "pass") is goes_on
