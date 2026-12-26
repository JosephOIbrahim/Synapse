"""New conversation: an empty chat in the same scene, and the one before is one Restore away.

The promises, each through the real panel and the real store on disk: Restore brings back
every message; a save or a park that fails leaves the chat where it is; it waits for a
running task; the next request carries nothing of the chat before.
"""
import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_prompt_panel import Worker, farm, panel, ran  # noqa: E402,F401  (farm and panel are fixtures)
from test_render_workspace import record  # noqa: E402

from synapse.server import session_store as ss  # noqa: E402

CHAT = [{"role": "user", "content": "make a red chair"},
        {"role": "assistant", "content": [{"type": "text", "text": "Made /stage/chair."}]},
        {"role": "user", "content": "now a lamp"},
        {"role": "assistant", "content": [{"type": "text", "text": "Made /stage/lamp."}]}]
RUNNING = "Still working on the last task. Stop it first, or wait."


@pytest.fixture
def chat(panel, tmp_path):  # noqa: F811
    panel._conversation_path = str(tmp_path / "conversation.json")
    panel._messages = json.loads(json.dumps(CHAT))
    return panel


def _on_disk(folder):
    """Every non-empty conversation in *folder*, whatever its name."""
    chats = [json.loads(p.read_text(encoding="utf-8")) for p in Path(folder).glob("conversation*.json")
             if not p.name.endswith(".owner.json")]
    return [c for c in chats if c]


@pytest.mark.parametrize("line", ["/new", "/new-conversation", "new conversation", "Start a new chat", "clear the chat", "/clear",
                                  "start a brand new chat", "forget this conversation"])
def test_restore_brings_back_every_message(chat, line):
    assert chat._send(line) is True
    assert chat._messages == []
    assert "Restore last session" in chat.said[-1]
    assert chat._send("restore last session") is True
    assert chat._messages == CHAT


def test_the_menu_has_it_and_it_runs(chat):
    menu = chat._build_overflow_menu()
    next(a for a in menu.actions() if a.text() == "New conversation").trigger()
    assert chat._messages == [] and _on_disk(os.path.dirname(chat._conversation_path)) == [CHAT]


def test_the_view_is_cleared(chat):
    chat._chat.append_user_message("make a red chair")
    chat._new_conversation()
    assert "red chair" not in chat._chat.toPlainText()


def test_an_empty_conversation_leaves_the_parked_one_alone(chat):
    chat._new_conversation()
    chat._new_conversation()
    assert "Restore" not in chat.said[-1]
    chat._restore_previous_session()
    assert chat._messages == CHAT


def test_a_panel_closed_on_the_empty_chat_still_restores_and_parks_nothing_empty(chat):
    chat._new_conversation()
    ss.save_conversation([], path=chat._conversation_path)      # what closing the panel writes
    chat._restore_previous_session()
    assert chat._messages == CHAT
    assert not ss.has_previous_conversation(path=chat._conversation_path)


def test_two_new_conversations_keep_both_chats(chat):
    chat._new_conversation()
    second = [{"role": "user", "content": "a second chat"}]
    chat._messages = list(second)
    chat._new_conversation()
    kept = _on_disk(os.path.dirname(chat._conversation_path))
    assert CHAT in kept and second in kept
    chat._restore_previous_session()
    assert chat._messages == second


@pytest.mark.parametrize("broken", ["save", "park"])
def test_a_failed_save_or_park_keeps_the_chat_and_says_so(chat, monkeypatch, broken):
    if broken == "save":
        monkeypatch.setattr(ss, "save_conversation", lambda *a, **k: False)
    else:
        monkeypatch.setattr(ss, "park_current_conversation", MagicMock(side_effect=OSError("in use")))
    cleared = MagicMock()
    monkeypatch.setattr(chat._chat, "clear", cleared)
    chat._new_conversation()
    assert chat._messages == CHAT and not cleared.called
    assert chat.said[-1].startswith("Could not save the current conversation")


def test_a_park_that_is_refused_puts_the_older_parked_chat_back(tmp_path, monkeypatch):
    path, prev = str(tmp_path / "conversation.json"), str(tmp_path / "conversation.previous.json")
    old, new = [{"role": "user", "content": "older"}], [{"role": "user", "content": "newer"}]
    ss.save_conversation(old, path=path)
    assert ss.park_current_conversation(path=path) is True
    ss.save_conversation(new, path=path)
    real = os.replace

    def refuse(src, dst):
        if src == path:
            raise PermissionError(13, "in use")
        return real(src, dst)
    monkeypatch.setattr(ss.os, "replace", refuse)
    with pytest.raises(OSError):
        ss.park_current_conversation(path=path)
    assert json.loads(Path(path).read_text()) == new and json.loads(Path(prev).read_text()) == old
    assert sorted(_on_disk(tmp_path), key=str) == sorted([old, new], key=str)


def test_another_houdinis_chat_is_not_parked_as_this_one(tmp_path):
    path = str(tmp_path / "conversation.json")
    ss.save_conversation(CHAT, path=path, token="another-houdini")
    with pytest.raises(OSError):
        ss.park_current_conversation(path=path)
    assert json.loads(Path(path).read_text()) == CHAT


class _Finished(Worker):
    """The thread has ended, and its reply is still on its way to the chat."""

    def isRunning(self):
        return False


@pytest.mark.parametrize("busy", [("_worker", Worker()), ("_worker", _Finished()),
                                  ("_spatial_running", True), ("_recipe_running", True), ("_report_running", True)])
def test_it_waits_for_what_is_running(chat, busy):
    setattr(chat, *busy)
    chat._new_conversation()
    assert chat._messages == CHAT and chat.said[-1] == RUNNING
    setattr(chat, busy[0], None)


@pytest.mark.parametrize("busy", [("_spatial_running", True), ("_recipe_running", True), ("_report_running", True)])
def test_restore_waits_for_what_is_running_too(chat, busy):
    chat._new_conversation()
    setattr(chat, *busy)
    chat._restore_previous_session()
    assert chat._messages == [] and chat.said[-1] == RUNNING
    setattr(chat, busy[0], False)
    chat._restore_previous_session()
    assert chat._messages == CHAT


def _another_scene(chat, tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "conversation_path", lambda *a, **k: str(tmp_path / "other" / "conversation.json"))
    chat._rebind_conversation()


@pytest.mark.parametrize("swap", ["new", "restore", "scene", "scene while a task runs", "new, then status", "new, then a refused render, then status"])
def test_a_render_prepared_for_another_chat_asks_nothing_here(chat, farm, swap, tmp_path, monkeypatch):  # noqa: F811
    """The service answers "preparing" and is done later. A yes in this chat must not start it."""
    chat._new_conversation()                        # so there is one to restore
    chat._messages = [{"role": "user", "content": "render it"}]
    real = farm.answer

    def answer(kind, given):
        if kind == "prepare":
            farm.job = record(given["request_id"], "preparing", 2)
            return farm.job
        return real(kind, given)
    farm.answer = answer
    chat._send("render this")
    chat._send("yes")
    if swap.startswith("scene"):
        chat._worker = Worker() if "task" in swap else None
        _another_scene(chat, tmp_path, monkeypatch)
    else:
        chat._restore_previous_session() if swap == "restore" else chat._new_conversation()
    if "refused" in swap:
        farm.unsaved, preparing = True, farm.job
        chat._send("render this")
        chat._send("yes")
        assert "not prepared" in chat.said[-1]
        farm.job = preparing
    farm.job = record(farm.job["request_id"], "prepared", 3)
    if "status" in swap:
        chat._send("render status")
        chat._prompt_render._prepared()
    chat._prompt_render._look()
    chat._prompt_render._look()
    if chat._worker is not None:
        chat._worker = None
        chat._rebind_conversation()
    assert any("Type \u201cstart the render\u201d when you want it." in line for line in chat.said[-2:])
    from synapse.panel import prompt_drive
    assert prompt_drive.talk(chat).waiting is None and ran(farm) == ["prepare"]
    chat._send("start the render")                  # asked for in words, it is still there
    chat._send("yes")
    assert ran(farm) == ["prepare", "submit"]


def test_a_question_of_this_chat_takes_no_yes_after_restore(chat):
    chat._new_conversation()
    chat._send("turn off local only")
    chat._restore_previous_session()
    chat._send("yes")
    assert chat.local == []


@pytest.mark.parametrize("line", ["new thread", "make a new thread", "start a new thread", "create a thread"])
def test_a_thread_can_be_a_screws(chat, line):
    from synapse.prompts import commands
    assert getattr(commands.match(line), "id", None) != "new_conversation"
    assert commands.match("start a new chat thread").id == "new_conversation"


def test_a_question_of_the_chat_before_takes_no_yes_in_the_new_one(chat):
    chat._send("turn off local only")
    chat._new_conversation()
    chat._send("yes")
    assert chat.local == []


def test_a_held_exposure_request_of_the_chat_before_is_over(chat):
    from synapse.panel import exposure_hold
    chat._exposure_deferred = True
    assert exposure_hold.refuse_request(chat, "try again")
    chat._exposure_deferred = True
    chat._new_conversation()
    assert not exposure_hold.refuse_request(chat, "try again")


def test_that_hold_comes_back_with_its_chat(chat):
    chat._exposure_deferred = True
    chat._new_conversation()
    assert chat._exposure_deferred is False
    chat._new_conversation()                        # nothing to park, so nothing is forgotten
    chat._messages = [{"role": "user", "content": "hello"}]
    chat._restore_previous_session()
    assert chat._messages == CHAT and chat._exposure_deferred is True
    chat._restore_previous_session()                # swaps the other one back in
    assert chat._messages != CHAT and chat._exposure_deferred is False


def test_the_next_request_sends_none_of_the_earlier_messages(chat, monkeypatch):
    from synapse.panel import synapse_panel
    sent = []

    def worker(messages, system_prompt, **_):
        sent.append((list(messages), system_prompt))
        raise RuntimeError("far enough")            # no task is left running behind the test
    monkeypatch.setattr(synapse_panel, "ClaudeWorker", worker)
    for name in ("_prepare_connection", "_check_local_at_send", "_route_connection", "_allow_connection"):
        monkeypatch.setattr(chat, name, MagicMock())
    chat._last_edits = [{"node": "/stage/chair"}]
    chat._new_conversation()
    assert chat._last_edits == []
    chat._send("why is it so dark in here?")
    (messages, system), = sent
    assert messages == [{"role": "user", "content": "why is it so dark in here?"}]
    assert "red chair" not in system and "/stage/chair" not in system


# -- a question stays in its chat, a render in its scene -----------------------------

@pytest.mark.parametrize("line", ["new conversation", "clear the chat", "restore last session"])
def test_a_waiting_question_is_not_asked_again_in_the_chat_a_typed_line_opens(chat, line):
    if line.startswith("restore"):
        chat._new_conversation()
        chat._messages = [{"role": "user", "content": "b"}]
    chat._send("turn off local only")
    del chat.said[:]
    chat._send(line)
    assert not any("Turn Local only off?" in said for said in chat.said)
    chat._send("yes")
    assert chat.local == []


@pytest.fixture
def scene(monkeypatch):
    """The open scene file. Two scenes in one folder share one conversation."""
    from synapse.panel import prompt_drive
    opened = ["C:/shots/scene.hiplc"]
    monkeypatch.setattr(prompt_drive, "_hip", lambda: opened[0])
    return opened


def _slowly(farm, monkeypatch):
    """The service answers "preparing", as the real one does."""
    real = farm.answer

    def answer(kind, given):
        if kind == "prepare":
            farm.job = record(given["request_id"], "preparing", 2)
            return farm.job
        return real(kind, given)
    monkeypatch.setattr(farm, "answer", answer)


def test_a_render_asks_nothing_in_the_next_version_of_the_scene(chat, farm, scene, monkeypatch):  # noqa: F811
    from synapse.panel import prompt_drive
    _slowly(farm, monkeypatch)
    chat._send("render this")
    chat._send("yes")
    scene[0] = "C:/shots/scene_v002.hiplc"
    farm.job = record(farm.job["request_id"], "prepared", 3)
    chat._prompt_render._look()
    chat._prompt_render._look()
    assert "Scene: scene.hiplc" in chat.said[-1] and "Type \u201cstart the render\u201d" in chat.said[-1]
    assert prompt_drive.talk(chat).waiting is None
    chat._send("yes")
    assert ran(farm) == ["prepare"]


def test_render_this_never_offers_another_scenes_render(chat, farm, scene):  # noqa: F811
    chat._send("render this")
    chat._send("yes")
    assert "Start rendering?" in chat.said[-1]
    scene[0] = "C:/shots/other.hiplc"
    chat._send("render this")
    assert "Prepare a render?" in chat.said[-1]
    chat._send("no")
    chat._send("start the render")                  # asked for by name, with its scene in the plan
    assert "Scene: scene.hiplc" in chat.said[-1] and "Start rendering?" in chat.said[-1]


def test_a_scene_opened_before_the_render_is_prepared_is_not_the_one_rendered(chat, farm, scene, monkeypatch):  # noqa: F811
    real = farm.answer

    def answer(kind, given):
        if kind == "inspect":
            scene[0] = "C:/shots/other.hiplc"       # File > Open while the saved scene is checked
        return real(kind, given)
    monkeypatch.setattr(farm, "answer", answer)
    chat._send("render this")
    chat._send("yes")
    assert ran(farm) == [] and chat.said[-1].startswith("The scene file changed, so the render was not prepared.")


def test_restore_drops_the_render_check_of_the_chat_before(chat):
    chat._new_conversation()
    chat._render_check_latest = {"note": "4 frames look black."}
    chat._restore_previous_session()
    assert chat._render_check_latest is None


def test_a_new_conversation_sends_no_picture_reading_of_the_one_before(chat, monkeypatch):
    from synapse.sight import last
    from synapse.sight.contract import CHANGED, SightNote
    last.remember(SightNote(CHANGED, ("The chair got brighter.",), ""))
    assert "chair" in last.context_line()
    chat._new_conversation()
    assert last.context_line() == ""


@pytest.mark.parametrize("line,asks", [("start the render", "Start rendering?"), ("start a render of this shot", "Prepare a render?")])
def test_only_start_the_render_offers_another_scenes_render(chat, farm, scene, line, asks):  # noqa: F811
    chat._send("render this")
    chat._send("yes")
    scene[0] = "C:/shots/other.hiplc"
    chat._send(line)
    assert asks in chat.said[-1]


def test_the_next_scene_in_the_folder_drops_the_picture_reading(chat, monkeypatch):
    from synapse.sight import last
    from synapse.sight.contract import CHANGED, SightNote
    monkeypatch.setattr(ss, "conversation_path", lambda *a, **k: chat._conversation_path)
    last.remember(SightNote(CHANGED, ("The chair got brighter.",), ""))
    chat._render_check_latest = {"note": "4 frames look black."}
    chat._rebind_conversation()
    assert last.context_line() == "" and chat._render_check_latest is None and chat._messages == CHAT
