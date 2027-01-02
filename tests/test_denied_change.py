"""A reply that says nothing was changed, above a list of what was; and a prim's path used for a node."""
from types import SimpleNamespace

import pytest

from synapse.panel import denied_change
from synapse.scene_recipes.contract import Change
from synapse.server import handler_helpers as H

MOVED = (Change("parm", "/stage/shot_cam", 'tx is "1.15", was "1"'),)
LENS = (Change("parm", "/stage/shot_cam", 'focalLength is "0.5", was "0.35"'),)
SEEN = ("Nothing was changed. The tool call to set the camera's tx parameter failed, so shot_cam remains at its original position (1, 1.5, -7).")


@pytest.mark.parametrize("text", [
    SEEN, "Nothing was changed.", "No changes were made to the scene.", "I didn't change anything in your scene.",
    "Unfortunately, nothing was changed because the call failed.", "I haven’t changed anything.", "The scene is unchanged.",
    "No changes were made, but you can move it by hand.", "The write was refused, so shot_cam remains at its original position.",
    "`shot_cam` was not moved.", "The call failed.\n\n**Nothing has changed.**", "shot_cam is unchanged.",
    "I haven't made any changes.", "I did not make any changes.", "The scene was not modified.", "Your scene has not been changed.",
    "The move failed, so nothing in the scene was changed.", "It failed, so no changes were made to your scene.", "I didn't move shot_cam.",
    "shot_cam stayed where it was.", "shot_cam's position is unchanged.", "The camera was not moved.", "The camera remains unchanged.",
    "I tried to set tx to 1.15 but the call failed. Nothing was changed.", "/stage/shot_cam was not changed.",
    "The operation failed and nothing was changed.", "I could not change anything.", "The position of shot_cam remains unchanged."])
def test_a_denial_over_a_change_gets_a_line(text):
    said = denied_change.line(text, MOVED)
    assert said.startswith("Check: ") and 'on /stage/shot_cam, tx is "1.15", was "1"' in said


@pytest.mark.parametrize("text", [
    "I nudged shot_cam left to 1.15.", "Done. Nothing else was changed.", "I moved the camera. Nothing in /obj was changed.",
    "Nothing was changed on the lights.", "No changes were made to the vase.", "If nothing was changed, check the display flag.",
    "Nothing was changed by the first call. I then set tx to 1.15.", "shot_cam's rotation is unchanged.", "The vase is unchanged.",
    "Has nothing changed? Look at the camera.", "Nothing was changed except the camera's tx.", "shot_cam is unchanged apart from tx.",
    "> Nothing was changed.\nThat was the last answer.", "old_shot_cam was not moved.", "",
    "Rotation on shot_cam was not changed.", "The position of the vase behind shot_cam is unchanged.", "I moved shot_cam to 1.15. The scene is otherwise unchanged.",
    "The rest of the scene is unchanged.", "I moved shot_cam to 1.15. No changes were saved to the file.", "Your file is untouched; save it when you're happy.",
    "I moved it. Nothing has changed since.", "Nothing was changed, but I did move shot_cam to 1.15.", "I nudged the camera left. The lights were not changed.",
    "I shifted shot_cam by 0.15. Nothing was changed on the lens.", "I've moved shot_cam. The scene was not modified in any other way.", "The camera's lens is unchanged."])
def test_a_true_or_narrower_sentence_gets_none(text):
    assert denied_change.line(text, MOVED) == ""


@pytest.mark.parametrize("text", ["I set the intensity of the key to 2. The exposure on the key is unchanged.", "The exposure of /stage/key is unchanged.",
                                  "The key's exposure is unchanged, and its intensity is 2 now.", "The key is brighter now. Its exposure was not changed."])
def test_the_other_half_of_a_light_that_stays(text):
    assert denied_change.line(text, (Change("parm", "/stage/key", 'intensity is "2", was "1"'),)) == ""


def test_a_camera_that_stayed_while_its_lens_changed():
    assert denied_change.line("shot_cam remains at its original position.", LENS) == ""
    assert denied_change.line("shot_cam was not changed.", LENS)


def test_nothing_changed_is_true_when_nothing_did():
    assert denied_change.line(SEEN, ()) == ""


def test_many_changes_are_counted():
    many = tuple(Change("added", "/stage/n%d" % i, "") for i in range(5))
    assert denied_change.line("Nothing was changed.", many).endswith("/stage/n0 is new; /stage/n1 is new; /stage/n2 is new and 2 more.")


def _turn(failed, result="{}"):
    return [{"role": "user", "content": "nudge the camera left a touch"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "houdini_set_parm", "input": {"node": "/stage/shot_cam", "parm": "tx", "value": 1.15}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": result, "is_error": failed}]},
            {"role": "assistant", "content": [{"type": "text", "text": SEEN}]}]


@pytest.mark.parametrize("failed, lines, result", [(False, 1, "{}"), (True, 0, "{}"), (False, 0, '{"unchanged": "It held this value already."}')])
def test_the_worker_says_it_and_keeps_it_with_the_reply(failed, lines, result):
    """With no write of SYNAPSE's that landed, what changed is the artist's own doing and the reply is right."""
    pytest.importorskip("PySide6")
    from synapse.panel.claude_worker import ClaudeWorker
    from synapse.panel.history_view import lines_of
    worker, shown = SimpleNamespace(_messages=_turn(failed, result)), []
    ClaudeWorker._say_it_changed(worker, SimpleNamespace(changes=MOVED), shown.append)
    assert len(shown) == lines and len(lines_of(worker._messages[-1])) == lines


# -- a prim's path where a node's belongs ---------------------------------------------------

class _Parm:
    def __init__(self, text):
        self.text = text

    def unexpandedString(self):  # noqa: N802
        if self.text is None:
            raise H.hou.OperationFailed("has an expression")
        return self.text


@pytest.fixture
def stage(monkeypatch):
    def node(name, prim):
        return SimpleNamespace(name=lambda: name, path=lambda: "/stage/" + name, parm=lambda p: _Parm(prim) if p == "primpath" and prim != "" else None)
    kids = [node("odd", None), node("karma", ""), node("shot_cam", "/cameras/$OS"), node("key", "/lights/key"), node("key_edit", "/lights/key")]
    there = {"/stage": SimpleNamespace(children=lambda: kids), "/": SimpleNamespace(children=lambda: [SimpleNamespace(name=lambda: "stage")])}
    monkeypatch.setattr(H, "hou", SimpleNamespace(node=there.get, OperationFailed=type("OperationFailed", (Exception,), {})), raising=False)


def test_the_refusal_names_the_node_behind_a_prim(stage):
    miss = "Couldn't find cameras inside /"
    assert H.with_near_node(miss, {"node": "/cameras/shot_cam"}) == (
        "/cameras/shot_cam is a prim on the stage, not a node. The node that makes it is /stage/shot_cam: use that path.")
    assert "/stage/key, /stage/key_edit" in H.with_near_node("Couldn't find a node at /lights/key", {"path": "/lights/key"})


@pytest.mark.parametrize("payload", [{"node": "/cameras/other"}, {"node": 3}, {}, None])
def test_any_other_miss_reads_as_before(stage, payload):
    assert H.with_near_node("Couldn't find cameras inside /", payload) == "Couldn't find cameras inside /. In / there are: stage."


def test_an_error_about_something_else_stays(stage):
    assert H.with_near_node("No such setting", {"node": "/cameras/shot_cam"}) == "No such setting"
