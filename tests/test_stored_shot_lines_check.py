"""A reopened chat never shows a scene line under the wrong change, or under none.

Written by a second reader who had not seen the code; each fault it found is a test. Real turn loop, TurnWatch,
look/live/words, store and reopened view; Houdini, the stage reading and the model are stand-ins.
"""
import sys
import types
from types import SimpleNamespace as NS

import pytest

from synapse.panel import capability_view, claude_worker, history_view, look, prompt_drive
from synapse.scene_recipes import reader
from synapse.scene_recipes.panel_turn import TurnWatch
from synapse.server import main_thread, session_store
from synapse.sight import live, shot
from synapse.sight.shot import Shot, Thing
from test_prompt_panel import panel  # noqa: F401 -- fixture
from test_prompt_sight import inline
from test_truth_gate import _loop

HEADING = "### In the scene when this finished"


class Node:
    def __init__(self, hou):
        self.hou = hou

    def childTypeCategory(self):
        return NS(name=lambda: "Lop")

    def displayNode(self):
        return NS(stage=lambda: self.hou.objects, errors=lambda: (), path=lambda: "/stage/out")

    def viewportLoadMasks(self):
        return None


@pytest.fixture
def scene(monkeypatch):
    """``scene.objects``: the names in the /stage that is loaded right now."""
    hou = NS(objects=("chair_of_scene_A",), file="/work/a.hip", tx=0, updateModeSetting=lambda: "auto",
             updateMode=NS(Manual="manual"), frame=lambda: 1.0)
    hou.hipFile = NS(path=lambda: hou.file)
    hou.node = lambda path: Node(hou) if path == "/stage" or path.startswith("/stage/") else None
    monkeypatch.setitem(sys.modules, "hou", hou)
    monkeypatch.setenv("SYNAPSE_SCENE_RECIPES", "1")
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, **_: fn())
    monkeypatch.setattr(live, "_slow", 0)
    monkeypatch.setattr(shot, "read", lambda stage, **_: Shot(things=tuple(
        Thing("/set/" + name, 1, "bare", view="in") for name in stage)))
    return hou


def _reopened(messages, tmp_path):
    path = str(tmp_path / "reopen.json")
    assert session_store.save_conversation(messages, path)
    rows, _, _ = capability_view.history_for_view(session_store.load_conversation(path))
    return "\n".join(row[1] for row in rows)


def _snapshot(hou, complete=True):
    """/stage/key, with a session id of its own in each scene file."""
    row = reader.NodeRow("light", "Lop", hash(hou.objects[0].rsplit("_", 1)[-1]), (), True, {"tx": str(hou.tx)})
    return reader.NetSnapshot({"/stage/key": row}, complete, hou.file)


def _open(hou, name="B"):
    hou.objects, hou.file, hou.tx = ("sofa_of_scene_" + name,), "/work/%s.hip" % name.lower(), 7


def _model_turn(hou, rounds, execute, complete=True, **more):
    """A turn through the real loop. ``rounds`` are callables giving (stop_reason, blocks)."""
    watch = TurnWatch(read=lambda: _snapshot(hou, complete))
    worker = NS(_abort=False, _messages=[{"role": "user", "content": "do it"}], _tools=[], _system="",
                activity_changed=NS(emit=lambda *_: None), token_received=NS(emit=lambda *_: None),
                _turn_watch=lambda: watch, _held_call=None,
                _provider=NS(stream=lambda **_: rounds.pop(0)()))
    worker._shot_after = types.MethodType(claude_worker.ClaudeWorker._shot_after, worker)
    worker._execute_tool_block = lambda block: execute(worker, watch, block)
    worker.__dict__.update(more)
    _loop()(worker, "key")
    return worker


def _use(cid, node):
    return lambda: ("tool_use", [{"type": "tool_use", "id": cid, "name": "houdini_set_parm",
                                  "input": {"node": node, "parm": "tx", "value": 1}}])


def _say(text="Done."):
    return lambda: ("end_turn", [{"type": "text", "text": text}])


def _ran(worker, watch, block, error=False):
    watch.before(block["name"], block["input"])
    sys.modules["hou"].tx += not error
    return {"type": "tool_result", "tool_use_id": block["id"], "content": "x", "is_error": error}


def test_1_a_scene_opened_during_a_typed_edit_is_not_stored_in_the_new_chat(panel, scene, monkeypatch, tmp_path):  # noqa: F811
    inline(panel)
    monkeypatch.setattr(panel, "_show_turn_receipt", lambda *_: None)
    monkeypatch.setattr(panel, "_hide_turn_receipt", lambda: None)
    scene_b = [{"role": "user", "content": "hello from B"}, {"role": "assistant", "content": "Hi."}]
    monkeypatch.setattr(session_store, "conversation_path", lambda *a: str(tmp_path / "b" / "c.json"))
    monkeypatch.setattr(session_store, "load_conversation_scoped", lambda **_: (list(scene_b), "current"))
    monkeypatch.setattr(session_store, "save_conversation_pinned", lambda *a: True)
    panel._conversation_path, panel._worker = str(tmp_path / "a" / "c.json"), None

    def edit_then_open_b():
        _open(scene)                               # File > Open before the shot is read
        panel._rebind_conversation()                # what the hipFile AfterLoad event calls
        return {"ok": True}, None

    prompt_drive._edit(panel, edit_then_open_b, lambda r, e: ("Changed /stage/key_of_A.", ""),
                       "set the key in A", {"changed": ["/stage/key_of_A"]})
    shown = _reopened(panel._messages, tmp_path)
    assert "hello from B" in shown
    assert HEADING not in shown, shown


def test_2_a_scene_opened_during_a_model_turn_is_not_read_as_this_change(scene, tmp_path):
    def final():
        _open(scene)                               # File > Open while the model writes
        return _say()()
    worker = _model_turn(scene, [_use("a", "/stage/key"), final], _ran)
    shown = _reopened(worker._messages, tmp_path)
    assert "sofa_of_scene_B" not in shown and "Another scene was opened" in shown, shown


def test_3_a_failed_call_has_no_after_this_change(scene, tmp_path):
    worker = _model_turn(scene, [_use("a", "/obj/geo1"), _say("I couldn't set it.")],
                         lambda w, watch, b: _ran(w, watch, b, error=True))
    shown = _reopened(worker._messages, tmp_path)
    assert HEADING not in shown, shown


def test_4_a_held_change_after_an_obj_change_does_not_report_the_solaris_shot(scene, monkeypatch, tmp_path):
    monkeypatch.setattr(reader, "diff", lambda a, b: (reader.Change("parm", "/obj/geo1", "tx"),))

    def execute(worker, watch, block):
        if block["id"] == "a":
            return _ran(worker, watch, block)
        worker._held_call = {"tool": block["name"], "input": block["input"], "found": []}
        return {"type": "tool_result", "tool_use_id": block["id"], "content": "held", "is_error": True}

    worker = _model_turn(scene, [_use("a", "/obj/geo1"), _use("b", "/stage/key")], execute)
    shown = _reopened(worker._messages, tmp_path)
    assert HEADING not in shown, shown      # the only change made was in /obj


def test_5_an_edit_the_artist_made_meanwhile_is_not_called_the_change(scene, tmp_path):
    def final():
        scene.objects = ("lamp_of_scene_A",)        # the artist edits the scene while the model writes
        return _say()()
    worker = _model_turn(scene, [_use("a", "/stage/key"), final], _ran)
    shown = _reopened(worker._messages, tmp_path)
    assert "In the scene when this finished" in shown and "after this change" not in shown


def test_6_a_typed_edit_that_opened_another_file_shows_no_shot(scene):
    where = {"added": [], "removed": [], "changed": ["/stage/key"]}
    assert HEADING in look.around(lambda: ("done", None), lambda _r: where)[2]
    assert look.around(lambda: _open(scene) or ("done", None), lambda _r: where)[2] == ""


def test_7_a_change_and_then_a_held_one_reports_the_first(scene, tmp_path):
    def execute(worker, watch, block):
        if block["id"] == "a":
            return _ran(worker, watch, block)
        worker._held_call = {"tool": block["name"], "input": block["input"], "found": []}
        return {"type": "tool_result", "tool_use_id": block["id"], "content": "held", "is_error": True}
    worker = _model_turn(scene, [_use("a", "/stage/key"), _use("b", "/stage/key")], execute)
    assert HEADING in _reopened(worker._messages, tmp_path)


def test_8_a_save_under_a_new_name_is_the_same_scene(scene, tmp_path):
    def final():
        scene.file = "/work/a_v002.hip"
        return _say()()
    shown = _reopened(_model_turn(scene, [_use("a", "/stage/key"), final], _ran)._messages, tmp_path)
    assert HEADING in shown and "Another scene" not in shown


def test_9_a_scene_too_big_to_compare_whole_still_gets_its_shot(scene, tmp_path):
    worker = _model_turn(scene, [_use("a", "/stage/key"), _say()],
                         lambda w, watch, b: _ran(w, watch, b, error=True), complete=False)
    assert HEADING in _reopened(worker._messages, tmp_path)


def test_10_a_picture_of_another_scene_is_not_shown_either(scene, monkeypatch, tmp_path):
    from synapse.sight import turn
    note = NS(lines=("In the viewport: brighter.",))
    monkeypatch.setattr(turn, "TurnSight", lambda: NS(before=lambda: None, closing=lambda **_: note))
    where = {"added": [], "removed": [], "changed": ["/stage/key"]}
    assert "brighter" in look.around(lambda: ("done", None), lambda _r: where)[2]
    assert look.around(lambda: _open(scene) or ("done", None), lambda _r: where)[2] == ""
    _open(scene, "A")

    def final():
        _open(scene, "C")
        return _say()()
    monkeypatch.setattr(look, "block", lambda _n: "### In the picture\n- brighter")
    seen = {"_look_after": lambda changes: "### In the picture\n- brighter"}
    assert "brighter" in _reopened(_model_turn(scene, [_use("a", "/stage/key"), _say()], _ran, **seen)._messages, tmp_path)
    assert "brighter" not in _reopened(_model_turn(scene, [_use("a", "/stage/key"), final], _ran, **seen)._messages, tmp_path)


# -- what held ----------------------------------------------------------------------

def test_held_an_ordinary_turn_stores_the_block_once_under_its_reply_and_sends_none(scene, tmp_path):
    worker = _model_turn(scene, [_use("a", "/stage/key"), _say()], _ran)
    assert str(worker._messages[-1]).count(HEADING) == 1       # in the receipt, ahead of its last sentence
    assert _reopened(worker._messages, tmp_path).count(HEADING) == 1
    assert HEADING not in str(history_view.neutral_endings(worker._messages))


def test_held_a_change_only_in_obj_stores_no_shot(scene, monkeypatch, tmp_path):
    monkeypatch.setattr(reader, "diff", lambda a, b: (reader.Change("parm", "/obj/geo1", "tx"),))
    worker = _model_turn(scene, [_use("a", "/obj/geo1"), _say()], _ran)
    assert HEADING not in _reopened(worker._messages, tmp_path)
