"""The second half of "undo everything" in the panel: settings under the artist's own work, and a question at each conflict."""
import pytest

pytest.importorskip("PySide6.QtGui")
pytest.importorskip("pxr")
from synapse.core import undo_record  # noqa: E402
from synapse.panel import undo_all, undo_request  # noqa: E402
from synapse.touched import capture  # noqa: E402
from tests.panel import dive_scenes as S  # noqa: E402
from tests.panel.test_dive_action import TO_MODEL, open_scene, panel  # noqa: E402,F401
from tests.touched import made  # noqa: E402

NODE = "/stage/shot_fix"
LINE = "undo everything you did since I opened the scene"


@pytest.fixture
def shot(panel, monkeypatch):  # noqa: F811
    undo_record.forget()
    s = open_scene(monkeypatch, S.lighting, [NODE])
    for name, value in (("RUN", capture.RUN), ("_watching", False), ("_trusted", ()), ("_homes", {}), ("_unsure", capture.LATE)):
        monkeypatch.setattr(capture, name, value)
    capture.watch(s.hou)
    s.parm = s.hou.node(NODE).parm(S.EXPOSURE)
    s.was = s.parm.eval()
    made.changed(s, s.hou.node(NODE), {S.EXPOSURE: 6.0}, run=capture.run())
    monkeypatch.setattr(undo_request, "_hou", lambda: s.hou)
    # Houdini's list holds the artist's step on top, so no step of SYNAPSE's can go
    monkeypatch.setattr(undo_record, "reach", lambda undos: undo_record.Reach(undo_record.NEWER, stop="Move node"))
    yield s
    undo_record.forget()


def test_under_the_artists_step_the_settings_are_offered(panel, shot):  # noqa: F811
    assert panel._send(LINE) is True
    asked = panel.asked[-1]
    assert "goes from 6 back to" in asked and "since this scene was opened" in asked and "scripts changed stay" in asked
    assert shot.parm.eval() == 6.0
    panel._send("yes")
    assert shot.parm.eval() == shot.was and "everything" not in panel.said[-1].lower()


def test_a_setting_the_artist_changed_is_asked_about_by_itself(panel, shot):  # noqa: F811
    shot.parm.set(2.0)
    panel._send(LINE)
    asked = panel.asked[-1]
    assert "from 2 back to" in asked and "SYNAPSE had set 6" in asked and shot.parm.eval() == 2.0
    panel._send("no")
    assert shot.parm.eval() == 2.0
    panel._send(LINE)
    panel._send("yes")
    assert shot.parm.eval() == shot.was


@pytest.mark.parametrize("answer", ["hm", "yes but not this one", "what would change?", "both"])
def test_without_a_plain_yes_the_artists_value_stays(panel, shot, answer):  # noqa: F811
    shot.parm.set(2.0)
    panel._send(LINE)
    panel._send(answer)
    assert shot.parm.eval() == 2.0


def test_two_conflicts_are_a_list_and_one_goes_at_a_time(panel, shot):  # noqa: F811
    node = shot.hou.node(NODE)
    other = next(p for p in node.parms() if p.name() != S.EXPOSURE and isinstance(p.eval(), float))
    first = other.eval()
    made.changed(shot, node, {other.name(): first + 3}, run=capture.run())
    shot.parm.set(2.0)
    other.set(first + 9)
    panel._send(LINE)
    assert "1. " in panel.asked[-1] and "2. " in panel.asked[-1] and "They stay as they are" in panel.asked[-1]
    panel._send("yes")                              # no number: nothing goes
    assert (shot.parm.eval(), other.eval()) == (2.0, first + 9)
    panel._send(LINE)
    panel._send("1")
    assert (shot.parm.eval(), other.eval()) == (2.0, first + 9)
    panel._send("yes")
    assert (shot.parm.eval() == shot.was) != (other.eval() == first)
    assert "1. " in panel.asked[-1] and "2. " not in panel.asked[-1]       # the one that is left takes its number,
    panel._send("yes")                              # so a second yes sent by mistake changes nothing
    panel._send("no")
    assert (shot.parm.eval() == shot.was) != (other.eval() == first)


def test_nothing_recorded_gives_the_reason_alone(panel, shot, monkeypatch):  # noqa: F811
    shot.parm.set(2.0)
    monkeypatch.setattr(capture, "RUN", "f" * 32)
    panel._send(LINE)
    assert "SYNAPSE doesn't undo past it" in panel.said[-1] and "Nothing was changed" in panel.said[-1]


def test_a_doubled_yes_leaves_the_artists_value(panel, shot):  # noqa: F811
    node = shot.hou.node(NODE)
    other = next(p for p in node.parms() if p.name() != S.EXPOSURE and isinstance(p.eval(), float))
    first = other.eval()
    made.changed(shot, node, {other.name(): first + 3}, run=capture.run())
    shot.parm.set(2.0)
    panel._send(LINE)
    for _ in range(3):
        panel._send("yes")
    assert other.eval() == first and shot.parm.eval() == 2.0


def test_the_next_question_has_the_values_of_now(panel, shot):  # noqa: F811
    node = shot.hou.node(NODE)
    other = next(p for p in node.parms() if p.name() != S.EXPOSURE and isinstance(p.eval(), float))
    made.changed(shot, node, {other.name(): other.eval() + 3}, run=capture.run())
    shot.parm.set(2.0)
    other.set(50.0)
    panel._send(LINE)
    panel._send("1")
    shot.parm.set(3.5)
    other.set(60.0)
    panel._send("yes")
    assert (shot.parm.eval(), other.eval()) == (3.5, 60.0)
    assert "now 2," not in panel.asked[-1] and "now 50," not in panel.asked[-1]


def test_the_rest_is_offered_and_not_asked_right_after_a_yes(panel, shot, monkeypatch):  # noqa: F811
    labels, shown = ("SYNAPSE: something",), []
    monkeypatch.setattr(panel._chat, "append_synapse_message", lambda text, **k: shown.append(text))
    monkeypatch.setattr(undo_record, "reach", lambda undos: undo_record.Reach(undo_record.TAKEN, labels=labels, all=False))
    monkeypatch.setattr(undo_record, "take_back_all", lambda undos, plan: undo_record.Undone(undo_record.TAKEN, steps=1))
    panel._send(LINE)
    panel._send("yes")
    assert "undo the rest" in shown[-1]
    panel._send("yes")
    assert shot.parm.eval() == 6.0
    monkeypatch.setattr(undo_record, "reach", lambda undos: undo_record.Reach(undo_record.NEWER, stop="Move node"))
    panel._send("undo the rest")
    panel._send("yes")
    assert shot.parm.eval() == shot.was


def test_a_big_number_is_written_out():
    from synapse.panel.record_action import _value
    assert _value({"raw": 1000001.0}) == "1000001" and _value({"raw": 0.30000001192}) == "0.3" and _value({"raw": 1000002}) == "1000002"
