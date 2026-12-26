"""TOP pause, resume and frame sequence: in no tool list, and a plain answer on every route."""
import asyncio

import pytest

from palette_rows import load_rows

from synapse.core.withheld_tools import WITHHELD
from synapse.mcp import _tool_registry as reg

NAMES = sorted(WITHHELD)


@pytest.fixture
def handler(monkeypatch):
    from synapse.server import handlers
    for name in NAMES:      # what stands behind the name must never be reached
        monkeypatch.setattr(handlers.SynapseHandler, "_handle_" + name, lambda *_a: pytest.fail("ran"))
    return handlers.SynapseHandler()


def test_no_list_offers_them():
    import mcp_tools_tops
    from synapse.mcp.tools import get_tools
    from synapse.panel.agent_prompts import __dict__ as prompts
    from synapse.panel.tool_bridge import get_anthropic_tools
    offered = {t["name"] for t in get_tools()} | {t["name"] for t in get_anthropic_tools()}
    offered |= set(mcp_tools_tops.TOOL_NAMES) | set(mcp_tools_tops.DISPATCH_KEYS)
    assert not offered & set(NAMES) and reg.PENDING_TOOL_NAMES == NAMES
    words = mcp_tools_tops.GROUP_KNOWLEDGE + repr(prompts) + repr(load_rows())
    assert not [n for n in NAMES if n in words]


def test_the_recipes_do_not_reach_them():
    from synapse.routing.recipes import RecipeRegistry
    assert not [s.action for r in RecipeRegistry().recipes for s in r.steps if s.action in NAMES]


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("mode", ["standard", "strict", "unrestricted", "demo", "proposal"])
def test_the_panel_says_why_in_every_mode(monkeypatch, name, mode):
    from synapse.panel import worker_policy
    monkeypatch.setenv("SYNAPSE_WORKER_TOOL_MODE", mode)
    assert worker_policy.is_tool_allowed_for_worker(name) == (False, WITHHELD[name])


@pytest.mark.parametrize("name", NAMES)
def test_a_command_and_a_batch_step_get_the_answer(handler, name):
    from synapse.core.protocol import SynapseCommand
    given = {"node": "/tasks/topnet1", "start_frame": 1, "end_frame": 2}
    reply = handler.handle(SynapseCommand(type=name, id="1", payload=given))
    assert not reply.success and WITHHELD[name] in reply.error
    with pytest.raises(Exception, match="Nothing was changed"):
        handler._registry.invoke(name, given)
    batch = handler.handle(SynapseCommand(type="batch_commands", id="2", payload={
        "commands": [{"type": name, "payload": given}]}))
    assert "Nothing was changed" in repr((batch.data, batch.error))


@pytest.mark.parametrize("name", NAMES)
def test_an_outside_client_gets_the_answer_over_http(name):
    from synapse.mcp.server import MCPServer
    reply = MCPServer()._handle_tools_call({"name": name, "arguments": {}})
    assert reply["isError"] and WITHHELD[name] in reply["content"][0]["text"]
    assert reply["structuredContent"]["outcome"]["dispatched"] == "no"


@pytest.mark.parametrize("name", NAMES)
def test_an_outside_client_gets_the_answer_over_stdio(name, monkeypatch):
    server = pytest.importorskip("mcp_server")

    async def sent(*_a, **_k):
        pytest.fail("sent to Houdini")
    monkeypatch.setattr(server, "send_command", sent)
    reply = asyncio.run(server.call_tool(name, {}))
    assert reply.isError and WITHHELD[name] in reply.content[0].text


@pytest.mark.parametrize("name", NAMES)
def test_the_card_under_the_answer_ends_with_a_whole_sentence(name):
    from synapse.panel.capability_view import _failure_words
    from synapse.panel.turn_check import _why
    from synapse.panel.worker_policy import denial_tool_result
    why = _why(denial_tool_result("1", name, WITHHELD[name])["content"])
    assert why.startswith("This version of SYNAPSE can't") and why.endswith(".") and why in WITHHELD[name]
    assert _failure_words({"tool": name, "why": why}).endswith(why)


@pytest.mark.parametrize("name", NAMES)
def test_the_roads_into_the_scene_questions_do_not_reach_them(handler, name):
    """The four typed questions, their tool, and the local model's pick of one."""
    from synapse.core.protocol import SynapseCommand
    from synapse.prompts import actions, dive
    from synapse.prompts.world import World
    row = next(t for t in reg.TOOL_DEFS if t[0] == "houdini_dive")
    assert name not in repr(row) and name not in repr(vars(dive)) and name not in repr(vars(actions))
    for payload in ({"ask": name, "path": "/tasks/topnet1"}, {"ask": "why", "path": name}):
        reply = handler.handle(SynapseCommand(type="houdini_dive", id="1", payload=payload))
        assert "ran" not in str(reply.error)
    for line in (name, "/" + name, name.replace("tops_", "").replace("_", " "), "why does %s do nothing" % name):
        got = dive.read(line, World(network="/tasks", network_known=True))
        assert got is None or got.action.startswith("dive_"), got
