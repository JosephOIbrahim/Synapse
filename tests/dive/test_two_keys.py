"""Keys that hold different expressions: no question works them out on a node that has yet to cook."""
import pytest
from stand_in._strict import exprLanguage
from stand_in.parms import Keyframe

from synapse.dive import reach, trace, why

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


def test_keys_set_by_hand_are_still_called_keys(scene):
    """Taken as given, not measured: hou.Parm.expression() says "bezier()" for them."""
    from synapse.dive import walk
    box = scene.node(scene.geo(), "box", "box1")
    with scene.building():
        for frame in (1, 24):
            key = Keyframe()
            key.setFrame(frame)
            key.setExpression("bezier()", exprLanguage.Hscript)
            box.parm("sizex").setKeyframe(key)
    assert not walk.cooked(box) and walk.holder(box.parm("sizex")).driven == "keyframes"
