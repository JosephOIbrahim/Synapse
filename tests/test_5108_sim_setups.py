"""A sand pile and a soft-body drop by typed request: what is read, built and said.

The stand-in Houdini takes its node types and parameters from the 22.0.508 list, as
in test_sims_h22. That both simulations cook is checked by assay_h22_sims_cook.py.
"""
import contextlib

import pytest

from synapse.prompts import reader
from synapse.prompts.world import World
from synapse.sims import cache_job, h22_recipes, setups
from test_prompt_panel import panel  # noqa: F401 -- fixture
from test_sims_h22 import CatalogHou, FakeNode


@pytest.fixture
def hou(monkeypatch):
    h = CatalogHou()
    h.steps = []

    @contextlib.contextmanager
    def group(label):
        h.steps.append(label)
        yield
    h.undos = type("Undos", (), {"group": staticmethod(group)})()
    h.node = h.registry.get
    h.frame = lambda: 1.0

    def destroy(node):
        node._parent._children.remove(node)
        for path in [p for p in h.registry if p == node.path() or p.startswith(node.path() + "/")]:
            del h.registry[path]
    monkeypatch.setattr(FakeNode, "destroy", destroy, raising=False)
    return h


@pytest.mark.parametrize("line, which", [
    ("make a sand pile", "sand_pile"), ("Build me a small MPM sand pile sim", "sand_pile"),
    ("simulate a pile of sand", "sand_pile"), ("make a soft-body drop", "jello_drop"),
    ("create a jello drop simulation", "jello_drop"), ("drop a soft body", "jello_drop"),
    ("I want a sand pile sim", "sand_pile"), ("I want to make a soft-body drop", "jello_drop"),
])
def test_a_request_is_read(line, which):
    got = reader.read(line, World())
    assert (got.route, got.action, got.values) == (reader.ACT, "sim_setup", {"which": which})


@pytest.mark.parametrize("line", [
    "how do I make a sand pile?", "make a sand pile material", "don't make a sand pile", "make the sand pile taller",
    "i want jelly", "I need a sand pile", "give me jello", "jelly", "sand pile",
    "I made a sand pile yesterday", "delete the sand pile", "make a sand pile and render it", "drop the box",
    "what is a soft body drop?", "make a sand castle",
])
def test_anything_else_is_not(line):
    assert reader.read(line, World()).action != "sim_setup"


@pytest.mark.parametrize("which", list(setups.SETUPS))
def test_it_builds_in_its_own_object_with_a_cache_that_is_shown(hou, which):
    made = setups.make(which, hou)
    assert made["home"] == "/obj/" + which and len(hou.steps) == 1
    cache = hou.node(made["cache"])
    assert cache_job.is_file_cache(cache) and cache.display is True
    assert [n.path() for n in cache.inputs()] == [made["sim"]]
    assert cache.parm("loadfromdisk").eval() == 0
    said = setups.words(which, made)
    assert made["home"] in said and "frames 1 to 24" in said and "—" not in said


def test_past_the_first_frame_nothing_is_simulated_to_draw_it(hou):
    hou.frame = lambda: 1001.0
    made = setups.make("sand_pile", hou)
    assert hou.node(made["home"]).display is False
    assert "turn on the display flag of /obj/sand_pile" in setups.words("sand_pile", made)


def test_a_failed_build_leaves_nothing(hou, monkeypatch):
    def broken(*a, **k):
        raise h22_recipes.ParmMissingError("no such parm")
    monkeypatch.setattr(h22_recipes, "cache_sim_versioned", broken)
    with pytest.raises(h22_recipes.ParmMissingError):
        setups.make("sand_pile", hou)
    assert hou.obj.children() == []


def test_the_panel_builds_it_and_says_what_is_not_done(panel, monkeypatch):  # noqa: F811
    import sys
    from synapse.server import main_thread
    monkeypatch.setitem(sys.modules, "hou", sys.modules.get("hou") or type(sys)("hou"))
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, *a, **k: fn())
    panel._spatial_launch = lambda work: work()
    panel._spatial_run_on_main = lambda fn: fn()
    made = {"home": "/obj/sand_pile", "sim": "/obj/sand_pile/OUT", "cache": "/obj/sand_pile/c", "frames": [1, 24]}
    monkeypatch.setattr(setups, "make", lambda which, hou: made)
    panel._send("make a sand pile")
    assert any("/obj/sand_pile" in t and "Nothing was simulated or written yet" in t for t in map(str, panel.said))
