"""When a step fails: the artist learns what happened and whether the scene changed,
and the model gets enough to fix its call in one retry (5.109 pass 4)."""
from __future__ import annotations

import socket
from types import SimpleNamespace

import pytest

from synapse.core.errors import NodeNotFoundError
from synapse.panel import turn_check
from synapse.panel.error_translator import translate_tool_error
from synapse.panel.worker_policy import denial_tool_result
from synapse.server import handler_helpers as H

NEXT = " Next: Read the error; it names what failed."


@pytest.mark.parametrize("raw, shown", [
    ("failed: Couldn't find a node at '/obj/box'" + NEXT, "Couldn't find a node at '/obj/box'"),
    ("failed: Hit a snag processing that request: Invalid input." + NEXT, "Invalid input."),
    ("failed: Missing required parameter.\nHINT: Common names are 'parm'" + NEXT, "Missing required parameter."),
    ("unknown tool (not in registry): denied by fail-closed policy",
     "There is no tool by that name, so nothing ran."),
    ("gate 'critical' is outside what the panel worker may do -- run it yourself in the native Houdini UI",
     "The panel isn't allowed to do that, so nothing ran. Do it yourself in Houdini."),
])
def test_the_artists_line_is_the_reason_alone(raw, shown):
    assert translate_tool_error("houdini_set_parm", raw) == shown


def test_a_call_that_may_have_run_says_so_first():
    raw = "Tool 'houdini_set_parm' timed out client-side but may STILL be running inside Houdini"
    assert translate_tool_error("houdini_set_parm", raw).startswith("It may have run: check the scene")


def test_a_list_of_children_is_not_offered_as_one_name():
    text = str(NodeNotFoundError("/obj/geo", suggestion="Children at that path: geo1, geo2"))
    assert text == "Couldn't find a node at '/obj/geo'. Children at that path: geo1, geo2"


def _network(monkeypatch, *names):
    parent = SimpleNamespace(children=lambda: [SimpleNamespace(name=lambda n=n: n) for n in names])
    monkeypatch.setattr(H, "hou", SimpleNamespace(node=lambda p: parent if p == "/obj/geo1" else None),
                        raising=False)


def test_a_wrong_node_path_names_the_close_ones(monkeypatch):
    _network(monkeypatch, "box1", "merge1")
    assert H.with_near_node("Couldn't find a node at '/obj/geo1/box'") == (
        "Couldn't find a node at '/obj/geo1/box'. Close names there: /obj/geo1/box1.")
    assert H.with_near_node("Couldn't find a node at /obj/geo1/zzz -- check") == (
        "Couldn't find a node at /obj/geo1/zzz -- check. In /obj/geo1 there are: box1, merge1.")
    assert H.with_near_node("Couldn't find zzz inside /obj/geo1").endswith("In /obj/geo1 there are: box1, merge1.")
    assert H.with_near_node("Couldn't find a node at '/obj/no/box'") == "Couldn't find a node at '/obj/no/box'"


def test_a_permission_error_names_the_node():
    said = H.snag_detail(RuntimeError("Failed to modify node or parameter because of a permission error."),
                         "set_parm", {"node": "/stage/asset/inner"})
    assert said.startswith("/stage/asset/inner is locked or protected")


def _node(path, parent, most):
    return SimpleNamespace(path=lambda: path, parent=lambda: SimpleNamespace(path=lambda: parent),
                           type=lambda: SimpleNamespace(maxNumInputs=lambda: most))


@pytest.mark.parametrize("target, cause", [
    (_node("/obj/geo1/sphere1", "/obj/geo1", 0), "/obj/geo1/sphere1 takes no inputs."),
    (_node("/stage/cam", "/stage", 1), "They are in different networks (/obj/geo1 and /stage)"),
])
def test_a_refused_wire_says_which_and_why(target, cause):
    from synapse.server.handlers_node import _wire_refused
    text = _wire_refused(_node("/obj/geo1/box1", "/obj/geo1", 0), target, 0)
    assert cause in text and "Nothing was wired." in text and "/obj/geo1/box1 into input 0" in text


def test_a_tool_that_does_not_exist_is_not_a_privilege_question():
    text = denial_tool_result("t", "houdini_nope", "unknown tool (not in registry): denied")["content"]
    assert "no tool by that name" in text and "lower-privilege" not in text


def test_the_failed_step_line_drops_the_wrapping():
    assert turn_check._why("failed: Hit a snag processing that request: Node is locked." + NEXT) == "Node is locked."


@pytest.mark.parametrize("status, words", [
    (401, "did not accept the key"), (403, "not allowed to use this model"), (429, "Wait a minute")])
def test_a_refusal_from_the_model_service_says_what_to_do(status, words):
    from synapse.panel.providers.nemotron_provider import _status_message
    assert words in _status_message(status)


def test_a_model_without_tools_is_named_from_the_refusal():
    from synapse.panel.providers.nemotron_provider import _context_overflow
    body = b'{"error": {"message": "registry.ollama.ai/library/gemma does not support tools"}}'
    response = SimpleNamespace(status=400, read=lambda n: body)
    assert _context_overflow(response) is None
    assert response.synapse_no_tools is True


@pytest.mark.parametrize("status, body, about_tools", [
    (400, '{"error": "small:2b does not support tools"}', True),
    (500, '{"error": {"code": 500, "message": "tools param requires --jinja flag"}}', True),
    (400, '{"error": {"message": "\\"auto\\" tool choice requires --enable-auto-tool-choice and --tool-call-parser to be set"}}', True),
    (404, '{"error": {"message": "No endpoints found that support tool use."}}', True),
    (400, '{"error": {"message": "This model doesn\'t support function calling"}}', True),
    (400, '{"error": {"message": "Invalid schema for function build: tools[3] is not valid"}}', False),
    (400, '{"error": {"message": "This model does not support tool_choice=required"}}', False),
    (400, '{"error": {"message": "Function tools with images are not supported"}}', False),
    (500, '{"error": {"message": "out of memory"}}', False),
    (500, 'not json', False),
])
def test_a_refusal_is_about_tools_only_when_the_service_says_so(status, body, about_tools):
    from synapse.panel.providers.nemotron_provider import _context_overflow
    response = SimpleNamespace(status=status, read=lambda n: body.encode())
    assert _context_overflow(response) is None
    assert getattr(response, "synapse_no_tools", False) is about_tools


def _scene_line(*calls):
    ClaudeWorker = pytest.importorskip("synapse.panel.claude_worker", exc_type=ImportError).ClaudeWorker
    messages = [{"role": "user", "content": "Set sizex of /obj/geo1/box1 to 2"}]
    for index, (name, is_error, content) in enumerate(calls):
        messages += [
            {"role": "assistant", "content": [{"type": "tool_use", "id": "c%d" % index, "name": name,
                                               "input": {"node": "/obj/geo1/box1"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c%d" % index,
                                          "content": content, "is_error": is_error}]}]
    return ClaudeWorker._scene_after_stop(SimpleNamespace(_messages=messages))


def test_after_an_error_the_artist_is_told_whether_the_scene_changed():
    nothing = "This request changed nothing in the scene."
    assert _scene_line() == nothing
    assert _scene_line(("synapse_inspect_node", False, "{}")) == nothing
    assert _scene_line(("houdini_set_parm", True, "Couldn't find a node at /obj/x")) == nothing
    assert "had already changed the scene" in _scene_line(("houdini_set_parm", False, "{}"))
    assert "may have changed the scene" in _scene_line(
        ("houdini_set_parm", True, '{"outcome": "unknown_outcome", "error": "lost"}'))


@pytest.mark.parametrize("reply, shown", [
    ([], 1), ([{"role": "assistant", "content": [{"type": "text", "text": "Which box?"}]}], 0)])
def test_an_empty_reply_is_not_silence(reply, shown):
    ClaudeWorker = pytest.importorskip("synapse.panel.claude_worker", exc_type=ImportError).ClaudeWorker
    said = []
    worker = SimpleNamespace(_messages=[{"role": "user", "content": "add a box"}] + reply, _wrote_from=1,
                             token_received=SimpleNamespace(emit=said.append),
                             _scene_after_stop=lambda: "This request changed nothing in the scene.")
    ClaudeWorker._say_if_silent(worker)
    assert said == ["The model sent an empty reply. This request changed nothing in the scene."][:shown]


def test_a_server_that_never_answers_is_said_to_be_slow(tmp_path, monkeypatch):
    from synapse import model_access as access
    from synapse.panel.providers import nemotron_provider as nemo
    monkeypatch.setattr(access, "require_access", lambda *a, **k: "project")
    monkeypatch.setattr(nemo, "_HTTP_TIMEOUT", 0.3)
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        monkeypatch.setenv("NVIDIA_BASE_URL", "http://127.0.0.1:%d/v1" % server.getsockname()[1])
        with pytest.raises(access.ModelRequestFailed, match="did not answer in time"):
            nemo.NemotronProvider(model="m", max_tokens=8).stream(
                messages=[{"role": "user", "content": "hi"}], tools=[], system="", api_key="not-needed",
                emit_token=lambda t: None, should_abort=lambda: False)


def _said_after(name, is_error, content, given=None):
    ClaudeWorker = pytest.importorskip("synapse.panel.claude_worker", exc_type=ImportError).ClaudeWorker
    messages = [{"role": "user", "content": "do it"},
                {"role": "assistant", "content": [{"type": "tool_use", "id": "c", "name": name,
                                                   "input": given or {}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c",
                                              "content": content, "is_error": is_error}]}]
    return ClaudeWorker._scene_after_stop(SimpleNamespace(_messages=messages))


@pytest.mark.parametrize("name, is_error, content, given", [
    ("houdini_execute_python", True,
     denial_tool_result("c", "houdini_execute_python", "not allowed")["content"], None),
    ("synapse_solaris_build_graph", True,
     "Not run: the call was cut off -- its arguments were not valid JSON. Nothing ran in Houdini.", None),
    ("synapse_call_tool", True, "failed: Couldn't find a node at /obj/x", {"name": "houdini_get_parm"}),
    ("synapse_call_tool", True, "args must be an object. Nothing was run.",
     {"name": "houdini_set_parm", "args": "{"}),
    ("synapse_propose_graph", False, "{}", None),
    ("synapse_memory_write", False, "{}", None),
])
def test_a_call_that_never_touched_the_scene_is_not_called_a_change(name, is_error, content, given):
    assert _said_after(name, is_error, content, given) == "This request changed nothing in the scene."


def test_a_call_with_no_result_may_have_changed_the_scene():
    assert "may have changed" in _said_after(
        "houdini_set_parm", True,
        "Execution outcome unknown: no tool result was received. Inspect the scene before retrying.")


def test_a_refused_wire_is_a_plain_failure_not_an_unknown_outcome():
    from synapse.core.created_nodes import failure_text
    from synapse.server import handlers
    exc = RuntimeError("Invalid input.")
    exc.synapse_cause = "Couldn't wire /obj/a into input 0 of /obj/b. Nothing was wired."
    assert failure_text(exc).startswith("Couldn't wire /obj/a")
    assert not handlers._uncertain_batch_error("connect_nodes", exc)


def test_a_hyphen_in_a_node_name_is_part_of_the_name(monkeypatch):
    _network(monkeypatch, "my-box1")
    assert H.with_near_node("Couldn't find a node at '/obj/geo1/my-box'").endswith(
        "Close names there: /obj/geo1/my-box1.")
