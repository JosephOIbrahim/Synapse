"""A recipe call through the real build tool handler, from the model's words to the receipt."""
import json
from pathlib import Path

import pytest

import scene_recipe_stand_in as stand_in
from synapse.scene_recipes import surface
from synapse.scene_recipes.library import FOR_MODEL

pytest.importorskip("pxr")

CALLS = {
    "light_rig": {"subject": "/ball"},
    "camera": {"focal_length": 35},
    "karma_settings": {"engine": "xpu"},
    "material": {"base_color": "red", "target": "/ball"},
    "sop_import": {"source": "/obj/geo1"},
    "scatter_copies": {"object": "/ball", "surface": "/geo1", "count": 30},
}


@pytest.fixture
def hou(monkeypatch):
    hou = stand_in.scene()
    graph = stand_in.install(monkeypatch, hou)
    monkeypatch.setenv("SYNAPSE_SCENE_RECIPES", "1")
    monkeypatch.setenv("SYNAPSE_RECIPES_BY_MODEL", "1")

    def call(**payload):
        if payload.get("recipe") not in FOR_MODEL:      # the artist's list only
            payload[surface.TICKET] = surface.issue_ticket()
        return type("H", (graph.SolarisGraphMixin,), {})()._handle_solaris_build_graph(payload)

    hou.call = call
    return hou


@pytest.mark.parametrize("recipe", CALLS)
def test_each_recipe_builds_meets_its_checklist_and_undoes_in_one_step(hou, recipe):
    if recipe == "karma_settings":
        hou.call(recipe="camera", recipe_values={})
    if recipe == "scatter_copies":          # something to land on
        hou.call(recipe="sop_import", recipe_values=CALLS["sop_import"])
    before, steps = hou.state(), len(hou.undos.undoLabels())
    answer = hou.call(recipe=recipe, recipe_values=CALLS[recipe])
    checks = answer["receipt"]["results"]
    assert answer["ends_turn"] and [c for c in checks if c["status"] != "met"] == []
    assert len(hou.undos.undoLabels()) == steps + 1
    hou.undos.performUndo()
    assert hou.state() == before


def test_the_recipes_chain_into_one_shot(hou):
    for recipe in ("sop_import", "scatter_copies", "camera", "light_rig", "material", "karma_settings"):
        values = {k: v for k, v in CALLS[recipe].items() if k != "subject"}
        answer = hou.call(recipe=recipe, recipe_values=values)
        assert answer["status"] == "created", answer["receipt_text"]
        assert all(c["status"] == "met" for c in answer["receipt"]["results"]), answer["receipt_text"]


def test_a_model_cannot_start_a_recipe_it_was_never_tested_on(hou):
    before = hou.state()
    assert not surface.admitted({"recipe": "scatter_copies"}) and surface.admitted({"recipe": "camera"})
    assert "scatter_copies" not in json.dumps(surface.recipe_tool_def()) and hou.state() == before


def test_scatter_says_how_many_copies_really_arrived(hou, monkeypatch):
    hou.call(recipe="sop_import", recipe_values=CALLS["sop_import"])
    whole = stand_in.compose

    def short(node):
        from pxr import UsdGeom
        stage = whole(node)
        for prim in stage.Traverse():
            if prim.IsA(UsdGeom.PointInstancer):
                UsdGeom.PointInstancer(prim).DeactivateIds([0, 1])
        return stage

    monkeypatch.setattr(stand_in, "compose", short)
    answer = hou.call(recipe="scatter_copies", recipe_values=CALLS["scatter_copies"])
    missed = [c for c in answer["receipt"]["results"] if c["status"] != "met"]
    assert [c["check"]["kind"] for c in missed] == ["copies"] and "28 copies" in missed[0]["found"]


def test_a_refusal_writes_nothing_and_leaves_the_turn_open(hou):
    before = hou.state()
    for payload in ({"recipe": "camera", "recipe_values": {"look_at": "/nope"}},
                    {"recipe": "camera", "recipe_values": {"lens": 35}},
                    {"recipe": "camera", "nodes": [{"id": "a", "type": "null"}]}):
        answer = hou.call(**payload)
        assert answer["status"] == "refused" and answer["error"] and not answer["ends_turn"]
    assert hou.state() == before


def test_nothing_is_built_while_switched_off(hou, monkeypatch):
    monkeypatch.setenv("SYNAPSE_SCENE_RECIPES", "0")
    before = hou.state()
    with pytest.raises(Exception, match="overrides"):
        hou.call(recipe="camera", recipe_values={})
    assert hou.state() == before


def test_a_new_node_with_an_error_is_taken_back_out(hou, monkeypatch):
    create = stand_in.Node.createNode

    def broken(self, kind, *args, **kwargs):
        node = create(self, kind, *args, **kwargs)
        if kind.startswith("camera"):
            node._errors = ("the lens is missing",)
        return node

    monkeypatch.setattr(stand_in.Node, "createNode", broken)
    before = hou.state()
    answer = hou.call(recipe="camera", recipe_values={})
    assert answer["status"] == "failed" and "the lens is missing" in answer["error"]
    assert not answer["ends_turn"] and hou.state() == before


@pytest.mark.parametrize("started, status, ends", [(False, "refused", False), (True, "failed", True)])
def test_a_timeout_says_whether_the_scene_may_have_changed(hou, monkeypatch, started, status, ends):
    from synapse.server import main_thread

    def late(*_args, **_kwargs):
        error = TimeoutError("late")
        error.started = started
        raise error

    monkeypatch.setattr(main_thread, "run_on_main", late)
    answer = hou.call(recipe="camera", recipe_values={})
    assert (answer["status"], answer["ends_turn"]) == (status, ends)
    assert "Traceback" not in answer["receipt_text"]


def test_undo_is_not_promised_when_it_is_off(hou, monkeypatch):
    monkeypatch.setattr(hou.undos, "areEnabled", lambda: False)
    text = hou.call(recipe="camera", recipe_values={})["receipt_text"]
    assert "Undo is turned off" in text and "One Ctrl+Z" not in text


def test_geometry_is_not_put_where_it_would_not_draw(hou):
    before = hou.state()
    answer = hou.call(recipe="sop_import", recipe_values={"source": "/obj/geo1", "prim_path": "/ball/inside"})
    assert answer["status"] == "refused" and "would not draw" in answer["error"]
    assert hou.state() == before


def test_the_stand_in_holds_what_the_shipped_catalogue_says():
    """Moving to another Houdini build has to fail here first: the recipes need a look."""
    root = Path(__file__).parent
    newest = max((root.parent / "rag" / "catalog").glob("h22.*"), key=lambda p: [int(n) for n in p.name[1:].split(".")])
    held = json.loads((root / "fixtures" / "scene_recipes_h22_parms.json").read_text(encoding="utf-8"))
    assert newest.name == "h" + held["build"]
    listed = json.loads((newest / "Lop.json").read_text(encoding="utf-8"))["types"]
    for kind, node in held["types"].items():
        parms = {p["name"]: p for p in listed[kind]["parms"]}
        for name, value in node["defaults"].items():
            if name in parms:
                whole, index = parms[name], 0
            else:                                  # one component: tx, colorg, resolutiony
                whole = parms[name[:-1]]
                index = next(s.index(name[-1]) for s in ("1234", "xyzw", "rgba") if name[-1] in s)
            default = whole["default"]
            assert value == (default[index] if isinstance(default, list) else default), (kind, name)
        for name, menu in node["menus"].items():
            assert menu["tokens"] == parms[name]["menu_tokens"], (kind, name)


def test_the_receipt_says_nothing_else_changed(hou):
    for recipe in ("sop_import", "camera", "light_rig", "material"):
        assert "Nothing else changed in /stage, /obj or /out." in hou.call(recipe=recipe, recipe_values=CALLS[recipe])["receipt_text"]


def test_a_change_outside_the_build_is_named(hou, monkeypatch):
    from synapse.scene_recipes import engine
    whole = engine.build

    def careless(hou_, *args, **kwargs):
        done = whole(hou_, *args, **kwargs)
        hou_.node("/stage").createNode("null", "stray")
        return done

    monkeypatch.setattr(engine, "build", careless)
    text = hou.call(recipe="camera", recipe_values=CALLS["camera"])["receipt_text"]
    assert "Also changed, and not part of this build\n- Added /stage/stray: null" in text and "Nothing else" not in text


def test_a_scene_too_big_to_compare_says_so(hou, monkeypatch):
    from synapse.scene_recipes import reader
    monkeypatch.setattr(reader, "snapshot", lambda hou_: reader.NetSnapshot({}, False))
    answer = hou.call(recipe="camera", recipe_values=CALLS["camera"])
    assert answer["status"] == "created" and "was not read in full" in answer["receipt_text"]


@pytest.mark.parametrize("color, said", [([0.6, 0.03, 0.03], False), ("red", True), (None, True)])
def test_a_color_typed_as_numbers_is_not_called_synapses_choice(hou, color, said):
    values = {"target": "/ball", **({"base_color": color} if color else {})}
    chosen = hou.call(recipe="material", recipe_values=values)["receipt"]["chosen"]
    assert any(line.startswith("Base color") for line in chosen) is said
