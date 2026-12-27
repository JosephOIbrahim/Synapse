"""A question for a number cooks what it needs, and never a simulation, unknown code or a writer."""
import contextlib
from types import SimpleNamespace

import pytest

from synapse.panel import number_words
from synapse.server import answer_cook, introspection, long_operation


@pytest.fixture(autouse=True)
def no_window(monkeypatch):
    @contextlib.contextmanager
    def quiet(_title):
        yield SimpleNamespace(step=lambda *_a: None)
    monkeypatch.setattr(long_operation, "long_operation", quiet)


def ask(scene, node, cook=True, **more):
    with scene.read_only(cook=cook):
        return answer_cook.ready(node, scene.hou, **more)


def chain(scene):
    g = scene.geo()
    box = scene.node(g, "box", "crate")
    move = scene.node(g, "xform", "move", box)
    return g, move


def test_a_plain_chain_is_cooked_and_then_counted(scene, monkeypatch):
    _g, move = chain(scene)
    assert move.needsToCook()
    said = ask(scene, move)
    assert said["cooked_for_answer"] is True and not move.needsToCook()
    assert introspection._geometry_summary(move)["points"] == 8


def test_a_node_that_is_up_to_date_is_left_alone(scene):
    _g, move = chain(scene)
    scene.cook_all()
    assert ask(scene, move, cook=False) is None and not scene.cooks


@pytest.mark.parametrize("kind", ["dopimport", "solver"])
def test_a_simulation_never_starts(scene, kind):
    g, move = chain(scene)
    sim = scene.node(g, kind, "splash", move)
    end = scene.node(g, "null", "OUT", sim)
    said = ask(scene, end, cook=False)
    assert "/obj/geo1/splash" in said["not_cooked"] and "simulation" in said["not_cooked"]
    assert "timeline" in said["next_step"] and not scene.cooks


def test_a_solver_inside_an_asset_never_starts(scene):
    g, move = chain(scene)
    pool = scene.asset(g, "pool", "studio::pool", lambda a: scene.node(a, "dopnet", "sim"), move)
    said = ask(scene, scene.node(g, "null", "OUT", pool), cook=False)
    assert "/obj/geo1/pool" in said["not_cooked"] and not scene.cooks


def test_a_simulation_reached_by_an_object_merge_never_starts(scene):
    g, move = chain(scene)
    sim = scene.node(g, "solver", "splash", move)
    scene.display(sim)
    other = scene.geo("geo2")
    merge = scene.node(other, "object_merge", "bring", objpath1="/obj/geo1")
    said = ask(scene, merge, cook=False)
    assert "splash" in said["not_cooked"] and not scene.cooks


def onnx(scene, parent, source, **settings):
    new = dict(modelfile="C:/m/tint.onnx", output_data1="Cd:3", domaxbatch=0, maxbatch=65536)
    return scene.node(parent, "onnx", "net", source, **{**new, **settings})


CRASHES = [dict(output_data1="Cd:0"), dict(output_data1="P:3 Cd:0"), dict(output_data1="Cd:3", output_data2="N:00"),
           dict(domaxbatch=1, maxbatch=0), dict(domaxbatch=1, maxbatch=-1)]


@pytest.mark.parametrize("settings", CRASHES)
@pytest.mark.parametrize("where", ["above", "itself", "inside", "merged"])
def test_an_onnx_node_that_crashes_houdini_never_starts(scene, settings, where):
    g, move = chain(scene)
    if where == "inside":
        end = scene.asset(g, "tint", "studio::tint", lambda a: onnx(scene, a, None, **settings), move)
    else:
        end = onnx(scene, g, move, **settings)
    if where == "merged":
        end = scene.node(scene.geo("geo2"), "object_merge", "bring", objpath1=end.path())
    if where != "itself":
        end = scene.node(end.parent(), "null", "OUT", end)
    said = ask(scene, end, cook=False)
    assert "/net" in said["not_cooked"] and "crash" in said["not_cooked"] and not scene.cooks
    assert "a size above 0" in said["next_step"] or "1 or more" in said["next_step"]


@pytest.mark.parametrize("settings", [dict(), dict(output_data1="Cd"), dict(output_data1=""), dict(output_data1="Cd:10"),
                                      dict(domaxbatch=1, maxbatch=1), dict(domaxbatch=0, maxbatch=0)])
def test_any_other_onnx_node_is_cooked_as_before(scene, settings):
    g, move = chain(scene)
    with scene.read_only():         # the stand-in has no cook for this node, so what would start is read
        order = answer_cook._plan(scene.node(g, "null", "OUT", onnx(scene, g, move, **settings)), scene.hou)
    assert [n.name() for n in order] == ["crate", "move", "net", "OUT"]


def test_a_bypassed_onnx_node_stops_nothing(scene):
    g, move = chain(scene)
    net = onnx(scene, g, move, output_data1="Cd:0")
    with scene.building():
        net.bypass(True)
    assert ask(scene, scene.node(g, "null", "OUT", net))["cooked_for_answer"] is True


def test_the_branch_a_switch_does_not_take_is_not_cooked(scene):
    g, move = chain(scene)
    sim = scene.node(g, "solver", "splash", move)
    pick = scene.node(g, "switch", "pick", sim, move, input=1)
    assert ask(scene, pick)["cooked_for_answer"] is True
    assert "/obj/geo1/splash" not in scene.cooks


def test_code_that_never_ran_does_not_start(scene):
    g, move = chain(scene)
    said = ask(scene, scene.node(g, "python", "script", move), cook=False)
    assert "code" in said["not_cooked"] and "/obj/geo1/script" in said["next_step"]


def test_a_file_node_that_writes_does_not_start(scene):
    g, move = chain(scene)
    said = ask(scene, scene.node(g, "file", "keep", move, filemode="write"), cook=False)
    assert "writes a file" in said["not_cooked"]


def test_manual_update_is_named_and_nothing_cooks(scene):
    _g, move = chain(scene)
    with scene.building():
        scene.hou.setUpdateMode(scene.hou.updateMode.Manual)
    said = ask(scene, move, cook=False)
    assert "Manual" in said["not_cooked"] and "Auto Update" in said["next_step"]


def test_the_clock_ends_it_between_two_nodes(scene):
    _g, move = chain(scene)
    ticks = iter([0, 0, 9, 9, 9])
    said = ask(scene, move, clock=lambda: next(ticks))
    assert "longer than" in said["not_cooked"] and scene.cooks == ["/obj/geo1/crate"]
    assert "/obj/geo1/move" in said["next_step"]


def test_an_error_is_said_as_one(scene):
    _g, move = chain(scene)
    scene.set_error(scene.hou.node("/obj/geo1/crate"), "Bad thing")
    said = ask(scene, move)
    assert "error" in said["not_cooked"] and "Fix" in said["next_step"]


@pytest.mark.parametrize("line", [
    "how many points does the rock have", "what's the polycount of scatter1", "how tall is the tower",
    "count the prims on OUT", "what is the height of the grid", "point count of crate?", "how many copies are there",
    "[Context: /obj/geo1]\nhow big is it"])
def test_a_question_for_a_number(line):
    assert number_words.asks(line)


@pytest.mark.parametrize("line", [
    "add a camera", "scatter 500 points on the grid", "make it taller", "how long does this take", None, "",
    "how many lights are there", "what's the focal length", "what's the depth of field set to", "why is it black"])
def test_other_lines_cook_nothing(line):
    assert not number_words.asks(line)


def inspect(monkeypatch, scene, node, **payload):
    from synapse.server import handlers, main_thread
    monkeypatch.setattr(handlers, "HOU_AVAILABLE", True)
    monkeypatch.setattr(handlers, "hou", scene.hou, raising=False)
    monkeypatch.setattr(introspection, "hou", scene.hou)
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, **_k: fn())
    return handlers.SynapseHandler()._handle_inspect_node(
        {"node": node, "include_geometry": True, "compact": True, **payload})


def test_the_tool_gives_the_count_of_what_an_object_shows(scene, monkeypatch):
    g, move = chain(scene)
    scene.display(move)
    geo = inspect(monkeypatch, scene, g.path(), cook_for_answer=True)["geometry"]
    assert geo["points"] == 8 and geo["of"] == "/obj/geo1/move" and geo["cooked_for_answer"] is True


def test_the_tool_gives_the_step_when_it_may_not_cook(scene, monkeypatch):
    g, move = chain(scene)
    scene.node(g, "solver", "splash", move)
    geo = inspect(monkeypatch, scene, "/obj/geo1/splash", cook_for_answer=True)["geometry"]
    assert "simulation" in geo["not_cooked"] and geo["next_step"].startswith("To get the number")


def test_without_the_question_the_tool_never_cooks(scene, monkeypatch):
    _g, move = chain(scene)
    assert inspect(monkeypatch, scene, move.path())["geometry"]["observation_status"] == "dirty_not_forced"
    assert not scene.cooks


@pytest.mark.parametrize("line, cooks", [("how many points does the crate have?", True), ("why is the crate black?", None)])
def test_the_panel_asks_for_it_only_for_a_number(monkeypatch, line, cooks):
    pytest.importorskip("PySide6")
    from unittest.mock import MagicMock
    from synapse.core import request_scope
    from synapse.panel import claude_worker as cw
    # a model that sends the panel's own word for it doesn't get it by that
    call = {"node": "/obj/geo1/crate", "cook_for_answer": True}
    worker = cw.ClaudeWorker(messages=[{"role": "user", "content": line}, {"role": "assistant", "content": [
        {"type": "tool_use", "id": "t1", "name": "synapse_inspect_node", "input": call}]}], enforce_worker_policy=False)
    worker.tool_status = MagicMock()
    worker._request_scope = request_scope.begin("test")
    seen = []
    monkeypatch.setattr(cw, "try_mcp_tool_call", lambda name, given: seen.append(given)
                        or {"content": [{"type": "text", "text": "{}"}]})
    try:
        worker._execute_tool_block({"id": "t1", "name": "synapse_inspect_node", "input": call})
    finally:
        request_scope.end(worker._request_scope)
    assert seen[0].get("cook_for_answer") is cooks and seen[0].get("include_geometry") is cooks
