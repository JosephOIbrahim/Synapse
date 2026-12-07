"""SYNAPSE never moves the artist's selection or view out from under them.

Red on v5.105.0: a Solaris build always selected its new nodes, changed the
current node and moved the Network Editor's view (measured live on 22.0.400:
a selection of 5 nodes became 1). Now it does so only while the selection, the
current node and the view are exactly what SYNAPSE last saw.

Fakes follow the H22.0.400 names in the introspected symbol table:
hou.selectedNodes, hou.NetworkEditor.{name,pwd,currentNode,visibleBounds},
hou.BoundingRect.{min,max}, hou.Node.inputAncestors.
"""

import os
import sys
import types
from unittest import mock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "python"))

from synapse.server import handlers_solaris_graph as graph_mod  # noqa: E402
from synapse.server import ui_hands  # noqa: E402


class _Rect:
    def __init__(self, box):
        self.box = tuple(box)

    def min(self):
        return self.box[:2]

    def max(self):
        return self.box[2:]


class _Node:
    def __init__(self, path, ancestors=()):
        self._path, self._ancestors = path, tuple(ancestors)

    def path(self):
        return self._path

    def inputAncestors(self):
        return self._ancestors


class _Editor:
    def __init__(self, name="panetab7", pwd="/stage", current="/stage/key", box=(-6.5, -8.0, 8.5, 2.0)):
        self._name, self._pwd, self.current, self.box = name, pwd, current, box

    def name(self):
        return self._name

    def pwd(self):
        return _Node(self._pwd)

    def currentNode(self):
        return _Node(self.current) if self.current else None

    def visibleBounds(self):
        return _Rect(self.box)


class NetworkBox:
    """hou.NetworkBox: no path(); parent() and sessionId() (H22 symbol table)."""
    def __init__(self, session_id, parent="/stage"):
        self._id, self._parent = session_id, parent

    def parent(self):
        return _Node(self._parent)

    def sessionId(self):
        return self._id


class _Wire:
    def __init__(self, source, target):
        self._source, self._target = source, target

    def inputNode(self): return _Node(self._source)
    def outputNode(self): return _Node(self._target)
    def outputIndex(self): return 0
    def inputIndex(self): return 0


class _World:
    """A mutable fake Houdini UI: what the artist (or SYNAPSE) changes."""
    def __init__(self):
        self.selection = ["/stage/key", "/stage/fill"]
        self.boxes = []
        self.wires = []
        self.editors = [_Editor()]
        self.ui_available = True

    def hou(self):
        return types.SimpleNamespace(
            NetworkEditor=_Editor,
            isUIAvailable=lambda: self.ui_available,
            selectedNodes=lambda: tuple(_Node(p) for p in self.selection),
            selectedItems=lambda: tuple(_Node(p) for p in self.selection) + tuple(self.boxes),
            selectedConnections=lambda: tuple(self.wires),
            ui=types.SimpleNamespace(paneTabs=lambda: tuple(self.editors)),
        )


@pytest.fixture
def world(monkeypatch):
    w = _World()
    monkeypatch.setattr(ui_hands, "hou", w.hou(), raising=False)
    monkeypatch.setattr(ui_hands, "_mouse_button_down", lambda: False)
    ui_hands.forget()
    yield w
    ui_hands.forget()


class TestArtistUntouched:
    def test_never_seen_means_hands_off_the_ui(self, world):
        # Every build from outside the panel, not only the first: nothing but
        # a panel send (or SYNAPSE's own framing) takes a baseline.
        for _ in range(3):
            assert ui_hands.artist_untouched() == (
                False, "no SYNAPSE panel turn has recorded the selection and view, "
                       "so a build from outside the panel leaves them alone")

    def test_an_unreadable_mouse_counts_as_touched(self, world, monkeypatch):
        import builtins
        real_import = builtins.__import__

        def no_qt(name, *args, **kwargs):
            if name.startswith("PySide6"):
                raise ImportError("no Qt here")
            return real_import(name, *args, **kwargs)
        monkeypatch.undo()   # the fixture's stub of _mouse_button_down
        monkeypatch.setattr(builtins, "__import__", no_qt)
        assert ui_hands._mouse_button_down() is True

    def test_nothing_changed_since_the_turn_began(self, world):
        assert ui_hands.mark_seen() > 0
        assert ui_hands.artist_untouched() == (True, None)

    def test_selection_order_is_not_a_change(self, world):
        ui_hands.mark_seen()
        world.selection.reverse()
        assert ui_hands.artist_untouched() == (True, None)

    @pytest.mark.parametrize("change, word", [
        (lambda w: w.selection.append("/stage/rim"), "selection changed"),
        (lambda w: w.selection.clear(), "selection changed"),
        (lambda w: w.boxes.append(NetworkBox(7)), "selection changed"),
        (lambda w: w.wires.append(_Wire("/stage/key", "/stage/fill")), "selection changed"),
        (lambda w: setattr(w.editors[0], "current", "/stage/fill"), "current node changed"),
        (lambda w: setattr(w.editors[0], "box", (-6.5, -8.0, 8.5, 2.5)), "view moved"),
        (lambda w: setattr(w.editors[0], "_pwd", "/obj"), "another network"),
        (lambda w: w.editors.append(_Editor(name="panetab9")), "opened or closed"),
        (lambda w: w.editors.clear(), "opened or closed"),
    ])
    def test_any_artist_change_is_seen(self, world, change, word):
        ui_hands.mark_seen()
        change(world)
        untouched, reason = ui_hands.artist_untouched()
        assert untouched is False and word in reason

    def test_float_noise_in_the_view_is_not_a_move(self, world):
        ui_hands.mark_seen()
        world.editors[0].box = (-6.5 + 1e-5, -8.0, 8.5, 2.0 - 1e-5)
        assert ui_hands.artist_untouched() == (True, None)

    def test_a_held_mouse_button_is_a_touch(self, world, monkeypatch):
        ui_hands.mark_seen()
        monkeypatch.setattr(ui_hands, "_mouse_button_down", lambda: True)
        assert ui_hands.artist_untouched() == (False, "a mouse button is down")

    def test_unreadable_state_is_a_touch(self, world):
        ui_hands.mark_seen()
        world.ui_available = False
        assert ui_hands.artist_untouched()[0] is False

    def test_unreadable_state_leaves_no_baseline(self, world):
        world.ui_available = False
        assert ui_hands.mark_seen() == 0
        world.ui_available = True
        assert ui_hands.artist_untouched()[0] is False


class TestSynapsesOwnAnimation:
    def test_a_view_still_moving_from_synapses_framing_is_not_the_artist(self, world, monkeypatch):
        clock = [100.0]
        monkeypatch.setattr(ui_hands.time, "monotonic", lambda: clock[0])
        monkeypatch.setattr(ui_hands, "settle_view", lambda generation: True)
        gen = ui_hands.mark_seen()
        ui_hands.schedule_settle(gen, 0.25)
        world.editors[0].box = (-6.8, -9.0, 5.0, -1.0)        # mid-animation
        assert ui_hands.artist_untouched() == (True, None)
        world.selection.append("/stage/rim")                   # but a selection change still counts
        assert "selection changed" in ui_hands.artist_untouched()[1]
        world.selection.pop()
        clock[0] += 1.0                                        # the animation is long over
        assert "view moved" in ui_hands.artist_untouched()[1]

    def test_a_new_baseline_ends_the_window(self, world, monkeypatch):
        clock = [100.0]
        monkeypatch.setattr(ui_hands.time, "monotonic", lambda: clock[0])
        monkeypatch.setattr(ui_hands, "settle_view", lambda generation: True)
        ui_hands.schedule_settle(ui_hands.mark_seen(), 0.25)
        ui_hands.mark_seen()                                   # the artist sends again
        world.editors[0].box = (0.0, 0.0, 1.0, 1.0)
        assert "view moved" in ui_hands.artist_untouched()[1]


class TestSettle:
    def test_view_after_synapses_own_framing_becomes_the_baseline(self, world):
        gen = ui_hands.mark_seen()
        world.editors[0].box = (-7.0, -11.4, 2.5, -5.1)      # the animated move ended
        assert ui_hands.settle_view(gen) is True
        assert ui_hands.artist_untouched() == (True, None)

    def test_a_settle_never_adopts_the_artists_selection(self, world):
        gen = ui_hands.mark_seen()
        world.selection.append("/stage/rim")
        world.editors[0].box = (0.0, 0.0, 1.0, 1.0)
        assert ui_hands.settle_view(gen) is False
        assert ui_hands.artist_untouched()[0] is False

    def test_a_late_settle_from_an_older_baseline_is_dropped(self, world):
        old = ui_hands.mark_seen()
        ui_hands.mark_seen()
        world.editors[0].box = (0.0, 0.0, 1.0, 1.0)
        assert ui_hands.settle_view(old) is False
        assert "view moved" in ui_hands.artist_untouched()[1]


class TestBuildFramesOnlyWhenUntouched:
    def _arm(self, monkeypatch, framed=True):
        frame = mock.Mock(return_value=framed)
        monkeypatch.setattr(graph_mod, "_frame_new_nodes", frame)
        monkeypatch.setattr(graph_mod, "hou", types.SimpleNamespace(isUIAvailable=lambda: True),
                            raising=False)
        settle = mock.Mock()
        monkeypatch.setattr(ui_hands, "schedule_settle", settle)
        return frame, settle

    def test_touched_network_is_left_alone(self, world, monkeypatch):
        frame, settle = self._arm(monkeypatch)
        ui_hands.mark_seen()
        world.selection.append("/stage/rim")
        framed, reason = graph_mod._frame_if_untouched(object(), [object()], None)
        assert framed is False and "selection changed" in reason
        frame.assert_not_called()
        settle.assert_not_called()

    def test_no_baseline_is_left_alone(self, world, monkeypatch):
        frame, _ = self._arm(monkeypatch)
        assert graph_mod._frame_if_untouched(object(), [object()], None)[0] is False
        frame.assert_not_called()

    def test_untouched_network_is_framed_and_rebaselined(self, world, monkeypatch):
        frame, settle = self._arm(monkeypatch)
        ui_hands.mark_seen()

        def synapse_selects(parent, nodes, current):
            world.selection[:] = ["/stage/rim"]
            world.editors[0].current = "/stage/rim"
            return True
        frame.side_effect = synapse_selects
        assert graph_mod._frame_if_untouched(object(), [object()], None) == (True, None)
        settle.assert_called_once()
        assert settle.call_args.args[1] == graph_mod._FRAME_TRANSITION
        # a second build in the same turn still frames: SYNAPSE's own selection
        # is the baseline now
        assert graph_mod._frame_if_untouched(object(), [object()], None) == (True, None)
        # ... until the artist touches it
        world.selection[:] = ["/stage/key"]
        assert graph_mod._frame_if_untouched(object(), [object()], None)[0] is False
        assert frame.call_count == 2

    def test_the_current_node_synapse_set_is_recorded_before_the_editor_reports_it(
            self, world, monkeypatch):
        # Live on 22.0.400: right after setCurrent the Network Editor still
        # reports the previous current node; the next read reports the new one.
        # Recording the read-back blamed SYNAPSE's own change on the artist,
        # and the second build of a turn was never framed.
        frame, settle = self._arm(monkeypatch)
        ui_hands.mark_seen()

        def synapse_selects_editor_lags(parent, nodes, current):
            world.selection[:] = ["/stage/rim"]
            return True          # editors[0].current still reads /stage/key
        frame.side_effect = synapse_selects_editor_lags
        rim = _Node("/stage/rim")
        assert graph_mod._frame_if_untouched(object(), [object()], rim) == (True, None)
        world.editors[0].current = "/stage/rim"      # the event loop turns
        assert ui_hands.artist_untouched() == (True, None)
        assert graph_mod._frame_if_untouched(object(), [object()], rim) == (True, None)
        assert frame.call_count == 2
        # the artist making another node current is still a touch
        world.editors[0].current = "/stage/key"
        assert graph_mod._frame_if_untouched(object(), [object()], rim)[0] is False

    def test_a_framing_that_failed_records_no_current_it_did_not_set(self, world, monkeypatch):
        # A raise after selecting but before setCurrent: the editor's own
        # current node stands, so the artist clicking that node later is seen.
        frame, _ = self._arm(monkeypatch, framed=False)
        ui_hands.mark_seen()

        def selects_then_fails(parent, nodes, current):
            world.selection[:] = ["/stage/rim"]
            return False
        frame.side_effect = selects_then_fails
        rim = _Node("/stage/rim")
        assert graph_mod._frame_if_untouched(object(), [object()], rim)[0] is False
        assert ui_hands._baseline["editors"]["panetab7"]["current"] == "/stage/key"
        world.editors[0].current = "/stage/rim"      # the artist clicks rim
        assert ui_hands.artist_untouched()[0] is False

    def test_a_set_current_in_another_network_changes_no_editor(self, world):
        ui_hands.mark_seen("/obj/geo1")
        assert ui_hands._baseline["editors"]["panetab7"]["current"] == "/stage/key"
        assert ui_hands.artist_untouched() == (True, None)

    def test_no_editor_reports_why(self, world, monkeypatch):
        self._arm(monkeypatch, framed=False)
        ui_hands.mark_seen()
        assert graph_mod._frame_if_untouched(object(), [object()], None) == (
            False, "no Network Editor showing this network could be framed")

    def test_a_framing_that_failed_after_selecting_is_still_synapses_state(self, world, monkeypatch):
        frame, settle = self._arm(monkeypatch, framed=False)
        ui_hands.mark_seen()

        def selects_then_fails(parent, nodes, current):
            world.selection[:] = ["/stage/rim"]
            return False
        frame.side_effect = selects_then_fails
        assert graph_mod._frame_if_untouched(object(), [object()], None)[0] is False
        # the selection SYNAPSE left is not blamed on the artist next time
        assert ui_hands.artist_untouched() == (True, None)


class TestReceiptWording:
    def test_display_kept_reasons(self):
        assert graph_mod._display_kept_reason(True, "/stage/OUTPUT", True) is None
        assert "could not be read" in graph_mod._display_kept_reason(False, None, False)
        assert graph_mod._display_kept_reason(False, "/stage/OUTPUT", True) == (
            "the display flag stayed on /stage/OUTPUT: the new node is not downstream of it")

    def test_handler_frames_only_through_the_guard(self):
        src = open(graph_mod.__file__, encoding="utf-8").read()
        body = src[src.index("def _handle_solaris_build_graph"):] if "def _handle_solaris_build_graph" in src else src
        calls = [line for line in src.splitlines() if "_frame_new_nodes(" in line and "def " not in line]
        assert len(calls) == 1 and "framed = _frame_new_nodes(parent_node, nodes, current)" in calls[0]
        assert "_frame_if_untouched(" in body
        assert '"frame_skipped": None if framed else frame_skipped' in body

    def test_handler_moves_the_display_flag_only_through_the_gate(self):
        # The live A/B (5.105.1 window check) proved the wiring in Houdini; this
        # pins it in the source: the only setDisplayFlag(True) in the build
        # handler sits under the _display_may_move answer.
        src = open(graph_mod.__file__, encoding="utf-8").read()
        body = src[src.index("def _handle_solaris_build_graph"):]
        assert body.count("setDisplayFlag(True)") == 1
        gate = body.index("display_allowed = _display_may_move(")
        flag = body.index("setDisplayFlag(True)")
        guarded = body[gate:flag]
        assert "and display_allowed" in guarded and "if (display_node_id not in existing_nids" in guarded

    def test_panel_takes_the_baseline_at_send(self):
        panel = open(os.path.join(os.path.dirname(graph_mod.__file__), "..", "panel",
                                  "synapse_panel.py"), encoding="utf-8").read()
        send = panel.index('logger.info("Worker roster at send: %d tools"')
        assert "ui_hands.mark_seen()" in panel[send:send + 900]


class TestDisplayFlagStaysOnTheArtistsChain:
    def test_empty_network_takes_the_flag(self):
        assert graph_mod._display_may_move(_Node("/stage/a"), None, True) is True

    def test_node_downstream_of_the_displayed_node_takes_it(self):
        new = _Node("/stage/rim", ancestors=[_Node("/stage/fill"), _Node("/stage/OUTPUT")])
        assert graph_mod._display_may_move(new, "/stage/OUTPUT", True) is True

    def test_unconnected_node_never_takes_it(self):
        assert graph_mod._display_may_move(_Node("/stage/loose"), "/stage/OUTPUT", True) is False

    def test_side_branch_never_takes_it(self):
        new = _Node("/stage/side", ancestors=[_Node("/stage/key")])
        assert graph_mod._display_may_move(new, "/stage/OUTPUT", True) is False

    def test_unobserved_display_is_left_alone(self):
        assert graph_mod._display_may_move(_Node("/stage/a"), None, False) is False

    def test_unreadable_chain_is_left_alone(self):
        new = mock.Mock()
        new.path.return_value = "/stage/a"
        new.inputAncestors.side_effect = RuntimeError("boom")
        assert graph_mod._display_may_move(new, "/stage/OUTPUT", True) is False
