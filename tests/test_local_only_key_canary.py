"""Canary: a session key is never written to disk, and Local only leaves none in the turn.

One stubbed turn per provider kind (claude, gemini, nemotron, custom), with
Local only OFF and ON, inside an isolated HOME, data folder and temp folder:

* A distinctive fake key (CANARY) is put into the session the way the panel
  does it: the typed key in SessionKeys, bound with key_for + bind_provider,
  plus the TypeSafe session key and every provider key variable.
* The turn is the worker's own: ClaudeWorker.run() on the caller's thread
  (Qt stubbed, as tests/test_worker_tool_policy.py does). In ON the key a task
  already held before the switch is also replayed through _conversation_loop.
* Every network call is refused at the socket (connect, connect_ex,
  create_connection, getaddrinfo). OFF reaches the socket; ON may try only
  this machine (a local MCP or memory call), never another host.
* The writers a panel turn feeds then run on the turn's output: the saved chat,
  the parked chat (a previous boot's conversation), the session journal, the
  panel settings, the usage ledger (turns.jsonl, written by the worker), the
  JEV ledger folder, and the synapse log file (host and auth logs go there,
  level DEBUG here).

Every file under the isolated root is then scanned for the canary: zero hits
in both modes.

In ON, the objects the turn created or touched are walked (attributes, dict
and sequence items, function closures, weakrefs) for the canary: the
provider, its bound connection, the session keys, the worker, every key holder
the fix registers, the attempt records, and every request the turn built
(recorded at HTTPConnection.request, so a request freed before the walk is
still seen). OFF must build a request carrying the key (non-vacuity); ON must
build none for a host off this machine, and the key replay must be refused
for Local only on a live task scope.

The walk cannot reach, and this test does not claim:
- frames and tracebacks of calls that already returned;
- bytes inside C buffers (ssl, socket) and freed string memory, which Python
  never zeroes;
- os.environ, where the configured key is set by the artist;
- Houdini's hou.secure store;
- the router and daemon SDK clients and AtlasClient, which a panel turn does
  not create;
- the Qt panel itself and its ConnectionDialog (no Qt here; the panel's
  SessionKeys is exercised directly).

mutation_plan.py plants a write of the key into the turns.jsonl row; this
test must fail under it.
"""
from __future__ import annotations

import http.client
import logging
import os
import socket
import sys
import tempfile
import types
import weakref
from unittest.mock import MagicMock

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from synapse import model_access as ma  # noqa: E402
from synapse.jev import credentials as jev_credentials  # noqa: E402
from synapse.panel import connections as cn  # noqa: E402
from test_worker_tool_policy import claude_worker_module  # noqa: E402,F401

CANARY = "sk-canary-LOCALONLY-7f3c9e21-never-persist"
KEY_ENV = ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "NVIDIA_API_KEY",
           "TYPESAFE_API_KEY", "WLT_API_KEY")
CASES = [(mode, kind) for mode in ("off", "on") for kind in ("claude", "gemini", "nemotron", "custom")]


def _provider(kind):
    if kind == "claude":
        from synapse.panel.providers.anthropic_provider import AnthropicProvider
        return AnthropicProvider("claude-canary", 64)
    if kind == "gemini":
        from synapse.panel.providers.gemini_provider import GeminiProvider
        return GeminiProvider(model="gemini-3.5-flash", max_tokens=64)
    if kind == "nemotron":
        from synapse.panel.providers.nemotron_provider import NemotronProvider
        return NemotronProvider(model="nvidia/canary-remote", max_tokens=64)
    from synapse.panel.providers.custom_provider import CustomProvider
    return CustomProvider(base_url="https://llm.example.com/v1", model="canary-remote")


@pytest.fixture
def world(tmp_path, monkeypatch):
    """An isolated HOME, data folder, temp folder and log file; no network."""
    root = tmp_path / "world"
    home, data, tmp = root / "home", root / "data", root / "tmp"
    for folder in (home, data, tmp):
        folder.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("SYNAPSE_DATA_DIR", str(data))
    monkeypatch.setenv("SYNAPSE_USAGE_LEDGER", str(data / "usage" / "turns.jsonl"))
    monkeypatch.setenv("SYNAPSE_LOG_DIR", str(data / "logs"))
    monkeypatch.delenv("SYNAPSE_FILE_LOG", raising=False)
    monkeypatch.setenv("SYNAPSE_MODEL_POLICY", str(data / "rules" / "model_access.json"))
    monkeypatch.setenv("SYNAPSE_PANEL_SETTINGS", str(data / "panel_settings.json"))
    monkeypatch.setenv("SYNAPSE_JEV_LEDGER_DIR", str(data / "jev"))
    for name in ("NVIDIA_BASE_URL", "OLLAMA_HOST", "SYNAPSE_JEV"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SYNAPSE_ROOT", str(root / "no_env_root"))  # no <repo>/.env base URL
    for name in KEY_ENV:
        monkeypatch.setenv(name, CANARY)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp))

    tried = []   # hosts something tried to reach; every attempt is refused

    def host(address):
        return str(address[0]) if isinstance(address, tuple) and address else str(address)

    def refuse_connect(_sock, address, *_a, **_k):
        tried.append(host(address))
        raise OSError("canary test: the network is refused at the socket")

    def refuse_create(address, *_a, **_k):
        tried.append(host(address))
        raise OSError("canary test: the network is refused at the socket")

    def refuse_lookup(name, *_a, **_k):
        tried.append(str(name))
        raise socket.gaierror("canary test: no name lookups")
    monkeypatch.setattr(socket.socket, "connect", refuse_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse_connect)
    monkeypatch.setattr(socket, "create_connection", refuse_create)
    monkeypatch.setattr(socket, "getaddrinfo", refuse_lookup)

    # Every request a provider builds goes through HTTPConnection.request
    # (HTTPS inherits it). Record host, path and headers, then call through:
    # the socket refusal above ends it. Records outlive the request objects.
    requests = []
    original_request = http.client.HTTPConnection.request

    def recording_request(conn, method, url, body=None, headers=None, **kwargs):
        requests.append({"host": str(conn.host), "url": str(url),
                         "headers": {str(k): str(v) for k, v in dict(headers or {}).items()}})
        return original_request(conn, method, url, body=body, headers=headers or {}, **kwargs)
    monkeypatch.setattr(http.client.HTTPConnection, "request", recording_request)

    from synapse.core import logfile
    synapse_logger = logging.getLogger("synapse")
    level = synapse_logger.level
    logfile.reset_file_logging()
    log_path = logfile.ensure_file_logging()
    assert log_path and os.path.abspath(log_path).startswith(os.path.abspath(str(root)))
    logfile._handler.setLevel(logging.DEBUG)
    synapse_logger.setLevel(logging.DEBUG)
    jev_credentials.clear_session_key()
    try:
        yield SimpleWorld(root=root, data=data, rules=data / "rules" / "model_access.json",
                          tried=tried, requests=requests)
    finally:
        logfile.reset_file_logging()
        synapse_logger.setLevel(level)
        jev_credentials.clear_session_key()


class SimpleWorld:
    def __init__(self, **fields):
        self.__dict__.update(fields)


def _files_with_canary(root):
    needles = (CANARY.encode("utf-8"), CANARY.encode("utf-16-le"))
    hits, scanned = [], []
    for path in sorted(root.rglob("*")):
        if path.is_file():
            data = path.read_bytes()
            scanned.append(str(path.relative_to(root)))
            if any(needle in data for needle in needles):
                hits.append(str(path.relative_to(root)))
    return hits, scanned


def _holders(obj, where, out, seen, depth=0):
    """Paths under ``obj`` that hold the canary (see the module docstring)."""
    if depth > 9 or id(obj) in seen:
        return
    seen.add(id(obj))
    if isinstance(obj, str):
        if CANARY in obj:
            out.append(where)
        return
    if isinstance(obj, (bytes, bytearray, memoryview)):
        if CANARY.encode("utf-8") in bytes(obj):
            out.append(where)
        return
    if obj is None or isinstance(obj, (bool, int, float, complex, type, types.ModuleType)):
        return
    if isinstance(obj, weakref.ref):
        _holders(obj(), where + "()", out, seen, depth + 1)
        return
    if isinstance(obj, dict):
        for key, value in list(obj.items()):
            _holders(key, "%s{key}" % where, out, seen, depth + 1)
            _holders(value, "%s[%r]" % (where, key), out, seen, depth + 1)
        return
    if isinstance(obj, (list, tuple, set, frozenset)):
        for index, value in enumerate(list(obj)):
            _holders(value, "%s[%d]" % (where, index), out, seen, depth + 1)
        return
    if isinstance(obj, types.MethodType):
        _holders(obj.__func__, where + ".__func__", out, seen, depth + 1)
        return
    if isinstance(obj, types.FunctionType):
        for index, cell in enumerate(obj.__closure__ or ()):
            try:
                content = cell.cell_contents
            except ValueError:
                continue
            _holders(content, "%s.<closure %d>" % (where, index), out, seen, depth + 1)
        _holders(obj.__defaults__, where + ".__defaults__", out, seen, depth + 1)
        _holders(obj.__kwdefaults__, where + ".__kwdefaults__", out, seen, depth + 1)
        return
    try:
        attributes = vars(obj)
    except TypeError:
        attributes = {}
    for name, value in list(attributes.items()):
        _holders(value, "%s.%s" % (where, name), out, seen, depth + 1)
    for cls in type(obj).__mro__:
        for name in getattr(cls, "__slots__", ()) or ():
            try:
                value = object.__getattribute__(obj, name)
            except Exception:  # noqa: BLE001 -- an unset slot
                continue
            _holders(value, "%s.%s" % (where, name), out, seen, depth + 1)


LOOPBACK = ("127.0.0.1", "::1", "localhost")


@pytest.mark.parametrize("mode,kind", CASES, ids=["%s-%s" % case for case in CASES])
def test_canary_never_reaches_disk(mode, kind, world, claude_worker_module):
    cw = claude_worker_module

    # The session, as the panel builds it, with a saved permission so Local
    # only OFF really reaches the network (refused at the socket).
    provider = _provider(kind)
    spec = cn.provider_spec(provider)
    ma.save_policy("ask", (spec,), path=world.rules)
    session_keys = cn.SessionKeys({(spec.provider, spec.endpoint): CANARY})
    connection = cn.bind_provider(provider, key=cn.key_for(provider, session_keys))
    jev_credentials.set_session_key(CANARY)
    assert provider.resolve_key() == CANARY, "the session must hold the canary before the turn"
    if mode == "on":
        ma.set_local_only(True)

    def new_worker():
        provider._model_scope = None   # a fresh task scope, as a new send captures
        made = cw.ClaudeWorker([{"role": "user", "content": "Make a sphere in /obj."}],
                               system_prompt="You build Houdini scenes.", provider=provider)
        for signal in ("stream_error", "stream_done", "token_received", "tool_status",
                       "tool_requested", "render_receipt", "integrity_updated"):
            setattr(made, signal, MagicMock())
        return made

    worker = new_worker()
    worker.run()
    errors = [str(call.args[0]) for call in worker.stream_error.emit.call_args_list if call.args]
    if mode == "on":
        # A key a task read before the switch, replayed on a live task scope:
        # the send must be refused by Local only, not by a dead scope.
        replay = new_worker()
        refusal = None
        try:
            replay._conversation_loop(CANARY)
        except Exception as exc:  # noqa: BLE001 -- the refusal is the expected end
            refusal = str(exc)
            del exc  # a traceback would keep the frame (and the key) alive
        assert refusal and "Local only is active" in refusal, refusal
        errors.append(refusal)

    # The writers a panel turn feeds, run on this turn's output.
    from synapse.server import session_store
    from synapse.panel.session_journal import SessionJournal
    from synapse.panel import settings as pset
    chat = str(world.data / "chats" / "conversation.json")
    messages = worker.get_messages()
    assert session_store.save_conversation(messages, path=chat, token="earlier-boot")
    _, scope = session_store.load_conversation_scoped(path=chat, token="this-boot")
    assert scope == "previous_parked"
    assert session_store.save_conversation(messages, path=chat, token="this-boot")
    journal = SessionJournal(log_dir=str(world.data / "journal"))
    journal.log_command("/send", "Make a sphere in /obj.")
    for text in errors:
        journal.log_event("stream_error", text)
    settings = pset.load_settings()
    settings["provider"] = spec.provider
    pset.save_settings(settings)
    try:
        from synapse.host import auth
        auth.get_anthropic_api_key()   # its "key loaded from" line goes to the log file
    except Exception:  # noqa: BLE001 -- the log line, not the key, is the point
        pass
    logging.getLogger("synapse").debug("canary turn finished: %s", errors)

    ledger = world.data / "usage" / "turns.jsonl"
    assert ledger.is_file() and ledger.read_text(encoding="utf-8").strip(), \
        "the worker wrote no usage row, so the turn did not run"
    if mode == "off":
        sent = [r for r in world.requests
                if r["host"] not in LOOPBACK and any(CANARY in v for v in r["headers"].values())]
        assert sent, "Local only OFF: the turn must build a request carrying the key: %s" % world.requests

    hits, scanned = _files_with_canary(world.root)
    assert hits == [], "the key reached disk in %s (scanned %s)" % (hits, scanned)

    if mode == "on":
        off_machine = [h for h in world.tried if h not in LOOPBACK]
        assert off_machine == [], "Local only ON: a host off this machine was tried: %s" % off_machine
        built = [r for r in world.requests if r["host"] not in LOOPBACK]
        assert built == [], "Local only ON: a request was built for %s" % built
        roots = {
            "provider": provider, "connection": connection, "session_keys": session_keys,
            "worker": worker, "replay": replay, "errors": errors,
            "attempt_records": ma.recent_attempts(), "key_holders": list(cn._KEY_HOLDERS.refs),
            "jev_session_key": jev_credentials.session_key(), "requests": world.requests,
        }
        found, seen = [], set()
        for name, value in roots.items():
            _holders(value, name, found, seen)
        assert found == [], "Local only ON: the canary is still held at %s" % found
