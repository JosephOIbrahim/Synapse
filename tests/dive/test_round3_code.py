"""What code really reads, and asking by path."""
import pytest

from synapse.dive import facts
from synapse.dive.code_refs import HSCRIPT, PYTHON, VEX, read
from synapse.dive.why import why
from test_reach import go
from test_attack_sop import grid
from tracing import ask, maker, told
from why_help import ask_why, names


def reads(text, language=VEX):
    code = read(text, language)
    return [(r.path, r.runs) for r in code.refs], code.worked_out


@pytest.mark.parametrize("text, refs, more", [
    ('f@a = chf("../ctrl/tx");', [("../ctrl/tx", True)], False),
    ('// chf("../ctrl/tx")\nf@a = 1;', [], False),
    ('/* chf("../ctrl/tx")\n still */ f@a = chf("b");', [("b", True)], False),
    ('printf("// %g", chf("b"));', [("b", True)], False),
    ('s@say = "chf(\'../ctrl/tx\')";', [], False),
    ('s@say = "it is \\"chf(1)\\""; f@a = ch("b");', [("b", True)], False),
    ('if (@P.y > ch("b")) f@a = ch("c"); f@d = ch("d");', [("b", True), ("c", False), ("d", True)], False),
    ('if (@P.y > 0) { f@a = ch("c"); } else f@a = ch("e");\nf@d = ch("d");',
     [("c", False), ("e", False), ("d", True)], False),
    ('for (int i = 0; i < chi("n"); i++) { f@a += ch("c"); }', [("n", True), ("c", False)], False),
    ('float f(float x) { return x * ch("c"); }\nf@a = ch("b");', [("c", False), ("b", True)], False),
    ('if (@ptnum) return; f@a = ch("c");', [("c", False)], False),
    ('f@a = @ptnum ? ch("a") : ch("b"); f@c = ch("c");', [("a", False), ("b", False), ("c", True)], False),
    ('#if 0\nf@a = ch("a");\n#else\nf@a = ch("b");\n#endif\nf@c = ch("c");', [("b", False), ("c", True)], False),
    ('v@v = {1, 0, 0}; f@a = ch("a");', [("a", True)], False),
    ('f@a = ch("../ctrl/" + chs("name"));', [("name", True)], True),
    ('f@a = ch("../ctrl/" "tx");', [("../ctrl/tx", True)], False),
    ('f@a = ch("../`chs("which")`/tx");', [("which", True)], True),
    ('v@a = point("op:../src", "P", 0);', [("../src", True)], False),
    ('v@a = point(sprintf("op:../%s", "src"), "P", 0);', [], True),
    ('v@a = point("op:../s" + "rc", "P", 0);', [], True),
])
def test_what_vex_reads(text, refs, more):
    found, worked_out = reads(text)
    if "`" in text:             # the piece in backticks is read, and what it leads to isn't known
        assert worked_out
        return
    assert (sorted(found), worked_out) == (sorted(refs), more)


@pytest.mark.parametrize("text, refs, more", [
    ('ch("../ctrl/tx") * 2', [("../ctrl/tx", True)], False),
    ('# ch("../ctrl/tx")\n3', [], False),
    ('{\n# ch("a")\nreturn ch("b");\n}', [("b", True)], False),
    ('{ if ($F > 3) { return ch("a"); } return ch("b"); }', [("a", False), ("b", False)], False),
    ('ch("../" + "tx")', [], True),
])
def test_what_an_expression_reads(text, refs, more):
    assert reads(text, HSCRIPT) == (refs, more)


@pytest.mark.parametrize("text, refs, more", [
    ('hou.ch("../ctrl/tx")', [("../ctrl/tx", True)], False),
    ('# hou.ch("a")\n"""hou.ch("b")"""\nx = "hou.ch(\'c\')"', [], False),
    ('node = hou.pwd()\nv = node.parm("../ctrl/tx").eval()', [("../ctrl/tx", True)], False),
    ('c = hou.node("../ctrl")\nv = c.evalParm("tx")', [("../ctrl", True), ("../ctrl/tx", True)], False),
    ('hou.pwd().parent().parm("heat").eval()', [("../heat", True)], False),
    ('def f():\n    return hou.ch("a")\nx = hou.ch("b")', [("a", False), ("b", True)], False),
    ('if x:\n    y = hou.ch("a")\nelse:\n    y = hou.ch("b")', [("a", False), ("b", False)], False),
    ('v = hou.ch("a") if x else 0', [("a", False)], False),
    ('hou.ch("../%s/tx" % name)', [], True),
    ('hou.ch("a" ', [], True),
])
def test_what_python_reads(text, refs, more):
    assert reads(text, PYTHON) == (refs, more)


def control(s, snippet, kind="attribwrangle", parm="snippet"):
    g = s.geo()
    ctrl = s.node(g, "xform", "ctrl", s.node(g, "box", "box1"))
    node = s.wrangle(g, "code", grid(s, g), snippet=snippet)
    return g, ctrl, node


def test_a_comment_is_no_link(worlds):
    s = worlds
    _g, ctrl, _n = control(s, '// was chf("../ctrl/tx")\ns@hint = "chf(\'../ctrl/tx\')";')
    assert not [x for x in go(s, ctrl.parm("tx")).steps if x.setting]


def test_code_that_reads_it(worlds):
    s = worlds
    _g, ctrl, node = control(s, 'f@a = chf("../ctrl/tx");')
    a = go(s, ctrl.parm("tx"))
    step, = [x for x in a.steps if x.setting]
    assert step.path == node.path() and step.proof == "Its code reads /obj/geo1/ctrl/tx." and a.state == facts.PROVEN


@pytest.mark.parametrize("snippet", ['if (@ptnum > 9) f@a = chf("../ctrl/tx");', 'f@a = chf("../ctrl/tx");'])
def test_code_that_may_not_run(worlds, snippet):
    s = worlds
    _g, ctrl, node = control(s, snippet)
    if "if" not in snippet:
        with s.building():
            node.bypass(True)
    a = go(s, ctrl.parm("tx"))
    step, = [x for x in a.steps if x.setting]
    assert ("may not run" in step.proof or "bypassed" in step.proof) and a.state == facts.PARTLY and a.unread


def test_a_whole_color_read_by_code(worlds):
    s = worlds
    g = s.geo()
    tint = s.node(g, "color", "tint", s.node(g, "box", "box1"))
    s.wrangle(g, "code", tint, snippet='v@Cd = chv("../tint/color");')
    for name in ("colorr", "colorb"):
        assert "/obj/geo1/code/snippet" in [x.setting for x in go(s, tint.parm(name)).steps]


def test_why_takes_no_way_from_a_comment(worlds):
    """A way that only a comment makes would hide that the change goes nowhere."""
    s = worlds
    g, ctrl, node = control(s, '/* chf("../ctrl/tx") */ f@a = 1; // op:../ctrl')
    s.display(node)
    s.cook_all()
    assert "upstream" in names(ask_why(s, ctrl.parm("tx")))


# -- a node, a setting or a path, everywhere ------------------------------------------------------


def test_every_question_takes_a_path(worlds):
    s = worlds
    g = s.geo()
    tint = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))
    last = s.display(s.node(g, "null", "OUT", tint))
    s.cook_all()
    assert maker(ask(s, "/obj/geo1/OUT", "Cd")) == tint.path()
    for thing in (tint, tint.path(), tint.path() + "/"):
        assert [x.path for x in go(s, thing).steps][0] == last.path()
    for thing in (tint.parm("colorr"), "/obj/geo1/tint/colorr", tint.parmTuple("color"), "/obj/geo1/tint/color"):
        assert go(s, thing).steps[-1].path == last.path()
        assert why(thing, output="/obj/geo1/OUT", hou=s.hou).source.startswith("/obj/geo1/tint/color")
        assert ask(s, thing, "Cd").target == tint.path()
    for thing in ("/obj/nope", "/obj/geo1/tint/nope", ""):
        assert go_gone(s, thing) == facts.NOT_FOUND
        assert ask(s, thing, "Cd").state == facts.NOT_FOUND


def go_gone(s, thing):
    from synapse.dive import reach
    return reach.reach(thing, hou=s.hou).state


def test_where_a_setting_gets_its_value(worlds):
    s = worlds
    g = s.geo()

    def inside(node):
        n = s.node(node, "color", "paint", node.indirectInputs()[0])
        n.parm("colorr").setExpression('ch("../heat")')
        n.parm("colorg").setExpression('ch("../heat") * 2')
        n.parm("colorb").setExpression('ch("../" + "heat")')
        s.display(n)
    ctrl = s.node(g, "null", "ctrl")
    ctrl_size = s.node(g, "box", "box1", scale=0.5)
    tool = s.asset(g, "tool", "studio::tool", inside, ctrl_size, spare={"heat": 0.0})
    with s.building():
        tool.parm("heat").setExpression('ch("../box1/scale")')
    for name in ("colorr", "colorg"):
        a = ask(s, f"/obj/geo1/tool/paint/{name}", "")
        assert [x.setting for x in a.steps] == ["/obj/geo1/box1/scale", "/obj/geo1/tool/heat",
                                                f"/obj/geo1/tool/paint/{name}"]
        assert a.state == facts.PROVEN and maker(a) == "/obj/geo1/box1" and a.steps[0].value == "0.5"
    a = ask(s, "/obj/geo1/tool/paint/colorb", "")
    assert a.state == facts.PARTLY and a.unread
    assert ask(s, ctrl.path(), "Cd").state != facts.PROVEN
