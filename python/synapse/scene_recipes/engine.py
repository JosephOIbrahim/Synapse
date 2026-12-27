"""Builds one plan in Houdini as one undo step, and takes it back out if it fails.

``build`` never raises. Its result:

- ``ok``          every planned node was made with every parameter
- ``made``        paths made; after a failure, the ones still in the scene
- ``error``       plain words, or None
- ``cleaned``     after a failure: True, the network was read again and matches;
                  False, it does not; None, it could not be read. None when ok
- ``undo_label``  this build's own undo step, or None when it is part of another
- ``undo_off``    True when undo is turned off in Houdini, so nothing can be undone

Clean-up never calls performUndo: the panel runs tools inside an undo group,
where it raises.
"""
from __future__ import annotations

import copy
import dataclasses
import logging
from typing import Any

from . import reader
from .contract import NOT_MET, BuildPlan

logger = logging.getLogger(__name__)

_BUDGET = 60.0      # seconds: the graph and the shader step together


class _Failed(Exception):
    """A build that ran but is not what was planned. The text is shown to the artist."""


def _result(ok=False, made=(), error=None, cleaned=None, undo_label=None, undo_off=False) -> dict:
    return {"ok": ok, "made": list(made), "error": error, "cleaned": cleaned,
            "undo_label": undo_label, "undo_off": undo_off}


def build(hou: Any, handler: Any, plan: BuildPlan, scope: Any = None) -> dict:
    """``scope`` is the caller's request-scope token, passed on to build_graph."""
    try:
        from ..server.main_thread import run_on_main
        return run_on_main(lambda: _build(hou, handler, plan, scope), timeout=_BUDGET,
                           label="scene_recipe:" + plan.recipe)
    except Exception as exc:  # noqa: BLE001 -- a timeout, or Houdini is gone
        logger.warning("scene recipe %s: %s", plan.recipe, exc)
        if getattr(exc, "started", None) is False:
            return _result(error="Houdini was busy, so nothing was built.", cleaned=True)
        return _result(error="SYNAPSE lost track of the build: %s. Check %s before trying again."
                       % (_plain(exc), plan.parent))


def _build(hou, handler, plan: BuildPlan, scope) -> dict:
    try:
        before = _read(hou, plan.parent)
        stale = _stale(plan, before)
    except Exception as exc:  # noqa: BLE001
        logger.debug("build", exc_info=True)
        return _result(error="%s could not be read, so nothing was built: %s" % (plan.parent, _plain(exc)),
                       cleaned=True)
    if stale:
        return _result(error=stale + " Nothing was built.", cleaned=True)

    label = "SYNAPSE: " + plan.title
    steps = _undo_labels(hou)
    made, error, cleaned = [], None, None
    try:
        with hou.undos.group(label):
            try:
                made = _make(hou, handler, plan, scope)
            except Exception as exc:  # noqa: BLE001
                logger.debug("build", exc_info=True)
                error = _plain(exc)
                cleaned = _clean(hou, plan, before)
    except Exception as exc:  # noqa: BLE001 -- closing the undo group can raise
        logger.debug("build", exc_info=True)
        error = error or _plain(exc)
        cleaned = _clean(hou, plan, before)
    if error is None:
        after = _undo_labels(hou)
        own_step = len(after) > len(steps) and after[0] == label
        return _result(ok=True, made=made, undo_label=label if own_step else None,
                       undo_off=_undo_off(hou))
    left = _leftovers(hou, plan, before)
    return _result(made=left, cleaned=cleaned, error=error.rstrip(". ") + ". " + {
        True: "The new nodes were removed and the network is as it was.",
        False: "The network could not be put back as it was%s." % (
            ": check " + ", ".join(left) if left else ""),
        None: "SYNAPSE could not confirm that the network is as it was. Check %s." % plan.parent}[cleaned])


def _make(hou, handler, plan: BuildPlan, scope) -> list[str]:
    from ..core.parm_code import refuse_backticks
    from ..core.request_scope import SCOPE_ARG
    payload = {
        "parent": plan.parent, "nodes": copy.deepcopy([dict(n) for n in plan.nodes]),
        "connections": [dict(c) for c in plan.connections], "display_node": plan.display,
        # Errors are read below, once the inner nodes exist. Section boxes would outlive the clean-up.
        "badge_check": False, "frame": False, "sections": False}
    # This call doesn't pass the command registry, which refuses such text for every other command.
    refuse_backticks((payload["nodes"], [part.parms for part in (*plan.inner, *plan.unlocks)]), "A value")
    if scope is not None:
        payload[SCOPE_ARG] = scope
    result = handler._handle_solaris_build_graph(payload)
    missed = result.get("parms_missed") or ()
    if missed:
        raise _Failed("Houdini did not take these values: "
                      + ", ".join("%s on %s" % (m["parm"], m["node"]) for m in missed))
    if result.get("nodes_reused"):
        raise _Failed("The build reused a node that was already there")
    made = [entry["path"] for entry in result["nodes_created"]]
    if set(made) != _planned(plan):
        raise _Failed("Houdini made different nodes than planned")
    names = {node["id"]: node.get("name") for node in plan.nodes}
    for unlock in plan.unlocks:
        _unlock(hou, "%s/%s" % (plan.parent.rstrip("/"), names[unlock.node]), unlock)
    for inner in plan.inner:
        made.append(_make_inner(hou, "%s/%s" % (plan.parent.rstrip("/"), names[inner.inside]), inner))
    _refuse_errors(hou, plan)
    return made


def _refuse_errors(hou, plan: BuildPlan) -> None:
    """A new node that reports an error must not stay displayed over the artist's scene."""
    checks = tuple(c for c in plan.checks if c.kind == "no_errors")
    for result in reader.judge(hou, dataclasses.replace(plan, checks=checks), {}):
        if result.status == NOT_MET:
            raise _Failed(result.found)


def _make_inner(hou, holder_path: str, inner) -> str:
    holder = hou.node(holder_path)
    holder.cook(force=True)     # a Material Library readies its inside when it cooks
    node = holder.createNode(inner.type, inner.name)
    if node is None or node.name() != inner.name:
        raise _Failed("Houdini could not make %s inside %s" % (inner.name, holder_path))
    _set_all(node, inner.parms)
    return node.path()


def _unlock(hou, path: str, unlock) -> None:
    node = hou.node(path)
    button = node.parm(unlock.press)
    if button is None:
        raise _Failed("%s has no %s" % (path, unlock.press))
    button.pressButton()
    _set_all(node, unlock.parms)


def _set_all(node, parms) -> None:
    for name, value in parms.items():
        parm = node.parm(name)
        try:
            if parm is None:
                raise LookupError(name)
            parm.set(value)
        except Exception as exc:  # noqa: BLE001 -- missing or locked: say which one
            raise _Failed("Houdini did not take these values: %s on %s" % (name, node.path())) from exc


def _planned(plan: BuildPlan) -> set[str]:
    return {"%s/%s" % (plan.parent.rstrip("/"), n["name"]) for n in plan.nodes if not n.get("existing")}


def _stale(plan: BuildPlan, before: dict) -> str | None:
    """build_graph reuses a node that has a planned name, and would write to it.
    So the scene must still be the one the plan was made for."""
    clash = sorted(_planned(plan) & set(before["nodes"]))
    if clash:
        return "%s already exists." % ", ".join(clash)
    existing = next((n["path"] for n in plan.nodes if n.get("existing")), None)
    if before["display"] != existing or (existing is None and before["nodes"]):
        return "The displayed node changed after SYNAPSE read the scene."
    for above, below in _opened(plan):
        if below not in before["nodes"] or before["nodes"][below][1].get(0) != (above, 0):
            return "The wire into %s changed after SYNAPSE read the scene." % below
    return None


def _opened(plan: BuildPlan) -> list[tuple[str, str]]:
    """The wires between two nodes that were there, which the new nodes go on: ``(above, below)``."""
    there = {n["id"]: n["path"] for n in plan.nodes if n.get("existing")}
    feeds = {c["to"]: c["from"] for c in plan.connections}
    found = []
    for below in (to for to in feeds if to in there):
        above = feeds[below]
        while above not in there and above in feeds:
            above = feeds[above]
        if above in there:
            found.append((there[above], there[below]))
    return found


def _read(hou, parent_path: str) -> dict:
    """The network as plain data: each node's type, wires and place, and the display flag."""
    from ..server.solaris_graph_plan import observed_display, observed_inputs
    parent = hou.node(parent_path)
    if parent is None:
        raise _Failed("there is no network at %s" % parent_path)
    display, known = observed_display(parent)
    if not known:
        raise _Failed("the display flag is not readable")
    return {"display": display, "nodes": {
        node.path(): (node.type().name(), observed_inputs(node),
                      tuple(round(float(v), 4) for v in node.position()))
        for node in parent.children()}}


def _clean(hou, plan: BuildPlan, before: dict) -> bool | None:
    try:
        new = [n for n in hou.node(plan.parent).children() if n.path() not in before["nodes"]]
        for node in reversed(new):
            try:
                node.destroy()
            except Exception as exc:  # noqa: BLE001 -- the read below decides
                logger.warning("scene recipe clean-up: %s", exc)
        for above, below in _opened(plan):          # Houdini leaves a gap where a node was destroyed
            hou.node(below).setInput(0, hou.node(above))
        shown = hou.node(before["display"]) if before["display"] else None
        if shown is not None and not shown.isDisplayFlagSet():
            shown.setDisplayFlag(True)
        return _read(hou, plan.parent) == before
    except Exception as exc:  # noqa: BLE001
        logger.warning("scene recipe clean-up: %s", exc)
        return None


def _leftovers(hou, plan: BuildPlan, before: dict) -> list[str]:
    try:
        return [n.path() for n in hou.node(plan.parent).children() if n.path() not in before["nodes"]]
    except Exception:  # noqa: BLE001 -- ``cleaned`` already says it could not be read
        logger.debug("leftovers", exc_info=True)
        return []


def _undo_labels(hou) -> tuple:
    try:
        return tuple(hou.undos.undoLabels())
    except Exception:  # noqa: BLE001
        logger.debug("undo labels", exc_info=True)
        return ()


def _undo_off(hou) -> bool:
    try:
        return hou.undos.areEnabled() is False
    except Exception as exc:  # noqa: BLE001 -- not known to be off
        logger.debug("scene recipe undo state: %s", exc)
        return False


def _plain(exc: Exception) -> str:
    text = " ".join(str(exc).split()) or type(exc).__name__
    return text if len(text) <= 300 else text[:297] + "..."
