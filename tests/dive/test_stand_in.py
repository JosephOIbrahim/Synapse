"""The pretend Houdini is only worth something if it is strict and really computes."""
import numpy as np
import pytest

from stand_in import WORLDS, ReadOnlyViolation, World


def chain(scene):
    """box -> color (red) -> wrangle (doubles Cd) -> OUT, cooked as an artist would leave it."""
    g = scene.geo()
    box = scene.node(g, "box", "box1", size=(2, 2, 2))
    color = scene.node(g, "color", "color1", box, colorr=0.5, colorg=0.0, colorb=0.0)
    wrangle = scene.wrangle(g, "boost", color, snippet="@Cd *= 2;",
                            run=lambda geo, c: geo.set("point", "Cd", geo.get("point", "Cd") * 2))
    out = scene.node(g, "null", "OUT", wrangle)
    scene.display(out)
    scene.cook_all()
    return box, color, wrangle, out


def ids(node, name="Cd"):
    return node.geometry().findPointAttrib(name).dataId()


def test_it_computes_and_says_who_passed_the_data_on(worlds):
    box, color, wrangle, out = chain(worlds)
    with worlds.read_only():
        assert box.geometry().intrinsicValue("pointcount") == 8
        assert box.geometry().findPointAttrib("Cd") is None
        assert color.geometry().pointFloatAttribValues("Cd")[:3] == (0.5, 0.0, 0.0)
        assert out.geometry().pointFloatAttribValues("Cd")[:3] == (1.0, 0.0, 0.0)
        values = np.frombuffer(out.geometry().pointFloatAttribValuesAsString("Cd"), np.float32)
        assert values.shape == (24,)
        if worlds.world.data_ids == "shared" and not worlds.world.upstream_recooks:
            assert ids(out) == ids(wrangle) != ids(color)
            assert ids(box, "P") == ids(out, "P")
        if worlds.world.data_ids == "fresh":
            assert ids(out) != ids(wrangle)


def test_stale_ids_lie(make_scene):
    scene = make_scene(World(data_ids="stale"))
    _, color, wrangle, _ = chain(scene)
    assert ids(color) == ids(wrangle)
    assert color.geometry().pointFloatAttribValues("Cd") != \
        wrangle.geometry().pointFloatAttribValues("Cd")


@pytest.mark.parametrize("kind", ["box", "grid", "null", "color", "attribwrangle", "attribcreate",
                                  "attribpromote", "attribdelete", "attribute", "normal", "merge",
                                  "switch", "object_merge", "blast", "sort", "scatter",
                                  "copytopoints", "xform", "groupcreate", "subnet", "output",
                                  "block_begin", "block_end", "compile_begin", "compile_end",
                                  "dopimport", "filecache", "file"])
def test_every_sop_in_the_brief_is_a_real_type(scene, kind):
    node = scene.node(scene.geo(), kind)
    assert node.type().name().split("::")[0] == kind
    assert node.type().category().name() == "Sop"


@pytest.mark.parametrize("kind", ["sublayer", "light", "camera", "edit", "sopimport", "merge",
                                  "switch", "assignmaterial", "materiallibrary", "null",
                                  "karmarendersettings", "subnet", "domelight"])
def test_every_lop_in_the_brief_is_a_real_type(scene, kind):
    assert scene.node("/stage", kind).type().category().name() == "Lop"


def test_merge_sort_blast_scatter_and_copy_change_the_count_or_order(scene):
    g = scene.geo()
    grid = scene.node(g, "grid", "grid1", rows=3, cols=3)
    box = scene.node(g, "box", "box1")
    colored = scene.node(g, "color", "c", box)
    merged = scene.node(g, "merge", "m", grid, colored)
    assert merged.geometry().intrinsicValue("pointcount") == 17
    assert merged.geometry().pointFloatAttribValues("Cd")[:3] == (0.0, 0.0, 0.0)
    assert scene.node(g, "blast", "b", grid, group="0-3", grouptype="points") \
        .geometry().intrinsicValue("pointcount") == 5
    by_x = scene.node(g, "sort", "s", grid, ptsort="byx").geometry().points()
    assert [p.position()[0] for p in by_x] == sorted(p.position()[0] for p in by_x)
    scatter = scene.node(g, "scatter", "sc", grid, npts=7)
    assert scatter.geometry().intrinsicValue("pointcount") == 7
    copies = scene.node(g, "copytopoints", "cp", box, scatter)
    assert copies.geometry().intrinsicValue("pointcount") == 56


def test_every_sop_cooks_with_its_defaults(scene):
    g = scene.geo()
    box = scene.node(g, "box")
    scene.add_file("/disk/a.bgeo.sc", box.geometry()._geo)
    for kind in ("null", "color", "attribwrangle", "attribcreate", "attribpromote", "attribdelete",
                 "attribute", "normal", "merge", "switch", "blast", "sort", "scatter", "xform",
                 "groupcreate", "subnet", "output", "block_begin", "block_end", "compile_begin",
                 "compile_end", "filecache"):
        node = scene.node(g, kind, None, box)
        if kind == "attribpromote":
            scene.set(node, inname="P", outclass="detail")
        assert node.geometry() is not None, (kind, node.errors())
    for kind, parms in (("object_merge", {"objpath1": box.path()}), ("dopimport", {}),
                        ("file", {"file": "/disk/a.bgeo.sc"})):
        assert scene.node(g, kind, **parms).geometry().points(), kind


def test_unknown_names_raise(scene):
    g = scene.geo()
    box = scene.node(g, "box")
    with pytest.raises(AttributeError, match="not in the Houdini 22.0.508 symbol table"):
        box.cookTime()
    with pytest.raises(AttributeError, match="not in the Houdini"):
        box.parm("sizex").references()
    with pytest.raises(AttributeError, match="does not provide it yet"):
        box.cookPathNodes()
    with pytest.raises(AttributeError):
        scene.hou.cookAll
    with pytest.raises(scene.hou.OperationFailed, match="no Sop node type"):
        scene.node(g, "attribrename")
    with pytest.raises(scene.hou.OperationFailed, match="no parameter"):
        scene.set(box, radius=1.0)
    assert box.parm("radius") is None
    assert isinstance(box, scene.hou.SopNode) and isinstance(box, scene.hou.OpNode)


def test_read_only_catches_a_change_even_when_it_is_swallowed(scene):
    _, color, _, _ = chain(scene)
    before = scene.fingerprint()
    with scene.read_only():
        color.geometry(), color.parm("colorr").eval(), color.references()
    assert scene.fingerprint() == before
    with pytest.raises(ReadOnlyViolation, match="colorr"):
        with scene.read_only():
            try:
                color.parm("colorr").set(1.0)
            except Exception:
                pass
    for change in (lambda: color.setSelected(True), lambda: color.setPosition((1, 1)),
                   lambda: color.bypass(True), lambda: color.cook(force=True),
                   lambda: scene.hou.setFrame(5)):
        with pytest.raises(ReadOnlyViolation):
            with scene.read_only(check=False):
                change()


def test_a_cook_nobody_asked_for_is_caught(scene):
    box, color, _, out = chain(scene)
    scene.set(box, sizex=3.0)
    assert out.needsToCook()
    with pytest.raises(ReadOnlyViolation, match="without a yes"):
        with scene.read_only():
            out.geometry()
    scene.set(box, sizex=4.0)
    with scene.read_only(cook=True):
        out.geometry()


def test_cooks_are_counted_and_an_upstream_look_may_recook(worlds):
    _, color, _, _ = chain(worlds)
    before = color.cookCount()
    color.geometry()
    assert color.cookCount() == before + int(worlds.world.upstream_recooks)


def test_time_dependence(worlds):
    g = worlds.geo()
    box = worlds.node(g, "box")
    moved = worlds.node(g, "xform", "move", box)
    moved.parm("tx").setExpression("$F * 2")
    out = worlds.node(g, "null", "OUT", moved)
    worlds.cook_all()
    assert out.isTimeDependent() and not box.isTimeDependent()
    assert out.needsToCook() is worlds.world.time_dependent_needs_cook
    worlds.set_frame(5)
    assert moved.geometry().points()[0].position()[0] == pytest.approx(9.5)


def locked_tinter(scene, box, g):
    def build(asset):
        inner = asset.createNode("color", "inner")
        inner.setInput(0, asset.indirectInputs()[0])
        inner.parm("colorr").setExpression('ch("../tint")')
        asset.createNode("output", "output0").setInput(0, inner)
    return scene.asset(g, "tinter", "studio::tinter::1.0", build, box, delayed=True,
                       spare={"tint": 0.25})


def test_a_locked_asset_loads_late_and_cannot_be_edited(worlds):
    g = worlds.geo()
    box = worlds.node(g, "box")
    asset = locked_tinter(worlds, box, g)
    worlds.cook_all()
    before = worlds.fingerprint()
    with worlds.read_only():
        assert asset.isLockedHDA() and asset.isDelayedDefinition() and not asset.children()
        assert asset.matchesCurrentDefinition()
        with worlds.hou.undos.disabler():
            asset.syncDelayedDefinition()
        inner = asset.node("inner")
        assert inner.isInsideLockedHDA()
        assert inner.parm("colorr").eval() == 0.25
        assert inner.parm("colorr").getReferencedParm() == asset.parm("tint")
        assert asset.parm("tint").parmsReferencingThis() == (inner.parm("colorr"),)
        wire = inner.inputConnections()[0]
        assert wire.subnetIndirectInput().number() == 0
        outer = worlds.world.indirect_input_node == "outer"
        assert wire.inputNode() == (box if outer else None)
        assert inner.inputs() == ((box,) if outer else (None,))
    assert worlds.fingerprint() == before and worlds.syncs == [asset.path()]
    with pytest.raises(worlds.hou.PermissionError):
        inner.parm("colorg").set(0.0)


def test_loading_a_locked_asset_with_undo_on_is_caught(scene):
    g = scene.geo()
    asset = locked_tinter(scene, scene.node(g, "box"), g)
    with scene.read_only(check=False):
        asset.syncDelayedDefinition()
    assert asset.userData("x") is None and scene.hou.undos.undoLabels()[0].startswith("sync")


def test_wires_name_the_source_output_first(scene):
    g = scene.geo()
    a, b = scene.node(g, "box", "a"), scene.node(g, "box", "b")
    merge = scene.node(g, "merge", "m", a, b)
    wire = merge.inputConnections()[1]
    assert (wire.inputNode(), wire.outputNode()) == (b, merge)
    assert (wire.inputIndex(), wire.outputIndex()) == (1, 0)
    assert (wire.inputName(), wire.outputName()) == ("output1", "input2")
    assert a.outputs() == (merge,) and merge.inputs() == (a, b)


def test_a_dot_is_seen_through(scene):
    g = scene.geo()
    box = scene.node(g, "box")
    after = scene.node(g, "null", "after")
    with scene.building():
        dot = g.createNetworkDot()
        dot.setInput(box)
        after.setInput(0, dot)
    wire = after.inputConnections()[0]
    assert wire.inputItem() is dot and wire.inputNode() is box
    assert after.inputs() == (box,) and box.outputs() == (after,)
    assert box.outputConnections()[0].outputItem() is dot
    assert after.geometry().intrinsicValue("pointcount") == 8
    scene.set(box, sizex=3.0)
    assert after.needsToCook()


def test_locks_takes_and_definitions(scene):
    g = scene.geo()
    assert g.isDisplayFlagSet() and scene.hou.takes.currentTake().name() == "Main"
    box = scene.node(g, "box")
    end = scene.node(g, "null", "end", box)
    with scene.building():
        end.setHardLocked(True)
    scene.set(box, sizex=9.0)
    assert end.geometry().points()[0].position()[0] == -0.5
    take = scene.add_take("night", parms=[box.parmTuple("size")])
    assert take.hasParmTuple(box.parm("sizey").tuple()) and take.parent().name() == "Main"
    asset = scene.asset(g, "tool", "studio::tool::1.0", lambda node: None, box)
    assert asset.type().definition().libraryFilePath().endswith(".hda")
    assert box.type().definition() is None


def test_a_failed_cook_reaches_everything_below(make_scene):
    for world in (World(), World(error_geometry="raise")):
        scene = make_scene(world)
        g = scene.geo()
        bad = scene.node(g, "object_merge", "bad", objpath1="/obj/nothing")
        scene.set_error(bad, "invalid source")      # a missing path alone is no error (measured, 22.0.508)
        out = scene.node(g, "null", "OUT", bad)
        if world.error_geometry == "raise":
            with pytest.raises(scene.hou.OperationFailed):
                out.geometry()
        else:
            assert out.geometry() is None
        assert "invalid source" in bad.errors()[0]
        with pytest.raises(scene.hou.OperationFailed):
            out.cook()


def lights(scene):
    key = scene.node("/stage", "light", "key", xn__inputsexposure_vya=3.0)
    edit = scene.node("/stage", "camera", "cam", key, focalLength=35.0)
    top = scene.node("/stage", "karmarendersettings", "render", edit)
    scene.display(top)
    scene.cook_all()
    return key, edit, top


def test_real_usd_and_the_rewinding_stage(worlds):
    key, cam, top = lights(worlds)
    with worlds.read_only():
        held = top.stage()
        assert held.GetPrimAtPath("/lights/key").GetAttribute("inputs:exposure").Get() == 3.0
        assert held.GetPrimAtPath("/cameras/cam").GetAttribute("focalLength").Get() \
            == pytest.approx(0.35)
        assert [str(p) for p in cam.lastModifiedPrims()] == ["/cameras", "/cameras/cam"]
        key.stage()
        # one layer for the whole row of nodes: whoever is asked last fills it, for every stage in hand
        assert bool(held.GetPrimAtPath("/cameras/cam")) is not (worlds.world.stage_rewinds
                                                                or worlds.world.active_layer_accumulates)
        own = cam.activeLayer()
        assert bool(own.GetPrimAtPath("/lights/key")) is worlds.world.active_layer_accumulates


def test_merge_order_sublayer_edit_material_and_sop_import(worlds):
    pytest.importorskip("pxr", exc_type=ImportError)
    s = worlds
    _, color, _, out = chain(s)
    imp = s.node("/stage", "sopimport", "imp", soppath=out.path())
    library = s.node("/stage", "materiallibrary", "mats", imp)
    s.node(library, "mtlxstandard_surface", "red", base_color=(1, 0, 0))
    assign = s.node("/stage", "assignmaterial", "assign", library,
                    primpattern1="/imp/mesh_0", matspecpath1="/materials/red")
    a = s.node("/stage", "light", "a", xn__inputsexposure_vya=1.0, primpath="/lights/key")
    b = s.node("/stage", "light", "b", xn__inputsexposure_vya=2.0, primpath="/lights/key")
    merge = s.node("/stage", "merge", "both", a, b, assign)
    s.add_usd("/lib/over.usda",
              'over "lights"\n{\n over "key"\n {\n  float inputs:exposure = 9\n }\n}\n')
    top = s.node("/stage", "sublayer", "over", merge, filepath1="/lib/over.usda")
    s.display(top)
    s.cook_all()
    with s.read_only():
        composed = merge.stage().GetPrimAtPath("/lights/key").GetAttribute("inputs:exposure").Get()
        assert composed == (1.0 if s.world.merge_first_strongest else 2.0)
        stage = top.stage()
        assert stage.GetPrimAtPath("/lights/key").GetAttribute("inputs:exposure").Get() == 9.0
        mesh = stage.GetPrimAtPath("/imp/mesh_0")
        assert len(mesh.GetAttribute("points").Get()) == 8
        assert mesh.GetRelationship("material:binding").GetTargets()[0] == "/materials/red"
        shader = stage.GetPrimAtPath("/materials/red/red")
        assert shader.GetAttribute("inputs:base_color")
        assert not shader.GetAttribute("inputs:metalness")     # left at default: not written
    assert library.needsToCook() is worlds.world.library_always_dirty


def test_the_hou_module_is_the_scene(scene):
    import hou
    assert hou is scene.hou
    assert hou.node("/obj/nothing") is None
    assert hou.applicationVersionString() == "22.0.508"


def test_every_world_is_named_once():
    assert len({w.name for w in WORLDS}) == len(WORLDS) == 24
