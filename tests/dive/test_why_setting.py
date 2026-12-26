"""Reasons on the setting itself, and settings that other nodes read."""
import pytest
from stand_in import _strict
from stand_in.parms import Keyframe, Parm, type_by_hand
from synapse.dive import facts
from why_help import ask_why, cleared, names, said_as, state

RED = "/obj/geo1/tint/colorr"


@pytest.fixture
def tint(scene):
    g = scene.geo()
    node = scene.node(g, "color", "tint", scene.node(g, "box", "box1"), colorr=0.5)
    scene.display(scene.node(g, "null", "OUT", node))
    scene.cook_all()
    return node


def test_a_typed_value(scene, tint):
    a = cleared(ask_why(scene, RED))
    assert state(a, "driven") == state(a, "locked") == state(a, "disabled") == facts.RULED_OUT


def test_a_locked_setting(scene, tint, monkeypatch):
    with scene.building():
        tint.parm("colorr").lock(True)
        tint.parm("colorg").lock(True)
    assert cleared(ask_why(scene, RED), "locked").found[0].path == RED
    cleared(ask_why(scene, "/obj/geo1/tint/colorb"))
    # one component of the color is still free
    cleared(ask_why(scene, "/obj/geo1/tint/color"))
    monkeypatch.setattr(Parm, "isLocked", lambda self: 1 / 0)
    assert state(cleared(ask_why(scene, RED)), "locked") == facts.NOT_CHECKED


def test_an_expression_drives_it(scene, tint):
    with scene.building():
        tint.parm("colorr").setExpression("0.25 * 2")
    scene.cook_all()
    a = cleared(ask_why(scene, RED), "driven")
    assert "0.5" in a.found[0].says and "0.25 * 2" in a.found[0].proof


def test_an_expression_that_is_just_the_number(scene, tint):
    with scene.building():
        tint.parm("colorr").setExpression("0.5")
    scene.cook_all()
    cleared(ask_why(scene, RED))


def test_a_reference_names_the_setting_that_counts(scene, tint):
    ctrl = scene.node("/obj/geo1", "color", "ctrl", colorr=0.7)
    with scene.building():
        tint.parm("colorr").setExpression('ch("../ctrl/colorr")')
    scene.cook_all()
    a = cleared(ask_why(scene, RED), "driven")
    assert a.found[0].path == "/obj/geo1/ctrl/colorr"
    # and the control itself does reach the output
    a = cleared(ask_why(scene, ctrl.parm("colorr")))
    assert a.way == ("/obj/geo1/ctrl/colorr", RED, "/obj/geo1/tint", "/obj/geo1/OUT")


def key(scene, parm, *frames):
    with scene.building():
        for f in frames:
            k = Keyframe(f / 10)
            k.setFrame(f)
            parm.setKeyframe(k)


def test_keyframes(scene, tint):
    key(scene, tint.parm("colorr"), 0, 9)
    scene.cook_all()
    a = cleared(ask_why(scene, RED), "driven")
    assert "no key on frame 1" in a.found[0].says
    scene.set_frame(9)
    scene.cook_all()
    cleared(ask_why(scene, RED))


def test_a_value_typed_over_keys_is_the_value_now_and_no_reason_yet(scene, tint):
    """Houdini uses it until the frame changes, so "it isn't used" would be wrong on this frame."""
    key(scene, tint.parm("colorr"), 0, 9)
    with scene.building():
        type_by_hand(tint.parm("colorr"), .4)
    scene.cook_all()
    a = ask_why(scene, RED)
    said = next(c for c in a.checks if c.name == "driven")
    assert said.state == facts.NOT_CHECKED and said not in a.found
    assert "holds a value that has no key" in said.says and "gone when the frame changes" in said.says
    scene.set_frame(2)
    scene.cook_all()
    assert "comes from the keys around it" in cleared(ask_why(scene, RED), "driven").found[0].says


def test_a_value_set_by_a_script_on_an_animated_setting_is_a_key(scene, tint):
    key(scene, tint.parm("colorr"), 0, 9)
    scene.set(tint, colorr=.4)
    scene.cook_all()
    assert len(tint.parm("colorr").keyframes()) == 3
    assert "has a key on this frame" in said_as(cleared(ask_why(scene, RED)), "driven", facts.RULED_OUT)


def test_a_houdini_that_can_not_say_pending_gets_words_that_hold(scene, tint, monkeypatch):
    key(scene, tint.parm("colorr"), 0, 9)
    with scene.building():
        tint.parm("colorr").setPending(.4)
    scene.cook_all()
    monkeypatch.setattr(Parm, "isPending", lambda self: 1 / 0)
    said = ask_why(scene, RED).found[0].says
    assert "A value typed without setting a key is gone when the frame changes" in said


def test_keyframes_that_can_not_be_read(scene, tint, monkeypatch):
    monkeypatch.setattr(Parm, "keyframes", lambda self: 1 / 0)
    assert state(cleared(ask_why(scene, RED)), "driven") == facts.NOT_CHECKED


def test_a_greyed_out_setting(scene, tint):
    scene.set(tint, enable=0)
    with scene.building():
        tint.parm("colorr").disable(True)
    scene.cook_all()
    a = cleared(ask_why(scene, RED), "disabled")
    assert "greyed out" in a.found[0].says


def test_the_rule_names_the_setting_that_greys_it_out(scene, tint, monkeypatch):
    from stand_in.parms import ParmTemplate
    monkeypatch.setattr(ParmTemplate, "conditionals", raising=False,
                        value=lambda self: {_strict.EnumValue("parmCondType", "DisableWhen"): "{ enable == 0 }"})
    scene.set(tint, enable=0)
    with scene.building():
        tint.parm("colorr").disable(True)
    a = cleared(ask_why(scene, RED), "disabled")
    assert a.found[0].path == "/obj/geo1/tint/enable" and "/obj/geo1/tint/enable" in a.found[0].fix


def test_a_greyed_out_setting_another_node_still_reads(scene, tint):
    move = scene.node("/obj/geo1", "xform", "move", tint)
    with scene.building():
        move.parm("tx").setExpression('ch("../tint/colorr")')
        tint.parm("colorr").disable(True)
        scene.hou.node("/obj/geo1/OUT").setInput(0, move)
    scene.cook_all()
    a = cleared(ask_why(scene, RED))
    assert "/obj/geo1/move/tx" in a.way


def test_a_setting_nothing_in_the_subnet_reads(scene):
    g = scene.geo()

    def build(net):
        inner = net.createNode("color", "inner")
        inner.setInput(0, net.indirectInputs()[0])
        inner.parm("colorr").setExpression('ch("../amount")')
        net.createNode("output", "output0").setInput(0, inner)
    net = scene.asset(g, "tool", "studio::tool::1.0", build, scene.node(g, "box", "box1"),
                      spare={"amount": 0.5, "unused": 1.0}, delayed=True)
    scene.display(net)
    scene.cook_all()
    a = cleared(ask_why(scene, "/obj/geo1/tool/amount"))
    assert "/obj/geo1/tool/inner" in a.way
    a = cleared(ask_why(scene, "/obj/geo1/tool/unused"), "upstream")
    assert "reads" in a.found[0].says
    # the inner copy follows the asset's setting
    cleared(ask_why(scene, "/obj/geo1/tool/inner/colorr"), "driven")


def test_wrangle_settings_are_read_by_the_code(scene):
    g = scene.geo()
    ctrl = scene.node(g, "null", "ctrl")
    scene.add_spare(ctrl, "gain", 1.0)
    scene.add_spare(ctrl, "forgotten", 1.0)
    w = scene.wrangle(g, "w", scene.node(g, "box", "box1"), snippet='@P.y += chf("../ctrl/gain");',
                      run=lambda geo, c: None)
    scene.display(w)
    scene.cook_all()
    a = cleared(ask_why(scene, "/obj/geo1/ctrl/gain"))
    assert a.way == ("/obj/geo1/ctrl/gain", "/obj/geo1/w/snippet", "/obj/geo1/w")
    assert names(ask_why(scene, "/obj/geo1/ctrl/forgotten")) == {"upstream"}   # the display flag wouldn't help
    cleared(ask_why(scene, ctrl))


def test_a_take_that_is_not_rendered(scene):
    light = scene.node("/stage", "light", "key", primpath="/lights/key")
    rop = scene.node("/stage", "usdrender_rop", "render", light)
    parm = light.parm("xn__inputsexposure_vya")
    scene.cook_all()
    assert not names(ask_why(scene, parm, output=rop))
    take = scene.add_take("night", parms=[parm.tuple()])
    scene.set(rop, take="night")
    a = ask_why(scene, parm, output=rop)            # changed in Main, rendered from "night"
    assert names(a) == {"take"} and "night" in a.found[0].says and a.state == facts.PROVEN
    scene.current_take = take
    assert not names(ask_why(scene, parm, output=rop))
    scene.set(rop, take="deleted")
    assert state(ask_why(scene, parm, output=rop), "take") == facts.NOT_CHECKED
