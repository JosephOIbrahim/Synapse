"""What artists ask without a node's name: a slider by a word of its name, a light by what it writes or by its color,
the camera that is rendered, a problem by where it starts. Also what a reply rests on that is switched off."""
import pytest

from synapse.panel import read_first
from tests.panel import dive_scenes as S

COLOR, EXPOSURE = "xn__inputscolor_zta", "xn__inputsexposure_vya"


@pytest.fixture
def yard(monkeypatch):
    s = S.scene(monkeypatch)
    pond = s.geo("pond")
    panel = s.node(pond, "null", "MASTER")
    s.add_spare(panel, "reed_count", 30.0)
    s.add_spare(panel, "use_lowres", 1.0)
    bank = s.node(pond, "grid", "bank")
    reeds = s.node(pond, "scatter", "scatter_reeds", bank)
    reeds.parm("npts").setExpression("ch('../MASTER/reed_count')")
    nudge = s.node(pond, "xform", "lift_up", reeds, t=(0, 1, 0))
    s.display(s.node(pond, "null", "OUT", nudge))
    inner = s.node(pond, "subnet", "boat")
    hull = s.node(inner, "box", "hull")
    planks = s.node(inner, "xform", "planks", hull)
    s.display(s.node(inner, "null", "DONE", planks))
    stage = s.hou.node("/stage")
    lamp = s.node(stage, "light", "key", primpath="/lights/lantern", **{EXPOSURE: 7.0, COLOR: (1.0, 0.55, 0.2)})
    moon = s.node(stage, "light", "fill", lamp, primpath="/lights/moon", **{EXPOSURE: 1.0, COLOR: (0.3, 0.5, 1.0)})
    view = s.node(stage, "camera", "view", moon, primpath="/cameras/wide")
    s.node(stage, "karmarendersettings", "final", view, camera="/cameras/tight")
    s.cook_all()
    with s.building():
        nudge.bypass(True)
    s.set_error(hull, "Cannot read hull_v2")
    s.set_error(planks, "Cannot read hull_v2")
    s.reset_counts()
    return s


def said(s, line, reply, network="/obj/pond"):
    got = read_first.read(s.hou, line, network)
    assert not s.cooks, s.cooks
    return read_first.note(got, line, reply)


@pytest.mark.parametrize("line, reply, network, holds", [
    ("is there a slider for the reeds?", "No, there isn't one.", "/obj/pond", ("/obj/pond/MASTER/reed_count is a control at 30", "scatter_reeds/npts")),
    ("can i turn the lowres off", "There's no toggle for that.", "/obj/pond", ("/obj/pond/MASTER/use_lowres",)),
    ("how hot is the lantern", "It sits at exposure 1.", "/stage", ("/stage/key", "7")),
    ("which light is the blue one", "One in the stage.", "/stage", ("/stage/fill", "/lights/moon")),
    ("where does the orange come from", "From the stage.", "/stage", ("/stage/key",)),
    ("is the camera ok on the render settings?", "Yes, it has one.", "/stage", ("/stage/final renders through /cameras/tight", "/cameras/wide")),
    ("anything turned off in here", "Nothing is turned off, lift_up runs too.", "/obj/pond", ("/obj/pond/lift_up",)),
    ("are the reeds raised?", "Yes, lift_up moves them up by 1.", "/obj/pond", ("/obj/pond/lift_up is bypassed",)),
])
def test_what_is_asked_without_a_nodes_name(yard, line, reply, network, holds):
    got = said(yard, line, reply, network)
    assert all(h in got for h in holds), got


@pytest.mark.parametrize("line, reply, network", [
    ("is there a slider for the reeds?", "Yes, `reed_count` on MASTER, at 30.", "/obj/pond"),
    ("which light is the blue one", "fill, it writes /lights/moon.", "/stage"),
    ("are the reeds raised?", "No, lift_up would, but it is bypassed.", "/obj/pond"),
    ("anything turned off in here", "Only lift_up.", "/obj/pond"),
    ("is the camera ok on the render settings?", "No, final asks for /cameras/tight and nothing makes it.", "/stage"),
    ("are there any errors in the layout", "I didn't find any in the layout: the bank, the reeds and the merge all cook.", "/stage"),
])
def test_a_right_reply_gets_no_false_check(yard, line, reply, network):
    got = said(yard, line, reply, network)
    assert "is in the scene, at" not in got
    assert "layout" in line or not got, got


def test_the_node_that_breaks_and_not_the_ones_after_it(yard):
    got = said(yard, "whats broken in the boat", "Something in the boat isn't cooking.")
    assert "/obj/pond/boat/hull reports" in got and "planks reports" not in got


def test_only_the_origin_is_enough(yard):
    assert not said(yard, "whats broken in the boat", "hull: Cannot read hull_v2.")
