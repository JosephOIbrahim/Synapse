"""Reasons on the stage, on real USD layers."""
import pytest

pytest.importorskip("pxr")
from stand_in.lops import LopNode  # noqa: E402
from synapse.dive import facts  # noqa: E402
from test_why_network import refuse  # noqa: E402
from why_help import ask_why, cleared, said_as, state  # noqa: E402

EXPOSURE = "xn__inputsexposure_vya"


def light(scene, name, above=None, exposure=0.0, path="/lights/key", **more):
    return scene.node("/stage", "light", name, above, primpath=path, **{EXPOSURE: exposure}, **more)


def shown(scene, last):
    out = scene.display(scene.node("/stage", "null", "OUT", last))
    scene.cook_all()
    return out


def edit(scene, name, above, run):
    node = scene.node("/stage", "attribwrangle", name, above)
    scene.set_python(node, run)
    return node


def test_a_later_light_sets_another_value(worlds):
    key = light(worlds, "key", exposure=3.0)
    shown(worlds, light(worlds, "fix", key, exposure=1.0))
    a = cleared(ask_why(worlds, key.parm(EXPOSURE)), "opinion")
    c = a.found[0]
    assert c.path == f"/stage/fix/{EXPOSURE}" and " to 3" in c.says and "but 1 is" in c.says
    assert a.way == (f"/stage/key/{EXPOSURE}", "/stage/key", "/stage/fix")


def test_a_later_light_sets_the_same_value(worlds):
    key = light(worlds, "key", exposure=3.0)
    shown(worlds, light(worlds, "fix", key, exposure=3.0))
    a = cleared(ask_why(worlds, key.parm(EXPOSURE)))
    assert any("same 3" in c.says for c in a.checks if c.name == "opinion")


def test_a_later_light_that_leaves_the_value_alone(worlds):
    key = light(worlds, "key", exposure=3.0)
    shown(worlds, light(worlds, "fix", key, exposure=1.0, xn__inputsexposure_control_wcb="none"))
    cleared(ask_why(worlds, key.parm(EXPOSURE)))


def test_a_value_that_is_not_written(scene):
    key = light(scene, "key", exposure=3.0, xn__inputsexposure_control_wcb="none")
    shown(scene, key)
    a = cleared(ask_why(scene, key.parm(EXPOSURE)), "disabled")
    assert a.found[0].path == "/stage/key/xn__inputsexposure_control_wcb"


def test_a_later_edit_worked_out_from_it_is_not_blamed(worlds):
    key = light(worlds, "key", exposure=3.0)

    def double(author, c):
        a = author.stage.GetPrimAtPath("/lights/key").GetAttribute("inputs:exposure")
        a.Set(a.Get() * 2)
    shown(worlds, edit(worlds, "mix", key, double))
    a = cleared(ask_why(worlds, key.parm(EXPOSURE)))
    assert state(a, "opinion") == facts.NOT_CHECKED


def test_another_branch_wins_in_a_merge(worlds):
    a_, b = light(worlds, "a", exposure=3.0), light(worlds, "b", exposure=1.0)
    shown(worlds, worlds.node("/stage", "merge", "both", a_, b))
    first = worlds.world.merge_first_strongest
    loser, winner = (b, a_) if first else (a_, b)
    a = cleared(ask_why(worlds, loser.parm(EXPOSURE)), "opinion")
    assert winner.path() in a.found[0].says
    cleared(ask_why(worlds, winner.parm(EXPOSURE)))


def test_a_file_brings_a_stronger_value(scene):
    key = light(scene, "key", exposure=3.0)
    scene.add_usd("/lib/shot.usda", 'over "lights"\n{\n    over "key"\n    {\n        float inputs:exposure = 0.5\n'
                                    '    }\n}\n')
    shown(scene, scene.node("/stage", "sublayer", "shot", key, filepath1="/lib/shot.usda"))
    a = cleared(ask_why(scene, key.parm(EXPOSURE)))
    # the pretend file has no place on disk, so where it came from can't be shown
    assert state(a, "opinion") == facts.NOT_CHECKED and "0.5 is what counts" in \
        next(c.says for c in a.checks if c.name == "opinion")


def test_a_whole_node_is_judged_by_everything_it_writes(scene):
    key = light(scene, "key", exposure=3.0)
    shown(scene, light(scene, "fix", key, exposure=1.0, xn__inputsintensity_control_jeb="none"))
    a = cleared(ask_why(scene, key))                # the light itself still comes from "key"
    assert any("not the whole reason" in c.says for c in a.checks if c.name == "opinion")


def hide(path, how):
    from pxr import UsdGeom

    def run(author, c):
        prim = author.stage.GetPrimAtPath(path)
        prim.SetActive(False) if how == "off" else UsdGeom.Imageable(prim).MakeInvisible()
    return run


@pytest.mark.parametrize("path", ["/lights", "/lights/key"])
@pytest.mark.parametrize("how, word", [("off", "inactive"), ("hide", "invisible")])
def test_a_light_turned_off_later(worlds, path, how, word):
    key = light(worlds, "key", exposure=3.0)
    shown(worlds, edit(worlds, "drop", key, hide(path, how)))
    a = cleared(ask_why(worlds, key.parm(EXPOSURE)), "prim")
    assert word in a.found[0].says and a.found[0].path == "/stage/drop"


def test_another_light_turned_off(scene):
    key = light(scene, "key", exposure=3.0)
    rim = light(scene, "rim", key, path="/lights/rim")
    shown(scene, edit(scene, "drop", rim, hide("/lights/rim", "off")))
    cleared(ask_why(scene, key.parm(EXPOSURE)))


def test_a_light_that_goes_missing_but_has_a_namesake(scene):
    key = light(scene, "key", exposure=3.0)

    def move(author, c):
        author.stage.DefinePrim("/set/lights/key", "SphereLight")
        author.stage.GetPrimAtPath("/lights").SetActive(False)
    shown(scene, edit(scene, "graft", key, move))
    assert state(cleared(ask_why(scene, key.parm(EXPOSURE))), "prim") == facts.NOT_CHECKED


def test_temperature_needs_its_toggle(worlds):
    warm = {"xn__inputscolorTemperature_wcb": 3000.0}
    key = light(worlds, "key", **warm)
    name = next(p.name() for p in key.parms() if p.name().startswith("xn__inputscolorTemperature_")
                and "control" not in p.name())
    toggle = next(p.name() for p in key.parms() if p.name().startswith("xn__inputsenableColorTemperature_")
                  and "control" not in p.name())
    worlds.set(key, **{toggle: 0})
    shown(worlds, key)
    a = cleared(ask_why(worlds, key.parm(name)), "toggle")
    assert "Enable Color Temperature" in a.found[0].fix
    worlds.set(key, **{toggle: 1})
    worlds.cook_all()
    cleared(ask_why(worlds, key.parm(name)))


def test_a_light_with_no_intensity(scene):
    key = light(scene, "key", exposure=3.0, xn__inputsintensity_i0a=0.0)
    shown(scene, key)
    cleared(ask_why(scene, key.parm(EXPOSURE)), "toggle")
    cleared(ask_why(scene, key.parm("xn__inputsintensity_i0a")))


def link(*targets, root=False):
    from pxr import UsdLux

    def run(author, c):
        api = UsdLux.LightAPI(author.stage.GetPrimAtPath("/lights/key")).GetLightLinkCollectionAPI()
        api.CreateIncludeRootAttr(root)
        api.CreateIncludesRel().SetTargets(list(targets))
    return run


def test_a_light_linked_to_nothing(worlds, confirm):
    key = light(worlds, "key", exposure=3.0)
    ways = edit(worlds, "link", key, link("/gone"))
    shown(worlds, ways)
    assert "hasn't seen that rule hold" in said_as(cleared(ask_why(worlds, key.parm(EXPOSURE))), "light", facts.NOT_CHECKED)
    confirm("W14")
    cleared(ask_why(worlds, key.parm(EXPOSURE)), "light")
    worlds.set_python(ways, link("/lights"))
    worlds.cook_all()
    a = cleared(ask_why(worlds, key.parm(EXPOSURE)))
    assert any("only lights /lights" in c.says for c in a.checks if c.name == "light")
    worlds.set_python(ways, link(root=True))
    worlds.cook_all()
    cleared(ask_why(worlds, key.parm(EXPOSURE)))


def test_a_pattern_that_matches_no_primitive(worlds):
    key = light(worlds, "key", exposure=3.0)
    move = worlds.node("/stage", "edit", "move", key, primpattern="/lights/kye", tx=2.0)
    shown(worlds, move)
    a = cleared(ask_why(worlds, move), "pattern")
    assert "/lights/kye" in a.found[0].says
    for good in ("/lights/key", "/lights/*", "/lights/k?y"):
        worlds.set(move, primpattern=good)
        worlds.cook_all()
        cleared(ask_why(worlds, move))
    worlds.set(move, primpattern="%type:SphereLight")
    worlds.cook_all()
    assert state(cleared(ask_why(worlds, move)), "pattern") == facts.NOT_CHECKED


def test_a_stage_that_is_not_ready(scene, monkeypatch):
    key = light(scene, "key", exposure=3.0)
    shown(scene, light(scene, "fix", key, exposure=1.0))
    scene.set(key, **{EXPOSURE: 4.0})
    a = cleared(ask_why(scene, key.parm(EXPOSURE)))
    assert state(a, "opinion") == facts.NOT_CHECKED and a.state == facts.NEEDS_COOK
    scene.cook_all()
    refuse(monkeypatch, LopNode, "stage")
    cleared(ask_why(scene, key.parm(EXPOSURE)))


def shaded(scene, bind=True, visible=True):
    g = scene.geo()
    scene.display(scene.node(g, "box", "OUT"))
    imp = scene.node("/stage", "sopimport", "imp", soppath="/obj/geo1/OUT", primpath="/imp")
    lib = scene.node("/stage", "materiallibrary", "mats", imp)
    red = scene.node(lib, "mtlxstandard_surface", "red", base_color=(1, 0, 0))
    use = scene.node("/stage", "assignmaterial", "use", lib, primpattern1="/imp/mesh_0" if bind else "/nope",
                     matspecpath1="/materials/red")
    last = use if visible else edit(scene, "drop", use, hide("/imp", "hide"))
    shown(scene, last)
    return red, use


def test_a_material_nobody_uses(worlds):
    red, use = shaded(worlds, bind=False)
    a = cleared(ask_why(worlds, red), "material")
    assert "/materials/red" in a.found[0].says
    cleared(ask_why(worlds, use), "pattern")


def test_a_material_in_use(worlds):
    red, _use = shaded(worlds)
    a = cleared(ask_why(worlds, red))
    assert state(a, "material") == facts.RULED_OUT


def test_a_material_only_on_a_hidden_object(scene):
    red, _use = shaded(scene, visible=False)
    cleared(ask_why(scene, red), "material")


def test_a_library_on_the_way_does_not_hide_who_set_it(scene):
    key = light(scene, "key", exposure=3.0)
    lib = scene.node("/stage", "materiallibrary", "mats", light(scene, "fix", key, exposure=1.0))
    scene.node(lib, "mtlxstandard_surface", "red", base_color=(1, 0, 0))
    shown(scene, lib)
    a = ask_why(scene, key.parm(EXPOSURE))
    assert state(a, "opinion") in (facts.FOUND, facts.NOT_CHECKED)


# -- a later light that is animated ---------------------------------------------------------------------


@pytest.mark.parametrize("expression, proven", [("$F * 0.25", True), ('ch("../key/xn__inputsexposure_vya") * 0.5', False)])
def test_an_animated_value_that_wins(worlds, expression, proven):
    s, exposure = worlds, EXPOSURE
    s.set_frame(12)
    key = s.node("/stage", "light", "key", primpath="/lights/key", **{exposure: 6.0})
    pulse = s.node("/stage", "light", "pulse", key, primpath="/lights/key")
    with s.building():
        pulse.parm(exposure).setExpression(expression)
    s.display(s.node("/stage", "null", "OUT", pulse))
    s.cook_all()
    late = s.world.time_dependent_needs_cook
    a = cleared(ask_why(s, key.parm(exposure)), *(["opinion"] if proven and not late else []))
    if proven and not late:
        assert "3 is what counts, set later at /stage/pulse by an expression, on frame 12" in a.found[0].says
