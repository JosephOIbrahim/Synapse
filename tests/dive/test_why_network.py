"""Each reason read from the network: once as the cause, once harmless, once unreadable."""
import pytest
from stand_in import World, _strict
from stand_in.sops import SopNode
from synapse.dive import facts
from why_help import ask_why, cleared, names, said_as, state


def refuse(monkeypatch, cls, method):
    def no(self, *a):
        raise _strict.OperationFailed("not now")
    monkeypatch.setattr(cls, method, no)


def line(scene, *middle):
    """box1 -> tint (red) -> middle nodes -> OUT, displayed and cooked."""
    g = scene.geo()
    box = scene.node(g, "box", "box1")
    last = tint = scene.node(g, "color", "tint", box, colorr=1.0, colorg=0.0, colorb=0.0)
    made = []
    for kind, name in middle:
        last = scene.node(g, kind, name, last)
        made.append(last)
    out = scene.display(scene.node(g, "null", "OUT", last))
    scene.cook_all()
    return g, tint, made, out


def test_nothing_in_the_way(worlds):
    _g, tint, _m, _o = line(worlds, ("xform", "move"))
    a = cleared(ask_why(worlds, tint))
    assert a.state == facts.UNKNOWN and a.way == ("/obj/geo1/tint", "/obj/geo1/move", "/obj/geo1/OUT")
    assert a.not_checked and a.output == "/obj/geo1/OUT"


# -- bypass ------------------------------------------------------------------------------------


def test_the_changed_node_is_bypassed(worlds):
    _g, tint, _m, _o = line(worlds)
    with worlds.building():
        tint.bypass(True)
    worlds.cook_all()
    a = cleared(ask_why(worlds, "/obj/geo1/tint/colorr"), "bypass")
    assert a.found[0].path == "/obj/geo1/tint" and a.found[0].fix and a.way[-1] == "/obj/geo1/tint"


def test_a_bypassed_node_after_it_passes_its_first_input_on(worlds):
    _g, tint, (move,), _o = line(worlds, ("xform", "move"))
    with worlds.building():
        move.bypass(True)
    worlds.cook_all()
    cleared(ask_why(worlds, tint))


def test_a_bypassed_merge_drops_the_second_input_unless_there_is_another_way(scene):
    g = scene.geo()
    box = scene.node(g, "box", "box1")
    tint = scene.node(g, "color", "tint", box, colorr=0.5)
    other = scene.node(g, "box", "other")
    both = scene.node(g, "merge", "both", other, tint)
    out = scene.display(scene.node(g, "null", "OUT", both))
    with scene.building():
        both.bypass(True)
    scene.cook_all()
    a = cleared(ask_why(scene, tint), "bypass")
    assert a.found[0].path == "/obj/geo1/both" and "its second input" in a.found[0].says
    # the same node again by name, past the bypass
    again = scene.node(g, "object_merge", "again", objpath1="/obj/geo1/tint")
    last = scene.node(g, "merge", "last", both, again)
    with scene.building():
        out.setInput(0, last)
    scene.cook_all()
    a = cleared(ask_why(scene, tint))
    assert any("another way" in c.says for c in a.checks if c.name == "bypass")


def test_a_bypassed_node_on_a_side_branch(scene):
    g, tint, _m, _o = line(scene)
    side = scene.node(g, "xform", "side", tint)
    with scene.building():
        side.bypass(True)
    scene.cook_all()
    cleared(ask_why(scene, tint))


def test_a_bypass_flag_that_can_not_be_read(scene, monkeypatch):
    _g, tint, _m, _o = line(scene)
    refuse(monkeypatch, SopNode, "isBypassed")
    a = cleared(ask_why(scene, tint))
    assert state(a, "bypass") == facts.NOT_CHECKED


# -- locked geometry -----------------------------------------------------------------------------


def test_locked_geometry(scene, monkeypatch):
    _g, tint, (move,), _o = line(scene, ("xform", "move"))
    with scene.building():
        move.setHardLocked(True)
    a = cleared(ask_why(scene, tint), "frozen")
    assert a.found[0].path == "/obj/geo1/move" and a.way[-1] == "/obj/geo1/move"
    refuse(monkeypatch, SopNode, "isHardLocked")
    assert state(cleared(ask_why(scene, tint)), "frozen") == facts.NOT_CHECKED


def test_locked_geometry_beside_an_open_way(scene):
    g = scene.geo()
    tint = scene.node(g, "color", "tint", scene.node(g, "box", "box1"), colorr=0.5)
    held = scene.node(g, "null", "held", tint)
    scene.display(scene.node(g, "merge", "all", held, tint))
    scene.cook_all()
    with scene.building():
        held.setHardLocked(True)
    cleared(ask_why(scene, tint))


# -- flags and wiring --------------------------------------------------------------------------------


def test_the_display_flag_is_before_the_node(worlds):
    g, tint, _m, out = line(worlds)
    after = worlds.node(g, "xform", "after", out, tx=2.0)
    worlds.cook_all()
    a = cleared(ask_why(worlds, after), "flag", "upstream")
    assert "/obj/geo1/OUT" in next(c.says for c in a.found if c.name == "flag")
    assert "/obj/geo1/after" in next(c.fix for c in a.found if c.name == "flag")


def test_a_node_on_a_loose_branch(worlds):
    g, tint, _m, out = line(worlds)
    loose = worlds.node(g, "color", "loose", worlds.node(g, "box", "box2"), colorr=0.2)
    end = worlds.node(g, "null", "loose_end", loose)
    worlds.cook_all()
    a = cleared(ask_why(worlds, loose), "flag", "upstream")
    assert any("/obj/geo1/loose_end" in c.says for c in a.found)
    # named as the output, there is nothing wrong
    cleared(ask_why(worlds, loose, output=end))


def test_code_that_looks_elsewhere_takes_the_proof_away(scene):
    g = scene.geo()
    loose = scene.node(g, "color", "loose", scene.node(g, "box", "box2"), colorr=0.2)
    box = scene.node(g, "box", "box1")
    run = scene.wrangle(g, "read", box, snippet='string p = "loose"; v@Cd = point(sprintf("op:../%s", p), "Cd", 0);')
    scene.display(run)
    scene.cook_all()
    a = cleared(ask_why(scene, loose))
    assert state(a, "upstream") == facts.NOT_CHECKED and a.unread and a.state == facts.PARTLY


def test_code_that_names_the_node_is_a_way(scene):
    g = scene.geo()
    loose = scene.node(g, "color", "loose", scene.node(g, "box", "box2"), colorr=0.2)
    scene.display(scene.wrangle(g, "read", scene.node(g, "box", "box1"),
                                snippet='v@Cd = point("op:../loose", "Cd", 0);'))
    scene.cook_all()
    a = cleared(ask_why(scene, loose))
    assert state(a, "upstream") == facts.RULED_OUT


@pytest.mark.parametrize("code, lone", [
    ('@P.x += ch("../lone/colorr");', "way"), ('vector v = chv("../lone/color");', "way"),
    ('@P.x += ch( "../lone/colorr" , 1);', "way"), ('@P.x += ch("../lo" + "ne/colorr");', "unknown"),
    ('string n = "lone"; @P.x += ch("../" + n + "/colorr");', "unknown"), ('string n = "x"; @P.x += ch(n);', "unknown"),
    ('@P.x += ch("../lone/nope");', "unknown"), ('@P.x += ch("amount");', "none"), ("@P.x += 1; // ../lone", "none")])
def test_a_wrangle_that_reads_another_nodes_setting(scene, code, lone):
    g = scene.geo()
    box = scene.node(g, "box", "box1")
    scene.node(g, "color", "lone", box, colorr=0.5)
    scene.display(scene.node(g, "attribwrangle", "code", box, snippet=code))
    a = ask_why(scene, "/obj/geo1/lone/colorr")
    if lone == "way":
        assert not names(a) and "/obj/geo1/code" in a.way
    elif lone == "unknown":
        assert not names(a) and a.state == facts.PARTLY and state(a, "upstream") == facts.NOT_CHECKED
    else:
        assert "upstream" in names(a)


def test_a_loop_carries_the_change(scene):
    g = scene.geo()
    box = scene.node(g, "box", "box1")
    begin = scene.node(g, "block_begin", "begin", box, method="piece", blockpath="../end")
    tint = scene.node(g, "color", "tint", begin, colorr=0.5)
    scene.display(scene.node(g, "block_end", "end", tint))
    scene.cook_all()
    assert not names(ask_why(scene, box)) and not names(ask_why(scene, tint))


def test_a_stage_switch(worlds):
    a = worlds.node("/stage", "light", "a", primpath="/lights/a")
    b = worlds.node("/stage", "light", "b", primpath="/lights/b")
    pick = worlds.node("/stage", "switch", "pick", a, b, input=1)
    worlds.display(worlds.node("/stage", "null", "OUT", pick))
    worlds.cook_all()
    cleared(ask_why(worlds, a), "switch")
    cleared(ask_why(worlds, b))


def test_over_budget_names_nothing(scene):
    g, tint, _m, _o = line(scene, *[("null", f"n{i}") for i in range(12)])
    loose = scene.node(g, "box", "loose")
    scene.cook_all()
    a = cleared(ask_why(scene, loose, budget=facts.Budget(nodes=6)))
    assert state(a, "upstream") == facts.NOT_CHECKED


# -- switches ------------------------------------------------------------------------------------------


def switched(scene, pick, twice=False):
    g = scene.geo()
    tint = scene.node(g, "color", "tint", scene.node(g, "box", "box1"), colorr=0.5)
    other = scene.node(g, "box", "other")
    sw = scene.node(g, "switch", "pick", tint if twice else other, tint, input=pick)
    scene.display(scene.node(g, "null", "OUT", sw))
    scene.cook_all()
    return tint, sw


def test_a_switch_picks_another_input(worlds):
    tint, _sw = switched(worlds, 0)
    a = cleared(ask_why(worlds, tint), "switch")
    assert a.found[0].path == "/obj/geo1/pick" and "its first input" in a.found[0].says and "its second input" in a.found[0].says
    assert a.way == ("/obj/geo1/tint", "/obj/geo1/pick")


def test_a_switch_that_picks_it(worlds):
    cleared(ask_why(worlds, switched(worlds, 1)[0]))


def test_a_switch_fed_twice_by_the_same_node(worlds):
    cleared(ask_why(worlds, switched(worlds, 0, twice=True)[0]))


def test_a_switch_past_its_last_input_takes_the_last(scene):
    cleared(ask_why(scene, switched(scene, 7)[0]))


def test_a_switch_whose_number_is_not_worked_out(scene):
    tint, sw = switched(scene, 0)
    with scene.building():
        sw.parm("input").setExpression("0 if hou.pwd().name() else 1", scene.hou.exprLanguage.Python)
    a = cleared(ask_why(scene, tint))            # the switch needs to cook first
    assert state(a, "switch") == facts.NOT_CHECKED
    scene.cook_all()
    a = cleared(ask_why(scene, tint), "switch")
    assert "on frame 1" in a.found[0].says


def test_switch_if_is_not_guessed(scene):
    g = scene.geo()
    tint = scene.node(g, "color", "tint", scene.node(g, "box", "box1"), colorr=0.5)
    sw = scene.node(g, "switchif", "maybe", scene.node(g, "box", "other"), tint)
    scene.display(sw)
    assert state(cleared(ask_why(scene, tint)), "switch") == facts.NOT_CHECKED


# -- merges, subnets, files ---------------------------------------------------------------------------------


def test_an_object_merge_entry_turned_off(scene):
    a_, b = scene.geo("a"), scene.geo("b")
    tint = scene.node(a_, "color", "tint", scene.node(a_, "box", "box1"), colorr=0.5)
    scene.display(tint)
    take = scene.node(b, "object_merge", "take", objpath1="/obj/a/tint", enable1=0)
    out = scene.display(scene.node(b, "null", "OUT", take))
    scene.cook_all()
    a = cleared(ask_why(scene, tint, output=out), "merge_off")
    assert a.found[0].proof == "/obj/b/take/enable1 is off."
    scene.set(take, enable1=1)
    scene.cook_all()
    cleared(ask_why(scene, tint, output=out))


def subnet(scene, uses, **asset):
    g = scene.geo()
    tint = scene.node(g, "color", "tint", scene.node(g, "box", "box1"), colorr=0.5)

    def build(net):
        with scene.building():
            inside = net.createNode("null" if uses else "box", "made")
            loose = net.createNode("null", "loose")
            loose.setInput(0, net.indirectInputs()[0])
            if uses:
                inside.setInput(0, net.indirectInputs()[0])
            net.createNode("output", "output0").setInput(0, inside)
    if asset:
        net = scene.asset(g, "deep", "studio::deep::1.0", build, tint, **asset)
    else:
        net = scene.node(g, "subnet", "deep", tint)
        build(net)
    scene.display(scene.node(g, "null", "OUT", net))
    scene.cook_all()
    return tint


@pytest.mark.parametrize("asset", [{}, {"delayed": True}, {"delayed": False}])
def test_a_subnet_that_ignores_its_input(scene, asset):
    a = cleared(ask_why(scene, subnet(scene, False, **asset)), "unused_input")
    assert a.found[0].path == "/obj/geo1/deep" and "first input" in a.found[0].says


@pytest.mark.parametrize("asset", [{}, {"delayed": True}])
def test_a_subnet_that_uses_it(worlds, asset):
    a = cleared(ask_why(worlds, subnet(worlds, True, **asset)))
    assert "/obj/geo1/deep/made" in a.way


def test_a_change_inside_a_subnet_that_is_bypassed(scene):
    g = scene.geo()
    net = scene.node(g, "subnet", "deep", scene.node(g, "box", "box1"))
    with scene.building():
        inner = net.createNode("color", "inner")
        inner.setInput(0, net.indirectInputs()[0])
        net.createNode("output", "output0").setInput(0, inner)
        net.bypass(True)
    scene.display(scene.node(g, "null", "OUT", net))
    scene.cook_all()
    a = cleared(ask_why(scene, inner), "bypass")
    assert a.found[0].path == "/obj/geo1/deep"


@pytest.mark.parametrize("kind", ["filecache", "file"])
def test_a_file_plays_in_place_of_the_network(scene, monkeypatch, kind):
    g = scene.geo()
    box = scene.node(g, "box", "box1")
    tint = scene.node(g, "color", "tint", box, colorr=0.5)
    scene.cook_all()
    scene.add_file("/cache/a.bgeo.sc", box.geometry()._geo)
    cache = scene.node(g, kind, "cache", tint, file="/cache/a.bgeo.sc")
    on, off = ({"loadfromdisk": 1}, {"loadfromdisk": 0}) if kind == "filecache" else \
        ({"filemode": "read"}, {"filemode": "none"})
    scene.set(cache, **on)
    scene.display(scene.node(g, "null", "OUT", cache))
    scene.cook_all()
    a = cleared(ask_why(scene, tint), "disk")
    assert a.found[0].path == "/obj/geo1/cache"
    scene.set(cache, **off)
    scene.cook_all()
    cleared(ask_why(scene, tint))
    if kind == "file":
        scene.set(cache, filemode="auto")
        assert state(cleared(ask_why(scene, tint)), "disk") == facts.NOT_CHECKED


# -- between the output and the eye ----------------------------------------------------------------------------


def manual(scene, monkeypatch):
    monkeypatch.setattr(type(scene.hou), "updateModeSetting", lambda self: _strict.updateMode.Manual)


def test_updates_are_set_to_manual(scene, monkeypatch):
    _g, tint, _m, _o = line(scene)
    manual(scene, monkeypatch)
    cleared(ask_why(scene, tint))                       # everything is up to date: harmless
    scene.set(tint, colorr=0.1)
    # Houdini goes on saying "needs to cook" after an update by hand, so the old result is only a maybe.
    a = cleared(ask_why(scene, tint))
    assert "may still show the old result" in said_as(a, "updates", facts.NOT_CHECKED)
    refuse(monkeypatch, SopNode, "needsToCook")
    assert state(cleared(ask_why(scene, tint)), "updates") == facts.NOT_CHECKED


def test_manual_updates_and_a_node_that_always_asks_to_cook(make_scene, monkeypatch):
    scene = make_scene(World(time_dependent_needs_cook=True))
    _g, tint, _m, _o = line(scene)
    with scene.building():
        tint.parm("colorg").setExpression("$F / 100")
    scene.cook_all()
    manual(scene, monkeypatch)
    assert state(cleared(ask_why(scene, tint)), "updates") == facts.NOT_CHECKED


def test_an_object_that_is_not_displayed(scene, monkeypatch):
    """Whoever is inside the object still sees its geometry, so it is a lead with words that hold there too."""
    from stand_in.node import ObjNode
    _g, tint, _m, out = line(scene)
    monkeypatch.setattr(ObjNode, "isObjectDisplayed", lambda self: False, raising=False)
    a = cleared(ask_why(scene, tint))
    said = next(c for c in a.checks if c.name == "object_off")
    assert said.path == "/obj/geo1" and said.state == facts.NOT_CHECKED and said.fix.startswith("If you look from object level")
    assert "hidden at object level" in said.says and "Inside it, the viewport may still show it" in said.says
    assert any(said.says in n for n in a.notes) and "nothing inside it is seen" not in str(a)
    cleared(ask_why(scene, tint, output=out))           # asked about the node itself
    monkeypatch.setattr(ObjNode, "isObjectDisplayed", lambda self: True, raising=False)
    cleared(ask_why(scene, tint))


def test_a_render_that_leaves_the_frame_out(scene):
    light = scene.node("/stage", "light", "key", primpath="/lights/key")
    rop = scene.node("/stage", "usdrender_rop", "render", light, trange="normal", f=(10, 20, 1))
    scene.cook_all()
    a = ask_why(scene, light, output=rop)
    assert names(a) == {"frame_range"} and "10 to 20" in a.found[0].says
    scene.set_frame(12)
    scene.cook_all()
    assert not names(ask_why(scene, light, output=rop))


# -- asking wrongly -----------------------------------------------------------------------------------------------


def test_nothing_there(scene):
    assert ask_why(scene, "/obj/nope/x").state == facts.NOT_FOUND
    _g, tint, _m, _o = line(scene)
    assert ask_why(scene, tint, output="/obj/nope").state == facts.NOT_FOUND


def test_no_display_flag(scene):
    g = scene.geo()
    a = ask_why(scene, scene.node(g, "box", "box1"))
    assert a.state == facts.UNKNOWN and "display flag" in " ".join(a.notes)


def test_the_stage_is_the_output_when_it_takes_the_object_in(scene):
    g, tint, _m, _o = line(scene)
    loose = scene.node(g, "box", "loose")
    imp = scene.node("/stage", "sopimport", "imp", soppath="/obj/geo1/OUT", primpath="/model")
    scene.display(imp)
    scene.cook_all()
    a = cleared(ask_why(scene, tint))
    assert a.output == "/stage/imp" and a.way == ("/obj/geo1/tint", "/obj/geo1/OUT", "/stage/imp")
    cleared(ask_why(scene, loose), "upstream")
