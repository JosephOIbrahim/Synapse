"""A local custom model gets a tool roster that fits its window.

2026-12-05, live: a llama.cpp server on this machine ran a model with a
16,384-token window. Nothing told the panel the window, so the worker sent
the full roster; the request was 23,657 tokens and the server refused it
(HTTP 400, exceed_context_size_error). The artist saw "Model service error
400" and nothing was built. With the short roster the same request was
8,924 tokens and the model called the right tool.

Two parts, both pinned here, network-free:
  * a local custom endpoint is asked for its window once (llama.cpp
    ``GET /props``); a remote one is never asked;
  * a local custom model whose window stays unknown is treated as small.
"""
import pytest

from synapse.panel import worker_policy as wp
from synapse.panel.providers import custom_provider as cp
from synapse.panel.providers import metadata_probes


def _prov(base_url="http://127.0.0.1:18442/v1", model="local-model-not-in-any-table"):
    return cp.CustomProvider(base_url=base_url, model=model, key_env="", max_tokens=4096)


@pytest.fixture
def props(monkeypatch):
    calls = []

    def fake(endpoint, path, headers=None, *, method="GET", body=None, timeout=3.0):
        calls.append((endpoint, path, method, body))
        if isinstance(fake.answer, Exception):
            raise fake.answer
        return fake.answer

    fake.answer = {"default_generation_settings": {"n_ctx": 16384}}
    fake.calls = calls
    monkeypatch.setattr(metadata_probes, "request_json", fake)
    return fake


def test_a_local_server_reports_its_window_once(props):
    prov = _prov()
    assert prov.context_window() == 16384
    assert prov.context_window_source() == "llama.cpp /props"
    assert prov.context_window() == 16384
    # One bodiless GET to the server's root, whatever path the chat API is on.
    assert props.calls == [("http://127.0.0.1:18442", "/props", "GET", None)]
    assert prov.small_window_assumed() is False


@pytest.mark.parametrize("base_url", [
    "https://api.example.com/v1", "http://10.0.0.5:8000", "host.tld"])
def test_a_remote_endpoint_is_never_asked(props, base_url):
    prov = _prov(base_url=base_url)
    assert prov.context_window() is None
    assert props.calls == []
    assert prov.small_window_assumed() is False


@pytest.mark.parametrize("answer", [
    {}, {"default_generation_settings": {}}, {"default_generation_settings": {"n_ctx": 0}},
    {"default_generation_settings": {"n_ctx": True}},
    {"default_generation_settings": {"n_ctx": "16384"}}, [],
    metadata_probes.MetadataError("down"), OSError("refused")])
def test_a_local_server_that_does_not_say_is_treated_as_small(props, answer):
    props.answer = answer
    prov = _prov(base_url="http://localhost:8000")
    assert prov.context_window() is None and prov.context_window_source() is None
    assert prov.small_window_assumed() is True


def test_an_unconfigured_engine_assumes_nothing(props):
    assert _prov(base_url="").small_window_assumed() is False
    assert props.calls == []


def _fit(provider, tools):
    """The worker's own method, run on a bare instance (no Qt thread)."""
    import types
    from synapse.panel.claude_worker import ClaudeWorker
    fit = ClaudeWorker.__dict__["_fit_roster_to_window"]
    return fit(types.SimpleNamespace(_provider=provider), tools)


def _roster():
    names = list(wp.COMPACT_WORKER_TOOLS) + ["houdini_render", "tops_cook_node"]
    return [{"name": n} for n in names]


def test_the_worker_sends_the_short_roster_to_a_local_model(props):
    try:
        import synapse.panel.claude_worker  # noqa: F401 -- needs a Qt binding
    except ImportError:
        pytest.skip("no Qt binding in this interpreter")
    tools = _roster()
    reported = _fit(_prov(), tools)
    assert [t["name"] for t in reported] == list(wp.COMPACT_WORKER_TOOLS)
    props.answer = OSError("refused")
    unknown = _fit(_prov(), tools)
    assert [t["name"] for t in unknown] == list(wp.COMPACT_WORKER_TOOLS)
    # A big local window keeps every tool; so does a remote endpoint.
    props.answer = {"default_generation_settings": {"n_ctx": 131072}}
    assert _fit(_prov(), tools) == tools
    assert _fit(_prov(base_url="https://api.example.com/v1"), tools) == tools
