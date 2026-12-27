"""Cloth by typed line: what is read, what the panel does with it, and what the guide says.

The cloth itself (sims/cloth.py) and its checks (sims/cloth_check.py) are stood in for, so
this file says nothing about how a cloth simulates. The guide's parameters are read off
nodes made from the 22.0.508 list, as in test_sims_h22.
"""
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
from synapse.sims import cloth_guide
from test_prompt_panel import NO_MODEL, panel  # noqa: F401 -- fixture
from test_sims_h22 import CatalogHou, _catalog


def _node(path, kind="geo"):
    return Known(path, kind, NODE)


SCENE = World(things=(
    _node("/obj/flag"), _node("/obj/flag/grid1", "grid"), _node("/obj/table"), _node("/obj/geo1"), _node("/obj/geo1/OUT", "null"),
    _node("/obj/chair1"), _node("/obj/chair2"), _node("/obj/cam1", "cam"), _node("/obj/mats", "matnet"),
    _node("/obj/mats/silk", "principledshader::2.0"), Known("/world/lamp", "Mesh", PRIM)),
    selection=("/obj/flag",), network="/obj")
WITH_CLOTH = replace(SCENE, cloths=("/obj/flag_cloth",),
                     things=(*SCENE.things, _node("/obj/flag_cloth"), _node("/obj/flag_cloth/solver", "vellumsolver")))
FLAG, FLAG_TABLE = {"node": "/obj/flag"}, {"node": "/obj/flag", "collider": "/obj/table"}


# -- making one -----------------------------------------------------------------------------

@pytest.mark.parametrize("line, values", [
    ("make this a cloth", FLAG), ("turn this into cloth", FLAG), ("make this cloth", FLAG), ("can you make this a cloth?", FLAG),
    ("make this vellum cloth", FLAG), ("simulate this as cloth", FLAG), ("cloth sim on the selected", FLAG),
    ("Please turn the selected object into a cloth sim", FLAG), ("make this curtain a cloth", FLAG), ("i want this to be a cloth", FLAG),
    ("make the flag a cloth", FLAG), ("make the flag cloth", FLAG), ("set up a cloth sim for the flag", FLAG),
    ("turn /obj/geo1 into cloth", {"node": "/obj/geo1"}), ("create vellum cloth on /obj/geo1/OUT", {"node": "/obj/geo1/OUT"}),
    ("make this a cloth falling on the table", FLAG_TABLE), ("make this a cloth that collides with /obj/table", FLAG_TABLE),
    ("make this a cloth draped over the table", FLAG_TABLE), ("make this a cloth and drape it over the table", FLAG_TABLE),
    ("make this a cloth over the table", FLAG_TABLE), ("make this a cloth with the table as the collider", FLAG_TABLE),
    ("make this a cloth pinned at the top", {**FLAG, "pin": "top"}), ("make this cloth, pinned at the top edge", {**FLAG, "pin": "top"}),
    ("make this a cloth, pinned", {**FLAG, "pin": "group"}),
    ("make this a cloth pinned at the top and falling on the table", {**FLAG_TABLE, "pin": "top"}),
    ("make this a cloth falling onto the table and pin it at the top", {**FLAG_TABLE, "pin": "top"}),
    ("make this a cloth falling on the ground", FLAG),          # nothing is called that: the setup has a ground
    ("make a cloth sim", {}), ("drop a cloth", {}), ("make a vellum cloth simulation", {}), ("set up cloth sim", {}),
])
def test_a_request_for_a_cloth_is_read(line, values):
    got = reader.read(line, SCENE)
    assert (got.route, got.action, got.values) == (reader.ACT, "cloth_make", values)
    assert reader.might(line)


@pytest.mark.parametrize("line", [
    "how do I make a cloth", "how do I make this a cloth?", "make this a cloth material", "make a cloth shader", "make a cloth texture",
    "don't make this a cloth", "I made this a cloth", "this was a cloth", "make the cloth red", "make this red cloth", "make the cloth stiffer",
    "make this a silk cloth", "make this a cloth and render it", "make this a cloth with 5 substeps", "make a table cloth",
    "make the table cloth", 'he said "make this a cloth"', "make this look like cloth",
    "make this a cloth later", "make this shot a cloth", "make this a cloth not pinned", "cache the cloth sim", "delete the cloth",
    "make the sofa a cloth", "make this a cloth falling on the sofa", "make the lamp a cloth", "make the silk a cloth",
    "make the cam1 a cloth", "make the flag and the table cloth", "drop a cloth on the table", "make this a cloth pinned at the corners",
])
def test_every_other_line_with_cloth_in_it_is_not(line):
    for scene in (SCENE, WITH_CLOTH):
        assert reader.read(line, scene).action not in ("cloth_make", "cloth_check"), line


def test_an_ambiguous_name_is_asked_and_the_answer_builds():
    talk = Conversation()
    step = talk.take("make the chair a cloth falling on the table", SCENE)
    assert (step.kind, step.question.asks, step.question.options) == (SHOW, "node", ("/obj/chair1", "/obj/chair2"))
    step = talk.take("the second one", SCENE)
    assert (step.kind, step.action) == (RUN, "cloth_make")
    assert step.values == {"node": "/obj/chair2", "collider": "/obj/table"}


@pytest.mark.parametrize("answer", ["1", "chair1", "/obj/chair1"])
def test_an_ambiguous_collider_is_asked(answer):
    talk = Conversation()
    step = talk.take("make this a cloth falling on the chair", SCENE)
    assert (step.kind, step.question.asks) == (SHOW, "collider")
    step = talk.take(answer, SCENE)
    assert (step.kind, step.values) == (RUN, {"node": "/obj/flag", "collider": "/obj/chair1"})


def test_the_selected_one_of_two_with_a_name_is_meant():
    got = reader.read("make the chair a cloth", replace(SCENE, selection=("/obj/chair2",)))
    assert (got.route, got.values) == (reader.ACT, {"node": "/obj/chair2"})


def test_two_selected_nodes_ask_unless_the_line_names_one_as_the_collider():
    both = replace(SCENE, selection=("/obj/flag", "/obj/table"))
    got = reader.read("make this a cloth", both)
    assert (got.route, got.asks, got.options) == (reader.ASK, "node", both.selection)
    assert reader.read("make this a cloth falling on the table", both).values == FLAG_TABLE


def test_nothing_is_assumed_of_a_scene_that_was_not_read_whole():
    got = reader.read("make the flag a cloth", replace(SCENE, read=False, selection=()))
    assert (got.route, got.asks, got.values) == (reader.ASK, None, FLAG)


def test_a_misspelled_name_asks_before_it_builds():
    got = reader.read("make the tabel a cloth", SCENE)
    assert (got.route, got.values) == (reader.ASK, {"node": "/obj/table"})


@pytest.mark.parametrize("line", ["turn this cloth", "change this cloth", "change the flag cloth", "convert this cloth", "get the flag cloth"])
def test_turning_or_changing_a_cloth_that_is_there_is_not_making_one(line):
    for scene in (SCENE, WITH_CLOTH):
        assert reader.read(line, scene).action != "cloth_make"


def test_the_collider_being_selected_is_not_said_to_be_nothing_selected():
    got = reader.read("make this a cloth falling on the table", replace(SCENE, selection=("/obj/table",)))
    assert got.action != "cloth_make"


@pytest.mark.parametrize("line, values", [
    ("make this a cloth on the table", FLAG_TABLE), ("make this into a vellum cloth on top of the table", FLAG_TABLE),
    ("clothify this", FLAG), ("clothify the flag", FLAG), ("set up cloth on this", FLAG), ("setup cloth for the flag", FLAG),
])
def test_other_common_wordings_are_read(line, values):
    got = reader.read(line, SCENE)
    assert (got.action, got.values) == ("cloth_make", values)
    assert reader.might(line)


@pytest.mark.parametrize("line", ["make this a cloth and pin it on the table", "set up cloth material on this",
                                  "make this a cloth on the left", "make a cloth on the table"])
def test_on_and_set_up_do_not_reach_further(line):
    got = reader.read(line, SCENE)
    assert got.values.get("collider") is None if got.action == "cloth_make" else True


# -- asking about one -----------------------------------------------------------------------

@pytest.mark.parametrize("line", ["check the cloth", "check my cloth sim", "check the flag cloth", "is the cloth ok?", "what's wrong with the cloth",
                                  "are there any problems with the cloth"])
def test_a_check_is_read_only_where_synapse_built_a_cloth(line):
    got = reader.read(line, WITH_CLOTH)
    assert (got.route, got.action, got.values) == (reader.ACT, "cloth_check", {"node": "/obj/flag_cloth"})
    assert reader.read(line, SCENE).action != "cloth_check"


@pytest.mark.parametrize("line, asked", [
    ("what does bend stiffness do on the cloth", "bend_stiffness"), ("what does vellum thickness do", "thickness"),
    ("explain friction on the cloth", "friction"), ("what does wind do in the cloth", "wind"),
    ("what do the cloth controls do", ""), ("which cloth controls matter", ""), ("explain the vellum cloth settings", ""),
    ("why is the cloth stretchy", "stretches"), ("why is my cloth so stretchy?", "stretches"), ("how do I make the cloth less stretchy", "stretches"),
    ("how do i stop the cloth from stretching", "stretches"), ("how do I make the cloth stiffer", "limp"), ("how do I make the cloth stiff", "limp"),
    ("why is the cloth so stiff", "stiff"), ("why does the cloth fall through the table", "passes_through"), ("why won't the cloth settle", "restless"),
    ("how do I make the cloth heavier", "light"), ("the cloth keeps sliding off the table", "slides"),
])
def test_a_question_about_the_cloth_is_read(line, asked):
    got = reader.read(line, WITH_CLOTH)
    assert (got.route, got.action, got.values) == (reader.ACT, "cloth_explain", {"node": "/obj/flag_cloth", "asked": asked})
    assert reader.might(line)


@pytest.mark.parametrize("line", ["why is the cloth dark", "how do I make the cloth red", "what does roughness do on the cloth", "how do I make the cloth stretchy",
                                  "why doesn't the cloth stretch", "check the cloth material", "where does the cloth come from"])
def test_a_question_the_guide_cannot_answer_is_left_alone(line):
    assert reader.read(line, WITH_CLOTH).action not in ("cloth_explain", "cloth_check")


def test_a_control_without_the_word_cloth_needs_the_cloth_selected():
    line = "what does bend stiffness do"
    assert reader.read(line, WITH_CLOTH).action is None
    got = reader.read(line, replace(WITH_CLOTH, selection=("/obj/flag_cloth/solver",)))
    assert got.values == {"node": "/obj/flag_cloth", "asked": "bend_stiffness"}
    assert reader.read(line, replace(SCENE, selection=("/obj/flag",))).action is None


def test_of_two_cloths_the_one_is_asked():
    two = replace(WITH_CLOTH, cloths=("/obj/flag_cloth", "/obj/cape_cloth"), things=(*WITH_CLOTH.things, _node("/obj/cape_cloth")))
    talk = Conversation()
    step = talk.take("check the cloth", two)
    assert (step.kind, step.question.options) == (SHOW, two.cloths)
    assert talk.take("2", two).values == {"node": "/obj/cape_cloth"}
    assert reader.read("check the cape cloth", two).values == {"node": "/obj/cape_cloth"}


@pytest.mark.parametrize("line", ["why is the cloth sim so heavy", "how do i make the cloth sim lighter", "why is my cloth setup heavy"])
def test_a_heavy_sim_is_not_answered_as_heavy_cloth(line):
    assert reader.read(line, WITH_CLOTH).action != "cloth_explain"


@pytest.mark.parametrize("line, action, asked", [
    ("whats wrong with the cloth", "cloth_check", None), ("cloth is too stiff", "cloth_explain", "stiff"),
    ("cloth goes through the table", "cloth_explain", "passes_through"), ("cloth slides off the table", "cloth_explain", "slides"),
    ("the cloth intersects itself", "cloth_explain", "passes_through"), ("whats the thickness on the cloth", "cloth_explain", "thickness"),
])
def test_questions_as_they_get_typed(line, action, asked):
    got = reader.read(line, WITH_CLOTH)
    assert (got.action, got.values.get("asked")) == (action, asked)
    assert reader.read(line, SCENE).action != action


# -- the guide ------------------------------------------------------------------------------

@pytest.fixture
def home():
    hou = CatalogHou()
    geo = hou.obj.createNode("geo", "flag_cloth")
    made = {"constraints": geo.createNode("vellumconstraints", "cloth"), "solver": geo.createNode("vellumsolver", "solver")}
    made["constraints"].parm("bendstiffnessexp").set("-4")
    made["constraints"].parm("dothickness").set("calcuniform")
    made["solver"].parm("niter").set(140)
    kept = json.dumps({**{role: node.name() for role, node in made.items()}, "ground": 0.0})
    geo.userData = lambda key: kept if key == cloth_guide.MARK else None
    geo.node = lambda name: hou.registry.get(geo.path() + "/" + name)
    geo.made = made
    return geo


def test_every_control_names_parameters_houdini_has_by_the_name_in_its_pane():
    for key, c in cloth_guide.CONTROLS.items():
        rows = {p["name"]: p["label"] for p in _catalog("Sop")["vellum" + c.node]["parms"]}
        for name, label in c.parms:
            assert name in rows, (key, name)
            assert rows[name] == label.split(" > ")[-1].removesuffix(" menu"), (key, name)
    for base, power in cloth_guide._POWER.items():
        assert {base, power} <= {p["name"] for p in _catalog("Sop")["vellumconstraints"]["parms"]}


def test_the_values_are_the_ones_in_the_scene(home):
    bend = cloth_guide.explain(home, None, "bend_stiffness")
    assert "/obj/flag_cloth/cloth: Bend > Stiffness is 1 x 1e-4" in bend and "factors of 10" in bend
    home.made["constraints"].parm("bendstiffness").set(3.0)
    assert "3 x 1e-4" in cloth_guide.explain(home, None, "bend stiffness")
    assert "Constraint Iterations is 140" in cloth_guide.explain(home, None, "iterations")
    thick = cloth_guide.explain(home, None, "thickness")
    assert "Thickness menu is Calculate Uniform, Edge Length Scale is 0.25." in thick     # the unused number isn't shown
    home.made["constraints"].parm("dothickness").set("on")
    assert "Thickness is 0.01." in cloth_guide.explain(home, None, "thickness")
    assert "Built-in Wind is 0 0 0" in cloth_guide.explain(home, None, "wind")
    assert "Self Collisions is on" in cloth_guide.explain(home, None, "self_collisions")


def test_the_overview_gives_five_with_their_values_and_names_the_rest(home):
    text = cloth_guide.explain(home, None)
    assert text.count("\n- **") == 5 and "(Constraint Iterations is 140)" in text and "/obj/flag_cloth" in text
    for word in ("friction", "wind", "density", "layer shock"):
        assert word in text


def test_without_a_cloth_or_its_node_no_value_is_claimed(home):
    text = cloth_guide.explain(None, None)
    assert "(" not in text and text.count("\n- **") == 5
    home.node = lambda name: None                   # renamed or deleted by hand
    alone = cloth_guide.explain(home, None, "substeps")
    assert "On the Vellum Solver node: Substeps." in alone
    home.userData = lambda key: "{not json"
    assert "On the Vellum Solver node: Substeps." in cloth_guide.explain(home, None, "substeps")


def test_a_complaint_says_what_to_change_first_and_which_way(home):
    assert cloth_guide.explain(home, None, "stretches").startswith("Raise Constraint Iterations first.")
    assert cloth_guide.explain(home, None, "stiff").startswith("Lower bend stiffness")
    assert cloth_guide.explain(home, None, "limp").startswith("Raise bend stiffness")
    for row in cloth_guide.COMPLAINTS.values():
        assert set(row.show) <= set(cloth_guide.CONTROLS)


def test_the_guide_reads_as_plain_sentences(home):
    for asked in ("", *cloth_guide.CONTROLS, *cloth_guide.COMPLAINTS):
        text = cloth_guide.explain(home, None, asked)
        assert not set("\u2014\u2013") & set(text) and " good" not in text and "perfect" not in text, asked


# -- the panel ------------------------------------------------------------------------------

class Refusal(Exception):
    pass


@pytest.fixture
def cloth_panel(panel, monkeypatch):  # noqa: F811
    """The panel, with a cloth builder that writes down what it was asked for."""
    from synapse import sims
    from synapse.panel import prompt_drive
    from synapse.server import main_thread
    fake, check = types.ModuleType("synapse.sims.cloth"), types.ModuleType("synapse.sims.cloth_check")
    hou = sys.modules.get("hou") or types.ModuleType("hou")
    panel.asked = []

    def make(hou, source="", collider="", pin=""):
        panel.asked.append((source, collider, pin))
        if source == "/obj/geo1":
            raise Refusal("/obj/geo1 has no polygons, so there is no surface to simulate.")
        if source == "/obj/table":
            raise RuntimeError("no such parm")
        return {"home": "/obj/flag_cloth"}
    fake.ClothRefusal, fake.make, fake.words = Refusal, make, lambda made: "Built %s." % made["home"]
    fake.find = lambda hou, path="": types.SimpleNamespace(path=lambda: "/obj/flag_cloth", userData=lambda key: None)
    check.check = lambda home, hou: {"says": "Frame 9: 1 check passed, 1 failed.\nStretch, failed: 14 %.\nGround, passed: above it.", "rows": []}
    for name, module in (("cloth", fake), ("cloth_check", check)):
        monkeypatch.setitem(sys.modules, "synapse.sims." + name, module)
        monkeypatch.setattr(sims, name, module, raising=False)
    monkeypatch.setitem(sys.modules, "hou", hou)
    monkeypatch.setattr(prompt_drive, "_hou", lambda: hou)
    monkeypatch.setattr(prompt_drive, "_hip", lambda: "")
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, *a, **k: fn())
    panel._spatial_launch = lambda work: work()
    panel._spatial_run_on_main = lambda fn: fn()
    panel.receipts = []
    monkeypatch.setattr(panel, "_show_turn_receipt", panel.receipts.append)
    panel.world = WITH_CLOTH
    return panel


def test_the_panel_builds_it_with_a_receipt_and_no_model(cloth_panel):
    cloth_panel._send("make this a cloth falling on the table, pinned at the top")
    assert cloth_panel.asked == [("/obj/flag", "/obj/table", "top")]
    assert "Built /obj/flag_cloth." in cloth_panel.said[-1] and cloth_panel.receipts == [1]
    assert NO_MODEL not in cloth_panel.said


def test_the_test_scene_needs_no_selection(cloth_panel):
    cloth_panel.world = World()
    cloth_panel._send("make a cloth sim")
    assert cloth_panel.asked == [("", "", "")]


def test_nothing_selected_says_what_to_do_and_builds_nothing(cloth_panel):
    from synapse.panel import prompt_drive
    cloth_panel.world = replace(SCENE, selection=())
    cloth_panel._send("make this a cloth")
    assert cloth_panel.said == [prompt_drive.NO_CLOTH_SELECTION] and not cloth_panel.asked


def test_a_refusal_is_said_in_its_own_words_and_an_error_is_not_hidden(cloth_panel):
    cloth_panel._send("make /obj/geo1 a cloth")
    assert cloth_panel.said[-1] == "/obj/geo1 has no polygons, so there is no surface to simulate."
    cloth_panel._send("make /obj/table a cloth")
    assert cloth_panel.said[-1] == "The cloth was not built. no such parm"
    assert not cloth_panel.receipts


def test_a_question_on_screen_is_answered_by_name(cloth_panel):
    cloth_panel._send("make the chair a cloth")
    assert "Which node?" in cloth_panel.said[-1] and "/obj/chair2" in cloth_panel.said[-1]
    cloth_panel._send("chair2")
    assert cloth_panel.asked == [("/obj/chair2", "", "")]


def test_a_check_and_an_explanation_answer_without_a_receipt(cloth_panel):
    cloth_panel._send("check the cloth")
    assert cloth_panel.said[-1].startswith("Frame 9: 1 check passed, 1 failed.\n\n- Stretch, failed")
    cloth_panel._send("what does bend stiffness do on the cloth")
    assert "**Bend stiffness**" in cloth_panel.said[-1]
    assert not cloth_panel.receipts and not cloth_panel.asked and NO_MODEL not in cloth_panel.said


def test_a_cloth_that_is_gone_is_not_answered_from_another(cloth_panel):
    from synapse.panel import prompt_drive
    cloth_panel.world = replace(WITH_CLOTH, cloths=("/obj/old_cloth",))
    cloth_panel._send("check the cloth")
    assert cloth_panel.said[-1] == prompt_drive.CLOTH_GONE


def test_the_panel_finds_the_cloths_by_their_mark():
    from synapse.panel import prompt_drive
    marked = {"/obj/flag_cloth": "{}"}
    hou = types.SimpleNamespace(node=lambda path: types.SimpleNamespace(userData=lambda key: marked.get(path) if key == "synapse_cloth" else None))
    assert prompt_drive._cloths(hou, WITH_CLOTH) == ("/obj/flag_cloth",)


# -- the Commands row -----------------------------------------------------------------------

def _rows(monkeypatch, proven):
    from synapse import sims
    fake = types.ModuleType("synapse.sims.cloth")
    fake.PROVEN_IN_HOUDINI = proven
    monkeypatch.setitem(sys.modules, "synapse.sims.cloth", fake)
    monkeypatch.setattr(sims, "cloth", fake, raising=False)
    return {e.label: e.request for e in palette.build_palette_entries(force_rebuild=True)}


@pytest.fixture
def fresh_rows():
    yield
    palette.build_palette_entries(force_rebuild=True)


def test_the_commands_row_waits_for_houdini(monkeypatch, fresh_rows):
    assert "Vellum cloth" not in _rows(monkeypatch, False)
    rows = _rows(monkeypatch, True)
    assert rows["Vellum cloth"] == "make a cloth sim" and "Vellum cloth simulation" not in rows
    assert reader.read(rows["Vellum cloth"], World()).action == "cloth_make"
    assert palette.DROPPED_RECIPES["vellum_cloth_sim"]


def test_the_row_builds_without_the_model(panel, monkeypatch):  # noqa: F811
    sent = []
    monkeypatch.setattr(panel, "_send", lambda text, to_model=False: sent.append((text, to_model)))
    panel._on_tool_picked("make a cloth sim")
    assert sent == [("make a cloth sim", False)]


def test_the_help_page_names_the_cloth():
    from pathlib import Path
    page = (Path(__file__).resolve().parents[1] / "docs/help/index.html").read_text(encoding="utf-8")
    assert palette._cloth_is_proven() and 'data-does="cloth_make"' in page
