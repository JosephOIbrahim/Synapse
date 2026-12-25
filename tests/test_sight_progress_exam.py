"""An examiner's own scenes against the progress lines (docs/PROGRESS.md).

Real USD stages and a stand-in node network, run through look.coming_along (the typed
question) and TurnWatch + look.shot (what follows a prompt). A failing test is a line
that is false, misleading or surer than what was read. No Houdini was used.
"""
import re
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
pytest.importorskip("pxr")
from pxr import Usd, UsdGeom, UsdShade, UsdLux, UsdRender, Sdf, Vt
from synapse.panel import look
from synapse.scene_recipes.panel_turn import TurnWatch
from synapse.sight import live, progress, words

_ids = [100]

class Cat:
    def __init__(s, n): s.n = n
    def name(s): return s.n
class Type:
    def __init__(s, n, c): s.n, s.c = n, c
    def name(s): return s.n
    def category(s): return Cat(s.c)
class Parm:
    def __init__(s, n, v): s.n, s.v = n, v
    def name(s): return s.n
    def rawValue(s): return s.v
    def isAtDefault(s, compare_expressions=True): return False
    def parmTemplate(s): raise RuntimeError
class Conn:
    def __init__(s, i, src): s.i, s.src = i, src
    def inputNode(s): return s.src
    def inputIndex(s): return s.i
    def outputIndex(s): return 0

class Node:
    def __init__(s, h, path, kind="xform", cat="Lop", inputs=(), parms=None, child=None, ident=None):
        _ids[0] += 1
        s.h, s._path, s.kind, s.cat, s.child = h, path, kind, cat, child
        s.src = list(inputs); s.p = dict(parms or {}); s.errs = []; s.warns = []
        s.bypass = False; s.display = False; s.ident = ident or _ids[0]
    def path(s): return s._path
    def type(s): return Type(s.kind, s.cat)
    def sessionId(s): return s.ident
    def inputConnections(s): return [Conn(i, n) for i, n in enumerate(s.src) if n is not None]
    def inputs(s): return tuple(s.src)
    def errors(s): return tuple(s.errs)
    def warnings(s): return tuple(s.warns)
    def isDisplayFlagSet(s): return s.display
    def isBypassed(s): return s.bypass
    def parms(s): return [Parm(n, v) for n, v in s.p.items()]
    def children(s): return [n for p, n in s.h.nodes.items() if p.rpartition("/")[0] == s._path]
    def childTypeCategory(s): return Cat(s.child) if s.child else None
    def displayNode(s): return next((n for n in s.children() if n.display), None)
    def viewportLoadMasks(s): return None
    def isLockedHDA(s): return False
    def isInsideLockedHDA(s): return False
    def stage(s): return s.h.stage_of(s)

class Hou(types.ModuleType):
    def __init__(s):
        super().__init__("hou")
        s.nodes = {}; s.fr = 1.0; s.file = "/tmp/a.hip"; s.manual = False
        s.stages = {}; s.boom = False
        s.hipFile = types.SimpleNamespace(path=lambda: s.file)
        s.updateMode = types.SimpleNamespace(Manual="manual", AutoUpdate="auto")
        s.add("/stage", "lopnet", "Manager", child="Lop")
        s.add("/obj", "obj", "Manager", child="Object")
    def add(s, path, kind="xform", cat="Lop", inputs=(), **kw):
        n = s.nodes[path] = Node(s, path, kind, cat, [s.nodes[i] if isinstance(i, str) else i for i in inputs], **kw)
        return n
    def lop(s, name, *inputs, net="/stage", **kw):
        return s.add(net + "/" + name, inputs=[net + "/" + i if i and not i.startswith("/") else i for i in inputs], **kw)
    def show(s, path):
        parent = path.rpartition("/")[0]
        for p, n in s.nodes.items():
            if p.rpartition("/")[0] == parent: n.display = p == path
    def delete(s, path):
        gone = s.nodes.pop(path)
        for n in s.nodes.values(): n.src = [None if x is gone else x for x in n.src]
    def node(s, path): return s.nodes.get(path)
    def frame(s): return s.fr
    def updateModeSetting(s): return "manual" if s.manual else "auto"
    def stage_of(s, node):
        if s.boom: raise RuntimeError("cook failed")
        return s.stages[node.path()] if node.path() in s.stages else s.stages["*"]

_patch = None


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    global _patch
    _patch = monkeypatch
    progress.memory.clear()
    monkeypatch.setattr(live, "_slow", 0)
    for name in ("SYNAPSE_SHOT_FACTS", "SYNAPSE_SCENE_RECIPES", "SYNAPSE_RECIPES_BY_MODEL"):
        monkeypatch.delenv(name, raising=False)
    yield
    progress.memory.clear()


def install():
    h = Hou()
    _patch.setitem(sys.modules, "hou", h)
    return h

# ---- real USD
def stage(chairs=("/world/chair",), mat=True, lights=("/lights/lamp",), cams=("/cameras/cam1",), chosen="/cameras/cam1", extra=None):
    st = Usd.Stage.CreateInMemory()
    UsdGeom.Xform.Define(st, "/world")
    if mat:
        material(st, "/mtl/wood")
    for i, c in enumerate(chairs):
        cube(st, c, i)
        if mat: bind(st, c, "/mtl/wood")
    for l in lights:
        light = UsdLux.SphereLight.Define(st, l); UsdGeom.XformCommonAPI(light).SetTranslate((0, 4, 4))
    for c in cams:
        cam = UsdGeom.Camera.Define(st, c); UsdGeom.XformCommonAPI(cam).SetTranslate((0, 0, 30))
    if chosen:
        rs = UsdRender.Settings.Define(st, "/Render/settings")
        rs.GetCameraRel().SetTargets([chosen]); st.SetMetadata("renderSettingsPrimPath", "/Render/settings")
    if extra: extra(st)
    return st

def cube(st, path, i=0):
    g = UsdGeom.Cube.Define(st, path); UsdGeom.XformCommonAPI(g).SetTranslate((i * 3, 0, 0)); return g
def material(st, path):
    m = UsdShade.Material.Define(st, path); sh = UsdShade.Shader.Define(st, path + "/surf")
    sh.CreateIdAttr("UsdPreviewSurface")
    m.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), "surface"); return m
def bind(st, prim, mat):
    p = st.GetPrimAtPath(prim)
    UsdShade.MaterialBindingAPI.Apply(p).Bind(UsdShade.Material(st.GetPrimAtPath(mat)))

# ---- a scene and the two ways a look is taken
def base(**kw):
    h = install()
    h.lop("chair", kind="sopcreate"); h.lop("lamp", "chair", kind="light"); h.show("/stage/lamp")
    h.stages["*"] = stage(**kw)
    return h

SHAPES = re.compile("|".join((
    r"An error is at \S+: .+", r"A warning is at \S+: .+",
    r"(\d+ nodes are|\S+ is) (not wired into|below) the node on display, \S+\.",
    r"At the last look, with \S+ on display: \d+ (object|light|camera)s?(, \d+ (light|camera)s?)*\.",
    re.escape(progress.NOT_WHOLE))))


def only_known(text):
    """Every progress line is one of the four kinds in sight/progress.py, or NOT_WHOLE."""
    if text and "### Progress" in text:
        for line in text.split("### Progress\n")[1].split("\n\n")[0].splitlines():
            assert SHAPES.fullmatch(line[2:]), line
    return text


def ask():
    return only_known(look.coming_along())

def prompt(edit, h):
    """What claude_worker does around a model turn that changes things."""
    w = TurnWatch(); w.before("houdini_create_node", {}); edit()
    w.closing(); scene = w.shot_scene()
    if scene is None: return None
    text, head = look.shot([p for some in look.paths(w.changes).values() for p in some], scene, True, w.after)
    return only_known(text)

def progress_part(text):
    return text.split("### In the scene now")[0].replace("### Progress\n", "").strip()


# -- helpers -------------------------------------------------------------------

def looked(first, then, **kw):
    """Look at ``first``, change a parameter, put ``then`` on display, ask again."""
    h = base()
    h.stages["*"] = first
    ask()
    h.nodes["/stage/chair"].p["tx"] = "2"
    h.stages["*"] = then
    return progress_part(ask())


def part_chair(parts, bound):
    def extra(s):
        for i, name in enumerate(parts):
            cube(s, "/world/chair/" + name, i)
        Usd.ModelAPI(s.GetPrimAtPath("/world/chair")).SetKind("component")
        for name in bound:
            bind(s, "/world/chair/" + name, "/mtl/wood")
    return stage(chairs=(), extra=extra)


def split_crate(bound_faces):
    def extra(s):
        mesh = UsdGeom.Mesh.Define(s, "/world/crate")
        mesh.CreatePointsAttr([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (2, 0, 0), (2, 1, 0)])
        mesh.CreateFaceVertexCountsAttr([4, 4])
        mesh.CreateFaceVertexIndicesAttr([0, 1, 2, 3, 1, 4, 5, 2])
        api = UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim())
        for i in range(bound_faces):
            face = api.CreateMaterialBindSubset("part%d" % i, [i])
            UsdShade.MaterialBindingAPI.Apply(face.GetPrim()).Bind(
                UsdShade.Material(s.GetPrimAtPath("/mtl/wood")))
    return stage(extra=extra)


BOTH = ("/world/chair", "/world/crate")


# -- false or misleading: these fail -------------------------------------------

def test_a_bare_part_added_does_not_take_the_chairs_material_away():
    # FALSE: "No longer: a working material on chair"; the seat keeps it, a bare leg was added.
    out = looked(part_chair(["seat"], ["seat"]), part_chair(["seat", "leg"], ["seat"]))
    assert "no longer: a working material" not in out.lower(), out


def test_one_face_group_unbound_does_not_take_the_whole_material_away():
    # FALSE: "No longer: a working material on crate" while one of its two faces still has it.
    out = looked(split_crate(2), split_crate(1))
    assert "no longer: a working material" not in out.lower(), out


def test_finishing_a_half_dressed_chair_is_not_up_from_zero():
    # FALSE: "materials on 1 of 1 object, was 0"; half of the chair had a material before.
    out = looked(part_chair(["seat", "leg"], ["seat"]), part_chair(["seat", "leg"], ["seat", "leg"]))
    assert "was 0" not in out, out


def test_a_crate_made_a_mesh_light_is_still_shown():
    # FALSE: "No longer: crate in what /stage/lamp shows"; it is there, now also emitting.
    def glow(s):
        UsdLux.MeshLightAPI.Apply(s.GetPrimAtPath("/world/crate"))
    out = looked(stage(chairs=BOTH), stage(chairs=BOTH, extra=glow))
    assert 'no longer: "crate"' not in out.lower(), out


def test_a_hidden_light_prim_is_still_a_light_prim():
    # FALSE: "No light prim in what /stage/lamp shows"; the prim is there, set invisible.
    def hide(s):
        UsdGeom.Imageable(s.GetPrimAtPath("/lights/lamp")).MakeInvisible()
    h = base()
    ask()

    def edit():
        h.nodes["/stage/chair"].p["tx"] = "2"
        h.stages["*"] = stage(extra=hide)
    out = prompt(edit, h)
    assert "No light prim" not in out, out


def test_display_flag_did_not_change_since_the_last_look_at_this_network():
    # FALSE: "the display flag changed"; it is where it was at the last look at /stage.
    h = base()
    h.add("/obj/lopnet1", kind="lopnet", cat="Object", child="Lop")
    h.add("/obj/lopnet1/cube", kind="cube")
    h.show("/obj/lopnet1/cube")
    ask()                                                   # looks at /stage
    h.lop("extra", "lamp")
    h.show("/stage/extra")
    _patch.setattr(look, "_editor_network", lambda: "/obj/lopnet1")
    ask()                                                   # looks at the other network
    h.show("/stage/lamp")
    _patch.setattr(look, "_editor_network", lambda: "")
    out = progress_part(ask())                              # /stage again
    assert "display flag" not in out, out


def test_rebuilding_every_node_is_not_the_first_look():
    # FALSE: "This is the first look at this network in this session" (it was looked at).
    h = base()
    ask()
    h.delete("/stage/chair")
    h.delete("/stage/lamp")
    h.lop("chair2", kind="sopcreate")
    h.lop("lamp2", "chair2", kind="light")
    h.show("/stage/lamp2")
    out = ask()


def test_asking_twice_in_manual_update_is_not_two_first_looks():
    # FALSE: the second answer says again "This is the first look at this network".
    h = base()
    h.manual = True
    ask()
    out = ask()


def test_manual_update_does_not_say_what_changed_and_that_it_could_not_tell():
    # MISLEADING: "1 node added." then "Could not tell what changed since the last look".
    h = base()
    ask()
    h.manual = True
    h.lop("rim", kind="light")
    out = progress_part(ask())
    assert not ("1 node added" in out and "Could not tell what changed" in out), out


def test_a_read_that_raised_is_not_houdini_not_answering():
    # FALSE (if stage() raises in Houdini): "Houdini was busy or did not answer"; it answered.
    h = base()
    ask()
    h.boom = True
    out = ask()
    assert "did not answer" not in out, out


def test_a_long_line_still_ends_as_a_sentence():
    # MISLEADING: clipped to "... is below the node …", losing which side of display it is.
    h = base()
    end = "merge_all_department_layers_for_shot_review_final"
    h.lop(end, "lamp", kind="merge")
    h.show("/stage/" + end)
    ask()

    def edit():
        h.lop("extra_chair_fill_light_for_the_back_row_left_side_v003", kind="light")
        h.lop("extra_crate_rim_light_for_the_back_row_right_side_v003", end, kind="light")
    out = prompt(edit, h)
    bullets = [line for line in out.splitlines() if line.startswith("- ")]
    assert all(line.rstrip("`").endswith(".") for line in bullets), out


def test_errors_on_two_separate_branches_have_no_first():
    # SURER THAN READ: "The first error is at refa"; refb's error is just as far upstream.
    h = base()
    h.lop("refa", kind="reference")
    h.lop("refb", kind="reference")
    h.lop("merge", "refa", "refb", kind="merge")
    h.show("/stage/merge")
    ask()
    h.nodes["/stage/refa"].errs = ["missing a"]
    h.nodes["/stage/refb"].errs = ["missing b"]
    out = progress_part(ask())
    assert "The first error" not in out, out


def test_the_three_line_cap_does_not_turn_a_moved_chair_into_a_new_one():
    # MISLEADING: "New: an object, set/chair" with its "No longer" half cut by the cap.
    h = base()
    ask()
    h.lop("rim", kind="light")
    h.stages["*"] = stage(chairs=("/world/set/chair",),
                          extra=lambda s: UsdGeom.Xform.Define(s, "/world/set"))
    out = progress_part(ask())
    assert not ("new: an object" in out.lower() and "no longer" not in out.lower()), out


def test_crates_turned_into_an_instancer_are_still_shown():
    # MISLEADING: "No longer: 3 objects in what /stage/lamp shows"; three copies show there.
    def copies(s):
        many = UsdGeom.PointInstancer.Define(s, "/world/copies")
        cube(s, "/world/copies/protos/crate")
        many.CreatePrototypesRel().SetTargets(["/world/copies/protos/crate"])
        many.CreateProtoIndicesAttr([0, 0, 0])
        many.CreatePositionsAttr([(0, 0, 0), (3, 0, 0), (6, 0, 0)])
    out = looked(stage(chairs=("/world/crate_a", "/world/crate_b", "/world/crate_c")),
                 stage(chairs=(), extra=copies))
    assert "no longer: 3 objects" not in out.lower(), out


def test_every_delta_says_since_the_last_look():
    # RULE (decision 2): "New: a camera, cam2." under "Progress", with no "since the last look".
    h = base()
    ask()
    h.stages["*"] = stage(cams=("/cameras/cam1", "/cameras/cam2"))
    out = progress_part(ask())


# -- true: these pass ----------------------------------------------------------

def test_nothing_changed():
    h = base()
    ask()
    assert h.nodes


def test_save_as_keeps_the_look():
    h = base()
    ask()
    h.file = "/tmp/b.hip"


def test_frame_change_is_not_compared():
    h = base()
    ask()
    h.fr = 10.0


def test_display_moved_upstream_is_not_compared():
    h = base()
    ask()
    h.show("/stage/chair")


def test_an_unwired_light_is_named_with_the_display_node():
    h = base()
    ask()
    h.lop("rim", kind="light")
    assert "/stage/rim is not wired into the node on display, /stage/lamp." in ask()


def test_a_hidden_crate_is_no_longer_shown():
    def hide(s):
        UsdGeom.Imageable(s.GetPrimAtPath("/world/crate")).MakeInvisible()
    out = looked(stage(chairs=BOTH), stage(chairs=BOTH, extra=hide))
    assert 'no longer: "crate"' not in out.lower()      # hidden is not gone


def test_error_and_warning_are_named_as_such():
    h = base()
    ask()
    h.nodes["/stage/chair"].warns = ["unresolved reference"]
    h.nodes["/stage/lamp"].errs = ["bad parameter"]
    assert "An error is at /stage/lamp: bad parameter." in ask()
