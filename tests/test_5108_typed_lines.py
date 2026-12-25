"""5.108 review: which lines about lights and cameras SYNAPSE builds from, and which rows may be shown."""
import pytest

from qt_stub_window import need_real_qt
from synapse.prompts import reader
from synapse.prompts.world import World
from synapse.scene_recipes.names import PRIM, Known

STAGE = World(things=(Known(path="/world/crate", kind=PRIM, type="Mesh"),))


@pytest.mark.parametrize("line", [
    "light the crate, kill the rim light", "light it, no rim", "lay the lights out", "put some lights down",
    "dim moody lighting", "set up dim lighting", "lights please", "i'd like a light rig", "give me nice lights",
    "nice soft lights on the crate", "can you add a light rig", "light rig"])
def test_a_line_that_asks_for_lights_is_read(line):
    got = reader.read(line, STAGE)
    assert got.route in (reader.ACT, reader.ASK) and got.action == "light_rig", got


@pytest.mark.parametrize("line", ["add a camera", "camera please", "a nice camera", "i'd love a camera"])
def test_a_line_that_asks_for_a_camera_is_read(line):
    assert reader.read(line, STAGE).action == "camera"


@pytest.mark.parametrize("line", [
    "great camera", "nice lights", "the lights", "the camera", "lovely lighting", "what a great camera",
    "i'd add a light rig", "i would add a camera", "you could add a light rig", "we could light it",
    "turn the lights off", "kill the lights", "kill the rim light", "dim the lights", "turn off all the lights",
    "lights off", "switch the key and fill lights off", "hide the lights", "dim the key light",
    "can you tell me why the lights are black", "could you explain why the camera is wrong",
    "can you tell me what lights do"])
def test_a_remark_an_idea_or_a_question_builds_nothing(line):
    assert reader.read(line, STAGE).route == reader.PASS


def test_every_tool_row_names_a_tool_the_panel_gives_a_model():
    need_real_qt()
    from synapse.panel import tool_palette
    from synapse.panel.worker_policy import is_tool_advertised_for_worker
    named = [r["send"].split("`")[1] for r in tool_palette._load_entries() if r["send"].startswith("Use the `")]
    assert len(named) > 40 and all(map(is_tool_advertised_for_worker, named))


@pytest.mark.parametrize("prompt,to_model", [
    ("/updates", False), ("Render the current scene at draft quality (render_progressively).", False),
    ("make a sand pile", False), ("Use the `houdini_stage_info` tool.", True)])
def test_a_render_row_stays_with_the_panel(prompt, to_model):
    need_real_qt()
    from types import SimpleNamespace
    from synapse.panel import tool_palette
    from synapse.panel.synapse_panel import SynapsePanel
    if prompt.startswith("Render"):
        assert prompt in {r["send"] for r in tool_palette._load_entries()}
    sent = []
    SynapsePanel._on_tool_picked(SimpleNamespace(_send=lambda text, to_model: sent.append(to_model)), prompt)
    assert sent == [to_model]
