"""Checks sight's viewport pictures inside Houdini's own window.

NOT YET RUN IN HOUDINI. It answers what the documentation leaves open:
docs/SIGHT.md has the design, python/synapse/sight/viewport.py the code it checks.

In Houdini 22.0.508, in Windows > Python Shell (Houdini keeps working meanwhile):

    import runpy; runpy.run_path(r"<repo>/harness/probes/sight_capture_probe.py", run_name="__main__")

Leave the mouse and the scene alone for about a minute. It opens its own floating
Scene Viewer and builds in a new subnetwork, /obj/sight_probe, then removes both.
The scene file is never saved. It prints PASS, FAIL or INFO for each check and
writes the same as JSON in the temp folder.

It runs from a second thread, as a prompt does, so waits do not freeze Houdini.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

REPO = Path(os.environ.get("SYNAPSE_ROOT") or Path(__file__).resolve().parents[2])
if str(REPO / "python") not in sys.path:
    sys.path.insert(0, str(REPO / "python"))

from synapse.server.main_thread import run_on_main  # noqa: E402
from synapse.sight import viewport as sight  # noqa: E402
from synapse.sight.contract import View  # noqa: E402

PICTURES = 10
#: Under this, two pictures of the same thing count as the same (1 step of 8 bits).
SAME = 1.0 / 255.0
SLOW_MS = 1500.0
DIALOG_READS = (
    "output", "outputToMPlay", "beautyPassOnly", "frameRange", "frameIncrement", "resolution", "useResolution",
    "outputZoom", "useSheetSize", "sheetSize", "initializeSimulations", "leaveFrameAtEnd", "renderAllViewports",
    "useMotionBlur", "useDepthOfField", "appendFramesToCurrent", "blockEditing", "scopeChannelKeyframesOnly",
    "cropOutMaskOverlay", "overrideGamma", "gamma", "overrideLUT", "LUT", "backgroundImage", "visibleObjects",
    "visibleTypes", "antialias", "audioFilename", "sessionLabel", "useFrameTimeLimit", "useFrameProgressLimit")
CHAIR = (("seat", (0, 1, 0), (1, .1, 1)), ("back", (0, 1.6, -.45), (1, 1.1, .1)),
         ("leg1", (-.4, .5, -.4), (.1, 1, .1)), ("leg2", (.4, .5, -.4), (.1, 1, .1)),
         ("leg3", (-.4, .5, .4), (.1, 1, .1)), ("leg4", (.4, .5, .4), (.1, 1, .1)))


class Report:
    def __init__(self):
        self.rows = []

    def add(self, verdict, check, detail=""):
        if not isinstance(verdict, str):
            verdict = "PASS" if verdict else "FAIL"
        self.rows.append({"verdict": verdict, "check": check, "detail": detail})
        print("%-4s  %s  %s" % (verdict, check, detail if isinstance(detail, str) else json.dumps(detail, default=str)))

    def guarded(self, check, step):
        """A broken check is a FAIL of its own and never ends the run."""
        try:
            return step()
        except Exception as error:
            self.add("FAIL", check, "%s: %s" % (type(error).__name__, error))
            self.rows[-1]["trace"] = traceback.format_exc()
            return None


def main_thread(fn):
    return run_on_main(fn, timeout=120.0, record_stall=False, label="sight_probe")


def quietly(fn):
    """On the main thread and outside the artist's undo list."""
    import hou

    def work():
        with hou.undos.disabler():
            return fn()
    return main_thread(work)


# -- pictures -----------------------------------------------------------------

def pixels(path):
    import numpy
    import OpenImageIO as oiio
    source = oiio.ImageInput.open(path)
    if source is None:
        raise RuntimeError("could not open %s: %s" % (path, oiio.geterror()))
    try:
        spec = source.spec()
        data = numpy.asarray(source.read_image("float")).reshape(spec.height, spec.width, spec.nchannels)
        about = {"size": [spec.width, spec.height], "channels": list(spec.channelnames),
                 "channel_type": str(spec.format), "file_type": source.format_name(),
                 "color_space": spec.get_string_attribute("oiio:ColorSpace") or "not stated",
                 "bytes": os.path.getsize(path)}
    finally:
        source.close()
    return data[..., :3], about


def difference(a, b):
    import numpy
    if a.shape != b.shape:
        return {"max": float("inf"), "mean": float("inf")}
    gap = numpy.abs(a - b)
    return {"max": float(gap.max()), "mean": float(gap.mean())}


# -- the two test scenes --------------------------------------------------------

def set_parms(node, **values):
    for name, value in values.items():
        parm = node.parmTuple(name) if isinstance(value, tuple) else node.parm(name)
        if parm is None:
            raise RuntimeError("%s has no parameter %s" % (node.path(), name))
        parm.set(value)


def write_texture(path):
    import numpy
    import OpenImageIO as oiio
    image = numpy.zeros((256, 256, 3), dtype=numpy.uint8)
    image[...] = (180, 90, 40)
    image[::16] = image[:, ::16] = (60, 60, 60)
    out = oiio.ImageOutput.create(path)
    out.open(path, oiio.ImageSpec(256, 256, 3, "uint8"))
    out.write_image(image)
    out.close()


def build_solaris(root, folder):
    texture = os.path.join(folder, "texture.png").replace("\\", "/")
    write_texture(texture)
    net = root.createNode("lopnet", "stage")
    last = None

    def then(kind, name, **parms):
        nonlocal last
        node = net.createNode(kind, name)
        if last is not None:
            node.setInput(0, last)
        set_parms(node, **parms)
        last = node
        return node

    for name, at, size in CHAIR:
        then("cube", name, primpath="/chair/" + name, t=at, s=size, size=1.0)
    lamp = then("light::2.0", "lamp", primpath="/lights/lamp", t=(2.0, 3.0, 2.0), xn__inputsintensity_i0a=20.0)
    library = then("materiallibrary", "materials", matpathprefix="/materials/")
    surface = library.createNode("mtlxstandard_surface", "wood")
    image = library.createNode("mtlximage", "wood_picture")
    set_parms(image, file=texture)
    surface.setNamedInput("base_color", image, "out")
    before = then("assignmaterial", "wear", primpattern1="/chair", matspecpath1="/materials/wood")
    corner = then("cube", "corner", primpath="/corner", t=(-2.2, -.4, 0.0), s=(.5, .5, .5), size=1.0)
    corner.setDisplayFlag(True)
    return {"pwd": net, "corner_off": lambda: before.setDisplayFlag(True), "corner_on": lambda: corner.setDisplayFlag(True),
            "corner": "/corner", "light": lamp.parm("xn__inputsintensity_i0a"), "brighter": 80.0,
            "select": [net.node("seat"), net.node("back")], "feeds": net.node("seat").path()}


def build_objects(root, _folder):
    net = root.createNode("subnet", "objects")
    for child in net.children():
        child.destroy()

    def box(name, at, size):
        geo = net.createNode("geo", name)
        for child in geo.children():
            child.destroy()
        geo.createNode("box", "box").setDisplayFlag(True)
        set_parms(geo, t=tuple(at), s=tuple(size))
        return geo

    made = [box(*part) for part in CHAIR]
    corner = box("corner", (-2.2, -.4, 0.0), (.5, .5, .5))
    lamp = net.createNode("hlight", "lamp")
    set_parms(lamp, t=(2.0, 3.0, 2.0), light_intensity=1.0)
    return {"pwd": net, "corner_off": lambda: corner.setDisplayFlag(False), "corner_on": lambda: corner.setDisplayFlag(True),
            "corner": corner.path(), "light": lamp.parm("light_intensity"), "brighter": 4.0,
            "select": made[:2], "feeds": made[0].path()}


# -- what must not change ---------------------------------------------------------

def artist_state(own):
    """Everything of the artist's that a picture could disturb."""
    import hou
    state = {"frame": hou.frame(), "playing": hou.playbar.isPlaying(),
             "selection": sorted(n.path() for n in hou.selectedNodes()), "undo": list(hou.undos.undoLabels()),
             "windows": sorted(p.name() for p in hou.ui.curDesktop().paneTabs())}
    for viewer in hou.ui.curDesktop().currentPaneTabs():
        if viewer.type() != hou.paneTabType.SceneViewer:
            continue
        name = "probe viewer" if viewer.name() == own else viewer.name()
        settings = viewer.flipbookSettings()
        dialog = {}
        for read in DIALOG_READS:
            try:
                dialog[read] = str(getattr(settings, read)())
            except Exception as error:
                dialog[read] = "unreadable: %s" % type(error).__name__
        state[name + " flipbook dialog"] = dialog
        state[name + " cameras"] = [(p.name(), p.cameraPath(), p.viewTransform().asTuple()) for p in viewer.viewports()]
        state[name + " shows"] = viewer.pwd().path()
    return state


def mplay_running():
    """How many MPlay programs run. None when the system will not say."""
    command = ["tasklist", "/fo", "csv", "/nh"] if os.name == "nt" else ["ps", "-A", "-o", "comm="]
    try:
        text = subprocess.run(command, capture_output=True, text=True, timeout=20,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except Exception:
        return None
    return sum("mplay" in line.lower() for line in text.splitlines())


# -- one scene ----------------------------------------------------------------------

def check_scene(report, label, scene, viewer_name, viewport_name, folder):
    import hou
    like = View(viewer_name, viewport_name, "", "", (), (), 0.0, "")
    say = lambda text: "%s: %s" % (label, text)  # noqa: E731
    count = [0]

    def viewer():
        return hou.ui.curDesktop().findPaneTab(viewer_name)

    def port():
        return next(p for p in viewer().viewports() if p.name() == viewport_name)

    def shoot():
        count[0] += 1
        shot = sight.take(folder, "%s-%02d" % (label, count[0]), like=like)
        if shot.why:
            raise RuntimeError(shot.why)
        return shot

    quietly(lambda: viewer().setPwd(scene["pwd"]))
    time.sleep(1.0)
    quietly(lambda: port().frameAll())
    time.sleep(4.0)    # textures and shaders load

    def renderer():
        info = main_thread(lambda: {"shows_solaris": viewer().isViewingSceneGraph(),
                                    "current": viewer().currentHydraRenderer(), "all": list(viewer().hydraRenderers())})
        report.add("INFO", say("renderer names"), info)
        if info["shows_solaris"]:
            report.add(info["current"].strip().lower() in sight.VIEWPORT_RENDERERS, say("sight accepts this renderer"),
                       info["current"])
    report.guarded(say("renderer names"), renderer)

    first = report.guarded(say("takes a picture"), shoot)
    if first is None:
        return
    base, about = pixels(first.path)
    report.add("INFO", say("picture file"), about)
    report.add(about["channel_type"] in ("half", "float") and about["file_type"] == "openexr", say("16-bit EXR"),
               "%(file_type)s %(channel_type)s" % about)
    report.add(max(about["size"]) <= sight.LONGEST_SIDE, say("size"), about["size"])
    report.add(float(base.max()) > 0.0, say("the picture is not black"), "brightest %.4f" % base.max())
    unread = [k for k, v in first.view.display if v == sight.UNREADABLE]
    report.add(not unread, say("every display choice was readable"), unread)
    report.add("INFO", say("view"), {"shown": first.view.shown, "size": first.view.size, "camera": first.view.camera,
                                     "display": dict(first.view.display)})

    def steady():
        frames = []
        watch = lambda event, frame: frames.append((str(event), frame))  # noqa: E731
        main_thread(lambda: hou.playbar.addEventCallback(watch))
        kept = main_thread(hou.selectedNodes)
        mplay = mplay_running()
        rows, changed, reasons = [], {}, set()
        try:
            for turn in range(PICTURES):
                def pick(turn=turn):
                    hou.clearAllSelected()
                    scene["select"][turn % 2].setSelected(True)
                quietly(pick)
                before = main_thread(lambda: artist_state(viewer_name))
                shot = shoot()
                after = main_thread(lambda: artist_state(viewer_name))
                changed.update({k: [before[k], after.get(k)] for k in before if before[k] != after.get(k)})
                reasons.add(sight.comparable(first.view, shot.view))
                rows.append(dict(difference(base, pixels(shot.path)[0]), ms=round(shot.took_ms, 1)))
        finally:
            main_thread(lambda: hou.playbar.removeEventCallback(watch))

            def put_back():
                hou.clearAllSelected()
                for node in kept:
                    node.setSelected(True)
            quietly(put_back)
        report.add("INFO", say("%d pictures of an unchanged scene, selection alternating" % PICTURES), rows)
        report.add(max(r["max"] for r in rows) <= SAME, say("nothing changed, so no pixel did"),
                   "largest difference %.6f" % max(r["max"] for r in rows))
        slowest = max(r["ms"] for r in rows)
        report.add(slowest <= SLOW_MS, say("time on the main thread"), "slowest %.0f ms" % slowest)
        report.add(reasons == {""}, say("the views count as the same"), sorted(reasons))
        report.add(not changed, say("selection, camera, frame, dialog, undo list and windows unchanged"), changed)
        report.add(not frames, say("the timeline did not move"), frames[:10])
        now = mplay_running()
        report.add("INFO" if None in (mplay, now) else now <= mplay, say("MPlay did not open"), [mplay, now])
    report.guarded(say("steady pictures"), steady)

    def light():
        was = main_thread(scene["light"].eval)
        start = pixels(shoot().path)[0]
        quietly(lambda: scene["light"].set(scene["brighter"]))
        begun, shots = time.perf_counter(), {}
        for wait in (0.0, 0.5, 2.0):
            time.sleep(max(0.0, begun + wait - time.perf_counter()))
            shots[wait] = pixels(shoot().path)[0]
        quietly(lambda: scene["light"].set(was))
        moved = {str(w): difference(start, p) for w, p in shots.items()}
        left = {str(w): difference(shots[2.0], shots[w]) for w in (0.0, 0.5)}
        report.add(moved["2.0"]["max"] > SAME, say("a brighter light shows"), {"from_the_start": moved})
        report.add("INFO", say("how settled it was at 0 and 0.5 s, against 2 s"), left)
        time.sleep(2.0)
    report.guarded(say("light change"), light)

    def origin():
        import numpy
        quietly(scene["corner_off"])
        time.sleep(1.0)
        without = pixels(shoot().path)[0]
        quietly(scene["corner_on"])
        time.sleep(1.0)
        shot = shoot()
        gap = numpy.abs(pixels(shot.path)[0] - without).max(axis=2)
        # A shadow or a bounce is fainter than the box itself.
        ys, xs = numpy.nonzero(gap > max(SAME, float(gap.max()) * 0.5))
        if not len(xs):
            raise RuntimeError("the corner box is not in the picture")
        height, width = gap.shape
        point = ((float(numpy.median(xs)) + .5) / width, (float(numpy.median(ys)) + .5) / height)
        found = {}
        for size_from in ("resolutionInPixels", "size"):
            for corner in ("bottom-left", "top-left"):
                def look(corner=corner, size_from=size_from):
                    side = port().resolutionInPixels() if size_from == "resolutionInPixels" else port().size()[2:]
                    x, y = sight._pixel(point, tuple(int(n) for n in side), corner)
                    if viewer().isViewingSceneGraph():
                        return viewer().locateSceneGraphPrim(x, y)[1]
                    node = port().queryNodeAtPixel(x, y)
                    return node.path() if node is not None else ""
                found["%s, %s" % (corner, size_from)] = main_thread(look)
        report.add("INFO", say("corner box, by pixel origin and size"), {"point_from_top": point, "found": found})
        hits = {c for c in ("bottom-left", "top-left")
                if found[c + ", resolutionInPixels"].startswith(scene["corner"])}
        report.add(hits == {sight.PIXEL_ORIGIN}, say("PIXEL_ORIGIN is right"), sorted(hits))
        report.add(sight.names_at(shot.view, [point])[0].startswith(scene["corner"]), say("names_at finds the box"))

        points = [((i % 6 + .5) / 6, (i // 6 + .5) / 3) for i in range(sight.MAX_POINTS)]
        begun = time.perf_counter()
        names = sight.names_at(shot.view, points)
        report.add("INFO", say("%d names" % len(points)),
                   {"ms": round((time.perf_counter() - begun) * 1000, 1), "names": names})
        report.add(sight.shows(shot.view, (scene["feeds"],)) is True, say("a chair part feeds the view"))
    report.guarded(say("pixel origin"), origin)


# -- the run -------------------------------------------------------------------------

def run():
    import hou
    report, folder = Report(), tempfile.mkdtemp(prefix="sight_probe_")
    made = {}

    def set_up():
        made["selected"] = hou.selectedNodes()
        made["dirty"] = hou.hipFile.hasUnsavedChanges()
        made["root"] = hou.node("/obj").createNode("subnet", "sight_probe")
        for child in made["root"].children():
            child.destroy()
        viewer = hou.ui.curDesktop().createFloatingPaneTab(hou.paneTabType.SceneViewer, size=(1100, 750), immediate=True)
        made["viewer"] = viewer
        viewer.setViewportLayout(hou.geometryViewportLayout.Single)
        viewer.setPin(True)
        return viewer.name(), viewer.selectedViewport().name()

    try:
        report.add("INFO", "Houdini", main_thread(hou.applicationVersionString))
        names = report.guarded("set up", lambda: quietly(set_up))
        if names:
            listed = main_thread(lambda: [t.name() for t in hou.ui.curDesktop().currentPaneTabs()])
            report.add(names[0] in listed, "a floating viewer is in the desktop's list", listed)
            for label, build in (("solaris", build_solaris), ("objects", build_objects)):
                scene = report.guarded(label + ": build", lambda: quietly(lambda: build(made["root"], folder)))
                if scene:
                    if label == "solaris":
                        report.guarded("use Houdini's viewport", lambda: quietly(lambda: use_viewport(made["viewer"], scene)))
                    report.guarded(label, lambda: check_scene(report, label, scene, *names, folder))
    finally:
        def clean_up():
            for key, remove in (("viewer", "close"), ("root", "destroy")):
                if key in made:
                    report.guarded("clean up", getattr(made[key], remove))
            hou.clearAllSelected()
            for node in made.get("selected", ()):
                node.setSelected(True)
        report.guarded("clean up", lambda: quietly(clean_up))
        report.add(report.guarded("clean up", lambda: main_thread(lambda: hou.node("/obj/sight_probe") is None)) is True,
                   "the test network is gone")
        report.add("INFO", "scene file", "never saved. Houdini may still mark it as changed; before the probe it was %s."
                   % ("changed" if made.get("dirty") else "unchanged"))
        out = os.path.join(folder, "sight_capture_probe.json")
        with open(out, "w", encoding="utf-8") as handle:
            json.dump(report.rows, handle, indent=1, default=str)
        failed = [r["check"] for r in report.rows if r["verdict"] == "FAIL"]
        print("\n%d failed%s\nReport and pictures: %s" % (len(failed), ": " + "; ".join(failed) if failed else "", out))
    return report.rows


def use_viewport(viewer, scene):
    """The probe's own viewer only: a new one may open on Karma."""
    viewer.setPwd(scene["pwd"])
    if viewer.currentHydraRenderer().strip().lower() not in sight.VIEWPORT_RENDERERS:
        name = next((n for n in viewer.hydraRenderers() if n.strip().lower() in sight.VIEWPORT_RENDERERS), None)
        if name is None:
            raise RuntimeError("no renderer sight accepts, among %s" % (viewer.hydraRenderers(),))
        viewer.setHydraRenderer(name)


if __name__ == "__main__":
    try:
        import hou as _hou
    except ImportError:
        sys.exit("Run this inside Houdini's own window. The first lines of the file say how.")
    if not _hou.isUIAvailable():
        sys.exit("Run this inside Houdini's own window, not hython.")
    threading.Thread(target=run, name="sight_probe", daemon=True).start()
