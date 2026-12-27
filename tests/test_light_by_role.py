"""synapse_light_by_role: the parts that need no Houdini.

Light by role (2026-12-05): one typed line builds the lights, boxes them
by role and stores the rule (never in the scene: it can name a client); a new conversation asking
"Why do the set lights skip the teapot?" gets the sentence back. The build on a
real stage is tests/test_light_by_role_hython.py. Here: the caller's fields,
how the subject is found, the generated links code, the wiring, and the
recall half against the real memory store.
"""
import sys

import pytest

from synapse.core.errors import SynapseUserError
from synapse.prompts import light_rule
from synapse.mcp._tool_registry import TOOL_JSON
from synapse.memory import store
from synapse.panel import worker_policy as wp
from synapse.server import handlers_light_role as lr
from synapse.session import tracker

RULE = "Light TEAPOT by role. Set lights skip the teapot, hero lights light only the teapot."


def test_only_the_declared_fields_pass():
    ok = lr.validate({"subject": "TEAPOT", "rule": RULE})
    assert ok == {"subject": "TEAPOT", "rule": RULE, "parent": "/stage", "node": None}
    for bad in ({"subject": "TEAPOT", "rule": RULE, "code": "x"},
                {"subject": "", "rule": RULE},
                {"subject": "TEA POT", "rule": RULE},
                {"subject": "/TEAPOT/../x", "rule": RULE},
                {"subject": "TEAPOT", "rule": "x" * (lr.MAX_RULE + 1)},
                {"subject": "TEAPOT", "rule": "two\nlines"},
                {"subject": "TEAPOT"}):
        with pytest.raises(SynapseUserError):
            lr.validate(bad)


PRIMS = ["/World", "/World/Canvas", "/World/Canvas/cloth", "/TEAPOT", "/TEAPOT/Geom",
         "/TEAPOT/Geom/HULL", "/lights", "/lights/hero", "/lights/hero/TEAPOT"]


def test_the_subject_is_found_by_name_or_path():
    assert lr.resolve_subject("TEAPOT", PRIMS) == "/TEAPOT"
    assert lr.resolve_subject("teapot", PRIMS) == "/TEAPOT"
    assert lr.resolve_subject("hull", PRIMS) == "/TEAPOT/Geom/HULL"
    assert lr.resolve_subject("/TEAPOT/Geom", PRIMS) == "/TEAPOT/Geom"


@pytest.mark.parametrize("subject", ["kettle", "/KETTLE", "lights"])
def test_a_subject_that_is_not_on_the_stage_builds_nothing(subject):
    with pytest.raises(SynapseUserError):
        lr.resolve_subject(subject, PRIMS)


def test_two_prims_with_the_name_are_refused_not_guessed():
    with pytest.raises(SynapseUserError, match="More than one"):
        lr.resolve_subject("body", ["/a/body", "/b/body"])


def test_the_links_code_is_plain_and_compiles():
    code = lr.links_code("/TEAPOT")
    compile(code, "light_links", "exec")
    # Houdini expands a code parameter before Python runs it.
    assert not any(c in code for c in "\\$`")
    assert "CreateIncludeRootAttr(False)" in code
    from synapse.core.parm_code import parm_code_args
    assert parm_code_args(code)["subject"] == "/TEAPOT"
    with pytest.raises(SynapseUserError):
        lr.links_code("/TEAPOT'); import os; ('")


def test_the_artists_sentence_is_not_written_in_the_scene(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    monkeypatch.setitem(sys.modules, "pxr", SimpleNamespace(UsdGeom=MagicMock()))
    monkeypatch.setattr(lr, "check_links", lambda *a: [])
    native, net, start = MagicMock(), MagicMock(), MagicMock()
    made = MagicMock()
    made.position.return_value = start.position.return_value = (0, 0)
    made.errors.return_value = ()
    made.parentNetworkBox.return_value = start.parentNetworkBox.return_value = None
    start.inputs.return_value = ()
    start.parent.return_value = net
    start.stage.return_value.Traverse.return_value = [SimpleNamespace(GetPath=lambda: "/TEAPOT")]
    net.networkBoxes.return_value, net.node.return_value = (), None
    net.childTypeCategory.return_value = native.lopNodeTypeCategory.return_value
    net.displayNode.return_value, net.createNode.return_value = start, made
    native.node.return_value = net
    result = lr.build(native, {"subject": "TEAPOT", "rule": RULE + " For acme_launch.", "parent": "/stage", "node": None})
    note = net.createStickyNote.return_value.setText
    note.assert_called_once_with("Set lights skip TEAPOT; hero lights light only TEAPOT")
    written = str(net.mock_calls) + str(made.mock_calls) + str(native.mock_calls) + str(result)
    assert "acme_launch" not in written and result["status"] == "built"


def test_every_light_name_carries_its_role():
    for name, path in lr.SET_LIGHTS:
        assert name.startswith("set_") and path.startswith("/lights/set/")
    for name, path in lr.HERO_LIGHTS:
        assert name.startswith("hero_") and path.startswith("/lights/hero/")
    assert [b[0] for b in lr.BOXES] == [
        "SCENE", "SET_LIGHTS", "HERO_LIGHTS", "FILL_AND_LINKS", "RENDER"]


def test_the_tool_is_wired_where_the_worker_can_reach_it(monkeypatch):
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_ALLOWLIST", raising=False)
    tool = TOOL_JSON["synapse_light_by_role"]
    assert tool["inputSchema"]["required"] == ["subject", "rule"]
    assert "word for word" in tool["inputSchema"]["properties"]["rule"]["description"]
    assert wp.is_tool_allowed_for_worker("synapse_light_by_role")[0]
    assert "synapse_light_by_role" in wp.COMPACT_WORKER_TOOLS
    from synapse.panel.bridge_adapter import _TOOL_TO_OPERATION
    assert _TOOL_TO_OPERATION["synapse_light_by_role"] == "build_from_manifest"
    from synapse.server.rbac import _ARTIST_COMMANDS
    assert "light_by_role" in _ARTIST_COMMANDS
    from synapse.core.timeouts import SLOW_COMMANDS
    assert SLOW_COMMANDS["light_by_role"] == 30.0


@pytest.fixture
def bridge(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "HOU_AVAILABLE", False)
    monkeypatch.setattr(tracker, "HOU_AVAILABLE", False)
    monkeypatch.setenv("SYNAPSE_MEMORY_BACKEND", "jsonl")
    # Without this the store reads, or creates, ~/.synapse/encryption.key.
    from cryptography.fernet import Fernet
    monkeypatch.setenv("SYNAPSE_ENCRYPTION_KEY", Fernet.generate_key().decode())
    obj = tracker.SynapseBridge.__new__(tracker.SynapseBridge)
    obj._synapse = store.SynapseMemory(str(tmp_path))
    obj._markdown_sync = None
    obj._context_cache = None
    # Stored by the handler itself, after a build that read back.
    from synapse.server import main_thread
    monkeypatch.setattr(lr, "HOU_AVAILABLE", True)
    monkeypatch.setattr(main_thread, "run_on_main",
                        lambda fn, **kw: {"status": "built", "subject": "/TEAPOT"})

    class Handler(lr.LightRoleHandlerMixin):
        _handle_memory_decide = staticmethod(obj.handle_memory_decide)
        _memory_on_main = staticmethod(lambda ask: ask(obj))

    obj.light = Handler()._handle_light_by_role
    result = Handler()._handle_light_by_role({"subject": "TEAPOT", "rule": RULE})
    assert result["status"] == "built" and result["decision"]["recorded"] is True
    obj.stored_id = result["decision"]["id"]
    yield obj
    obj._synapse.save()


@pytest.mark.parametrize("query", [
    "Why do the set lights skip the teapot?",
    "set lights skip the teapot",
    "Why do the hero lights only light TEAPOT?",
])
def test_the_rule_comes_back_on_the_first_try(bridge, query):
    result = bridge.handle_memory_recall({"query": query, "scope": "scene"})
    assert result["found"] is True, result
    assert result["matches"][0]["id"] == bridge.stored_id
    assert RULE in str(result["matches"][0])


@pytest.mark.parametrize("query", [
    "Why is the fog light orange?",
    "Why do the set lights skip the floor?",
])
def test_a_rule_nobody_stored_is_still_a_miss(bridge, query):
    result = bridge.handle_memory_recall({"query": query, "scope": "scene"})
    assert result["found"] is False and result["matches"] == []


def test_a_rule_that_could_not_be_stored_does_not_fail_a_rig_that_built(monkeypatch):
    # The rig is in the scene. A failed store is reported in the result, not
    # as a failed tool call.
    from synapse.core.errors import SynapseServiceError
    from synapse.server import main_thread
    built = {"status": "built", "subject": "/TEAPOT"}
    monkeypatch.setattr(lr, "HOU_AVAILABLE", True)
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, **kw: dict(built))

    class Handler(lr.LightRoleHandlerMixin):
        _memory_on_main = staticmethod(lambda ask: {"decisions": []})

        def _handle_memory_decide(self, payload):
            raise SynapseServiceError("the store is not reachable")

    result = Handler()._handle_light_by_role({"subject": "TEAPOT", "rule": RULE})
    assert result["status"] == "built"
    assert result["decision"]["recorded"] is False
    assert "the rule was not stored" in result["decision"]["error"]


def test_an_empty_node_reads_as_not_given():
    assert lr.validate({"subject": "TEAPOT", "rule": RULE, "node": ""})["node"] is None


# -- a request is not a decision -----------------------------------------------------------

STATED = [
    "Set lights skip the teapot, hero lights light only the teapot.",
    "the set lights should skip the teapot, and the teapot gets lights of its own",
    "the backdrop lights must not touch the car",
    "make the hero lights only hit the vase",
    "The wash is for the set only.",
    "don't let the key spill on the wall",
    "everything gets the dome except the mirror",
]
NOT_STATED = [
    "Add a rim light",
    "Add a rim light only",
    "Add one light, just that one",
    "Add a rim light behind the cube. Only that light, nothing else.",
    "Light the teapot by role",
    "just light the car",
    "three point on the chair",
    "do the set lights skip the teapot?",
    "why do the hero lights only light the vase?",
    "I don't like the lighting",
    "skip the fill for now, just do the key",
    "only the key light needs to be softer",
    "switch off everything except the key so I can check it",
    "", None,
]


@pytest.mark.parametrize("line", STATED)
def test_a_stated_rule_is_read_as_one(line):
    assert light_rule.stated(line)


@pytest.mark.parametrize("line", NOT_STATED)
def test_a_request_is_not_read_as_a_rule(line):
    assert not light_rule.stated(line)


@pytest.mark.parametrize("line", [n for n in NOT_STATED if n])
def test_a_request_builds_the_lights_and_saves_no_decision(monkeypatch, line):
    from synapse.server import main_thread
    monkeypatch.setattr(lr, "HOU_AVAILABLE", True)
    monkeypatch.setattr(main_thread, "run_on_main",
                        lambda fn, **kw: {"status": "built", "subject": "/TEAPOT"})
    saved = []

    class Handler(lr.LightRoleHandlerMixin):
        def _handle_memory_decide(self, payload):
            saved.append(payload)
            return {"recorded": True, "id": "x"}

    result = Handler()._handle_light_by_role({"subject": "TEAPOT", "rule": line})
    assert result["status"] == "built" and saved == []
    assert result["decision"] == {"recorded": False, "reason": lr.NO_RULE}


def test_a_rule_the_artist_never_typed_is_not_passed_on_as_theirs():
    given = {"subject": "TEAPOT", "rule": RULE}
    assert light_rule.checked(given, ["Add a rim light"])["rule"] == light_rule.NOT_TYPED
    assert not light_rule.stated(light_rule.NOT_TYPED)
    # Said earlier in the chat, or quoted with other capitals and quotes: theirs.
    assert light_rule.checked(given, [RULE.lower(), "ok, build it"]) is given
    # A plain request stays as it is, and nothing is changed in place.
    plain = {"subject": "TEAPOT", "rule": "Add a light"}
    assert light_rule.checked(plain, []) is plain and given["rule"] == RULE


@pytest.mark.parametrize("typed, kept", [("Light the teapot by role", False), (RULE, True)])
def test_the_worker_sends_only_the_artists_own_rule(monkeypatch, typed, kept):
    pytest.importorskip("PySide6.QtGui")
    from synapse.panel import claude_worker as cw
    sent = {}

    def call(name, args):
        sent.update(args)
        return {"content": [{"type": "text", "text": '{"status": "built"}'}]}

    monkeypatch.setattr(cw, "try_mcp_tool_call", call)
    worker = cw.ClaudeWorker(messages=[{"role": "user", "content": typed}])
    worker._execute_tool_block({"type": "tool_use", "id": "t1", "name": "synapse_light_by_role",
                                "input": {"subject": "TEAPOT", "rule": RULE}})
    assert (sent["rule"] == RULE) is kept


def _standing(bridge):
    return bridge.handle_decisions_standing({})["decisions"]


def test_lights_built_a_second_time_leave_one_decision(bridge):
    again = bridge.light({"subject": "TEAPOT", "rule": RULE})
    assert again["decision"] == {"recorded": True, "already": True, "id": bridge.stored_id}
    assert len(_standing(bridge)) == 1


@pytest.mark.parametrize("sent", [
    "the wash stays off the bottle",
    "Remember that the wash stays off the bottle because it flares",
])
def test_a_rule_the_panel_saved_first_stays_one_record(bridge, sent):
    bridge.handle_decision_withdraw({"id": bridge.stored_id, "said": "forget that decision"})
    typed = bridge.handle_memory_decide({"decision": "The wash stays off the bottle", "reasoning": "it flares",
                                         "scope": "scene", "source": "user"})
    built = bridge.light({"subject": "BOTTLE", "rule": sent})
    assert built["decision"] == {"recorded": True, "already": True, "id": typed["id"]}
    assert [d["id"] for d in _standing(bridge)] == [typed["id"]]
    bridge.handle_decision_withdraw({"id": typed["id"], "said": "forget that decision"})
    assert _standing(bridge) == []


def test_another_rule_is_still_saved(bridge, monkeypatch):
    from synapse.server import main_thread
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, **kw: {"status": "built", "subject": "/BOTTLE"})
    built = bridge.light({"subject": "BOTTLE", "rule": "the wash stays off the bottle"})
    assert built["decision"]["recorded"] is True and "already" not in built["decision"]
    assert len(_standing(bridge)) == 2


@pytest.mark.parametrize("said, standing", [
    ([], 1),
    (["Forget that decision."], 0),
    (["forget that decision", "ok, light it again"], 0),
    (["forget that decision", RULE], 1),
])
def test_a_rule_that_was_taken_back_does_not_come_back_by_itself(bridge, monkeypatch, said, standing):
    from synapse.memory import models
    # A minute later: a record's id is made from its words and the second it was saved in.
    later = models.time.gmtime(models.time.time() + 60)
    monkeypatch.setattr(models.time, "gmtime", lambda *a: later)
    bridge.handle_decision_withdraw({"id": bridge.stored_id, "said": "forget that decision"})
    built = bridge.light(light_rule.checked({"subject": "TEAPOT", "rule": RULE}, [RULE, *said]))
    assert built["status"] == "built" and len(_standing(bridge)) == standing
    assert built["decision"]["recorded"] is bool(standing)
