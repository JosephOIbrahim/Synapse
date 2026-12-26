"""Keys that hold different expressions: no question works them out on a node that has yet to cook."""
import pytest
from stand_in._strict import OperationFailed, exprLanguage
from stand_in.parms import Keyframe

from synapse.dive import reach, trace, walk, why

COOKS = "npoints('../box1')"


@pytest.mark.parametrize("texts", [("$F", COOKS), (COOKS, "$F"), ("$F", "$F+" + COOKS)])
@pytest.mark.parametrize("question", [why.why, trace.trace, reach.reach])
def test_the_second_key_is_not_worked_out(scene, texts, question):
    box = scene.node(scene.geo(), "box", "box1")
    with scene.building():
        for frame, text in zip((1, 10), texts):
            key = Keyframe()
            key.setFrame(frame)
            key.setExpression(text, exprLanguage.Hscript)
            box.parm("sizex").setKeyframe(key)
    before = box.cookCount()
    with scene.read_only():
        question("/obj/geo1/box1/sizex", hou=scene.hou)
    assert not scene.violations and box.cookCount() == before


def keyed(scene, *texts):
    """An uncooked box whose Size X holds these keys. None: a key set by hand, the way an artist does."""
    box = scene.node(scene.geo(), "box", "box1")
    with scene.building():
        for n, text in enumerate(texts):
            key = Keyframe(1.0 + n)
            key.setFrame(1 + 9 * n)
            if text is not None:
                key.setExpression(text, exprLanguage.Hscript)
            box.parm("sizex").setKeyframe(key)
        box.setDisplayFlag(True)
    assert not walk.cooked(box)
    return box


def test_the_stand_in_gives_what_houdini_gives(scene):
    """Seen in 22.0.508: expression() is refused for two keys, also alike ones, and rawValue() has the text of one."""
    one = keyed(scene, None).parm("sizex")
    assert one.expression() == one.rawValue() == "bezier()" and one.keyframes()[0].isExpressionSet()
    two = scene.node(scene.geo("geo2"), "box", "box2")
    with scene.building():
        for frame in (1, 10):
            key = Keyframe(2.0)
            key.setFrame(frame)
            two.parm("sizex").setKeyframe(key)
    assert two.parm("sizex").rawValue() == "bezier()"
    with pytest.raises(OperationFailed):
        two.parm("sizex").expression()


@pytest.mark.parametrize("texts", [(None,), (None, None), (None, "linear()"), ("constant()", None, "ease()"), ("linear()",)])
def test_a_key_set_by_hand_is_called_a_key(scene, texts):
    box = keyed(scene, *texts)
    assert walk.holder(box.parm("sizex")).driven == "keyframes"
    with scene.read_only():
        said = str(why.why("/obj/geo1/box1/sizex", hou=scene.hou))
        told = str(trace.trace("/obj/geo1/box1/sizex", hou=scene.hou))
        reach.reach("/obj/geo1/box1/sizex", hou=scene.hou)
    assert not scene.violations and not box.cookCount()
    assert "animated" in said and "bezier" not in said + told
    assert "driven by an expression" not in said + told and "different expressions" not in said + told
    assert "several keys, one of them an expression" not in said + told


def test_an_expression_on_one_key_is_still_an_expression(scene):
    assert walk.holder(keyed(scene, "$F * 2").parm("sizex")).driven == "an expression"
