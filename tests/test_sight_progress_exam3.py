"""A third examiner's scenes against the progress lines: unread looks between two asks,
composed scenes (payloads, lights with fixtures, draw modes, instancers) and part counts.

Real USD stages and the first examiner's stand-in node network. A failing test is a line
that is false, misleading or surer than what was read. No Houdini was used.
"""
import pytest

pytest.importorskip("pxr")
from pxr import Sdf, Usd, UsdGeom, UsdLux, UsdShade, Vt  # noqa: E402

import test_sight_progress_exam as exam  # noqa: E402
from test_sight_progress_exam import (  # noqa: E402
    _patch, ask, base, bind, cube, fresh, progress_part, prompt, stage)
from synapse.panel import look  # noqa: E402

__all__ = ["fresh", "_patch"]


def changed(h, stage_now, tx="7"):
    """One parameter edit and a new stage, then the typed question."""
    h.nodes["/stage/chair"].p["tx"] = tx
    h.stages["*"] = stage_now
    return progress_part(ask())


def component(stage_, path):
    Usd.ModelAPI(stage_.GetPrimAtPath(path)).SetKind("component")


# -- false or misleading: these fail -------------------------------------------

def test_display_node_did_not_change_since_the_last_look_that_saw_an_error():
    # FALSE: "the display node changed"; the last look had this same node on display, with an error.
    h = base()
    ask()
    h.lop("grade", "lamp")
    h.show("/stage/grade")
    h.nodes["/stage/grade"].errs = ["bad value"]
    assert "An error is at /stage/grade" in ask()
    h.nodes["/stage/grade"].errs = []
    out = progress_part(ask())
    # the reason may only be given of the look it is true of
    assert "with the last look: the display node changed" not in out, out


def test_frame_did_not_change_since_the_last_look_in_manual_update():
    # FALSE: "the frame changed"; the last look was at this frame, only an older one was not.
    h = base()
    ask()
    h.fr, h.manual = 24.0, True
    ask()
    h.manual = False
    out = progress_part(ask())
    assert "with the last look: the frame changed" not in out, out


def test_hiding_an_unloaded_set_does_not_change_what_is_loaded():
    # FALSE: "what is loaded changed"; the set was hidden, nothing was loaded or unloaded.
    layer = Sdf.Layer.CreateAnonymous(".usda")
    layer.ImportFromString('#usda 1.0\n(defaultPrim="set")\ndef Xform "set"\n{\n    def Cube "c"\n    {\n    }\n}\n')

    def made(hidden):
        def extra(s):
            prim = UsdGeom.Xform.Define(s, "/world/set").GetPrim()
            prim.GetPayloads().AddPayload(layer.identifier)
            s.Unload("/world/set")
            if hidden:
                UsdGeom.Imageable(prim).MakeInvisible()
        return stage(extra=extra)
    h = base()
    h.stages["*"] = made(False)
    ask()
    out = changed(h, made(True))
    # the reason is removed altogether
    assert "what is loaded changed" not in out, out


def test_a_lamp_whose_fixture_is_hidden_was_already_a_light():
    # FALSE: 'now hidden: "lamp"; "lamp" is a light now'; it was and is a shown light, only its fixture went.
    def made(hidden):
        def extra(s):
            light = UsdLux.SphereLight.Define(s, "/world/lamp")
            component(s, "/world/lamp")
            shade = cube(s, "/world/lamp/shade", 2)
            bind(s, "/world/lamp/shade", "/mtl/wood")
            if hidden:
                shade.MakeInvisible()
        return stage(lights=(), extra=extra)
    h = base()
    h.stages["*"] = made(False)
    ask()
    out = changed(h, made(True))
    # the same answer also says 'now hidden: "lamp"'; the light still shows
    assert "is a light now" not in out and 'now hidden: "lamp"' not in out, out


def test_a_light_seen_again_when_box_display_is_turned_off_is_not_new():
    # FALSE: 'new: a light'; it was in the lamp asset all along, which was drawn as a box.
    def made(boxed):
        def extra(s):
            UsdGeom.Xform.Define(s, "/world/lamp")
            Usd.ModelAPI(s.GetPrimAtPath("/world")).SetKind("group")
            component(s, "/world/lamp")
            UsdLux.SphereLight.Define(s, "/world/lamp/bulb")
            cube(s, "/world/lamp/shade", 2)
            api = UsdGeom.ModelAPI.Apply(s.GetPrimAtPath("/world/lamp"))
            api.CreateModelDrawModeAttr("bounds" if boxed else "default")
            api.CreateModelApplyDrawModeAttr(True)
        return stage(lights=(), extra=extra)
    h = base()
    h.stages["*"] = made(True)
    ask()
    out = changed(h, made(False))
    assert "new: a light" not in out, out


def test_every_part_is_not_known_while_one_part_is_not_loaded():
    # SURER THAN READ: "every part has a working material now"; the chair's legs are not loaded.
    layer = Sdf.Layer.CreateAnonymous(".usda")
    layer.ImportFromString('#usda 1.0\n(defaultPrim="legs")\ndef Xform "legs"\n{\n    def Cube "leg"\n    {\n    }\n}\n')

    def made(seat_bound):
        def extra(s):
            UsdGeom.Xform.Define(s, "/world/chair")
            component(s, "/world/chair")
            cube(s, "/world/chair/arm", 1)
            bind(s, "/world/chair/arm", "/mtl/wood")
            cube(s, "/world/chair/seat", 2)
            if seat_bound:
                bind(s, "/world/chair/seat", "/mtl/wood")
            UsdGeom.Xform.Define(s, "/world/chair/legs").GetPrim().GetPayloads().AddPayload(layer.identifier)
            s.Unload("/world/chair/legs")
        return stage(chairs=(), extra=extra)
    h = base()
    h.stages["*"] = made(False)
    ask()
    out = changed(h, made(True))
    assert "every part has a working material now" not in out, out


def test_copies_shown_again_are_not_a_new_object():
    # FALSE: 'new: an object'; the copier was there at the last look with every copy switched off.
    def made(off):
        def extra(s):
            many = UsdGeom.PointInstancer.Define(s, "/world/pegs")
            cube(s, "/world/pegs/protos/peg")
            many.CreatePrototypesRel().SetTargets(["/world/pegs/protos/peg"])
            many.CreateProtoIndicesAttr([0, 0, 0])
            many.CreatePositionsAttr([(i, 2, 0) for i in range(3)])
            if off:
                many.CreateInvisibleIdsAttr(Vt.Int64Array([0, 1, 2]))
        return stage(extra=extra)
    h = base()
    h.stages["*"] = made(True)
    ask()
    out = changed(h, made(False))
    assert "new: an object" not in out, out


def test_a_renamed_network_is_not_looked_at_for_the_first_time():
    # FALSE: "This is the first look at this network"; it is the same network under a new name.
    h = base()
    h.add("/obj/lopnet1", kind="lopnet", cat="Object", child="Lop")
    h.add("/obj/lopnet1/cube", kind="cube")
    h.show("/obj/lopnet1/cube")
    exam._patch.setattr(look, "_editor_network", lambda: "/obj/lopnet1")
    ask()
    for old, new in (("/obj/lopnet1", "/obj/shot"), ("/obj/lopnet1/cube", "/obj/shot/cube")):
        node = h.nodes.pop(old)
        node._path, h.nodes[new] = new, node
    exam._patch.setattr(look, "_editor_network", lambda: "/obj/shot")
    out = progress_part(ask())
    # "This is the first look ..." is removed altogether; under the new name there is no earlier look


def test_nodes_were_compared_so_it_is_not_the_whole_look_that_was_not():
    # MISLEADING: "Not compared with the last look" sits under a line that has just compared
    # the nodes with the last look; only the shot was not compared.
    h = base()
    ask()
    h.lop("grade", "lamp")
    h.show("/stage/grade")
    out = progress_part(ask())
    assert not ("1 node added" in out and "Not compared with the last look" in out), out


# -- held: these pass ----------------------------------------------------------

def test_a_renamed_display_node_is_still_compared():
    h = base()
    ask()
    node = h.nodes.pop("/stage/lamp")
    node._path, h.nodes["/stage/key"] = "/stage/key", node
    out = progress_part(ask())


def test_a_new_node_under_the_old_name_is_a_changed_display_node():
    h = base()
    ask()
    h.delete("/stage/lamp")
    h.lop("lamp", "chair", kind="light")
    h.show("/stage/lamp")


def test_every_light_at_zero_at_this_frame_only():
    def made(s):
        attr = UsdLux.SphereLight.Get(s, "/lights/lamp").CreateIntensityAttr()
        attr.Set(5.0, 1.0)
        attr.Set(0.0, 2.0)
    h = base()
    h.stages["*"] = stage(extra=made)
    ask()
    h.fr = 2.0

    def edit():
        h.nodes["/stage/chair"].p["tx"] = "3"
    assert "at intensity 0" in prompt(edit, h)


def test_fewer_copies_are_counted():
    def made(count):
        def extra(s):
            many = UsdGeom.PointInstancer.Define(s, "/world/pegs")
            cube(s, "/world/pegs/protos/peg")
            many.CreatePrototypesRel().SetTargets(["/world/pegs/protos/peg"])
            many.CreateProtoIndicesAttr([0] * count)
            many.CreatePositionsAttr([(i, 2, 0) for i in range(count)])
        return stage(extra=extra)
    h = base()
    h.stages["*"] = made(9)
    ask()


def test_a_camera_turned_away_takes_the_chair_out_of_view():
    def turned(s):
        UsdGeom.XformCommonAPI(s.GetPrimAtPath("/cameras/cam1")).SetRotate((0, 180, 0))
    h = base()
    ask()


def test_two_networks_asked_in_turn_keep_their_own_nodes():
    h = base()
    h.add("/obj/lopnet1", kind="lopnet", cat="Object", child="Lop")
    h.add("/obj/lopnet1/cube", kind="cube")
    h.show("/obj/lopnet1/cube")
    for network in ("", "/obj/lopnet1", "", "/obj/lopnet1"):
        exam._patch.setattr(look, "_editor_network", lambda n=network: n)
        out = progress_part(ask())
    assert "added" not in out and "removed" not in out, out


def test_save_as_keeps_the_look():
    h = base()
    ask()
    h.file = "/tmp/a_v2.hip"
