"""Open the material library, then two nodes deeper: which shader node holds the number."""
import pytest

from synapse.dive import facts
from test_reach import go
from test_trace_lop import author, end
from tracing import ask, maker, told

COLOR = "/materials/look base color"


def box(s, parent, name, inputs=(), outputs=("out",), **parms):
    """A shader subnet with named inputs and outputs. Gives (subnet, its connectors by name)."""
    node = s.node(parent, "subnet", name)
    node.__dict__["_input_names"], node.__dict__["_output_names"] = list(inputs), list(outputs)
    ends = {n: s.node(node, "subnetconnector", n + "_end", connectorkind="input" if n in inputs else "output",
                      parmname=n) for n in (*inputs, *outputs)}
    return node, ends


def plug(s, node, name, source):
    with s.building():
        node.setInput(node._input_names.index(name) if name in (node._input_names or ()) else 0, source)


def library(s):
    return s.node("/stage", "materiallibrary", "mats")


def path(a):
    return [x.path for x in a.steps]


def test_a_number_typed_on_the_shader(worlds):
    s = worlds
    lib = library(s)
    s.node(lib, "mtlxstandard_surface", "look", base_color=(1, 0, 0))
    s.node(lib, "mtlxstandard_surface", "other", base_color=(1, 0, 0))
    a = ask(s, end(s, lib), COLOR)
    assert path(a) == ["/stage/mats/look", "/stage/mats"] and a.state == facts.PROVEN
    assert a.steps[0].setting == "/stage/mats/look/base_color" and a.steps[0].value == "1, 0, 0"
    assert maker(a) == "/stage/mats/look" and a.levels == 2


@pytest.fixture
def builder(worlds):
    """library > builder > colors > constant, wired through a null and out of the subnet."""
    s = worlds
    lib = library(s)
    build, ends = box(s, lib, "look", outputs=("surface",))
    surface = s.node(build, "mtlxstandard_surface", "surf", specular=0.25)
    plug(s, ends["surface"], "surface", surface)
    colors, inner = box(s, build, "colors")
    const = s.node(colors, "mtlxconstant", "tint", signature="color3", value_color3=(0.2, 0.4, 0.6))
    plug(s, inner["out"], "out", s.node(colors, "null", "dot1", const))
    plug(s, surface, "base_color", colors)
    return s, lib, build, colors, const, surface


@pytest.mark.parametrize("joint", ["/", "_"])
def test_a_constant_two_subnets_down(builder, joint):
    s, lib, _b, _c, const, _s = builder
    s.shader_joint = joint
    a = ask(s, end(s, lib), COLOR)
    assert path(a) == ["/stage/mats/look/colors/tint", "/stage/mats/look/colors", "/stage/mats/look/surf",
                       "/stage/mats/look", "/stage/mats"]
    assert a.steps[0].setting == "/stage/mats/look/colors/tint/value_color3" and a.state == facts.PROVEN
    assert a.levels == 4 and a.steps[0].value == "0.2, 0.4, 0.6"
    a = ask(s, s.hou.node("/stage/OUT"), "/materials/look specular")
    assert maker(a) == "/stage/mats/look/surf" and a.state == facts.PROVEN


def test_a_shader_setting_that_follows_another(builder):
    s, lib, build, colors, const, surface = builder
    ctrl = s.node(lib, "mtlxconstant", "ctrl", value=0.5)
    with s.building():
        surface.parm("specular").setExpression('ch("../../ctrl/value")')
    a = ask(s, end(s, lib), "/materials/look specular")
    assert maker(a) == surface.path() and a.steps[0].setting == ctrl.path() + "/value" and "follows" in a.steps[0].proof


def test_an_input_that_comes_from_outside_the_subnet(worlds):
    s = worlds
    lib = library(s)
    look = s.node(lib, "mtlxstandard_surface", "look")
    image = s.node(lib, "mtlximage", "wood", file="/tex/wood.exr")
    grade, ends = box(s, lib, "grade", inputs=("c",))
    mix = s.node(grade, "mtlxmultiply", "mult")
    plug(s, mix, "in1", ends["c"])
    plug(s, ends["out"], "out", mix)
    plug(s, grade, "c", image)
    plug(s, look, "base_color", grade)
    a = ask(s, end(s, lib), COLOR)
    assert path(a) == ["/stage/mats/wood", "/stage/mats/grade/mult", "/stage/mats/grade", "/stage/mats/look",
                       "/stage/mats"]
    assert a.steps[0].setting == "/stage/mats/wood/file" and "/tex/wood.exr" in a.steps[0].proof
    assert told(a) == [("wood", "created"), ("mult", "rebuilt")] and a.state == facts.PROVEN


def test_a_later_edit_is_the_one_that_sets_it(worlds):
    s = worlds
    lib = library(s)
    s.node(lib, "mtlxstandard_surface", "look", base_color=(1, 0, 0))

    def over(a, _c):
        from pxr import Gf
        a.touch(a.stage.GetPrimAtPath("/materials/look/look")).GetAttribute("inputs:base_color").Set(Gf.Vec3f(0, 1, 0))
    a = ask(s, end(s, author(s, "over", lib, run=over)), COLOR)
    assert told(a) == [("look", "created"), ("over", "changed")]


def test_a_value_that_no_shader_node_holds_is_not_pinned_on_one(worlds):
    s = worlds
    lib = library(s)
    look = s.node(lib, "mtlxstandard_surface", "look", base_color=(1, 0, 0))

    def other(a, c):
        from pxr import Sdf, UsdShade
        a.define("/materials/look", "Material")
        UsdShade.Shader(a.define("/materials/look/look", "Shader")).CreateInput(
            "base_color", Sdf.ValueTypeNames.Color3f).Set((0, 0, 1))
    s.set_python(lib, other)
    a = ask(s, end(s, lib), COLOR)
    assert look.path() not in path(a) and a.state == facts.PARTLY and a.unread


def test_asking_the_object_that_wears_it(worlds):
    s = worlds
    g = s.geo()
    s.display(s.node(g, "box", "box1"))
    lib = s.node("/stage", "materiallibrary", "mats", s.node("/stage", "sopimport", "imp", soppath="/obj/geo1/box1",
                                                           primpath="/imp"))
    s.node(lib, "mtlxstandard_surface", "look", metalness=0.75)
    wear = s.node("/stage", "assignmaterial", "wear", lib, primpattern1="/imp", matspecpath1="/materials/look")
    a = ask(s, end(s, wear), "/imp/mesh_0 metalness")
    assert maker(a) == "/stage/mats/look" and "wears the material" in " ".join(a.notes)


def test_asking_a_shader_node_itself(builder):
    s, lib, _b, _c, const, surface = builder
    s.cook_all()
    a = ask(s, surface, "base color")
    assert maker(a) == const.path() and a.state == facts.PROVEN and a.steps[-1].path == surface.path()
    assert ask(s, surface.path(), "specular").steps[0].setting == surface.path() + "/specular"
    assert ask(s, surface, "nope").state == facts.NOT_FOUND


def test_a_bypassed_shader_node_is_not_the_answer(builder):
    s, lib, _b, _c, const, surface = builder
    last = end(s, lib)
    with s.building():
        const.bypass(True)
    s.cook_all()
    a = ask(s, last, COLOR)
    assert maker(a) is None and a.state != facts.PROVEN


def test_a_shader_setting_reaches_out_of_its_subnet(builder):
    s, lib, _b, _c, const, surface = builder
    after = end(s, lib)
    assert {surface.path(), lib.path(), after.path()} <= {x.path for x in go(s, const, levels=12).steps}
