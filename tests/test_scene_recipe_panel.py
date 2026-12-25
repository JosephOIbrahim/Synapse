"""Recipes and receipts through the panel's real worker, on the stand-in scene.

The model is a script and the MCP hop is replaced by the real build handler.
"""
import json
from unittest.mock import MagicMock

import pytest

import scene_recipe_stand_in as stand_in
from synapse.panel import history_view as hv
from synapse.scene_recipes import panel_turn, surface
from test_worker_tool_policy import claude_worker_module  # noqa: F401

pytest.importorskip("pxr")

BUILD = surface.BUILD_TOOL
RIG = {"recipe": "light_rig", "recipe_values": {"subject": "/ball"}}
ANSWER = ("end_turn", [{"type": "text", "text": "I made it blue."}])


def use(*calls):
    return ("tool_use", [{"type": "tool_use", "id": "t%d" % i, "name": name, "input": args}
                         for i, (name, args) in enumerate(calls)])


class Model:
    id = "fake"
    model_identity = "fake-1"
    last_usage = None

    def __init__(self, *script):
        self.script, self.sent, self.tools = list(script), [], None

    def resolve_key(self):
        return "key"

    def stream(self, *, messages, tools, emit_token, **_kw):
        self.sent.append(messages)
        self.tools = tools
        reply = self.script.pop(0)
        for block in reply[1]:
            if block["type"] == "text":
                emit_token(block["text"])
        return reply


@pytest.fixture
def panel(claude_worker_module, monkeypatch, tmp_path):  # noqa: F811
    cw = claude_worker_module
    hou = stand_in.scene()
    graph = stand_in.install(monkeypatch, hou)
    handler = type("H", (graph.SolarisGraphMixin,), {})()
    monkeypatch.setenv("SYNAPSE_SCENE_RECIPES", "1")
    monkeypatch.setenv("SYNAPSE_RECIPES_BY_MODEL", "1")
    monkeypatch.setenv("SYNAPSE_USAGE_LEDGER", str(tmp_path / "turns.jsonl"))

    class Panel:
        ran, override = [], {}

        def dispatch(self, name, args):
            self.ran.append(name)
            if name in self.override:
                return self.override[name](args)
            if name == BUILD:
                return handler._handle_solaris_build_graph(args)
            if name == "houdini_create_node":
                return {"path": hou.node(args["parent"]).createNode(args["type"], args["name"]).path()}
            return {"status": "ok"}

        def turn(self, *script, messages=None):
            self.model = Model(*script)
            worker = cw.ClaudeWorker(messages or [{"role": "user", "content": "Light the ball."}],
                                     provider=self.model, enforce_worker_policy=False)
            self.worker = worker
            for sig in ("tool_status", "activity_changed", "token_received", "stream_done", "stream_error"):
                setattr(worker, sig, MagicMock())
            worker.run()
            assert not worker.stream_error.emit.called, worker.stream_error.emit.call_args
            self.shown = "".join(c.args[0] for c in worker.token_received.emit.call_args_list)
            self.messages = worker.get_terminal_messages()
            self.row = json.loads((tmp_path / "turns.jsonl").read_text().splitlines()[-1])
            return self

    made = Panel()
    made.build = handler._handle_solaris_build_graph
    made.ran, made.override, made.hou = [], {}, hou
    monkeypatch.setattr(cw, "try_mcp_tool_call", made.dispatch)
    return made


def offered(panel):
    tool = next(t for t in panel.model.tools if t["name"] == BUILD)
    return "recipe_values" in tool["input_schema"]["properties"]


def paired(messages):
    blocks = [b for m in messages if isinstance(m["content"], list) for b in m["content"]]
    return ([b["id"] for b in blocks if b["type"] == "tool_use"]
            == [b["tool_use_id"] for b in blocks if b["type"] == "tool_result"])


def test_a_recipe_turn_ends_at_its_receipt(panel):
    panel.turn(use((BUILD, RIG)), ANSWER)
    assert offered(panel) and len(panel.model.sent) == 1        # the model was not asked again
    assert panel.shown.startswith("### ") and "checks met" in panel.shown
    assert "blue" not in panel.shown and panel.hou.node("/stage").displayNode().path() in panel.shown
    assert panel.messages[-1]["role"] == "assistant" and paired(panel.messages)
    assert panel.row["outcome"] == "completed" and panel.row["recipe_outcome"] == "built"


def test_the_next_request_is_not_sent_the_receipt_as_the_models_words(panel):
    history = panel.turn(use((BUILD, RIG))).messages
    panel.turn(ANSWER, messages=history + [{"role": "user", "content": "Thanks."}])
    sent = json.dumps(panel.model.sent[0])
    assert hv.RECEIPT_TEXT in sent and hv.ENDED_TEXT not in sent and hv.ENDING_KEY not in sent
    bare = [{"role": "assistant", "content": [{"type": "text", "text": history[-1]["content"][0]["text"]}]}]
    assert hv.neutral_endings(bare)[0]["content"][0]["text"] == hv.RECEIPT_TEXT   # after a reload


def test_calls_after_the_recipe_do_not_run_and_the_artist_is_told(panel):
    panel.turn(use((BUILD, RIG), ("houdini_set_parm", {"node": "/stage/ball", "parm": "tx", "value": 1})))
    assert panel.ran == [BUILD] and paired(panel.messages)
    assert "1 more step that did not run: `houdini_set_parm`" in panel.shown


def test_a_refused_recipe_leaves_the_turn_to_the_model(panel):
    before = panel.hou.state()
    panel.turn(use((BUILD, {"recipe": "camera", "recipe_values": {"lens": 35}})),
               ("end_turn", [{"type": "text", "text": "Which lens?"}]))
    assert panel.shown == "Which lens?" and panel.hou.state() == before


def test_a_lost_recipe_reply_ends_the_turn_without_a_second_build(panel):
    unknown = {"isError": True, "content": [{"type": "text", "text": "{}"}],
               "structuredContent": {"outcome": "unknown_outcome"}}
    panel.override[BUILD] = lambda _args: unknown
    panel.turn(use((BUILD, RIG)), use((BUILD, RIG)))
    assert panel.ran == [BUILD] and "Not confirmed as built" in panel.shown
    assert panel.row["recipe_outcome"] == "failed"
    assert hv.neutral_endings(panel.messages)[-1]["content"][0]["text"] == hv.RECEIPT_FAILED_TEXT


def test_a_client_timeout_ends_the_turn_too(panel):
    from synapse.panel.tool_executor import MCPOutcomeUnknown

    def lost(_args):
        raise MCPOutcomeUnknown("timed out but may STILL be running inside Houdini")
    panel.override[BUILD] = lost
    panel.turn(use((BUILD, RIG)), use((BUILD, RIG)))
    assert panel.ran == [BUILD] and "lost track of the build" in panel.shown


def test_another_change_is_read_back_after_the_reply(panel):
    panel.turn(use(("houdini_create_node", {"parent": "/stage", "type": "null", "name": "extra"})), ANSWER)
    reply, receipt = panel.shown.split("### ", 1)
    assert "I made it blue." in reply
    assert "/stage/extra" in receipt and receipt.endswith(panel_turn.NOT_CHECKED)
    assert panel.row["scene_receipt"] is True


def test_a_claim_with_no_change_behind_it_reads_as_no_change(panel):
    panel.turn(use(("houdini_set_parm", {"node": "/stage/ball", "parm": "tx", "value": 1})), ANSWER)
    assert "No change found" in panel.shown and panel_turn.NOT_CHECKED in panel.shown


def test_a_scene_that_cannot_be_read_says_so(panel, monkeypatch):
    def gone():
        raise RuntimeError("busy")
    monkeypatch.setattr(panel_turn, "_read_scene", gone)
    panel.turn(use(("houdini_set_parm", {"node": "/stage/ball", "parm": "tx", "value": 1})), ANSWER)
    assert panel.shown.endswith(panel_turn.UNREAD)


@pytest.mark.parametrize("after", ["unreadable", "another scene"])
def test_no_shot_under_a_receipt_that_says_the_scene_was_not_compared(panel, monkeypatch, after):
    """The shot is read by itself a moment later, so it can work where the receipt didn't."""
    from synapse.sight import live, shot
    monkeypatch.setattr(live, "read", lambda paths, scene="", *more: shot.Shot(things=(shot.Thing("/ball", 1, shot.BOUND),)))
    whole, reads = panel_turn._read_scene, []

    def read():
        reads.append(1)
        if len(reads) == 2 and after == "unreadable":
            raise RuntimeError("busy")
        return whole()
    monkeypatch.setattr(panel_turn, "_read_scene", read)
    if after == "another scene":
        monkeypatch.setattr(panel_turn.reader, "another_scene", lambda before, now: True)
    panel.turn(use(("houdini_create_node", {"parent": "/stage", "type": "null", "name": "extra"})), ANSWER)
    assert panel.shown.endswith(panel_turn.UNREAD if after == "unreadable" else panel_turn.OTHER_SCENE)
    assert "In the scene when this finished" not in panel.shown and "shot_facts" not in panel.row


def test_an_earlier_step_is_named_as_unchecked_on_a_recipe_receipt(panel):
    panel.turn(use(("houdini_create_node", {"parent": "/stage", "type": "null", "name": "extra"}),
                   (BUILD, RIG)))
    assert panel.shown.endswith(panel_turn.EARLIER)
    assert "The shot was not read" not in panel.shown       # the build's own receipt is what counts


@pytest.mark.parametrize("ends", ["reply", "build"])
def test_what_the_shot_holds_stands_before_what_was_not_checked(panel, monkeypatch, ends):
    from synapse.panel.capability_view import history_for_view
    from synapse.panel.history_view import neutral_endings
    from synapse.sight import live, shot
    monkeypatch.setattr(live, "read", lambda paths, scene="", *more: shot.Shot(things=(shot.Thing("/ball", 1, shot.BOUND),)))
    made = ("houdini_create_node", {"parent": "/stage", "type": "null", "name": "extra"})
    if ends == "reply":
        panel.turn(use(made), ANSWER)
    else:
        panel.turn(use(made, (BUILD, RIG)))
    last = panel_turn.NOT_CHECKED if ends == "reply" else panel_turn.EARLIER
    assert panel.shown.count("### In the scene when this finished") == 1 and panel.shown.endswith(last)
    assert panel.row["shot_facts"] is True
    # A reopened chat shows the same, and no model is sent it.
    assert str(history_for_view(panel.messages)).count("In the scene when this finished") == 1
    assert "In the scene when this finished" not in str(neutral_endings(panel.messages))


def test_a_question_gets_no_receipt(panel):
    panel.turn(use(("synapse_inspect_node", {"node": "/stage/ball"})),
               ("end_turn", [{"type": "text", "text": "It is a sphere."}]))
    assert panel.shown == "It is a sphere."


@pytest.mark.parametrize("value", ["0", "off"])
def test_nothing_changes_when_the_switch_is_off(panel, monkeypatch, value):
    monkeypatch.setenv("SYNAPSE_SCENE_RECIPES", value)
    monkeypatch.setattr(panel_turn, "_read_scene", lambda: pytest.fail("the scene was read"))
    panel.turn(use(("houdini_create_node", {"parent": "/stage", "type": "null", "name": "extra"})),
               ("end_turn", [{"type": "text", "text": "Added a null."}]))
    assert not offered(panel) and panel.shown.startswith("Added a null.") and "### " not in panel.shown
    assert "scene_receipt" not in panel.row


def test_a_stop_during_a_recipe_build_gets_no_receipt(panel):
    def build_then_stop(args):
        made = panel.build(args)
        panel.worker.abort()
        return made
    panel.override[BUILD] = build_then_stop
    panel.turn(use((BUILD, RIG), ("houdini_set_parm", {"node": "/stage/ball", "parm": "tx", "value": 1})))
    assert "### " not in panel.shown and panel.row["outcome"] == "stopped"
    assert panel.ran == [BUILD] and paired(panel.messages)
    assert "recipe_outcome" not in panel.row


def test_a_stop_during_the_closing_read_gets_no_receipt(panel, monkeypatch):
    read, reads = panel_turn._read_scene, []

    def read_then_stop():
        reads.append(1)
        if len(reads) == 2:
            panel.worker.abort()
        return read()
    monkeypatch.setattr(panel_turn, "_read_scene", read_then_stop)
    panel.turn(use(("houdini_create_node", {"parent": "/stage", "type": "null", "name": "extra"})), ANSWER)
    assert len(reads) == 2 and "### " not in panel.shown and "scene_receipt" not in panel.row


def test_the_closing_receipt_is_kept_but_never_sent_as_the_models_words(panel):
    from synapse.server.session_store import _stored_form
    made = panel.turn(use(("houdini_create_node", {"parent": "/stage", "type": "null", "name": "extra"})), ANSWER)
    history = made.messages
    assert "/stage/extra" in history[-1]["content"][-1]["text"] and paired(history)
    bare = hv.neutral_endings(history)
    assert bare[-1]["content"] == [{"type": "text", "text": "I made it blue."}]
    for kept in (history, json.loads(json.dumps(_stored_form(history)))):    # and after a reload
        panel.turn(ANSWER, messages=kept + [{"role": "user", "content": "Thanks."}])
        sent = json.dumps(panel.model.sent[0])
        assert "Changes this turn" not in sent and panel_turn.NOT_CHECKED not in sent


def test_a_receipt_behind_a_question_still_reads_as_a_question(panel):
    from synapse.panel import prompt_drive
    asked = ("end_turn", [{"type": "text", "text": "Which color?"}])
    made = panel.turn(use(("houdini_create_node", {"parent": "/stage", "type": "null", "name": "extra"})), asked)
    host = MagicMock()
    host._messages = made.messages
    assert prompt_drive._model_asked(host)


@pytest.mark.parametrize("head, sent", [
    ("Not built. Reason: `boom`", hv.NOT_BUILT_TEXT), ("Not built. No camera is on the stage.", hv.NOT_BUILT_TEXT),
    ("Not confirmed as built. Reason: `boom`", hv.RECEIPT_FAILED_TEXT)])
def test_a_failed_builds_receipt_is_still_known_after_a_reload(head, sent):
    bare = [{"role": "assistant", "content": "### Camera\n%s" % head}]
    assert hv.neutral_endings(bare)[0]["content"] == sent


def test_a_refused_setup_is_not_sent_to_the_model_as_built():
    kept = [{"role": "assistant", "content": [hv.receipt_block("### Camera\nNot built. No camera.", "refused")]}]
    assert hv.neutral_endings(kept)[0]["content"] == [{"type": "text", "text": hv.NOT_BUILT_TEXT}]


def test_a_build_the_bridge_rejects_after_writing_ends_the_turn(panel, monkeypatch):
    """Undo off: the handler built, then the bridge's undo evidence failed the call."""
    from synapse.core.protocol import SynapseResponse
    from synapse.mcp import tools as mcp_tools
    from synapse.panel import bridge_adapter
    from synapse.panel.tool_executor import _MCPLocalClient
    from shared.bridge import IntegrityBlock
    from shared.types import ExecutionResult

    class Bridge:
        def execute(self, op):
            op.fn(*op.args, **op.kwargs)
            return ExecutionResult.fail(error="undo group not confirmed",
                                        error_type="integrity").with_integrity(IntegrityBlock())

    class Handler:
        def handle(self, command):
            return SynapseResponse(id=command.id, success=True, data=panel.build(command.payload))

    monkeypatch.setattr(bridge_adapter, "get_bridge", lambda: Bridge())
    monkeypatch.setattr(bridge_adapter, "_capture_history_baseline", lambda _h: None)
    client = _MCPLocalClient.__new__(_MCPLocalClient)
    client._call_once = lambda name, args: {"result": mcp_tools.dispatch_tool(Handler(), name, args)}
    panel.override[BUILD] = lambda args: client.call_tool(BUILD, args)
    panel.turn(use((BUILD, RIG)), use((BUILD, RIG)))
    assert panel.ran == [BUILD] and paired(panel.messages)
    assert "Built," in panel.shown and "undo group not confirmed" in panel.shown
    assert panel.row["recipe_outcome"] == "built"
