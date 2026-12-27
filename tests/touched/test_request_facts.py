"""The panel says who is asking, and its token goes with each call."""
from types import SimpleNamespace

import pytest

from synapse.core import request_scope

pytest.importorskip("PySide6")
from synapse.panel import claude_worker  # noqa: E402


@pytest.fixture
def scope():
    scope = request_scope.begin("panel")
    yield scope
    request_scope.end(scope)


@pytest.mark.parametrize("provider, model, endpoint, by", [
    ("ollama", "qwen:8b", ("http", "127.0.0.1:11434", "/api/chat"), "local"),
    ("ollama", "glm-5:cloud", ("http", "localhost:11434", "/api/chat"), "cloud"),
    ("custom", "m", ("https", "models.example.com", "/v1"), "cloud"),
    ("claude", "c", None, "cloud"),
    ("mystery", "m", None, ""),
])
def test_local_only_for_a_model_on_this_computer(scope, provider, model, endpoint, by):
    worker = SimpleNamespace(_request_scope=scope, _asked=lambda: "warm the key", _provider=SimpleNamespace(
        id=provider, model_identity=model, _get_endpoint=lambda: endpoint))
    claude_worker.ClaudeWorker._describe_request(worker)
    assert (scope.by, scope.words, scope.model) == (by, "warm the key", model)


def test_the_endpoint_knows_the_request_and_the_handler_never_sees_the_token(scope, monkeypatch):
    from synapse.core.protocol import SynapseResponse
    from synapse.mcp.tools import dispatch_tool
    from synapse.panel import bridge_adapter
    monkeypatch.setattr(bridge_adapter, "execute_through_bridge", lambda name, handler, command: handler.handle(command))
    seen = []

    def handle(command):
        seen.append((request_scope.asker(), dict(command.payload)))
        return SynapseResponse(id=command.id, success=True, data={})
    # set_parm's handler reads the token (links_stay); set_keyframe's doesn't.
    args = {"node": "/stage/key", "parm": "x", "value": 1}
    for sent in (request_scope.dispatch_input("houdini_set_keyframe", args, scope), args, {**args, request_scope.SCOPE_ARG: "guessed"}):
        dispatch_tool(SimpleNamespace(handle=handle), "houdini_set_keyframe", sent)
    assert [who for who, _ in seen] == [scope, None, None] and request_scope.asker() is None
    assert not any(request_scope.SCOPE_ARG in payload for _, payload in seen)
