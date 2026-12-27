"""The block under a reply: what changed, as links, and what to look at. One place, once."""
import os
from pathlib import Path
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT, ROOT / "python", ROOT / "tests" / "panel"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from synapse.panel import history_view, result_block as R


def test_new_nodes_come_first_once_and_a_missing_one_is_left_out():
    record = {"made": ["/stage/rim", "/stage/gone"], "changed": ["/stage/key", "/stage/rim"]}
    assert R.nodes(record, {"missing": ["/stage/gone"]}) == ["/stage/rim", "/stage/key"]
    assert R.nodes(None) == []


def test_names_that_read_the_same_carry_their_parent_and_a_long_list_is_counted():
    text = R.nodes_html(["/obj/a/box1", "/obj/b/box1", "/stage/key"])
    assert ">a/box1<" in text and ">b/box1<" in text and ">key<" in text and 'href="node:/stage/key"' in text
    many = R.nodes_html(["/obj/n%d" % n for n in range(9)])
    assert many.count("<a ") == R.MOST_NODES and many.endswith("and 3 more")
    assert "<b>" not in R.nodes_html(['/obj/<b>"x']) and R.nodes_html([]) == ""


def test_only_synapses_own_lines_count():
    chat = [{"role": "assistant", "content": "Done.\n\nCheck: it looks great."}]
    assert R.checks(chat) == 0 and R.checks([]) == 0 and R.checks(None) == 0
    history_view.keep_line(chat, "\n\nCheck: no change in this request touched rim.")
    history_view.keep_line(chat, "Check: one.\n\nCheck: two.")
    history_view.keep_line(chat, "In the shot now: 3 lights.")
    assert R.checks(chat) == 3
    assert "3 things to check" in R.checks_html(3) and "1 thing to check" in R.checks_html(1) and R.checks_html(0) == ""


def test_a_line_said_again_below_is_taken_out_whole_or_not_at_all():
    from synapse.panel.save_claims import NOTHING_SAVED, NOTHING_SAVED_YET
    assert R.without("I'll remember.\n\n" + NOTHING_SAVED_YET, (NOTHING_SAVED_YET,)) == "I'll remember."
    assert R.without("Hm.\n\n" + NOTHING_SAVED, (NOTHING_SAVED_YET,)).endswith(NOTHING_SAVED)


def test_the_change_list_is_recognised_as_the_receipt_writes_it():
    from synapse.scene_recipes import receipt
    from synapse.scene_recipes.contract import Change
    text = receipt.render_text(receipt.for_turn((Change("removed", "/stage/a"),), True))
    assert R.has_change_list("Done.\n\n" + text) and not R.has_change_list("Done.")


# -- on the panel --------------------------------------------------------------------------

QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore

if not isinstance(QtWidgets.QApplication, type):
    pytest.skip("Real Qt required, not a mock QApplication", allow_module_level=True)

from synapse.panel.synapse_panel import SynapsePanel


@pytest.fixture
def panel(monkeypatch, tmp_path):
    from synapse.panel import capability_view
    from synapse.server import session_store
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    monkeypatch.setenv("SYNAPSE_PANEL_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.setattr(session_store, "_resolve_store_dir", lambda: str(tmp_path / "conversation"))
    monkeypatch.setattr(capability_view, "scene_readback", lambda record, hou: {
        "missing": [], "differs": [], "not_compared": 0, "complete": True})
    monkeypatch.setitem(sys.modules, "hou", sys.modules.get("hou") or type(sys)("hou"))
    panel = SynapsePanel()
    panel.show()
    panel._set_face("direct")

    def settle(width=900, height=900):
        panel.resize(width, height)
        for _ in range(12):
            app.processEvents()
    panel.settle = settle
    settle()
    yield panel
    panel.close()
    for timer in panel.findChildren(QtCore.QTimer):
        timer.stop()
    panel.deleteLater()
    app.processEvents()


def finish(panel, checks=("Check: rim reads 4.2.",)):
    panel._messages = [{"role": "assistant", "content": "Done."}]
    for line in checks:
        history_view.keep_line(panel._messages, line)
    panel._fill_turn_receipt([("DECISION", "houdini_create_node", "")] * 2, {
        "version": 1, "state": "changed", "made": ["/stage/rim"], "changed": ["/stage/key"], "set": [], "failed": []})


@pytest.mark.parametrize("width", [340, 900, 1497])
def test_the_block_names_the_nodes_and_points_at_the_check(panel, monkeypatch, width):
    finish(panel)
    panel.settle(width)
    lines = [panel._receipt_stamp, panel._receipt_nodes, panel._receipt_checks, panel._receipt_source,
             panel._receipt_history]
    assert all(line.isVisible() for line in lines)
    for i, one in enumerate(lines):
        assert panel._turn_receipt.rect().contains(one.geometry())
        assert not any(one.geometry().intersects(other.geometry()) for other in lines[i + 1:])
    if width >= 900:
        assert panel._receipt_nodes.y() == panel._receipt_stamp.y()       # one line while it fits
    shown = []
    monkeypatch.setattr(panel, "_on_node_clicked", shown.append)
    panel._receipt_nodes.linkActivated.emit("node:/stage/rim")
    assert shown == ["/stage/rim"]


def test_the_next_line_takes_the_links_away(panel):
    finish(panel)
    panel._hide_turn_receipt()
    panel._show_turn_receipt(1)             # a click's receipt brings back none of them
    assert panel._receipt_nodes.isHidden() and panel._receipt_checks.isHidden()
    finish(panel, checks=())
    assert panel._receipt_checks.isHidden() and not panel._receipt_nodes.isHidden()


def test_a_long_change_list_leaves_the_reply_in_view_and_the_check_a_press_away(panel):
    chat, bar = panel._chat, panel._chat.verticalScrollBar()
    chat.append_user_message("before\n" * 60)
    rows = "\n".join("- Parameter on /stage/n%d: x 1 to 2" % n for n in range(60))
    reply = "Done.\n\nCheck: rim reads 4.2.\n\n### Changes this turn in /stage and /obj\n60 changes\n\n" + rows
    chat.append_synapse_message(reply)
    finish(panel)
    panel.settle()
    panel._show_finished_reply(reply)
    at = chat.cursorRect(chat._reply_at)
    assert 0 <= at.top() < chat.viewport().height() and bar.value() < bar.maximum()
    bar.setValue(bar.maximum())
    panel._receipt_checks.linkActivated.emit(R.CHECKS)
    found = chat.document().find("Check: rim")
    assert chat.viewport().rect().contains(chat.cursorRect(found))
    panel._show_finished_reply("Done.")     # no list: the end, as ever
    assert bar.value() == bar.maximum()


# -- "undo that" beside the result ---------------------------------------------------------

@pytest.fixture
def undos(monkeypatch):
    from synapse.core import undo_record
    from tests.undo_list import UndoList
    undo_record.forget()
    monkeypatch.setattr(sys.modules["hou"], "undos", UndoList(), raising=False)
    yield sys.modules["hou"].undos
    undo_record.forget()


def ask(undos, line, writes=1):
    """A request of the panel that leaves so many steps."""
    from synapse.core import undo_record
    undo_record.heard()
    undo_record.begin(line)
    for _ in range(writes):
        with undo_record.build("SYNAPSE: houdini_create_node", undos):
            undos.write("", lambda: None, lambda: None)


def test_undo_that_stands_beside_the_result_and_takes_the_request_back(panel, undos):
    ask(undos, "add a rim light", 2)
    finish(panel)
    panel.settle()
    note = panel._receipt_history
    assert R.UNDO in note.text() and note.isVisible() and note.accessibleName() == "Undo that"
    panel._input.setPlainText("a draft")
    note.linkActivated.emit(R.UNDO)
    assert undos.undoLabels() == () and panel._turn_receipt.isHidden()
    assert panel._input.toPlainText() == "a draft"


def test_it_goes_while_an_edit_of_the_artists_is_newer_and_a_late_press_changes_nothing(panel, undos):
    ask(undos, "add a rim light")
    finish(panel)
    undos.write("Move key", lambda: None, lambda: None)
    there = undos.undoLabels()
    panel._on_receipt_link(R.UNDO)                      # pressed before the panel looked again
    assert undos.undoLabels() == there
    finish(panel)
    assert panel._receipt_history.text() == "Houdini Undo only"
    undos.performUndo()
    panel._retire_stale_receipt({})
    assert R.UNDO in panel._receipt_history.text()


def test_it_never_takes_another_request(panel, undos):
    ask(undos, "add a key light")
    ask(undos, "write the notes", writes=0)             # this one left no step to undo
    finish(panel)
    assert panel._receipt_history.text() == "Houdini Undo only"
    ask(undos, "add a rim light")
    finish(panel)
    ask(undos, "add a fill", 1)                         # typed in another panel
    there = undos.undoLabels()
    panel._on_receipt_link(R.UNDO)
    assert undos.undoLabels() == there and panel._receipt_history.text() == "Houdini Undo only"
