"""Takes the viewport pictures and says what they can be compared with.

Four calls, each safe from any thread and none of which raises:

``take``        one picture on disk and the View it was taken from
``comparable``  "" or why two pictures cannot be compared
``shows``       does a changed node feed what the viewer shows
``names_at``    what Houdini says is at a point in the picture

Nothing of the artist's is written: not the flipbook dialog, the camera, the
selection or the playbar. Choices below that rest on Houdini's documentation
name the page. None of this has run in Houdini yet;
harness/probes/sight_capture_probe.py settles what the pages leave open.
"""
from __future__ import annotations

import logging
import math
import os
import time

from . import settings as switch
from .contract import Shot, View

logger = logging.getLogger(__name__)

LONGEST_SIDE = 960
#: The beauty pass is "a 16b linear image" (hou.FlipbookSettings), which .exr
#: holds as it is. The page has no list of file types; the probe reads one back.
PICTURE_EXT = ".exr"
WAIT_S = 5.0
MAX_POINTS = 18
#: No new point is looked up after this long: each lookup may draw the scene.
NAMING_BUDGET_S = 1.0
MAX_WALK = 400

#: Where pixel (0, 0) is for locateSceneGraphPrim and queryNodeAtPixel. Neither
#: page says. hou.UIEventDevice.mouseY counts "from the bottom edge of the view"
#: and hou.GeometryViewport puts (0,0) at "the bottom left corner".
PIXEL_ORIGIN = "bottom-left"

#: Houdini's own viewport renderers. Any other name may start a render, so it is
#: refused until it is listed here.
VIEWPORT_RENDERERS = frozenset({"houdini gl", "houdini vk", "houdini viewport"})

UNREADABLE = "unreadable"

# (what the artist would call it, the method that reads it)
_VIEWER_READS = (
    ("OCIO color correction", "usingOCIO"),
    ("OCIO display", "getOCIODisplay"),
    ("OCIO view", "getOCIOView"),
)
_SOLARIS_READS = (
    ("guide purpose", "showingGuidePurpose"),
    ("proxy purpose", "showingProxyPurpose"),
    ("render purpose", "showingRenderPurpose"),
    ("Solaris materials", "showingMaterials"),
    ("selection highlight", "showSelection"),
    ("light guides", "showLights"),
    ("camera guides", "showCameras"),
    ("geometry display", "showGeometry"),
    ("Hydra procedurals", "showingHydraProcedurals"),
    ("viewport overrides", "usingViewportOverrides"),
    ("post layers", "usingPostLayers"),
    ("load masks", "usingViewportLoadMasks"),
)
_SETTINGS_READS = (
    ("lighting mode", "lighting"),
    ("headlight intensity", "headlightIntensity"),
    ("materials", "showingMaterials"),
    ("textures", "displayTextures"),
    ("gamma", "sceneGamma"),
    ("LUT", "useSceneLUT"),
    ("HDR rendering", "hdrRendering"),
    ("depth of field", "getDepthOfField"),
    ("bloom", "getBloom"),
    ("antialiasing", "sceneAntialias"),
    ("shadow quality", "shadowQuality"),
    ("ambient occlusion", "ambientOcclusion"),
    ("reflections", "usingReflections"),
    ("ray tracing", "useRayTracing"),
    ("transparency", "usingTransparency"),
    ("displacement", "usingDisplacement"),
    ("background image", "displayBackgroundImage"),
    ("environment background", "displayEnvironmentBackgroundImage"),
    ("color scheme", "colorScheme"),
    ("level of detail", "levelOfDetail"),
)
_DISPLAY_SETS = (("scene objects", "SceneObject"), ("displayed geometry", "DisplayModel"),
                 ("selected objects", "SelectedObject"))
#: Unreadable on both sides is still a reason for these.
_MUST_READ = frozenset({"lighting mode", "materials", "Solaris materials", "guide purpose", "proxy purpose",
                        "render purpose", "shading of scene objects", "shading of displayed geometry"})


class _No(Exception):
    """No picture. The text is shown to the artist."""


# -- the four calls -----------------------------------------------------------

def take(folder: str, tag: str, *, like: View | None = None) -> Shot:
    """One picture of the viewer. ``like`` asks for the viewer of an earlier one."""
    spent = [0.0]
    offs = switch.asked_at()

    def on_main():
        # Asked again here: this job may have waited behind the click that switched
        # sight off. A counter in memory, so the main thread reads no file.
        if switch.off_count() != offs:
            raise _No("Sight was switched off.")
        started = time.perf_counter()
        try:
            return _take(folder, tag, like)
        finally:
            spent[0] = (time.perf_counter() - started) * 1000.0

    try:
        path, view = _on_main(on_main, "sight_take")
    except _No as no:
        return Shot(took_ms=spent[0], why=str(no))
    except Exception as error:
        logger.debug("viewport picture failed", exc_info=True)
        if _timed_out(error):
            return Shot(took_ms=spent[0], why="Houdini was busy.")
        return Shot(took_ms=spent[0], why="Houdini could not take a picture of the viewport.")
    return Shot(path=path, view=view, took_ms=spent[0])


def comparable(a: View, b: View) -> str:
    """"" when the two pictures can be compared, else the first reason they cannot."""
    try:
        return _comparable(a, b)
    except Exception:
        logger.debug("views could not be compared", exc_info=True)
        return "the two views could not be compared"


def shows(view: View, changed: tuple[str, ...]) -> bool | None:
    """Whether a changed node feeds the node on show. None when that is not certain."""
    try:
        return _on_main(lambda: _shows(view, tuple(changed)), "sight_shows")
    except Exception:
        logger.debug("could not follow the shown node", exc_info=True)
        return None


def names_at(view: View, points: list[tuple[float, float]]) -> list[str]:
    """What is there now, "" where unknown. Points are fractions, y from the top."""
    points = list(points)
    names: list[str] = []
    try:
        names = _on_main(lambda: _names_at(view, points[:MAX_POINTS]), "sight_names")
    except Exception:
        logger.debug("could not name what is in the picture", exc_info=True)
    return names + [""] * (len(points) - len(names))


# -- reaching Houdini -----------------------------------------------------------

def _hou():
    try:
        import hou
    except ImportError:
        raise _No("Houdini is not running here.") from None
    return hou


def _on_main(fn, label):
    from ..server.main_thread import run_on_main
    # A look is optional, so a late one must not count toward the stall detector.
    return run_on_main(fn, timeout=WAIT_S, record_stall=False, label=label)


def _timed_out(error) -> bool:
    from ..server.main_thread import MainThreadTimeout
    return isinstance(error, MainThreadTimeout)


def _ask(read, why):
    """A read the picture depends on: unreadable is a refusal, not a guess."""
    try:
        return read()
    except _No:
        raise
    except Exception:
        raise _No(why) from None


# -- taking the picture ---------------------------------------------------------

def _take(folder, tag, like):
    hou = _hou()
    _refuse_if_busy(hou)
    viewer, viewport = _pick(hou, like)
    _refuse_if_rendering(viewer)
    view = _read_view(hou, viewer, viewport)

    if not os.path.isdir(folder):
        raise _No("The folder for pictures is missing.")
    path = os.path.join(folder, tag + PICTURE_EXT).replace("\\", "/")
    if os.path.exists(path):
        os.remove(path)    # an old picture must never pass for this one
    viewer.flipbook(viewport=viewport, settings=_flipbook_settings(hou, viewer, view, path), open_dialog=False)
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        raise _No("Houdini did not write a picture. The viewer may be covered or minimized.")
    return path, view


def _refuse_if_busy(hou):
    if not _ask(hou.isUIAvailable, "Houdini has no window."):
        raise _No("Houdini has no window.")
    unsure = "Houdini did not say whether it is updating or playing."
    if _ask(lambda: hou.updateModeSetting() == hou.updateMode.Manual, unsure):
        raise _No("Houdini is set to manual update, so the viewer may be out of date.")
    if _ask(hou.playbar.isPlaying, unsure):
        raise _No("The timeline is playing.")
    from ..server import render_session
    if render_session.active_session() is not None:
        raise _No("A render is running.")


def _pick(hou, like):
    tabs = _ask(lambda: hou.ui.curDesktop().currentPaneTabs(), "Houdini did not list its panes.")
    viewers = [t for t in tabs if t.type() == hou.paneTabType.SceneViewer]
    if like is not None:
        viewers = [v for v in viewers if v.name() == like.viewer]
        if not viewers:
            raise _No("The Scene Viewer used for the first picture is no longer visible.")
    for viewer in viewers:
        if _minimized(viewer):
            continue
        shown = [p for p in viewer.viewports() if p.isVisible()]
        if like is not None:
            shown = [p for p in shown if p.name() == like.viewport]
        elif len(shown) > 1:
            # Not curViewport(): that is the one under the mouse, which moves
            # between the two pictures (hou.SceneViewer).
            chosen = viewer.selectedViewport().name()
            shown.sort(key=lambda p: p.name() != chosen)
        if shown:
            return viewer, shown[0]
    if like is not None:
        raise _No("The viewport used for the first picture is no longer visible.")
    raise _No("No Scene Viewer is visible.")


def _minimized(viewer) -> bool:
    try:
        return bool(viewer.qtParentWindow().isMinimized())
    except Exception:
        logger.debug("the viewer's window state was not readable", exc_info=True)
        return False    # an empty file is still caught after the picture


def _refuse_if_rendering(viewer):
    if not _ask(viewer.isViewingSceneGraph, "Houdini did not say what the viewer shows."):
        return
    name = str(_ask(viewer.currentHydraRenderer, "Houdini did not say which renderer the viewer uses."))
    if name.strip().lower() not in VIEWPORT_RENDERERS:
        raise _No("The viewer is using %s, which renders. SYNAPSE looks only when it shows Houdini's own viewport."
                  % (name.strip() or "an unnamed renderer"))
    if _ask(viewer.isRendererPaused, "Houdini did not say whether the viewer is paused."):
        raise _No("The viewer is paused.")


def _flipbook_settings(hou, viewer, view, path):
    # stash() returns a copy, so changing it leaves the dialog alone (hou.FlipbookSettings).
    settings = viewer.flipbookSettings().stash()
    longest = max(view.size)
    scale = min(1.0, LONGEST_SIDE / longest)
    for name, value in (
            ("output", path),
            ("outputToMPlay", False),
            ("beautyPassOnly", True),
            ("frameRange", (view.frame, view.frame)),
            ("leaveFrameAtEnd", False),
            ("initializeSimulations", False),
            ("renderAllViewports", False),
            ("useMotionBlur", False),
            ("useResolution", True),
            ("resolution", tuple(max(2, int(round(side * scale))) for side in view.size))):
        getattr(settings, name)(value)
    # The copy starts from what the artist last chose in the dialog. These keep
    # that out of the picture; one that fails affects both pictures alike.
    for name, value in (
            ("useDepthOfField", False), ("frameIncrement", 1), ("outputZoom", 100),
            ("useSheetSize", False), ("appendFramesToCurrent", False), ("blockEditing", False),
            ("scopeChannelKeyframesOnly", False), ("cropOutMaskOverlay", False),
            ("overrideGamma", False), ("overrideLUT", False), ("backgroundImage", ""),
            ("audioFilename", ""), ("setUseFrameTimeLimit", False), ("setUseFrameProgressLimit", False),
            ("visibleObjects", "*"), ("visibleTypes", hou.flipbookObjectType.Visible),
            ("antialias", hou.flipbookAntialias.UseViewportSetting)):
        try:
            getattr(settings, name)(value)
        except Exception:
            logger.debug("flipbook setting %s was not applied", name, exc_info=True)
    return settings


# -- the View -------------------------------------------------------------------

def _read_view(hou, viewer, viewport) -> View:
    try:
        solaris = bool(viewer.isViewingSceneGraph())
        network = viewer.pwd()
        width, height = viewport.resolutionInPixels()
        if width < 2 or height < 2:
            raise _No("The viewport has no size.")
        return View(
            viewer=viewer.name(), viewport=viewport.name(), network=network.path(),
            camera=str(viewport.cameraPath() or ""), transform=_transform(viewport),
            size=(int(width), int(height)), frame=float(hou.frame()),
            renderer=str(viewer.currentHydraRenderer()) if solaris else "",
            shown=_shown(network), display=_display(hou, viewer, viewport, solaris))
    except _No:
        raise
    except Exception:
        logger.debug("view was not readable", exc_info=True)
        raise _No("Houdini did not say what the viewer shows.") from None


def _shown(network) -> str:
    """The displayed node, or the network itself where every object is drawn."""
    if _is_object_level(network):
        return network.path()
    for name in ("viewerNode", "displayNode"):
        read = getattr(network, name, None)
        node = read() if read is not None else None
        if node is not None:
            return node.path()
    return ""


def _is_object_level(network) -> bool:
    category = network.childTypeCategory()
    return category is not None and category.name() == "Object"


def _transform(viewport) -> tuple:
    where = viewport.viewTransform().asTuple()
    return tuple(float("%.9g" % n) for n in tuple(where) + _lens(viewport.ndcToCameraTransform().asTuple()))


def _lens(m) -> tuple:
    """What the projection does sideways, without its clipping planes.

    Houdini can move the clipping planes when an object is added. Compared as
    they are, that would read as a moved view on many prompts that add one.
    """
    out = [1.0 if any(abs(m[i]) > 1e-12 for i in (3, 7, 11)) else 0.0]    # 1: perspective
    for corner in (0.0, 1.0):
        point = (corner, corner, 0.5, 1.0)
        x, y, z, w = (sum(point[r] * m[r * 4 + c] for r in range(4)) for c in range(4))
        depth = z if out[0] else w
        out += [x / depth, y / depth]
    if not all(math.isfinite(n) for n in out):
        raise ValueError("projection")
    return tuple(out)


def _display(hou, viewer, viewport, solaris) -> tuple:
    found = []

    def read(label, owner, method):
        try:
            found.append((label, _plain(getattr(owner(), method)())))
        except Exception:
            logger.debug("view setting %s was not readable", label, exc_info=True)
            found.append((label, UNREADABLE))

    for label, method in _VIEWER_READS + (_SOLARIS_READS if solaris else ()):
        read(label, lambda: viewer, method)
    read("view type", lambda: viewport, "type")
    for label, method in _SETTINGS_READS:
        read(label, viewport.settings, method)
    for label, kind in _DISPLAY_SETS:
        def look(kind=kind):
            return viewport.settings().displaySet(getattr(hou.displaySetType, kind))
        read("shading of " + label, look, "shadedMode")
        read("lighting of " + label, look, "isUsingLighting")
    return tuple(found)


def _plain(value) -> str:
    if isinstance(value, float):
        return "%.6g" % value
    if isinstance(value, (str, int, bool)) or value is None:
        return str(value)
    return str(value.name())    # hou.EnumValue; its repr may hold an address


# -- can they be compared ---------------------------------------------------------

def _comparable(a, b) -> str:
    if a is None or b is None:
        return "one of the pictures is missing"
    if (a.viewer, a.viewport) != (b.viewer, b.viewport):
        return "a different viewport was used"
    if a.network != b.network:
        return "the viewer went to another network"
    if a.renderer != b.renderer:
        return "the viewer's renderer changed"
    if a.camera != b.camera:
        return "the viewer looks through another camera"
    if a.size != b.size:
        return "the viewport changed size"
    if abs(a.frame - b.frame) > 1e-6:
        return "the frame changed"
    if len(a.transform) != len(b.transform) or not all(map(_close, a.transform, b.transform)):
        return "the view moved"
    was, now = dict(a.display), dict(b.display)
    for label in list(was) + [k for k in now if k not in was]:
        pair = (was.get(label, UNREADABLE), now.get(label, UNREADABLE))
        if UNREADABLE in pair:
            if pair[0] != pair[1] or label in _MUST_READ:
                return "Houdini did not say what the viewport's %s was" % label
        elif pair[0] != pair[1]:
            return "the viewport's %s changed" % label
    missing = _MUST_READ & {"lighting mode", "materials"} - set(was)
    if missing:
        return "Houdini did not say what the viewport's %s was" % sorted(missing)[0]
    return ""


def _close(x, y) -> bool:
    return abs(x - y) <= max(1e-5, 1e-6 * max(abs(x), abs(y)))


# -- does the viewer show it ------------------------------------------------------

def _under(path, root) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def _shows(view, changed) -> bool | None:
    hou = _hou()
    if view is None or not view.shown or not changed:
        return None
    if view.shown == view.network:    # every object in here is drawn
        return True if any(_under(p, view.network) and p != view.network for p in changed) else None
    start = hou.node(view.shown)
    if start is None:
        return None

    # Upstream by wire and by reference. references() covers nodes named in parms
    # and expressions, children included (hou.OpNode), which is how SOP Import
    # and a parented object bring in what is not wired. A script that names a
    # node is not covered, so a Python node leaves the answer open.
    fed, queue, certain = set(), [start], True
    while queue:
        node = queue.pop()
        path = node.path()
        if path in fed or _under(view.network, path):
            continue
        fed.add(path)
        if any(_under(p, path) for p in changed):
            return True
        if len(fed) >= MAX_WALK:
            return None
        if "python" in node.type().name().lower():
            certain = False
        for owner in _with_parents(node):
            queue += [n for n in owner.inputs() if n is not None]
        queue += [n for n in node.references() if n is not None]

    # False needs every changed node to still exist, to sit in the network on
    # show, and to be drawn by nothing else there. Anything outside may arrive
    # by a route the walk cannot follow, such as a file or the live stage.
    if not certain:
        return None
    for path in changed:
        node = hou.node(path)
        if node is None or not _under(path, view.network) or path == view.network or _under(view.shown, path):
            return None
        flagged = getattr(node, "isTemplateFlagSet", None)
        if flagged is not None and flagged():
            return None
    return False


def _with_parents(node):
    """The node and the networks it sits in: a subnetwork's inputs feed what is inside."""
    while node is not None and node.path() != "/":
        yield node
        node = node.parent()


# -- what is there ---------------------------------------------------------------

def _names_at(view, points) -> list[str]:
    hou = _hou()
    viewer, viewport = _pick(hou, view)
    _refuse_if_rendering(viewer)
    now = _read_view(hou, viewer, viewport)
    if _comparable(view, now) or view.shown != now.shown:
        return []
    solaris = bool(viewer.isViewingSceneGraph())
    if solaris and sum(1 for p in viewer.viewports() if p.isVisible()) > 1:
        return []    # locateSceneGraphPrim takes no viewport, so which one it reads is unknown
    names, started = [], time.perf_counter()
    for point in points:
        if time.perf_counter() - started > NAMING_BUDGET_S:
            break
        try:
            x, y = _pixel(point, now.size)
            if solaris:
                name = viewer.locateSceneGraphPrim(x, y)[1]    # (-1, "") where nothing is
            else:
                node = viewport.queryNodeAtPixel(x, y)
                name = node.path() if node is not None else ""
        except Exception:
            logger.debug("the viewer did not name a point", exc_info=True)
            name = ""
        names.append(str(name or ""))
    return names


def _pixel(point, size, origin=None) -> tuple[int, int]:
    """A fraction of the picture, y from the top, as a viewport pixel."""
    x, y = (min(side - 1, max(0, int(part * side))) for part, side in zip(point, size))
    return (x, size[1] - 1 - y) if (origin or PIXEL_ORIGIN) == "bottom-left" else (x, y)
