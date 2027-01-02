"""What SYNAPSE's own edits leave behind, and that recording never gets in an edit's way."""
import json

import pytest

from synapse.core import request_scope
from synapse.server import main_thread
from synapse.touched import capture, ledger, record


def key_light(scene):
    return scene.node("/stage", "light", "key", xn__inputsexposure_vya=3.0)


def changes(node):
    return record.load(node)["changes"]


def lines(scene, kind):
    stamp = record.scene(scene.hou)
    return ledger.lines(stamp["id"], kind) if stamp else []


def steps(scene):
    return len(lines(scene, "step")) + capture.unlogged(scene.hou)


EXPOSURE = "xn__inputsexposure_vya"


def set_exposure(run, value=5.0, **more):
    return run("set_parm", node="/stage/key", parm=EXPOSURE, value=value, **more)


def test_a_setting_write_leaves_a_record_the_log_knows(scene, run):
    key = key_light(scene)
    reply = set_exposure(run)
    assert reply.success, reply.error
    [change] = changes(key)
    assert change["set"] == {EXPOSURE: [3.0, 5.0]} and change["tool"] == "set_parm" and not change["made"]
    line = ledger.check(change)
    assert line and line["path"] == "/stage/key" and line["session"] == key.sessionId() and line["run"] == capture.RUN
    assert line["states"][EXPOSURE]["new"] == record.typed(key.parm(EXPOSURE), scene.hou)
    assert change["by"] == "" and line["words"] == "" and line["model"] == ""
    assert steps(scene) == 0 and not scene.loose


def test_a_value_that_was_there_already_leaves_no_record(scene, run):
    """Nothing happened, and a record on the node would be a step in the artist's undo list."""
    key = key_light(scene)
    assert set_exposure(run, 3.0).success
    assert changes(key) == [] and steps(scene) == 0


def test_beside_a_change_it_is_named_but_has_no_old_and_new(scene, run):
    with scene.building():
        box = scene.node(scene.geo(), "box", "a")
    assert run("set_parm", node=box.path(), parm="size", value=[2.0, 1.0, 1.0]).success
    [change] = changes(box)
    assert change["set"] == {"sizex": [1.0, 2.0]} and change["same"] == ["sizey", "sizez"]


def test_recording_changes_neither_the_reply_nor_the_receipt(scene, run, monkeypatch):
    key_light(scene)
    with_record = set_exposure(run).data
    monkeypatch.setattr(capture, "before", lambda *a, **k: None)
    scene.set(scene.hou.node("/stage/key"), **{EXPOSURE: 3.0})
    without = set_exposure(run).data
    assert with_record == without


def test_a_tuple_and_several_settings_are_one_record(scene, run):
    cam = scene.node("/stage", "camera", "cam")
    assert run("set_parm", node="/stage/cam", parms={"t": [1.0, 2.0, 3.0], "focalLength": 35.0}).success
    [change] = changes(cam)
    assert change["set"]["tx"] == [0.0, 1.0] and change["set"]["tz"] == [0.0, 3.0]
    assert change["set"]["focalLength"][1] == 35.0 and len(lines(scene, "change")) == 1
    assert run("set_parm", node="/stage/cam", parm="t", value=[4.0, 2.0, 3.0]).success
    assert changes(cam)[-1]["set"] == {"tx": [1.0, 4.0]}


@pytest.mark.parametrize("kind, parm, value, old, new", [
    ("font", "text", "CLIENT_SHOW sh010", record.HELD_BACK, record.HELD_BACK),
    ("file", "file", "/jobs/secret_client/sh010/geo.bgeo.sc", record.HELD_BACK, record.HELD_BACK),
    ("attribwrangle", "class", "detail", 2, 0),
    ("normal", "docompute", 0, 1, 0),
])
def test_text_and_paths_never_reach_the_node(scene, run, kind, parm, value, old, new):
    node = scene.node(scene.geo(), kind, "n")
    reply = run("set_parm", node="/obj/geo1/n", parm=parm, value=value)
    assert reply.success, reply.error
    held = node.userData(record.KEY)
    assert "secret_client" not in held and "CLIENT_SHOW" not in held and "/jobs" not in held
    [change] = changes(node)
    if new == record.HELD_BACK:
        assert change["set"][parm][1] == record.HELD_BACK
        assert value in json.dumps(lines(scene, "change")[-1]["states"])


def test_write_source_records_the_setting_really_written(scene, run):
    key = key_light(scene)
    other = scene.node("/stage", "light", "fill", key)
    with scene.building():
        other.parm(EXPOSURE).setExpression('ch("../key/%s")' % EXPOSURE)
    reply = run("set_parm", node="/stage/fill", parm=EXPOSURE, value=6.0, mode="write_source")
    assert reply.success, reply.error
    assert changes(other) == [] and changes(key)[-1]["set"] == {EXPOSURE: [3.0, 6.0]}


def test_a_new_key_and_a_replaced_animation(scene, run):
    key = key_light(scene)
    reply = run("set_parm", node="/stage/key", parm=EXPOSURE, value=7.0, mode="key_at_frame", frame=1.0)
    assert reply.success, reply.error
    assert changes(key)[-1]["set"] == {EXPOSURE: [3.0, record.HELD_BACK]}
    assert set_exposure(run, 2.0, mode="replace").success
    assert changes(key)[-1]["set"] == {EXPOSURE: [record.HELD_BACK, 2.0]}
    assert lines(scene, "change")[-1]["states"][EXPOSURE]["old"]["keys"]


def test_a_new_node_is_recorded_with_what_is_not_default(scene, run):
    reply = run("create_node", parent="/stage", type="light", name="rim")
    assert reply.success, reply.error
    [change] = changes(scene.hou.node("/stage/rim"))
    assert change["made"] and change["tool"] == "create_node" and all(v[0] is None for v in change["set"].values())
    assert steps(scene) == 0 and not scene.loose


def test_other_tools_count_a_step_and_record_what_they_made(scene, run):
    scene.node("/stage", "null", "here")

    def make(payload):
        with scene.hou.undos.group("x"):
            lib = scene.hou.node("/stage").createNode("materiallibrary", "mats")
            return {"matlib_path": lib.path()}
    run.handler._registry.register("create_material", make)
    assert run("create_material", node="/stage/here").success
    [change] = changes(scene.hou.node("/stage/mats"))
    assert change["made"] and change["tool"] == "create_material"
    [step] = lines(scene, "step")
    assert step["tool"] == "create_material" and "/stage/mats" in step["paths"] and "/stage/here" in step["paths"]
    assert not scene.loose


def test_nothing_is_written_inside_an_asset_open_for_editing(scene, run):
    def inside(asset):
        asset.createNode("null", "inner")
    tool = scene.asset(scene.geo(), "tool", "studio::tool::1.0", inside, matches=False)
    inner = tool.node("inner")
    capture.made(inner, "create_node", scene.hou)
    assert inner.userData(record.KEY) is None
    assert steps(scene) == 1


def test_a_batch_records_each_step(scene, run):
    key = key_light(scene)
    reply = run("batch_commands", commands=[
        {"type": "set_parm", "payload": {"node": "/stage/key", "parm": EXPOSURE, "value": 5.0}},
        {"type": "create_node", "payload": {"parent": "/stage", "type": "null", "name": "a"}},
        {"type": "execute_python", "payload": {"content": "result = 1"}},
        {"type": "get_parm", "payload": {"node": "/stage/key", "parm": EXPOSURE}},
    ])
    assert reply.success and reply.data["batch_status"] == "complete", reply.data
    assert changes(key)[-1]["set"] == {EXPOSURE: [3.0, 5.0]}
    assert [s["tool"] for s in lines(scene, "step")] == ["execute_python"]
    assert changes(scene.hou.node("/stage/a"))[0]["made"]


def test_python_counts_even_when_it_fails_part_way_and_a_refusal_does_not(scene, run):
    key_light(scene)
    assert not run("set_parm", node="/stage/nothing", parm=EXPOSURE, value=1.0).success
    assert steps(scene) == 0
    assert run("execute_python", content="hou.node('/stage/key').parm('%s').set(9)\nraise RuntimeError('x')"
               % EXPOSURE).success is False
    assert steps(scene) == 1
    assert run("execute_python", content="(", dry_run=True).success and steps(scene) == 1


def test_a_command_that_timed_out_counts_without_waiting_again(scene, run, monkeypatch):
    key_light(scene)
    assert set_exposure(run).success

    def busy(payload):
        raise main_thread.MainThreadTimeout("still running")
    run.handler._registry.register("execute_vex", busy)
    waited = []
    monkeypatch.setattr(main_thread, "run_on_main", lambda *a, **k: waited.append(k.get("label")))
    assert not run("execute_vex", snippet="1;").success
    assert "touched:step" not in waited and waited.count("touched:look") == 1 and capture.unlogged(scene.hou) == 1
    monkeypatch.undo()


@pytest.mark.parametrize("command", ["get_parm", "inspect_node", "layout_network", "tops_cook_node", "render",
                                     "memory_write", "farm_jobs", "get_scene_info", "undo"])
def test_reads_cooks_layout_and_memory_count_nothing(scene, run, command, monkeypatch):
    scene.node("/stage", "null", "n")
    scene._unsaved = True
    run.handler._registry.register(command, lambda payload: {})
    called = []
    monkeypatch.setattr(capture, "step", lambda *a, **k: called.append(a))
    run(command, node="/stage/n")
    assert called == []


def test_an_unchanged_scene_is_not_stamped_by_a_step(scene, run):
    run.handler._registry.register("execute_vex", lambda payload: {})
    scene._unsaved = False
    assert run("execute_vex", snippet="1;").success
    assert record.scene(scene.hou) is None and capture.unlogged(scene.hou) == 1
    scene._unsaved = True
    assert run("execute_vex", snippet="1;").success
    assert record.scene(scene.hou) and len(lines(scene, "step")) == 2 and capture.unlogged(scene.hou) == 0
    assert not scene.loose


# -- who asked ------------------------------------------------------------------------------------

def test_the_panels_own_call_is_named_in_the_log(scene, run, asking):
    key = key_light(scene)
    assert set_exposure(run, asked=asking()).success
    line = lines(scene, "change")[-1]
    assert changes(key)[-1]["by"] == "local" and line["model"] == "local-model" and line["words"] == "make the key warmer"
    assert line["request"].startswith(capture.RUN)
    held = key.userData(record.KEY)
    assert "local-model" not in held and "warmer" not in held


def test_a_batch_names_its_own_edits(scene, run, asking):
    key = key_light(scene)
    commands = [{"type": "set_parm", "payload": {"node": "/stage/key", "parm": EXPOSURE, "value": 5.0}}]
    assert run("batch_commands", asked=asking(), commands=commands).success
    assert changes(key)[-1]["by"] == "local"


def test_an_outside_clients_edit_does_not_get_the_panels_model(scene, run, asking):
    key = key_light(scene)
    asking()
    assert set_exposure(run).success
    line = lines(scene, "change")[-1]
    assert changes(key)[-1]["by"] == "" and line["model"] == "" and line["words"] == "" and line["request"] == ""


def test_who_asked_crosses_to_the_main_thread_and_nobody_does_too(asking):
    mine = asking()
    with request_scope.asking("", {request_scope.SCOPE_ARG: mine.token}):
        hop = request_scope.carried(request_scope.asker)
    nobody = request_scope.carried(request_scope.asker)
    with request_scope.asking("", {request_scope.SCOPE_ARG: asking().token}):     # another call is running there
        assert hop() is mine and nobody() is None
    assert request_scope.asker() is None


# -- what must be counted -------------------------------------------------------------------------

@pytest.mark.parametrize("command", ["wedge", "tops_monitor_stream"])
def test_top_commands_that_write_are_counted(scene, run, command):
    scene._unsaved = True
    run.handler._registry.register(command, lambda payload: {})
    assert run(command, node="/stage").success and steps(scene) == 1


def test_a_command_that_failed_half_way_is_counted(scene, run):
    key = key_light(scene)

    def half(payload):
        key.parm(EXPOSURE).set(9.0)
        raise ValueError("the second one is wrong")
    run.handler._registry.register("render_settings", half)
    assert not run("render_settings", node="/stage/key", settings={EXPOSURE: 9.0}).success
    assert steps(scene) == 1


def test_a_library_that_was_there_is_not_called_made(scene, run):
    lib = scene.node("/stage", "materiallibrary", "mats")
    run.handler._registry.register("create_material", lambda payload: {
        "matlib_path": lib.path(), "shader_path": lib.path() + "/red", "made_library": False})
    assert run("create_material", node=lib.path()).success
    assert changes(lib) == []


@pytest.mark.parametrize("code", ["from synapse.touched import ledger", "from synapse import touched",
                                  "open(home + '/.synapse/touched/x')", "import os; os.environ['SYNAPSE_TOUCHED_DIR']"])
def test_a_script_that_names_the_private_log_is_not_run(scene, run, code):
    reply = run("execute_python", content=code + "\nresult = 1")
    assert not reply.success and "private change log" in reply.error


# -- recording must never get in the way ----------------------------------------------------------

def test_a_log_that_cannot_be_written_costs_the_record_only(scene, run, home):
    key = key_light(scene)
    home.write_text("a file where the folder should be")
    reply = set_exposure(run)
    assert reply.success, reply.error
    assert key.parm(EXPOSURE).eval() == 5.0 and changes(key) == [] and steps(scene) == 1
    home.unlink()
    assert set_exposure(run, 6.0).success
    assert len(lines(scene, "step")) == 1 and capture.unlogged(scene.hou) == 0


def test_a_node_that_refuses_user_data(scene, run, monkeypatch):
    key = key_light(scene)

    def refuse(*args):
        raise scene.hou.PermissionError("no")
    monkeypatch.setattr(key, "setUserData", refuse, raising=False)
    reply = set_exposure(run)
    assert reply.success, reply.error
    assert key.parm(EXPOSURE).eval() == 5.0 and steps(scene) == 1
    assert run("create_node", parent="/stage", type="null", name="b").success


@pytest.mark.parametrize("breaks_on", [1, 2])
def test_a_setting_that_cannot_be_read(scene, run, monkeypatch, breaks_on):
    key = key_light(scene)
    real, calls = record.typed, []

    def typed(parm, hou=None):
        calls.append(1)
        if len(calls) == breaks_on:
            raise scene.hou.OperationFailed("cannot read")
        return real(parm, hou)
    monkeypatch.setattr(record, "typed", typed)
    reply = set_exposure(run)
    assert reply.success, reply.error
    assert key.parm(EXPOSURE).eval() == 5.0 and changes(key) == [] and steps(scene) == 1


def test_a_log_another_program_holds(scene, run, home):
    from synapse.core.file_lock import locked
    key = key_light(scene)
    assert set_exposure(run).success
    path = home / (record.scene(scene.hou)["id"] + ".jsonl")
    with locked(path, 1.0):
        reply = set_exposure(run, 6.0)
    assert reply.success and key.parm(EXPOSURE).eval() == 6.0
    assert len(changes(key)) == 1 and steps(scene) == 1


def test_a_network_whose_parents_never_end_does_not_hang_the_edit():
    from unittest.mock import MagicMock
    assert capture._in_asset(MagicMock()) is False
