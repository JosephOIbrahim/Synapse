"""A typed line all the way through: read, built, explained, cached by name and checked.

The other cloth tests stand in for the part next door. Here the panel, the reader, the builder,
the guide and the check are the real ones, on one stand-in scene. Nothing simulates: the frame
the check reads is made up.
"""
import sys

import pytest

from synapse.panel import prompt_drive
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, Known
from synapse.sims import cloth
from test_prompt_panel import NO_MODEL, panel  # noqa: F401 -- fixture
from test_vellum_cloth_build import Hou, box, sheet, value
from test_vellum_cloth_check import Geo as Frame


@pytest.fixture
def seat(panel, monkeypatch):  # noqa: F811
    """The panel over a scene with a flag and a table, the flag selected."""
    from synapse.server import main_thread
    hou = Hou()
    hou.add("flag", sheet(40, y=2.0))
    hou.add("table", box(center=(0., .5, 0.)))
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
        return World(things=known, selection=panel.selected, network="/obj", cloths=prompt_drive._cloths(hou, plain))
    monkeypatch.setattr(prompt_drive, "_world", world)
    panel.hou, panel.selected = hou, ("/obj/flag",)
    return panel


def cook(hou, home, low=0.0):
    """Give the built nodes the frame a solver would leave: the sheet, lower down."""
    about = cloth._about(home)
    nodes = {k: home.hou.node(home.path() + "/" + about[k]) for k in ("constraints", "solver", "cache")}
    rest = sheet(40, y=2.0)
    pairs = sorted({tuple(sorted(e)) for f in rest.faces for e in zip(f, f[1:] + f[:1])})
    for role, node in nodes.items():
        at = [(x, y - (0 if role == "constraints" else low), z) for x, y, z in rest.at]
        lines = Frame(at, pairs, prim={"type": ["distance"] * len(pairs), "restlength": [1 / 40] * len(pairs)})
        node.needsToCook = lambda: False
        node.geometry = lambda output=0, at=at, lines=lines: Frame(at) if output == 0 else lines
        node.errors = lambda: ()
    home.node = lambda name: hou.node(home.path() + "/" + name)


def test_make_this_a_cloth_from_the_line_to_the_check(seat):
    seat._send("make this a cloth falling on the table, pinned at the top")
    assert seat.hou.node("/obj/flag_cloth") is None and "lies flat, so it has no top edge to pin" in seat.said[-1]
    seat._send("make this a cloth falling on the table")
    home = seat.hou.node("/obj/flag_cloth")
    assert home is not None and "It collides with /obj/table/OUT." in seat.said[-1]

    home.node = lambda name: seat.hou.node(home.path() + "/" + name)
    seat._send("what does bend stiffness do on the cloth")
    assert "Bend > Stiffness is 1 x 1e-4" in seat.said[-1], "the guide reads the node the builder made"

    cook(seat.hou, home, low=0.3)
    seat.hou.now = 8.0
    seat._send("check the cloth")
    said = seat.said[-1]
    assert said.startswith("Frame 8: ") and "none failed" in said, said
    assert "Stretch, passed" in said and "Moving, passed" in said
    assert NO_MODEL not in seat.said


def test_the_ground_the_builder_set_is_the_ground_the_check_measures(seat):
    seat._send("make this a cloth")
    home = seat.hou.node("/obj/flag_cloth")
    ground = cloth._about(home)["ground"]
    assert value(seat.hou, home.path() + "/cloth_solver", "groundpos")[1] == ground
    cook(seat.hou, home, low=2.0 - ground + 0.5)
    seat.hou.now = 30.0
    seat._send("check the cloth")
    assert "Ground, failed" in seat.said[-1] and "the lowest by 0.5" in seat.said[-1]


def test_the_test_scene_is_built_explained_and_checked(seat):
    seat.selected = ()
    seat._send("make a cloth sim")
    home = seat.hou.node("/obj/cloth_test")
    home.node = lambda name: seat.hou.node(home.path() + "/" + name)
    assert "falls over a ball" in seat.said[-1]
    seat._send("the cloth is too stretchy")
    assert "Raise Constraint Iterations first." in seat.said[-1]
    for node in home.children():
        node.needsToCook = lambda: True
    seat._send("check the cloth")
    assert seat.said[-1].startswith("The cloth isn't simulated at frame 1 yet.")
