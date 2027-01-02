"""Stand-ins a render would draw or lose, read from USD alone. No Houdini, no scene edits.

A final render holds full objects only. These marks are readable, so they are refused:
a box or cards drawn in place of a model, a proxy with no render version, a variant
named as a proxy, and parts that the scene left out of the stage it hands over.
Loading and unloading in Houdini's Scene Graph Tree changes the viewport alone and is
not looked at. A box modelled as ordinary geometry carries no mark: nothing here can see it.
"""
from __future__ import annotations

BLIND_SPOT = ("A box modelled as ordinary geometry carries no mark in the file, "
              "so this check can't see one.")
_PROXY_VARIANTS = {"proxy", "proxies", "standin", "stand_in", "bbox", "boundingbox", "bounding_box"}


def _hidden(prim, time):
    from pxr import UsdGeom
    imageable = UsdGeom.Imageable(prim)
    return bool(imageable) and imageable.ComputeVisibility(time) == UsdGeom.Tokens.invisible


def _draw_mode(prim):
    """The box, cards or axes drawn in place of this model, or None."""
    from pxr import Kind, Usd, UsdGeom
    if not prim.IsModel():
        return None
    applied = UsdGeom.ModelAPI(prim).GetModelApplyDrawModeAttr()
    if applied and applied.HasAuthoredValue():
        applies = bool(applied.Get())
    else:
        applies = Kind.Registry.IsA(Usd.ModelAPI(prim).GetKind(), Kind.Tokens.component)
    mode = UsdGeom.ModelAPI(prim).ComputeModelDrawMode()
    return str(mode) if applies and mode not in ("default", "inherited", "") else None


def _owner(prim):
    """The object a proxy belongs to: its component, else the group right above it."""
    from pxr import Kind, Usd
    above = prim.GetParent()
    parent = above
    while above and not above.IsPseudoRoot():
        kind = Usd.ModelAPI(above).GetKind()
        if Kind.Registry.IsA(kind, Kind.Tokens.component) or kind == Kind.Tokens.subcomponent:
            return above
        above = above.GetParent()
    if parent and not parent.IsPseudoRoot() and not Usd.ModelAPI(parent).IsGroup():
        return parent
    return prim


def drawn(stage, time):
    """``[{"path", "why"}]`` for stand-ins in the exported file that a picture would show or miss."""
    from pxr import Usd, UsdGeom
    found, proxies, paired = [], [], set()
    walk = iter(Usd.PrimRange.Stage(stage, Usd.TraverseInstanceProxies(Usd.PrimDefaultPredicate)))
    for prim in walk:
        if _hidden(prim, time):
            walk.PruneChildren()
            continue
        imageable = UsdGeom.Imageable(prim)
        purpose = imageable.ComputePurpose() if imageable else UsdGeom.Tokens.default_
        if purpose == UsdGeom.Tokens.proxy:
            proxies.append(prim)
            walk.PruneChildren()
            continue
        if purpose == UsdGeom.Tokens.guide:
            continue
        link = imageable.GetProxyPrimRel() if imageable else None
        if link:
            paired.update(link.GetForwardedTargets())
        mode = _draw_mode(prim)
        if mode:
            what = {"bounds": "drawn as a box", "cards": "drawn as cards", "origin": "drawn as axes only"}
            found.append({"path": str(prim.GetPath()), "why": what.get(mode, "drawn as " + mode)})
            walk.PruneChildren()
    predicate = Usd.TraverseInstanceProxies(Usd.PrimDefaultPredicate)
    for proxy in proxies:
        shapes = [p for p in Usd.PrimRange(proxy, predicate) if p.IsA(UsdGeom.Gprim) or p.IsA(UsdGeom.PointInstancer)]
        if not shapes or paired & {proxy.GetPath(), *(p.GetPath() for p in shapes)}:
            continue
        for prim in Usd.PrimRange(_owner(proxy), predicate):
            if ((prim.IsA(UsdGeom.Gprim) or prim.IsA(UsdGeom.PointInstancer)) and not _hidden(prim, time)
                    and UsdGeom.Imageable(prim).ComputePurpose() in (UsdGeom.Tokens.default_, UsdGeom.Tokens.render)):
                break
        else:
            found.append({"path": str(proxy.GetPath()), "why": "a proxy with no render version"})
    return found


def left_out(stage, time):
    """``[{"path", "why"}]`` for parts the scene's own stage leaves out or switches to a proxy.

    Read before the export: flattening drops both marks without a word.
    """
    from pxr import Usd
    found = []
    mask = stage.GetPopulationMask()
    if not mask.IsEmpty() and "/" not in {str(p) for p in mask.GetPaths()}:
        kept = ", ".join(str(p) for p in mask.GetPaths()[:3])
        found.append({"path": "/", "why": "the stage holds only part of the scene (" + kept + ")"})
    for layer in stage.GetMutedLayers():
        found.append({"path": str(layer), "why": "a layer the stage mutes"})
    walk = iter(Usd.PrimRange.Stage(
        stage, Usd.PrimIsActive & Usd.PrimIsDefined & ~Usd.PrimIsAbstract))
    for prim in walk:
        if _hidden(prim, time):
            walk.PruneChildren()
            continue
        if prim.HasAuthoredPayloads() and not prim.IsLoaded():
            found.append({"path": str(prim.GetPath()), "why": "left out by the stage's load settings"})
            walk.PruneChildren()
            continue
        sets = prim.GetVariantSets()
        for name in sets.GetNames():
            picked = sets.GetVariantSelection(name)
            if picked.lower().replace("-", "_") in _PROXY_VARIANTS:
                found.append({"path": str(prim.GetPath()), "why": "switched to its {} variant \"{}\"".format(name, picked)})
    return found


def listed(found, most=5):
    """The objects by name, for one sentence."""
    unique = list({(f["path"], f["why"]): f for f in found}.values())
    more = " and {} more".format(len(unique) - most) if len(unique) > most else ""
    return "; ".join("{} ({})".format(f["path"], f["why"]) for f in unique[:most]) + more


def refusal(found, frame):
    return ("This final render was not prepared: at frame {} it would hold stand-ins, and a final render "
            "holds none. {}. Switch these objects to their full version, save the scene and prepare it again. "
            "A render marked as a preview may keep them.".format(frame, listed(found)))
