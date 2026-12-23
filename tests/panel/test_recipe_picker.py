"""The list of Solaris setups: the real panel and form, a stand-in scene, no Houdini."""
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import scene_recipe_stand_in as stand_in  # noqa: E402
from test_panel_editorial import make_panel, settle  # noqa: E402,F401

from synapse.host.panel_workers import active_workers  # noqa: E402
from synapse.panel import recipe_action  # noqa: E402
from synapse.scene_recipes import library, surface  # noqa: E402
from synapse.scene_recipes.contract import PrimFact, Refusal  # noqa: E402


def test_every_recipe_and_value_has_words_for_the_artist():
    assert set(recipe_action.SUMMARIES) == set(recipe_action.FIELDS) == set(library.RECIPES)
    for recipe in library.RECIPES.values():
        assert list(recipe_action.FIELDS[recipe.id]) == [s.name for s in recipe.slots]


@pytest.mark.parametrize("recipe, raw, given", [
    ("camera", {"focal_length": " 35 ", "name": "", "look_at": None}, {"focal_length": "35"}),
    ("material", {"target": "/a", "base_color": "0.6, 0.1,0.1"},
     {"target": "/a", "base_color": ["0.6", "0.1", "0.1"]}),
    ("light_rig", {"rim": True, "output": False, "subject": ""}, {"rim": True, "output": False})])
def test_typed_text_becomes_the_recipes_values(recipe, raw, given):
    assert recipe_action.typed(recipe, raw) == given


@pytest.mark.parametrize("recipe, raw, says", [
    ("material", {"target": ""}, "Assign to is empty."),
    ("camera", {"focal_length": "wide"}, "Focal length, mm needs a number"),
    ("karma_settings", {"resolution": "big"}, "Resolution needs a width and height")])
def test_a_value_to_fix_is_named_as_the_form_names_it(recipe, raw, says):
    refusal = recipe_action.typed(recipe, raw)
    assert isinstance(refusal, Refusal) and refusal.why.startswith(says)


def test_the_camera_field_offers_cameras_and_the_others_geometry():
    prims = [PrimFact("/cameras/a", "Camera"), PrimFact("/world/chair", "Mesh"),
             PrimFact("/lights/key", "RectLight"), PrimFact("/Render", "Scope")]
    assert recipe_action.prims_for("camera", prims) == ["/cameras/a"]
    prims += [PrimFact("/world", "Xform"), PrimFact("/lights", "Scope")]
    assert recipe_action.prims_for("target", prims) == ["/world/chair", "/world"]
    assert recipe_action.prims_for("target", None) == []


def test_no_receipt_is_never_told_as_a_build():
    text, outcome, changed = recipe_action.outcome("camera", "/stage", None, "timed out")
    assert outcome == "failed" and changed and "Not confirmed as built" in text and "timed out" in text


@pytest.fixture
def scene(monkeypatch):
    monkeypatch.setenv("SYNAPSE_SCENE_RECIPES", "1")
    monkeypatch.delenv("SYNAPSE_RECIPES_BY_MODEL", raising=False)
    hou = stand_in.scene()
    graph = stand_in.install(monkeypatch, hou)
    handler = type("H", (graph.SolarisGraphMixin,), {})()

    def call(recipe_id, given, parent):
        return handler._handle_solaris_build_graph({
            "recipe": recipe_id, "recipe_values": given, "parent": parent,
            surface.TICKET: surface.issue_ticket()}), None
    hou.recipe_call = call
    hou.handler = handler
    return hou


def opened(make_panel, scene, recipe, **fields):  # noqa: F811
    panel = make_panel()
    panel._recipe_launch = panel._recipe_run_on_main = lambda fn: fn()
    panel._recipe_call = scene.recipe_call
    panel._build_btn.click()
    picker = panel._recipe_picker
    picker.choice.setCurrentIndex(picker.choice.findData(recipe))
    for name, value in fields.items():
        picker._fields[name].setText(value)
    settle()
    return panel, picker


def test_a_pick_builds_and_shows_the_receipt_in_the_chat(make_panel, scene):  # noqa: F811
    panel, picker = opened(make_panel, scene, "camera", focal_length="35")
    choices = {a.text(): a for a in picker.prim_menu("look_at", picker._fields["look_at"]).actions()}
    choices["/ball"].trigger()
    assert picker._fields["look_at"].text() == "/ball"
    picker.build.click()
    settle()
    assert panel._converse_stack.currentIndex() == 0 and panel._input.isVisible()
    shown = panel._chat.toPlainText()
    assert "Built," in shown and "checks met" in shown and recipe_action.SIGNED in shown
    ask, answer = panel._messages[-2:]
    assert ask["role"] == "user" and "Camera" in ask["content"]
    assert answer["role"] == "assistant" and "Built," in answer["content"][0]["text"]
    json.dumps(panel._messages)


def test_a_refusal_keeps_the_form_and_writes_nothing(make_panel, scene):  # noqa: F811
    before = scene.state()
    panel, picker = opened(make_panel, scene, "camera", look_at="/nope")
    picker.build.click()
    settle()
    assert panel._converse_stack.currentWidget() is picker and picker.build.isEnabled()
    assert "There is no /nope" in picker.message.text() and picker._fields["look_at"].text() == "/nope"
    assert scene.state() == before and panel._messages == []


def test_a_second_build_waits_for_the_first(make_panel, scene):  # noqa: F811
    panel, picker = opened(make_panel, scene, "camera")
    held = []
    panel._recipe_launch = held.append
    picker.build.click()
    assert not picker.build.isEnabled()
    assert panel._run_recipe("camera", {}, "/stage") is False and len(held) == 1
    held[0]()
    assert picker.build.isEnabled()


@pytest.mark.parametrize("scale, width, height", [(1.0, 380, 700), (2.25, 1125, 900), (2.25, 1600, 2000)])
def test_the_form_never_needs_more_width_than_the_pane(make_panel, scene, scale, width, height):  # noqa: F811
    panel = make_panel(scale, width, height)
    panel._open_recipes()
    for index in range(panel._recipe_picker.choice.count()):
        panel._recipe_picker.choice.setCurrentIndex(index)
        for _ in range(3):      # the scroll bar's own width takes a second pass
            settle()
        picker = panel._recipe_picker
        page, view = picker.scroll.widget(), picker.scroll.viewport()
        assert max(page.width(), page.minimumSizeHint().width()) <= view.width()
        for button in (picker.build, picker.back):      # in view without scrolling
            assert button.mapTo(panel, button.rect().bottomRight()).y() < panel.height()
        if height == 2000:      # a tall pane shows every field at once
            assert picker.scroll.verticalScrollBar().maximum() == 0
    picker.back.click()
    settle()
    assert panel._converse_stack.currentIndex() == 0 and panel._input.isVisible()


def test_only_the_artists_ticket_starts_a_recipe_and_only_once(scene):
    before = scene.state()
    pick = {"recipe": "camera", "recipe_values": {}}
    for ticket in ({}, {surface.TICKET: "guess"}, {surface.TICKET: None}):
        with pytest.raises(Exception, match="overrides"):
            scene.handler._handle_solaris_build_graph({**pick, **ticket})
    assert scene.state() == before
    held = surface.issue_ticket()
    assert scene.handler._handle_solaris_build_graph({**pick, surface.TICKET: held})["status"] == "created"
    with pytest.raises(Exception, match="overrides"):
        scene.handler._handle_solaris_build_graph({**pick, surface.TICKET: held})


def test_the_model_is_not_offered_recipes_unless_asked(scene, monkeypatch):
    from synapse.scene_recipes.panel_turn import offer
    tools = [{"name": surface.BUILD_TOOL, "description": "", "input_schema": {
        "properties": {"recipe": {"enum": ["scatter_instances"]}}}}]
    assert offer(tools) is tools
    monkeypatch.setenv("SYNAPSE_RECIPES_BY_MODEL", "1")
    assert "camera" in offer(tools)[0]["input_schema"]["properties"]["recipe"]["enum"]


def test_the_list_is_absent_while_the_switch_is_off(make_panel, monkeypatch):  # noqa: F811
    monkeypatch.delenv("SYNAPSE_SCENE_RECIPES", raising=False)
    panel = make_panel()
    assert panel._build_btn is None
    assert not any("Solaris setup" in a.text() for a in panel._build_overflow_menu().actions())


def test_changing_the_setup_drops_the_last_setups_fields(make_panel, scene):  # noqa: F811
    _panel, picker = opened(make_panel, scene, "camera")
    picker.choice.setCurrentIndex(picker.choice.findData("sop_import"))
    settle()
    assert list(picker._fields) == ["source", "prim_path"]
    assert picker._rows.count() == 2


def test_nothing_else_starts_while_a_setup_is_being_built(make_panel, scene):  # noqa: F811
    panel, picker = opened(make_panel, scene, "camera", look_at="/nope")
    held = []
    panel._recipe_launch = held.append
    picker.build.click()
    undo = panel._turn_undo_before
    picker.back.click()
    assert panel._send("make it brighter") is False and panel._run_spatial() is False
    assert panel._turn_undo_before is undo and not getattr(panel, "_spatial_running", False)
    panel._build_btn.click()
    assert not picker.build.isEnabled()
    picker.back.click()
    held[0]()       # the refusal brings its form back
    assert panel._converse_stack.currentWidget() is picker and picker.build.isEnabled()
    assert "There is no /nope" in picker.message.text()


def test_a_build_that_never_reports_back_does_not_lock_the_list(make_panel, scene):  # noqa: F811
    panel, picker = opened(make_panel, scene, "camera")

    def lost(_fn):
        raise RuntimeError("no Qt thread")
    panel._recipe_run_on_main = lost
    picker.build.click()
    picker.back.click()
    panel._build_btn.click()
    assert picker.build.isEnabled() and picker.build.text() == "Build"


def test_typed_fields_are_plain_ones(make_panel, scene):  # noqa: F811
    """Seen in Houdini 22.0.508: an editable combo box loses the text typed after its first click."""
    from PySide6 import QtWidgets
    _panel, picker = opened(make_panel, scene, "camera")
    for recipe in library.RECIPES:
        picker.choice.setCurrentIndex(picker.choice.findData(recipe))
        assert not [c for c in picker.findChildren(QtWidgets.QComboBox) if c.isEditable()]


def test_a_second_panel_starts_nothing_while_a_setup_is_being_built(make_panel, scene):  # noqa: F811
    panel, picker = opened(make_panel, scene, "camera")
    other = make_panel()
    held, other_held = [], []
    panel._recipe_launch, other._recipe_launch = held.append, other_held.append
    other._spatial_launch = other_held.append
    picker.build.click()
    try:
        assert other._send("make it brighter") is False
        assert other._run_recipe("camera", {}, "/stage", prompted=True) is False
        assert other._run_spatial() is False and other_held == [] and other._worker is None
        assert recipe_action.BUSY in other._chat.toPlainText()
        assert panel._send("stop") is False and panel._send("make it brighter") is False
        assert panel._chat.toPlainText().count(recipe_action.WAIT) == 2
        assert "Another SYNAPSE panel" not in panel._chat.toPlainText()
        assert panel._run_spatial() is False
    finally:
        held[0]()
    assert not active_workers


def test_a_build_that_never_reports_back_frees_the_other_panels(make_panel, scene):  # noqa: F811
    panel, picker = opened(make_panel, scene, "camera")

    def lost(_fn):
        raise RuntimeError("no Qt thread")
    panel._recipe_run_on_main = lost
    picker.build.click()
    assert not active_workers


def test_a_setups_receipt_row_never_shows_the_last_turns_words(make_panel, scene):  # noqa: F811
    panel, picker = opened(make_panel, scene, "camera")
    panel._receipt_stamp.setText("No changes confirmed")
    panel._receipt_source.setText("Checked against the tool log")
    panel._receipt_stamp.show()
    panel._receipt_source.show()
    picker.build.click()
    settle()
    for label in (panel._receipt_stamp, panel._receipt_source):
        assert label.text() == "" and label.isHidden()


def test_a_receipt_is_not_saved_into_another_scenes_conversation(make_panel, scene, tmp_path):  # noqa: F811
    panel, picker = opened(make_panel, scene, "camera")
    held = []
    panel._recipe_launch = held.append
    panel._conversation_path = str(tmp_path / "a" / "conversation.json")
    picker.build.click()
    other = [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "Hi."}]
    panel._messages = list(other)                       # what File > Open does
    panel._conversation_path = str(tmp_path / "b" / "conversation.json")
    held[0]()
    settle()
    shown = panel._chat.toPlainText()
    assert "Built," in shown and "the scene that was open before" in shown
    assert panel._messages == other


def test_save_as_during_a_build_keeps_the_receipt(make_panel, scene, tmp_path):  # noqa: F811
    panel, picker = opened(make_panel, scene, "camera")
    held = []
    panel._recipe_launch = held.append
    picker.build.click()
    panel._conversation_path = str(tmp_path / "saved" / "conversation.json")
    held[0]()
    assert len(panel._messages) == 2


def test_build_typed_with_setups_off_is_answered_here(make_panel, monkeypatch):  # noqa: F811
    monkeypatch.delenv("SYNAPSE_SCENE_RECIPES", raising=False)
    panel = make_panel()
    assert panel._send("/build") is False and panel._worker is None
    assert "SYNAPSE_SCENE_RECIPES=1" in panel._chat.toPlainText()
