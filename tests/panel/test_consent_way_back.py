"""Legacy review signals may report a refusal. They never dispatch or decide.
BAND: HEADLESS-PROVEN.  Every test here runs the SHIPPED method bodies, pulled
out of the source by ``ast`` and driven against stand-ins - the same technique
``tests/test_first_session_panel.py`` uses for the panel.  Nothing imports
PySide, so nothing here can skip on the dev interpreter, and a green line means
the code ran.
"""
import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

_ROOT = Path(__file__).parents[2] / "python/synapse/panel"


def _methods(filename, classname, *names):
    """Exec the named methods of ``classname`` straight out of the source file.

    No import of the module, so ``gate_widget``'s top-level ``from PySide6
    import ...`` never runs.  The bodies below touch only ``self``, so a
    SimpleNamespace is a sufficient receiver.
    """
    source = _ROOT / filename
    tree = ast.parse(source.read_text(encoding="utf-8"))
    cls = next(n for n in tree.body
               if isinstance(n, ast.ClassDef) and n.name == classname)
    out = {}
    namespace = {"logger": Mock()}
    for node in cls.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            node.decorator_list = []
            exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"),
                 namespace)
            out[node.name] = namespace[node.name]
    missing = set(names) - set(out)
    assert not missing, "%s.%s does not define %s" % (filename, classname, sorted(missing))
    return out


def _panel_methods(*names):
    return _methods("synapse_panel.py", "SynapsePanel", *names)


class _Recorder:
    """A stand-in Signal that remembers what was emitted, in order."""

    def __init__(self, log, label):
        self._log = log
        self._label = label

    def emit(self, *args):
        self._log.append((self._label,) + args)


def _fake_card(level="review", pid="p1", operation="delete_node"):
    """A card stand-in carrying only what the extracted bodies touch."""
    verb = SimpleNamespace(visible=True)
    verb.setVisible = lambda v, _b=verb: setattr(_b, "visible", v)
    card = SimpleNamespace(
        _proposal_id=pid, _level=level, _operation=operation, _decision=None,
        _revert_btn=verb, _enabled=True, tag=None, tag_blocked=None,
        timers_stopped=False, emitted=[],
    )
    card.reject_clicked = _Recorder(card.emitted, "reject_clicked")
    card.revert_requested = _Recorder(card.emitted, "revert_requested")
    card._verbs = lambda: [verb]
    card._stop_timers = lambda: setattr(card, "timers_stopped", True)
    card._show_decision_tag = lambda text, blocked: (
        setattr(card, "tag", text), setattr(card, "tag_blocked", blocked))
    card.setEnabled = lambda v: setattr(card, "_enabled", v)
    return card


# ── Defect 1: the verb files no decision that did not happen ──────────────

def test_revert_verb_files_no_gate_decision():
    """REVIEW consent was granted by the bridge before this card was drawn, so
    the verb has no decision to report.  It must ask for the undo and nothing
    else - no ``reject_clicked``, which is what reached
    ``HumanGate.decide(pid, REJECTED)`` and painted REJECTED on an operation
    that was never blocked."""
    clicked = _methods("gate_widget.py", "_ProposalCard", "_on_revert_clicked")
    card = _fake_card(pid="p7")

    clicked["_on_revert_clicked"](card)

    assert card.emitted == [("revert_requested", "p7")], card.emitted
    assert not any(e[0] == "reject_clicked" for e in card.emitted), (
        "the verb still files REJECTED against a proposal the bridge let through")


def test_the_card_carries_its_proposal_id_to_the_panel():
    """The answer has to come back to THIS card, so the id has to leave it."""
    clicked = _methods("gate_widget.py", "_ProposalCard", "_on_revert_clicked")
    card = _fake_card(pid="proposal-42")

    clicked["_on_revert_clicked"](card)

    assert card.emitted[0][1] == "proposal-42"


# ── Defect 2: a refused revert does not take the way back with it ─────────

def _gate(cards):
    g = SimpleNamespace(_cards=cards, header_updates=0, host_notified=0)
    g._update_header_text = lambda: setattr(g, "header_updates", g.header_updates + 1)
    g._notify_host = lambda: setattr(g, "host_notified", g.host_notified + 1)
    return g


def test_refused_revert_leaves_the_card_live_and_records_nothing():
    """A legacy stale button cannot change the card state."""
    note = _methods("gate_widget.py", "GateWidget", "note_revert_outcome")
    card = _fake_card()
    g = _gate({"p1": card})

    note["note_revert_outcome"](g, "p1", False)

    assert card.tag is None, "the card reported an outcome that did not happen"
    assert card._enabled is True, "the refused path disabled the way back"
    assert card._revert_btn.visible is True, "the refused path hid the way back"
    assert card._decision is None


def test_stale_acknowledgement_cannot_settle_a_review_card():
    methods = _methods("gate_widget.py", "GateWidget", "note_revert_outcome")
    sent = _methods("gate_widget.py", "_ProposalCard", "mark_revert_sent")
    card = _fake_card()
    card.mark_revert_sent = lambda: sent["mark_revert_sent"](card)
    g = _gate({"p1": card})

    methods["note_revert_outcome"](g, "p1", True)

    assert card.tag is None and card._decision is None
    assert card._enabled and card._revert_btn.visible
    assert not card.timers_stopped
    assert g.header_updates == 0 and g.host_notified == 0


def test_the_outcome_never_reads_rejected():
    """B7's pin.  Whatever the card ends up saying about its own revert, it is
    not a claim that the operation was blocked."""
    sent = _methods("gate_widget.py", "_ProposalCard", "mark_revert_sent")
    card = _fake_card()

    sent["mark_revert_sent"](card)

    assert card.tag != "REJECTED"
    assert card.tag_blocked is None and card.tag is None


def test_an_unknown_proposal_id_settles_nothing():
    """An answer for a card that is gone must not settle a different one."""
    note = _methods("gate_widget.py", "GateWidget", "note_revert_outcome")
    card = _fake_card()
    g = _gate({"p1": card})

    note["note_revert_outcome"](g, "does-not-exist", True)

    assert card.tag is None
    assert card._enabled is True


# ── The panel half: the request reports whether it went out ──────────────

def _panel(running):
    return SimpleNamespace(
        _worker=SimpleNamespace(isRunning=lambda: running),
        _chat=Mock(), _set_face=Mock(), _send=Mock(return_value=True),
    )


def test_refused_revert_returns_false():
    """``_on_revert`` refuses while the worker streams.  Its caller has to be
    able to tell - a card that settles on a refused request is the lie this
    whole fix is about."""
    revert = _panel_methods("_on_revert")["_on_revert"]
    panel = _panel(running=True)

    assert revert(panel) is False
    panel._send.assert_not_called()
    message = panel._chat.append_system_message.call_args.args[0]
    assert "REVERT refused" in message and "Houdini" in message


def test_legacy_clicks_never_submit_a_prompt_even_if_send_would_accept():
    revert = _panel_methods("_on_revert")["_on_revert"]
    for running in (False, True):
        for accepted in (False, True):
            panel = _panel(running=running)
            panel._send.return_value = accepted
            for operation in ("delete_node", "", "delete_node"):
                assert revert(panel, operation) is False
                panel._send.assert_not_called()
                panel._set_face.assert_not_called()
            assert panel._chat.append_system_message.call_count == 3


# ── The whole chain, on the path that actually happens ───────────────────

def test_stale_card_signal_mid_turn_leaves_the_record_unchanged():
    clicked = _methods("gate_widget.py", "_ProposalCard", "_on_revert_clicked")
    note = _methods("gate_widget.py", "GateWidget", "note_revert_outcome")
    relay = _panel_methods("_on_gate_revert")["_on_gate_revert"]
    revert = _panel_methods("_on_revert")["_on_revert"]

    card = _fake_card(pid="p1", operation="delete_node")
    gate = _gate({"p1": card})
    gate.note_revert_outcome = lambda pid, ok: note["note_revert_outcome"](gate, pid, ok)

    panel = _panel(running=True)
    panel._gate = gate
    panel._on_revert = lambda operation="": revert(panel, operation)

    # The card's verb fires; the relay is what the panel wires it to.
    clicked["_on_revert_clicked"](card)
    assert card.emitted == [("revert_requested", "p1")]
    assert relay(panel, card.emitted[0][1]) is False

    assert "REVERT refused" in panel._chat.append_system_message.call_args.args[0]
    panel._send.assert_not_called()
    assert card.tag is None, "a refused revert reported an outcome"
    assert card._enabled is True, "the artist was sent back to a control that was gone"
    assert card._revert_btn.visible is True


def test_stale_card_signal_when_idle_cannot_settle_an_operation():
    note = _methods("gate_widget.py", "GateWidget", "note_revert_outcome")
    sent = _methods("gate_widget.py", "_ProposalCard", "mark_revert_sent")
    relay = _panel_methods("_on_gate_revert")["_on_gate_revert"]
    revert = _panel_methods("_on_revert")["_on_revert"]

    card = _fake_card(pid="p1", operation="delete_node")
    card.mark_revert_sent = lambda: sent["mark_revert_sent"](card)
    gate = _gate({"p1": card})
    gate.note_revert_outcome = lambda pid, ok: note["note_revert_outcome"](gate, pid, ok)

    panel = _panel(running=False)
    panel._gate = gate
    panel._on_revert = lambda operation="": revert(panel, operation)

    for pid in ("p1", "p1", "", "retired"):
        assert relay(panel, pid) is False
    panel._send.assert_not_called()
    assert card.tag is None and card._decision is None
    assert card._enabled and not card.timers_stopped
    assert gate.header_updates == gate.host_notified == 0
