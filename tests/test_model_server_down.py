"""A local model server that is not running gets a plain message, not "the
model request failed".

Every test here uses a dead port (a socket bound and never listened on) or a
fake loopback server on a free port. Nothing touches a real model server.
"""
import socket
import threading
import time

import pytest

from synapse import model_access as access
from synapse.panel import connections as cn
from synapse.panel.connections import ConnectionFacts, ConnectionSpec
from synapse.panel.providers import custom_provider as cp
from synapse.panel.providers import nemotron_provider as nemo

_GENERIC = "The model request failed"
_DOWN = "isn't running or isn't reachable"


@pytest.fixture
def policy_file(tmp_path, monkeypatch):
    path = tmp_path / "project" / ".synapse" / "model_access.json"
    monkeypatch.setenv("SYNAPSE_MODEL_POLICY", str(path))
    monkeypatch.setenv("SYNAPSE_PANEL_SETTINGS", str(tmp_path / "panel.json"))
    return path


@pytest.fixture
def dead_port():
    """A loopback port that refuses connections for the whole test: bound, so
    nothing else can take it, and never listening."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    try:
        yield sock.getsockname()[1]
    finally:
        sock.close()


class _FakeServer:
    """Answers every connection with one canned HTTP response, or never answers."""

    def __init__(self, status=None, body=b""):
        self.status, self.body = status, body
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self.held = []
        self._stop = False
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        self.sock.settimeout(0.2)
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                continue
            if self.status is None:      # stall: accept, read nothing back
                self.held.append(conn)
                continue
            try:
                conn.settimeout(2.0)
                data = b""
                while b"\r\n\r\n" not in data:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                # Read the whole request body: closing a socket with unread
                # input resets the connection on Windows.
                head, _, rest = data.partition(b"\r\n\r\n")
                length = 0
                for line in head.split(b"\r\n"):
                    if line.lower().startswith(b"content-length:"):
                        length = int(line.split(b":", 1)[1])
                while len(rest) < length:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    rest += chunk
                conn.sendall(b"HTTP/1.1 %d X\r\nContent-Type: application/json\r\n"
                             b"Content-Length: %d\r\nConnection: close\r\n\r\n%s"
                             % (self.status, len(self.body), self.body))
            except OSError:
                pass
            finally:
                conn.close()

    def close(self):
        self._stop = True
        self.thread.join(2.0)
        for conn in self.held:
            conn.close()
        self.sock.close()


@pytest.fixture
def fake_server():
    servers = []

    def make(status=None, body=b""):
        servers.append(_FakeServer(status, body))
        return servers[-1]
    yield make
    for server in servers:
        server.close()


def _provider(port, provider_cls=cp.CustomProvider):
    if provider_cls is cp.CustomProvider:
        p = cp.CustomProvider(base_url="http://127.0.0.1:%d/v1" % port, model="local-test")
    else:
        p = provider_cls(model="local-test", max_tokens=64)
        p._get_endpoint = lambda: ("http", "127.0.0.1:%d" % port, "/v1/chat/completions")
    return p


def _approve(provider, policy_file):
    spec = cn.provider_spec(provider)
    access.save_policy("ask", approved_models=(spec,), path=policy_file)
    return spec


def _send(provider):
    return provider.stream(messages=[{"role": "user", "content": "hi"}], tools=[], system="",
                           api_key="not-needed", emit_token=lambda _t: None,
                           should_abort=lambda: False)


# -- the message itself --------------------------------------------------------


def test_the_message_names_the_address_and_how_to_start_it():
    msg = access.server_down_message("http://127.0.0.1:18442/v1/chat/completions", "custom")
    assert "local model server at 127.0.0.1:18442" in msg and _DOWN in msg
    assert "Start your local model server, then press Send again." in msg
    assert "Start Ollama" in access.server_down_message("http://localhost:11434/v1/chat/completions", "ollama")


def test_a_remote_endpoint_is_not_called_local():
    msg = access.server_down_message("https://models.example/v1/chat/completions", "custom")
    assert "local" not in msg and "models.example:443" in msg and "isn't reachable" in msg


# -- transport path (a model not checked as Local) ----------------------------


@pytest.mark.parametrize("provider_cls", [cp.CustomProvider, nemo.NemotronProvider])
def test_a_dead_port_says_the_server_is_not_running(policy_file, dead_port, provider_cls):
    provider = _provider(dead_port, provider_cls)
    _approve(provider, policy_file)
    with pytest.raises(access.ModelServerUnreachable) as info:
        _send(provider)
    text = str(info.value)
    assert "127.0.0.1:%d" % dead_port in text and _DOWN in text and _GENERIC not in text
    assert "press Send again" in text
    assert access.recent_attempts()[-1]["result"] == "failed"


def test_the_bound_panel_connection_keeps_the_message(policy_file, dead_port):
    provider = _provider(dead_port)
    _approve(provider, policy_file)
    cn.bind_provider(provider, key="not-needed")
    with pytest.raises(access.ModelRequestFailed, match=_DOWN):
        _send(provider)


# -- Local path: the recheck runs before anything is sent ----------------------


def test_a_local_model_whose_server_stopped_says_so(policy_file, dead_port):
    provider = _provider(dead_port)
    spec = cn.provider_spec(provider)
    provider._connection_facts = ConnectionFacts(
        spec, {"llama_props": {"model_path": "C:/m/local.gguf", "model_alias": "local-test"}}, time.time())
    assert provider._connection_facts.location == "Local"
    access.save_policy("local_only", path=policy_file)
    with pytest.raises(access.ModelServerUnreachable, match=_DOWN):
        _send(provider)


def test_a_local_grant_ends_when_the_server_is_down(policy_file, dead_port):
    provider = _provider(dead_port)
    spec = cn.provider_spec(provider)
    facts = ConnectionFacts(
        spec, {"llama_props": {"model_path": "C:/m/local.gguf", "model_alias": "local-test"}}, time.time())
    grant = access.issue_task_grant(spec, key="not-needed", facts=facts)
    provider._connection_facts, provider._model_grant = facts, grant
    provider._model_scope = grant.scope
    assert grant.local and grant.active
    with pytest.raises(access.ModelServerUnreachable):
        _send(provider)
    assert not grant.active


def test_the_connect_check_reports_a_dead_port(dead_port):
    spec = ConnectionSpec("custom", "local-test", "http://127.0.0.1:%d/v1/chat/completions" % dead_port)
    checked = cn.check_connection(spec, "not-needed")
    assert not checked.ok and checked.unreachable and _DOWN in checked.message


# -- other failures keep their own words ---------------------------------------


@pytest.mark.parametrize("status, expect", [
    (500, "Model service error 500. Check model access and service limits."),
    (503, "Model service error 503."),
    (401, "Model service error 401."),
    (404, "did not find this model or address"),
])
def test_http_errors_are_not_called_server_down(policy_file, fake_server, status, expect):
    server = fake_server(status, b'{"error": {"message": "nope"}}')
    provider = _provider(server.port)
    _approve(provider, policy_file)
    with pytest.raises(access.ModelRequestFailed) as info:
        _send(provider)
    assert not isinstance(info.value, access.ModelServerUnreachable)
    assert expect in str(info.value) and _DOWN not in str(info.value)


def test_context_overflow_keeps_its_message(policy_file, fake_server):
    body = (b'{"error": {"code": 400, "type": "exceed_context_size_error", '
            b'"n_prompt_tokens": 20023, "n_ctx": 16384}}')
    server = fake_server(400, body)
    provider = _provider(server.port)
    _approve(provider, policy_file)
    with pytest.raises(access.ContextWindowExceeded, match="larger than the model's context window"):
        _send(provider)


def test_a_slow_server_is_not_called_down(policy_file, fake_server, monkeypatch):
    server = fake_server(None)        # accepts, never answers
    monkeypatch.setattr(nemo, "_HTTP_TIMEOUT", 0.5)
    provider = _provider(server.port)
    _approve(provider, policy_file)
    with pytest.raises(access.ModelRequestFailed) as info:
        _send(provider)
    assert not isinstance(info.value, access.ModelServerUnreachable)
    assert _DOWN not in str(info.value)


def test_a_check_against_a_failing_service_is_not_unreachable(fake_server):
    server = fake_server(500, b"{}")
    spec = ConnectionSpec("custom", "local-test", "http://127.0.0.1:%d/v1/chat/completions" % server.port)
    checked = cn.check_connection(spec, "not-needed")
    assert not checked.ok and not checked.unreachable and "HTTP 500" in checked.message


# -- the connection ends while the answer is on its way -------------------------


class _CutServer:
    """Starts an answer and breaks off. ``stays``: whether it still listens after."""

    def __init__(self, *, stays, chunked=True):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self.stays, self.chunked = stays, chunked
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        try:
            conn, _ = self.sock.accept()
            if not self.stays:
                self.sock.close()
            conn.recv(65536)
            line = b'data: {"choices": [{"delta": {"content": "Half an ans"}}]}\n'
            head = b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
            if self.chunked:
                conn.sendall(head + b"Transfer-Encoding: chunked\r\n\r\n%x\r\n%s\r\n" % (len(line), line))
            else:
                conn.sendall(head + b"Connection: close\r\n\r\n" + line)
            conn.close()
            while self.stays:                       # the look after it: running, but not our model list
                conn, _ = self.sock.accept()
                conn.recv(65536)
                conn.sendall(b"HTTP/1.1 500 X\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                conn.close()
        except OSError:
            pass

    def close(self):
        self.stays = False
        self.sock.close()
        self.thread.join(2.0)


@pytest.fixture
def cut_server():
    servers = []

    def make(**kw):
        servers.append(_CutServer(**kw))
        return servers[-1]
    yield make
    for server in servers:
        server.close()


@pytest.mark.parametrize("chunked", [True, False])
@pytest.mark.parametrize("provider_cls", [cp.CustomProvider, nemo.NemotronProvider])
def test_a_server_that_dies_during_an_answer_is_said_to_be_down(policy_file, cut_server, provider_cls, chunked):
    server = cut_server(stays=False, chunked=chunked)
    provider = _provider(server.port, provider_cls)
    _approve(provider, policy_file)
    with pytest.raises(access.ModelRequestFailed) as info:
        _send(provider)
    text = str(info.value)
    assert text.startswith("The answer was cut off.") and _DOWN in text
    assert "127.0.0.1:%d" % server.port in text and _GENERIC not in text
    assert access.SEND_AGAIN in text        # this is what puts the request back in the prompt


def test_a_server_still_running_is_not_said_to_have_stopped(policy_file, cut_server):
    server = cut_server(stays=True)
    provider = _provider(server.port)
    _approve(provider, policy_file)
    with pytest.raises(access.ModelRequestFailed) as info:
        _send(provider)
    text = str(info.value)
    assert _DOWN not in text and "closed the connection before the answer was finished" in text
    assert access.SEND_AGAIN in text


def test_a_cloud_service_that_drops_the_answer_is_not_called_local(policy_file, monkeypatch):
    spec = ConnectionSpec("custom", "m", "https://models.example/v1/chat/completions")
    monkeypatch.setattr(cn, "check_connection", lambda *a: pytest.fail("A cloud service is not looked for again"))
    text = access._cut_short_message(spec, "", closed=True)
    assert "local" not in text and "models.example:443" in text and access.SEND_AGAIN in text
    assert access._cut_short_message(spec, "", closed=False) is None


@pytest.mark.parametrize("name", ["anthropic", "gemini"])
def test_no_way_to_reach_a_cloud_service_is_said_plainly(policy_file, monkeypatch, name):
    import importlib
    module = importlib.import_module("synapse.panel.providers.%s_provider" % name)
    provider = (module.AnthropicProvider if name == "anthropic" else module.GeminiProvider)(model="m", max_tokens=8)
    _approve(provider, policy_file)

    def no_network(self):
        raise socket.gaierror(-2, "Name or service not known")
    monkeypatch.setattr(module.http.client.HTTPSConnection, "connect", no_network)
    with pytest.raises(access.ModelServerUnreachable) as info:
        provider.stream(messages=[{"role": "user", "content": "hi"}], tools=[], system="", api_key="k",
                        emit_token=lambda _t: None, should_abort=lambda: False)
    text = str(info.value)
    assert "can't be reached from this computer" in text and "internet connection" in text
    assert "server" not in text and access.SEND_AGAIN in text


def test_a_cloud_service_that_is_slow_is_not_told_to_restart(policy_file, monkeypatch):
    provider = _provider(1)
    provider._get_endpoint = lambda: ("https", "models.example", "/v1/chat/completions")
    _approve(provider, policy_file)

    def slow(self, *a, **k):
        self.sock = object()
        raise TimeoutError("timed out")
    monkeypatch.setattr(nemo.http.client.HTTPSConnection, "request", slow)
    monkeypatch.setattr(nemo.http.client.HTTPSConnection, "close", lambda self: None)
    with pytest.raises(access.ModelRequestFailed) as info:
        _send(provider)
    text = str(info.value)
    assert "models.example:443 did not answer in time" in text and "restart" not in text
