"""Keeps this session's renders and compares each new one with the last like it.

"Like it" means the same scene file, render node, camera, camera position and lens,
frame, size and render settings. Each is read, from the render's own result, its file or the scene. When
one cannot be read there is no comparison, never a guess. No render is started.
"""
from __future__ import annotations

import atexit
import hashlib
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, fields
from pathlib import Path

from . import last, settings as switch, words
from .contract import UNCLEAR, Finding, SightNote

logger = logging.getLogger(__name__)

MAX_RENDERS = 6
MAX_BYTES = 2 * 1024 ** 3
READ_TIMEOUT = 3.0        # for Houdini's main thread; busy means no comparison
COMPARE_TIMEOUT = 60.0
MAX_PRIMS = 500

# Where and when, not how: these may differ between two renders worth comparing.
# Focus and exposure are left out: they change the picture, not what is in it.
_LENS = ("projection", "focalLength", "horizontalAperture", "verticalAperture",
         "horizontalApertureOffset", "verticalApertureOffset")
_OBJ_LENS = ("projection", "focal", "aperture", "aspect", "winx", "winy", "winsizex", "winsizey")
# The node's source is left out because a prompt that adds a node moves it.
_NOT_SETTINGS = {"outputimage", "picture", "lopoutput", "savetodirectory_directory", "loppath",
                 "trange", "f1", "f2", "f3"}
_NOT_USD_SETTINGS = {"productName"}


@dataclass(frozen=True)
class Key:
    """Two renders are compared only when all of this is the same."""

    scene: str
    node: str
    camera: str
    view: str                 # where the camera stood, and its lens
    frame: int
    size: tuple
    settings: str


@dataclass(frozen=True)
class Kept:
    key: Key
    path: str
    size: int
    label: str                # "beauty.0001.exr from 2:32 PM"


# -- what the render was -----------------------------------------------------

def facts(body: dict, read: Callable[[str, int], dict] | None = None) -> dict | None:
    """What identifies a finished render, from its result ``body`` and a short
    main-thread read. Call it right after the render, before the scene moves on."""
    try:
        node, product = body.get("rop"), body.get("output_file")
        manifest = json.loads(Path(body["retina"]["manifest_path"]).read_text(encoding="utf-8"))
        first, last = manifest["frame_range"]
        if not node or manifest.get("rop") != node or first != last or type(first) is not int:
            return None
        found = (read or _read_scene)(node, first)
        return {"product": product, "stamp": _stamp(product), "time": time.time(), "node": node, "frame": first,
                **{k: found.get(k) for k in ("scene", "camera", "view", "settings")}}
    except Exception as exc:  # noqa: BLE001 -- no facts, so no comparison
        logger.info("this render will not be compared with the next one: %s", exc)
        return None


def make_key(known: dict, size) -> Key | None:
    """None when any part is missing."""
    values = {**known, "size": tuple(size or ())}
    parts = {f.name: values.get(f.name) for f in fields(Key)}
    if any(v is None or v == "" or v == () for v in parts.values()):
        return None
    return Key(**parts)


def _read_scene(node_path: str, frame: int) -> dict:
    import hou

    from ..server.main_thread import run_on_main
    return run_on_main(lambda: read_scene(hou, node_path, frame), timeout=READ_TIMEOUT,
                       record_stall=False, label="sight_render_facts")


def read_scene(hou, node_path: str, frame: int) -> dict:
    """Scene file, camera, its view and a digest of the render settings. Never cooks a stage."""
    node = hou.node(node_path)
    # An unsaved scene has no name that tells it from the next unsaved one.
    scene = "" if hou.hipFile.isNewFile() else hou.hipFile.path()
    authored = {p.name(): str(p.rawValue()) for p in node.parms() if p.name() not in _NOT_SETTINGS}
    camera, view, on_stage = "", "", None
    source = _stage_node(hou, node)
    if source is None:
        camera = _text(node, "camera")
        view = _obj_view(hou, hou.node(camera), frame)
    elif source.needsToCook() is False:
        stage = source.stage()
        on_stage = _usd_settings(stage, frame)
        camera = _text(node, "override_camera") or _usd_camera(stage, _text(node, "rendersettings"))
        view = _usd_view(stage.GetPrimAtPath(camera), frame) if camera else ""
    if source is not None and on_stage is None:
        return {"scene": scene, "camera": camera, "view": view, "settings": ""}
    digest = hashlib.sha256(json.dumps([node.type().name(), authored, on_stage], sort_keys=True).encode("utf-8"))
    return {"scene": scene, "camera": camera, "view": view, "settings": digest.hexdigest()}


def _stage_node(hou, node):
    """The LOP a render reads from, or None for a render node that uses no stage."""
    parm = node.parm("loppath")
    if parm is not None and parm.evalAsString():
        source = hou.node(parm.evalAsString()) or node.node(parm.evalAsString())
        if source is None:
            raise ValueError("the render node's LOP path was not found")
        return source
    if node.type().category().name() == "Lop":
        inputs = [n for n in node.inputs() if n is not None]
        return inputs[0] if inputs else node
    if parm is not None:
        raise ValueError("the render node names no LOP")
    return None


def _text(node, name: str) -> str:
    parm = node.parm(name)
    return parm.evalAsString().strip() if parm is not None else ""


def _usd_camera(stage, settings_path: str) -> str:
    path = settings_path or stage.GetMetadata("renderSettingsPrimPath")
    if path:
        prim = stage.GetPrimAtPath(str(path))
    else:
        found = [p for p in _under(stage.GetPrimAtPath("/Render")) if p.GetTypeName() == "RenderSettings"]
        prim = found[0] if len(found) == 1 else None
    targets = prim.GetRelationship("camera").GetTargets() if prim else []
    return str(targets[0]) if len(targets) == 1 else ""


def _usd_view(prim, frame: int) -> str:
    """The camera's place in the world and its lens, or "" when it is not there."""
    if not prim:
        return ""
    lens = [str(prim.GetAttribute(name).Get(frame)) for name in _LENS]
    return " ".join([_world(prim, frame), *lens])


def _world(prim, frame: int) -> str:
    from pxr import UsdGeom
    return _numbers(v for row in UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(frame) for v in row)


def _obj_view(hou, camera, frame: int) -> str:
    if camera is None:
        return ""
    place = _numbers(camera.worldTransformAtTime(hou.frameToTime(frame)).asTuple())
    lens = [str(camera.parm(name).evalAtFrame(frame)) for name in _OBJ_LENS if camera.parm(name) is not None]
    return " ".join([place, *lens])


def _numbers(values) -> str:
    return " ".join("%.6g" % v for v in values)       # rounding in the scene is not a move


def _usd_settings(stage, frame: int) -> dict | None:
    """Every value under /Render, or None when there is nothing or too much."""
    out = {}
    for count, prim in enumerate(_under(stage.GetPrimAtPath("/Render"))):
        if count >= MAX_PRIMS:
            return None
        path = str(prim.GetPath())
        for attr in prim.GetAttributes():
            if attr.GetName() not in _NOT_USD_SETTINGS:
                out[path + "." + attr.GetName()] = str(attr.Get(frame))
        for rel in prim.GetRelationships():
            out[path + "." + rel.GetName()] = [str(t) for t in rel.GetTargets()]
    return out or None


def _under(prim):
    todo = [prim] if prim else []
    while todo:
        prim = todo.pop()
        yield prim
        todo.extend(prim.GetChildren())


# -- the store ---------------------------------------------------------------

class RenderStore:
    """The newest renders of this session, in a private temp folder."""

    def __init__(self, max_renders: int = MAX_RENDERS, max_bytes: int = MAX_BYTES):
        self.max_renders, self.max_bytes = max_renders, max_bytes
        self._lock = threading.Lock()
        self._kept: list = []         # oldest first
        self._folder = ""
        self._count = 0

    def look(self, known: dict | None, compare=None, size_of=None) -> tuple:
        """Keep this render and compare it with the last one like it. The lines
        to show, or () when there is nothing to compare. Not for the main thread."""
        if not known:
            return ()
        with self._lock:
            kept = self._keep(known, size_of or _exr_size)
            if kept is None:
                return ()
            earlier = next((k for k in reversed(self._kept) if k.key == kept.key), None)
            self._kept.append(kept)
            self._trim(spare=(kept, earlier))
            try:
                # Asked after the copy, which can take a while: no worker once sight is off.
                if earlier is None or switch.called_off():
                    return ()
                finding = self._compare(compare, earlier, kept)
                lines = words.render_lines(finding, earlier.label)
                last.remember(SightNote(finding.status, lines, finding.picture))
                return lines
            finally:
                self._trim(spare=(kept,))

    def _keep(self, known, size_of) -> Kept | None:
        product = known["product"]
        size = known["stamp"][0]
        if size > self.max_bytes:
            logger.info("the render is too large to keep for comparison")
            return None
        if not self._folder or not os.path.isdir(self._folder):
            self._kept = []
            self._folder = tempfile.mkdtemp(prefix="synapse-renders-")
            atexit.register(shutil.rmtree, self._folder, True)
        self._count += 1
        path = os.path.join(self._folder, "render%d%s" % (self._count, os.path.splitext(product)[1].lower()))
        key = None
        try:
            shutil.copyfile(product, path)
            # A newer render may have replaced the file since these facts were read.
            if _stamp(product) == known["stamp"]:
                key = make_key(known, size_of(path))
        finally:
            if key is None:
                _delete(path)
        if key is None:
            return None
        return Kept(key, path, size, "%s from %s" % (os.path.basename(product), _clock_time(known["time"])))

    def _compare(self, compare, earlier, kept) -> Finding:
        if compare is None:
            from ..host.retina_worker import run_change as compare
        try:
            return compare([earlier.path], [kept.path], roots=[self._folder], mode="render",
                           picture=os.path.join(self._folder, "comparison.png"), timeout=COMPARE_TIMEOUT)
        except Exception:  # noqa: BLE001 -- "could not tell" is the answer
            logger.warning("the render could not be compared", exc_info=True)
            return Finding(UNCLEAR, "the comparison stopped early because of a problem in SYNAPSE")

    def _trim(self, spare) -> None:
        def over():
            return len(self._kept) > self.max_renders or sum(k.size for k in self._kept) > self.max_bytes
        for old in [k for k in self._kept if k not in spare]:
            if not over():
                break
            self._kept.remove(old)
            _delete(old.path)


_store = RenderStore()


def look(known: dict | None) -> tuple:
    """Lines about this render against the last one like it, or ()."""
    return _store.look(known)


def _stamp(path) -> tuple:
    stat = os.stat(path)
    return stat.st_size, stat.st_mtime_ns


def _delete(path) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.warning("an earlier render's copy was not deleted: %s", exc)


def _clock_time(seconds: float) -> str:
    return time.strftime("%I:%M %p", time.localtime(seconds)).lstrip("0")


def _exr_size(path) -> tuple:
    """Width and height from the file's own header: what was rendered, not asked for."""
    try:
        from retina.exr_header import read_exr_header
    except ImportError:             # retina/ sits beside python/, which is all Houdini adds
        root = str(Path(__file__).resolve().parents[3])
        if root not in sys.path:
            sys.path.insert(0, root)
        from retina.exr_header import read_exr_header
    return tuple(read_exr_header(path).parts[0].resolution or ())
