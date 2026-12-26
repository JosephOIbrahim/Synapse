"""Model metadata reaches the artist's selectors without switching or sending."""
import threading
import time

import pytest

from synapse.panel import connections as cn

try:
    from PySide6 import QtCore, QtWidgets
except ImportError:
    QtCore = QtWidgets = None

pytestmark = pytest.mark.skipif(
    QtWidgets is None or not isinstance(getattr(QtWidgets, "QApplication", None), type),
    reason="Requires native Qt",
)


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("SYNAPSE_PANEL_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11434")
    monkeypatch.setattr(cn, "check_connection", lambda *a, **k: pytest.fail("Discovery is not a connection grant"))
    from synapse.server import session_store, freeze_chain
    monkeypatch.setattr(session_store, "_resolve_store_dir", lambda: str(tmp_path / "conversation"))
    yield QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    freeze_chain.shutdown_freeze_chain()


def settle(app, predicate):
    deadline = time.monotonic() + 3
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.005)
    assert predicate(), "Discovery did not settle"
    app.processEvents()


def test_discovery_reaches_picker_and_dialog_without_switching(app, monkeypatch):
    from synapse.panel.synapse_panel import SynapsePanel
    from synapse.panel.connection_dialog import ConnectionDialog
    names = ("artist-model:small", "artist-model:large", "relay-model:cloud")
    calls = []
    def fetch(endpoint):
        calls.append(threading.current_thread())
        return names
    monkeypatch.setattr(cn, "list_ollama_models", fetch, raising=False)
    p = SynapsePanel()
    d = None
    try:
        before = (p._provider_id, p._active_model(), list(p._messages), dict(p._connection_facts))
        discovery = p._get_ollama_discovery()
        discovery.refresh()
        settle(app, lambda: discovery.names() == names)
        assert [mid for mid, _ in p._provider_model_rows("ollama")] == list(names)
        d = ConnectionDialog(p, provider_id="ollama", models={"ollama": "artist-model:small"},
                             discovery=discovery)
        settle(app, lambda: all(d.model.findText(name) >= 0 for name in names))
        assert d.model.currentText() == "artist-model:small"
        assert not d.use.isEnabled()
        assert (p._provider_id, p._active_model(), p._messages, p._connection_facts) == before
        assert calls and all(thread is not threading.main_thread() for thread in calls)
        from synapse.panel.model_picker import ROW
        picker = p._build_model_picker()
        actual = [picker.list.item(i).data(ROW) for i in range(picker.list.count())]
        assert [row["model"] for row in actual if row["kind"] == "model" and row["provider"] == "ollama"] == list(names)
        picker.close()
    finally:
        if d is not None:
            d.reject()
        p.close()


def test_refresh_replaces_removed_models_and_empty_is_success(app, monkeypatch):
    from synapse.panel.model_discovery import OllamaDiscovery
    replies = iter([("a", "b"), ("b", "c"), (), RuntimeError("private service details")])
    def fetch(endpoint):
        result = next(replies)
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(cn, "list_ollama_models", fetch)
    discovery = OllamaDiscovery()
    try:
        for expected in (("a", "b"), ("b", "c"), ()):
            discovery.refresh()
            settle(app, lambda: not discovery.loading)
            assert discovery.names() == expected
        assert "No models" in discovery.message()
        discovery.refresh()
        settle(app, lambda: not discovery.loading)
        assert discovery.names() == ()
        assert "unavailable" in discovery.message().lower()
        assert "private" not in discovery.message()
    finally:
        discovery.close()


@pytest.mark.parametrize("return_to_first", [False, True])
def test_endpoint_switch_discards_inflight_results_and_coalesces(app, monkeypatch, return_to_first):
    from synapse.panel.model_discovery import OllamaDiscovery
    entered, release = threading.Event(), threading.Event()
    calls = []
    def fetch(endpoint):
        calls.append(endpoint)
        if len(calls) == 1:
            entered.set()
            assert release.wait(2)
            return ("old-server-model",)
        return ("new-server-model",)
    monkeypatch.setattr(cn, "list_ollama_models", fetch)
    discovery = OllamaDiscovery()
    try:
        discovery.refresh()
        settle(app, entered.is_set)
        for _ in range(3):
            discovery.refresh()
        assert len(calls) == 1
        monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11435")
        discovery.refresh()
        assert discovery.names() is None
        if return_to_first:
            monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11434")
            discovery.refresh()
        release.set()
        settle(app, lambda: discovery.names() == ("new-server-model",))
        assert len(calls) == 2
        assert (calls[0] == calls[1]) is return_to_first
    finally:
        release.set()
        discovery.close()


def test_closing_parent_during_discovery_never_calls_deleted_qt(app, monkeypatch):
    from synapse.panel.model_discovery import OllamaDiscovery
    entered, release, completed = threading.Event(), threading.Event(), threading.Event()
    def fetch(endpoint):
        entered.set()
        assert release.wait(2)
        completed.set()
        return ("late",)
    monkeypatch.setattr(cn, "list_ollama_models", fetch)
    parent = QtWidgets.QWidget()
    discovery = OllamaDiscovery(parent)
    deliveries = []
    discovery.changed.connect(lambda: deliveries.append(1))
    try:
        discovery.refresh()
        settle(app, entered.is_set)
        deliveries.clear()
        parent.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        release.set()
        settle(app, completed.is_set)
        assert not deliveries
    finally:
        release.set()


def test_setup_publishes_full_list_even_when_selected_model_is_missing(app, monkeypatch):
    from synapse.panel.synapse_panel import SynapsePanel
    from synapse.panel.connection_dialog import ConnectionDialog
    names = ("available-one", "available-two")
    monkeypatch.setattr(cn, "list_ollama_models", lambda endpoint: names)
    monkeypatch.setattr(cn, "check_connection", lambda *a: cn.ConnectionCheck(False, "Model not listed", names))
    p = SynapsePanel()
    discovery = p._get_ollama_discovery()
    d = ConnectionDialog(p, provider_id="ollama", models={"ollama": "missing"}, discovery=discovery)
    try:
        d._check()
        settle(app, lambda: d._future is None)
        assert d.model.currentText() == "missing"
        assert not d.use.isEnabled()
        assert [mid for mid, _ in p._provider_model_rows("ollama")] == list(names)
        assert not p._connection_facts
        d.reject()
        d = ConnectionDialog(p, provider_id="ollama", models={"ollama": "missing"}, discovery=discovery)
        assert all(d.model.findText(name) >= 0 for name in names)
        assert not d.use.isEnabled()
    finally:
        d.reject()
        p.close()


def test_checked_rows_do_not_leak_between_ollama_endpoints(app):
    from synapse.panel.synapse_panel import SynapsePanel
    p = SynapsePanel()
    try:
        here = cn.ConnectionSpec("ollama", "here", "http://127.0.0.1:11434/v1/chat/completions")
        elsewhere = cn.ConnectionSpec("ollama", "elsewhere", "http://127.0.0.1:11435/v1/chat/completions")
        p._connection_facts = {here: cn.ConnectionFacts(here), elsewhere: cn.ConnectionFacts(elsewhere)}
        ids = [mid for mid, _ in p._provider_model_rows("ollama")]
        assert "here" in ids and "elsewhere" not in ids
        p._provider_id = "ollama"
        p._model_by_provider["ollama"] = "artist-saved-choice"
        p._get_ollama_discovery().remember(here.endpoint, ())
        assert p._model_menu_items() == [("artist-saved-choice", "Artist Saved Choice", True)]
    finally:
        p.close()


@pytest.mark.parametrize("menu_method", ["_open_model_menu", "_open_author_menu"])
def test_menu_cleanup_survives_parent_deletion(app, monkeypatch, menu_method):
    from synapse.panel.synapse_panel import SynapsePanel
    entered, release = threading.Event(), threading.Event()
    def fetch(endpoint):
        entered.set()
        assert release.wait(2)
        return ("late",)
    monkeypatch.setattr(cn, "list_ollama_models", fetch)
    p = SynapsePanel()
    p._provider_id = "ollama"
    discovery = p._get_ollama_discovery()
    discovery.refresh()
    settle(app, entered.is_set)
    def delete_parent():
        p.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
    QtCore.QTimer.singleShot(10, delete_parent)
    try:
        getattr(p, menu_method)()
        from shiboken6 import isValid
        settle(app, lambda: not isValid(p))
    finally:
        release.set()


_REAL_CHECK = cn.check_connection      # the app fixture puts a stop in its place


def _local(name, **details):
    return {"name": name, "size": 5_000_000_000, "details": dict({"format": "gguf"}, **details)}


CLOUD = [{"name": "glm-5:cloud", "size": 400, "remote_host": "https://ollama.com:443"},
         {"name": "big-coder:480b-cloud", "size": 400, "remote_host": "https://ollama.com:443"},
         {"name": "renamed-relay:latest", "size": 400, "remote_host": "https://ollama.com:443"}]


@pytest.mark.parametrize("rows, saved, shown", [
    (CLOUD + [_local("small:8b"), _local("other:4b")], "", "small:8b"),
    ([_local("nomic-embed-text:latest"), _local("minilm:latest", family="bert"), _local("small:8b")], "", "small:8b"),
    (CLOUD, "", ""),
    ([], "", ""),
    ([_local("small:8b")], "glm-5:cloud", "glm-5:cloud"),      # a saved choice stays, whatever it is
    ([_local("small:8b")], "removed:7b", "removed:7b"),
])
def test_a_first_ollama_setup_starts_from_an_installed_model(app, monkeypatch, rows, saved, shown):
    from synapse.panel.connection_dialog import ConnectionDialog
    monkeypatch.setattr(cn, "_get_json", lambda *a, **k: {"models": rows})
    dialog = ConnectionDialog(provider_id="ollama", models={"ollama": saved})
    try:
        assert dialog.model.currentText() == saved          # nothing is guessed before Ollama answers
        settle(app, lambda: not dialog._discovery.loading)
        assert dialog.model.currentText() == shown
        assert not dialog.use.isEnabled()
        said = dialog.status.text()
        assert ("ollama pull" in said) is (not shown)
        if shown:
            assert "Service: http://127.0.0.1:11434" in dialog.destination.text()
    finally:
        dialog.reject()


def test_ollama_with_no_model_chosen_never_becomes_a_cloud_model(app):
    from synapse.panel.synapse_panel import SynapsePanel
    p = SynapsePanel()
    try:
        p._set_provider("ollama")
        assert p._active_model() == ""
        assert "Choose a model in Connect models." in p._chat.toPlainText()
        with pytest.raises(ValueError, match="Choose a model"):
            p._prepare_connection()
        p._set_provider("claude")
        p._chat.clear()
        p._pick_engine_model("ollama", "small:8b")
        assert p._prepare_connection().spec.model == "small:8b"
        assert "Choose a model" not in p._chat.toPlainText()
    finally:
        p.close()


@pytest.mark.parametrize("show, usable", [
    ({"capabilities": ["completion"]}, False),
    ({"capabilities": ["embedding"]}, False),
    ({"capabilities": ["completion", "tools"]}, True),
    ({}, True),                                                 # an older Ollama says nothing about it
    (cn.MetadataError("no details"), True),
])
def test_check_refuses_an_ollama_model_that_reports_no_tools(app, monkeypatch, show, usable):
    from synapse.panel.connection_dialog import ConnectionDialog

    def details(spec, headers, timeout=3.0):
        if isinstance(show, Exception):
            raise show
        return show
    monkeypatch.setattr(cn, "check_connection", _REAL_CHECK)
    monkeypatch.setattr(cn, "_get_json", lambda *a, **k: {"models": [_local("small:2b")]})
    monkeypatch.setattr(cn, "_show_json", details)
    dialog = ConnectionDialog(provider_id="ollama", models={"ollama": "small:2b"})
    try:
        settle(app, lambda: not dialog._discovery.loading)
        dialog._check()
        settle(app, lambda: dialog._future is None)
        assert dialog.use.isEnabled() is usable
        said = dialog.status.text()
        assert ("can't use tools" in said and "Choose a model that can" in said) is (not usable)
        dialog._use()
        assert (dialog.selection is not None) is usable
    finally:
        dialog.reject()


def test_a_custom_server_that_reports_no_tools_is_not_refused():
    # A llama.cpp template's report is no proof, and other services use other words.
    import time as clock
    spec = cn.ConnectionSpec("custom", "m", "http://127.0.0.1:8080/v1/chat/completions")
    for metadata in ({"llama_props": {"chat_template_caps": {"supports_tools": False}}},
                     {"capabilities": ["tool_use"]}, {}):
        assert cn.no_tools_reason(cn.ConnectionFacts(spec, metadata, clock.time())) == ""


def test_an_ollama_model_picked_without_a_check_is_refused_with_the_same_reason():
    import time as clock
    from synapse.panel.model_routing import choose_route
    spec = cn.ConnectionSpec("ollama", "small:2b", "http://127.0.0.1:11434/v1/chat/completions")
    facts = cn.ConnectionFacts(spec, {"show": {"capabilities": ["completion"]}}, clock.time())
    route = choose_route(facts, tools=[{"name": "build"}])
    assert not route.ok and "small:2b can't use tools" in route.reason


def test_setup_takes_a_local_address_typed_without_http(app, monkeypatch):
    """Checked against a real server on this computer, and saved with its http://."""
    import http.server
    import json
    from synapse.panel.connection_dialog import ConnectionDialog

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            data = json.dumps({"data": [{"id": "small"}]}).encode()
            self.send_response(200 if self.path == "/v1/models" else 404)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass
    monkeypatch.setattr(cn, "check_connection", _REAL_CHECK)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    dialog = ConnectionDialog(provider_id="custom")
    try:
        dialog.model.setCurrentText("small")
        dialog.address.setText("models.example:8080")
        dialog._check()
        assert "https://your-service/v1" in dialog.status.text() and dialog._future is None
        dialog.address.setText("127.0.0.1:%d" % server.server_port)
        dialog._check()
        settle(app, lambda: dialog._future is None)
        assert dialog.use.isEnabled(), dialog.status.text()
        dialog._use()
        assert dialog.selection[3] == "http://127.0.0.1:%d" % server.server_port
    finally:
        dialog.reject()
        server.shutdown()
        server.server_close()
