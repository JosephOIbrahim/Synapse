"""A request that was not answered is back in the prompt, and the message is true about it."""
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pxr")
from synapse.model_access import server_down_message  # noqa: E402
from synapse.panel import connections as cn  # noqa: E402
from tests.test_prompt_panel import _make_panel  # noqa: E402

SPEC = cn.ConnectionSpec("custom", "small:8b", "http://127.0.0.1:18999/v1/chat/completions")
DOWN = server_down_message(SPEC.endpoint, "custom")
LOCAL_ONLY = "Local only is on, so SYNAPSE did not contact models.example."
LINE = "write me a haiku about lighting"
BACK = "Your request is back in the prompt."


def raises(error):
    def step(*_):
        raise error
    return step


@pytest.fixture
def panel(monkeypatch):
    from synapse.panel import synapse_panel
    monkeypatch.setattr("synapse.server.session_store.save_conversation_pinned", lambda *a, **k: None)
    monkeypatch.setattr(synapse_panel, "ClaudeWorker", type("Worker", (), {}))
    p = _make_panel()
    p.said = []
    monkeypatch.setattr(p._chat, "append_system_message", p.said.append)
    p._messages[:] = []
    connection = SimpleNamespace(
        spec=SPEC, facts=cn.ConnectionFacts(SPEC), release=lambda: None, revoke=lambda: None,
        provider=SimpleNamespace(resolve_key=lambda: "not-needed"))
    p._prepare_connection = lambda: connection
    p._check_local_at_send = lambda c: c
    p._route_connection = lambda c, text: c
    p._allow_connection = lambda c: True

    def start():
        p._worker = SimpleNamespace(isRunning=lambda: False, get_terminal_messages=lambda: None,
                                    last_turn_check=None, _abort=False)
    p._start_worker = start
    yield p
    p._worker = None
    p.deleteLater()


def press_send(panel, line=LINE):
    panel._input.setPlainText(line)
    panel._pending_context = ["/obj/geo1"]
    panel._send_btn.click()


def prompt(panel):
    return panel._input.toPlainText(), panel._pending_context


def stop(panel):
    panel._worker._abort = True
    panel._on_worker_finished(panel._worker, panel._task_connection)


@pytest.mark.parametrize("step, error", [
    ("_check_local_at_send", ValueError(DOWN)),
    ("_route_connection", ValueError("small:8b can't use tools")),
    ("_prepare_connection", OSError("unexpected")),
    ("_allow_connection", RuntimeError(LOCAL_ONLY)),
    ("_start_worker", OSError("no thread")),
])
def test_a_request_refused_before_it_starts_stays(panel, step, error):
    setattr(panel, step, raises(error))
    press_send(panel)
    assert prompt(panel) == (LINE, ["/obj/geo1"])
    assert panel.said and BACK not in panel.said[-1]        # it never left
    assert not [m for m in panel._messages if m["role"] == "user"]


def test_the_question_whether_a_model_may_be_used_answered_with_no(panel):
    panel._allow_connection = lambda c: False
    press_send(panel)
    assert prompt(panel) == (LINE, ["/obj/geo1"])


@pytest.mark.parametrize("message", [
    DOWN, "The answer was cut off. " + DOWN, LOCAL_ONLY, "The model request failed.",
    "The task ended without a completion receipt."])
def test_a_request_that_dies_in_the_middle_is_back(panel, message):
    press_send(panel)
    assert prompt(panel) == ("", [])
    panel._on_error(message)
    assert prompt(panel) == (LINE, ["/obj/geo1"])
    assert message in panel.said[-1] and panel.said[-1].endswith(BACK)


def test_stop_gives_the_request_back(panel):
    press_send(panel)
    stop(panel)
    assert prompt(panel) == (LINE, ["/obj/geo1"])
    assert "Stopped this task." in panel.said[-1] and panel.said[-1].endswith(BACK)


@pytest.mark.parametrize("end", [stop, lambda p: p._on_error(DOWN)])
def test_what_was_typed_since_stays(panel, end):
    press_send(panel)
    panel._input.setPlainText("something else")
    end(panel)
    assert prompt(panel) == ("something else", [])
    assert BACK not in panel.said[-1]
    if "press Send again" in panel.said[-1]:
        assert "This request is above." in panel.said[-1]


@pytest.mark.parametrize("end", [stop, lambda p: p._on_error(DOWN)])
def test_nothing_goes_into_another_scenes_prompt(panel, monkeypatch, end):
    press_send(panel)
    panel._conversation_rebind_pending = True

    def follow():
        panel._conversation_rebind_pending = False
    monkeypatch.setattr(panel, "_rebind_conversation", follow)
    end(panel)
    assert prompt(panel) == ("", [])
    assert not [line for line in panel.said if BACK in line]


def test_a_stop_that_ends_in_a_question_leaves_the_prompt_for_the_answer(panel, monkeypatch):
    from synapse.panel import prompt_drive
    monkeypatch.setattr(prompt_drive, "hold", lambda *a: None)
    press_send(panel)
    panel._worker._held_call = {"found": []}
    stop(panel)
    assert prompt(panel)[0] == ""


def test_the_typed_words_come_back_not_the_ones_written_for_the_model(panel, monkeypatch):
    from synapse.panel import prompt_drive
    monkeypatch.setattr(prompt_drive, "take", lambda p, line: p._send("Build an HDA: " + line, to_model=True))
    press_send(panel)
    assert panel._last_request_text.startswith("Build an HDA")
    panel._on_error(DOWN)
    assert prompt(panel)[0] == LINE


def test_a_command_row_that_is_refused_can_be_sent_again(panel, monkeypatch):
    row = "Look at the camera, render settings and lights and say what is missing"
    panel._check_local_at_send = raises(ValueError(DOWN))
    panel._on_tool_picked(row)
    assert prompt(panel)[0] == row
    sent = []
    monkeypatch.setattr(panel, "_send", lambda text, to_model=False: sent.append((text, to_model)) or True)
    panel._send_btn.click()
    assert sent == [(row, True)]                # still a line for the model, as the row sends it
    panel._input.setPlainText("my own line")
    panel._send_btn.click()
    assert sent[-1] == ("my own line", False)


def test_send_with_an_empty_prompt_says_what_to_do_beside_it(panel):
    rest = panel._input.placeholderText()
    before = len(panel.said)
    for _ in range(2):
        panel._send_btn.click()
    assert panel._input.placeholderText() == "Type a request first"
    assert len(panel.said) == before and not panel._messages
    panel._input.setPlainText("a")
    panel._input.clear()
    assert panel._input.placeholderText() == rest
