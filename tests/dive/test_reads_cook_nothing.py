"""An expression that asks another node for its result cooks that node. On a node that has yet to cook it is never
worked out, and what hangs on it is said to be unread. ``read_only`` fails a test that works one out."""
import re
from pathlib import Path

import pytest

import tracing
from stand_in.scene import ReadOnlyViolation
from synapse.dive import facts, reach, trace_shader, walk, why_data, why_graph
from synapse.server import dive_read
from why_help import ask_why, cleared, names, state

COOKS = 'npoints("../far")'
ROOT = Path(walk.__file__).resolve().parent


def drive(scene, node, name, more=""):
    with scene.building():
        node.parm(name).setExpression(COOKS + more)


@pytest.fixture
def net(scene):
    g = scene.geo()
    scene.node(g, "box", "far")
    return scene, g


def dirty(scene):
    """The node the expressions ask has changed, so asking again would cook it."""
    scene.cook_all()
    with scene.building():
        scene.hou.node("/obj/geo1/far").parm("sizex").set(4)


def test_the_stand_in_catches_it(net):
    scene, g = net
    box = scene.node(g, "box", "near")
    drive(scene, box, "sizex")
    dirty(scene)
    with pytest.raises(ReadOnlyViolation, match="which could cook"):
        with scene.read_only():
            box.parm("sizex").eval()
    scene.cook_all()
    with scene.read_only():
        assert box.parm("sizex").eval() == 8 and walk.ask(box.parm("sizex"), "eval") == 8


def test_every_value_goes_through_the_one_guarded_place():
    """``walk.ask`` is the only way to a setting's value, so a new line of code can't forget to ask first."""
    files = [*ROOT.glob("*.py"), Path(dive_read.__file__)]
    assert len(files) > 15
    bare = [f"{f.name}: {line.strip()}" for f in files for line in f.read_text(encoding="utf-8").splitlines()
            if re.search(r"\.(?:eval\w*|rawValue)\s*\(|getattr\([^)]*eval", line) and "callable(getattr" not in line]
    assert bare == []


def test_a_value_that_could_cook_is_not_given(net):
    scene, g = net
    box = scene.node(g, "box", "near")
    drive(scene, box, "sizex")
    dirty(scene)
    with scene.read_only():
        assert walk.ask(box.parm("sizex"), "eval") is None and walk.ask(box.parmTuple("size"), "eval") is None
        assert walk.ask(box.parm("sizey"), "eval") == 1.0


def test_an_object_merge_whose_entries_an_expression_counts(net):
    """What it brings in isn't known, so it can't be said that the box doesn't feed the output."""
    scene, g = net
    box = scene.node(scene.geo("other"), "box", "box1")
    take = scene.node(g, "object_merge", "take", objpath1=box.path())
    scene.display(take)
    drive(scene, take, "numobj", " > 0")
    dirty(scene)
    answer = ask_why(scene, box, output=take)
    assert answer.state != facts.PROVEN and not names(answer)
    with scene.read_only():
        assert walk.imports(take)[1] == ['`npoints("../far") > 0`']


def test_a_path_an_expression_puts_together(net):
    scene, g = net
    box = scene.node(scene.geo("other"), "box", "box1")
    with scene.building():
        take = scene.node(g, "object_merge", "take")
        take.parm("objpath1").set('/obj/other/box`npoints("../far") - 7`')
    scene.display(take)
    dirty(scene)
    assert not names(ask_why(scene, box, output=take))
    with scene.read_only():
        assert walk.imports(take)[0] == []


def test_a_group_an_expression_names_is_not_called_empty(net):
    scene, g = net
    tint = scene.node(g, "color", "tint", scene.node(g, "box", "box1"))
    with scene.building():
        tint.parm("group").set('`npoints("../far")`')
    scene.display(tint)
    dirty(scene)
    answer = ask_why(scene, tint)
    assert state(answer, "pattern") == facts.NOT_CHECKED
    reasons = why_data.Reasons()
    with scene.read_only():
        why_data.check_group(tint, walk.Meter(), reasons, None)
    assert "An expression gives the group" in reasons.all()[0].proof


def test_the_number_of_an_output_an_expression_gives(net):
    scene, g = net
    sub = scene.node(g, "subnet", "sub")
    out = scene.node(sub, "output", "out0", scene.node(sub, "box", "inner"))
    with scene.building():
        out.parm("outputidx").setExpression('npoints("../../far") - 8')
    dirty(scene)
    with scene.read_only():
        made = walk.result(sub, 0, scene.hou)
        assert made.node is None and "could not be read" in made.why and walk.made_result(out, scene.hou) == []
    scene.cook_all()
    assert walk.result(sub, 0, scene.hou).node.path() == out.path()


def test_a_switch_that_may_pick_by_name(net):
    scene, g = net
    pick = scene.node(g, "switch", "pick", scene.node(g, "box", "a"), scene.node(g, "box", "b"))
    if pick.parm("chooseinputbyname") is None:
        scene.add_spare(pick, "chooseinputbyname", 0)
    drive(scene, pick, "chooseinputbyname", " > 0")
    dirty(scene)
    with scene.read_only():
        choice = walk.chosen_input(pick)
    assert choice.index is None and "could not be read" in choice.why


def test_a_driven_setting_gives_no_value_before_it_cooked(net):
    scene, g = net
    box = scene.node(g, "box", "near")
    drive(scene, box, "sizex")
    scene.display(box)
    dirty(scene)
    said = cleared(ask_why(scene, box.parm("sizex")), "driven").found[0].says
    assert "driven by an expression" in said and "It gives" not in said
    scene.cook_all()
    assert "It gives 8 now" in ask_why(scene, box.parm("sizex")).found[0].says


def test_reach_and_trace_of_a_setting_like_that(net):
    scene, g = net
    box = scene.node(g, "box", "near")
    drive(scene, box, "sizex")
    move = scene.node(g, "xform", "move", box)
    with scene.building():
        move.parm("tx").setExpression('ch("../near/sizex")')
    dirty(scene)
    with scene.read_only():
        answer = reach.reach(box.parm("sizex"), hou=scene.hou)
    assert [s.setting for s in answer.steps if s.setting] == [move.parm("tx").path()]
    made = tracing.ask(scene, box.parm("sizex"), "").steps[-1]
    assert made.did == facts.CREATED and made.value == "" and "An expression works it out here" in made.proof


def test_a_shader_value_like_that_is_told_without_its_number(scene):
    lib = scene.node("/stage", "materiallibrary", "mats")
    red = scene.node(lib, "mtlxstandard_surface", "red")
    scene.node(scene.geo("g"), "box", "far")
    with scene.building():
        red.parm("base").setExpression('npoints("/obj/g/far")')
    with scene.read_only():
        steps = trace_shader.ShaderTrace(walk.Meter(), scene.hou).follow(red, "base")
    assert steps[-1].value == "" and "driven by an expression" in steps[-1].proof


# -- greyed out and hidden ------------------------------------------------------------------------------------------------


def grey(scene, parm, on=True):
    with scene.building():
        parm.disable(on)


def test_the_stand_in_is_stale_until_it_is_asked(net):
    scene, g = net
    tint = scene.node(g, "color", "tint")
    grey(scene, tint.parm("colorr"))
    assert tint.parm("colorr").isDisabled() is False
    tint.updateParmStates()
    assert tint.parm("colorr").isDisabled() is True
    grey(scene, tint.parm("colorr"), False)
    assert tint.parm("colorr").isDisabled() is True


@pytest.mark.parametrize("was, is_", [(False, True), (True, False)])
def test_greyed_out_is_what_holds_now_and_not_when_a_pane_last_looked(net, was, is_):
    scene, g = net
    tint = scene.node(g, "color", "tint", scene.node(g, "box", "box1"))
    scene.display(tint)
    grey(scene, tint.parm("colorr"), was)
    tint.updateParmStates()
    grey(scene, tint.parm("colorr"), is_)
    scene.cook_all()
    answer = ask_why(scene, tint.parm("colorr"))
    assert ("disabled" in names(answer)) is is_
    tint.__dict__["_refreshed"] = 0
    one = walk.Meter()
    for name in ("colorr", "colorg", "colorb"):
        why_graph.greyed_out(tint, tint.parm(name), one)
    assert tint.__dict__["_refreshed"] == 1             # once for each node of a question


def test_reach_says_greyed_out_as_it_is_now(net):
    scene, g = net
    box, move = scene.node(g, "box", "near"), scene.node(g, "xform", "move")
    with scene.building():
        move.parm("tx").setExpression('ch("../near/sizex")')
    grey(scene, move.parm("tx"))
    scene.cook_all()
    answer = reach.reach(box.parm("sizex"), hou=scene.hou)
    assert "greyed out" in answer.steps[0].proof


def test_a_slider_the_pane_hides_now_is_not_offered(net):
    scene, g = net
    null = scene.node(g, "null", "ctrl")
    scene.add_spare(null, "heat", .5)
    scene.add_spare(null, "old", .5)
    null._pstate("old").hidden = True
    assert [p.name() for p in dive_read.sliders(null)] == ["heat"]


def test_greyed_out_is_left_open_when_the_rule_could_cook(net, monkeypatch):
    from stand_in import _strict
    from stand_in.parms import ParmTemplate
    monkeypatch.setattr(ParmTemplate, "conditionals", raising=False,
                        value=lambda self: {_strict.EnumValue("parmCondType", "DisableWhen"): "{ enable == 0 }"})
    scene, g = net
    tint = scene.node(g, "color", "tint", scene.node(g, "box", "box1"))
    scene.display(tint)
    drive(scene, tint, "enable", " > 0")
    grey(scene, tint.parm("colorr"))
    dirty(scene)
    tint.__dict__["_refreshed"] = 0
    answer = ask_why(scene, tint.parm("colorr"))
    assert tint.__dict__["_refreshed"] == 0 and "disabled" not in names(answer)
    said = next(c for c in answer.checks if c.name == "disabled")
    assert said.state == facts.NOT_CHECKED and "can't be told before /obj/geo1/tint has cooked" in said.says
    scene.cook_all()
    assert "disabled" in names(ask_why(scene, tint.parm("colorr")))


# -- who touched it -------------------------------------------------------------------------------------------------------


def test_asking_who_touched_a_driven_setting_cooks_and_changes_nothing(net):
    scene, g = net
    box = scene.node(g, "box", "near")
    drive(scene, box, "sizex")
    dirty(scene)
    before = scene.fingerprint()
    with scene.read_only():
        for path, what in ((box.path(), "sizex"), (box.path(), ""), (box.path() + "/sizex", "")):
            assert dive_read.read(scene.hou, "who", path, what).answer is not None
    assert scene.fingerprint() == before
