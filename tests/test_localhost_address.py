"""The name localhost: which address is opened, how soon, and that nothing but a good check moves it."""
import http.client
import http.server
import json
import socket
import socketserver
import threading
import time
from types import SimpleNamespace

import pytest

from synapse.core import loopback
from synapse.panel import connections, dive_ask


def _other():
    """A second address of this machine. 127.0.0.2 stands for ::1, which not every test machine has; a Mac has
    ::1 itself and no 127.0.0.2."""
    for address, family in (("127.0.0.2", socket.AF_INET), ("::1", socket.AF_INET6)):
        try:
            with socket.socket(family) as sock:
                sock.bind((address, 0))
            return address
        except OSError:
            continue
    return None


V4, V6 = "127.0.0.1", _other()
two_addresses = pytest.mark.skipif(V6 is None, reason="neither 127.0.0.2 nor ::1 can be bound on this machine")
PROPS = {"model_path": "/models/house.gguf", "model_alias": "house", "default_generation_settings": {"n_ctx": 8192}}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    assert loopback.ADDRESSES == ("127.0.0.1", "::1")
    monkeypatch.setattr(loopback, "ADDRESSES", (V4, V6 or "::1"))
    loopback.forget()
    yield
    loopback.forget()


class Server:
    """A small model server on one address."""

    def __init__(self, address, port=0, models=("house",)):
        outer, self.asked = self, []

        class Handler(http.server.BaseHTTPRequestHandler):
            def _say(self, body):
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):  # noqa: N802
                outer.asked.append((self.path, self.headers.get("Host")))
                self._say(PROPS if self.path == "/props" else {"data": [{"id": m} for m in models], "models": [{"name": m} for m in models]})

            def do_POST(self):  # noqa: N802
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.asked.append((self.path, self.headers.get("Host")))
                self._say({"choices": [{"message": {"content": '{"kind": "none"}'}}]})

            def log_message(self, *_):
                pass

        class Bound(http.server.ThreadingHTTPServer):
            daemon_threads = True
            address_family = socket.AF_INET6 if ":" in address else socket.AF_INET

            def server_bind(self):               # without HTTPServer's look-up of the machine's name, slow on a Mac
                socketserver.TCPServer.server_bind(self)
                self.server_name, self.server_port = self.server_address[:2]

        self.http = Bound((address, port), Handler)
        self.port = self.http.server_address[1]
        threading.Thread(target=self.http.serve_forever, args=(0.02,), daemon=True).start()

    def stop(self):
        self.http.shutdown()
        self.http.server_close()


@pytest.fixture
def serve():
    running = []

    def start(*args, **more):
        running.append(Server(*args, **more))
        return running[-1]
    yield start
    for one in running:
        one.stop()


def spec(port, provider="custom"):
    return connections.ConnectionSpec(provider, "house", "http://localhost:%d/v1/chat/completions" % port)


@pytest.fixture
def windows(monkeypatch):
    """Looking the name up gives ::1 first, and a refused try takes two seconds."""
    real, opened = socket.create_connection, []

    def slow(address, timeout=None, source_address=None, **_):
        if str(address[0]).lower() == "localhost":
            raise AssertionError("the name was looked up")
        opened.append(address[0])
        try:
            return real(address, timeout, source_address)
        except ConnectionRefusedError:
            wait = 2.03 if timeout is None else min(2.03, timeout)
            time.sleep(wait)
            raise
    monkeypatch.setattr(socket, "create_connection", slow)
    return opened


def test_a_server_on_the_usual_address_is_checked_whole_and_at_once(serve, windows):
    at = serve(V4)
    began = time.monotonic()
    got = connections.check_connection(spec(at.port), "")
    assert got.ok and got.facts.location == "Local" and time.monotonic() - began < 1
    assert [path for path, _ in at.asked] == ["/v1/models", "/props"] and set(windows) == {V4}
    assert {host for _, host in at.asked} == {"localhost:%d" % at.port}      # the server still sees the name


@two_addresses
def test_a_server_on_the_other_address_only_is_found_too(serve, windows):
    at = serve(V6)
    got = connections.check_connection(spec(at.port), "")
    assert got.ok and got.facts.location == "Local" and windows == [V4, V6, V6]


def _chat(port):
    conn = loopback.direct(http.client.HTTPConnection("localhost:%d" % port, timeout=3))
    try:
        conn.request("POST", "/v1/chat/completions", b"{}")
        return conn.getresponse().status
    finally:
        conn.close()


@two_addresses
def test_the_chat_goes_to_the_address_that_was_checked_and_to_no_other(serve):
    checked = serve(V6)
    assert connections.check_connection(spec(checked.port), "").ok
    other = serve(V4, checked.port)                 # comes up later, under the same name and port
    assert _chat(checked.port) == 200 and dive_ask.ask("http://localhost:%d/v1" % checked.port, "house", "why") == {"kind": "none"}
    checked.stop()
    with pytest.raises(OSError):
        _chat(checked.port)
    assert other.asked == []
    assert connections.check_connection(spec(checked.port), "").ok and _chat(checked.port) == 200   # a new check moves it
    assert other.asked


@two_addresses
def test_a_check_that_fails_moves_nothing(serve):
    checked = serve(V4)
    assert connections.check_connection(spec(checked.port), "").ok
    port = checked.port
    other = serve(V6, port, models=("another",))
    checked.stop()
    assert not connections.check_connection(spec(port), "").ok and other.asked
    seen = len(other.asked)
    assert connections.list_ollama_models("http://localhost:%d/v1/chat/completions" % port) == ("another",)
    with pytest.raises(OSError):
        _chat(port)
    assert len(other.asked) == seen + 1             # the list alone


@two_addresses
def test_one_check_never_mixes_two_servers(serve):
    one = serve(V4)
    two = serve(V6, one.port)
    with loopback.check():
        connections.request_json(spec(one.port).endpoint, "/v1/models")
        one.stop()
        with pytest.raises(Exception):
            connections.request_json(spec(one.port).endpoint, "/props")
    assert two.asked == []


@two_addresses
def test_another_thread_does_not_see_a_check_that_is_under_way(serve):
    at = serve(V6)
    seen = []
    with loopback.check() as now:
        connections.request_json(spec(at.port).endpoint, "/v1/models")
        thread = threading.Thread(target=lambda: seen.append((dict(loopback._checked), getattr(loopback._now, "found", None))))
        thread.start()
        thread.join()
        assert seen == [({}, None)] and now.found == {at.port: V6}
        now.keep()
    assert loopback._checked == {at.port: V6}


def test_other_hosts_are_opened_as_before(monkeypatch):
    seen = []
    monkeypatch.setattr(socket, "create_connection", lambda *args: seen.append(args) or object())
    for host in ("127.0.0.1", "models.example", "::1", "localhost.example"):
        loopback._create((host, 80), 4, None)
    assert [args[0][0] for args in seen] == ["127.0.0.1", "models.example", "::1", "localhost.example"] and {args[1] for args in seen} == {4}


def test_the_whole_wait_stays_within_the_limit(monkeypatch):
    waits, clock = [], [100.0]          # a clock of its own: a real wait of 0.2 s can take 0.19 or 0.4

    def refuse(address, timeout=None, source_address=None):
        waits.append(timeout)
        clock[0] += 0.2
        raise ConnectionRefusedError
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(loopback, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    with pytest.raises(ConnectionRefusedError):
        loopback._create(("localhost", 1), 0.5, None)
    assert waits == [pytest.approx(0.5), pytest.approx(0.3)]


def test_the_probe_reads_both_names(serve, tmp_path, monkeypatch, capsys):
    import importlib.util
    import sys
    from pathlib import Path
    where = importlib.util.spec_from_file_location("localhost_probe", Path(__file__).resolve().parents[1] / "scripts/localhost_probe.py")
    probe = importlib.util.module_from_spec(where)
    where.loader.exec_module(probe)
    monkeypatch.setattr(sys, "argv", ["probe", "--port", str(serve(V4).port), "--out", str(tmp_path / "out.json")])
    assert probe.main() == 0
    said = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert said["matches"] and [row["location"] for row in said["rows"]] == ["Local", "Local"]
