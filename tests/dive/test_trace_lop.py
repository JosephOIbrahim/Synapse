"""Which LOP sets it, and which opinions lose, on real USD layers in every world."""
import pytest

from synapse.dive import facts
from tracing import ask, told

EXP, INT, EXP_ON, INT_ON = ("xn__inputsexposure_vya", "xn__inputsintensity_i0a",
                            "xn__inputsexposure_control_wcb", "xn__inputsintensity_control_jeb")


def light(s, name, *inputs, path="/lights/key", **values):
    return s.node("/stage", "light", name, *inputs, primpath=path, **values)


def end(s, *inputs, name="OUT"):
    node = s.node("/stage", "null", name, *inputs)
    s.display(node)
    s.cook_all()
    return node


def author(s, name, *inputs, run):
    node = s.node("/stage", "pythonscript", name, *inputs)
    s.set_python(node, run)
    return node


def put(path, attr, value, kind="Float"):
    def run(a, _cook):
        from pxr import Sdf
        prim = a.stage.OverridePrim(path)
        prim.CreateAttribute(attr, getattr(Sdf.ValueTypeNames, kind)).Set(value)
        a.touch(prim)
    return run


def setter(answer):
    """The node that sets the value as it is: the last one that made or changed it, or that wrote
    it again on top."""
    names = [s.path.rsplit("/", 1)[-1] for s in answer.steps
             if s.did in (facts.CREATED, facts.CHANGED) or "one to change" in s.proof]
    return names[-1] if names else None


@pytest.mark.parametrize("what", ["/lights/key.inputs:exposure", "/lights/key exposure",
                                  "exposure on /lights/key", "exposure"])
def test_a_light_set_and_changed(worlds, what):
    s = worlds
    one = light(s, "key", **{EXP: 3.0})
    two = light(s, "boost", one, **{EXP: 5.0, INT_ON: "none"})
    a = ask(s, end(s, two), what)
    assert a.state == facts.PROVEN and told(a) == [("key", "created"), ("boost", "changed")]
    assert a.steps[1].value == "5" and a.steps[1].before == "3"
    assert a.steps[1].setting == "/stage/boost/xn__inputsexposure_vya"
    if not s.world.active_layer_accumulates:        # there the first opinion was overwritten
        assert [x.path for x in a.loses] == ["/stage/key"]
    b = ask(s, s.hou.node("/stage"), "/lights/key intensity")
    assert told(b) == [("key", "created")] and setter(b) == "key"


def test_the_same_number_written_again_on_top(worlds):
    s = worlds
    two = light(s, "again", light(s, "key", **{EXP: 3.0}), **{EXP: 3.0})
    a = ask(s, end(s, two), "/lights/key exposure")
    assert setter(a) == "again" and told(a) == [("key", "created")]


def test_a_weaker_opinion_added_later_does_not_win(worlds):
    s = worlds

    def weak(a, _c):
        from pxr import Sdf
        layer = Sdf.Layer.CreateAnonymous("weak.usda")
        layer.ImportFromString('#usda 1.0\nover "lights"\n{\n over "key"\n {\n'
                               '  float inputs:exposure = 9\n }\n}\n')
        a.base.insert(0, layer)
    late = author(s, "late", light(s, "key", **{EXP: 3.0}), run=weak)
    a = ask(s, end(s, late), "/lights/key exposure")
    assert told(a) == [("key", "created")] and [(x.path, x.value) for x in a.loses] == [("/stage/late", "9")]


def test_through_subnets_and_locked_assets(worlds):
    s = worlds

    def inside(node):
        s.display(s.node(node, "light", "inner_light", node.indirectInputs()[0], primpath="/lights/key",
                         **{EXP: 7.0}))
    asset = s.asset("/stage", "rig", "studio::rig", inside, light(s, "key", **{EXP: 3.0}), delayed=True)
    a = ask(s, end(s, asset), "/lights/key exposure")
    assert told(a) == [("key", "created"), ("inner_light", "changed")]
    assert a.steps[1].locked and a.steps[1].path == "/stage/rig/inner_light"


def test_merge_with_one_light_each(worlds):
    s = worlds
    both = s.node("/stage", "merge", "join", light(s, "key", **{EXP: 3.0}),
                  light(s, "fill", path="/lights/fill", **{EXP: 1.0}))
    a = ask(s, end(s, both), "/lights/fill exposure")
    assert told(a) == [("fill", "created")]
    a = ask(s, s.hou.node("/stage"), "exposure")
    assert a.state == facts.UNKNOWN and "Which one?" in a.notes[0]


def test_merge_where_both_sides_set_it(worlds):
    s = worlds
    both = s.node("/stage", "merge", "join", light(s, "a", **{EXP: 3.0}), light(s, "b", **{EXP: 1.0}))
    a = ask(s, end(s, both), "/lights/key exposure")
    first = s.world.merge_first_strongest
    assert told(a) == [("a" if first else "b", "created")]
    assert [x.path for x in a.loses] == ["/stage/" + ("b" if first else "a")]


def test_merge_where_both_sides_set_the_same_number(worlds):
    s = worlds
    both = s.node("/stage", "merge", "join", light(s, "a", **{EXP: 3.0}), light(s, "b", **{EXP: 3.0}))
    a = ask(s, end(s, both), "/lights/key exposure")
    assert a.state == facts.UNKNOWN and told(a) == []


def test_switch(worlds):
    s = worlds
    pick = s.node("/stage", "switch", "pick", light(s, "a", **{EXP: 3.0}), light(s, "b", **{EXP: 3.0}), input=1)
    assert told(ask(s, end(s, pick), "/lights/key exposure")) == [("b", "created")]


def test_an_opinion_from_a_file(worlds, tmp_path):
    pytest.importorskip("pxr", exc_type=ImportError)
    from pxr import Sdf
    s = worlds
    path = tmp_path / "shot.usda"
    path.write_text('#usda 1.0\nover "lights"\n{\n over "key"\n {\n  float inputs:exposure = 8\n }\n}\n')
    s.disk_usd["/lib/shot.usda"] = Sdf.Layer.FindOrOpen(str(path))
    top = s.node("/stage", "sublayer", "shot", light(s, "key", **{EXP: 3.0}), filepath1="/lib/shot.usda")
    a = ask(s, end(s, top), "/lights/key exposure")
    assert told(a) == [("key", "created"), ("shot", "changed")] and str(path) in a.steps[1].proof


def test_a_reference_brings_the_opinion(worlds, tmp_path):
    s = worlds
    path = tmp_path / "chair.usda"
    path.write_text('#usda 1.0\n(\n defaultPrim = "chair"\n)\ndef Xform "chair"\n{\n  float size = 2\n}\n')

    def run(a, _c):
        a.define("/set/chair", "Xform").GetReferences().AddReference(str(path))
    a = ask(s, end(s, author(s, "ref", light(s, "key"), run=run)), "/set/chair.size")
    assert told(a) == [("ref", "created")] and str(path) in a.steps[0].proof


def test_a_variant_is_picked(worlds):
    s = worlds

    def make(a, _c):
        from pxr import Sdf
        prim = a.define("/chair", "Xform")
        looks = prim.GetVariantSets().AddVariantSet("look")
        for name, value in (("red", 1.0), ("blue", 2.0)):
            looks.AddVariant(name)
            looks.SetVariantSelection(name)
            with looks.GetVariantEditContext():
                prim.CreateAttribute("size", Sdf.ValueTypeNames.Float).Set(value)
        looks.SetVariantSelection("red")

    def pick(a, _c):
        a.touch(a.stage.GetPrimAtPath("/chair")).GetVariantSets().GetVariantSet("look").SetVariantSelection("blue")
    a = ask(s, end(s, author(s, "pick", author(s, "make", run=make), run=pick)), "/chair.size")
    assert told(a) == [("make", "created"), ("pick", "changed")]
    assert "look variant blue" in a.steps[1].proof


def test_a_blocked_value(worlds):
    s = worlds

    def block(a, _c):
        a.touch(a.stage.OverridePrim("/lights/key")).GetAttribute("inputs:exposure").Block()
    a = ask(s, end(s, author(s, "block", light(s, "key", **{EXP: 3.0}), run=block)), "/lights/key exposure")
    assert told(a) == [("key", "created"), ("block", "changed")] and "blocks" in a.steps[1].proof


def test_material_transform_and_visibility(worlds):
    s = worlds
    g = s.geo()
    s.display(s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0)))
    at = s.node("/stage", "sopimport", "imp", soppath="/obj/geo1/tint", primpath="/imp")
    lib = s.node("/stage", "materiallibrary", "mats", at)
    for name in ("red", "blue"):
        s.node(lib, "mtlxstandard_surface", name, base_color=(1, 0, 0) if name == "red" else (0, 0, 1))
    one = s.node("/stage", "assignmaterial", "first", lib, primpattern1="/imp/mesh_0", matspecpath1="/materials/red")
    two = s.node("/stage", "assignmaterial", "second", one, primpattern1="/imp", matspecpath1="/materials/blue")
    move = s.node("/stage", "edit", "move", two, primpattern="/imp", t=(0, 5, 0))

    def hide(a, _c):
        from pxr import UsdGeom
        UsdGeom.Imageable(a.touch(a.stage.OverridePrim("/imp"))).MakeInvisible()
    node = end(s, author(s, "hide", move, run=hide))
    a = ask(s, node, "/imp/mesh_0 material")
    assert told(a) == [("first", "created")] and a.steps[0].value == "/materials/red"
    assert a.steps[0].setting == "/stage/first/matspecpath1"
    assert told(ask(s, node, "/imp material")) == [("second", "created")]
    a = ask(s, node, "/imp/mesh_0 transform")
    assert told(a) == [("imp", "created"), ("move", "changed")] and a.steps[1].value == "at 0, 5, 0"
    a = ask(s, node, "/imp/mesh_0 visibility")
    assert told(a) == [("imp", "created"), ("hide", "changed")] and a.steps[1].value == "hidden by /imp"
    a = ask(s, node, "/materials/red base color")
    assert told(a) == [("red", "created")] and a.steps[0].setting == "/stage/mats/red/base_color"
    # from Solaris into the geometry
    a = ask(s, node, "/imp/mesh_0 Cd")
    assert told(a) == [("tint", "created")] and a.steps[0].via == facts.IMPORT
    assert a.steps[0].setting == "/obj/geo1/tint/color" and a.state == facts.PROVEN
    assert told(ask(s, node, "/imp/mesh_0 points"))[0] == ("box1", "created")


def test_nothing_sets_it_and_no_such_thing(worlds):
    s = worlds
    node = end(s, light(s, "key", **{EXP_ON: "none"}))
    a = ask(s, node, "/lights/key exposure")
    assert a.state == facts.NOT_FOUND and "No node sets" in a.notes[-1]
    a = ask(s, node, "/lights/nope exposure")
    assert a.state == facts.NOT_FOUND and not a.steps


def test_a_prim_that_was_pruned(worlds):
    s = worlds

    def prune(a, _c):
        a.stage.OverridePrim("/lights/key").SetActive(False)
    a = ask(s, end(s, author(s, "cut", light(s, "key"), run=prune)), "/lights/key exposure")
    assert a.state == facts.NOT_FOUND and "gone after /stage/cut" in " ".join(a.notes)


def test_it_asks_before_it_cooks(worlds):
    s = worlds
    node = end(s, light(s, "key", **{EXP: 3.0}))
    s.set(s.hou.node("/stage/key"), **{EXP: 4.0})
    a = ask(s, node, "/lights/key exposure")
    assert a.state == facts.NEEDS_COOK and "/stage/key" in a.would_cook


def test_code_that_may_have_written_it_again_is_mentioned(worlds):
    s = worlds
    at = light(s, "key", **{EXP: 3.0})

    def quiet(a, _c):
        a.touch(a.stage.GetPrimAtPath("/lights/key"))
    a = ask(s, end(s, author(s, "code", at, run=quiet)), "/lights/key exposure")
    # It touches the light and nothing in its code names the exposure or could write it unnamed.
    assert told(a) == [("key", "created")]
    listed = s.world.script_lists_prims
    assert (a.state == facts.PROVEN) == (not listed) and ("/stage/code also edits" in " ".join(a.notes)) == listed

    def again(b, _c):
        b.touch(b.stage.GetPrimAtPath("/lights/key")).GetAttribute("inputs:exposure").Set(3.0)
    a = ask(s, end(s, author(s, "again", at, run=again), name="END2"), "/lights/key exposure")
    # Only where nodes share a layer can the second writing leave no mark.
    assert ("/stage/again" in " ".join(a.notes)) == s.world.active_layer_accumulates
    assert a.state == facts.PROVEN or s.world.active_layer_accumulates and setter(a) == "key"


def test_a_weaker_opinion_with_the_same_number_is_not_the_one_to_change(worlds):
    s = worlds

    def weak(a, _c):
        from pxr import Sdf
        layer = Sdf.Layer.CreateAnonymous("weak.usda")
        layer.ImportFromString('#usda 1.0\nover "lights"\n{\n over "key"\n {\n'
                               '  float inputs:exposure = 3\n }\n}\n')
        a.base.insert(0, layer)
    late = author(s, "late", light(s, "key", **{EXP: 3.0}), run=weak)
    a = ask(s, end(s, late), "/lights/key exposure")
    assert setter(a) != "late" and a.state == facts.PROVEN
