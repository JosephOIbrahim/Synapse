"""A recipe call through the real build tool handler, from the model's words to the receipt."""
import pytest

import scene_recipe_stand_in as stand_in

pytest.importorskip("pxr")

CALLS = {
    "light_rig": {"subject": "/ball"},
    "camera": {"focal_length": 35},
    "karma_settings": {"engine": "xpu"},
    "material": {"base_color": "red", "target": "/ball"},
    "sop_import": {"source": "/obj/geo1"},
}


@pytest.fixture
def hou(monkeypatch):
    hou = stand_in.scene()
    graph = stand_in.install(monkeypatch, hou)
    monkeypatch.setenv("SYNAPSE_SCENE_RECIPES", "1")
    hou.call = lambda **payload: type("H", (graph.SolarisGraphMixin,), {})()._handle_solaris_build_graph(payload)
    return hou


@pytest.mark.parametrize("recipe", CALLS)
def test_each_recipe_builds_meets_its_checklist_and_undoes_in_one_step(hou, recipe):
    if recipe == "karma_settings":
        hou.call(recipe="camera", recipe_values={})
    before, steps = hou.state(), len(hou.undos.undoLabels())
    answer = hou.call(recipe=recipe, recipe_values=CALLS[recipe])
    checks = answer["receipt"]["results"]
    assert answer["ends_turn"] and [c for c in checks if c["status"] != "met"] == []
    assert len(hou.undos.undoLabels()) == steps + 1
    hou.undos.performUndo()
    assert hou.state() == before


def test_the_five_recipes_chain_into_one_shot(hou):
    for recipe in ("sop_import", "camera", "light_rig", "material", "karma_settings"):
        values = {k: v for k, v in CALLS[recipe].items() if k != "subject"}
        answer = hou.call(recipe=recipe, recipe_values=values)
        assert answer["status"] == "created", answer["receipt_text"]
        assert all(c["status"] == "met" for c in answer["receipt"]["results"]), answer["receipt_text"]


def test_a_refusal_writes_nothing_and_leaves_the_turn_open(hou):
    before = hou.state()
    for payload in ({"recipe": "camera", "recipe_values": {"look_at": "/nope"}},
                    {"recipe": "camera", "recipe_values": {"lens": 35}},
                    {"recipe": "camera", "nodes": [{"id": "a", "type": "null"}]}):
        answer = hou.call(**payload)
        assert answer["status"] == "refused" and answer["error"] and not answer["ends_turn"]
    assert hou.state() == before


def test_off_by_default(hou, monkeypatch):
    monkeypatch.delenv("SYNAPSE_SCENE_RECIPES")
    before = hou.state()
    with pytest.raises(Exception, match="overrides"):
        hou.call(recipe="camera", recipe_values={})
    assert hou.state() == before
