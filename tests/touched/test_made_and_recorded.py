"""What a setup builds is what it is said to have built. A node that is missing from the result gets no record, stays
off SYNAPSE's layer and can't be deleted by SYNAPSE again."""
import importlib
import json
import sys

import pytest

pytest.importorskip("pxr")

from synapse.core import request_scope  # noqa: E402
from synapse.mcp._tool_registry import TOOL_DEFS  # noqa: E402
from synapse.panel import record_action  # noqa: E402
from synapse.scene_recipes import reader  # noqa: E402
from synapse.touched import capture, layer  # noqa: E402

COMMAND = {d[0]: d[1] for d in TOOL_DEFS}
AT, KEY = "/stage/OUT", "/lights/key"
PRIMS = """from pxr import UsdGeom
stage = hou.pwd().editableStage()
UsdGeom.Sphere.Define(stage, '/teapot')
UsdGeom.Sphere.Define(stage, '/floor')
"""
SETUPS = {
    "houdini_create_node": {"parent": "/stage", "type": "null", "name": "n"},
    "houdini_create_usd_prim": {"node": AT, "prim_path": "/a", "prim_type": "Xform"},
    "houdini_modify_usd_prim": {"node": AT, "prim_path": KEY, "purpose": "render"},
    "houdini_set_usd_attribute": {"node": AT, "prim_path": KEY, "attribute_name": "inputs:exposure", "value": 2.0},
    "houdini_set_usd_primvar": {"node": AT, "prim_path": "/teapot", "primvar_name": "x", "value": 2.0, "type": "float"},
    "houdini_reference_usd": {"parent": "/stage", "file": "a.usda"},
    "houdini_configure_light_linking": {"node": AT, "light_path": KEY, "action": "include", "geo_paths": ["/teapot"]},
    "houdini_set_payload_loadstate": {"node": AT, "prim_path": "/teapot", "action": "load"},
    "houdini_create_point_instancer": {"node": AT, "prim_path": "/many", "prototypes": ["/teapot"], "positions": [[0, 0, 0]]},
    "houdini_manage_variant_set": {"node": AT, "prim_path": "/teapot", "action": "create", "variant_set": "v", "variants": ["a"]},
    "houdini_manage_collection": {"node": AT, "prim_path": "/teapot", "action": "create", "collection_name": "c", "paths": ["/teapot"]},
    "synapse_configure_render_passes": {"node": AT, "passes": ["beauty"]},
    "houdini_create_material": {"node": AT, "name": "m"},
    "houdini_create_textured_material": {"node": AT, "name": "m", "diffuse_map": "/a.exr", "geo_pattern": "/teapot"},
    "houdini_assign_material": {"node": AT, "prim_pattern": "/teapot", "material_path": "/materials/m"},
    "synapse_solaris_component_builder": {"asset_name": "chair"},
    "synapse_solaris_scene_template": {"scene_name": "shot"},
    "synapse_solaris_shotsetup_karma_xpu": {"shot": "shot", "verify": False},
    "synapse_solaris_build_graph": {"parent": "/stage", "nodes": [{"id": "a", "type": "null", "name": "a"},
                                                                 {"id": "b", "type": "null", "name": "b"}],
                                    "connections": [{"from": "a", "to": "b"}]},
    "synapse_light_by_role": {"subject": "teapot", "rule": "Set lights skip the teapot"},
}
#: Lists that make nodes and aren't built here, with the reason.
NOT_BUILT = {
    "synapse_solaris_import_megascans": "the stand-in has no inside for a new Component Geometry",
    "cops_create_node": "not in a LOP network", "cops_create_network": "not in a LOP network",
    "houdini_shot_render_ready": "runs two of the setups above, and a render",
}


@pytest.fixture
def shot(scene, monkeypatch, tmp_path):
    for name in ("component_builder", "scene_template"):
        importlib.import_module("synapse.mcp.tool_impls.solaris." + name)
    for name, module in list(sys.modules.items()):
        if name.startswith("synapse.") and hasattr(module, "HOU_AVAILABLE") and hasattr(module, "hou"):
            monkeypatch.setattr(module, "hou", scene.hou)
            monkeypatch.setattr(module, "HOU_AVAILABLE", True)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.usda").write_text("#usda 1.0\n", encoding="utf-8")
    key = scene.node("/stage", "light", "key", primpath=KEY)
    prims = scene.node("/stage", "pythonscript", "prims", key, python=PRIMS)
    scene.out = scene.node("/stage", "null", "OUT", prims)
    scene.display(scene.out)
    scene.folder = str(tmp_path)
    return scene


def build(shot, run, tool, **more):
    before = {n.path() for n in shot.hou.node("/stage").children()}
    payload = {**SETUPS[tool], **more}
    run.handler._handle_memory_decide = lambda payload: {"recorded": False}        # no memory of a test's rule
    run.handler._memory_on_main = lambda call: {"decisions": []}
    if "file" in payload:
        payload["file"] = shot.folder + "/" + payload["file"]
    if "shot" in payload:
        payload["layer_dir"] = shot.folder
    answer = run(COMMAND[tool], **payload)
    assert answer.success, answer.error
    new = {n.path() for n in shot.hou.node("/stage").children()} - before
    return new, json.loads(json.dumps(answer.data))


@pytest.mark.parametrize("tool", SETUPS)
def test_every_new_node_is_in_the_result(shot, run, tool):
    new, result = build(shot, run, tool)
    said = {p for p in request_scope.created_paths_from_result(tool, result) if p.count("/") == 2}
    assert new and said == new


def test_every_tool_that_says_what_it_made_is_tried():
    says = {*request_scope._CREATED_KEYS, *request_scope._CREATED_WHEN_SAID, "synapse_light_by_role", "synapse_solaris_build_graph",
            "houdini_shot_render_ready"}
    assert says == {*SETUPS, *NOT_BUILT}


def test_an_asset_that_was_there_already_is_not_said_to_be_made(shot, run):
    build(shot, run, "synapse_solaris_component_builder")
    again = run("solaris_component_builder", **SETUPS["synapse_solaris_component_builder"])
    assert again.data["status"] != "created"
    assert request_scope.created_paths_from_result("synapse_solaris_component_builder", again.data) == []


def test_off_takes_the_whole_light_setup_out(shot, run):
    switch = layer.start(shot.hou)
    was = switch.stage().Flatten().ExportToString()
    before = reader.snapshot(shot.hou)
    new, result = build(shot, run, "synapse_light_by_role", node=switch.path())
    out = shot.hou.node(result["display"])
    made = request_scope.created_paths_from_result("synapse_light_by_role", result)
    assert out.stage().GetPrimAtPath("/Render")
    assert record_action.after_turn(made, shot.hou, before=before) == ""
    assert out.input(0) == switch and out.isDisplayFlagSet()
    record_action.do("own_layer_off", {}, shot.hou)
    assert out.stage().Flatten().ExportToString() == was


@pytest.mark.parametrize("told", [True, False])
def test_a_node_no_tool_reported_is_named(shot, run, told):
    switch = layer.start(shot.hou)
    mine = shot.node("/stage", "light", "mine", primpath="/lights/mine")
    before = reader.snapshot(shot.hou)
    new, result = build(shot, run, "synapse_light_by_role", node=switch.path())
    made = [p for p in new if told or not p.endswith("karma_settings")]
    said = record_action.after_turn(made, shot.hou, before=before)
    assert ("/stage/karma_settings" in said and "no tool reported" in said) is not told
    assert mine.path() not in said and "OUTPUT" not in said and "synapse_begin" not in said


def test_a_scene_that_could_not_be_read_before_names_no_strangers(shot):
    layer.start(shot.hou)
    shot.node("/stage", "light", "new", primpath="/lights/new")
    assert record_action.after_turn([], shot.hou, before=reader.NetSnapshot()) == ""
    assert record_action.after_turn([], shot.hou) == ""


def test_the_houdini_probe_passes_on_the_stand_in(scene, monkeypatch, capsys):
    import runpy
    from pathlib import Path
    monkeypatch.setitem(sys.modules, "hou", scene.hou)
    monkeypatch.setattr(scene.hou.hipFile, "clear", lambda **_: None, raising=False)
    monkeypatch.setattr(scene.hou, "applicationVersionString", lambda: "stand-in", raising=False)
    probe = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts" / "own_layer_probe.py"))
    code = probe["main"]()
    said = capsys.readouterr().out
    assert code == 0 and "ALL PASSED" in said, said


def test_the_setup_probe_reads_its_answers_on_the_stand_in(scene, monkeypatch, capsys):
    """Only the two setups the stand-in can build, and not their undo step: it doesn't join a group's steps."""
    import runpy
    from pathlib import Path
    monkeypatch.setitem(sys.modules, "hou", scene.hou)
    monkeypatch.setattr(scene.hou.hipFile, "clear", lambda **_: None, raising=False)
    monkeypatch.setattr(capture, "built", capture.built)        # the probe times it, and doesn't put it back
    monkeypatch.setattr(scene.hou.undos, "performUndo", lambda: scene._undo_log.clear(), raising=False)
    probe = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts" / "setup_record_probe.py"))
    builds = probe["main"].__globals__["BUILDS"]
    for name in set(builds) - {"sand pile", "jello drop"}:
        del builds[name]
    probe["main"]()
    said = capsys.readouterr().out
    for name in builds:
        assert "ok   %s: all " % name in said and "ok   %s: recording cooked nothing" % name in said, said
