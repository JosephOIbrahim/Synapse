""""Cache the sim" in a scene that has no File Cache yet.

It went to the model, which named a button that does not exist. Now SYNAPSE offers the node, or says
there is nothing to add one after. That it cooks nothing is checked in Houdini by the PC step.
"""
import contextlib

import pytest

from synapse.prompts import reader
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, Known
from synapse.sims import cache_job, first_cache, h22_recipes
from test_prompt_panel import panel  # noqa: F401 -- fixture
from test_sims_h22 import CatalogHou, FakeNode, _Conn


def scene(*nodes, **kw):
    return World(things=tuple(Known(p, t, NODE) for p, t in nodes), **kw)


SMOKE = ("/obj/plume/pyrosolver1", "pyrosolver")
TANK = ("/obj/tank/flipsolver1", "flipsolver::2.0")


@pytest.mark.parametrize("line", [
    "cache the sim", "Cache the simulation please", "cache this sim to disk", "can you cache the smoke sim?",
    "write the sim to disk", "bake the simulation to disk", "make me a sim cache", "cache it", "cache out the smoke"])
def test_one_solver_is_offered_a_cache(line):
    got = reader.read(line, scene(SMOKE))
    assert (got.route, got.action, got.values.get("node")) == (reader.ASK, "cache_add", SMOKE[0]), got


@pytest.mark.parametrize("line", [
    "bake the smoke", "pls write the smoke to disk rn", "cahce the smoke sim", "time to cache. do it",
    "render nothing yet, just cache the sim to disk", "Start caching the simulation, I'm heading to lunch."])
def test_other_wordings_are_heard_and_worth_a_look_at_the_scene(line):
    assert reader.might(line) and reader.read(line, scene(SMOKE)).action == "cache_add"


def test_the_model_is_told_there_is_no_file_cache(monkeypatch):
    """For a wording that isn't heard: it once named a "Save Fluid to Disk" button."""
    from types import SimpleNamespace
    from synapse.panel import cache_line, named_node, prompt_world
    node = lambda kind: SimpleNamespace(type=lambda: SimpleNamespace(name=lambda: kind))  # noqa: E731
    there = [node("pyrosolver")]
    monkeypatch.setattr(named_node, "_look", lambda fn, *_a: fn(None))
    monkeypatch.setattr(prompt_world, "_nodes", lambda _hou: (there, True, False))
    assert "no File Cache node" in cache_line.line("where do I press to cache my fluid?")
    assert cache_line.line("make the box taller") == ""
    there.append(node("filecache::2.0"))
    assert cache_line.line("where do I press to cache my fluid?") == ""


def test_two_solvers_are_asked_about_and_a_name_settles_it():
    got = reader.read("cache the sim", scene(SMOKE, TANK))
    assert got.asks == "node" and got.options == (SMOKE[0], TANK[0])
    assert reader.read("cache the tank sim", scene(SMOKE, TANK)).values == {"node": TANK[0]}


def test_with_no_solver_it_says_so():
    assert reader.read("cache the sim", scene(("/obj/geo1/box1", "box"))).action == "cache_none"
    # a solver inside a DOP network has no geometry wire to put a File Cache on
    inside = scene(("/obj/dop", "dopnet"), ("/obj/dop/flipsolver1", "flipsolver"))
    assert reader.read("cache the sim", inside).action == "cache_none"


@pytest.mark.parametrize("line", [
    "how do I cache the sim?", "don't cache the sim yet", "why is the sim slow", "make the sim faster", "run the sim",
    "clear the cache", "I cached the sim yesterday", "add a file cache after box1", "what does caching a sim do?",
    "start the simulation", "save the sim settings", "make a smoke sim"])
def test_other_lines_are_not_taken(line):
    assert reader.read(line, scene(SMOKE)).action not in ("cache_add", "cache_none")


def test_nothing_is_claimed_of_a_scene_that_was_not_read_or_has_an_older_file_cache():
    assert reader.read("cache the sim", scene(SMOKE, read=False)).action not in ("cache_add", "cache_none")
    assert reader.read("cache the sim", scene(SMOKE, ("/obj/plume/old", "filecache"))).action not in ("cache_add", "cache_none")


def test_a_file_cache_that_is_there_is_written_as_before():
    world = scene(SMOKE, ("/obj/plume/c", "filecache::2.0"), caches=("/obj/plume/c",))
    assert reader.read("cache the sim", world).action == "cache_start"


@pytest.fixture
def hou(monkeypatch):
    h = CatalogHou()
    h.steps, h.node = [], h.registry.get
    h.playbar = type("Bar", (), {"frameRange": staticmethod(lambda: (1.0, 96.0))})()

    @contextlib.contextmanager
    def group(label):
        h.steps.append(label)
        yield
    h.undos = type("Undos", (), {"group": staticmethod(group)})()
    monkeypatch.setattr(FakeNode, "isDisplayFlagSet", lambda n: bool(getattr(n, "display", False)), raising=False)
    monkeypatch.setattr(_Conn, "outputIndex", lambda c: 0, raising=False)
    plain = FakeNode.setInput
    monkeypatch.setattr(FakeNode, "setInput", lambda n, index, source, stream=0: plain(n, index, source))
    monkeypatch.setattr(FakeNode, "isRenderFlagSet", lambda n: False, raising=False)
    return h


def test_what_reads_another_output_of_the_solver_keeps_reading_it(hou, monkeypatch):
    geo = hou.obj.createNode("geo", "wall")
    sim, pieces, joints = (geo.createNode(t, n) for t, n in (("rbdbulletsolver", "sim1"), ("null", "OUT"), ("null", "JOINTS")))
    pieces.setInput(0, sim)
    joints.setInput(0, sim)
    monkeypatch.setattr(_Conn, "outputIndex", lambda c: 1 if c.outputNode() is joints else 0, raising=False)
    made = first_cache.add(sim.path(), hou)
    assert pieces.inputs()[0].path() == made["cache"] and joints.inputs()[0] is sim


@pytest.mark.parametrize("solver, kind", [("pyrosolver", "filecache"), ("vellumsolver", "vellumio")])
def test_it_stands_after_the_solver_and_takes_the_view(hou, solver, kind):
    geo = hou.obj.createNode("geo", "plume")
    sim, after = geo.createNode(solver, "sim1"), geo.createNode("null", "OUT")
    after.setInput(0, sim)
    sim.setDisplayFlag(True)
    made = first_cache.add(sim.path(), hou)
    cache = hou.node(made["cache"])
    assert cache_job.is_file_cache(cache) and cache.type().name().startswith(kind) and len(hou.steps) == 1
    assert [n.path() for n in after.inputs()] == [cache.path()] and cache.inputs()[0] is sim
    assert cache.display is True and cache.parm("loadfromdisk").eval() == 0
    said = first_cache.words(made)
    assert "frames 1 to 96" in said and "Nothing was simulated or written yet" in said


def test_a_failed_build_puts_the_wires_back(hou, monkeypatch):
    geo = hou.obj.createNode("geo", "plume")
    sim, after = geo.createNode("pyrosolver", "sim1"), geo.createNode("null", "OUT")
    after.setInput(0, sim)

    def broken(*a, **k):
        raise h22_recipes.ParmMissingError("no such parm")
    monkeypatch.setattr(FakeNode, "destroy", lambda n: n._parent._children.remove(n), raising=False)
    monkeypatch.setattr(h22_recipes, "set_menu", broken)
    with pytest.raises(h22_recipes.ParmMissingError):
        first_cache.add(sim.path(), hou)
    assert [n.path() for n in after.inputs()] == [sim.path()] and len(geo.children()) == 2


def test_the_panel_asks_and_adds_only_after_yes(panel, monkeypatch):  # noqa: F811
    import sys
    monkeypatch.setitem(sys.modules, "hou", sys.modules.get("hou") or type(sys)("hou"))
    panel.world, added = scene(SMOKE), []
    made = {"cache": "/obj/plume/c", "sim": SMOKE[0], "frames": (1, 96), "kind": "File Cache"}
    monkeypatch.setattr(first_cache, "add", lambda path, hou: added.append(path) or made)
    panel._send("cache the sim")
    assert not added and "no File Cache node in this scene yet" in panel.said[-1] and SMOKE[0] in panel.said[-1]
    panel._send("yes")
    assert added == [SMOKE[0]] and "Added /obj/plume/c" in panel.said[-1]
    panel.world = scene()
    panel._send("cache the sim")
    assert "no File Cache node" in panel.said[-1] and "Nothing was written" in panel.said[-1]
