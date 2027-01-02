"""What SYNAPSE writes outside its tools (the tidying after a turn, wire layout, repairs, clean-ups) is its own work too:
"undo everything" doesn't take it for the artist's."""
import pytest

from synapse.core import undo_record
from synapse.server import main_thread
from synapse.touched import wiring
from tests.touched.test_wiring import live, put_between  # noqa: F401


def colour(live, rgb=(0.2, 0.4, 0.6)):  # noqa: F811
    return live.hou.Color(rgb)


@pytest.fixture
def new(live):  # noqa: F811
    return put_between(live)


def theirs(live):  # noqa: F811
    """What the plan leaves because the artist worked on it."""
    return [path for path, _ in wiring.plan(live.hou).left]


def quiet(live, new):  # noqa: F811
    with main_thread.quiet_write(live.hou):
        new.setColor(colour(live))


def labelled(live, new):  # noqa: F811
    with undo_record.writes(live.hou.undos, "SYNAPSE Identify cleanup"):
        new.setColor(colour(live))


@pytest.mark.parametrize("write", [quiet, labelled])
def test_a_colour_synapse_gives_its_node_is_not_the_artists(live, new, write):  # noqa: F811
    write(live, new)
    got = wiring.plan(live.hou)
    assert [path for path, _ in got.nodes] == [new.path()] and not theirs(live)


@pytest.mark.parametrize("write", [quiet, labelled])
def test_the_artists_own_colour_still_counts(live, new, write):  # noqa: F811
    with live.artist("Change color"):
        new.setColor(colour(live, (1, 0, 0)))
    write(live, new)
    assert not wiring.plan(live.hou).nodes


def test_the_same_write_around_the_one_place_is_what_went_wrong(live, new):  # noqa: F811
    with main_thread.quiet_history(live.hou):
        new.setColor(colour(live))
    assert not wiring.plan(live.hou).nodes


def test_the_real_tidying_after_a_turn(live, new):  # noqa: F811
    from synapse.panel.organise_hook import organise_after_turn
    before = new.asCode()
    said = organise_after_turn({"made": [new.path()]}, live.hou, enabled=True)
    assert said and said[0]["status"] == "updated" and new.asCode() != before, said
    with live.artist("Move items"):
        new.setPosition((9.0, 9.0))
    got = wiring.plan(live.hou)
    assert [path for path, _ in got.nodes] == [new.path()] and not theirs(live)


def doctor(live, new, monkeypatch):  # noqa: F811
    from synapse.panel import scene_doctor
    monkeypatch.setattr(scene_doctor, "hou", live.hou, raising=False)
    monkeypatch.setattr(scene_doctor, "_HOU_AVAILABLE", True)
    issue = scene_doctor.DiagnosticIssue.__new__(scene_doctor.DiagnosticIssue)
    issue.__dict__.update(fix_available=True, fix_fn=lambda: new.parm("tx").set(4.0), node_path=new.path())
    assert scene_doctor.apply_fixes([issue])["fixed"] == 1


def identify(live, new, monkeypatch):  # noqa: F811
    from synapse.identify import apply
    monkeypatch.setattr(apply, "hou", live.hou, raising=False)
    monkeypatch.setattr(apply, "has_legacy_block", lambda *a: True)
    monkeypatch.setattr(apply, "strip_legacy", lambda *a: "what is left")
    monkeypatch.setitem(new.__dict__, "_comment", "old words")
    assert apply.clean_legacy([(new, ())]) == 1


def play(live, new, monkeypatch):  # noqa: F811
    from synapse.sims import cache_control
    monkeypatch.setattr(cache_control, "_node", lambda *a: new)
    monkeypatch.setattr(cache_control.J, "set_parm", lambda node, name, value: node.parm("tx").set(5.0))
    cache_control.go_live(new.path(), hou_module=live.hou)


@pytest.mark.parametrize("write", [doctor, identify, play])
def test_a_button_of_synapses_is_not_the_artist(live, new, write, monkeypatch):  # noqa: F811
    with live.scene.building():
        before = new.asCode()
        write(live, new, monkeypatch)
    assert new.asCode() != before
    got = wiring.plan(live.hou)
    assert [path for path, _ in got.nodes] == [new.path()] and not theirs(live)


def test_the_question_names_what_goes_along_inside(live):  # noqa: F811
    """"make a box and a transform in a new geo", then the artist moves the box."""
    from synapse.panel import record_action, undo_all
    from synapse.touched import back
    with live.synapse():
        geo = live.hou.node("/obj").createNode("geo", "mine")
        box = geo.createNode("box", "box1")
        geo.createNode("xform", "xform1").setInput(0, box)
    with main_thread.quiet_write(live.hou):
        box.setColor(colour(live))
    with live.artist("Move items"):
        box.setPosition((5.0, 5.0))
    text, values, _ = record_action._plan_back({"window": back.OPENED}, live.hou)
    assert "delete 3 nodes SYNAPSE made" in text or "Take back 3 nodes SYNAPSE made" in text
    assert "/obj/mine, which SYNAPSE made, is deleted, with what is in it: box1, xform1" in text
    lead = undo_all._by_itself(undo_all.record.reach(live.hou.undos))
    assert "Move items" in lead and "stay" not in lead and "doesn't undo past" not in lead
    assert "What you did to it goes too:** you moved /obj/mine/box1." in text
    done = record_action._take_back(values, live.hou)
    assert "3 nodes" in done and "What you did to those nodes went with them" in done and live.hou.node("/obj/mine") is None
