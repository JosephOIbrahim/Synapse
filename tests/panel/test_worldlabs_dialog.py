"""Native UI checks: delayed responses may never import after dismissal; Atlas only, never Marble."""
import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets")
if not isinstance(QtWidgets.QApplication, type):
    pytest.skip("Real Qt required, not a mock QApplication", allow_module_level=True)

from PySide6 import QtTest

from synapse.panel.worldlabs_dialog import WorldLabsDialog, QtCore, QtWidgets
from synapse.panel.inset_footer import InsetFooter
from synapse.panel.designsystem import components as c


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class PendingCall(QtCore.QObject):
    delivered = QtCore.Signal(object)
    finished = QtCore.Signal()
    calls = []

    def __init__(self, action):
        super().__init__()
        self.action = action
        self.calls.append(self)

    def start(self):
        pass

    def complete(self):
        self.delivered.emit({"value": self.action()})
        self.finished.emit()


@pytest.fixture
def dialog(app):
    PendingCall.calls.clear()
    imports = []
    def importer(path, metadata):
        imports.append((path, metadata))
        return {"node_path": "/stage/worldlabs", "warnings": ["Scale is uncalibrated."]}
    # Never read the real worldlabs CLI sign-in from a test: only a typed key counts here.
    widget = WorldLabsDialog(importer=importer, task_factory=PendingCall,
                             preparer=lambda path, cache: {"path": str(path), "metadata": {}},
                             key_resolver=lambda typed: (typed, "typed") if typed else ("", None))
    widget.show()
    app.processEvents()
    yield widget, imports
    widget.close()
    for call in list(PendingCall.calls):
        try:
            call.finished.emit()
        except RuntimeError:
            pass
    widget.deleteLater()
    app.processEvents()


def test_missing_key_cannot_start_network_work(dialog):
    widget, imports = dialog
    widget.key.clear()
    widget.connect_button.click()
    widget.source.setText("op123abc")
    widget.import_button.click()
    assert PendingCall.calls == []
    assert imports == []
    assert "API key" in widget.status.text()


def test_import_is_single_explicit_action_and_reports_normalization(dialog, tmp_path, app):
    widget, imports = dialog
    asset = tmp_path / "world.ply"
    asset.write_text("ply\nformat ascii 1.0\nend_header\n")
    widget.source.setText(str(asset))
    widget.import_button.click()
    widget.import_button.click()
    assert len(PendingCall.calls) == 1
    assert imports == []
    PendingCall.calls[-1].complete()
    app.processEvents()
    assert imports == [(str(asset), {})]
    assert "Scale is uncalibrated" in widget.status.text()
    assert widget.import_button.isEnabled()


def test_close_and_reopen_cannot_apply_a_stale_download(dialog, tmp_path, app):
    widget, imports = dialog
    asset = tmp_path / "world.ply"
    asset.write_text("ply\n")
    widget.source.setText(str(asset))
    widget.import_button.click()
    stale = PendingCall.calls[-1]
    widget.close()
    widget.show()
    widget.import_button.click()
    current = PendingCall.calls[-1]
    stale.complete()
    app.processEvents()
    assert imports == []
    assert not widget.import_button.isEnabled()
    current.complete()
    app.processEvents()
    assert len(imports) == 1


@pytest.mark.parametrize("reopen_before_delivery", [False, True])
def test_escape_discards_pending_import_and_reopens_ready(dialog, tmp_path, app,
                                                        reopen_before_delivery):
    widget, imports = dialog
    asset = tmp_path / "world.ply"
    asset.write_text("ply\n")
    widget.source.setText(str(asset))
    widget.import_button.click()
    stale = PendingCall.calls[-1]
    QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
    assert not widget.isVisible()
    if reopen_before_delivery:
        widget.show()
    stale.complete()
    app.processEvents()
    if not reopen_before_delivery:
        widget.show()
    assert imports == [], "Escape-dismissed work must not import after reopening"
    assert widget.import_button.isEnabled()
    widget.import_button.click()
    PendingCall.calls[-1].complete()
    app.processEvents()
    assert len(imports) == 1


def test_connection_lists_atlas_splat_operations_without_importing_or_generating(dialog, app):
    widget, imports = dialog
    requests = []
    class Client:
        def __init__(self, key):
            assert key == "private-session-key"
        def check_connection(self):
            requests.append("check")
            return {"connected": True, "operations": [
                {"id": "op123abc", "task": "posedImages2Splats", "created": 1795371733}]}
        def prepare_import(self, *args):  # pragma: no cover - must not be reached by Connect
            requests.append("import")
    widget._client_factory = Client
    widget.key.setText("private-session-key")
    widget.connect_button.click()
    assert requests == []
    PendingCall.calls[-1].complete()
    app.processEvents()
    assert requests == ["check"]
    assert "1 recent splat scene" in widget.status.text()
    widget.recent.setCurrentIndex(1)
    widget._pick_recent(1)
    assert widget.source.text() == "op123abc"
    assert imports == []
    assert widget.key.echoMode() == QtWidgets.QLineEdit.Password


def test_dialog_never_asks_for_marble(dialog):
    widget, _ = dialog
    texts = [widget.windowTitle(), widget.source.placeholderText(), widget.source.accessibleName(),
             widget.key.placeholderText(), widget.status.text(), widget.import_button.text(),
             widget.connect_button.text()]
    texts += [label.text() for label in widget.findChildren(QtWidgets.QLabel)]
    assert not [t for t in texts if "marble" in t.lower()]
    assert "Atlas" in widget.source.placeholderText()


def test_operation_import_passes_the_detail_choice_to_the_client(dialog, app, tmp_path):
    widget, imports = dialog
    calls = []
    class Client:
        def __init__(self, key):
            pass
        def prepare_import(self, ref, cache_dir, choice):
            calls.append((ref, choice))
            return {"path": str(tmp_path / "x.ply"), "metadata": {"notes": ["Degree-4 view-dependent color was reduced."]}}
    widget._client_factory = Client
    widget.key.setText("k")
    widget.detail.setCurrentIndex(1)
    widget.source.setText("op123abc")
    widget.import_button.click()
    PendingCall.calls[-1].complete()
    app.processEvents()
    assert calls == [("op123abc", "fewest")]
    assert imports and "reduced" in widget.status.text()


@pytest.mark.parametrize("inline", [False, True])
@pytest.mark.parametrize("width,rows", [(120, 6), (170, 3), (330, 2), (640, 1), (1100, 1)])
def test_the_verbs_stand_in_even_rows_of_whole_words(app, width, rows, inline):
    if inline and rows > 1:
        pytest.skip("the shared line is only used where every word fits")
    verbs = [c.Button(title) for title in ("Build", "Networks", "Flow ▾", "Identify", "Sight off", "Render")]
    footer = InsetFooter(verbs, scale=1.0)
    footer.inline = inline
    footer.resize(width, footer.height_within(width) if not inline else 44)
    footer.show()
    app.processEvents()
    boxes = [button.geometry() for button in verbs]
    lines = sorted({box.top() for box in boxes})
    assert len(lines) == rows
    assert {sum(box.top() == line for box in boxes) for line in lines} == {6 // rows}
    assert {box.left() for box in boxes[::6 // rows]} == {0}             # every row starts on the first column
    assert all(footer.rect().contains(box) for box in boxes)
    assert all(not a.intersects(b) for i, a in enumerate(boxes) for b in boxes[i + 1:])
    assert all(button.width() >= button.fontMetrics().horizontalAdvance(button.text()) for button in verbs)
    footer.close()


def test_the_more_menu_opens_world_labs(app, monkeypatch):
    from synapse.panel import worldlabs_dialog
    from synapse.panel.synapse_panel import SynapsePanel
    opened = []
    monkeypatch.setattr(worldlabs_dialog, "open_worldlabs", opened.append)
    panel = SynapsePanel()
    try:
        action = [a for a in panel._build_overflow_menu().actions() if a.text() == "World Labs import…"]
        assert len(action) == 1
        action[0].trigger()
        assert opened == [panel]
    finally:
        for timer in panel.findChildren(QtCore.QTimer):
            timer.stop()
        panel.close()
        panel.deleteLater()
