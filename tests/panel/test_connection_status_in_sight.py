"""The answer to Check connection stands beside the button, wherever the fields are scrolled to."""
import threading
import time

import pytest

from synapse.panel import connections as cn

try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:
    QtCore = QtWidgets = None

pytestmark = pytest.mark.skipif(
    QtWidgets is None or not isinstance(getattr(QtWidgets, "QApplication", None), type),
    reason="Requires native Qt",
)

ADDRESS = "http://127.0.0.1:8080/v1"
SIZES = [(1242, 901, 2.25), (900, 600, 1.0), (900, 600, 2.25), (380, 600, 1.0)]


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setenv("SYNAPSE_PANEL_SETTINGS", str(tmp_path / "settings.json"))
    qt = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    font = QtGui.QFont(qt.font())
    yield qt
    qt.setFont(font)


@pytest.fixture
def opened(app):
    """Opens the dialog on "Another model service" at a size and font scale."""
    from synapse.panel.connection_dialog import ConnectionDialog

    class Quiet(QtCore.QObject):
        changed = QtCore.Signal()
        loading = False

        def names(self): return None
        def message(self): return ""
        def refresh(self): pass
        def remember(self, *_): pass
    made = []

    def make(width=900, height=600, scale=1.0, model="small"):
        font = QtGui.QFont(app.font())
        font.setPixelSize(round(12 * scale))
        app.setFont(font)
        host = QtWidgets.QWidget()
        host._chrome_scale = scale
        dialog = ConnectionDialog(host, provider_id="custom", discovery=Quiet(host))
        made.append((dialog, host))
        dialog.model.setCurrentText(model)
        dialog.address.setText(ADDRESS)
        dialog.show()
        app.processEvents()
        dialog.resize(width, height)
        app.processEvents()
        return dialog
    yield make
    for dialog, host in made:
        dialog.reject()
        host.deleteLater()


def settle(app, dialog):
    end = time.monotonic() + 5
    while dialog._future is not None and time.monotonic() < end:
        app.processEvents()
        time.sleep(.005)
    assert dialog._future is None
    for _ in range(3):
        app.processEvents()


def in_sight(app, dialog, whole=True):
    """The status label's own rectangle, against what the dialog shows without scrolling."""
    for place in ("minimum", "maximum"):
        bar = dialog._content_scroll.verticalScrollBar()
        bar.setValue(getattr(bar, place)())
        app.processEvents()
        label = dialog.status
        shown = label.visibleRegion().boundingRect()
        assert not shown.isEmpty(), "nothing of the message can be seen"
        at = QtCore.QRect(label.mapTo(dialog, shown.topLeft()), shown.size())
        assert dialog.rect().contains(at)
        assert at.bottom() < dialog.check.mapTo(dialog, QtCore.QPoint(0, 0)).y()
        assert dialog.rect().contains(QtCore.QRect(
            dialog.use.mapTo(dialog, QtCore.QPoint(0, 0)), dialog.use.size()))
        if whole:
            assert shown.height() >= label.heightForWidth(label.width()), "the message is cut"


@pytest.mark.parametrize("width, height, scale", SIZES)
@pytest.mark.parametrize("ok", [False, True])
def test_the_answer_to_a_check_is_in_sight(app, opened, monkeypatch, width, height, scale, ok):
    go = threading.Event()
    said = "Service reached. It answers." if ok else (
        "The service isn't running or isn't reachable at this address. Start it, then check again.")

    def check(spec, key):
        go.wait(5)
        return cn.ConnectionCheck(ok, said, (spec.model,), cn.ConnectionFacts(spec) if ok else None)
    monkeypatch.setattr(cn, "check_connection", check)
    dialog = opened(width, height, scale)
    in_sight(app, dialog)
    dialog._check()
    app.processEvents()
    assert "Checking" in dialog.status.text()
    in_sight(app, dialog)
    go.set()
    settle(app, dialog)
    assert dialog.status.text() == said and dialog.use.isEnabled() is ok
    in_sight(app, dialog)
    assert (dialog.width(), dialog.height()) == (width, height)


def test_a_refused_address_is_answered_in_sight(app, opened):
    dialog = opened(1242, 901, 2.25)
    dialog.address.setText("models.example:8080")
    dialog._check()
    app.processEvents()
    assert "https://your-service/v1" in dialog.status.text()
    in_sight(app, dialog)


@pytest.mark.parametrize("width, height, scale", SIZES)
def test_a_long_message_wraps_and_the_dialog_keeps_its_size(app, opened, width, height, scale):
    dialog = opened(width, height, scale)
    long = "This server closed the connection before it answered. " * 12 + "/models/" + "longname" * 40
    dialog.status.setText(long)
    for _ in range(3):
        app.processEvents()
    assert (dialog.width(), dialog.height()) == (width, height)
    assert dialog.status.text() == long
    assert dialog.status.width() <= dialog._status_area.viewport().width(), "words run out to the right"
    in_sight(app, dialog, whole=False)
    bar = dialog._status_area.verticalScrollBar()
    rest = dialog.status.heightForWidth(dialog.status.width()) - dialog._status_area.viewport().height()
    assert bar.maximum() >= rest                                # what doesn't fit can be scrolled to
    assert (dialog._status_area.focusPolicy() == QtCore.Qt.NoFocus) is (rest <= 0)
    dialog.status.setText("Short.")
    for _ in range(3):
        app.processEvents()
    in_sight(app, dialog)
    assert dialog._status_area.height() < 3 * dialog.status.fontMetrics().lineSpacing()


def test_a_screen_reader_gets_the_words(app, opened):
    dialog = opened()
    dialog.address.setText("models.example:8080")
    dialog._check()
    reader = QtGui.QAccessible.queryAccessibleInterface(dialog.status)
    assert "https://your-service/v1" in reader.text(QtGui.QAccessible.Text.Name)


# No model name yet: the check answers with what there is to choose from.

def serve(monkeypatch, *names):
    asked = []

    def get(endpoint, path, headers, timeout=3.0):
        asked.append(path)
        if path != "/v1/models":
            raise cn.MetadataError("no details")
        return {"data": [{"id": name} for name in names]}
    monkeypatch.setattr(cn, "_get_json", get)
    return asked


def model_in_sight(dialog):
    at = QtCore.QRect(dialog.model.mapTo(dialog._content_scroll, QtCore.QPoint(0, 0)), dialog.model.size())
    return dialog._content_scroll.rect().contains(at)


def to_the_bottom(app, dialog):
    bar = dialog._content_scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    app.processEvents()
    assert not model_in_sight(dialog)


def test_one_model_is_filled_in_named_and_checked(app, opened, monkeypatch):
    serve(monkeypatch, "only-one:8b")
    dialog = opened(model="")
    to_the_bottom(app, dialog)
    dialog._check()
    settle(app, dialog)
    assert dialog.model.currentText() == "only-one:8b"
    assert "one model" in dialog.status.text() and "only-one:8b" in dialog.status.text()
    assert dialog.use.isEnabled() and dialog.selection is None      # using it is still a click
    assert model_in_sight(dialog)                                   # and the name can be read first
    in_sight(app, dialog)
    dialog._use()
    assert dialog.selection[0].model == "only-one:8b"


@pytest.mark.parametrize("typed", ["", "wrong-name"])
def test_several_models_are_offered_and_none_is_chosen(app, opened, monkeypatch, typed):
    serve(monkeypatch, "first:8b", "second:8b", "third:8b")
    dialog = opened(model=typed)
    dialog.model.addItem("from-another-service")
    dialog.model.setCurrentText(typed)
    to_the_bottom(app, dialog)
    dialog.activateWindow()
    app.processEvents()
    dialog._check()
    settle(app, dialog)
    assert dialog.model.currentText() == typed and not dialog.use.isEnabled()
    assert [dialog.model.itemText(i) for i in range(dialog.model.count())] == ["first:8b", "second:8b", "third:8b"]
    assert "hoose" in dialog.status.text()
    assert model_in_sight(dialog)
    assert dialog.model.view().isVisible() is dialog.isActiveWindow()
    dialog._use()
    assert dialog.selection is None
    # One click on the first row picks it, and it still has to be checked.
    dialog.model.setCurrentIndex(0)
    assert dialog.model.currentText() == "first:8b" and not dialog.use.isEnabled()
    dialog.model.hidePopup()
    dialog._check()
    settle(app, dialog)
    assert dialog.use.isEnabled()


def test_a_service_without_models_says_where_to_get_one(app, opened, monkeypatch):
    serve(monkeypatch)
    dialog = opened(model="")
    dialog._check()
    settle(app, dialog)
    assert "lists no models" in dialog.status.text() and not dialog.use.isEnabled()
    in_sight(app, dialog)


def test_an_address_without_a_list_gets_an_example(app, opened, monkeypatch):
    def none(*a, **k):
        raise cn.MetadataError("Model metadata is unavailable (HTTP 404).", "http_404")
    monkeypatch.setattr(cn, "_get_json", none)
    dialog = opened(model="")
    dialog._check()
    settle(app, dialog)
    assert "no list of models" in dialog.status.text() and "localhost:8080/v1" in dialog.status.text()


@pytest.mark.parametrize("typed", ["", "models.example:8080", "ftp://models.example/v1", "https://x/v1?key=secret",
                                   "http://localhost:99999/v1"])
def test_every_refused_address_says_what_to_type(app, opened, typed):
    dialog = opened(model="")
    dialog.address.setText(typed)
    dialog._check()
    said = dialog.status.text()
    assert dialog._future is None
    assert "https://your-service/v1" in said and "localhost:8080/v1" in said and "secret" not in said


@pytest.mark.parametrize("names", [(cn.UNNAMED, "real:8b"), ("real:8b", "other:8b")])
def test_a_list_alone_never_turns_the_button_on(app, opened, monkeypatch, names):
    serve(monkeypatch, *names)
    dialog = opened(model="")
    dialog._check()
    settle(app, dialog)
    assert dialog.model.currentText() == "" and not dialog.use.isEnabled()


def test_ollama_without_a_name_starts_from_an_installed_model(app, monkeypatch):
    from synapse.panel.connection_dialog import ConnectionDialog
    rows = [{"name": "relay:cloud", "remote_host": "https://ollama.com:443"},
            {"name": "small:8b", "size": 5_000_000_000, "details": {"format": "gguf"}}]
    answers = iter([OSError("down")])

    def get(*a, **k):
        for error in answers:       # Ollama is started after the window was opened
            raise error
        return {"models": rows}
    monkeypatch.setattr(cn, "_get_json", get)
    dialog = ConnectionDialog(provider_id="ollama")
    try:
        end = time.monotonic() + 5
        while dialog._discovery.loading and time.monotonic() < end:
            app.processEvents()
        assert dialog.model.currentText() == ""
        dialog._check()
        settle(app, dialog)
        assert dialog.model.currentText() == "small:8b"
        assert "before using it" in dialog.status.text()
        assert not dialog.use.isEnabled()
    finally:
        dialog.reject()
