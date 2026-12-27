"""A simulation without a tested setup: SYNAPSE says so, and says what it can build."""
import pytest

from synapse.prompts import reader, untested
from synapse.prompts.world import World
from test_prompt_panel import panel  # noqa: F401 -- the fixture

ASKS = {
    "a water simulation": ("make a water sim", "simulate water pouring into a glass", "can you build a flip simulation?", "make a splash",
                           "I want to make a waterfall", "build a fluid simulation and play it"),
    "an ocean simulation": ("create an ocean simulation",),
    "a fire simulation": ("set the kettle on fire", "light the kettle on fire", "make a fire behind the barn", "add a campfire on the ground"),
    "an explosion": ("make an explosion", "make the crate explode", "create a big explosion over the table"),
    "fire or explosions": ("set up a pyro sim",),
    "a breaking simulation": ("make this break", "make the crate shatter", "shatter this", "build an rbd sim", "make a rigid body simulation",
                              "I want this to fall apart", "simulate the wall collapsing"),
    "a rope simulation": ("make a rope sim", "simulate a rope"),
    "a hair simulation": ("make a vellum hair sim",),
    "a balloon simulation": ("make a balloon sim", "make this inflate"),
    "a snow, mud or lava simulation": ("make a snow simulation", "build an mpm sim"),
    "a particle simulation": ("make a particle sim", "make some sparks"),
    "a crowd simulation": ("make a crowd simulation",),
    "a tornado": ("make a tornado",),
    "a melting simulation": ("make this melt",),
}
#: Someone's own plan, a model or a look, a question, or a simulation that is there already.
LEFT = (
    "make a rope", "make a river bed", "make a fire material", "make a fire hydrant", "add a fire light", "make a chain link fence", "make the water bluer",
    "how do I make a fire?", "what is a flip sim?", "why does the crate explode?", "make the explosion bigger", "make the fire rise faster",
    "create a flip solver and wire the box into it", "make a water sim with a FLIP Solver", "set the viscosity to 10 on /obj/water/flipsolver1",
    "add a particle fluid surface after the water sim", "make a new water material", "cache the water sim", "delete the fire sim",
    "render the explosion", "make a wave deformer", "break the connection", "make the grid collapse its rows", "make a break in the wall geometry node",
    "burn in the frame number", "make a sea of trees", "create a snow shader", "fix the rbd sim", "make my water simulation splash less",
    "make a hair brush", "string these nodes together", "explode this into pieces", "make a wire frame render", "pop open the network",
)


@pytest.mark.parametrize("name, line", [(name, line) for name, lines in ASKS.items() for line in lines])
def test_an_order_for_an_untested_simulation_is_answered(name, line):
    got = reader.read(line, World())
    assert (got.route, got.action, got.values) == (reader.ACT, "sim_untested", {"name": name})
    assert reader.might(line)


@pytest.mark.parametrize("line", LEFT)
def test_the_rest_is_left_alone(line):
    assert reader.read(line, World()).action != "sim_untested"


@pytest.mark.parametrize("line, action", [
    ("make a sand pile", "sim_setup"), ("make a jello sim", "sim_setup"), ("make a cloth sim", "cloth_make"), ("make a smoke test", "smoke_make"),
    ("make a fire", "fire_make"), ("add a small campfire", "fire_make"), ("set this on fire", "fire_make")])
def test_what_has_a_setup_is_built(line, action):
    assert reader.read(line, World()).action == action


def test_the_answer_offers_only_what_ran_in_houdini(monkeypatch):
    from synapse.sims import cloth, pyro
    monkeypatch.setattr(cloth, "PROVEN_IN_HOUDINI", True)
    monkeypatch.setattr(pyro, "PROVEN_IN_HOUDINI", False)
    said = untested.words("a water simulation")
    assert said.startswith("SYNAPSE has no tested setup for a water simulation yet, so nothing was built.")
    assert "make a cloth sim" in said and "smoke" not in said and "\u2014" not in said
    monkeypatch.setattr(pyro, "PROVEN_IN_HOUDINI", True)
    assert "make a smoke test" in untested.words("fire or explosions")


def test_a_fire_it_cannot_place_is_told_what_the_fire_starts_from(monkeypatch):
    from synapse.sims import fire
    monkeypatch.setattr(fire, "PROVEN_IN_HOUDINI", False)
    said = untested.words("a fire simulation")
    assert "starts from one object in your scene, or from a small ring" in said and "**make a fire test**" in said
    assert said.count("make a fire test") == 1 and "hasn't been tested in Houdini yet" in said
    monkeypatch.setattr(fire, "PROVEN_IN_HOUDINI", True)
    assert "hasn't been tested" not in untested.words("a fire simulation")
    assert "make a fire test" in untested.words("an explosion")


def test_every_line_it_offers_builds_something():
    for line in ("make a sand pile", "make a soft-body drop", "make a cloth sim", "make a smoke test"):
        assert line in untested.words("an explosion") or line == "make a smoke test"
        assert reader.read(line, World()).action in ("sim_setup", "cloth_make", "smoke_make")


def test_the_same_line_again_goes_to_the_model(panel):  # noqa: F811
    from synapse.panel import prompt_drive
    said = []
    panel._chat.append_synapse_message = lambda text, **kw: said.append(text)
    assert prompt_drive.take(panel, "make a water sim") is True
    assert len(said) == 1 and "no tested setup for a water simulation" in said[0]
    assert prompt_drive.take(panel, "Make a water sim") is None, "the model's now"
    assert prompt_drive.take(panel, "make a water sim") is True, "and asked once more, it is answered again"


@pytest.mark.parametrize("provider, model, address, here", [
    ("custom", "my-model", "http://127.0.0.1:18442/v1", True), ("custom", "my-model", "https://models.example.com/v1", False),
    ("ollama", "qwen3:8b", "http://localhost:11434", True), ("ollama", "glm-5:cloud", "http://localhost:11434", False),
    ("claude", "claude-opus", "", False), ("gone", "", "", False)])
def test_only_a_model_on_this_machine_is_answered_for(monkeypatch, provider, model, address, here):
    from types import SimpleNamespace
    from urllib.parse import urlsplit

    from synapse.panel import prompt_drive, prompt_world
    parts = urlsplit(address)
    made = SimpleNamespace(id=provider, model_identity=model, _get_endpoint=lambda: (parts.scheme, parts.netloc, parts.path or "/api/chat"))
    panel = SimpleNamespace(_make_provider=lambda: made, _connection_facts={})
    monkeypatch.setattr(prompt_drive, "_hou", lambda: None)
    monkeypatch.setattr(prompt_drive, "_models", lambda panel: {})
    monkeypatch.setattr(prompt_world, "gather", lambda *a, **k: World())
    line = "make a water sim"
    world = prompt_drive._world(panel, line)
    assert world.local_model is here
    assert (reader.read(line, world).action == "sim_untested") is here
    assert prompt_drive._world(panel, "make a smoke test").local_model, "the model is looked at only for such a line"


def test_a_panel_without_a_model_leaves_the_line_alone():
    from types import SimpleNamespace

    from synapse.panel import prompt_drive

    def none():
        raise ValueError("This engine is unavailable. Choose Connect models.")
    assert prompt_drive._model_is_here(SimpleNamespace(_make_provider=none)) is False
