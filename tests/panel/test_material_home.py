"""A material question is answered from the stage wherever the network editor stands (panel/material_home.py)."""
import pytest

pytest.importorskip("pxr")

from synapse.panel import material_home, read_first
from tests.panel import dive_scenes as S
from tests.test_material_entries import library
from tests.panel.test_read_first import turn  # noqa: F401 -- a fixture

ASKED = "why won't my material assign?"


def told(s, line=ASKED, network="/obj"):
    s.reset_counts()
    found = read_first.Found(network=network)
    for _ in material_home.in_pieces(s.hou, line, found):
        pass
    assert not s.cooks, s.cooks
    return material_home.line_for_model(found)


@pytest.fixture
def scene(monkeypatch):
    return library(monkeypatch, ["nest/gold"])[0]


@pytest.mark.parametrize("network", ["/obj", "/obj/model", "/out"])
def test_from_anywhere_else_the_cause_on_the_stage_is_named(scene, network):
    line = told(scene, network=network)
    assert "/stage/wear assigns /materials/gold to /ball" in line and "Material flag" in line and "\n" not in line


@pytest.mark.parametrize("network", ["/stage", "/stage/looks", "/stage/looks/nest"])
def test_on_the_stage_nothing_is_added(scene, network):
    assert told(scene, network=network) == ""


def test_without_a_fault_the_model_is_told_where_to_look(monkeypatch):
    line = told(library(monkeypatch, ["clay", "nest/gold"])[0])
    assert "root /stage" in line and "/stage/wear" in line and "Read there" not in line


def test_a_stage_that_has_not_cooked_is_said_and_left_alone(monkeypatch):
    line = told(library(monkeypatch, ["nest/gold"], cooked=False)[0])
    assert "Not known yet" in line and "has not cooked" in line and "/why /stage/wear" in line and "isn't confirmed" in line


def test_a_bypassed_assignment_is_told(scene):
    scene.hou.node("/stage/wear").bypass(True)
    scene.cook_all()
    assert "/stage/wear is bypassed" in told(scene)


def test_a_scene_without_stage_materials_adds_nothing(monkeypatch):
    s = S.scene(monkeypatch)
    s.display(s.node(s.geo("model"), "box", "shape"))
    assert told(s) == ""


@pytest.mark.parametrize("line,yes", [
    (ASKED, True), ("the shader isnt showing on the car", True), ("is the gold material assigned to the ball?", True),
    ("assign the gold material to the ball", False), ("make a chrome material", False), ("why is it so slow?", False), ("", False)])
def test_only_a_question_about_a_material(line, yes):
    assert material_home.about_a_material(line) is yes


def test_the_model_gets_it_before_it_answers(scene, turn, monkeypatch):  # noqa: F811
    monkeypatch.delenv("SYNAPSE_READ_FIRST")
    monkeypatch.delenv("SYNAPSE_READ_LINES")
    ran = turn(ASKED, ["/stage/wear assigns /materials/gold to /ball, and that material is not on the stage."], "/obj")
    assert "/stage/wear assigns /materials/gold" in ran.first and "did not read the scene" not in ran.shown
    assert "materials of this scene" not in turn(ASKED, ["Let me look."], "/stage").first
    assert "materials of this scene" not in turn("why is the box so big?", ["It is 3 wide."], "/obj").first


@pytest.mark.parametrize("network", ["/obj", "/stage", "/stage/looks/nest"])
def test_before_a_cook_the_flag_is_likely_and_the_reply_is_held_to_it(monkeypatch, network):
    s = library(monkeypatch, ["nest/gold"], cooked=False)[0]
    found = read_first.Found(network=network)
    for _ in material_home.in_pieces(s.hou, ASKED, found):
        pass
    line = material_home.line_for_model(found)
    assert "Material flag of /stage/looks/nest/gold is off" in line and "/why /stage/wear" in line
    under = material_home.unsettled(found, "Gold isn't connected. Wire it to the subnet's output.")
    assert "Material flag of /stage/looks/nest/gold is off" in under and "isn't confirmed" in under and "/why /stage/wear" in under
    assert material_home.unsettled(found, "Most likely the Material flag on gold is off.") == ""


def test_before_a_cook_without_a_sign_no_reason_is_certain(monkeypatch):
    s = library(monkeypatch, ["clay", "nest/gold"], cooked=False)[0]
    found = read_first.Found(network="/stage")
    for _ in material_home.in_pieces(s.hou, ASKED, found):
        pass
    assert "name none as certain" in material_home.line_for_model(found) and material_home.likely(found) == ""
    assert "No reason is confirmed" in material_home.unsettled(found, "The primitive path is wrong. Fix it.")
    assert material_home.unsettled(found, "I can't tell yet, because the stage has not cooked.") == ""


def test_a_shader_the_library_names_in_a_subnet_is_not_called_unconnected(monkeypatch):
    from synapse.server import shader_read
    for cooked in (True, False):
        s = library(monkeypatch, ["nest/gold"], cooked=cooked)[0]
        s.node(s.hou.node("/stage/looks/nest"), "suboutput", "suboutput1")
        found = shader_read.checks(s.hou.node("/stage/looks/nest").children(), None)
        assert not any("not connected" in said for _n, said in found), found


@pytest.mark.parametrize("line, yes", [
    ("whats wrong with my materail asignment", True), ("why is my ball not gold", True), ("the assignment isnt taking", True), ("ball still grey, any ideas?", True),
    ("is wear even doing anything", True), ("the ball isnt falling", False), ("how do i add a bump to the gold shader", False), ("make the ball gold", False),
    ("what's the difference between a shader and a material?", False), ("the gold looks great, thanks", False), ("why is the sim so slow", False)])
def test_a_complaint_is_known_by_the_names_in_the_scene(monkeypatch, line, yes):
    s = library(monkeypatch, ["nest/gold"], cooked=False)[0]
    found = read_first.Found(network="/stage")
    for _ in material_home.in_pieces(s.hou, line, found):
        pass
    assert (material_home.about_a_material(line) or material_home.may_be_about_one(line) and material_home.named_there(line, found)) is yes
