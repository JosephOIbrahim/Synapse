"""A task to a service on this machine checks it first when the last check is stale.

Red on v5.105.0: the first task after launch routed on unchecked facts, so the
route line and the permission step said "Unverified" for a local llama.cpp model
whose /props proves it local (Joe's live look, 2026-12-06). A remote service is
never checked here: its permission step is unchanged.
"""
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qt_stub_window import qt_stub_window  # noqa: E402

with qt_stub_window():
    from synapse.panel import synapse_panel as sp  # noqa: E402

from synapse.panel import connections as cn  # noqa: E402

LOCAL = cn.ConnectionSpec("custom", "qwen4-houdini22-rd-v001", "http://127.0.0.1:18442/v1/chat/completions")
REMOTE = cn.ConnectionSpec("custom", "qwen4-houdini22-rd-v001", "https://models.example.com/v1/chat/completions")
PROPS = {"llama_props": {"model_path": "F:/m/w.gguf", "model_alias": LOCAL.model}}


def _panel():
    panel = SimpleNamespace(_connection_facts={})
    panel.check = sp.SynapsePanel._check_local_at_send.__get__(panel)
    return panel


def _connection(spec, facts=None):
    return SimpleNamespace(spec=spec, facts=facts or cn.ConnectionFacts(spec),
                           provider=SimpleNamespace(resolve_key=lambda: ""))


def _result(spec, ok=True):
    return SimpleNamespace(ok=ok, facts=cn.ConnectionFacts(spec, PROPS, time.time()))


def test_an_unchecked_local_service_is_checked_and_reads_local(monkeypatch):
    calls = []
    monkeypatch.setattr(cn, "check_connection", lambda spec, key: calls.append(spec) or _result(spec))
    panel, conn = _panel(), _connection(LOCAL)
    assert panel.check(conn) is conn
    assert calls == [LOCAL]
    assert conn.facts.location == "Local"
    assert panel._connection_facts[LOCAL] is conn.facts


def test_a_fresh_check_is_not_repeated(monkeypatch):
    calls = []
    monkeypatch.setattr(cn, "check_connection", lambda spec, key: calls.append(spec) or _result(spec))
    fresh = cn.ConnectionFacts(LOCAL, PROPS, time.time())
    conn = _connection(LOCAL, fresh)
    _panel().check(conn)
    assert calls == [] and conn.facts is fresh


def test_a_remote_service_is_never_checked_here(monkeypatch):
    calls = []
    monkeypatch.setattr(cn, "check_connection", lambda spec, key: calls.append(spec) or _result(spec))
    conn = _connection(REMOTE)
    before = conn.facts
    _panel().check(conn)
    assert calls == [] and conn.facts is before


def test_send_checks_before_it_routes():
    # The check must run on the connection the task uses, before routing reads it.
    import ast
    import inspect
    import textwrap
    tree = ast.parse(textwrap.dedent(inspect.getsource(sp.SynapsePanel._send)))
    order = [n.func.attr for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr in ("_prepare_connection", "_check_local_at_send", "_route_connection")]
    lines = {name: min(n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call)
                       and isinstance(n.func, ast.Attribute) and n.func.attr == name) for name in set(order)}
    assert set(lines) == {"_prepare_connection", "_check_local_at_send", "_route_connection"}
    assert lines["_prepare_connection"] < lines["_check_local_at_send"] < lines["_route_connection"]


def test_a_failed_check_is_not_repeated_on_every_send(monkeypatch):
    calls = []

    def down(spec, key):
        calls.append(spec)
        raise OSError("refused")
    monkeypatch.setattr(cn, "check_connection", down)
    panel = _panel()
    panel.check(_connection(LOCAL))
    panel.check(_connection(LOCAL))
    assert calls == [LOCAL]
    monkeypatch.setattr(time, "time", lambda: 10 ** 10)
    panel.check(_connection(LOCAL))
    assert calls == [LOCAL, LOCAL]


def test_a_not_ok_check_is_not_repeated_either(monkeypatch):
    calls = []
    monkeypatch.setattr(cn, "check_connection", lambda spec, key: calls.append(spec) or _result(spec, ok=False))
    panel = _panel()
    panel.check(_connection(LOCAL))
    panel.check(_connection(LOCAL))
    assert calls == [LOCAL]


def test_a_good_check_clears_an_earlier_failure(monkeypatch):
    panel = _panel()
    panel._local_check_failed = {LOCAL: 0.0}
    monkeypatch.setattr(cn, "check_connection", lambda spec, key: _result(spec))
    conn = _connection(LOCAL)
    panel.check(conn)
    assert conn.facts.location == "Local" and LOCAL not in panel._local_check_failed


OLLAMA_ROW = {"name": "small:8b", "size": 5_000_000, "details": {"format": "gguf"}}


class _Ollama:
    """A stand-in Ollama on this machine: its model list and one model's details."""

    def __init__(self, row=OLLAMA_ROW):
        import http.server
        import json
        import threading
        asked = self.asked = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def _answer(self, body):
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                asked.append(self.path)
                self._answer({"models": [row]})

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                asked.append(self.path)
                self._answer({"capabilities": ["completion", "tools"]})

            def log_message(self, *a):
                pass
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.endpoint = "http://127.0.0.1:%d/v1/chat/completions" % self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.server.shutdown()
        self.server.server_close()


def _stale(spec):
    return cn.ConnectionFacts(spec, OLLAMA_ROW, time.time() - cn.CHECK_TTL_S - 5)


def test_ollama_used_for_longer_than_a_check_lasts_is_checked_again():
    with _Ollama() as ollama:
        spec = cn.ConnectionSpec("ollama", "small:8b", ollama.endpoint)
        panel, conn = _panel(), _connection(spec, _stale(spec))
        assert conn.facts.location == "Unverified"
        panel.check(conn)
        assert ollama.asked == ["/api/tags", "/api/show"]
        assert conn.facts.location == "Local" and conn.facts.fresh()
        assert "tools" in conn.facts.capabilities
        panel.check(conn)
        assert len(ollama.asked) == 2


def test_local_only_lets_a_checked_ollama_through_and_an_old_check_does_not(tmp_path, monkeypatch):
    import pytest
    from synapse import model_access as access
    policy = tmp_path / ".synapse" / "model_access.json"
    monkeypatch.setenv("SYNAPSE_MODEL_POLICY", str(policy))
    access.save_policy("local_only", path=policy)
    with _Ollama() as ollama:
        spec = cn.ConnectionSpec("ollama", "small:8b", ollama.endpoint)
        conn = _connection(spec, _stale(spec))
        with pytest.raises(access.ModelAccessDenied):
            access.require_access(spec, facts=conn.facts)
        _panel().check(conn)
        assert access.require_access(spec, facts=conn.facts)


def test_an_ollama_model_that_now_runs_in_the_cloud_is_not_called_local():
    # The check reads what is true now. It never prolongs an earlier answer.
    relay = {"name": "small:8b", "size": 400, "remote_host": "https://ollama.com:443"}
    with _Ollama(relay) as ollama:
        spec = cn.ConnectionSpec("ollama", "small:8b", ollama.endpoint)
        conn = _connection(spec, _stale(spec))
        _panel().check(conn)
        assert conn.facts.location == "Cloud relay"


def test_a_cloud_model_through_ollama_is_not_checked_at_send(monkeypatch):
    calls = []
    monkeypatch.setattr(cn, "check_connection", lambda spec, key: calls.append(spec) or _result(spec))
    for name in ("glm-5:cloud", "qwen3-coder:480b-cloud"):
        _panel().check(_connection(cn.ConnectionSpec("ollama", name, "http://127.0.0.1:11434/v1/chat/completions")))
    _panel().check(_connection(cn.ConnectionSpec("ollama", "small:8b", "http://10.0.0.5:11434/v1/chat/completions")))
    assert calls == []


def test_a_stalled_ollama_holds_the_send_no_longer_than_a_custom_server(monkeypatch):
    limits = {}

    def tags(endpoint, path, headers, timeout=3.0):
        limits.setdefault(endpoint, []).append(timeout)
        return {"models": [OLLAMA_ROW], "data": [{"id": "small:8b"}]}

    def show(spec, headers, timeout=3.0):
        limits[spec.endpoint].append(timeout)
        return {}
    monkeypatch.setattr(cn, "_get_json", tags)
    monkeypatch.setattr(cn, "_show_json", show)
    totals = []
    for provider, port in (("ollama", 11434), ("custom", 8080)):
        spec = cn.ConnectionSpec(provider, "small:8b", "http://127.0.0.1:%d/v1/chat/completions" % port)
        _panel().check(_connection(spec))
        totals.append(sum(limits[spec.endpoint]))
    assert totals[0] <= totals[1]


def test_a_failed_check_changes_nothing(monkeypatch):
    def boom(*a):
        raise OSError("refused")
    monkeypatch.setattr(cn, "check_connection", boom)
    panel, conn = _panel(), _connection(LOCAL)
    before = conn.facts
    panel.check(conn)
    assert conn.facts is before and panel._connection_facts == {}


def test_a_not_ok_check_changes_nothing(monkeypatch):
    monkeypatch.setattr(cn, "check_connection", lambda spec, key: _result(spec, ok=False))
    panel, conn = _panel(), _connection(LOCAL)
    before = conn.facts
    panel.check(conn)
    assert conn.facts is before and panel._connection_facts == {}


def test_facts_for_another_model_are_not_taken(monkeypatch):
    other = cn.ConnectionSpec("custom", "another-model", LOCAL.endpoint)
    monkeypatch.setattr(cn, "check_connection", lambda spec, key: _result(other))
    panel, conn = _panel(), _connection(LOCAL)
    before = conn.facts
    panel.check(conn)
    assert conn.facts is before and panel._connection_facts == {}


def _dead_port():
    import socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))      # bound, never listening: refuses connections
    return sock


def test_a_stopped_local_server_stops_the_send_with_the_reason():
    """A dead port, not :18442. The real check runs and finds nothing listening:
    the send stops with the address and how to start the server, instead of an
    Allow prompt or a Local only refusal for a stale check."""
    import pytest
    sock = _dead_port()
    try:
        spec = cn.ConnectionSpec("custom", LOCAL.model,
                                 "http://127.0.0.1:%d/v1/chat/completions" % sock.getsockname()[1])
        panel = _panel()
        for _ in range(2):           # not remembered: the next send checks again
            with pytest.raises(ValueError) as info:
                panel.check(_connection(spec))
            text = str(info.value)
            assert "local model server at 127.0.0.1:%d" % sock.getsockname()[1] in text
            assert "isn't running or isn't reachable" in text and "press Send again" in text
        assert spec not in getattr(panel, "_local_check_failed", {})
        assert panel._connection_facts == {}
    finally:
        sock.close()
