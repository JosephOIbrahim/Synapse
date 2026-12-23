"""Viewport pictures against a stand-in hou. Nothing here has run in Houdini.

The stand-in answers only names that Houdini 22.0.508's symbol table holds, and
records every call, so a wrong name or a write to the artist's viewer fails.
"""
import dataclasses
import json
import os
import re
import subprocess
import sys
import types
from pathlib import Path

import pytest

from synapse.server import main_thread, render_session
from synapse.sight import viewport as vp
from synapse.sight.contract import View

ROOT = Path(__file__).resolve().parents[1]
SYMBOLS = frozenset(json.loads((ROOT / "python/synapse/cognitive/tools/data/h22.0.508_symbol_table.json")
                               .read_text(encoding="utf-8"))["symbols"])
#: The table is written by a Houdini without a window, which has no hou.ui.
#: The rest of the repo reaches the desktop by this same call.
NEEDS_A_WINDOW = {"hou.ui.curDesktop"}
#: Asked for with getattr's default: only some node types have them.
SOME_NODES_LACK = {"hou.LopNode.isTemplateFlagSet"}
UNKNOWN = set()
IDENTITY = (1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0)


class Thing:
    """An instance of a hou class. A callable answer is run, any other is returned."""

    def __init__(self, log, kind, **answers):
        self.__dict__.update(_log=log, _kind=kind, _answers=answers)

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        if "hou.%s.%s" % (self._kind, name) not in SYMBOLS:
            UNKNOWN.add("hou.%s.%s" % (self._kind, name))
            raise AttributeError(name)
        if name not in self._answers:
            raise AttributeError(name)

        def call(*args, **kwargs):
            self._log.append((self._kind, name, args))
            answer = self._answers[name]
            if isinstance(answer, Exception):
                raise answer
            return answer(*args, **kwargs) if callable(answer) else answer
        return call


class Enum:
    def __init__(self, group):
        self.group = group

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        full = "hou.%s.%s" % (self.group, name)
        assert full in SYMBOLS, full
        return _Value(full)


@dataclasses.dataclass(frozen=True)
class _Value:
    full: str

    def name(self):
        return self.full.rsplit(".", 1)[-1]


class Scene:
    """A Solaris viewer on /stage. Tests change the answer dicts."""

    def __init__(self):
        self.log, self.nodes, self.writes = [], {}, b"picture"
        self.manual = False
        make = lambda kind, **a: Thing(self.log, kind, **a)  # noqa: E731
        shade = _Value("hou.glShadingType.Smooth")
        display_set = make("GeometryViewportDisplaySet", shadedMode=shade, isUsingLighting=True)
        self.settings = {m: 1 for _, m in vp._SETTINGS_READS}
        self.settings.update(lighting=_Value("hou.viewportLighting.Normal"),
                             colorScheme=_Value("hou.viewportColorScheme.Dark"), displaySet=lambda which: display_set)
        self.port = dict(
            name="persp1", isVisible=True, resolutionInPixels=(1920, 1080), cameraPath="",
            type=_Value("hou.geometryViewportType.Perspective"),
            viewTransform=make("Matrix4", asTuple=IDENTITY),
            ndcToCameraTransform=make("Matrix4", asTuple=lens()),
            settings=make("GeometryViewportSettings", **self.settings), queryNodeAtPixel=None)
        self.dialog = make("FlipbookSettings", stash=self._stash)
        self.stash = {}
        self.sees = dict(
            name="panetab1", type=_Value("hou.paneTabType.SceneViewer"), isViewingSceneGraph=True,
            currentHydraRenderer="Houdini VK", isRendererPaused=False, flipbookSettings=self.dialog,
            flipbook=self._flipbook, locateSceneGraphPrim=lambda x, y: (1.0, "/chair@%d,%d" % (x, y)))
        self.sees.update({m: False for _, m in vp._VIEWER_READS + vp._SOLARIS_READS})
        self.ports = [make("GeometryViewport", **self.port)]
        self.ports[0].__dict__["_answers"] = self.port
        self.sees.update(viewports=lambda: tuple(self.ports), selectedViewport=lambda: self.ports[0])
        self.viewer = make("SceneViewer")
        self.viewer.__dict__["_answers"] = self.sees
        self.tabs = [self.viewer]
        self.stage = self.node("/stage", kind="LopNetwork", child="Lop")
        self.sees["pwd"] = lambda: self.stage
        self.hou = types.SimpleNamespace(
            isUIAvailable=lambda: True, frame=lambda: 12.5, node=self.nodes.get,
            updateModeSetting=lambda: _Value("hou.updateMode." + ("Manual" if self.manual else "AutoUpdate")),
            playbar=make("playbar", isPlaying=False),
            ui=types.SimpleNamespace(curDesktop=lambda: make("Desktop", currentPaneTabs=lambda: tuple(self.tabs))),
            **{e: Enum(e) for e in ("updateMode", "paneTabType", "displaySetType", "flipbookObjectType",
                                    "flipbookAntialias")})

    def node(self, path, inputs=(), references=(), kind="LopNode", type_name="cube", child=None, **more):
        parent = self.nodes.get(path.rsplit("/", 1)[0])
        category = Thing(self.log, "NodeTypeCategory", name=child) if child else None
        made = Thing(self.log, kind, path=path, parent=lambda: parent,
                     inputs=lambda: tuple(self.nodes[i] for i in inputs),
                     references=lambda: tuple(self.nodes[r] for r in references),
                     type=Thing(self.log, "NodeType", name=type_name), childTypeCategory=lambda: category, **more)
        self.nodes[path] = made
        return made

    def _stash(self):
        return Thing(self.log, "FlipbookSettings", **{
            n: (lambda *a, n=n: self.stash.__setitem__(n, a[0]))
            for n in {s.split(".")[2] for s in SYMBOLS if s.startswith("hou.FlipbookSettings.")}})

    def _flipbook(self, viewport, settings, open_dialog):
        assert open_dialog is False
        if self.writes is not None:
            Path(self.stash["output"]).write_bytes(self.writes)


def lens(near=0.1, far=100.0, wide=0.7, high=0.4):
    """NDC to camera for a perspective view, as row vectors."""
    a, b = -(far + near) / (far - near), -2 * far * near / (far - near)
    return (wide, 0, 0, 0, 0, high, 0, 0, 0, 0, 0, 1 / b, 0, 0, -1.0, a / b)


@pytest.fixture
def scene(monkeypatch):
    made = Scene()
    made.node("/stage/chair")
    made.node("/stage/lamp", inputs=("/stage/chair",))
    made.stage._answers.update(viewerNode=lambda: made.nodes["/stage/lamp"])
    monkeypatch.setitem(sys.modules, "hou", made.hou)
    monkeypatch.setattr(render_session, "active_session", lambda: None)
    UNKNOWN.clear()
    yield made
    assert UNKNOWN <= SOME_NODES_LACK


@pytest.fixture
def view(scene, tmp_path):
    shot = vp.take(str(tmp_path), "before")
    assert shot.why == ""
    return shot.view


# -- take ----------------------------------------------------------------------

def test_a_picture_and_its_view(scene, tmp_path):
    shot = vp.take(str(tmp_path), "before-1")
    assert (shot.why, os.path.basename(shot.path)) == ("", "before-1.exr")
    assert shot.took_ms > 0
    v = shot.view
    assert (v.viewer, v.viewport, v.network, v.shown) == ("panetab1", "persp1", "/stage", "/stage/lamp")
    assert (v.size, v.frame, v.renderer, v.camera) == ((1920, 1080), 12.5, "Houdini VK", "")
    assert vp.UNREADABLE not in dict(v.display).values()


def test_the_picture_settings_are_a_copy_and_ask_for_one_clean_frame(scene, tmp_path):
    vp.take(str(tmp_path), "a")
    assert scene.stash["frameRange"] == (12.5, 12.5)
    assert scene.stash["resolution"] == (960, 540)
    for on in ("beautyPassOnly", "useResolution"):
        assert scene.stash[on] is True
    for off in ("outputToMPlay", "initializeSimulations", "useMotionBlur", "useDepthOfField", "leaveFrameAtEnd",
                "renderAllViewports", "useSheetSize", "overrideGamma", "overrideLUT"):
        assert scene.stash[off] is False


def test_a_small_viewport_is_not_enlarged(scene, tmp_path):
    scene.port["resolutionInPixels"] = (400, 700)
    vp.take(str(tmp_path), "a")
    assert scene.stash["resolution"] == (400, 700)


def test_nothing_of_the_artists_is_written(scene, tmp_path):
    first = vp.take(str(tmp_path), "a").view
    vp.take(str(tmp_path), "b", like=first)
    vp.shows(first, ("/stage/chair",))
    vp.names_at(first, [(0.5, 0.5)])
    # Many hou methods read without arguments and write with one.
    takes_arguments = {"flipbook", "displaySet", "locateSceneGraphPrim", "queryNodeAtPixel"}
    for kind, name, args in scene.log:
        assert kind == "FlipbookSettings" or name in takes_arguments or args == (), (kind, name)
        assert kind == "FlipbookSettings" or not re.match(
            r"set[A-Z]|frame[A-Z]|home|(play|stop|cd|cook|restartRenderer|draw)$", name), (kind, name)
    # The only settings written to are the stashed copy: the dialog's own object
    # has no answer for a setter, so a write to it would have failed.
    assert set(scene.dialog._answers) == {"stash"}


@pytest.mark.parametrize("change, words", [
    (lambda s: setattr(s.hou, "isUIAvailable", lambda: False), "no window"),
    (lambda s: setattr(s, "manual", True), "manual update"),
    (lambda s: s.hou.playbar._answers.update(isPlaying=True), "playing"),
    (lambda s: s.hou.playbar._answers.update(isPlaying=RuntimeError()), "did not say"),
    (lambda s: s.tabs.clear(), "No Scene Viewer"),
    (lambda s: s.port.update(isVisible=False), "No Scene Viewer"),
    (lambda s: s.sees.update(currentHydraRenderer="Karma XPU"), "Karma XPU, which renders"),
    (lambda s: s.sees.update(currentHydraRenderer="Something New"), "Something New"),
    (lambda s: s.sees.update(currentHydraRenderer=RuntimeError()), "which renderer"),
    (lambda s: s.sees.update(isRendererPaused=True), "paused"),
    (lambda s: s.port.update(viewTransform=RuntimeError()), "did not say what the viewer shows"),
])
def test_it_refuses_before_the_flipbook(scene, tmp_path, change, words):
    change(scene)
    shot = vp.take(str(tmp_path), "a")
    assert words in shot.why and shot.path == "" and shot.view is None
    assert not any(name in ("flipbook", "flipbookSettings") for _, name, _ in scene.log)


def test_it_refuses_while_a_render_runs(scene, tmp_path, monkeypatch):
    monkeypatch.setattr(render_session, "active_session", lambda: ("token", {}))
    assert vp.take(str(tmp_path), "a").why == "A render is running."


@pytest.mark.parametrize("written", [None, b""])
def test_a_missing_or_empty_file_is_no_picture(scene, tmp_path, written):
    (tmp_path / "a.exr").write_bytes(b"from an earlier turn")
    scene.writes = written
    shot = vp.take(str(tmp_path), "a")
    assert shot.path == "" and "did not write a picture" in shot.why


def test_the_second_picture_uses_the_first_ones_viewer(scene, tmp_path, view):
    other = Thing(scene.log, "SceneViewer", **dict(scene.sees, name="panetab9"))
    scene.tabs.insert(0, other)
    assert vp.take(str(tmp_path), "b", like=view).view.viewer == "panetab1"
    scene.tabs.remove(scene.viewer)
    assert "no longer visible" in vp.take(str(tmp_path), "b", like=view).why


def test_a_busy_houdini_is_a_reason(scene, tmp_path, monkeypatch):
    def late(fn, **kwargs):
        assert kwargs["record_stall"] is False and kwargs["timeout"] <= 5
        raise main_thread.MainThreadTimeout("late")
    monkeypatch.setattr(main_thread, "run_on_main", late)
    assert vp.take(str(tmp_path), "a").why == "Houdini was busy."
    assert vp.shows(View("", "", "", "", (), (), 1.0, "", "/stage/lamp"), ("/x",)) is None


def test_without_houdini_it_says_so(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "hou", None)
    assert vp.take(str(tmp_path), "a").why == "Houdini is not running here."


def test_importing_it_does_not_need_houdini():
    code = "import sys; sys.modules['hou'] = None; import synapse.sight.viewport"
    subprocess.run([sys.executable, "-c", code], check=True, cwd=ROOT / "python")


# -- comparable ------------------------------------------------------------------

def test_the_same_view_is_comparable_and_new_nodes_are_fine(view):
    assert vp.comparable(view, dataclasses.replace(view, shown="/stage/new")) == ""


@pytest.mark.parametrize("change, words", [
    ({"viewer": "x"}, "different viewport"), ({"network": "/obj"}, "another network"),
    ({"renderer": "Karma CPU"}, "renderer"), ({"camera": "/cam"}, "another camera"),
    ({"size": (10, 10)}, "size"), ({"frame": 13.0}, "frame"),
    ({"transform": (9.0,) * 21}, "view moved"), ({"display": ()}, "did not say"),
])
def test_each_difference_has_a_plain_reason(view, change, words):
    assert words in vp.comparable(view, dataclasses.replace(view, **change))


def test_display_choices(view):
    def having(**labels):
        return dataclasses.replace(view, display=tuple(
            (k, labels.get(k.replace(" ", "_"), v)) for k, v in view.display))
    assert vp.comparable(view, having(lighting_mode="Headlight")) == "the viewport's lighting mode changed"
    unread = having(lighting_mode=vp.UNREADABLE)
    assert "did not say" in vp.comparable(unread, unread)
    minor = having(bloom=vp.UNREADABLE)
    assert vp.comparable(minor, minor) == "" and "bloom" in vp.comparable(view, minor)


def test_clipping_planes_are_not_a_moved_view_but_a_new_lens_is(scene, tmp_path, view):
    scene.port["ndcToCameraTransform"] = Thing(scene.log, "Matrix4", asTuple=lens(near=0.03, far=9000.0))
    assert vp.comparable(view, vp.take(str(tmp_path), "b").view) == ""
    scene.port["ndcToCameraTransform"] = Thing(scene.log, "Matrix4", asTuple=lens(wide=0.71))
    assert vp.comparable(view, vp.take(str(tmp_path), "b").view) == "the view moved"


def test_float_jitter_is_not_a_moved_view(view):
    nudged = tuple(n * (1 + 1e-8) + 1e-8 for n in view.transform)
    assert vp.comparable(view, dataclasses.replace(view, transform=nudged)) == ""


def test_missing_views_never_raise():
    assert vp.comparable(None, None)


# -- shows -------------------------------------------------------------------------

def test_what_feeds_the_shown_node(scene, view):
    scene.node("/stage/chair/legs")
    scene.node("/stage/spare")
    scene.node("/stage/spare/inside")
    assert vp.shows(view, ("/stage/lamp",)) is True
    assert vp.shows(view, ("/stage/chair",)) is True
    assert vp.shows(view, ("/stage/chair/legs",)) is True
    assert vp.shows(view, ("/stage/spare",)) is False
    assert vp.shows(view, ("/stage/spare/inside", "/stage/chair")) is True


def test_it_does_not_say_no_when_it_cannot_be_sure(scene, view):
    scene.node("/obj/geo1/box", kind="SopNode")
    scene.node("/stage/spare")
    assert vp.shows(view, ("/obj/geo1/box",)) is None       # may arrive by a route we cannot see
    assert vp.shows(view, ("/stage/deleted",)) is None
    assert vp.shows(view, ()) is None
    scene.node("/stage/chair", type_name="pythonscript")
    assert vp.shows(view, ("/stage/spare",)) is None


def test_geometry_brought_in_by_sop_import(scene, view):
    scene.node("/obj/geo1", kind="ObjNode")
    scene.node("/obj/geo1/box", kind="SopNode")
    scene.node("/obj/geo1/out", kind="SopNode", inputs=("/obj/geo1/box",))
    scene.node("/stage/chair", references=("/obj/geo1/out",))
    assert vp.shows(view, ("/obj/geo1/box",)) is True


def test_inside_a_subnetwork_its_inputs_count(scene, view):
    scene.node("/stage/sub", inputs=("/stage/chair",))
    scene.node("/stage/sub/out")
    inside = dataclasses.replace(view, network="/stage/sub", shown="/stage/sub/out")
    assert vp.shows(inside, ("/stage/chair",)) is True
    assert vp.shows(inside, ("/stage/sub",)) is None


def test_the_object_level_and_templates(scene, view):
    at_obj = dataclasses.replace(view, network="/obj", shown="/obj")
    assert vp.shows(at_obj, ("/obj/geo1/box",)) is True
    assert vp.shows(at_obj, ("/stage/lamp",)) is None
    scene.node("/obj/geo1/out", kind="SopNode")
    scene.node("/obj/geo1/guide", kind="SopNode", isTemplateFlagSet=True)
    in_geo = dataclasses.replace(view, network="/obj/geo1", shown="/obj/geo1/out")
    assert vp.shows(in_geo, ("/obj/geo1/guide",)) is None


def test_the_walk_is_bounded(scene, view, monkeypatch):
    monkeypatch.setattr(vp, "MAX_WALK", 2)
    scene.node("/stage/spare")
    assert vp.shows(view, ("/stage/spare",)) is None


# -- names_at ----------------------------------------------------------------------

def test_points_become_pixels_from_the_bottom_left(scene, view):
    assert vp.PIXEL_ORIGIN == "bottom-left"
    assert vp.names_at(view, [(0.0, 0.0), (1.0, 1.0)]) == ["/chair@0,1079", "/chair@1919,0"]
    assert vp._pixel((0.0, 0.0), (10, 10), "top-left") == (0, 0)


def test_at_most_18_points_and_always_one_answer_each(scene, view):
    names = vp.names_at(view, [(0.5, 0.5)] * 25)
    assert len(names) == 25 and all(names[:18]) and not any(names[18:])


def test_no_names_once_the_view_moved_or_the_shown_node_changed(scene, view):
    assert vp.names_at(dataclasses.replace(view, shown="/stage/chair"), [(0.5, 0.5)]) == [""]
    scene.port["cameraPath"] = "/cam"
    assert vp.names_at(view, [(0.5, 0.5)]) == [""]


def test_empty_space_and_a_failed_lookup_are_unknown(scene, view):
    scene.sees["locateSceneGraphPrim"] = lambda x, y: (-1, "")
    assert vp.names_at(view, [(0.5, 0.5)]) == [""]
    scene.sees["locateSceneGraphPrim"] = RuntimeError()
    assert vp.names_at(view, [(0.5, 0.5)]) == [""]


def test_slow_lookups_stop(scene, view, monkeypatch):
    monkeypatch.setattr(vp, "NAMING_BUDGET_S", -1.0)
    assert vp.names_at(view, [(0.5, 0.5)] * 2) == ["", ""]


def test_an_object_scene_is_named_by_node(scene, tmp_path):
    obj = scene.node("/obj", kind="OpNode", child="Object")
    box = scene.node("/obj/geo1", kind="ObjNode")
    scene.sees.update(pwd=lambda: obj, isViewingSceneGraph=False)
    scene.port["queryNodeAtPixel"] = lambda x, y: box
    shot = vp.take(str(tmp_path), "a")
    assert (shot.view.shown, shot.view.renderer) == ("/obj", "")
    assert vp.names_at(shot.view, [(0.5, 0.5)]) == ["/obj/geo1"]


# -- names Houdini has -----------------------------------------------------------------

def test_every_hou_name_is_in_the_22_0_508_table():
    used = set()
    for table, owner in ((vp._VIEWER_READS + vp._SOLARIS_READS, "SceneViewer"),
                         (vp._SETTINGS_READS, "GeometryViewportSettings")):
        used |= {"hou.%s.%s" % (owner, method) for _, method in table}
    used |= {"hou.displaySetType." + kind for _, kind in vp._DISPLAY_SETS}
    source = Path(vp.__file__).read_text(encoding="utf-8")
    used |= set(re.findall(r"\bhou\.[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", source))
    block = source[source.index("def _flipbook_settings"):source.index("# -- the View")]
    used |= {"hou.FlipbookSettings." + n for n in re.findall(r'\("(\w+)", ', block)}
    assert "hou.FlipbookSettings.beautyPassOnly" in used
    assert used - SYMBOLS == NEEDS_A_WINDOW


def test_the_probe_uses_names_houdini_has_and_never_saves():
    source = (ROOT / "harness/probes/sight_capture_probe.py").read_text(encoding="utf-8")
    compile(source, "probe", "exec")
    used = set(re.findall(r"\bhou\.[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", source))
    used |= set("hou.FlipbookSettings." + n for n in re.findall(
        r'"(\w+)"', source[source.index("DIALOG_READS = ("):source.index("CHAIR = (")]))
    used |= set("hou.SceneViewer." + n for n in re.findall(r"viewer(?:\(\))?\.([a-z]\w*)\(", source))
    used |= set("hou.GeometryViewport." + n for n in re.findall(r"port\(\)\.([a-z]\w*)\(", source))
    assert "hou.SceneViewer.setPwd" in used
    assert used - SYMBOLS == NEEDS_A_WINDOW
    assert not re.search(r"hipFile\.save|cv2", source)
