"""What a round in a Houdini window showed, acted out: a question must not mark the scene, must not lead with a
setting the change never meets, and must say so when Esc ended the cook."""
import pytest
from stand_in.parms import Keyframe, type_by_hand
from synapse.dive import facts, trace, walk
from why_help import ask_why, names, said_as


def box(scene):
    g = scene.geo()
    node = scene.node(g, "box", "box1")
    scene.display(scene.node(g, "null", "OUT", node))
    return node


def stage(scene, soppath=""):
    light = scene.node("/stage", "light", "key", primpath="/lights/key")
    last = scene.node("/stage", "karmarendersettings", "settings", light)
    scene.display(last)
    return last


@pytest.mark.parametrize("asked", ["/obj/geo1/box1", "/obj/geo1/box1/sizex", "/stage/key", "/stage/settings"])
def test_a_stage_that_was_never_cooked_stays_that_way(scene, asked):
    box(scene)
    settings = stage(scene)
    scene.hou.node("/obj/geo1/OUT")._scene._pull(scene.hou.node("/obj/geo1/OUT"))
    ask_why(scene, asked)               # raises when a call could have composed the stage
    assert settings.cookCount() == 0


def test_the_calls_that_could_compose_a_stage_are_asked_once_it_is_there(scene):
    settings = stage(scene).inputs()[0]
    with scene.read_only():
        assert walk.ask(settings, "warnings") is None and walk.ask(settings, "isTimeDependent", "no") == "no"
    scene.cook_all()
    with scene.read_only():
        assert walk.ask(settings, "warnings") == () and walk.ask(settings, "isTimeDependent", "no") is False


ASKS_THE_STAGE = "len(hou.pwd().inputs()[0].stage().GetPrimAtPath('/').GetChildren())"


@pytest.fixture
def asking(scene):
    """A light and render settings as they can come: with expressions that ask the stage. Nothing has cooked."""
    from stand_in._strict import exprLanguage
    box(scene)
    last = stage(scene)
    light = scene.hou.node("/stage/key")
    with scene.building():
        for node, name in ((light, "xn__inputsintensity_i0a"), (last, "resolutiony")):
            node.parm(name).setExpression(ASKS_THE_STAGE, exprLanguage.Python)
    out = scene.hou.node("/obj/geo1/OUT")
    out._scene._pull(out)
    return light


@pytest.mark.parametrize("question", ["why", "reach", "trace"])
@pytest.mark.parametrize("asked", ["/obj/geo1/box1", "/obj/geo1/box1/sizex", "/stage/key", "/stage/key/xn__inputsexposure_vya",
                                   "/stage/key/xn__inputsintensity_i0a", "/stage/settings"])
def test_an_expression_that_asks_the_stage_is_read_and_not_worked_out(scene, asking, question, asked):
    from synapse.dive import reach, why
    with scene.read_only():             # raises when a call could have composed the stage
        {"why": why.why, "reach": reach.reach, "trace": trace.trace}[question](asked, hou=scene.hou)
    assert not scene.violations and asking.cookCount() == 0


def test_the_expression_is_told_all_the_same(scene, asking):
    answer = ask_why(scene, "/stage/key/xn__inputsintensity_i0a")
    assert "is driven by an expression" in said_as(answer, "driven", facts.FOUND)


def test_a_menu_that_a_script_makes_is_read_as_typed(scene, asking):
    control = next(p for p in asking.parms() if p.name().startswith("xn__inputsexposure_control"))
    with scene.building():
        control.set("none")
    with scene.read_only():
        assert walk.ask(control, "menuItems") is None and walk.menu(control) == () and walk.ask(control, "evalAsString") == "none"
    assert "the menu beside it leaves the value alone" in said_as(ask_why(scene, "/stage/key/xn__inputsexposure_vya"), "disabled", facts.FOUND)


def test_a_menu_only_its_script_can_tell_is_left_unread_and_said(scene, asking, monkeypatch):
    monkeypatch.setattr(walk, "_typed_choice", lambda parm: None)
    answer = ask_why(scene, "/stage/key/xn__inputsexposure_vya")
    assert "is set to can't be told before /stage/key has cooked" in said_as(answer, "disabled", facts.NOT_CHECKED)


def test_whether_a_node_changes_over_time_is_unknown_before_it_cooked(scene):
    node = box(scene)
    with scene.read_only():
        assert walk.time_dependent(node) is None and walk.ask(node, "isTimeDependent") is None
    scene.cook_all()
    with scene.read_only():
        assert walk.time_dependent(node) is False


def test_keys_with_different_expressions_are_unread_and_not_none(scene, asking):
    parm = asking.parm("xn__inputsexposure_vya")
    with scene.building():
        for frame, text in ((1, "ch('../a/b')"), (10, "ch('../c/d')")):
            key = Keyframe()
            key.setFrame(frame)
            key.setExpression(text)
            parm.setKeyframe(key)
    with scene.read_only():
        assert walk.ask(parm, "keyframes") is None and walk.holder(parm).driven == "an expression"
        assert not walk.works_alone(parm)


def test_the_stand_in_catches_such_a_call(scene):
    from stand_in.scene import ReadOnlyViolation
    settings = stage(scene)
    with pytest.raises(ReadOnlyViolation), scene.read_only():
        settings.updateParmStates()


def test_a_setting_the_change_never_meets_does_not_lead(scene):
    """A greyed out setting in /stage led the answer about a box that isn't even there."""
    node = box(scene)
    last = stage(scene)
    last._pstate("primpath").disabled = True
    scene.cook_all()
    answer = ask_why(scene, node.path())
    said = " ".join(answer.notes) + " ".join(c.says for c in answer.checks if c.state == facts.FOUND)
    assert "/stage" not in said and not names(answer)


def test_a_cook_that_was_stopped_is_told_as_that(scene, monkeypatch):
    from stand_in import sops
    box(scene)
    budget = facts.Budget(cook=True)
    monkeypatch.setattr(sops.SopNode, "geometry", lambda self, output_index=0: None)
    trace.trace("/obj/geo1/OUT", "P", budget=budget, hou=scene.hou)
    assert budget.cook_stopped.startswith("/obj/geo1/")


def test_a_failed_cook_is_not_called_stopped(scene, monkeypatch):
    node = box(scene)
    scene.set_error(node, "Bad size")
    budget = facts.Budget(cook=True)
    answer = trace.trace("/obj/geo1/OUT", "P", budget=budget, hou=scene.hou)
    assert not budget.cook_stopped and answer.state != facts.PROVEN


@pytest.fixture
def keyed(scene):
    node = box(scene)
    with scene.building():
        for frame, value in ((1, 1.0), (10, 2.0)):
            key = Keyframe()
            key.setFrame(frame)
            key.setValue(value)
            node.parm("sizex").setKeyframe(key)
    scene.cook_all()
    return node.parm("sizex")


def test_a_typed_value_is_lost_and_a_scripts_value_is_back(scene, keyed):
    with scene.building():
        scene.set_frame(5)
        type_by_hand(keyed, 7.0)
        scene.set_frame(6)
        scene.set_frame(5)
        assert keyed.eval() != 7.0
        keyed.setPending(7.0)
        scene.set_frame(6)
        assert keyed.eval() != 7.0
        scene.set_frame(5)
        assert keyed.eval() == 7.0


def test_asked_about_the_whole_node_the_lost_value_is_told_with_an_if(scene, keyed):
    scene.set_frame(5)
    scene.cook_all()
    answer = ask_why(scene, "/obj/geo1/box1")
    told = " ".join(answer.notes) + " ".join(c.says for c in answer.checks)
    assert "If /obj/geo1/box1/sizex is what you changed" in told and answer.state != facts.PROVEN


def test_an_unlocked_asset_is_not_called_changed(scene):
    g = scene.geo()
    asset = scene.asset(g, "look", "show::look", lambda n: scene.display(scene.node(n, "color", "tint")), scene.node(g, "box", "b"))
    scene.display(asset)
    scene.cook_all()
    assert not [n for n in ask_why(scene, asset.path()).notes if "unlocked" in n]
    with scene.building():
        asset.allowEditingOfContents()
    scene.cook_all()
    said = [n for n in ask_why(scene, asset.path()).notes if "unlocked asset" in n]
    assert len(said) == 1 and "no longer matches" not in said[0]
