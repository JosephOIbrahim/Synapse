"""Input preflight tests. No native command, code or cook is executed."""
import ast
import base64
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from synapse.core.protocol import SynapseCommand
from synapse.server import handlers, solaris_compose_tools


@pytest.fixture
def registry(monkeypatch):
    # Stop at the registry boundary. Even the red control never invokes hou.
    # There is no scene here, so no node is looked for; tests/dive/test_refusals.py covers that check.
    monkeypatch.setattr("synapse.server.reach.check", lambda command, payload: None)
    registry = handlers.CommandHandlerRegistry()
    registry._floor_gate = MagicMock()
    registry._floor_gate.wrap.return_value = {"dispatched": True}
    return registry


def issue(registry, command, payload):
    registry.register(command, MagicMock())
    return registry.invoke(command, payload)


@pytest.mark.parametrize("command, arguments", [
    ("solaris_shotsetup_karma_xpu", {"shot": "shot#MARK#"}),
    ("solaris_shotsetup_karma_xpu", {"shot": "shot#MARK#", "layer_dir": "D:/output"}),
    ("solaris_shotsetup_karma_xpu", {"layer_dir": "D:/output#MARK#"}),
    ("shot_render_ready", {"layer_dir": "D:/output#MARK#"}),
    ("tops_render_sequence", {"output_dir": "$HIP/render#MARK#"}),
    ("tops_render_sequence", {"output_prefix": "render#MARK#"}),
    ("set_parm", {"node": "/stage/file", "parm": "file", "value": "left#MARK#right"}),
    ("set_parm", {"node": "/stage/file", "parms": {"tx": 2, "file": "left#MARK#right"}}),
    ("create_node", {"parms": {"name": "left#MARK#right"}}),
    ("solaris_build_graph", {"nodes": [{"parms": {"name": "left#MARK#right"}}]}),
    ("propose_graph", {"nodes": [{"parms": {"name": "left#MARK#right"}}]}),
    ("solaris_scene_template", {"scene_name": "left#MARK#right"}),
    ("create_textured_material", {"diffuse_map": "left#MARK#right"}),
    ("execute_vex", {"snippet": "// left#MARK#right"}),
    ("cops_set_opencl", {"kernel_code": "// left#MARK#right"}),
    ("tops_multi_shot", {"shots": [{"name": "shot", "overrides": {"label": "left#MARK#right"}}]}),
])
@pytest.mark.parametrize("marker", [chr(96), "$(", "\\"])
def test_unexpanded_inputs_rejected_before_dispatch(registry, command, arguments, marker):
    payload = json.loads(json.dumps(arguments, sort_keys=True).replace(
        "#MARK#", json.dumps(marker)[1:-1]))
    with pytest.raises(ValueError, match="Houdini|shot"):
        issue(registry, command, payload)
    registry._floor_gate.wrap.assert_not_called()


@pytest.mark.parametrize("payload, kind, field", [
    pytest.param({"parms": {"private" + chr(96): "value"}}, "Backtick", "a key of parms", id="backtick"),
    pytest.param({"parms": {"file": "private$("}}, "Dollar sign then (", "parms.file", id="dollar"),
    pytest.param({"nodes": [{"parms": {"file": "private\\"}}]}, "Backslash", "nodes[0].parms.file",
                 id="backslash"),
    pytest.param("private\0", "Null character", "the value", id="null"),
])
def test_expansion_refusal_identifies_class_and_field(payload, kind, field):
    from synapse.server.expansion_guard import check_value

    with pytest.raises(ValueError) as error:
        check_value(payload)
    text = str(error.value)
    assert text.startswith(f"{kind} in {field}.")
    assert "Houdini" in text and "private" not in text


def test_karma_shot_expansion_refusal_fits_status_line(registry):
    # synapse_solaris_shotsetup_karma_xpu leaves 40 characters after the prefix.
    payload = {"shot": "sh010", "long_field_" * 5: {"file": "private\\"}}
    with pytest.raises(ValueError) as error:
        issue(registry, "solaris_shotsetup_karma_xpu", payload)
    registry._floor_gate.wrap.assert_not_called()
    text = str(error.value)
    assert text.startswith("Backslash in ") and ".file." in text[:40]
    assert "Houdini" in text and "private" not in text


@pytest.mark.parametrize("command, payload", [
    ("tops_multi_shot", {"shots": [{"name": "sh010", "camera": "/camera/$HIP"}]}),
    ("tops_multi_shot", {"shots": [{"name": "sh010"}], "camera_pattern": "/camera/{shot!r}"}),
    ("tops_multi_shot", {"shots": [{"name": "sh010", "overrides": {"show": "artist's shot"}}]}),
    ("tops_multi_shot", {"shots": [{"name": "sh010", "overrides": {"show": "line\nbreak"}}]}),
    ("solaris_shotsetup_karma_xpu", {"shot": "$HIP"}),
    ("solaris_shotsetup_karma_xpu", {"layer_dir": "$UNKNOWN/layers"}),
    ("tops_render_sequence", {"output_dir": "$UNKNOWN/render"}),
])
def test_expanding_location_or_generator_input_never_reaches_tool(registry, command, payload):
    with pytest.raises(ValueError):
        issue(registry, command, payload)
    registry._floor_gate.wrap.assert_not_called()


@pytest.mark.parametrize("command, payload", [
    ("solaris_shotsetup_karma_xpu", {"shot": "sh010", "layer_dir": "$HIP/layers",
                                      "reason": "Use #MARK# as a label."}),
    ("configure_render_passes", {"passes": [{"name": "foo", "source_name": "tag#MARK#"}]}),
    ("set_usd_attribute", {"value": "tag#MARK#"}),
    ("tops_render_sequence", {"output_dir": "$JOB/images/$F4"}),
    ("tops_multi_shot", {"shots": [{"name": "sh010", "overrides": {"scale": 2.5}}],
                         "camera_pattern": "/cameras/{shot}_cam"}),
    ("set_parm", {"node": "/stage/file", "parm": "file", "value": "$HIP/img/test.$F4.exr"}),
    ("execute_vex", {"snippet": "@P.y += 1;"}),
    ("cops_set_opencl", {"kernel_code": "// ordinary text"}),
    ("get_parm", {"parm": "tag#MARK#"}),
    ("add_memory", {"content": "Use #MARK# in Markdown."}),
])
def test_plain_tokens_and_encoded_data_remain_available(registry, command, payload):
    payload = json.loads(json.dumps(payload, sort_keys=True).replace("#MARK#", chr(96)))
    assert issue(registry, command, payload) == {"dispatched": True}
    registry._floor_gate.wrap.assert_called_once()


def test_batch_preflight_stops_before_first_step(registry):
    jobs = [{"type": "set_parm", "payload": {"parm": "tx", "value": 2}},
            {"type": "batch_commands", "payload": {"commands": [
                {"type": "tops_render_sequence", "payload": {"output_dir": "out" + chr(96)}}]}}]
    with pytest.raises(ValueError, match="Houdini"):
        issue(registry, "batch_commands", {"commands": jobs})
    registry._floor_gate.wrap.assert_not_called()


def test_uninspectable_payload_is_refused(registry):
    payload = {}
    for _ in range(40):
        payload = {"nodes": [payload]}
    with pytest.raises(ValueError, match="deep"):
        issue(registry, "solaris_build_graph", payload)
    registry._floor_gate.wrap.assert_not_called()


def test_wire_receives_a_refusal_not_a_success(monkeypatch, registry):
    handler = handlers.SynapseHandler()
    handler._registry = registry
    registry.register("tops_render_sequence", MagicMock())
    monkeypatch.setattr(handlers, "HOU_AVAILABLE", False)
    monkeypatch.setattr(handlers._envelope, "envelope_active", lambda _: False)
    monkeypatch.setattr(handler, "_submit_logs", lambda *a, **kw: None)
    monkeypatch.setattr("synapse.host.memory_loop.observe_operation", lambda name, args, run: run())
    reply = handler.handle(SynapseCommand(type="tops_render_sequence", id="one",
                           payload={"output_dir": "$HIP/" + chr(96)}))
    assert reply.success is False and "Houdini" in reply.error
    registry._floor_gate.wrap.assert_not_called()


def test_legacy_parm_endpoint_validates_before_any_host_use():
    # Exercise the actual decorated function body without importing hwebserver.
    path = Path(__file__).parents[1] / "python/synapse/server/api_adapter.py"
    fn = next(f for f in ast.walk(ast.parse(path.read_text(encoding="utf8")))
              if isinstance(f, ast.FunctionDef) and f.name == "set_parm")
    fn.decorator_list.clear()
    ns = dict(__package__="synapse.server", _ensure_session=MagicMock(),
              _log_action=MagicMock(), hou=MagicMock(), hwebserver=SimpleNamespace(APIError=ValueError))
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(path), "exec"), ns)
    with pytest.raises(ValueError, match="Houdini"):
        ns["set_parm"](None, "/stage/read", "file", ["$HIP/safe", "tag" + chr(96)])
    ns["_ensure_session"].assert_not_called()
    ns["hou"].node.assert_not_called()


@pytest.mark.parametrize("shot, layer", [("sh" + chr(96), None), ("sh", "D:/out" + chr(96))])
def test_layer_base_refuses_before_expansion(monkeypatch, shot, layer):
    native = MagicMock()
    native.expandString.return_value = "D:/safe"
    monkeypatch.setattr(solaris_compose_tools, "hou", native)
    with pytest.raises((ValueError, solaris_compose_tools.sc.ComposeError), match="shot|Houdini"):
        solaris_compose_tools._resolve_layer_base(shot, layer)
    native.expandString.assert_not_called()


def test_windows_layer_path_refused_before_expansion_or_writes(tmp_path, monkeypatch):
    from synapse.server.solaris_compose import ComposeError

    # The same explicit Windows spelling on every OS. Even an unexpected
    # expansion could only target this test's disposable directory.
    root = tmp_path / "layers"
    native, stage, sdf, create_lop = MagicMock(), MagicMock(), MagicMock(), MagicMock()
    native.expandString.return_value = str(root)
    monkeypatch.setitem(sys.modules, "pxr", SimpleNamespace(Sdf=sdf))
    monkeypatch.setattr(solaris_compose_tools, "hou", native)
    monkeypatch.setattr(solaris_compose_tools, "HOU_AVAILABLE", True)
    monkeypatch.setattr(solaris_compose_tools.sc, "create_lop", create_lop)
    with pytest.raises(ComposeError, match="forward slashes"):
        solaris_compose_tools.build_karma_xpu_shot(
            stage, shot="sh010", layer_dir=r"D:\show\shot\layers", verify=False)
    native.expandString.assert_not_called()
    create_lop.assert_not_called()
    sdf.Layer.CreateNew.assert_not_called()
    assert not stage.mock_calls
    assert not root.exists()

    # The raw Houdini input uses forward slashes. The expanded filesystem
    # result keeps the host's native spelling.
    raw = "D:/show/shot/layers"
    assert solaris_compose_tools._resolve_layer_base("sh010", raw) == (raw, str(root))
    native.expandString.assert_called_once_with(raw)
    assert not root.exists()


def test_callback_is_a_valid_function_identifier():
    from synapse.server.handlers_hda import _promote_callback_script
    with pytest.raises(ValueError):
        _promote_callback_script("class")
    assert _promote_callback_script("apply_change") == "hou.phm().apply_change(kwargs)"


def test_only_mappings_are_trail_metadata():
    from synapse.core.parm_code import parm_code, parm_code_args
    text = parm_code("pass", {})
    assert parm_code_args(text) == {}
    assert parm_code_args(text.replace(base64.b64encode(b"{}").decode(),
                                       base64.b64encode(b"[]").decode())) is None


def test_supported_multi_shot_data_is_one_expansion_free_literal(registry):
    from test_multi_shot import _gen_script_for
    from synapse.core.parm_code import check_unexpanded
    shots = [{"name": "SQ010_SH020", "camera": "/cameras/hero", "frame_start": 10,
              "frame_end": 18, "overrides": {"density": 1.25, "label": "key light"}}]
    assert issue(registry, "tops_multi_shot", {"shots": shots}) == {"dispatched": True}
    code = _gen_script_for(shots)
    assert check_unexpanded(code) == code
    # Parse the actual mock parameter, without running any generated code.
    string = next(node.args[0] for node in ast.walk(ast.parse(code))
                  if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "loads")
    assert isinstance(string, ast.Constant)
    assert json.loads(string.value) == shots


# -- a path as Windows copies it -------------------------------------------------------------------

@pytest.mark.parametrize("path, kept", [
    ("D:\\show\\sh 010\\wood.<UDIM>.exr", "D:/show/sh 010/wood.<UDIM>.exr"), ("\\\\server\\share\\a.usd", "//server/share/a.usd"),
    ("D:\\new\\table.usd", "D:/new/table.usd")])
@pytest.mark.parametrize("command, payload", [
    ("reference_usd", {"parent": "/stage", "file": "#PATH#"}), ("set_parm", {"node": "/stage/file", "parm": "file", "value": "#PATH#"}),
    ("set_parm", {"node": "/stage/file", "parms": {"tx": 2, "file": "#PATH#"}}), ("solaris_shotsetup_karma_xpu", {"shot": "sh010", "layer_dir": "#PATH#"}),
    ("solaris_build_graph", {"nodes": [{"parms": {"file": "#PATH#"}}]}),
    ("batch_commands", {"commands": [{"type": "create_node", "payload": {"parms": {"file": "#PATH#"}}}, {"type": "ping"}]})])
def test_a_whole_windows_path_goes_on_with_forward_slashes(registry, command, payload, path, kept):
    def put(value):
        return json.loads(json.dumps(payload).replace("#PATH#", json.dumps(value)[1:-1]))
    given = put(path)
    issue(registry, command, given)
    assert registry._floor_gate.wrap.call_args.args[1] == put(kept)
    assert given == put(path)                       # the caller's own is not written over


@pytest.mark.parametrize("value", [
    "wood\\new.exr", "D:/show\\new.exr", "D:\\show\\`rm`", "D:\\show\\$(x)", "D:\\show\nD:\\other", "D:\\a.exr D:\\b.exr", "\\n", "\\\\", "D:\\a\0b"])
def test_what_is_not_one_whole_path_is_still_refused(registry, value):
    with pytest.raises(ValueError, match="Houdini"):
        issue(registry, "set_parm", {"node": "/stage/file", "parm": "file", "value": value})
    registry._floor_gate.wrap.assert_not_called()


def test_text_that_people_read_is_not_rewritten(registry):
    with pytest.raises(ValueError, match="Backslash in parms.text"):
        issue(registry, "create_node", {"parms": {"text": "D:\\show"}})


def test_code_keeps_its_own_backslashes(registry):
    issue(registry, "execute_python", {"content": "D:\\show"})
    assert registry._floor_gate.wrap.call_args.args[1] == {"content": "D:\\show"}
