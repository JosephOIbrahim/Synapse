"""A change on a control shows wherever the control is read. The reasons come from those places only."""
import pytest

from synapse.dive import facts
from synapse.panel import dive_words
from why_help import ask_why, cleared, names, state

EXPOSURE = "xn__inputsexposure_vya"
READS = '@P.y += chf("/obj/rig/sway");'
JOINS = 'string who = "/obj/rig/" + "sway"; @P.y += chf(who);'


@pytest.fixture
def rig(worlds):
    s = worlds
    node = s.node("/obj", "null", "rig")
    s.add_spare(node, "sway", .5)
    return s, node


def boat(s, name="boat", code=READS, bypass=False, before=True):
    """An object with a wrangle, before its displayed OUT or beside it."""
    g = s.geo(name)
    box = s.node(g, "box", "box1")
    move = s.wrangle(g, "move", box, snippet=code, run=lambda geo, _c: None)
    s.display(s.node(g, "null", "OUT", move if before else box))
    with s.building():
        move.bypass(bypass)
    s.cook_all()
    return move


def of(answer, name):
    return next(c for c in answer.checks if c.name == name)


def said(answer):
    return " ".join([c.says for c in answer.checks] + list(answer.notes))


def test_the_answer_is_about_what_the_reader_shows(rig):
    s, node = rig
    boat(s)
    for asked in (node.parm("sway"), node):
        a = cleared(ask_why(s, asked))
        assert a.output == "/obj/boat/OUT" and a.state == facts.UNKNOWN
        assert a.way[1:] == ("/obj/boat/move/snippet", "/obj/boat/move", "/obj/boat/OUT")
        assert "used by /obj/boat/move" in said(a)


def test_a_bypassed_reader_is_the_reason(rig):
    s, node = rig
    boat(s, bypass=True)
    for asked in (node.parm("sway"), node):
        a = cleared(ask_why(s, asked), "bypass")
        assert a.found[0].path == "/obj/boat/move" and "No bypassed node" not in said(a)


def test_a_reader_beside_the_displayed_branch(rig):
    s, node = rig
    boat(s, before=False)
    a = cleared(ask_why(s, node.parm("sway")), "upstream", "flag")
    assert "/obj/boat/move reads /obj/rig/sway" in of(a, "upstream").says
    assert of(a, "flag").fix == "Put the display flag on /obj/boat/move to see it."


def test_two_readers_one_of_them_open(rig):
    s, node = rig
    boat(s, "raft", bypass=True)
    boat(s)
    a = cleared(ask_why(s, node.parm("sway")))
    assert a.output == "/obj/boat/OUT"
    assert any("/obj/raft/OUT" in n and "/obj/raft/move is bypassed" in n for n in a.notes)


def test_two_readers_both_stopped(rig):
    s, node = rig
    boat(s, "raft", bypass=True)
    boat(s, bypass=True)
    a = cleared(ask_why(s, node.parm("sway")), "bypass")
    assert {c.path for c in a.found} == {"/obj/raft/move", "/obj/boat/move"}
    assert not any(c.name == "bypass" and c.state != facts.FOUND for c in a.checks)


@pytest.mark.parametrize("bypass", [True, False])
def test_a_reader_that_joins_the_path_proves_nothing(rig, bypass):
    s, node = rig
    boat(s, code=JOINS, bypass=bypass)
    a = cleared(ask_why(s, node.parm("sway")))
    assert a.output == "/obj/boat/OUT" and any(u.path == "/obj/boat/move/snippet" for u in a.unread)
    assert state(a, "upstream") == facts.NOT_CHECKED
    assert (state(a, "bypass") == facts.NOT_CHECKED) == bypass
    assert not bypass or "stops the change if" in of(a, "bypass").says


def test_a_reader_that_joins_the_path_beside_a_stopped_one(rig):
    s, node = rig
    boat(s, bypass=True)
    boat(s, "raft", code=JOINS)
    a = ask_why(s, node.parm("sway"))
    assert names(a) == {"bypass"} and a.state == facts.PARTLY and "/obj/raft/move/snippet may use" in said(a)


def test_a_control_that_drives_a_control(rig):
    s, node = rig
    mid = s.node("/obj", "null", "mid")
    s.add_spare(mid, "more", .5)
    with s.building():
        mid.parm("more").setExpression('ch("/obj/rig/sway") * 2')
    a = cleared(ask_why(s, node.parm("sway")))
    assert "Only /obj/mid/more reads it" in said(a)
    boat(s, code='@P.y += chf("/obj/mid/more");', bypass=True)
    a = cleared(ask_why(s, node.parm("sway")), "bypass")
    assert a.way == ("/obj/rig/sway", "/obj/mid/more", "/obj/boat/move/snippet", "/obj/boat/move")


def test_nothing_reads_it(rig):
    s, node = rig
    boat(s, code='// chf("/obj/rig/sway")')
    a = cleared(ask_why(s, node.parm("sway")))
    assert a.state == facts.UNKNOWN and "No bypassed node" not in said(a)
    assert "shows nothing itself" in of(a, "upstream").says and state(a, "bypass") == facts.NOT_CHECKED
    assert "None of the reasons" not in dive_words.why(a).headline


def test_a_typed_value_that_is_not_used_is_still_told(rig):
    s, node = rig
    with s.building():
        node.parm("sway").setExpression("$F")
    cleared(ask_why(s, node.parm("sway")), "driven")
    boat(s)
    cleared(ask_why(s, node.parm("sway")), "driven")


def test_an_object_parented_to_it(rig):
    s, node = rig
    boat(s)
    g = s.hou.node("/obj/boat")
    with s.building():
        g.setInput(0, node)
        s.hou.node("/obj/boat/move").bypass(True)
    a = cleared(ask_why(s, node.parm("tx")))
    assert a.way == ("/obj/rig/tx", "/obj/boat")
    cleared(ask_why(s, node.parm("sway")), "bypass")        # the slider doesn't go along the wire
    with s.building():
        g.setDisplayFlag(False)
    a = cleared(ask_why(s, node.parm("tx")))
    assert any(c.name == "object_off" and "hidden at object level" in c.says for c in a.checks)


def test_a_light_on_the_stage_reads_it(rig):
    pytest.importorskip("pxr")
    s, node = rig
    key = s.node("/stage", "light", "key", primpath="/lights/key")
    with s.building():
        key.parm(EXPOSURE).setExpression('ch("/obj/rig/sway")')
    s.display(s.node("/stage", "null", "OUT", key))
    s.cook_all()
    assert cleared(ask_why(s, node.parm("sway"))).output == "/stage/OUT"
    with s.building():
        key.bypass(True)
    s.cook_all()
    assert cleared(ask_why(s, node.parm("sway")), "bypass").found[0].path == "/stage/key"


@pytest.mark.parametrize("bypass", [True, False])
def test_a_control_among_geometry_read_in_another_object(worlds, bypass):
    s = worlds
    g = s.geo("controls")
    ctrl = s.node(g, "null", "CTRL")
    s.add_spare(ctrl, "sway", .5)
    s.display(s.node(g, "box", "shown"))
    boat(s, code='@P.y += chf("../../controls/CTRL/sway");', bypass=bypass)
    a = cleared(ask_why(s, ctrl.parm("sway")), *(["bypass"] if bypass else []))
    assert a.output == "/obj/boat/OUT"


@pytest.mark.parametrize("bypass", [True, False])
def test_a_slider_added_to_the_object_itself(worlds, bypass):
    s = worlds
    move = boat(s, code='@P.y += chf("../lift");', bypass=bypass)
    g = move.parent()
    s.add_spare(g, "lift", .5)
    s.add_spare(g, "idle", .5)
    s.cook_all()
    a = cleared(ask_why(s, g.parm("lift")), *(["bypass"] if bypass else []))
    assert "/obj/boat/move" in a.way
    a = cleared(ask_why(s, g.parm("idle")))
    assert "nothing that makes the result was found to read it" in said(a) and "No bypassed node" not in said(a)


def test_what_part_of_the_scene_was_not_read_takes_the_proof_away(scene, monkeypatch):
    from synapse.dive import scene_code
    s = scene
    node = s.node("/obj", "null", "rig")
    s.add_spare(node, "sway", .5)
    boat(s, bypass=True)
    real = scene_code.SceneCode.read_all
    monkeypatch.setattr(scene_code.SceneCode, "read_all", lambda c: (real(c), setattr(c, "missed", "stopped at the limit"))[0])
    a = ask_why(s, node.parm("sway"))
    assert names(a) == {"bypass"} and a.state == facts.PARTLY and a.unread


def test_a_named_output_that_does_not_read_it(rig):
    s, node = rig
    boat(s, code="@P.y += 1;")
    a = cleared(ask_why(s, node.parm("sway"), output="/obj/boat/OUT"), "upstream")
    assert "Let something on the way to /obj/boat/OUT read it." == a.found[0].fix
