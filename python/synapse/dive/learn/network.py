"""Builds the fast copy beside the original. The original is not rewired, re-flagged or edited.

Native nodes only: two File SOPs (rest shape and model data), two wrangles that do the sum
(``vex``), a warning when a slider leaves the learned range, and a note saying how far off it
was measured to be. VEX is used and not the ONNX SOP because the ONNX SOP's parameter
mapping has never been run here, while the wrangle's sum can be checked line for line
against the Python model. The same model is written as ``model.onnx`` for other tools.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import time
from typing import List, Optional

import numpy as np

from . import fit, onnx_out, sampling, store, vex
from .worker import MIN_SPEEDUP

logger = logging.getLogger(__name__)

USER_DATA_KEY = "synapse_learn"
CHECK_SETTINGS = 6                  # sealed settings the built copy is compared on
AGREE = 1e-4                        # of the model's size: the copy and the Python model
SLIDER_PARM = "s{}"


class BuildRefusal(Exception):
    """The fast copy cannot be built. The text is for the artist."""


def write_model_geometry(hou, model: fit.Model, path: str) -> None:
    """The model as geometry the wrangles read: one point per mesh point, the rest in detail."""
    geo = hou.Geometry()
    geo.createPoints([(0.0, 0.0, 0.0)] * model.points)
    kind = hou.numericData.Float32
    columns = [("mean", model.mean)] + [(f"b{c}", row) for c, row in enumerate(model.basis)]
    for name, values in columns:
        geo.addAttrib(hou.attribType.Point, name, (0.0, 0.0, 0.0))
        geo.setPointFloatAttribValuesFromString(
            name, np.ascontiguousarray(values, np.float32).tobytes(), float_type=kind)
    whole = {"d": len(model.names), "n": len(model.centres), "k": model.modes,
             "terms": len(model.powers), "kind": vex.KINDS[model.kind]}
    for name, value in whole.items():
        geo.addAttrib(hou.attribType.Global, name, 0)
        geo.setGlobalAttribValue(name, int(value))
    geo.addAttrib(hou.attribType.Global, "gamma", 0.0)
    geo.setGlobalAttribValue("gamma", float(model.gamma))
    for name, values in (("centres", model.centres), ("weights", model.weights),
                         ("powers", model.powers), ("poly", model.poly),
                         ("lo", model.lo), ("hi", model.hi)):
        geo.addArrayAttrib(hou.attribType.Global, name, hou.attribData.Float)
        geo.setGlobalAttribValue(name, tuple(float(v) for v in np.ravel(values)))
    geo.saveToFile(path)


def _set(node, name: str, value) -> None:
    parm = node.parm(name)
    if parm is None:
        raise BuildRefusal(f"{node.path()} has no parameter named {name} in this Houdini.")
    parm.set(value)


def _one_undo(hou, label: str):
    undos = getattr(hou, "undos", None)
    return undos.group(label) if undos is not None else contextlib.nullcontext()


def _place(node) -> None:
    try:
        from ...server.node_placement import place_node
        place_node(node)
    except Exception:  # noqa: BLE001 -- where it sits is cosmetic
        logger.debug("fast copy not placed", exc_info=True)


def _normals_on(geo) -> str:
    """Where the rest shape keeps normals, so they can be recomputed. Empty when it has none."""
    if any(a.name() == "N" for a in geo.vertexAttribs()):
        return "typevertex"
    if any(a.name() == "N" for a in geo.pointAttribs()):
        return "typepoint"
    return ""


def build_network(hou, target, job: dict, folder: str, normals: str, note: str):
    """``folder`` holds ``rest.bgeo.sc`` and ``model.bgeo.sc``, written as the scene should
    refer to them (``$HIP/...``). One undo step. Returns the new subnet."""
    parent = target.parent()
    sliders = job["sliders"]
    with _one_undo(hou, "SYNAPSE: build fast copy"):
        subnet = parent.createNode("subnet", f"{target.name()}_fast")
        try:
            _fill(hou, subnet, target, sliders, folder, normals)
            _note(hou, parent, subnet, note)
        except Exception:
            subnet.destroy()
            raise
        _place(subnet)
    return subnet


def _fill(hou, subnet, target, sliders, folder: str, normals: str) -> None:
    group = subnet.parmTemplateGroup()
    names = [SLIDER_PARM.format(i) for i in range(len(sliders))]
    for name, slider in zip(names, sliders):
        group.append(hou.FloatParmTemplate(
            name, slider["name"], 1, default_value=(float(slider["value"]),),
            min=float(slider["lo"]), max=float(slider["hi"])))
    subnet.setParmTemplateGroup(group)
    for name, slider in zip(names, sliders):
        node_path, parm_name = slider["parm"].rsplit("/", 1)
        source = hou.node(node_path)
        if source is None:
            raise BuildRefusal(f"{node_path} is gone from the scene.")
        subnet.parm(name).setExpression(f'ch("{subnet.relativePathTo(source)}/{parm_name}")',
                                        hou.exprLanguage.Hscript)

    rest = subnet.createNode("file", "rest")
    model = subnet.createNode("file", "model")
    for node, filename in ((rest, "rest.bgeo.sc"), (model, "model.bgeo.sc")):
        _set(node, "filemode", "read")
        _set(node, "file", f"{folder}/{filename}")

    solve = subnet.createNode("attribwrangle", "solve")
    solve.setInput(0, model)
    _set(solve, "class", "detail")
    _set(solve, "vex_precision", "64")
    _set(solve, "snippet", vex.solve_code(names))

    apply = subnet.createNode("attribwrangle", "apply")
    for i, source in enumerate((rest, model, solve)):
        apply.setInput(i, source)
    _set(apply, "class", "point")
    _set(apply, "snippet", vex.APPLY)
    last = apply

    if normals:
        redo = subnet.createNode("normal", "normals")
        redo.setInput(0, last)
        _set(redo, "type", normals)
        last = redo

    warn = subnet.createNode("error", "range_warning")
    warn.setInput(0, last)
    _set(warn, "errormsg1", "A slider is outside the range this fast copy learned. What you "
                            "see here was not measured. Use the original.")
    _set(warn, "severity1", "warn")
    warn.parm("enable1").setExpression('detail("../solve", "synapse_outside", 0)',
                                       hou.exprLanguage.Hscript)

    out = subnet.createNode("output", "OUT_FAST")
    out.setInput(0, warn)
    subnet.layoutChildren()


def _note(hou, parent, subnet, text: str) -> None:
    note = parent.createStickyNote()
    note.setText(f"{subnet.name()}\n{text}")
    with contextlib.suppress(Exception):
        place = subnet.position()
        note.setPosition(hou.Vector2(place[0] + 3.0, place[1]))


def note_text(result: dict, job: dict) -> str:
    v = result["verdict"]
    ranges = ", ".join(f"{s['name']} {s['lo']:g} to {s['hi']:g}" for s in job["sliders"])
    lines = [result["claim"], f"Learned range: {ranges}. Outside it the copy warns.",
             f"Typical point error {v['typical']:.3g}. Worst at "
             + ", ".join(f"{k}={x:.4g}" for k, x in v["worst_at"].items()) + "."]
    lines.append("Only point positions follow the sliders. Colors, UVs, groups and other data "
                 "stay as they were when it was built.")
    if result.get("normals"):
        lines.append("Normals are recalculated, so hand-edited or hard-edge normals can differ "
                     "from the original.")
    if result.get("speedup"):
        lines.append(f"Measured {result['speedup']:.0f} times faster than {job['node']}.")
    lines.append(f"Built {time.strftime('%Y-%m-%d')} from {job['node']}, frame "
                 f"{job['frame']:g}. Stick to the original for finals if the branch changed.")
    return "\n".join(lines)


def prove(cooker, model: fit.Model, verdict: fit.Verdict) -> dict:
    """In the worker's own scene: write the model files, build the copy, and compare it with
    what the real branch gave on settings it never saw."""
    hou, job, folder = cooker.hou, cooker.job, cooker.folder
    original = [s["value"] for s in job["sliders"]]
    for parm, value in zip(cooker.parms, original):
        parm.set(value)
    cooker.node.cook()
    geo = cooker.node.geometry()
    geo.saveToFile(os.path.join(folder, "rest.bgeo.sc"))
    write_model_geometry(hou, model, os.path.join(folder, "model.bgeo.sc"))
    onnx_out.export(model, os.path.join(folder, "model.onnx"))
    normals = _normals_on(geo)

    subnet = build_network(hou, cooker.node, job, folder, normals, "check copy")
    out = subnet.node("OUT_FAST")
    count = verdict.samples["sealed"]
    sealed = sampling.make_plan(len(model.names)).sealed
    lo, hi = model.lo, model.hi
    picks = np.linspace(0, count - 1, min(CHECK_SETTINGS, count)).round().astype(int)
    rest = store.read_sample(cooker.path(original)).points
    worst, apart, fast_times, slow_times = 0.0, 0.0, [], []
    # Far from the origin, 32-bit positions round by more than the two sums differ.
    round_off = 4.0 * float(np.spacing(np.float32(np.abs(rest).max())))
    for i in picks:
        values = lo + sealed[i] * (hi - lo)
        truth = store.read_sample(cooker.path(values), values)
        if truth is None:
            continue
        for parm, value in zip(cooker.parms, values):
            parm.set(float(value))
        start = cooker.clock()
        try:
            out.cook()
            got = out.geometry()
        except hou.OperationFailed:
            got = None
        fast_times.append(cooker.clock() - start)
        if got is None:
            said = "; ".join(out.errors()) or "it did not cook"
            return {"state": "refused", "message": f"The fast copy did not build: {said[:300]}"}
        points = np.frombuffer(bytes(got.pointFloatAttribValuesAsString("P")),
                               np.float32).reshape(-1, 3)
        if points.shape != truth.points.shape:
            return {"state": "refused",
                    "message": "The fast copy gave a different number of points."}
        slow_times.append(truth.seconds)
        worst = max(worst, float(np.linalg.norm(points - truth.points, axis=1).max()))
        apart = max(apart, float(np.linalg.norm(points - (rest + model.predict(values)),
                                                axis=1).max()))
    if not fast_times:
        return {"state": "refused", "message": "The fast copy could not be checked."}
    if not worst <= verdict.limit or not apart <= max(AGREE * verdict.diagonal, 1e-5, round_off):
        return {"state": "refused", "message": f"The fast copy built in Houdini does not match "
                f"the model: off by {worst:.3g} from the real branch and {apart:.3g} from the "
                f"model. Nothing was built in your scene."}
    fast, slow = float(np.median(fast_times)), float(np.median(slow_times))
    speedup = slow / fast if fast > 0 else float("inf")
    if speedup < float(job.get("min_speedup", MIN_SPEEDUP)):
        return {"state": "refused", "message": f"The fast copy is only {speedup:.1f} times "
                f"faster ({fast:.3f} s against {slow:.3f} s), not worth having."}
    return {"state": "done", "speedup": speedup, "fast_seconds": fast, "slow_seconds": slow,
            "network_worst": worst, "normals": normals}


def build(hou, job_folder: str) -> dict:
    """In the artist's session, after they say yes. Adds the copy and a note; nothing else."""
    job = store.read_json(os.path.join(job_folder, "job.json"))
    result = store.read_json(os.path.join(job_folder, "result.json"))
    if not job or not result or result.get("state") != "done" or "verdict" not in result:
        raise BuildRefusal("There is no checked model in this job, so there is nothing to build.")
    target = hou.node(job["node"])
    if target is None:
        raise BuildRefusal(f"{job['node']} is gone from the scene.")
    status = stale(hou, target, job.get("fingerprint"), job["sliders"])
    if status["state"] == "changed":
        raise BuildRefusal("The branch changed since it was measured: "
                           + "; ".join(status["reasons"][:3]) + ". Learn it again.")
    from ...sims.cache_job import display_path
    folder = display_path(job_folder, hou.text.expandString("$HIP"))
    subnet = build_network(hou, target, job, folder, result.get("normals", ""),
                           note_text(result, job))
    subnet.setUserData(USER_DATA_KEY, json.dumps({
        "node": job["node"], "sliders": job["sliders"], "claim": result["claim"],
        "fingerprint": job.get("fingerprint"), "job": job_folder}))
    return {"node": subnet.path(), "claim": result["claim"], "source_check": status["state"]}


# ------------------------------------------------------------------ has the original moved on?


class _Above:
    """Stands where a cache node would, so the fingerprint reads ``node`` and all above it."""

    def __init__(self, node):
        self._node = node

    def inputs(self):
        return (self._node,)

    def path(self):
        return "synapse/learn"

    def parm(self, name):
        return None

    def parmTuple(self, name):
        return None


def fingerprint(hou, target, sliders: List[dict]) -> Optional[dict]:
    """Parameters of the branch, without the sliders being learned. Cooks nothing."""
    try:
        from ...sims import smart_cache
        print_ = smart_cache.fingerprint(_Above(target), hou)
    except Exception:  # noqa: BLE001 -- not knowing is said, never guessed
        logger.warning("learn: the branch could not be fingerprinted", exc_info=True)
        return None
    for slider in sliders:
        node_path, parm_name = slider["parm"].rsplit("/", 1)
        for entry in print_.get("nodes", {}).values():
            if entry.get("path") == node_path:
                entry.get("parms", {}).pop(parm_name, None)
    return print_


def stale(hou, target, before: Optional[dict], sliders: List[dict]) -> dict:
    """``same``, ``changed`` (with what) or ``cannot_tell``."""
    now = fingerprint(hou, target, sliders)
    if before is None or now is None:
        return {"state": "cannot_tell", "reasons": ["the branch could not be read"]}
    from ...sims import smart_cache
    got = smart_cache.compare(before, now)
    if got["changed"]:
        return {"state": "changed", "reasons": got["reasons"]}
    if now.get("blind") or now.get("cut_off"):
        why = [f"{b['path']}: {b['why']}" for b in now.get("blind", [])][:3]
        return {"state": "cannot_tell", "reasons": why or ["the branch is too large to read"]}
    return {"state": "same", "reasons": []}


def status(hou, fast_copy) -> dict:
    """Whether the original behind a built fast copy has changed since it was measured."""
    try:
        kept = json.loads(fast_copy.userData(USER_DATA_KEY) or "")
        target = hou.node(kept["node"])
    except (ValueError, KeyError, TypeError):
        return {"state": "cannot_tell", "reasons": ["this node carries no record"]}
    if target is None:
        return {"state": "changed", "reasons": [f"{kept['node']} is gone"]}
    return stale(hou, target, kept.get("fingerprint"), kept["sliders"])
