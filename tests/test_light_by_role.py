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
        def _handle_memory_decide(self, payload):
            raise SynapseServiceError("the store is not reachable")

    result = Handler()._handle_light_by_role({"subject": "TEAPOT", "rule": RULE})
    assert result["status"] == "built"
    assert result["decision"]["recorded"] is False
    assert "the rule was not stored" in result["decision"]["error"]


def test_an_empty_node_reads_as_not_given():
    assert lr.validate({"subject": "TEAPOT", "rule": RULE, "node": ""})["node"] is None
