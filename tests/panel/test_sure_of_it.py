"""A reply that leaves the reason open gets no line that says so again. One that names a cause does."""
import pytest

from synapse.panel.material_home import _names_the_flag
from synapse.panel.sure_of_it import leaves_it_open

OPEN = [
    "Hard to say right now, because looks and wear haven't been cooked.",
    "There isn't enough to go on; let me cook wear and look.",
    "No verdict yet. I can see the node names, but not their output.",
    "/stage/wear gives /materials/gold to /ball. Whether that lands, only a cook will show.",
    "Possible reasons:\n- the prim pattern matches nothing\n- the shader isn't connected\nI haven't ruled any of these out.",
    "Set the display flag on /stage/wear so the stage cooks, then ask me again.",
    "Give me a second, I'll look at the library first.",
    "The stage hasn't cooked because Houdini is in Manual mode, so I can't tell yet.",
]
SURE = [
    "Found it. The gold shader isn't wired to the output in the library.",                                   # Qwen's, in 22.0.508
    "I can see the shader isn't connected to the output. Wire it up.",
    "Your viewport is using Houdini GL, which never shows MaterialX.",
    "The stage is cached from before you made the material. Force a recook and it will update.",
    "I haven't looked at everything yet, but the material path is wrong.",
    "The stage hasn't cooked. The problem is the prim pattern on wear: use /ball/*.",
    "I'd need to check. The display flag is on the wrong node, though, and moving it to wear solves this.",
    "Hard to say without a cook. That said, the missing UVs are what's blocking it.",
    "",
]


@pytest.mark.parametrize("reply", OPEN)
def test_a_reply_that_does_not_know(reply):
    assert leaves_it_open(reply)


@pytest.mark.parametrize("reply", SURE)
def test_a_reply_that_names_a_cause(reply):
    assert not leaves_it_open(reply)


@pytest.mark.parametrize("reply, named", [
    ("The Material flag on gold is off.", True),
    ("Likely the shader inside the subnet isn't flagged as a material.", True),
    ("Could be the flag on the gold shader being off.", True),
    ("The display flag is on looks, so the material never shows.", False),
    ("The shader isn't connected. Wire it to the output.", False),
])
def test_the_flag_in_other_words(reply, named):
    assert _names_the_flag(reply) is named
