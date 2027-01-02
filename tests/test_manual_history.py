"""Only the artist, by hand or with a typed "undo that", acts on Houdini's shared Undo and Redo stacks."""

import ast
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from synapse.panel import turn_revert


ROOT = Path(__file__).resolve().parents[1]


def test_no_native_history_steps_in_artist_runtime():
    """Review each direct native call, including failure paths, before restoring one."""
    calls = []
    for folder in ("python/synapse", "shared"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            source = path.read_text(encoding="utf-8-sig")
            if "performUndo" not in source and "performRedo" not in source:
                continue
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    if node.func.attr in {"performUndo", "performRedo"}:
                        calls.append((path.relative_to(ROOT).as_posix(), node.func.attr))
    # The closed headless fixture's driver tracks a run id, exact state and foreign epoch.
    # core/undo_record.py takes back the artist's last request when they type "undo that": only
    # steps with that request's own mark, on top and unbroken (tests/test_undo_request.py).
    # Its second call is "undo everything", which the artist typed and then confirmed: it compares the
    # list with the one that was shown before every step (tests/test_undo_all.py).
    # touched/back.py takes back its own step, the newest one, when the scene didn't become what the list said
    # (tests/touched/test_take_all.py).
    # No handler, tool or recovery helper.
    assert calls == [("python/synapse/core/undo_record.py", "performUndo"),
                     ("python/synapse/core/undo_record.py", "performUndo"),
                     ("python/synapse/recipes/transaction.py", "performUndo"),
                     ("python/synapse/touched/back.py", "performUndo")]


def test_only_the_typed_order_takes_a_request_back():
    """Decisions have a take_back of their own, so only undo_record's counts, by any name it is imported under.
    The second one is typed too: "no, the other one" takes back a change of values (tests/test_other_one.py)."""
    users = []
    for path in sorted((ROOT / "python/synapse").rglob("*.py")):
        text = path.read_text(encoding="utf-8-sig")
        names = {"undo_record", *re.findall(r"undo_record as (\w+)", text)}
        if re.search(r"\b(?:%s)\.take_back\(" % "|".join(names), text) or re.search(r"undo_record import [^\n]*\btake_back", text):
            users.append(path.relative_to(ROOT).as_posix())
    assert users == ["python/synapse/panel/other_one.py", "python/synapse/panel/undo_request.py"]


@pytest.mark.parametrize("added", [
    ("SYNAPSE: build",),
    ("SYNAPSE: build", "SYNAPSE: build"),
    ("synapse_execute", "SYNAPSE: layout"),
])
def test_recognizable_labels_never_grant_revert(added):
    before = ("Artist edit",)
    after = added + before
    history = Mock()
    history.areEnabled.return_value = True
    history.undoLabels.return_value = after
    for _ in range(2):
        ok, text = turn_revert.revert_turn(history, before, after)
        assert ok is False
        assert "Houdini" in text and "next" in text and "later" in text
    history.performUndo.assert_not_called()
    history.performRedo.assert_not_called()
    assert turn_revert.turn_entries(before, after) == added
    assert not turn_revert.turn_gone(before, after, ("Later artist edit",) + after)
    assert turn_revert.turn_gone(before, after, before)


@pytest.mark.parametrize("name,arguments", [
    ("houdini_undo", {}),
    ("houdini_redo", {}),
    ("synapse_batch", {"commands": [
        {"type": "get_scene", "payload": {}},
        {"type": "batch_commands", "payload": {"commands": [{"type": "undo"}]}},
    ]}),
])
def test_mcp_rejects_before_handler_even_if_server_is_older(name, arguments, monkeypatch):
    from synapse.mcp import tools
    from synapse.panel import bridge_adapter
    endpoint = Mock(return_value=SimpleNamespace(success=True, data={"status": "ok"}))
    monkeypatch.setattr(bridge_adapter, "execute_through_bridge", endpoint)
    handler = SimpleNamespace(handle=endpoint)
    reply = tools.dispatch_tool(handler, name, arguments)
    endpoint.assert_not_called()
    assert reply["isError"] is True
    outcome = reply["structuredContent"]["outcome"]
    assert outcome["outcome"] == "refused" and outcome["dispatched"] == "no"
    assert outcome["code"] == "policy.safety_guard"
    assert "Houdini" in reply["content"][0]["text"]


@pytest.mark.parametrize("prompt", [
    "What is my camera path? Undo the last change.",
    "Explain the scene and undo that edit.", "Where is the camera, now /redo",
    "Undo", "please undo that", "Revert the last edit", "redo it", "/undo",
    "Use houdini_undo", "Can you roll that back?", "Take it back",
    "Ctrl+Z", "put it back the way it was", "Ｕｎｄｏ that",
])
def test_history_requests_stop_locally(prompt):
    from synapse.core.manual_history import requests_history
    assert requests_history(prompt)


@pytest.mark.parametrize("prompt", [
    "Create a sphere", "Set the color to red", "Inspect /obj/undocked",
    "What is next in Undo now?", "How do I undo a change?", "What is in Houdini's Undo history?",
    "Create a reversible edit", "What does the undo button do?",
])
def test_unrelated_work_and_read_questions_are_distinct(prompt):
    from synapse.core.manual_history import requests_history
    assert not requests_history(prompt)


@pytest.mark.parametrize("prompt, offers_repeat", [
    ("Redo that", True), ("please redo it.", True), ("can you redo the last step?", True),
    ("undo that", False), ("redo it with a bigger radius", False), ("/redo", False),
])
def test_redo_that_still_stops_and_says_how_to_ask_for_a_repeat(prompt, offers_repeat):
    from synapse.core import manual_history as history
    assert history.requests_history(prompt)
    message = history.stop_message(prompt)
    assert message.startswith(history.TYPED_STOP)
    assert (history.REDO_MEANT_REPEAT in message) is offers_repeat
