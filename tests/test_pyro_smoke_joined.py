"""A typed line all the way through: read, built, explained, moved a step and checked.

The other smoke tests stand in for the part next door. Here the panel, the reader, the builder,
the guide and the check are the real ones, on one stand-in scene. Nothing simulates: the frame
the check reads is made up.
"""
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from synapse.panel import prompt_drive
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, Known
from synapse.sims import pyro
from test_prompt_panel import NO_MODEL, panel  # noqa: F401 -- fixture
from test_pyro_smoke_check import Geo as Frame, Volume, column
from test_sims_h22 import FakeParm
from test_vellum_cloth_build import Hou, box, value


@pytest.fixture
def seat(panel, monkeypatch):  # noqa: F811
    """The panel over a scene with a crate one unit across, on the floor and selected."""
    from synapse.server import main_thread
    monkeypatch.setattr(FakeParm, "setExpression", lambda self, text, language: None, raising=False)
    monkeypatch.setattr(Hou, "exprLanguage", SimpleNamespace(Hscript="hscript"), raising=False)
    hou = Hou()
    hou.add("crate", box(1.0, (0., .5, 0.)))
    monkeypatch.setitem(sys.modules, "hou", hou)
    monkeypatch.setattr(prompt_drive, "_hou", lambda: hou)
    monkeypatch.setattr(prompt_drive, "_hip", lambda: "")
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, *a, **k: fn())
    monkeypatch.setattr(panel, "_show_turn_receipt", lambda *a, **k: None)
    panel._spatial_launch = lambda work: work()
    panel._spatial_run_on_main = lambda fn: fn()

    def world(_panel, _line):
        known = tuple(Known(p, n.type().name(), NODE) for p, n in list(hou.registry.items()) if p.startswith("/obj/"))
        plain = World(things=known, selection=panel.selected, network="/obj")
        return World(things=known, selection=panel.selected, network="/obj", smokes=prompt_drive._smokes(hou, plain))
    monkeypatch.setattr(prompt_drive, "_world", world)
    panel.hou, panel.selected = hou, ("/obj/crate",)
    return panel


def built(seat, path):
    """The object, which finds its nodes by name as Houdini's does."""
    home = seat.hou.node(path)
    home.node = lambda name: seat.hou.node(home.path() + "/" + name)
    return home


def cook(home, smoke):
    """Give the built nodes the frame a solver would leave."""
    source = {name: Volume(np.full((4, 4, 4), 1.0)) for name in ("density", "temperature")}
    for role, volumes in (("rasterize", source), ("solver", smoke), ("cache", smoke)):
        node = home.node(pyro._about(home, pyro.KEY)[role])
        node.needsToCook = lambda: False
        node.geometry = lambda output=0, volumes=volumes: Frame(volumes)
        node.errors = lambda: ()


def test_make_this_smoke_from_the_line_to_the_check(seat):
    seat._send("make this smoke")
    home = built(seat, "/obj/crate_smoke")
    assert "/obj/crate/OUT now gives off smoke in /obj/crate_smoke" in seat.said[-1]

    seat._send("what does fade do")
    assert "Dissipation on /obj/crate_smoke/smoke_solver is 0.05." in seat.said[-1], "the guide reads the node the builder made"

    seat._send("make the smoke rise slower")
    assert "**Rise** was 0.2 and is now 0.1." in seat.said[-1]
    assert value(seat.hou, "/obj/crate_smoke/smoke_solver", "buoyancylift") == pytest.approx(0.1)

    seat.hou.now = 24.0
    cook(home, column())
    seat._send("check the smoke")
    said = seat.said[-1]
    assert said.startswith("Frame 24: ") and "none failed" in said, said
    assert "Moving up, passed" in said and "Limit box, passed" in said and "Floor, passed" in said
    assert NO_MODEL not in seat.said


def test_the_limit_box_and_the_voxels_the_builder_set_are_what_the_check_measures(seat):
    seat._send("make this smoke")
    home = built(seat, "/obj/crate_smoke")
    seat.hou.now = 24.0
    top = {name: Volume(v.values, corner=(-0.5, 7.5, -0.5)) for name, v in column(high=40).items()}
    cook(home, top)                                 # the crate is 1 tall and the box leaves 8 above it
    seat._send("check the smoke")
    assert "Limit box, failed" in seat.said[-1] and "at the top of its limit box" in seat.said[-1]
    assert "The source is about 20 voxels long." in seat.said[-1]


def test_the_test_scene_is_built_explained_and_checked(seat):
    seat.selected = ()
    seat._send("make a smoke test")
    home = built(seat, "/obj/smoke_test")
    assert "a small ring on the floor gives off smoke" in seat.said[-1]
    seat._send("make the smoke finer")
    assert "**Detail** was 0.05 and is now 0.04." in seat.said[-1]
    assert value(seat.hou, "/obj/smoke_test/smoke_volumes", "voxelsize") == pytest.approx(0.04), "the source follows the solver"
    for node in home.children():
        node.needsToCook = lambda: True
    seat._send("check the smoke")
    assert seat.said[-1].startswith("The smoke isn't simulated at frame 1 yet.")
