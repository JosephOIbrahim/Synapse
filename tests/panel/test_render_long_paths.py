"""A long folder must not widen the Render window's page: its buttons were cut at the right."""
import pytest

pytest.importorskip("PySide6")
from PySide6 import QtCore, QtWidgets  # noqa: E402

from synapse.panel import render_workspace as rw  # noqa: E402

LONG = ("C:\\Projects\\a_long_show_name_without_breaks\\sequence_010\\"
        "OneVeryLongFolderNameThatHasNoPlaceToBreakAnywhere\\renders")


class Silent(QtCore.QObject):
    succeeded = QtCore.Signal(object)
    failed = QtCore.Signal(str)
    finished = QtCore.Signal()

    def start(self):
        pass


@pytest.mark.parametrize("scale", [1.0, 1.5, 2.25])
@pytest.mark.parametrize("width", [320, 520])
def test_the_page_stays_as_wide_as_the_window(scale, width, monkeypatch):
    monkeypatch.setattr(rw, "_open_scene", lambda: LONG + "\\shot.hip")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    host = QtWidgets.QWidget()
    host._chrome_scale = scale
    view = rw.RenderWorkspaceDialog(host, transport_factory=lambda *_a: Silent())
    try:
        view._model.form["source_hip"] = LONG + "\\shot.hip"
        view._model.job = {
            "request_id": "r", "digest": "a" * 64, "state": "prepared", "note": "", "revision": 2,
            "plan": {"source_hip": LONG + "\\shot.hip", "source_node": "/stage/OUT", "frames": [1, 2],
                     "output_root": LONG, "profile_id": "local", "width": 256, "height": 256, "samples": 8},
            "verified_frames": [], "total_frames": 2, "outputs": [], "job_dir": LONG + "\\job"}
        view._refresh_state()
        view.note.setText("Backtick in " + LONG)
        view.resize(width, 900)
        view.show()
        app.processEvents()
        assert view.width() == width
        assert view._page.width() == view._scroll.viewport().width() >= view.primary.width()
        assert view.summary.text().splitlines()[3] == "Destination: " + LONG.replace("\\", "/") + "/job/outputs"
        assert "\u200b" not in view.scene_label.text() + view.note.text()
    finally:
        view.close()
        view.deleteLater()
        host.deleteLater()
        app.processEvents()
