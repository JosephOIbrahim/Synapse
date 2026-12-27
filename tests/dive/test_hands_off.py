""""Don't change anything" is an order to SYNAPSE. It had been read as the complaint that nothing changed."""
import pytest

from synapse.prompts import dive
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, Known

WORLD = World(things=(Known("/stage/key", "light", NODE), Known("/stage/fill", "light", NODE)), selection=("/stage/key",),
              network="/stage", network_known=True, read=True)


@pytest.mark.parametrize("line", (
    "how high is the key now? just the number, don't change anything", "what is the exposure on key? don\u2019t change anything",
    "the key looks wrong, tell me what you'd do but don't touch anything", "i moved the key earlier, describe it for me and don't change anything",
    "read the key's settings, no changes please", "i changed the key, check it, don't edit anything", "how is the key built, don't make any changes",
    "tell me about the key without changing anything", "i raised the key, give me your opinion and leave the scene as it is"))
def test_an_order_to_leave_the_scene_alone_goes_on_to_the_model(line):
    found = dive.read(line, WORLD)
    assert found is None or found.action != dive.WHY


@pytest.mark.parametrize("line", (
    "the sliders on key move but don't change anything", "my edits on key don't change anything", "moved the key and it doesn't change anything",
    "why does the key not change anything", "changed the key, not changing anything", "why did nothing change on key? please don't touch anything",
    "moved the key and nothing happened. don't change anything, just tell me why"))
def test_the_complaint_is_still_heard(line):
    found = dive.read(line, WORLD)
    assert found.action == dive.WHY and found.values["node"] == "/stage/key"
