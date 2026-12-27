"""Smoke by typed line: what is read, what a step changes, what the guide says, what the panel does.

The builder (sims/pyro.py) is stood in for, and nothing simulates. The parameters are those of nodes
made from the 22.0.508 list, as in test_sims_h22.
"""
import contextlib
import json
import sys
import types
from dataclasses import replace

import pytest

from synapse.panel import command_palette as palette
from synapse.prompts import reader
from synapse.prompts.conversation import RUN, SHOW, Conversation
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, PRIM, Known
from synapse.sims import cloth_guide, fire, pyro_guide  # noqa: F401 -- fire: loaded before a test swaps the builder
from test_prompt_panel import NO_MODEL, panel  # noqa: F401 -- fixture
from test_sims_h22 import CatalogHou


def _node(path, kind="geo"):
    return Known(path, kind, NODE)


HOME = "/obj/kettle_smoke"
SCENE = World(things=(
    _node("/obj/kettle"), _node("/obj/kettle/OUT", "null"), _node("/obj/chimney"), _node("/obj/crate1"), _node("/obj/crate2"),
    _node("/obj/doorway"), _node("/obj/cam1", "cam"), _node("/obj/mats", "matnet"), Known("/world/lamp", "Mesh", PRIM)),
    selection=("/obj/kettle",), network="/obj")
WITH_SMOKE = replace(SCENE, smokes={HOME: "/obj/kettle/OUT"},
                     things=(*SCENE.things, _node(HOME), _node(HOME + "/smoke_solver", "pyrosolver")))
ELSEWHERE = replace(WITH_SMOKE, selection=("/obj/doorway",))
KETTLE = {"node": "/obj/kettle"}


# -- making one -----------------------------------------------------------------------------

@pytest.mark.parametrize("line, values", [
    ("make this smoke", KETTLE), ("can you make this smoke?", KETTLE), ("make the selected object smoke", KETTLE), ("make it give off smoke", KETTLE),
    ("make the kettle smoke", KETTLE), ("i want the kettle to give off some smoke", KETTLE), ("add smoke to this", KETTLE),
    ("make this a smoke source", KETTLE), ("get the kettle smoking", KETTLE), ("set up a smoke sim on this", KETTLE),
    ("make smoke come out of the chimney", {"node": "/obj/chimney"}), ("make smoke rising from the chimney", {"node": "/obj/chimney"}),
    ("create smoke from /obj/kettle/OUT", {"node": "/obj/kettle/OUT"}), ("simulate smoke from the doorway", {"node": "/obj/doorway"}),
    ("make a smoke test", {}), ("make a pyro smoke sim", {}), ("set up a small smoke simulation", {}),
])
def test_a_request_for_smoke_is_read(line, values):
    got = reader.read(line, SCENE)
    assert (got.route, got.action, got.values) == (reader.ACT, "smoke_make", values)
    assert reader.might(line)


NOT_SMOKE = [
    "how do I make smoke", "how do I make this smoke?", "make a smoke material", "make a smoke shader", "make this a smoke texture",
    "don't make this smoke", "I made this smoke", "why does this smoke", "this looks like smoke", "make this look like smoke",
    "make the smoke red", "make this red smoke", "make the smoke thicker", "make the smoke darker", "make more smoke",
    "make better smoke", "make this smoke and render it", "make this smoke later", "make this smoke blue", 'he said "make this smoke"',
    "make this smoke with fire", "make this fire and smoke", "make fire and smoke", "make this burn", "make an explosion",
    "make an explosion with smoke", "make a smoke explosion", "make wind blow the smoke", "blow the smoke to the left",
    "make the smoke blow in the wind", "add wind to the smoke", "cache the smoke", "cache the smoke sim", "render the smoke",
    "delete the smoke", "hide the smoke", "make the sofa smoke", "add smoke to the sofa", "make the lamp smoke", "make the cam1 smoke",
    "make a smoke detector", "make a smoke machine", "light the smoke", "make this smoke rise", "make the smoke rise",
    "make the smoke collide with the crate", "do a smoke test", "run a smoke test", "smoke test", "smoke", "make this shot smoke",
    "add smoke", "the kettle smokes", "is there smoke in this scene", "load the smoke from disk", "play the smoke from the cache",
    "make the kettle and the chimney smoke", "turn this into smoke", "make the smoke rise twice as fast",
    "make the smoke rise to 5 meters", "don't make it rise slower", "should i make the smoke fade slower", "make it fade to black",
    "make the light fade slower", "make the kettle rise slower", "make it rise slower and fade faster", "make the mesh finer",
    "make the crate1 finer", "more detail", "make it more detailed", "make the smoke faster",
]


@pytest.mark.parametrize("line", NOT_SMOKE)
def test_a_line_that_only_mentions_smoke_builds_and_changes_nothing(line):
    for scene in (SCENE, WITH_SMOKE, ELSEWHERE, replace(SCENE, selection=())):
        assert reader.read(line, scene).action not in ("smoke_make", "smoke_step"), line


def test_the_list_above_is_long_enough():
    assert len(set(NOT_SMOKE)) >= 40


@pytest.mark.parametrize("line", ["make this a cloth", "make a cloth sim", "check the cloth", "what does thickness do on the cloth"])
def test_a_cloth_line_stays_a_cloth_line(line):
    scene = replace(WITH_SMOKE, cloths=("/obj/flag_cloth",), things=(*WITH_SMOKE.things, _node("/obj/flag_cloth")))
    assert reader.read(line, scene).action.startswith("cloth_")


def test_nothing_selected_is_said_and_an_ambiguous_name_is_asked():
    assert reader.read("make this smoke", replace(SCENE, selection=())).values == {"nothing": True}
    assert reader.read("make smoke", replace(SCENE, selection=())).values == {}
    assert reader.read("make smoke", SCENE).action is None, "with something selected it isn't clear what should smoke"
    talk = Conversation()
    step = talk.take("make the crate smoke", SCENE)
    assert (step.kind, step.question.asks, step.question.options) == (SHOW, "node", ("/obj/crate1", "/obj/crate2"))
    step = talk.take("the second one", SCENE)
    assert (step.kind, step.action, step.values) == (RUN, "smoke_make", {"node": "/obj/crate2"})


def test_a_misspelled_name_asks_before_it_builds():
    got = reader.read("make the chimny smoke", SCENE)
    assert (got.route, got.values) == (reader.ASK, {"node": "/obj/chimney"})


# -- one step, checks and questions -----------------------------------------------------------

@pytest.mark.parametrize("line, control, up", [
    ("make it rise slower", "rise", False), ("make it rise faster", "rise", True), ("make the smoke rise a bit slower", "rise", False),
    ("make it fade slower", "fade", False), ("fade faster", "fade", True), ("make the smoke last longer", "fade", False),
    ("the smoke should fade more slowly", "fade", False), ("i want the smoke to disappear sooner", "fade", True),
    ("make it churn more", "churn", True), ("churn less", "churn", False), ("more churn", "churn", True), ("lower the churn on the smoke", "churn", False),
    ("make the smoke finer", "detail", True), ("make it coarser", "detail", False), ("finer smoke", "detail", True), ("coarser smoke", "detail", False),
    ("make the smoke more detailed", "detail", True), ("more detail in the smoke", "detail", True), ("make the kettle smoke rise faster", "rise", True),
])
def test_a_step_is_read_only_where_synapse_built_a_smoke(line, control, up):
    got = reader.read(line, WITH_SMOKE)
    assert (got.route, got.action) == (reader.ACT, "smoke_step")
    assert got.values == {"node": HOME, "control": control, "up": up}
    assert reader.might(line)
    assert reader.read(line, SCENE).action not in ("smoke_make", "smoke_step")


def test_it_is_asked_about_when_something_else_is_selected():
    talk = Conversation()
    step = talk.take("make it rise slower", ELSEWHERE)
    assert step.kind == SHOW
    step = talk.take("yes", ELSEWHERE)
    assert (step.kind, step.action, step.values) == (RUN, "smoke_step", {"node": HOME, "control": "rise", "up": False})
    assert reader.read("make the smoke rise slower", ELSEWHERE).route == reader.ACT


def test_of_two_smokes_the_one_near_the_selection_is_meant_or_it_is_asked():
    two = replace(WITH_SMOKE, smokes={HOME: "/obj/kettle/OUT", "/obj/chimney_smoke": "/obj/chimney/OUT"})
    assert reader.read("make it fade slower", two).values["node"] == HOME
    assert reader.read("make the smoke fade slower", replace(two, selection=("/obj/chimney",))).values["node"] == "/obj/chimney_smoke"
    assert reader.read("check the chimney smoke", two).values == {"node": "/obj/chimney_smoke"}
    talk = Conversation()
    step = talk.take("make the smoke fade slower", replace(two, selection=()))
    assert (step.kind, step.question.options) == (SHOW, tuple(two.smokes))
    step = talk.take("2", replace(two, selection=()))
    assert step.values == {"node": "/obj/chimney_smoke", "control": "fade", "up": False}


@pytest.mark.parametrize("line", ["check the smoke", "check my smoke sim", "is the smoke ok?", "what's wrong with the smoke", "any problems with the kettle smoke"])
def test_a_check_is_read_only_where_synapse_built_a_smoke(line):
    got = reader.read(line, WITH_SMOKE)
    assert (got.route, got.action, got.values) == (reader.ACT, "smoke_check", {"node": HOME})
    assert reader.read(line, SCENE).action != "smoke_check"


@pytest.mark.parametrize("line, asked", [
    ("what does fade do", "fade"), ("what does rise do", "rise"), ("what is churn", "churn"), ("what does dissipation do on the smoke", "fade"),
    ("what does cooling do", "rise"), ("explain detail on the smoke", "detail"), ("what does voxel size do on the smoke", "detail"),
    ("what do the smoke controls do", "")])
def test_a_control_is_explained(line, asked):
    assert reader.read(line, WITH_SMOKE).values == {"node": HOME, "asked": asked}
    assert reader.might(line)
    got = reader.read(line, SCENE)
    assert got.action == "smoke_explain" and got.values == {"asked": asked} if "smoke" in line else got.action is None


# -- the guide, on nodes with the parameters Houdini has ---------------------------------------

@pytest.fixture
def home():
    hou = CatalogHou()
    hou.steps, hou.now = [], 1.0

    @contextlib.contextmanager
    def group(label):
        hou.steps.append(label)
        yield
    hou.undos, hou.frame = types.SimpleNamespace(group=group), lambda: hou.now
    geo = hou.obj.createNode("geo", "kettle_smoke")
    made = {"points": geo.createNode("pyrosource", "smoke_points"), "rasterize": geo.createNode("volumerasterizeattributes", "smoke_volumes"),
            "solver": geo.createNode("pyrosolver", "smoke_solver"), "cache": geo.createNode("filecache::2.0", "smoke_cache")}
    for role, name in (("points", "particlesep"), ("rasterize", "voxelsize"), ("solver", "divsize")):
        made[role].parm(name).set(0.05)
    made["solver"].parm("turbulence").set(0.25)         # as the builder leaves it, switched off
    kept = json.dumps({**{role: node.name() for role, node in made.items()}, "start": 1, "until": 48, "size": 1.0, "source": "/obj/kettle/OUT"})
    geo.userData = lambda key: kept if key == pyro_guide.MARK else None
    geo.node = lambda name: hou.registry.get(geo.path() + "/" + name)
    geo.isDisplayFlagSet = lambda: True
    geo.made, geo.hou = made, hou
    return geo


def _values(home):
    return {(role, p): node.parm(p).eval() for role, node in home.made.items() for p in
            ("buoyancylift", "dissipation", "turbulence", "enable_turbulence", "divsize", "particlesep", "voxelsize") if node.parm(p) is not None}


def test_every_control_names_a_parameter_by_the_name_in_houdinis_pane(home):
    for c in pyro_guide.CONTROLS.values():
        assert home.made["solver"].parm(c.parm).spec["label"] == c.label
        assert not c.toggle or home.made["solver"].parm(c.toggle).spec["type"] == "Toggle"
        assert {row for row, _text in c.what + c.more + c.less + c.watch} <= {"rise", "fade", "half_life", "churn", "cooling", "heat", "detail", "cost"}


@pytest.mark.parametrize("key, up, name, was, now", [
    ("rise", True, "buoyancylift", 1.0, 2.0), ("rise", False, "buoyancylift", 1.0, 0.5),
    ("fade", True, "dissipation", 0.1, 0.2), ("fade", False, "dissipation", 0.1, 0.05)])
def test_a_step_moves_one_value_in_one_undo_step(home, key, up, name, was, now):
    before = _values(home)
    done = pyro_guide.step(home, home.hou, key, up)
    after = _values(home)
    assert {k for k in after if after[k] != before[k]} == {("solver", name)}
    assert (before["solver", name], after["solver", name]) == (was, now)
    assert done["changed"] and len(home.hou.steps) == 1
    assert f"was {was:g} and is now {now:g}" in done["says"] and "What to look for." in done["says"] and "Go back to frame 1" in done["says"]
    assert "Houdini may already be simulating" not in done["says"]


def test_faster_smoke_that_can_outgrow_its_box_is_told_so(home):
    rise = home.made["solver"].parm("buoyancylift")
    for was, up, told in ((0.1, True, False), (0.2, True, True), (0.8, False, False)):
        rise.set(was)
        assert (pyro_guide.OUTGROWS in pyro_guide.step(home, home.hou, "rise", up)["says"]) is told
    assert "reached the top of its limit box" in pyro_guide.OUTGROWS and "check the smoke" in pyro_guide.OUTGROWS


def test_churn_turns_on_and_says_it_was_off(home):
    assert "already at nothing" in pyro_guide.step(home, home.hou, "churn", False)["says"] and not home.hou.steps
    said = pyro_guide.step(home, home.hou, "churn", True)["says"]
    assert "was off and is now 0.25" in said and home.made["solver"].parm("enable_turbulence").eval()
    assert "was 0.25 and is now 0.5" in pyro_guide.step(home, home.hou, "churn", True)["says"]


def test_detail_moves_all_three_sizes_and_says_what_it_costs(home):
    said = pyro_guide.step(home, home.hou, "detail", True)["says"]
    sizes = [_values(home)[key] for key in (("solver", "divsize"), ("points", "particlesep"), ("rasterize", "voxelsize"))]
    assert sizes == pytest.approx([0.04] * 3) and len(home.hou.steps) == 1
    assert "about twice the voxels" in said
    for _ in range(4):
        said = pyro_guide.step(home, home.hou, "detail", False)["says"]
    assert "about half the voxels" in said and "only about" not in said
    for _ in range(1):
        said = pyro_guide.step(home, home.hou, "detail", False)["says"]
    assert "only about 8 voxels long" in said


def test_a_step_is_refused_without_changing_anything(home):
    before = _values(home)
    home.made["cache"].parm("loadfromdisk").set(1)
    assert "plays from files on disk" in pyro_guide.step(home, home.hou, "fade", False)["says"]
    home.made["cache"].parm("loadfromdisk").set(0)
    home.made["rasterize"].parm("voxelsize").keyed = True
    done = pyro_guide.step(home, home.hou, "detail", True)
    assert "voxelsize is locked, animated or driven" in done["says"] and not done["changed"]
    assert _values(home) == before and not home.hou.steps


def test_fade_stops_at_all_of_it(home):
    home.made["solver"].parm("dissipation").set(0.6)
    assert "is now 1" in pyro_guide.step(home, home.hou, "fade", True)["says"]
    assert "already at its highest" in pyro_guide.step(home, home.hou, "fade", True)["says"]


def test_a_late_playhead_is_warned_about(home):
    home.hou.now = 40.0
    assert "Houdini may already be simulating" in pyro_guide.step(home, home.hou, "rise", True)["says"]


def test_the_half_life_follows_the_value(home):
    assert "At 0.05, half of the smoke is gone in about 0.56 seconds" in pyro_guide.step(home, home.hou, "fade", False)["says"]
    assert pyro_guide._half_life(0.1).endswith("about 0.27 seconds once nothing refills it.")
    assert "about 1.4 seconds" in pyro_guide._half_life(0.02)


def test_a_sentence_is_a_fact_only_when_its_row_passed_and_gone_when_it_failed(home, monkeypatch):
    assert pyro_guide.PROVEN_ROWS == dict.fromkeys(("rise", "fade", "half_life", "churn", "cooling", "heat", "cost"), True), \
        "fill this only from a real probe run, and change this test with it"
    monkeypatch.setattr(pyro_guide, "PROVEN_ROWS", {})
    said = pyro_guide.explain(home, "fade")
    assert "Dissipation on /obj/kettle_smoke/smoke_solver is 0.1." in said
    assert said.count("By SideFX's description: ") == 1 and said.index("By SideFX's") < said.index("1/24 second")
    monkeypatch.setattr(pyro_guide, "PROVEN_ROWS", {"fade": True})
    said = pyro_guide.explain(home, "fade")
    assert said.index("1/24 second") < said.index("By SideFX's description: The number is stronger")
    monkeypatch.setattr(pyro_guide, "PROVEN_ROWS", {"fade": True, "half_life": False})
    assert "stronger" not in pyro_guide.explain(home, "fade") and "half of the smoke" not in pyro_guide.step(home, home.hou, "fade", True)["says"]


def test_the_overview_has_four_controls_with_their_values(home):
    said = pyro_guide.explain(home)
    assert [said.count("**%s**" % t) for t in ("Rise", "Fade", "Churn", "Detail")] == [1] * 4
    assert "now off" in said and "now 0.05" in said
    assert "now" not in pyro_guide.explain(None).split("Move one")[0]
    for text in (said, *(pyro_guide.explain(home, key) for key in pyro_guide.CONTROLS)):
        assert "\u2014" not in text


# -- the panel --------------------------------------------------------------------------------

class Refusal(Exception):
    pass


@pytest.fixture
def smoke_panel(panel, monkeypatch, home):  # noqa: F811
    """The panel, with a smoke builder that writes down what it was asked for."""
    from synapse import sims
    from synapse.panel import prompt_drive
    from synapse.server import main_thread
    from synapse.sims import pyro_check
    fake = types.ModuleType("synapse.sims.pyro")
    panel.asked = []

    def make(hou, source=""):
        panel.asked.append(source)
        if source == "/obj/doorway":
            raise Refusal("/obj/doorway is empty. Smoke needs a surface to come from.")
        if source == "/obj/chimney":
            raise RuntimeError("no such parm")
        return {"home": HOME}
    fake.SmokeRefusal, fake.make, fake.words = Refusal, make, lambda made: "Built %s." % made["home"]
    fake.find = lambda hou, path="": home
    monkeypatch.setitem(sys.modules, "synapse.sims.pyro", fake)
    monkeypatch.setattr(sims, "pyro", fake, raising=False)
    monkeypatch.setattr(pyro_check, "check", lambda home, hou, kind=None: {"says": "Frame 9: 1 check passed, none failed.\nSmoke, passed: some.", "rows": []})
    monkeypatch.setitem(sys.modules, "hou", home.hou)
    monkeypatch.setattr(prompt_drive, "_hou", lambda: home.hou)
    monkeypatch.setattr(prompt_drive, "_hip", lambda: "")
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, *a, **k: fn())
    panel._spatial_launch = lambda work: work()
    panel._spatial_run_on_main = lambda fn: fn()
    panel.receipts = []
    monkeypatch.setattr(panel, "_show_turn_receipt", panel.receipts.append)
    panel.world = WITH_SMOKE
    return panel


def test_the_panel_builds_steps_checks_and_explains_without_the_model(smoke_panel, home):
    smoke_panel._send("make this smoke")
    assert smoke_panel.asked == ["/obj/kettle"] and "Built /obj/kettle_smoke." in smoke_panel.said[-1] and smoke_panel.receipts == [1]
    smoke_panel._send("make it rise slower")
    assert "**Rise** was 1 and is now 0.5." in smoke_panel.said[-1] and smoke_panel.receipts == [1, 1]
    smoke_panel._send("check the smoke")
    assert smoke_panel.said[-1] == "Frame 9: 1 check passed, none failed.\n\n- Smoke, passed: some."
    smoke_panel._send("what does fade do")
    assert smoke_panel.said[-1].startswith("**Fade**") and smoke_panel.receipts == [1, 1]
    assert NO_MODEL not in smoke_panel.said


def test_a_refusal_an_error_and_a_step_that_changed_nothing_leave_no_receipt(smoke_panel):
    smoke_panel._send("make the doorway smoke")
    assert smoke_panel.said[-1] == "/obj/doorway is empty. Smoke needs a surface to come from."
    smoke_panel._send("make the chimney smoke")
    assert smoke_panel.said[-1] == "The smoke was not built. no such parm"
    smoke_panel._send("churn less")
    assert smoke_panel.said[-1] == "Churn is already at nothing. Nothing was changed."
    assert not smoke_panel.receipts


def test_nothing_selected_and_a_smoke_that_is_gone(smoke_panel):
    from synapse.panel import prompt_drive
    smoke_panel.world = replace(SCENE, selection=())
    smoke_panel._send("make this smoke")
    assert smoke_panel.said == [prompt_drive.NO_PYRO_SELECTION["smoke"]] and not smoke_panel.asked
    smoke_panel.world = replace(WITH_SMOKE, smokes={"/obj/old_smoke": ""})
    for line in ("check the smoke", "make the smoke fade slower"):
        smoke_panel._send(line)
        assert smoke_panel.said[-1] == prompt_drive.PYRO_GONE % "smoke"


def test_the_panel_finds_the_smokes_by_their_mark():
    from synapse.panel import prompt_drive
    marked = {HOME: '{"source": "/obj/kettle/OUT"}'}
    hou = types.SimpleNamespace(node=lambda path: types.SimpleNamespace(userData=lambda key: marked.get(path) if key == "synapse_smoke" else None))
    assert prompt_drive._smokes(hou, WITH_SMOKE) == {HOME: "/obj/kettle/OUT"}
    assert prompt_drive._cloths(hou, WITH_SMOKE) == ()


# -- the Commands row -------------------------------------------------------------------------

def _rows(monkeypatch, proven):
    from synapse import sims
    fake = types.ModuleType("synapse.sims.pyro")
    fake.PROVEN_IN_HOUDINI = proven
    monkeypatch.setitem(sys.modules, "synapse.sims.pyro", fake)
    monkeypatch.setattr(sims, "pyro", fake, raising=False)
    return {e.label: e.request for e in palette.build_palette_entries(force_rebuild=True)}


@pytest.fixture
def fresh_rows():
    yield
    palette.build_palette_entries(force_rebuild=True)


def test_the_commands_row_waits_for_houdini_and_the_old_one_stays_hidden(monkeypatch, fresh_rows):
    assert "Smoke" not in _rows(monkeypatch, False)
    rows = _rows(monkeypatch, True)
    assert rows["Smoke"] == "make a smoke test" and "Basic Pyro Simulation" not in rows
    assert reader.read(rows["Smoke"], World()).action == "smoke_make"
    assert palette.DROPPED_BOOK_RECIPES["volumes/pyro_basic"]


def test_both_rows_build_without_the_model(panel, monkeypatch):  # noqa: F811
    sent = []
    monkeypatch.setattr(panel, "_send", lambda text, to_model=False: sent.append((text, to_model)))
    for row in (pyro_guide.ROW, cloth_guide.ROW):
        panel._on_tool_picked(row[1])
    assert sent == [("make a smoke test", False), ("make a cloth sim", False)]
