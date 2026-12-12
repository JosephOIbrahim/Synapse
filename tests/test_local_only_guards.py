"""Local only stops every outbound path at its call site (2026-12-12 audit R1-R6, B8/B9).

Each path is tested twice: with Local only on, the network function is patched
to fail the test if it is called and the plain refusal is returned; with Local
only off, the original call happens with the original arguments.

Rules live in a temp file named by SYNAPSE_MODEL_POLICY; no real settings file
is read or written.
"""
from __future__ import annotations

import json
import sys
import types

import pytest

from synapse import model_access as ma
from synapse.panel import connections as cn
from synapse.panel.connections import ConnectionSpec


@pytest.fixture(autouse=True)
def _policy(tmp_path, monkeypatch):
    path = tmp_path / "model_access.json"
    monkeypatch.setenv("SYNAPSE_MODEL_POLICY", str(path))
    monkeypatch.setenv("SYNAPSE_PANEL_SETTINGS", str(tmp_path / "panel_settings.json"))
    return path


def _set_mode(path, mode):
    path.write_text(json.dumps({"version": 1, "mode": mode, "approved_models": []}), encoding="utf-8")


@pytest.fixture
def local_only(_policy):
    _set_mode(_policy, "local_only")


@pytest.fixture
def ask(_policy):
    _set_mode(_policy, "ask")


def _forbidden(*_a, **_k):
    raise AssertionError("Local only is on: no request may be sent")


# --------------------------------------------------------------------------- helper


def test_helper_loopback_and_mode(local_only):
    assert ma.local_only_active() is True
    for target in ("http://127.0.0.1:11434", "http://127.5.6.7", "http://localhost:8080/v1",
                   "http://[::1]:11434", "localhost", "::1", "127.0.0.1"):
        assert ma.local_only_refusal(target) is None, target
    assert ma.local_only_refusal("https://api.anthropic.com/v1/models") == (
        "Local only is on, so SYNAPSE did not contact api.anthropic.com.")
    # A name that merely looks local is not resolved and not trusted.
    assert ma.local_only_refusal("http://localhost.example.com") is not None
    assert ma.local_only_refusal("http://192.168.1.20:11434") is not None


def test_helper_off_and_unreadable(_policy):
    assert ma.local_only_active() is False            # missing rules = ask
    assert ma.local_only_refusal("https://api.anthropic.com") is None
    _policy.write_text("{not json", encoding="utf-8")  # unreadable rules fail closed
    assert ma.local_only_active() is True


# --------------------------------------------------------------------------- R1


CLOUD = ConnectionSpec("claude", "claude-x", "https://api.anthropic.com/v1/messages")


def test_r1_check_refuses_cloud_under_local_only(local_only, monkeypatch):
    monkeypatch.setattr(cn, "_get_json", _forbidden)
    monkeypatch.setattr("synapse.panel.providers.metadata_probes.http.client.HTTPSConnection", _forbidden)
    result = cn.check_connection(CLOUD, "sk-secret")
    assert result.ok is False and result.unreachable is False
    assert result.message == "Local only is on, so SYNAPSE did not contact api.anthropic.com."
    assert "sk-secret" not in result.message


def test_r1_check_refuses_remote_ollama_and_custom(local_only, monkeypatch):
    monkeypatch.setattr(cn, "_get_json", _forbidden)
    for spec in (ConnectionSpec("ollama", "m", "http://10.0.0.5:11434/v1/chat/completions"),
                 ConnectionSpec("custom", "m", "https://llm.example.com/v1/chat/completions"),
                 ConnectionSpec("gemini", "g", "https://generativelanguage.googleapis.com/v1beta/models")):
        result = cn.check_connection(spec, "k")
        assert result.ok is False and result.message.startswith("Local only is on, so SYNAPSE did not contact ")


def test_r1_check_loopback_still_runs_under_local_only(local_only, monkeypatch):
    calls = []

    def fake(endpoint, path, headers, timeout=3.0):
        calls.append((endpoint, path))
        return {"models": [{"name": "m"}]}
    monkeypatch.setattr(cn, "_get_json", fake)
    monkeypatch.setattr(cn, "_show_json", lambda spec, headers, timeout=3.0: {})
    spec = ConnectionSpec("ollama", "m", "http://127.0.0.1:11434/v1/chat/completions")
    assert cn.check_connection(spec, None).ok is True
    assert calls == [("http://127.0.0.1:11434/v1/chat/completions", "/api/tags")]


def test_r1_check_off_sends_as_before(ask, monkeypatch):
    calls = []

    def fake(endpoint, path, headers, timeout=3.0):
        calls.append((endpoint, path, dict(headers)))
        return {"data": [{"id": "claude-x"}]}
    monkeypatch.setattr(cn, "_get_json", fake)
    assert cn.check_connection(CLOUD, "sk-secret").ok is True
    assert calls == [("https://api.anthropic.com/v1/messages", "/v1/models?limit=1000",
                      {"x-api-key": "sk-secret", "anthropic-version": "2023-06-01"})]


# --------------------------------------------------------------------------- R2


def test_r2_remote_ollama_discovery_refused(local_only, monkeypatch):
    monkeypatch.setattr(cn, "_get_json", _forbidden)
    with pytest.raises(cn.MetadataError) as info:
        cn.list_ollama_models("http://192.168.1.20:11434/v1/chat/completions")
    assert info.value.reason == "local_only"
    assert str(info.value) == "Local only is on, so SYNAPSE did not contact 192.168.1.20."


def test_r2_loopback_discovery_runs_under_local_only(local_only, monkeypatch):
    monkeypatch.setattr(cn, "_get_json", lambda e, p, h, timeout=3.0: {"models": [{"name": "a"}]})
    assert cn.list_ollama_models("http://localhost:11434/v1/chat/completions") == ("a",)


def test_r2_remote_discovery_off_runs_as_before(ask, monkeypatch):
    calls = []

    def fake(endpoint, path, headers, timeout=3.0):
        calls.append((endpoint, path, headers, timeout))
        return {"models": [{"name": "a"}]}
    monkeypatch.setattr(cn, "_get_json", fake)
    assert cn.list_ollama_models("http://192.168.1.20:11434/v1/chat/completions") == ("a",)
    assert calls == [("http://192.168.1.20:11434/v1/chat/completions", "/api/tags", {}, 2.0)]


# --------------------------------------------------------------------------- R3/R4


class _Opener:
    def __init__(self, payloads=()):
        self.urls = []
        self._payloads = list(payloads)

    def open(self, req, timeout=None):
        self.urls.append(req.full_url)
        import io
        body = self._payloads.pop(0)

        class _R(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        return _R(body)


def _atlas(opener):
    from synapse.worldlabs.client import AtlasClient
    return AtlasClient("wlt-key", opener=opener, saved_key=lambda: "")


def test_r3_atlas_request_refused(local_only):
    from synapse.worldlabs.client import WorldLabsError

    class _NoOpen:
        def open(self, *a, **k):
            raise AssertionError("Local only is on: Atlas must not be contacted")
    with pytest.raises(WorldLabsError) as info:
        _atlas(_NoOpen()).check_connection()
    assert str(info.value) == "Local only is on, so SYNAPSE did not contact api.atlas.worldlabs.ai."


def test_r3_atlas_request_off_runs_as_before(ask):
    opener = _Opener([json.dumps({"operations": []}).encode()])
    assert _atlas(opener).check_connection() == {"connected": True, "operations": []}
    assert opener.urls == ["https://api.atlas.worldlabs.ai/api/v2/operations?"
                           "task=posedImages2Splats&status=SUCCEEDED&pageSize=20"]


_OPERATION = {"id": "op1", "done": True, "metadata": {"task": "posedImages2Splats"}}
_SIGNED = "https://storage.example-cdn.com/splat.spz?sig=SECRET"


def _stub_reads(monkeypatch, client):
    from synapse.worldlabs import client as wl
    monkeypatch.setattr(client, "get_operation", lambda ref: dict(_OPERATION))
    monkeypatch.setattr(client, "read_url", lambda asset_id: _SIGNED)
    monkeypatch.setattr(wl, "splat_outputs",
                        lambda op: [{"label": "refined", "count": 1, "asset": {"assetId": "a1"}}])


def test_r4_signed_download_refused(local_only, monkeypatch, tmp_path):
    from synapse.worldlabs.client import WorldLabsError

    class _NoOpen:
        def open(self, *a, **k):
            raise AssertionError("Local only is on: the asset host must not be contacted")
    client = _atlas(_NoOpen())
    _stub_reads(monkeypatch, client)
    with pytest.raises(WorldLabsError) as info:
        client.prepare_import("op1", tmp_path)
    assert str(info.value) == "Local only is on, so SYNAPSE did not contact storage.example-cdn.com."
    assert "SECRET" not in str(info.value)
    assert not (tmp_path / "atlas").exists()


def test_r4_signed_download_off_runs_as_before(ask, monkeypatch, tmp_path):
    from synapse.worldlabs import spz
    opener = _Opener([b"SPZDATA"])
    client = _atlas(opener)
    _stub_reads(monkeypatch, client)
    monkeypatch.setattr(spz, "convert_to_ply",
                        lambda path, cache: {"path": str(path), "metadata": {}})
    result = client.prepare_import("op1", tmp_path)
    assert opener.urls == [_SIGNED]
    assert result["operation_id"] == "op1"


# --------------------------------------------------------------------------- R5, R2 message (Qt, isolated)

_QT_SCRIPT = r'''
import json, sys, types
from unittest.mock import MagicMock
from urllib.parse import urlsplit
core, widgets, gui = MagicMock(), MagicMock(), MagicMock()
core.QObject = type("QObject", (object,), {"__init__": lambda self, *a, **k: None})
widgets.QTextBrowser = type("QTextBrowser", (object,), {"__init__": lambda self, *a, **k: None})
core.Signal = lambda *a, **k: MagicMock()
core.Slot = lambda *a, **k: (lambda fn: fn)
pyside = types.ModuleType("PySide6")
pyside.QtCore, pyside.QtWidgets, pyside.QtGui = core, widgets, gui
sys.modules.update({"PySide6": pyside, "PySide6.QtCore": core,
                    "PySide6.QtWidgets": widgets, "PySide6.QtGui": gui})
out = {}

from synapse.panel import chat_display as cd
class QUrl:
    def __init__(self, s): self.s, self.p = s, urlsplit(s)
    def toString(self): return self.s
    def isValid(self): return True
    def scheme(self): return self.p.scheme
    def host(self): return self.p.hostname or ""
    def userInfo(self): return ""
opened = []
cd.QtCore = types.SimpleNamespace(QUrl=QUrl)
cd.QtGui = types.SimpleNamespace(QDesktopServices=types.SimpleNamespace(openUrl=lambda u: opened.append(u.s)))
shown = []
me = types.SimpleNamespace(append_system_message=shown.append)
for link in sys.argv[1:]:
    cd.ChatDisplay._on_anchor_clicked(me, QUrl(link))
out["opened"], out["shown"] = opened, shown

from synapse.panel import model_discovery as md
from synapse.panel import connections as cn
d = object.__new__(md.OllamaDiscovery)
endpoint = "http://192.168.1.20:11434/v1/chat/completions"
class Done:
    def done(self): return True
    def result(self): return cn.list_ollama_models(endpoint)
cn._get_json = lambda e, p, h, timeout=3.0: {"models": [{"name": "a"}]}
d.closed, d._future, d._request, d._refresh_queued = False, Done(), (endpoint, 1), False
d._timer, d.changed, d._revision = MagicMock(), MagicMock(), 1
d._endpoint, d._names, d._error, d._stopped = endpoint, None, False, ""
d._current = lambda: endpoint
d._poll()
out["discovery"] = d.message()
print("RESULT" + json.dumps(out))
'''


def _run_qt_script(tmp_path, links):
    import os
    import subprocess
    from pathlib import Path
    script = tmp_path / "qt_script.py"
    script.write_text(_QT_SCRIPT, encoding="utf-8")
    root = Path(__file__).resolve().parent.parent
    env = dict(os.environ, PYTHONPATH=str(root / "python"))
    proc = subprocess.run([sys.executable, "-B", str(script), *links], capture_output=True,
                          text=True, env=env, timeout=120, cwd=str(tmp_path))
    assert proc.returncode == 0, proc.stderr[-3000:]
    line = [ln for ln in proc.stdout.splitlines() if ln.startswith("RESULT")][-1]
    return json.loads(line[len("RESULT"):])


def test_r5_link_refused_and_discovery_says_why(local_only, tmp_path):
    out = _run_qt_script(tmp_path, ["https://www.sidefx.com/docs/", "http://127.0.0.1:8000/x"])
    assert out["opened"] == ["http://127.0.0.1:8000/x"]
    assert out["shown"] == ["Local only is on, so SYNAPSE did not contact www.sidefx.com."]
    assert out["discovery"] == "Local only is on, so SYNAPSE did not contact 192.168.1.20."


def test_r5_link_off_opens_as_before(ask, tmp_path):
    out = _run_qt_script(tmp_path, ["https://www.sidefx.com/docs/"])
    assert out["opened"] == ["https://www.sidefx.com/docs/"]
    assert out["shown"] == []
    assert out["discovery"] == ""          # listed: no message, as before


# --------------------------------------------------------------------------- R6


class _FakeST:
    calls = []
    cached = True

    def __init__(self, name, **kwargs):
        _FakeST.calls.append((name, kwargs))
        if kwargs.get("local_files_only") and not _FakeST.cached:
            raise OSError("not in cache")

    def get_sentence_embedding_dimension(self):
        return 3


@pytest.fixture
def fake_st(monkeypatch):
    mod = types.ModuleType("sentence_transformers")
    mod.SentenceTransformer = _FakeST
    monkeypatch.setitem(sys.modules, "sentence_transformers", mod)
    _FakeST.calls.clear()
    _FakeST.cached = True
    return _FakeST


def _scout_index(tmp_path):
    d = tmp_path / "semantic_index"
    d.mkdir()
    (d / "manifest.json").write_text(json.dumps({"embedder": "sentence-transformers",
                                                 "model": "all-MiniLM-L6-v2"}), encoding="utf-8")
    return d


def test_r6_scout_not_cached_never_downloads(local_only, fake_st, tmp_path):
    from synapse.cognitive.tools import scout
    fake_st.cached = False
    scout._WARN.clear()
    assert scout._load_embedder(_scout_index(tmp_path)) is None
    assert fake_st.calls == [("all-MiniLM-L6-v2", {"local_files_only": True})]
    assert scout._WARN == ["semantic path disabled: the scout embedder model is not cached; "
                           "Local only is on, so it was not downloaded."]


def test_r6_scout_cached_loads_offline(local_only, fake_st, tmp_path):
    from synapse.cognitive.tools import scout
    emb = scout._load_embedder(_scout_index(tmp_path))
    assert emb is not None and emb.dim == 3
    assert fake_st.calls == [("all-MiniLM-L6-v2", {"local_files_only": True})]


def test_r6_scout_off_loads_as_before(ask, fake_st, tmp_path):
    from synapse.cognitive.tools import scout
    assert scout._load_embedder(_scout_index(tmp_path)).dim == 3
    assert fake_st.calls == [("all-MiniLM-L6-v2", {})]


def test_r6_ingest_not_cached_stays_lexical(local_only, fake_st, tmp_path):
    pytest.importorskip("numpy")
    from synapse.cognitive.tools import scout_ingest
    fake_st.cached = False
    entries = [{"id": "n1", "context": "sop", "searchable_text": "box"}]
    assert scout_ingest._build_node_semantic_index(entries, tmp_path / "nodes", tmp_path) is None
    assert fake_st.calls == [("all-MiniLM-L6-v2", {"device": "cpu", "local_files_only": True})]
    assert not (tmp_path / "nodes").exists()


def test_r6_ingest_off_calls_as_before(ask, fake_st, tmp_path):
    pytest.importorskip("numpy")
    from synapse.cognitive.tools import scout_ingest
    entries = [{"id": "n1", "context": "sop", "searchable_text": "box"}]
    with pytest.raises(Exception):
        # The fake has no encode(); reaching it proves the original call was made.
        scout_ingest._build_node_semantic_index(entries, tmp_path / "nodes", tmp_path)
    assert fake_st.calls == [("all-MiniLM-L6-v2", {"device": "cpu"})]


# --------------------------------------------------------------------------- B8/B9


class _Conn:
    log = []

    def __init__(self, host, timeout=None, context=None):
        self.host = host

    def request(self, method, path, body=None, headers=None):
        _Conn.log.append((self.host, method, path))

    def getresponse(self):
        import io
        r = io.BytesIO(json.dumps({"inputTokenLimit": 12345}).encode())
        r.status = 200
        return r

    def close(self):
        pass


@pytest.fixture
def conns(monkeypatch):
    import http.client
    _Conn.log.clear()
    monkeypatch.setattr(http.client, "HTTPSConnection", _Conn)
    monkeypatch.setattr(http.client, "HTTPConnection", _Conn)
    return _Conn.log


def _gemini():
    from synapse.panel.providers.gemini_provider import GeminiProvider
    prov = GeminiProvider(model="gemini-3.5-flash", max_tokens=4)
    prov.resolve_key = lambda: "g-key"
    return prov


def test_b8_gemini_window_read_skipped(local_only, conns):
    from synapse.panel.providers import model_facts
    prov = _gemini()
    assert prov._context_facts() == model_facts.context_window("gemini", "gemini-3.5-flash")
    assert conns == []


def test_b8_gemini_window_read_off_as_before(ask, conns):
    assert _gemini()._context_facts() == (12345, "gemini models.get")
    assert conns == [("generativelanguage.googleapis.com", "GET", "/v1beta/models/gemini-3.5-flash")]


def test_b9_remote_ollama_window_read_skipped(local_only, conns, monkeypatch):
    from synapse.panel.providers.ollama_provider import OllamaProvider
    monkeypatch.setenv("OLLAMA_HOST", "http://10.0.0.5:11434")
    assert OllamaProvider(model="m", max_tokens=4)._context_facts() is None
    assert conns == []


def test_b9_loopback_ollama_window_read_still_runs(local_only, conns, monkeypatch):
    from synapse.panel.providers.ollama_provider import OllamaProvider
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11434")
    OllamaProvider(model="m", max_tokens=4)._context_facts()
    assert conns[0] == ("127.0.0.1:11434", "POST", "/api/show")


def test_b9_remote_ollama_window_read_off_as_before(ask, conns, monkeypatch):
    from synapse.panel.providers.ollama_provider import OllamaProvider
    monkeypatch.setenv("OLLAMA_HOST", "http://10.0.0.5:11434")
    OllamaProvider(model="m", max_tokens=4)._context_facts()
    assert conns[0] == ("10.0.0.5:11434", "POST", "/api/show")


def test_deeply_nested_rules_fail_closed_with_the_rules_message(tmp_path, monkeypatch):
    """Breaker S1/S2 (12-12): a rules file nested past the recursion limit
    must refuse (not raise), and the refusal names the rules error, not
    'Local only is on' -- the artist never turned it on."""
    from synapse import model_access as ma
    rules = tmp_path / "model_access.json"
    rules.write_bytes(b"[" * 60000)
    monkeypatch.setenv("SYNAPSE_MODEL_POLICY", str(rules))
    assert ma.local_only_active() is True
    text = ma.local_only_refusal("https://api.example.com/v1")
    assert text and "could not be read" in text and "Local only is on" not in text


def test_unreadable_rules_say_so_in_the_refusal(tmp_path, monkeypatch):
    from synapse import model_access as ma
    rules = tmp_path / "model_access.json"
    rules.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("SYNAPSE_MODEL_POLICY", str(rules))
    text = ma.local_only_refusal("https://api.example.com/v1")
    assert "could not be read" in text and "api.example.com" in text
    assert ma.local_only_refusal("http://127.0.0.1:18442/v1") is None
