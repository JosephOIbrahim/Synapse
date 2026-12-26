"""The panel says what SYNAPSE can do, and no more (capability_view + wiring).

Five surfaces, each tied to a real capability:

1. The receipt line under a finished turn, from the worker's
   ``last_turn_check`` and a read-back of the scene (fake ``hou`` here).
2. (declined: the change receipt's node list)
3. (declined: palette dimming)
4. (declined: the working line)
5. (declined: the context line; New conversation came in 5.111, tests/panel/test_new_conversation.py)

Pure rules first (no Qt), then the panel wiring under offscreen Qt.
"""

import json
import os
import sys
import tempfile
import types

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
for _p in (_ROOT, os.path.join(_ROOT, "python")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest

from synapse.panel import capability_view as cv


# ---------------------------------------------------------------- 1 · turn check
class _Parm:
    def __init__(self, value, locked=False, expr=None, menu=(), labels=()):
        self.value, self.locked, self.expr = value, locked, expr
        self.menu, self.labels = menu, labels

    def isLocked(self):
        return self.locked

    def expression(self):
        if self.expr is None:
            raise RuntimeError("no expression")
        return self.expr

    def menuItems(self):
        return self.menu

    def menuLabels(self):
        return self.labels

    def evalAsString(self):
        return str(self.value)

    def unexpandedString(self):
        return str(self.value)

    def eval(self):
        return self.value


class _Node:
    def __init__(self, parms):
        self.parms = parms

    def parm(self, name):
        return self.parms.get(name)

    def parmTuple(self, name):
        return None


class _Hou:
    def __init__(self, nodes):
        self.nodes = nodes

    def node(self, path):
        return self.nodes.get(path)


def _record(**kw):
    rec = {"version": 1, "state": "changed", "stop_reason": "", "made": [], "changed": [],
           "set": [], "failed": [], "unbacked": {}, "source": "calls"}
    rec.update(kw)
    return rec


def test_turn_check_reads_only_its_own_contract():
    assert cv.turn_check(_record()) is not None
    assert cv.turn_check(_record(version=2)) is None
    assert cv.turn_check(_record(state="rewritten")) is None
    assert cv.turn_check(None) is None


def test_readback_finds_missing_equal_differing_and_not_compared():
    hou = _Hou({
        "/stage/key": _Node({
            "intensity": _Parm(5.00001),          # equal within tolerance
            "exposure": _Parm(2.0),               # differs
            "color": _Parm(1.0, expr="ch('x')"),  # expression: not compared
            "kind": _Parm("rect", menu=("rect", "disk"), labels=("Rectangle", "Disk")),
            "frozen": _Parm(1.0, locked=True),    # locked: not compared
            "count": _Parm(3),
        }),
    })
    rec = _record(made=["/stage/key", "/stage/gone"], changed=["/stage/key"], set=[
        {"node": "/stage/key", "parm": "intensity", "value": 5},
        {"node": "/stage/key", "parm": "exposure", "value": 1.5},
        {"node": "/stage/key", "parm": "color", "value": 1.0},
        {"node": "/stage/key", "parm": "kind", "value": "Rectangle"},   # label, not token
        {"node": "/stage/key", "parm": "frozen", "value": 0.0},
        {"node": "/stage/key", "parm": "nope", "value": 1},             # missing parm
        {"node": "/stage/key", "parm": "count", "value": "3"},          # "3" for an int
    ])
    rb = cv.scene_readback(rec, hou)
    assert rb["missing"] == ["/stage/gone"]
    assert rb["differs"] == [("/stage/key", "exposure", 1.5, 2.0)]
    assert rb["not_compared"] == 4 and rb["complete"]


def test_readback_budget_never_calls_unreached_work_a_difference():
    ticks = iter([0.0] + [1.0] * 50)
    hou = _Hou({"/a": _Node({"x": _Parm(9.0)})})
    rec = _record(made=["/a"], set=[{"node": "/a", "parm": "x", "value": 1.0}])
    rb = cv.scene_readback(rec, hou, clock=lambda: next(ticks))
    assert not rb["complete"] and rb["differs"] == [] and rb["not_compared"] == 1


def test_turn_row_by_state_and_never_verified():
    text, tone, _ = cv.turn_row(_record(made=["/stage/key"], changed=["/stage/key", "/stage/fill"]),
                                {"missing": [], "differs": [], "not_compared": 0})
    assert text == "1 made, 1 changed · Edits read back from the scene, not the reply's words" and tone == "ok"
    text, tone, _ = cv.turn_row(_record(state="unchanged"))
    assert text == "SYNAPSE made no changes this turn · Counted from the tool calls, not the reply's words"
    assert tone == "muted"
    text, tone, rows = cv.turn_row(_record(state="failed", failed=[
        {"tool": "houdini_create_node", "node": "/stage", "why": "unknown node type 'lite'"},
        {"tool": "houdini_set_parm", "node": "/stage/key", "why": "no parm 'energy'"}]))
    assert text.startswith("Creating nodes on /stage failed: unknown node type 'lite'") and tone == "warn"
    assert rows == [("/stage/key", "Setting parameters on /stage/key failed: no parm 'energy'")]
    text, tone, _ = cv.turn_row(_record(state="stopped", stop_reason="rounds_cap", made=["/a"]))
    assert text == ("Stopped at the round limit · 1 made before the stop · the request is "
                    "not finished · Counted from the tool calls, not the reply's words") and tone == "warn"
    assert cv.turn_row(_record(state="stopped", stop_reason="artist"))[0].startswith(
        "Stopped by you · the request is not finished")
    assert cv.turn_row(_record(state="stopped", stop_reason="zzz"))[0].startswith("Stopped ·")
    text, tone, rows = cv.turn_row(_record(made=["/a"], unbacked={"display": "x"}),
                                   {"missing": ["/a"], "differs": [("/a", "x", 1, 2)], "not_compared": 2})
    assert "1 node not in the scene" in text and "1 value not as set" in text
    assert "2 not compared" in text
    # A display/tuple finding is a value the calls read back differently, not
    # work no call did (that phrase is for the "unbacked" key only).
    assert "the reply's values differ from what the calls read back" in text
    assert "no call did" not in text
    assert rows == [("/a", "not in the scene"), ("/a", "x set to 1, reads 2")]
    text = cv.turn_row(_record(made=["/a"], unbacked={"unbacked": ["deleted"]}))[0]
    assert "the reply claims work no call did" in text and "values differ" not in text
    text = cv.turn_row(_record(made=["/a"], unbacked={"done_after_error": ["houdini_set_parm"]}))[0]
    assert "the reply says done; the last change failed" in text and "no call did" not in text
    for state in cv.TURN_STATES:
        assert "verif" not in cv.turn_row(_record(state=state))[0].lower()


def _calls(*pairs):
    return [("DECISION", tool, detail) for tool, detail in pairs]


def test_a_made_and_removed_turn_never_reads_no_changes():
    """Live: a box made and deleted in one request read "2 CHANGES" beside
    "SYNAPSE made no changes this turn". The old turn_row took no calls and
    returned the "no changes" line here."""
    credit = _calls(("houdini_create_node", '{"parent": "/obj", "type": "box", "name": "box1"}'),
                    ("houdini_delete_node", '{"node": "/obj/box1"}'))
    rec = _record(state="unchanged")
    text, tone, rows = cv.turn_row(rec, {"missing": [], "differs": [], "not_compared": 0},
                                   credit=credit)
    assert text == ("SYNAPSE made and removed 1 node; the scene is as it was · "
                    "Edits read back from the scene, not the reply's words")
    assert tone == "muted" and "no changes" not in text and rows == []
    assert cv.net_changes(rec) == 0
    # No calls given: the old line, unchanged.
    assert cv.turn_row(rec)[0] == "SYNAPSE made no changes this turn · Counted from the tool calls, not the reply's words"


def test_an_unchanged_record_with_calls_it_does_not_follow_never_reads_no_changes():
    # A delete of a node that was there before the turn: the check tracks no
    # deletes, so it may not say "no changes", nor "as it was".
    text, tone, _ = cv.turn_row(_record(state="unchanged"),
                                credit=_calls(("houdini_delete_node", '{"node": "/obj/old"}')))
    assert text == ("SYNAPSE ran 1 scene-changing call the check does not follow · "
                    "Counted from the tool calls, not the reply's words") and tone == "muted"
    # Creates and deletes that do not pair up are not "made and removed".
    text, _, _ = cv.turn_row(_record(state="unchanged"), credit=_calls(
        ("houdini_create_node", '{"parent": "/obj", "name": "a"}'),
        ("houdini_delete_node", '{"node": "/obj/a"}'),
        ("houdini_delete_node", '{"node": "/obj/old"}')))
    assert text.startswith("SYNAPSE ran 3 scene-changing calls the check does not follow")


def test_made_and_removed_is_decided_by_path():
    def line(*pairs):
        return cv.turn_row(_record(state="unchanged"), credit=_calls(*pairs))[0]
    # A node made inside one that was already there, then that one deleted:
    # 1 create, 1 delete, an empty "made", and a node lost. Not "as it was".
    assert line(("houdini_create_node", '{"parent": "/obj/geo1", "type": "box", "name": "b"}'),
                ("houdini_delete_node", '{"node": "/obj/geo1"}')).startswith(
        "SYNAPSE ran 2 scene-changing calls the check does not follow")
    # A geo, a box inside it, the geo deleted: both of the turn's own nodes.
    assert line(("houdini_create_node", '{"parent": "/obj", "type": "geo", "name": "g"}'),
                ("houdini_create_node", '{"parent": "/obj/g", "type": "box", "name": "b"}'),
                ("houdini_delete_node", '{"node": "/obj/g"}')).startswith(
        "SYNAPSE made and removed 2 nodes; the scene is as it was")
    # No name (Houdini picks one), or a delete of another path: not proven.
    assert line(("houdini_create_node", '{"parent": "/obj", "type": "box"}'),
                ("houdini_delete_node", '{"node": "/obj/box1"}')).startswith("SYNAPSE ran 2")
    assert line(("houdini_create_node", '{"parent": "/obj", "type": "box", "name": "box1"}'),
                ("houdini_delete_node", '{"node": "/obj/box2"}')).startswith("SYNAPSE ran 2")
    # A delete before the create it would match does not count.
    assert line(("houdini_delete_node", '{"node": "/obj/a"}'),
                ("houdini_create_node", '{"parent": "/obj", "type": "box", "name": "a"}')
                ).startswith("SYNAPSE ran 2")


def test_net_changes_counts_distinct_made_and_changed_nodes():
    assert cv.net_changes(_record(made=["/a", "/b"])) == 2
    assert cv.net_changes(_record(made=["/a"], changed=["/a", "/c"])) == 2
    assert cv.net_changes(_record(state="unchanged")) == 0


def _clamp_record():
    """Live: rows asked 1 twice on a Sphere whose rows clamp to 3."""
    entry = {"node": "/obj/geo/sphere1", "parm": "rows", "value": 1, "asked": 1,
             "landed": 3, "as_asked": False}
    off = {"node": "/obj/geo/sphere1", "parm": "rows", "asked": 1, "landed": 3}
    return _record(state="unchanged", set=[dict(entry), dict(entry)],
                   landed_differently=[dict(off), dict(off)])


def test_a_parm_tried_twice_is_one_row_and_one_count():
    """The old row listed 4 rows ("rows asked 1, landed 3" twice and "rows
    set to 1, reads 3" twice) under "2 values landed differently · 2 values
    not as set"."""
    rec = _clamp_record()
    scene = _Hou({"/obj/geo/sphere1": _Node({"rows": _Parm(3)})})
    readback = cv.scene_readback(rec, scene)
    assert readback["differs"] == [("/obj/geo/sphere1", "rows", 1, 3)]
    text, tone, rows = cv.turn_row(rec, readback, credit=_calls(
        ("houdini_set_parm", '{"node": "/obj/geo/sphere1"}'),
        ("houdini_set_parm", '{"node": "/obj/geo/sphere1"}')))
    # Both sources speak of rows: one row, the scene's wording.
    assert rows == [("/obj/geo/sphere1", "rows set to 1, reads 3")]
    assert text == ("SYNAPSE's changes did not land as asked · 1 value not as set · "
                    "Edits read back from the scene, not the reply's words") and tone == "warn"
    # Calls only (the scene half did not run): one row, the calls' wording.
    text, tone, rows = cv.turn_row(rec)
    assert rows == [("/obj/geo/sphere1", "rows asked 1, landed 3")]
    assert text == ("SYNAPSE's changes did not land as asked · 1 value landed differently · "
                    "Counted from the tool calls, not the reply's words")


def test_readback_compares_the_last_set_of_a_parm_only():
    # rows=1 (clamped) then rows=3: the scene holds the last write, as asked.
    rec = _record(set=[{"node": "/s", "parm": "rows", "value": 1},
                       {"node": "/s", "parm": "rows", "value": 3},
                       {"node": "/s", "parm": "cols", "value": 9}])
    rb = cv.scene_readback(rec, _Hou({"/s": _Node({"rows": _Parm(3), "cols": _Parm(4)})}))
    assert rb["differs"] == [("/s", "cols", 9, 4)] and rb["not_compared"] == 0


def test_landed_and_differs_on_different_parms_each_keep_their_row():
    rec = _record(state="unchanged", landed_differently=[
        {"node": "/s", "parm": "rows", "asked": 1, "landed": 3},
        {"node": "/s", "parm": "cols", "asked": 1, "landed": 3}])
    text, _, rows = cv.turn_row(rec, {"missing": [], "not_compared": 0,
                                      "differs": [("/s", "rows", 1, 3)]})
    assert rows == [("/s", "cols asked 1, landed 3"), ("/s", "rows set to 1, reads 3")]
    assert "1 value landed differently" in text and "1 value not as set" in text


# ---------------------------------------------------------------- 4 · paths
def test_detail_path_reads_only_a_whole_path():
    assert cv.detail_path('{"node": "/obj/geo1", "parm": "tx"}') == "/obj/geo1"
    assert cv.detail_path('{"node": "/obj/ge') is None


# ================================================================ Qt wiring
sys.modules.setdefault("hou", types.ModuleType("hou"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SYNAPSE_REDUCED_MOTION", "1")
if not os.environ.get("SYNAPSE_PANEL_SETTINGS"):
    os.environ["SYNAPSE_PANEL_SETTINGS"] = os.path.join(
        tempfile.mkdtemp(prefix="synapse_capview_"), "panel_settings.json")

try:
    from PySide6 import QtWidgets
    _HAVE_QT = "PySide" in getattr(QtWidgets.QApplication, "__module__", "")
except Exception:  # pragma: no cover
    _HAVE_QT = False

qt = pytest.mark.skipif(not _HAVE_QT, reason="PySide unavailable - run via hython")
_APP = None


def _app():
    global _APP
    if _APP is None:
        _APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    return _APP


@pytest.fixture(autouse=True)
def _no_armed_freeze_chain():
    """A composed panel arms the process-wide FreezeChain; stop it per test."""
    yield
    try:
        from synapse.server.freeze_chain import shutdown_freeze_chain
        shutdown_freeze_chain()
    except Exception:
        pass


@pytest.fixture
def panel_class():
    """``SynapsePanel`` for tests that run its real methods on a fake ``self``.

    This file's own Qt stand-in (tests/qt_stub_window.py), so the result never
    depends on which test file ran first. With real, file-backed PySide6
    (hython) nothing is planted and the real class is used. Without it, a rich
    in-memory PySide6 stub is live only while synapse_panel imports, then
    removed by identity. A synapse_panel left in sys.modules by another file's
    thinner stub, whose SynapsePanel is not a real class, is imported again
    under this stand-in.

    Covers: the panel's own Python (session store moves, Save As follow-up,
    the messages it posts) on an object standing in for the panel. Cannot
    cover: widgets, layout, signals, painting or anything that needs a
    QApplication; those tests stay under @qt and run only with real Qt."""
    tests_dir = os.path.dirname(_HERE)
    if tests_dir not in sys.path:
        sys.path.insert(0, tests_dir)
    from qt_stub_window import qt_stub_window

    def _real(module):
        cls = getattr(module, "SynapsePanel", None)
        return isinstance(cls, type) and "_follow_save_as" in vars(cls)

    with qt_stub_window():
        from synapse.panel import synapse_panel as module
        if not _real(module):
            sys.modules.pop("synapse.panel.synapse_panel", None)
            import importlib
            module = importlib.import_module("synapse.panel.synapse_panel")
    assert _real(module), "SynapsePanel did not import as a real class"
    return module.SynapsePanel


def _panel():
    _app()
    from synapse.panel.synapse_panel import SynapsePanel
    p = SynapsePanel()
    p.resize(340, 760)
    p.show()
    _app().processEvents()
    p._set_face("direct")
    _app().processEvents()
    return p


def _dispose(p):
    """Close a test panel and stop its timers: a closed panel left with a
    live health timer keeps scanning gc for the bridge every 4 s for the
    rest of the worker's run."""
    from PySide6.QtCore import QTimer
    for t in p.findChildren(QTimer):
        t.stop()
    p.close()
    p.deleteLater()
    _app().processEvents()


@qt
def test_overflow_build_hda_is_on(monkeypatch):
    # 5.111: the item is offered only in unrestricted mode.
    monkeypatch.delenv("SYNAPSE_WORKER_PROFILE", raising=False)
    monkeypatch.setenv("SYNAPSE_WORKER_TOOL_MODE", "unrestricted")
    p = _panel()
    try:
        menu = p._build_overflow_menu()
        acts = {a.text(): a for a in menu.actions()}
        assert acts["New conversation"].isEnabled()
        assert acts["Build HDA…"].isEnabled()
    finally:
        p.close()


@qt
def test_receipt_carries_the_turn_check(monkeypatch):
    p = _panel()
    try:
        p._turn_tools = [
            ("houdini_create_node", "ok", json.dumps({"parent": "/stage", "type": "light", "name": "key"})),
            ("houdini_set_parm", "ok", json.dumps({"node": "/stage/key", "parm": "x", "value": 1})),
            ("synapse_inspect_scene", "ok", "{}"),
        ]
        credit = p._turn_evidence()[0]
        # Houdini named the node key1: the check's real path is listed.
        rec = _record(made=["/stage/key1"], changed=["/stage/key1"],
                      set=[{"node": "/stage/key1", "parm": "x", "value": 1}])
        hou = sys.modules["hou"]
        monkeypatch.setattr(hou, "node", _Hou({"/stage/key1": _Node({"x": _Parm(1)})}).node,
                            raising=False)
        p._fill_turn_receipt(credit, rec)
        _app().processEvents()
        # Two calls, one node made: the net change is said once, in words, and
        # what it was checked against sits on its own line.
        assert p._receipt_badge.text() == "1 CHANGE" and p._receipt_badge.isHidden()
        assert p._receipt_stamp.text() == "1 made"
        assert p._receipt_source.text() == "Edits read back from the scene, not the reply's words"
        assert not p._receipt_source.isHidden()
        # The scene half failing falls back to the calls-only line.
        monkeypatch.setattr(hou, "node", lambda _p: 1 / 0, raising=False)
        p._fill_turn_receipt(credit, rec)
        assert p._receipt_stamp.text() == "1 made"
        assert p._receipt_source.text() == "Counted from the tool calls, not the reply's words"
        # No check from the worker: dispatch log only.
        p._fill_turn_receipt([], None)
        assert not p._turn_receipt.isHidden() and p._receipt_badge.isHidden()
        assert p._receipt_history.isHidden()
        assert p._receipt_stamp.text() == "SYNAPSE made no changes this turn"
        assert p._receipt_source.isHidden()      # an old source line never lingers
        assert p._receipt_stamp.property("tone") == "muted"
        p._fill_turn_receipt([], _record(state="failed", failed=[
            {"tool": "a", "node": "/x", "why": "w"}, {"tool": "b", "node": "", "why": "v"}]))
        assert p._receipt_stamp.property("tone") == "warn"
    finally:
        p.close()


@qt
def test_a_net_zero_turn_shows_no_badge_and_keeps_the_history_note(monkeypatch):
    """The old row showed "2 CHANGES" (len(credit)) beside a line that said
    the turn changed nothing."""
    p = _panel()
    try:
        p._turn_tools = [
            ("houdini_create_node", "ok", json.dumps({"parent": "/obj", "type": "box", "name": "box1"})),
            ("houdini_delete_node", "ok", json.dumps({"node": "/obj/box1"})),
        ]
        credit = p._turn_evidence()[0]
        assert len(credit) == 2
        monkeypatch.setattr(sys.modules["hou"], "node", _Hou({}).node, raising=False)
        p._fill_turn_receipt(credit, _record(state="unchanged"))
        _app().processEvents()
        assert p._receipt_stamp.text().startswith(
            "SYNAPSE made and removed 1 node; the scene is as it was")
        assert p._receipt_badge.isHidden()
        assert not p._receipt_history.isHidden() and not p._turn_receipt.isHidden()
        # A normal two-node create: one line, one count.
        p._turn_tools = [
            ("houdini_create_node", "ok", json.dumps({"parent": "/obj", "type": "geo", "name": "a"})),
            ("houdini_create_node", "ok", json.dumps({"parent": "/obj", "type": "geo", "name": "b"})),
        ]
        credit = p._turn_evidence()[0]
        monkeypatch.setattr(sys.modules["hou"], "node",
                            _Hou({"/obj/a": _Node({}), "/obj/b": _Node({})}).node, raising=False)
        p._fill_turn_receipt(credit, _record(made=["/obj/a", "/obj/b"]))
        assert p._receipt_badge.isHidden()
        assert p._receipt_stamp.text() == "2 made"
        assert p._receipt_source.text() == "Edits read back from the scene, not the reply's words"
        # No check from the worker: the call count, with no claim of a check.
        p._fill_turn_receipt(credit, None)
        assert p._receipt_badge.isHidden()
        assert p._receipt_stamp.text() == "2 changes" and p._receipt_source.isHidden()
    finally:
        p.close()


def test_no_change_line_speaks_only_for_synapse_calls():
    assert cv.no_change_line() == ("SYNAPSE made no changes this turn", "muted")
    assert cv.no_change_line(2, 0) == ("No changes confirmed · 2 attempts failed. Check the scene.", "warn")
    assert cv.no_change_line(1, 0)[0].endswith("1 attempt failed. Check the scene.")
    # A call that ran with misses may have written part of the work.
    text, tone = cv.no_change_line(1, 1)
    assert text == "No changes confirmed · 1 call reported problems · 1 failed" and tone == "warn"
    assert "no changes" not in cv.no_change_line(0, 2)[0].lower().replace("no changes confirmed", "")
    assert cv.no_change_line(True, None)[1] == "muted"     # bool is never a count


@qt
def test_failed_scene_calls_are_named_under_a_turn_with_no_changes():
    p = _panel()
    try:
        p._turn_tools = [
            ("houdini_create_node", "failed", json.dumps({"parent": "/stage", "type": "lite"})),
            ("houdini_set_parm", "failed", json.dumps({"node": "/stage/key", "parm": "x"})),
            ("synapse_inspect_scene", "failed", "{}"),      # a read, not counted
        ]
        assert p._turn_attempts() == (2, 0)
        credit = p._turn_evidence()[0]
        assert not credit
        p._fill_turn_receipt(credit, None, p._turn_attempts())
        assert p._receipt_stamp.text() == "No changes confirmed · 2 attempts failed. Check the scene."
        assert p._receipt_badge.isHidden()
    finally:
        p.close()


def test_restore_swaps_and_never_overwrites(tmp_path):
    from synapse.server import session_store as ss
    active = str(tmp_path / "conversation.json")
    ss.save_conversation([{"role": "user", "content": "first"}], path=active, token="boot1")
    ss.load_conversation_scoped(path=active, token="boot2")     # a restart parks it
    ss.save_conversation([{"role": "user", "content": "second"}], path=active, token="boot2")
    assert ss.restore_previous_conversation(path=active)[0]["content"] == "first"
    # The conversation that was live is parked, and Restore brings it back.
    assert ss.restore_previous_conversation(path=active)[0]["content"] == "second"
    assert ss.restore_previous_conversation(path=active)[0]["content"] == "first"


@qt
def test_restore_keeps_everything_when_the_save_fails(tmp_path):
    from unittest import mock
    from synapse.server import session_store as ss
    p = _panel()
    try:
        p._conversation_path = str(tmp_path / "conversation.json")
        p._messages = [{"role": "user", "content": "keep"}]
        with mock.patch.object(ss, "save_conversation_pinned", return_value=False):
            p._restore_previous_session()
        assert p._messages == [{"role": "user", "content": "keep"}]
    finally:
        p.close()


def _every_chat(folder):
    """Every conversation content on disk in *folder*, active, parked or kept."""
    out = set()
    for name in os.listdir(folder):
        if name.endswith(".json") and not name.endswith(".owner.json") and "conversation" in name:
            with open(os.path.join(folder, name), encoding="utf-8") as fh:
                out.add(json.load(fh)[0]["content"])
    return out


@pytest.mark.parametrize("steps", [
    ["restart"],                   # restart, then restart
    ["restart", "restart"],        # restart twice, then restart
    ["restart", "restore"],        # restart, Restore, then restart
])
def test_no_sequence_of_restore_and_restart_loses_a_chat(tmp_path, steps):
    from synapse.server import session_store as ss
    active = str(tmp_path / "conversation.json")
    written = []
    for i, step in enumerate(steps):
        text = "chat%d" % i
        ss.save_conversation([{"role": "user", "content": text}], path=active, token="boot%d" % i)
        written.append(text)
        if step == "restart":
            ss.load_conversation_scoped(path=active, token="boot%d" % (i + 1))
        else:
            ss.restore_previous_conversation(path=active, token="boot%d" % i)
    if not os.path.exists(active):
        # A fresh conversation after a restart. (After Restore the active one
        # IS the restored chat; a save there continues it, so none is made.)
        ss.save_conversation([{"role": "user", "content": "last"}], path=active, token="bootL")
        written.append("last")
    ss.load_conversation_scoped(path=active, token="bootZ")     # restart
    assert set(written) <= _every_chat(str(tmp_path))


def test_save_as_onto_a_parked_folder_keeps_every_chat(tmp_path):
    from synapse.server import session_store as ss
    src = str(tmp_path / "a" / "conversation.json")
    dst = str(tmp_path / "b" / "conversation.json")
    ss.save_conversation([{"role": "user", "content": "dst-old"}], path=dst, token="boot1")
    ss.load_conversation_scoped(path=dst, token="boot2")        # a restart parks it
    ss.save_conversation([{"role": "user", "content": "dst-live"}], path=dst, token="boot2")
    ss.save_conversation([{"role": "user", "content": "src"}], path=src)
    ss.move_conversation(src, dst)
    assert {"dst-old", "dst-live", "src"} <= _every_chat(str(tmp_path / "b"))


def test_restore_leaves_an_unreadable_parked_file_in_place(tmp_path):
    from synapse.server import session_store as ss
    active = str(tmp_path / "conversation.json")
    ss.save_conversation([{"role": "user", "content": "live"}], path=active)
    prev = ss.previous_path(active)
    with open(prev, "w", encoding="utf-8") as fh:
        fh.write("{not json")
    assert ss.restore_previous_conversation(path=active) == []
    with open(prev, encoding="utf-8") as fh:
        assert fh.read() == "{not json"                    # untouched
    with open(active, encoding="utf-8") as fh:
        assert json.load(fh)[0]["content"] == "live"


def test_save_as_that_fails_partway_never_writes_over_the_destination(tmp_path, monkeypatch,
                                                                     panel_class):
    from synapse.server import session_store as ss
    src = str(tmp_path / "a" / "conversation.json")
    dst = str(tmp_path / "b" / "conversation.json")
    ss.save_conversation([{"role": "user", "content": "src"}], path=src)
    ss.save_conversation([{"role": "user", "content": "dst-own"}], path=dst)
    real = os.replace

    def locked(a, b):
        if a == dst:
            raise OSError("in use")
        return real(a, b)
    real_move = ss.shutil.move

    def locked_move(a, b):
        if a == dst:
            raise OSError("in use")
        return real_move(a, b)
    monkeypatch.setattr(ss.os, "replace", locked)
    monkeypatch.setattr(ss.shutil, "move", locked_move)
    monkeypatch.setattr(ss, "conversation_path", lambda path=None: path or dst)
    said = []
    fake = types.SimpleNamespace(
        _conversation_rebind_pending=False, _conversation_path=src,
        _messages=[{"role": "user", "content": "src"}, {"role": "assistant", "content": "more"}],
        _chat=types.SimpleNamespace(append_system_message=said.append))
    panel_class._follow_save_as(fake)
    monkeypatch.setattr(ss.os, "replace", real)
    monkeypatch.setattr(ss.shutil, "move", real_move)
    with open(dst, encoding="utf-8") as fh:
        assert json.load(fh)[0]["content"] == "dst-own"     # never overwritten
    with open(src, encoding="utf-8") as fh:
        assert len(json.load(fh)) == 2                       # live chat saved at the source
    assert fake._conversation_path == src and said


def test_readback_compares_a_list_value_component_by_component():
    class _Tuple:
        def eval(self):
            return (1.0, 0.5, 0.25)

    node = _Node({})
    node.parmTuple = lambda name: _Tuple() if name == "color" else None
    hou = _Hou({"/l": node})
    ok = cv.scene_readback(_record(set=[{"node": "/l", "parm": "color", "value": [1, 0.5, 0.25]}]), hou)
    bad = cv.scene_readback(_record(set=[{"node": "/l", "parm": "color", "value": [1, 0.5, 0.3]}]), hou)
    assert ok["differs"] == [] and ok["not_compared"] == 0
    assert bad["differs"] == [("/l", "color", [1, 0.5, 0.3], [1.0, 0.5, 0.25])]


def test_the_worker_record_drives_the_row_end_to_end():
    """Contract check against the worker half (panel/turn_check.py): a real
    record, built from calls, read back against a fake scene."""
    T = pytest.importorskip("synapse.panel.turn_check")
    use = {"type": "tool_use", "id": "c1", "name": "houdini_set_parm",
           "input": {"node": "/stage/key", "parm": "exposure", "value": 2.0}}
    res = {"type": "tool_result", "tool_use_id": "c1", "is_error": False,
           "content": json.dumps({"node": "/stage/key", "parm": "exposure", "value": 2.0,
                                  "observed": 2.0, "mismatch": False})}
    msgs = [{"role": "user", "content": "set the exposure"},
            {"role": "assistant", "content": [use]}, {"role": "user", "content": [res]},
            {"role": "assistant", "content": [{"type": "text", "text": "Done."}]}]
    rec = T.build_turn_check(msgs, [], {"outcome": "completed", "cap": None}, T.reply_text(msgs))
    assert cv.turn_check(rec) is rec
    same = _Hou({"/stage/key": _Node({"exposure": _Parm(2.0)})})
    text, tone, rows = cv.turn_row(rec, cv.scene_readback(rec, same))
    assert text == "1 changed · Edits read back from the scene, not the reply's words" and tone == "ok"
    moved = _Hou({"/stage/key": _Node({"exposure": _Parm(0.5)})})
    text, tone, rows = cv.turn_row(rec, cv.scene_readback(rec, moved))
    assert "1 value not as set" in text and tone == "warn"
    assert rows == [("/stage/key", "exposure set to 2, reads 0.5")]


# ------------------------------------------------- 6 · the view of a stored chat
def _convo(turns):
    msgs = []
    for i in range(turns):
        msgs.append({"role": "user", "content": "[Context: /obj/ball]\nask %d" % i if i == 0 else "ask %d" % i})
        msgs.append({"role": "assistant", "content": [
            {"type": "text", "text": "looking"},
            {"type": "tool_use", "id": "t%d" % i, "name": "synapse_inspect_scene", "input": {}}]})
        msgs.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t%d" % i, "content": "{}"}]})
        msgs.append({"role": "assistant", "content": [{"type": "text", "text": "answer %d" % i}]})
    return msgs


def test_calls_that_ran_with_problems_are_on_the_checked_row():
    """A call that ran but reported misses (warn) has no field in the turn
    check; the panel passes its dispatch-log count and the row says so."""
    text, tone, _ = cv.turn_row(_record(made=["/stage/key"]), warned=2)
    assert text == ("1 made · 2 calls reported problems · "
                    "Counted from the tool calls, not the reply's words") and tone == "warn"
    assert "reported problems" not in cv.turn_row(_record(made=["/a"]))[0]


def test_history_view_shows_what_the_artist_and_synapse_said():
    rows, shown, total = cv.history_for_view(_convo(2))
    assert rows == [("user", "ask 0"), ("synapse", "looking"), ("synapse", "answer 0"),
                    ("user", "ask 1"), ("synapse", "looking"), ("synapse", "answer 1")]
    assert shown == total == 8 and cv.history_cut_line(shown, total) == ""


def test_history_view_cut_always_says_how_much_the_model_holds():
    rows, shown, total = cv.history_for_view(_convo(25), max_turns=20)
    assert rows[0] == ("user", "ask 5") and total == 100 and shown == 80
    assert cv.history_cut_line(shown, total) == \
        "Showing the last 80 of 100 messages. The model holds all 100."


@qt
def test_restore_draws_the_restored_chat_and_says_when_it_is_cut(tmp_path):
    p = _panel()
    try:
        from synapse.server import session_store
        path = str(tmp_path / "conversation.json")
        # An earlier boot's chat parks when this boot loads the scene.
        assert session_store.save_conversation(_convo(25), path, token="earlier-boot")
        assert session_store.load_conversation_scoped(path, token="this-boot") == (
            [], "previous_parked")
        p._conversation_path = path
        p._messages = []
        p._chat.clear()
        assert "ask" not in p._chat.toPlainText()
        p._restore_previous_session()
        text = p._chat.toPlainText()
        assert len(p._messages) == 100
        assert "Showing the last 80 of 100 messages. The model holds all 100." in text
        assert "ask 24" in text and "answer 24" in text and "ask 5" in text
        assert "ask 4\n" not in text and "Restored 100 messages" in text
    finally:
        _dispose(p)


@qt
def test_the_chat_scrolls_to_the_newest_line_when_asked():
    p = _panel()
    try:
        for i in range(60):
            p._chat.append_system_message("line %d" % i)
        bar = p._chat.verticalScrollBar()
        bar.setValue(0)
        p._scroll_chat_to_end()
        assert bar.value() == bar.maximum()
    finally:
        _dispose(p)


def test_failed_call_cannot_establish_zero_changes():
    rec = _record(state="unchanged", failed=[{"tool": "houdini_set_parm"}])
    text, tone, _ = cv.turn_row(rec)
    assert "Check the scene" in text and "made no changes" not in text
    assert tone == "warn"


@qt
def test_hda_failure_cannot_certify_automatic_rollback():
    from synapse.panel.hda_views import ResultView

    panel = _panel()
    view = ResultView(panel)
    try:
        for rollback in (True, False):
            view.populate({"success": False, "detail": "save failed", "rollback": rollback})
            text = view.validation_label.text()
            assert "save failed" in text and "Partial changes may remain" in text
            assert "rolled back" not in text
    finally:
        panel.close()
