"""The panel says what SYNAPSE can do, and no more (capability_view + wiring).

Five surfaces, each tied to a real capability:

1. The receipt line under a finished turn, from the worker's
   ``last_turn_check`` and a read-back of the scene (fake ``hou`` here).
2. The change receipt lists the nodes a turn changed; a row selects them.
3. Palette rows whose tool the panel's model cannot run are dimmed with the
   reason, and picking one sends nothing.
4. The composer's working line names the step while a task runs.
5. The context line and New conversation (parked, never deleted).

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
    assert text == "1 made, 1 changed · Checked against this turn's calls and the scene" and tone == "ok"
    text, tone, _ = cv.turn_row(_record(state="unchanged"))
    assert text == "SYNAPSE made no changes this turn · Checked against this turn's calls"
    assert tone == "muted"
    text, tone, rows = cv.turn_row(_record(state="failed", failed=[
        {"tool": "houdini_create_node", "node": "/stage", "why": "unknown node type 'lite'"},
        {"tool": "houdini_set_parm", "node": "/stage/key", "why": "no parm 'energy'"}]))
    assert text.startswith("Creating nodes on /stage failed: unknown node type 'lite'") and tone == "warn"
    assert rows == [("/stage/key", "Setting parameters on /stage/key failed: no parm 'energy'")]
    text, tone, _ = cv.turn_row(_record(state="stopped", stop_reason="rounds_cap", made=["/a"]))
    assert text == ("Stopped at the round limit · 1 made before the stop · the request is "
                    "not finished · Checked against this turn's calls") and tone == "warn"
    assert cv.turn_row(_record(state="stopped", stop_reason="artist"))[0].startswith(
        "Stopped by you · the request is not finished")
    assert cv.turn_row(_record(state="stopped", stop_reason="zzz"))[0].startswith("Stopped ·")
    text, tone, rows = cv.turn_row(_record(made=["/a"], unbacked={"display": "x"}),
                                   {"missing": ["/a"], "differs": [("/a", "x", 1, 2)], "not_compared": 2})
    assert "1 node not in the scene" in text and "1 value not as set" in text
    assert "2 not compared" in text and "the reply claims work no call did" in text
    assert rows == [("/a", "not in the scene"), ("/a", "x set to 1, reads 2")]
    for state in cv.TURN_STATES:
        assert "verif" not in cv.turn_row(_record(state=state))[0].lower()


# ---------------------------------------------------------------- 2 · receipt
def test_receipt_rows_name_the_created_node_and_merge_verbs():
    credit = [
        ("DECISION", "houdini_create_node",
         "Undo: Ctrl+Z · " + json.dumps({"parent": "/stage", "type": "light", "name": "key"})),
        ("DECISION", "houdini_set_parm", json.dumps({"node": "/stage/key", "parm": "x", "value": 2})),
        ("DECISION", "houdini_create_node", json.dumps({"parent": "/stage", "type": "camera"})),
        ("DECISION", "houdini_connect_nodes", '{"source": "/stage/key", "tar'),   # cut summary
        ("DECISION", "houdini_set_parm", "no path at all"),
    ]
    assert cv.receipt_rows(credit) == [("/stage/key", "created, edited"),
                                       ("/stage", "created inside")]
    assert cv.receipt_rows(None) == [] and cv.receipt_rows([("bad",)]) == []


# ---------------------------------------------------------------- 3 · rows
def _policy(refused):
    return lambda name: (name not in refused, "why")


def test_row_availability_policy_beats_roster_and_unknown_never_dims():
    allowed = _policy({"houdini_hda_package"})
    assert cv.row_availability(("houdini_hda_package",), None, allowed) == cv.REASON_REFUSED
    assert cv.row_availability(("houdini_hda_package",), {"x"}, allowed) == cv.REASON_REFUSED
    assert cv.row_availability(("houdini_create_material",), {"houdini_create_node"}, allowed) \
        == cv.REASON_OFF_ROSTER
    assert cv.row_availability(("houdini_create_material",), None, allowed) is None
    assert cv.row_availability((), {"a"}, allowed) is None


def test_the_real_policy_refuses_hda_packaging_for_the_panel_worker():
    """The row and the overflow item exist because this is true on master."""
    assert cv.row_availability(("houdini_hda_package",)) == cv.REASON_REFUSED
    assert cv.row_availability(("houdini_create_node",)) is None


def test_roster_memory_is_per_engine():
    cv.forget_rosters()
    try:
        assert cv.roster_for("panel", "local/qwen") is None
        cv.remember_roster("panel", "local/qwen", ["a", "b", 3])
        assert cv.roster_for("panel", "local/qwen") == frozenset({"a", "b"})
        assert cv.roster_for("panel", "cloud/opus") is None
    finally:
        cv.forget_rosters()


def test_prompt_rows_carry_their_tool():
    from synapse.panel.command_palette import COMMAND_PROMPTS, build_palette_entries
    hda_prompt = COMMAND_PROMPTS["/hda"][1]
    rows = {e.command: e for e in build_palette_entries(force_rebuild=True)}
    assert rows[hda_prompt].requires == ("houdini_hda_package",)


# ---------------------------------------------------------------- 4 · step
def test_step_line_says_only_what_is_known():
    assert cv.step_line(2, None, "houdini_set_parm", 10, "/stage/key") == \
        "Round 2 · setting parameters (10) · /stage/key"
    assert cv.step_line(1, None, waiting=True) == "Round 1 · waiting for the model"
    assert cv.step_line(None, None, waiting=True) == "Waiting for the model"
    assert cv.step_line(3, 6, "houdini_create_node", 1) == "Round 3 of 6 · creating nodes"
    assert cv.step_line(None, None, "synapse_brand_new_tool") == "Brand new tool"
    assert cv.step_line() == ""
    assert cv.detail_path('{"node": "/obj/geo1", "parm": "tx"}') == "/obj/geo1"
    assert cv.detail_path('{"node": "/obj/ge') is None


# ---------------------------------------------------------------- 5 · context
def test_context_line_is_quiet_until_it_matters():
    assert cv.context_line(None) == ""
    assert cv.context_line({"last_prompt": None, "context_window": 16384}) == ""
    assert cv.context_line({"last_prompt": 4000, "context_window": 16384}) == ""
    assert cv.context_line({"last_prompt": 9000, "context_window": 16384}) == "Context 55% of 16k"
    assert cv.context_line({"last_prompt": 13000, "context_window": 16384}) == \
        "Context 79% of 16k · start a new conversation"


def test_park_keeps_an_older_parked_conversation(tmp_path):
    from synapse.server import session_store as ss
    active = str(tmp_path / "conversation.json")
    assert ss.park_current_conversation(path=active) is False
    ss.save_conversation([{"role": "user", "content": "one"}], path=active)
    assert ss.park_current_conversation(path=active, stamp="T1") is True
    assert not os.path.exists(active)
    ss.save_conversation([{"role": "user", "content": "two"}], path=active)
    assert ss.park_current_conversation(path=active, stamp="T2") is True
    prev = ss.previous_path(active)
    with open(prev, encoding="utf-8") as fh:
        assert json.load(fh)[0]["content"] == "two"
    kept = prev[:-len(".json")] + ".T2.json"
    with open(kept, encoding="utf-8") as fh:
        assert json.load(fh)[0]["content"] == "one"
    assert ss.restore_previous_conversation(path=active)[0]["content"] == "two"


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


@qt
def test_palette_dims_a_refused_row_and_picking_it_sends_nothing():
    _app()
    from synapse.panel.tool_palette import ToolPalette, _REASON_ROLE
    pal = ToolPalette(scale=1.0)
    pal.availability = lambda row: cv.row_availability(row.get("requires"))
    pal._refilter("")
    items = [pal._list.item(i) for i in range(pal._list.count())]
    hda = [it for it in items if it.text().strip() == "Make a digital asset"]
    assert hda and hda[0].data(_REASON_ROLE) == cv.REASON_REFUSED
    assert "Not available here" in hda[0].toolTip()
    sent, said = [], []
    pal.command_selected.connect(sent.append)
    pal.unavailable.connect(said.append)
    pal.show()
    pal._choose(hda[0])
    assert sent == [] and said == [cv.REASON_REFUSED]
    ok = [it for it in items if it.data(_REASON_ROLE) is None and it.data(0x0100)]
    assert ok, "rows the worker can run stay plain"
    pal.close()


@qt
def test_overflow_build_hda_says_why_it_is_off():
    p = _panel()
    try:
        menu = p._build_overflow_menu()
        acts = {a.text(): a for a in menu.actions()}
        assert "New conversation" in acts
        hda = acts["Build HDA…"]
        assert not hda.isEnabled() and hda.toolTip() == cv.REASON_REFUSED
        assert menu.toolTipsVisible()
    finally:
        p.close()


@qt
def test_working_line_takes_the_hint_and_gives_it_back():
    p = _panel()
    try:
        assert p._khint.text() == "Enter sends"
        p._set_busy(True)
        p._worker = types.SimpleNamespace(_progress=(2, None), isRunning=lambda: False)
        p._on_tool_status("houdini_set_parm", "running", '{"node": "/stage/key", "parm": "a"}')
        p._on_tool_status("houdini_set_parm", "running", '{"node": "/stage/key", "parm": "b"}')
        assert p._khint.text() == "Round 2 · setting parameters (2) · /stage/key"
        p._on_activity("Checking the reply against the scene…")
        assert p._khint.text() == "Round 2 · Checking the reply against the scene…"
        p._on_activity("Waiting for model response…")
        assert p._khint.text() == "Round 2 · waiting for the model"
        p._worker = None
        p._set_busy(False)
        assert p._khint.text() == "Enter sends"
    finally:
        p.close()


@qt
def test_receipt_lists_changed_nodes_and_carries_the_turn_check(monkeypatch):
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
        p._fill_turn_receipt(p._turn_changes(credit), rec)
        _app().processEvents()
        assert p._receipt_badge.text() == "2 CHANGES"
        assert p._receipt_stamp.text() == \
            "1 made · Checked against this turn's calls and the scene"
        assert p._receipt_toggle.isVisible() and p._receipt_list.isHidden()
        p._toggle_receipt_list()
        rows = [b.text() for b in p._receipt_list.findChildren(QtWidgets.QAbstractButton)]
        assert rows == ["created   /stage/key1"]
        # The scene half failing falls back to the calls-only line.
        monkeypatch.setattr(hou, "node", lambda _p: 1 / 0, raising=False)
        p._fill_turn_receipt(p._turn_changes(credit), rec)
        assert p._receipt_stamp.text() == "1 made · Checked against this turn's calls"
        # No check from the worker: dispatch log only.
        p._fill_turn_receipt([], None)
        assert not p._turn_receipt.isHidden() and p._receipt_badge.isHidden()
        assert p._receipt_revert.isHidden()
        assert p._receipt_stamp.text() == "SYNAPSE made no changes this turn"
        assert p._receipt_stamp.property("tone") == "muted"
        # A failure row with no node is plain text, not a button.
        p._fill_turn_receipt([], _record(state="failed", failed=[
            {"tool": "a", "node": "/x", "why": "w"}, {"tool": "b", "node": "", "why": "v"}]))
        assert p._receipt_stamp.property("tone") == "warn"
        p._toggle_receipt_list()
        assert [b.text() for b in p._receipt_list.findChildren(QtWidgets.QAbstractButton)] == []
    finally:
        p.close()


@qt
def test_new_conversation_parks_and_clears(tmp_path):
    from unittest import mock
    from synapse.server import session_store as ss
    p = _panel()
    try:
        active = str(tmp_path / "conversation.json")
        p._conversation_path = active
        p._messages = [{"role": "user", "content": "keep me"}]
        with mock.patch.object(ss, "_write_owner", lambda *a, **k: None):
            assert p._send("/new") is True
        assert p._messages == []
        with open(ss.previous_path(active), encoding="utf-8") as fh:
            assert json.load(fh)[0]["content"] == "keep me"
        assert "parked" in p._chat.toPlainText()
    finally:
        p.close()


def test_no_change_line_speaks_only_for_synapse_calls():
    assert cv.no_change_line() == ("SYNAPSE made no changes this turn", "muted")
    assert cv.no_change_line(2, 0) == ("SYNAPSE made no changes · 2 attempts failed", "warn")
    assert cv.no_change_line(1, 0)[0].endswith("1 attempt failed")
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
        p._fill_turn_receipt(p._turn_changes(credit), None, p._turn_attempts())
        assert p._receipt_stamp.text() == "SYNAPSE made no changes · 2 attempts failed"
        assert p._receipt_badge.isHidden() and p._receipt_toggle.isHidden()
    finally:
        p.close()


def test_park_raises_and_puts_back_on_io_error(tmp_path, monkeypatch):
    from synapse.server import session_store as ss
    active = str(tmp_path / "conversation.json")
    ss.save_conversation([{"role": "user", "content": "old"}], path=active)
    ss.park_current_conversation(path=active, stamp="T1")
    ss.save_conversation([{"role": "user", "content": "live"}], path=active)
    real = os.replace
    prev = ss.previous_path(active)

    def flaky(src, dst):
        if src == active:
            raise OSError("locked")
        return real(src, dst)
    monkeypatch.setattr(ss.os, "replace", flaky)
    with pytest.raises(OSError):
        ss.park_current_conversation(path=active, stamp="T2")
    monkeypatch.setattr(ss.os, "replace", real)
    with open(active, encoding="utf-8") as fh:
        assert json.load(fh)[0]["content"] == "live"
    with open(prev, encoding="utf-8") as fh:
        assert json.load(fh)[0]["content"] == "old"      # put back


def test_restore_swaps_and_never_overwrites(tmp_path):
    from synapse.server import session_store as ss
    active = str(tmp_path / "conversation.json")
    ss.save_conversation([{"role": "user", "content": "first"}], path=active)
    ss.park_current_conversation(path=active)
    ss.save_conversation([{"role": "user", "content": "second"}], path=active)
    assert ss.restore_previous_conversation(path=active)[0]["content"] == "first"
    # The conversation that was live is parked, and Restore brings it back.
    assert ss.restore_previous_conversation(path=active)[0]["content"] == "second"
    assert ss.restore_previous_conversation(path=active)[0]["content"] == "first"


@qt
def test_off_roster_row_dims_but_still_sends():
    _app()
    from synapse.panel.tool_palette import ToolPalette, _REASON_ROLE
    pal = ToolPalette(scale=1.0)
    pal.availability = lambda row: (cv.REASON_OFF_ROSTER if row.get("requires")
                                    and not cv.blocks(cv.row_availability(row.get("requires")))
                                    else cv.row_availability(row.get("requires")))
    pal._refilter("")
    items = [pal._list.item(i) for i in range(pal._list.count())]
    soft = [it for it in items if it.data(_REASON_ROLE) == cv.REASON_OFF_ROSTER and it.data(0x0100)]
    assert soft and "May not work with this model" in soft[0].toolTip()
    sent, said = [], []
    pal.command_selected.connect(sent.append)
    pal.unavailable.connect(said.append)
    pal.show()
    pal._choose(soft[0])
    assert sent and said == []
    pal.close()


@qt
def test_new_then_restore_loses_nothing(tmp_path):
    from synapse.server import session_store as ss
    p = _panel()
    try:
        active = str(tmp_path / "conversation.json")
        p._conversation_path = active
        p._messages = [{"role": "user", "content": "A"}]
        assert p._new_conversation()
        assert p._context_stale and p._messages == []
        p._messages = [{"role": "user", "content": "B"}]
        p._restore_previous_session()
        assert p._messages[0]["content"] == "A"
        p._restore_previous_session()
        assert p._messages[0]["content"] == "B"
    finally:
        p.close()


@qt
def test_new_keeps_everything_when_the_save_fails(tmp_path):
    from unittest import mock
    from synapse.server import session_store as ss
    p = _panel()
    try:
        p._conversation_path = str(tmp_path / "conversation.json")
        p._messages = [{"role": "user", "content": "keep"}]
        with mock.patch.object(ss, "save_conversation_pinned", return_value=False):
            assert p._new_conversation() is False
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
    ["new"],                       # New, then restart
    ["new", "new"],                # New twice, then restart
    ["new", "restore"],            # New, Restore, then restart
])
def test_no_sequence_of_new_restore_and_restart_loses_a_chat(tmp_path, steps):
    from synapse.server import session_store as ss
    active = str(tmp_path / "conversation.json")
    written = []
    for i, step in enumerate(steps):
        text = "chat%d" % i
        ss.save_conversation([{"role": "user", "content": text}], path=active, token="boot1")
        written.append(text)
        if step == "new":
            ss.park_current_conversation(path=active, stamp="S%d" % i)
        else:
            ss.restore_previous_conversation(path=active, token="boot1")
    if not os.path.exists(active):
        # A fresh conversation after New. (After Restore the active one IS
        # the restored chat; a save there continues it, so none is made.)
        ss.save_conversation([{"role": "user", "content": "last"}], path=active, token="boot1")
        written.append("last")
    ss.load_conversation_scoped(path=active, token="boot2")     # restart
    assert set(written) <= _every_chat(str(tmp_path))


def test_save_as_onto_a_parked_folder_keeps_every_chat(tmp_path):
    from synapse.server import session_store as ss
    src = str(tmp_path / "a" / "conversation.json")
    dst = str(tmp_path / "b" / "conversation.json")
    ss.save_conversation([{"role": "user", "content": "dst-old"}], path=dst)
    ss.park_current_conversation(path=dst, stamp="P")
    ss.save_conversation([{"role": "user", "content": "dst-live"}], path=dst)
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
    assert text == "1 changed · Checked against this turn's calls and the scene" and tone == "ok"
    moved = _Hou({"/stage/key": _Node({"exposure": _Parm(0.5)})})
    text, tone, rows = cv.turn_row(rec, cv.scene_readback(rec, moved))
    assert "1 value not as set" in text and tone == "warn"
    assert rows == [("/stage/key", "exposure set to 2, reads 0.5")]
