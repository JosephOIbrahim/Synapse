"""Read the scene for a recipe turn. Read-only: nothing here writes to Houdini.

``scene_facts``       what a recipe may know before it plans
``judge``             each check of a plan, against the scene as it is now
``snapshot``/``diff`` what a turn without a recipe changed, without cooking

``hou`` is passed in and ``pxr`` is imported when a stage is read, so the module
loads anywhere. Runs on Houdini's main thread, like the engine. Anything that
cannot be read is unknown, and unknown is never reported as met or as "none".
"""
from __future__ import annotations

import logging
import math
import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Mapping

from .contract import (MET, NOT_MET, UNKNOWN, BuildPlan, Change, CheckResult, NodeFact,
                       PrimFact, SceneFacts)

logger = logging.getLogger(__name__)

#: Prims walked before a read gives up. A partial walk is never returned.
MAX_PRIMS = 10_000
#: Names listed in one ``found`` before "and N more".
NAMED = 4
_FOUND_CHARS = 90
_ORDINALS = ("first", "second", "third", "fourth", "fifth")
#: The text an animated parm holds between two keys.
_CURVE = re.compile(r"\s*(bezier|constant|cubic|ease|easein|easeinp|easeout|easeoutp|easep|linear|match|matchin"
                    r"|matchout|qlinear|quintic|raw|spline|vmatch|vmatchin|vmatchout)\s*\(\s*\)\s*$")
_UI_PARMS = ("FolderSet", "Folder", "Button", "Label", "Separator")


class _Unreadable(Exception):
    """No evidence either way. The text is shown to the artist."""


# -- small shared reads ------------------------------------------------------

def _quote(text: Any) -> str:
    """Scene text inside our own sentence: one line, clipped, quotes kept ours."""
    flat = " ".join(str(text).split()).replace('"', "'")
    return '"%s"' % (flat if len(flat) <= _FOUND_CHARS else flat[:_FOUND_CHARS - 1] + "…")


def _two(now, was) -> tuple[str, str]:
    """Two different values, each short, and never clipped to the same words."""
    if now is None or was is None:
        return tuple("at its default" if v is None else _quote(v) for v in (now, was))
    if _quote(now) == _quote(was):
        same = 0
        for a, b in zip(now, was):
            if a != b:
                break
            same += 1
        start = max(0, same - 20)
        now, was = ("…" + v[start:] for v in (now, was))
    return _quote(now), _quote(was)


def _names(items) -> str:
    items = [str(i) for i in items]
    more = len(items) - NAMED
    return ", ".join(items[:NAMED]) + (" and %d more" % more if more > 0 else "")


def _ordinal(index: int) -> str:
    return "%s input" % _ORDINALS[index] if 0 <= index < len(_ORDINALS) else "input %d" % (index + 1)


def _unversioned(type_name: str) -> str:
    return re.sub(r"::\d+(\.\d+)*$", "", str(type_name))


def _type_name(node) -> str:
    return str(node.type().name())


def _is_rop(node) -> bool:
    """Cooking one of these renders or writes files, so it is never cooked here."""
    return node.type().category().name() == "Driver" or _unversioned(_type_name(node)).endswith("_rop")


def _inputs(node) -> dict:
    from ..server.solaris_graph_plan import observed_inputs
    return observed_inputs(node)


def _display(parent) -> tuple[str | None, bool]:
    from ..server.solaris_graph_plan import observed_display
    return observed_display(parent)


def _stage(node):
    if _is_rop(node):
        raise _Unreadable("%s is a render node, and reading its stage could start a render" % node.path())
    stage = node.stage()
    if stage is None:
        raise _Unreadable("%s has no stage to read" % node.path())
    if node.errors():     # Houdini can hand back an older or partial stage here
        raise _Unreadable("%s reports an error, so its stage was not relied on" % node.path())
    return stage


def _time(hou):
    from pxr import Usd
    try:
        return Usd.TimeCode(float(hou.frame()))
    except Exception:  # noqa: BLE001 -- no playbar: the first authored sample
        logger.debug("time", exc_info=True)
        return Usd.TimeCode.EarliestTime()


def _walk(prims):
    """The prims, or _Unreadable past the cap."""
    for count, prim in enumerate(prims):
        if count >= MAX_PRIMS:
            raise _Unreadable("more than %d prims, too many to read" % MAX_PRIMS)
        yield prim


# -- before: what a recipe may know ------------------------------------------

def scene_facts(hou, parent: str, prim_paths=(), sources=()) -> SceneFacts:
    """Read the network at ``parent`` and what its display node composes.

    ``sources`` rows carry one key beyond the contract: ``sop``, the SOP a geo
    object resolved to (its display SOP), or the SOP itself.
    """
    rows = {path: _source(hou, path) for path in sources}
    unread = {path: None for path in prim_paths}
    try:
        network = hou.node(parent)
        exists = network is not None
    except Exception:  # noqa: BLE001
        logger.debug("scene facts", exc_info=True)
        network, exists = None, False
    if network is None:
        return SceneFacts(parent=parent, parent_exists=exists, category=None, editable=None,
                          display=None, display_known=False, prim_bounds=unread, sources=rows)
    display, known = _display(network)
    nodes, listed = _node_facts(network)
    facts = dict(parent=parent, parent_exists=True, category=_category(network),
                 editable=_editable(network) if listed else None, display=display,
                 display_known=known and listed, nodes=nodes, sources=rows, prim_bounds=unread)
    if known and display is None:
        return SceneFacts(prims=(), **facts)          # read, and nothing is displayed
    if display is not None:
        facts.update(_stage_facts(hou, display, prim_paths))
    return SceneFacts(**facts)


def stage_prims(hou, parent: str) -> tuple[PrimFact, ...] | None:
    """What the display node composes, for a list to pick from. None: not readable."""
    try:
        display, known = _display(hou.node(parent))
        if not known:
            return None
        if display is None:
            return ()
        return tuple(PrimFact(str(p.GetPath()), str(p.GetTypeName()))
                     for p in _walk(_stage(hou.node(display)).Traverse()))
    except Exception:  # noqa: BLE001 -- the field can still be typed
        logger.debug("stage prims", exc_info=True)
        return None


def _category(network):
    try:
        return network.childTypeCategory().name()
    except Exception:  # noqa: BLE001
        logger.debug("category", exc_info=True)
        return None


def _editable(network):
    try:
        if network.isLockedHDA():
            return False
        return bool(network.isEditableInsideLockedHDA()) if network.isInsideLockedHDA() else True
    except Exception:  # noqa: BLE001
        logger.debug("editable", exc_info=True)
        return None


def _node_facts(network):
    try:
        children = network.children()
    except Exception:  # noqa: BLE001
        logger.debug("node facts", exc_info=True)
        return (), False
    facts = []
    for node in children:
        try:
            inputs = tuple((i, path, out) for i, (path, out) in sorted(_inputs(node).items()))
        except Exception:  # noqa: BLE001 -- the contract has no "unknown" here; (-1, "", 0) marks it
            logger.debug("node facts", exc_info=True)
            inputs = ((-1, "", 0),)
        try:
            flag = bool(node.isDisplayFlagSet())
        except Exception:  # noqa: BLE001 -- no such flag; ``display_known`` covers the network
            logger.debug("node facts", exc_info=True)
            flag = False
        facts.append(NodeFact(node.path(), _type_name(node), inputs, flag))
    return tuple(facts), True


def _stage_facts(hou, display, prim_paths) -> dict:
    out: dict = {"prims": None, "bounds": None, "up_axis": None}
    try:
        from pxr import UsdGeom
        stage = _stage(hou.node(display))
        out["up_axis"] = str(UsdGeom.GetStageUpAxis(stage)) or None
        out["prims"] = tuple(PrimFact(str(p.GetPath()), str(p.GetTypeName()))
                             for p in _walk(stage.Traverse()) if p.GetTypeName() != "HoudiniLayerInfo")
        out["bounds"] = _bounds(hou, stage.GetPseudoRoot())
        at = {p.path: UsdGeom.Xformable(stage.GetPrimAtPath(p.path)).ComputeLocalToWorldTransform(_time(hou)).ExtractTranslation()
              for p in out["prims"] if p.type == "Camera"}
        out["cameras"] = {path: tuple(float(v) for v in place) for path, place in at.items()}
    except Exception:  # noqa: BLE001 -- whatever was not reached stays None
        logger.debug("stage facts", exc_info=True)
        return out
    out["prim_bounds"] = asked = {}
    for path in prim_paths:
        try:
            prim = stage.GetPrimAtPath(path)
            asked[path] = _bounds(hou, prim) if prim else None
        except Exception:  # noqa: BLE001
            logger.debug("stage facts", exc_info=True)
            asked[path] = None
    return out


def _bounds(hou, root):
    """World (min, max) of the geometry at and under ``root``; None when empty."""
    from pxr import Gf, Usd, UsdGeom, UsdLux
    cache = UsdGeom.BBoxCache(_time(hou), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
    total = Gf.Range3d()
    prims = Usd.PrimRange(root)
    walk = iter(prims)
    for prim in _walk(walk):
        whole = prim.IsInstance() or prim.IsA(UsdGeom.PointInstancer)
        if prim.HasAPI(UsdLux.LightAPI) or not (whole or prim.IsA(UsdGeom.Boundable)):
            continue
        box = cache.ComputeWorldBound(prim).ComputeAlignedRange()
        if not box.IsEmpty():
            total.UnionWith(box)
        if whole:
            walk.PruneChildren()      # prototypes are not drawn where they sit
    if total.IsEmpty():
        return None
    low, high = tuple(total.GetMin()), tuple(total.GetMax())
    return (low, high) if all(map(math.isfinite, low + high)) else None


def _source(hou, path) -> dict:
    row: dict = {"exists": None, "category": None, "has_geometry": None, "sop": None}
    try:
        node = hou.node(path)
        row["exists"] = node is not None
        if node is None:
            return row
        row["category"] = node.type().category().name()
        if row["category"] == "Object" and _category(node) == "Sop":
            node = node.displayNode()
            if node is None:
                row["has_geometry"] = False
                return row
            row["category"] = "Sop"
        if row["category"] == "Sop":
            row["sop"] = node.path()
            geometry = node.geometry()
            if geometry is not None:
                row["has_geometry"] = any(geometry.intrinsicValue(n) > 0
                                          for n in ("pointcount", "primitivecount"))
    except Exception:  # noqa: BLE001 -- an uncookable SOP: what was read stands
        logger.debug("source", exc_info=True)
    return row


# -- after: judge a plan's checks --------------------------------------------

def judge(hou, plan: BuildPlan, paths: Mapping[str, str] | None = None) -> tuple[CheckResult, ...]:
    """One result per check, in the plan's order.

    Check paths are absolute (the contract). ``paths`` maps plan ids to built
    paths and is used only for a check that names an id instead.
    """
    look = _Look(hou, paths if isinstance(paths, Mapping) else {})
    results = []
    for check in plan.checks:
        try:
            found = getattr(look, check.kind)(**check.params)
            status = NOT_MET if found else MET
        except _Unreadable as exc:
            status, found = UNKNOWN, str(exc)
        except ImportError:
            status, found = UNKNOWN, "USD could not be loaded to read the stage"
        except Exception as exc:  # noqa: BLE001 -- no evidence is not a verdict
            logger.debug("judge", exc_info=True)
            status, found = UNKNOWN, "could not be read: %s" % _quote(str(exc) or type(exc).__name__)
        results.append(CheckResult(check, status, found or ""))
    return tuple(results)


class _Look:
    """One method per check kind: "" when met, else what the scene holds instead."""

    def __init__(self, hou, paths):
        self.hou, self.paths, self.stages = hou, paths, {}

    def _find(self, path):
        path = self.paths.get(path, path)
        return path, self.hou.node(path)

    def _at(self, at):
        path, node = self._find(at)
        if node is None:
            raise _Unreadable("%s is not in the scene, so its stage cannot be read" % path)
        if path not in self.stages:          # a failed read is kept too: one slow cook, not one per check
            try:
                self.stages[path] = _stage(node)
            except (_Unreadable, ImportError) as exc:
                self.stages[path] = exc
            except Exception as exc:  # noqa: BLE001
                logger.debug("at", exc_info=True)
                self.stages[path] = _Unreadable("the stage at %s could not be read: %s" % (
                    path, _quote(str(exc) or type(exc).__name__)))
        if isinstance(self.stages[path], Exception):
            raise self.stages[path]
        return self.stages[path]

    def _prim(self, at, path):
        """``(prim, "")``, or ``(None, what is wrong with it)``."""
        prim = self._at(at).GetPrimAtPath(path)
        if not prim:
            return None, "there is no prim at %s" % path
        if not prim.IsActive():
            return None, "%s is switched off (inactive)" % path
        if not prim.IsDefined():
            return None, "%s only has overrides, nothing defines it" % path
        return prim, ""

    def node(self, path, type):  # noqa: A002 -- the contract's param name
        path, node = self._find(path)
        if node is None:
            return "%s is not in the scene" % path
        actual = _type_name(node)
        if _unversioned(actual) != _unversioned(type):
            return "%s is a %s, not a %s" % (path, _unversioned(actual), _unversioned(type))
        return ""

    def wire(self, source, target, input):  # noqa: A002
        source, _ = self._find(source)
        target, node = self._find(target)
        if node is None:
            return "%s is not in the scene" % target
        wires = _inputs(node)
        if wires.get(input) == (source, 0):
            return ""
        where = "the %s of %s" % (_ordinal(input), target)
        if input in wires:
            held, output = wires[input]
            found = "%s holds %s" % (where, held) + (", output %d" % (output + 1) if output else "")
        else:
            found = "%s is empty" % where
        others = [i for i, wire in sorted(wires.items()) if wire == (source, 0)]
        return found + (", and %s is on the %s" % (source, _ordinal(others[0])) if others else
                        ", not %s" % source)

    def parm(self, path, parm, value):
        path, node = self._find(path)
        if node is None:
            return "%s is not in the scene" % path
        held = node.parm(parm)
        if held is None or isinstance(value, (tuple, list)):
            held = node.parmTuple(parm) or held
        if held is None:
            return "%s has no parameter %s" % (path, parm)
        if isinstance(value, str):
            actual = held.evalAsString()       # a menu's token; eval() may give its index
            if actual != value and re.search(r"[$`]", value) and held.unexpandedString() == value:
                return ""                      # "$HIP/..." landed as written
        else:
            actual = held.eval()
        return "" if _same(actual, value) else "%s on %s is %s, not %s" % (
            parm, path, _shown(actual), _shown(value))

    def display(self, path):
        path, node = self._find(path)
        if node is None:
            return "%s is not in the scene" % path
        parent = node.parent()
        holder, known = _display(parent)
        if not known:
            raise _Unreadable("the display flag in %s could not be read" % parent.path())
        if holder == path:
            return ""
        return "the display flag is on %s, not %s" % (holder, path) if holder else \
            "no node in %s has the display flag, not even %s" % (parent.path(), path)

    def no_errors(self, paths):
        broken, unread = [], []
        for path in paths:
            path, node = self._find(path)
            if node is None:
                broken.append("%s is not in the scene" % path)
                continue
            raised, rop = None, _is_rop(node)
            if not rop and node.type().category().name() in ("Lop", "Sop"):
                try:
                    node.cook(force=False)
                except Exception as exc:  # noqa: BLE001 -- errors() below says why
                    logger.debug("no errors", exc_info=True)
                    raised = exc
            errors = node.errors()
            if errors:
                broken.append("%s reports %s" % (path, _quote(errors[0])))
            elif raised is not None:
                unread.append("%s could not be cooked: %s" % (path, _quote(raised)))
            elif rop and len(paths) == 1:
                unread.append("%s was not run, so its errors are not known" % path)
        if broken:
            return "; ".join(broken[:NAMED]) + ("; and %d more" % (len(broken) - NAMED)
                                                if len(broken) > NAMED else "")
        if unread:
            raise _Unreadable(unread[0])
        return ""

    def prim(self, at, prim, type):  # noqa: A002
        found, wrong = self._prim(at, prim)
        if wrong:
            return wrong
        actual = str(found.GetTypeName())
        return "" if actual == type else "%s is %s, not %s" % (
            prim, "a " + actual if actual else "untyped", type or "untyped")

    def prim_attr(self, at, prim, attr, value):
        found, wrong = self._prim(at, prim)
        if wrong:
            return wrong
        held = found.GetAttribute(attr)
        actual = held.Get(_time(self.hou)) if held else None
        if actual is None:
            return "%s has no value for %s" % (prim, attr)
        return "" if _same(actual, value) else "%s on %s is %s, not %s" % (
            attr, prim, _shown(actual), _shown(value))

    def rel(self, at, prim, rel, target):
        found, wrong = self._prim(at, prim)
        if wrong:
            return wrong
        held = found.GetRelationship(rel)
        targets = [str(t) for t in held.GetTargets()] if held else []
        return "" if targets == [target] else "%s on %s points at %s, not %s" % (
            rel, prim, _names(targets) or "nothing", target)

    def bound(self, at, prim, material):
        from pxr import Usd, UsdGeom, UsdShade
        found, wrong = self._prim(at, prim)
        if wrong:
            return wrong
        wanted, wrong = self._prim(at, material)
        if wrong:
            return "%s, so %s cannot use it" % (wrong, prim)

        def bound_to(p):
            # "full" is what a final render asks for; it falls back to the general binding.
            held = UsdShade.MaterialBindingAPI(p).ComputeBoundMaterial(UsdShade.Tokens.full)[0]
            return str(held.GetPath()) if held else None

        actual = bound_to(found)
        if actual != material:
            return "%s uses %s, not %s" % (prim, actual, material) if actual else \
                "%s has no material, %s is not bound to it" % (prim, material)
        if not _has_surface(UsdShade.Material(wanted)):
            return "%s has no surface shader connected" % material
        # A binding authored on a mesh beats the one it would inherit from here.
        for child in _walk(Usd.PrimRange(found, Usd.TraverseInstanceProxies())):
            if child.IsA(UsdGeom.Gprim) and bound_to(child) != material:
                return "%s, under %s, uses %s, not %s" % (
                    child.GetPath(), prim, bound_to(child) or "no material", material)
        return ""

    def geometry(self, at, root):
        from pxr import Usd
        found, wrong = self._prim(at, root)
        if wrong:
            return wrong
        when = _time(self.hou)
        for prim in _walk(Usd.PrimRange(found, Usd.TraverseInstanceProxies())):
            if _drawable(prim, when):
                return ""
        return "nothing that draws under %s" % root

    def copies(self, at, root, count):
        from pxr import Usd, UsdGeom
        found, wrong = self._prim(at, root)
        if wrong:
            return wrong
        held, when = 0, _time(self.hou)
        for prim in _walk(Usd.PrimRange(found)):
            if not prim.IsA(UsdGeom.PointInstancer):
                continue
            instancer = UsdGeom.PointInstancer(prim)
            targets = instancer.GetPrototypesRel().GetTargets()
            if not targets or not all(prim.GetStage().GetPrimAtPath(t) for t in targets):
                return "%s has nothing to copy" % prim.GetPath()
            places = len(instancer.GetPositionsAttr().Get(when) or ())
            shown = instancer.ComputeMaskAtTime(when)      # empty: none are switched off
            held += sum(shown) if shown else places
        return "" if held == count else "%d copies are under %s, not %d" % (held, root, count)

    def kept(self, at, prims):
        if prims is None:
            raise _Unreadable("the prims from before the build were not read")
        stage = self._at(at)
        paths = [getattr(p, "path", p) for p in prims]
        gone = [p for p in paths if not ((held := stage.GetPrimAtPath(p)) and held.IsActive()
                                         and held.IsDefined())]
        return "%d of %d earlier prims no longer reach %s: %s" % (
            len(gone), len(paths), self._find(at)[0], _names(gone)) if gone else ""


def _drawable(prim, when) -> bool:
    from pxr import UsdGeom
    if prim.IsA(UsdGeom.PointInstancer):
        filled = bool(UsdGeom.PointInstancer(prim).GetPositionsAttr().Get(when))
    elif prim.IsA(UsdGeom.PointBased):
        filled = bool(UsdGeom.PointBased(prim).GetPointsAttr().Get(when))
        if filled and prim.IsA(UsdGeom.Mesh):
            filled = bool(UsdGeom.Mesh(prim).GetFaceVertexCountsAttr().Get(when))
    else:
        filled = prim.IsA(UsdGeom.Gprim)      # sphere, cube, volume: no points to count
    if not filled:
        return False
    shown = UsdGeom.Imageable(prim)
    return shown.ComputeVisibility(when) != UsdGeom.Tokens.invisible and \
        shown.ComputePurpose() in (UsdGeom.Tokens.default_, UsdGeom.Tokens.render)


def _has_surface(material) -> bool:
    """A usable surface shader in any render context (Karma reads ``mtlx``)."""
    contexts = {"", "mtlx", "kma"}
    for output in material.GetSurfaceOutputs():
        head, _, tail = str(output.GetBaseName()).rpartition(":")
        if tail == "surface":
            contexts.add(head)
    for context in sorted(contexts):
        shader = material.ComputeSurfaceSource(context)[0]
        prim = shader.GetPrim() if shader else None
        if not (prim and prim.IsActive() and prim.IsDefined()):
            continue
        # No id is fine for a shader that names a file or holds code instead.
        if shader.GetShaderId() or shader.GetImplementationSource() != "id":
            return True
    return False


def _same(actual, wanted) -> bool:
    if isinstance(wanted, (tuple, list)):
        if isinstance(actual, str):
            return False
        items = list(actual)
        return len(items) == len(wanted) and all(map(_same, items, wanted))
    if isinstance(wanted, (bool, int, float)):
        return isinstance(actual, (bool, int, float)) and math.isclose(
            actual, wanted, rel_tol=1e-4, abs_tol=1e-6)
    return str(getattr(actual, "path", actual)) == str(wanted)      # tokens, asset paths


def _shown(value) -> str:
    if isinstance(value, float):
        return "%.6g" % value
    if isinstance(value, (bool, int)):
        return str(value)
    if isinstance(value, str):
        return _quote(value) if value else "empty"
    try:
        items = [_shown(v) for v in value]
        return "(%s)" % _names(items)
    except TypeError:
        return _quote(value)


# -- a turn without a recipe -------------------------------------------------

@dataclass(frozen=True)
class NodeRow:
    """One node as a snapshot saw it. ``None`` means not read."""
    type: str
    category: str
    ident: int | None                                     # survives a rename
    wires: tuple[tuple[int, str, int], ...] | None
    display: bool | None
    parms: Mapping[str, str] | None                       # raw text, only where not at default
    flags: Mapping[str, bool] = field(default_factory=dict)       # of ``_FLAGS``, the ones it has


@dataclass(frozen=True)
class NetSnapshot:
    nodes: Mapping[str, NodeRow] = field(default_factory=dict)
    complete: bool = False
    scene: str = ""                                       # the scene file's path


def scene_path(hou) -> str:
    """The open scene file, or "" when Houdini does not say."""
    try:
        return str(hou.hipFile.path())
    except Exception:  # noqa: BLE001 -- not known is an answer
        logger.debug("scene path", exc_info=True)
        return ""


def another_scene(before: NetSnapshot, after: NetSnapshot) -> bool:
    """Whether a different scene was opened in between. A Save As changes the path too,
    but the nodes stay the ones they were."""
    if before.scene == after.scene:
        return False
    stayed = sum(path in after.nodes and (after.nodes[path].ident, after.nodes[path].type) == (row.ident, row.type)
                 for path, row in before.nodes.items())
    return 2 * stayed <= len(before.nodes)


#: What a receipt speaks for. A render node is made in /out.
ROOTS = ("/stage", "/obj", "/out")


def snapshot(hou, roots=ROOTS, max_nodes: int = 2000, seconds: float = 1.0) -> NetSnapshot:
    """The networks under ``roots`` as plain data. Never cooks or evaluates.

    Inside a locked asset only its editable networks are read. Past
    ``max_nodes`` or ``seconds`` it stops and says it is not complete.
    """
    from ..server.locked_hda import edit_entry_points, is_locked_hda
    rows: dict = {}
    scene = scene_path(hou)
    complete, queue, stop = True, deque(), time.monotonic() + seconds

    def enter(node):
        inner = [hou.node(p) for p in edit_entry_points(node)] if is_locked_hda(node) else [node]
        for network in inner:
            queue.extend(network.children())

    for root in roots:
        try:
            network = hou.node(root)
            if network is None and root == "/out":
                continue                        # no such network, so no render node was made in it
            enter(network)
        except Exception:  # noqa: BLE001 -- a root that is not there was not read
            logger.debug("snapshot", exc_info=True)
            complete = False
    while queue:
        if len(rows) >= max_nodes or time.monotonic() > stop:
            return NetSnapshot(rows, False, scene)
        node = queue.popleft()
        try:
            path = node.path()
            if path in rows:
                continue
            rows[path] = row = _row(node)
            complete = complete and row.wires is not None and row.parms is not None
            enter(node)
        except Exception:  # noqa: BLE001 -- a node that went away or cannot be read
            logger.debug("snapshot", exc_info=True)
            complete = False
    return NetSnapshot(rows, complete, scene)


#: The other flags a request can set, and how a node is asked. Objects lack some of them.
_FLAGS = {"bypass": "isBypassed", "template": "isTemplateFlagSet", "render": "isRenderFlagSet"}


def _flags(node) -> dict:
    out = {}
    for name, ask in _FLAGS.items():
        ask = getattr(node, ask, None)
        try:
            if callable(ask):
                out[name] = bool(ask())
        except Exception:  # noqa: BLE001 -- not read, so not compared
            logger.debug("flag", exc_info=True)
    return out


def _row(node) -> NodeRow:
    try:
        wires = tuple((i, path, out) for i, (path, out) in sorted(_inputs(node).items()))
    except Exception:  # noqa: BLE001
        logger.debug("row", exc_info=True)
        wires = None
    try:
        display = bool(node.isDisplayFlagSet())
    except Exception:  # noqa: BLE001 -- VOPs and most ROPs have no such flag
        logger.debug("row", exc_info=True)
        display = None
    try:
        parms = {}
        for parm in node.parms():
            raw = _authored(parm)
            if raw is not None:
                parms[parm.name()] = raw
    except Exception:  # noqa: BLE001
        logger.debug("row", exc_info=True)
        parms = None
    try:
        ident = node.sessionId()
    except Exception:  # noqa: BLE001
        logger.debug("row", exc_info=True)
        ident = None
    return NodeRow(_type_name(node), node.type().category().name(), ident, wires, display, parms, _flags(node))


def _authored(parm) -> str | None:
    """Raw text of a parm that is not at its default, else None. Never evaluates."""
    try:
        # Comparing expressions as text keeps Houdini from evaluating them.
        if parm.isAtDefault(compare_expressions=True) is True:
            return None
    except Exception:  # noqa: BLE001 -- unknown: keep the value, the diff compares it anyway
        logger.debug("authored", exc_info=True)
    try:
        kind = str(parm.parmTemplate().type()).rsplit(".", 1)[-1]
    except Exception:  # noqa: BLE001
        logger.debug("authored", exc_info=True)
        kind = ""
    if kind in _UI_PARMS:       # an artist clicking a tab is not a change to the scene
        return None
    raw = str(parm.rawValue())
    # keyframes() evaluates an expression, and a Python one can do anything. So
    # it is asked only when the text is one of Houdini's own curve functions.
    if _CURVE.match(raw):
        keys = parm.keyframes()
        if keys:    # one key too: its value is not in the raw text
            heads, codes = zip(*map(_key, keys))
            # Frames and values first: editing one key also moves the slopes next to it.
            return "%d key%s: %s. %s" % (len(keys), "s"[:len(keys) != 1], "; ".join(heads), "; ".join(codes))
    return raw


def _key(key) -> tuple[str, str]:
    """One key as "frame 24 = 1.5", and the code that sets it, comments left out."""
    lines = [line.strip() for line in key.asCode().splitlines()]
    code = " ".join(line for line in lines if line and not line.startswith("#"))
    try:
        return "frame %g = %g" % (key.frame(), key.value()), code
    except Exception:  # noqa: BLE001 -- an expression key has no value
        logger.debug("key", exc_info=True)
        return "a key with no plain value", code


def diff(before: NetSnapshot, after: NetSnapshot) -> tuple[Change, ...]:
    """What changed, in ``after``'s order, removals last.

    A node missing from an incomplete side may simply not have been read, so it
    is not called added or removed. The receipt needs ``before.complete and
    after.complete`` to know whether this is the whole story.
    """
    by_ident = {row.ident: path for path, row in before.nodes.items() if row.ident is not None}
    moved, claimed = {}, set()               # before path -> after path
    for path, row in after.nodes.items():
        old = by_ident.get(row.ident)
        if old is not None:
            moved[old] = path
            claimed.add(path)
    for path in after.nodes:                 # deleted and made again under the same name
        if path not in claimed and path in before.nodes and path not in moved:
            moved[path] = path
    olds = {new: old for old, new in moved.items()}
    changes: list = []
    fresh = [p for p in after.nodes if p not in olds]
    for path, row in after.nodes.items():
        if path in olds:
            old = olds[path]
            if old != path and not (moved.get(_parent(old)) == _parent(path)
                                    and _leaf(old) == _leaf(path)):
                changes.append(Change("added", path, "renamed from %s" % old))
            changes.extend(_node_changes(path, before.nodes[old], row, moved))
        elif before.complete:
            if _parent(path) not in fresh:
                feeds = [p for p, other in after.nodes.items() if any(source == path for _, source, _ in other.wires or ())]
                changes.append(Change("added", path, _describe(path, row, fresh, feeds)))
            if row.display and row.category != "Object":
                changes.append(Change("display", path, "has the display flag now"))
    if after.complete:
        gone = [p for p in before.nodes if p not in moved]
        changes.extend(Change("removed", p, _inside(p, gone).lstrip(", "))
                       for p in gone if _parent(p) not in gone)
    taken = {_parent(c.path) for c in changes if c.kind == "display" and c.detail.startswith("has")}
    return tuple(c for c in changes if not (c.kind == "display" and c.detail.startswith("no longer")
                                            and _parent(c.path) in taken))


def _parent(path):
    return path.rpartition("/")[0]


def _leaf(path):
    return path.rpartition("/")[2]


def _inside(path, group) -> str:
    count = sum(p.startswith(path + "/") for p in group)
    return ", with %d node%s inside" % (count, "s"[:count != 1]) if count else ""


def _describe(path, row, fresh, feeds=()) -> str:
    text = _unversioned(row.type)
    if row.wires and len({source for _, source, _ in row.wires}) == 1 and len(feeds) == 1:
        text += ", between %s and %s" % (_leaf(row.wires[0][1]), _leaf(feeds[0]))      # where it went, in the artist's words
    elif row.wires:
        text += ", fed by " + _names(source for _, source, _ in row.wires)
    if row.parms:
        count = len(row.parms)
        text += ", %d parameter%s not at default" % (count, "s"[:count != 1])
    return text + _inside(path, fresh)


def _node_changes(path, old, new, moved):
    if old.type != new.type:
        yield Change("retyped", path, "is a %s, was a %s" % (new.type, old.type))
    if old.wires is not None and new.wires is not None:
        was = {i: (moved.get(source, source), out) for i, source, out in old.wires}
        now = {i: (source, out) for i, source, out in new.wires}
        told = ["%s is %s, was %s" % (_ordinal(i), _end(now.get(i)), _end(was.get(i)))
                for i in sorted(set(was) | set(now)) if was.get(i) != now.get(i)]
        if told:
            yield Change("rewired", path, "; ".join(told[:NAMED]) + (
                "; and %d more" % (len(told) - NAMED) if len(told) > NAMED else ""))
    if old.display is not None and new.display is not None and old.display != new.display:
        if new.category == "Object":          # there it means shown or hidden, one per object
            yield Change("display", path, "is shown now" if new.display else "is hidden now")
        else:
            yield Change("display", path, "has the display flag now" if new.display
                         else "no longer has the display flag")
    for name in sorted(set(old.flags) & set(new.flags)):
        if old.flags[name] == new.flags[name]:
            continue
        if name == "bypass":
            yield Change("flag", path, "is bypassed now" if new.flags[name] else "is no longer bypassed")
        elif new.flags[name] or name != "render":       # the render flag leaves one node for another
            yield Change("flag", path, "has the %s flag now" % name if new.flags[name]
                         else "no longer has the %s flag" % name)
    if old.type == new.type and old.parms is not None and new.parms is not None:
        for name in sorted(set(old.parms) | set(new.parms)):
            was, now = old.parms.get(name), new.parms.get(name)
            if was != now:
                yield Change("parm", path, "%s is %s, was %s" % (
                    name, *_two(now, was)))


def _end(wire) -> str:
    if wire is None:
        return "empty"
    source, output = wire
    return source + (" output %d" % (output + 1) if output else "")
