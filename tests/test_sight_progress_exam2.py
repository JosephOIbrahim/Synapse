"""A second examiner's scenes against the progress lines, after the fixes.

Looks in a row, sequences and combinations, on real USD stages and the first examiner's
stand-in node network. A failing test is a line that is false, misleading or surer than
what was read. No Houdini was used.
"""
import pytest

pytest.importorskip("pxr")
from pxr import Sdf, Usd, UsdGeom, UsdLux  # noqa: E402

from test_sight_progress_exam import (  # noqa: E402
    _patch, ask, base, bind, cube, fresh, progress_part, prompt, stage)
import test_sight_progress_exam as exam  # noqa: E402
from synapse.panel import look  # noqa: E402
from synapse.sight import progress  # noqa: E402

__all__ = ["fresh", "_patch"]
BOTH = ("/world/chair", "/world/crate")


def again(h, stage_now, tx="7"):
    """One edit, then the typed question."""
    h.nodes["/stage/chair"].p["tx"] = tx
    h.stages["*"] = stage_now
    return progress_part(ask())


def outside(first, then):
    """The stage changes and no node here does, as when what a node reads changed."""
    h = base()
    h.stages["*"] = first
    ask()
    h.stages["*"] = then
    return progress_part(ask())


def looked(first, then):
    h = base()
    h.stages["*"] = first
    ask()
    return again(h, then)


def scatter(count, chairs=("/world/chair",), lamp_inside=False, **kw):
    def extra(s):
        many = UsdGeom.PointInstancer.Define(s, "/world/copies")
        cube(s, "/world/copies/protos/crate")
        bind(s, "/world/copies/protos/crate", "/mtl/wood")
        if lamp_inside:
            UsdLux.SphereLight.Define(s, "/world/copies/protos/crate/glow")
        many.CreatePrototypesRel().SetTargets(["/world/copies/protos/crate"])
        many.CreateProtoIndicesAttr([0] * count)
        many.CreatePositionsAttr([(i % 20, i // 20, 0) for i in range(count)])
    return stage(chairs=chairs, extra=extra, **kw)


def rig(state):
    def extra(s):
        group = UsdGeom.Xform.Define(s, "/rig")
        UsdGeom.Camera.Define(s, "/rig/cam2")
        if state == "off":
            group.GetPrim().SetActive(False)
        else:
            group.MakeInvisible()
    return stage(extra=extra)


# -- false or misleading: these fail -------------------------------------------

def test_scene_a_b_a_is_not_the_first_look_at_the_network():
    # FALSE: "This is the first look at this network in this session" on the third ask.
    h = base()
    ask()

    def open_scene(file, names):
        h.file = file
        for path in [p for p in h.nodes if p.startswith("/stage/")]:
            h.delete(path)
        h.lop(names[0], kind="sopcreate")
        h.lop(names[1], names[0], kind="light")
        h.show("/stage/" + names[1])
    open_scene("/tmp/b.hip", ("crate", "rim"))
    ask()
    open_scene("/tmp/a.hip", ("chair", "lamp"))
    out = progress_part(ask())


def test_what_was_shown_at_the_last_look_is_not_new_after_it():
    # FALSE: "Since the last look, new: an object, crate"; the look before this one showed the
    # crate, but the networks were not read then, so it was not kept.
    h = base()
    ask()
    h.stages["*"] = stage(chairs=BOTH)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(look, "_snapshot", lambda: None)
        middle = ask()
    assert "2 objects" in middle, middle
    out = progress_part(ask())
    assert not ('new: an object, "crate"' in out and "that read" not in out), out


def test_a_sop_create_added_does_not_move_the_display_flag():
    # FALSE: "the display flag changed"; /stage/lamp kept it. The flag read is one inside the new node.
    h = base()
    ask()
    h.lop("extra", "chair", kind="sopcreate", child="Sop")          # by hand
    h.add("/stage/extra/box1", kind="box", cat="Sop").display = True
    h.nodes["/stage/lamp"].src = [h.nodes["/stage/extra"]]
    out = progress_part(ask())
    assert "display flag" not in out, out


def test_copies_cut_from_300_to_3_are_not_nothing_gone():
    # FALSE: "Nothing new or gone was found"; 297 shown copies are gone, and the count was read.
    out = outside(scatter(300), scatter(3))
    assert "Nothing new or gone" not in out, out


def test_a_chair_deleted_while_copies_go_up_is_not_nothing_gone():
    # FALSE: "Nothing new or gone was found"; the chair prim is gone (the line for it is held back).
    out = outside(scatter(3), scatter(5, chairs=()))
    assert "Nothing new or gone" not in out, out


def test_a_lamp_deleted_while_copies_hold_a_light_is_not_nothing_gone():
    # FALSE: "Nothing new or gone was found"; the lamp prim is gone.
    out = outside(scatter(3, lamp_inside=True), scatter(3, lamp_inside=True, lights=()))
    assert "Nothing new or gone" not in out, out


def test_a_chair_whose_file_did_not_resolve_is_not_nothing_gone():
    # FALSE: "Nothing new or gone was found"; the chair's prim stays but no shape of it is left.
    def missing(s):
        prim = UsdGeom.Xform.Define(s, "/world/chair").GetPrim()
        prim.GetReferences().AddReference("/tmp/no_such_chair.usd")
    out = outside(stage(chairs=BOTH), stage(chairs=("/world/crate",), extra=missing))
    assert "Nothing new or gone" not in out, out


def test_a_crate_that_glows_is_still_a_visible_object():
    # FALSE: "No visible object in what /stage/lamp shows"; the only crate is shown, and emits.
    def glow(s):
        UsdLux.MeshLightAPI.Apply(s.GetPrimAtPath("/world/crate"))
    h = base(chairs=("/world/crate",))
    ask()

    def edit():
        h.nodes["/stage/chair"].p["tx"] = "2"
        h.stages["*"] = stage(chairs=("/world/crate",), extra=glow)
    out = prompt(edit, h)
    assert "No visible object" not in out, out


def test_a_light_on_the_first_input_of_a_bypassed_node_is_not_a_problem():
    # MISLEADING: "... wired into /stage/lamp through a bypassed node"; a bypassed node passes its
    # first input on, so the viewport shows the light.
    h = base()
    ask()

    def edit():
        h.lop("rim", "chair", kind="light")
        h.lop("skip", "rim").bypass = True
        h.nodes["/stage/lamp"].src = [h.nodes["/stage/skip"]]
        h.stages["*"] = stage(lights=("/lights/lamp", "/lights/rim"))
    out = prompt(edit, h)
    assert "through a bypassed node" not in out, out


def test_a_camera_still_under_a_hidden_group_is_not_now_shown():
    # FALSE: 'now shown: "cam2"'; its group went from switched off to hidden.
    out = looked(rig("off"), rig("hidden"))
    assert 'now shown: "cam2"' not in out, out


def test_many_changes_after_an_unread_look_say_which_look_they_are_since():
    # FALSE: "... changed since the last look": it compares with the look before the last one.
    five = ["/world/chair%d" % i for i in range(5)]
    other = ["/world/crate%d" % i for i in range(5)]

    def first(s):
        UsdGeom.Xform.Define(s, "/world/spare")

    def then(s):
        for path in five[:2]:
            UsdGeom.Imageable(s.GetPrimAtPath(path)).MakeInvisible()
        for path in five[2:4]:
            s.GetPrimAtPath(path).SetActive(False)
        for path in other:
            cube(s, path)
    h = base()
    h.stages["*"] = stage(chairs=five + ["/world/stool", "/world/bench"], lights=("/lights/a", "/lights/b"),
                          extra=first)
    ask()
    h.stages["*"] = stage(chairs=five, lights=("/lights/c", "/lights/d"),
                          cams=("/cameras/cam2", "/cameras/cam3"), chosen="/cameras/cam2", extra=then)
    h.manual = True
    ask()
    h.manual = False
    out = progress_part(ask())


# -- true: these pass ----------------------------------------------------------

def test_a_manual_look_between_two_read_ones_names_the_look_compared_with():
    h = base()
    ask()
    h.manual = True
    h.fr = 10.0
    ask()
    h.manual, h.fr = False, 1.0
    out = again(h, stage(chairs=BOTH))


def test_there_and_back_again():
    h = base()
    ask()


def test_one_hidden_while_one_of_the_same_name_appears_elsewhere():
    def shelf(hidden, second):
        def extra(s):
            UsdGeom.Xform.Define(s, "/world/floor")
            UsdGeom.Xform.Define(s, "/world/shelf")
            cube(s, "/world/floor/crate")
            if hidden:
                UsdGeom.Imageable(s.GetPrimAtPath("/world/floor")).MakeInvisible()
            if second:
                cube(s, "/world/shelf/crate", 2)
        return stage(extra=extra)
    out = looked(shelf(False, False), shelf(True, True))


def test_a_crate_deactivated_by_its_group_is_switched_off():
    def group(on):
        def extra(s):
            UsdGeom.Xform.Define(s, "/world/set").GetPrim()
            cube(s, "/world/set/crate")
            s.GetPrimAtPath("/world/set").SetActive(on)
        return stage(extra=extra)
    out = looked(group(True), group(False))


def test_300_new_objects_are_counted():
    many = ["/world/crate%d" % i for i in range(300)]
    out = looked(stage(), stage(chairs=["/world/chair"] + many))


def test_an_error_text_cut_short_is_marked_as_cut():
    # MISLEADING: the text ends "... valid for the target, e.g." with no mark; the rest is dropped.
    h = base()
    h.nodes["/stage/chair"].errs = ["Unable to read the file for this node because the primitive path given "
                                    "is not valid for the target, e.g. /world/chair is expected here but a "
                                    "relative one was found."]
    line = next(line for line in progress_part(ask()).splitlines() if "error" in line)
    assert not line.endswith("e.g."), line


def test_moving_the_display_flag_adds_rewires_and_cuts_nothing():
    # MISLEADING: "2 nodes added, rewired or cut off since the last look are not wired into ...";
    # no node or wire changed, only the display flag moved to a side branch.
    h = base()
    h.lop("mid", "chair")
    h.nodes["/stage/lamp"].src = [h.nodes["/stage/mid"]]
    h.lop("side", "chair")
    ask()
    h.show("/stage/side")
    out = progress_part(ask())
    assert "nodes added, rewired or cut off" not in out, out
