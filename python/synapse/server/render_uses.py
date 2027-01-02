"""What a Solaris render would use now, in one line for the model: camera, size, samples, engine, picture, frames, lights.

"What size does it render at, and through which camera?" sent a small model to one node, and it answered half. Those
values sit in up to four places (the render node, the settings node, the USD stage, the timeline), so code reads them
together. Nothing cooks: a stage that Houdini doesn't hold is not asked for, and the nodes' own settings are given.
On Houdini's main thread; ``hou`` is passed in.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List

from ..dive import walk
from ..shot import source

_log = logging.getLogger(__name__)
SETTINGS_NODES = {"karmarendersettings", "karmarenderproperties", "karma", "rendersettings", "rendersettingsedit"}
#: Render nodes told when the scene has several; nodes looked at upstream; prims looked at for lights; lights named.
MOST_RENDERS, MOST_NODES, MOST_PRIMS, MOST_LIGHTS = 2, 200, 20_000, 6
_FROM_NODE = (("engine", "engine", "engine %s"), ("pathtracedsamples", "samples", "%s path traced samples"),
              ("samplesperpixel", "primary", "%s primary samples"), ("denoiser", "denoiser", "denoiser %s"),
              ("enablemblur", "blur", "motion blur %s"))


def line(hou: Any, request: str = "", network: str = "") -> str:
    """The line, or "" when the scene has nothing that renders a stage."""
    found = source.find(hou)
    names = [found.node] if found.source else sorted(found.choose, key=lambda p: (not _named(p, request), p))
    if any(_named(p, request) for p in found.choose):
        names = [p for p in names if _named(p, request)]
    told = []
    for name in names[:MOST_RENDERS]:
        one = source.find(hou, name)
        if one.source:
            told.append("A render from %s would use: %s" % (name, _values(hou, one)))
    if not told and not found.choose:
        shown = _shown(hou, network)
        if shown is not None:
            said = _values(hou, source.Source(source=shown.path(), frame=float(hou.frame())))
            if said:
                told.append("There is no render node. A render of %s would use: %s" % (shown.path(), said))
    more = len(names) - MOST_RENDERS
    return ". ".join(told) + (". %d more render nodes are not listed" % more if told and more > 0 else "")


def _named(path: str, request: str) -> bool:
    return path.rsplit("/", 1)[-1].lower() in (request or "").lower()


def _shown(hou, network) -> Any:
    node = walk.ask(hou, "node", None, network) if network else None
    if node is None or str(walk.ask(walk.ask(node, "childTypeCategory"), "name", "")) != "Lop":
        node = walk.ask(hou, "node", None, "/stage")
    return walk.ask(node, "displayNode") if node is not None else None


def _values(hou, one) -> str:
    fed = hou.node(one.source)
    render = hou.node(one.node) if one.node else None
    held = walk.cooked(fed) or walk.held_below(fed)
    settings = _settings_node(fed)
    usd = _part(lambda: _from_stage(fed, one), {}) if held else {}
    out: List[str] = []
    camera, size, picture = one.camera or usd.get("camera", ""), usd.get("size", ""), usd.get("picture", "")
    if settings is not None:
        camera, picture = camera or _text(settings, "camera"), picture or _text(settings, "picture")
        size = size or _size(settings)
    if render is not None:
        picture = _text(render, "outputimage") or picture
    if camera:
        out.append("camera " + camera)
    if size:
        out.append(size)
    for parm, _key, words in _FROM_NODE if settings is not None else ():
        value = _text(settings, parm)
        if value:
            out.append(words % ({"0": "off", "1": "on"}.get(value, value) if parm == "enablemblur" else value))
    if picture:
        out.append("picture " + picture)
    if render is not None:
        out.append(_part(lambda: _frames(hou, render), ""))
    if "lights" in usd:
        out.append(usd["lights"])
    if out and settings is not None:
        out.append("set on %s" % settings.path())
    if out and not held:
        out.append("read from the nodes, because the stage has not cooked")
    return ", ".join(o for o in out if o)


def _part(read: Callable[[], Any], without: Any) -> Any:
    """One part that can't be read leaves the others standing, and is told in the log."""
    try:
        return read()
    except Exception:  # noqa: BLE001 -- hou and pxr raise many kinds
        _log.warning("a part of what a render uses was not read", exc_info=True)
        return without


def _text(node, name) -> str:
    parm = node.parm(name)
    return str(walk.ask(parm, "evalAsString", "") or "").strip() if parm is not None else ""


def _size(settings) -> str:
    wide, high = _text(settings, "resolutionx"), _text(settings, "resolutiony")
    if not wide:
        return ""
    if _text(settings, "res_mode") == "autoheight":
        return "%s pixels wide, the height follows the camera" % wide
    return "%s x %s pixels" % (wide, high) if high else ""


def _settings_node(node) -> Any:
    """The nearest one upstream: it has the last word. Of a Switch only the picked branch counts."""
    todo, seen = [node], set()
    while todo and len(seen) < MOST_NODES:
        here = todo.pop(0)
        if here.path() in seen:
            continue
        seen.add(here.path())
        if walk.type_name(here) in SETTINGS_NODES and not walk.bypassed(here):
            return here
        picked = walk.chosen_input(here)
        todo += [f.node for f in walk.inputs(here)
                 if f.node is not None and (picked is None or picked.index in (None, f.index))]
    return None


def render_settings(stage, path: str = ""):
    """The render settings prim a render of this stage uses: the named one, the stage's own, or the only one."""
    from pxr import Usd, UsdRender

    named = stage.GetPrimAtPath(path) if path.startswith("/") else None
    made = UsdRender.Settings(named) if named else UsdRender.Settings.GetStageRenderSettings(stage)
    if not made:
        under = stage.GetPrimAtPath("/Render")
        there = [p for p in Usd.PrimRange(under) if p.IsA(UsdRender.Settings)] if under else []
        made = UsdRender.Settings(there[0]) if len(there) == 1 else None
    return made


def _from_stage(node, one) -> Dict[str, str]:
    from pxr import UsdLux, UsdRender

    stage = walk.ask(node, "stage")
    if not stage:
        return {}
    out: Dict[str, str] = {}
    made = render_settings(stage, one.settings)
    if made:
        products = [UsdRender.Product(p) for p in map(stage.GetPrimAtPath, made.GetProductsRel().GetForwardedTargets()) if p]
        for owner in products[:1] + [made]:             # a product has the last word
            camera, size = owner.GetCameraRel().GetForwardedTargets(), owner.GetResolutionAttr()
            if camera and "camera" not in out:
                out["camera"] = str(camera[0])
            if size and size.HasAuthoredValue() and "size" not in out:
                out["size"] = "%d x %d pixels" % tuple(size.Get(one.frame))
        if products:
            out["picture"] = str(products[0].GetProductNameAttr().Get(one.frame) or "")
    lights: List[str] = []
    for count, prim in enumerate(stage.Traverse()):     # only what is active and loaded: what is off lights nothing
        if count >= MOST_PRIMS:
            return out
        if prim.HasAPI(UsdLux.LightAPI) and _seen(prim):
            lights.append(str(prim.GetPath()))
    out["lights"] = "%d %s%s" % (len(lights), "light" if len(lights) == 1 else "lights",
                                 " (%s%s)" % (", ".join(lights[:MOST_LIGHTS]), ", ..." if len(lights) > MOST_LIGHTS else "")
                                 if lights else "")
    return out


def _seen(prim) -> bool:
    from pxr import UsdGeom
    return UsdGeom.Imageable(prim).ComputeVisibility() != UsdGeom.Tokens.invisible


def _frames(hou, render) -> str:
    how = render.parm("trange")
    if how is None or walk.token(how) in ("", "0", "off"):
        return "frame %g" % hou.frame()
    # The slice is on a list: Houdini's ParmTuple takes one whole number, and raises at a slice.
    ends = [walk.ask(parm, "eval") for parm in render.parmTuple("f") or ()][:2]
    return "frames %g to %g" % tuple(ends) if len(ends) == 2 and None not in ends else ""
