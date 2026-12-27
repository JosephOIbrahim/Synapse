"""Builds the preview beside the original. Nothing of the artist's is rewired or edited.

Two new nodes sit next to the measured one:

* ``<node>_preview``         a subnet: two File SOPs (rest shape and model data), two
  wrangles that do the sum (``vex``), and a warning when a slider leaves the measured range;
* ``<node>_preview_switch``  a Switch with the original on input 0 and the preview on 1. It
  gives the original unless its "Show preview" box is on, and always without a Houdini
  window. Nothing is connected below it: the artist does that if they want to.

**At render time.** Nothing in the symbol table says "a render is running" for geometry
(``hou.IPRViewer.isRendering`` is one viewer only). What can be told is whether there is a
window: ``hou.isUIAvailable()``. So a command line or farm render takes the original, and a
render started from the artist's own window takes whatever the switch shows. Flags are not
used as a guard: moving the artist's render flag would cut off whatever it sits on. The
note says both. ASSUMED, for the PC: the Python expression on the switch is re-read when
the box changes; ``isUIAvailable()`` is False in hython and on a farm; creating these
nodes leaves display and render flags where they were (they are put back if not).

VEX is used and not the ONNX SOP because the ONNX SOP has never been run here, while the
wrangle's sum can be checked line for line against the Python model.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import time
from typing import List, Optional

import numpy as np

from ...core import undo_record
from . import enabled, fit, store, vex
from .worker import MIN_SPEEDUP, sampling_for
from ...touched import capture

logger = logging.getLogger(__name__)

USER_DATA_KEY = "synapse_learn"
CHECK_SETTINGS = 6                  # sealed settings the built preview is compared on
AGREE = 1e-4                        # of the model's size: the preview and the Python model
SLIDER_PARM = "s{}"
TOGGLE = "preview"
OUT = "OUT_PREVIEW"
# 1 only with the box on and a Houdini window open
CHOOSE = f'1 if hou.isUIAvailable() and hou.pwd().parm("{TOGGLE}").eval() else 0'


class BuildRefusal(Exception):
    """The preview cannot be built. The text is for the artist."""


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
        logger.debug("preview not placed", exc_info=True)


def _normals_on(geo) -> str:
    """Where the rest shape keeps normals, so they can be recomputed. Empty when it has none."""
    if any(a.name() == "N" for a in geo.vertexAttribs()):
        return "typevertex"
    if any(a.name() == "N" for a in geo.pointAttribs()):
        return "typepoint"
    return ""


def _flags(parent) -> list:
    """The nodes that hold the display and render flags, to put them back if adding ours moved them."""
    held = []
    for ask, give in (("displayNode", "setDisplayFlag"), ("renderNode", "setRenderFlag")):
        found = getattr(parent, ask, None)
        held.append((ask, give, found() if found else None))
    return held


def _keep_flags(parent, held) -> None:
    for ask, give, node in held:
        if node is not None and getattr(parent, ask)() != node:
            getattr(node, give)(True)


def _label(hou, node, text: str) -> None:
    node.setComment(text)
    with contextlib.suppress(Exception):
        node.setGenericFlag(hou.nodeFlag.DisplayComment, True)


def build_network(hou, target, job: dict, folder: str, normals: str, note: str):
    """``folder`` holds ``rest.bgeo.sc`` and ``model.bgeo.sc``, written as the scene should
    refer to them (``$HIP/...``). One undo step. Returns ``(preview subnet, switch)``."""
    parent = target.parent()
    sliders = job["sliders"]
    with undo_record.build("SYNAPSE: add preview", getattr(hou, "undos", None)) as step:
        held, made = _flags(parent), []
        try:
            subnet = parent.createNode("subnet", f"{target.name()}_preview")
            made.append(subnet)
            _fill(hou, subnet, target, sliders, folder, normals)
            switch = parent.createNode("switch", f"{target.name()}_preview_switch")
            made.append(switch)
            _switch(hou, switch, target, subnet)
            _label(hou, subnet, "PREVIEW ONLY. Not for finals.")
            _label(hou, switch, "PREVIEW SWITCH. Gives the original unless Show preview is on.")
            _note(hou, parent, switch, note)
        except Exception:
            for node in reversed(made):
                node.destroy()
            raise
        finally:
            _keep_flags(parent, held)
        _place(subnet)
        _place(switch)
        step.made = undo_record.ids(subnet, switch)
    return subnet, switch


def _switch(hou, switch, target, subnet) -> None:
    group = switch.parmTemplateGroup()
    group.append(hou.ToggleParmTemplate(TOGGLE, "Show preview (scrubbing only)",
                                        default_value=False))
    switch.setParmTemplateGroup(group)
    switch.setInput(0, target)
    switch.setInput(1, subnet)
    parm = switch.parm("input")
    if parm is None:
        raise BuildRefusal(f"{switch.path()} has no parameter named input in this Houdini.")
    parm.setExpression(CHOOSE, hou.exprLanguage.Python)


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
    _set(warn, "errormsg1", "A slider is outside the range this preview learned. What you "
                            "see here was not measured. Use the original.")
    _set(warn, "severity1", "warn")
    warn.parm("enable1").setExpression('detail("../solve", "synapse_outside", 0)',
                                       hou.exprLanguage.Hscript)

    out = subnet.createNode("output", OUT)
    out.setInput(0, warn)
    from ...server.node_placement import arrange_children  # noqa: PLC0415
    arrange_children(subnet)


def _note(hou, parent, switch, text: str) -> None:
    note = parent.createStickyNote()
    note.setText(f"{switch.name()}\n{text}")
    with contextlib.suppress(Exception):
        place = switch.position()
        note.setPosition(hou.Vector2(place[0] + 3.0, place[1]))


def note_text(result: dict, job: dict) -> str:
    v = result["verdict"]
    ranges = ", ".join(f"{s['name']} {s['lo']:g} to {s['hi']:g}" for s in job["sliders"])
    lines = [result["claim"],
             "This switch gives the original unless its Show preview box is on. Nothing of "
             "yours was rewired: connect it yourself if you want it.",
             "A render with no Houdini window (command line, farm) always takes the original. "
             "A render started from this window takes whatever the switch shows, so turn Show "
             "preview off first.",
             f"Measured range: {ranges}. Outside it the preview warns.",
             f"Typical point error {v['typical']:.3g}. Worst found at "
             + ", ".join(f"{k}={x:.4g}" for k, x in v["worst_at"].items()) + ".",
             "Only point positions follow the sliders. Colors, UVs, groups and other data "
             "stay as they were when it was made."]
    if result.get("normals"):
        lines.append("Normals are recalculated, so hand-edited or hard-edge normals can differ "
                     "from the original.")
    if result.get("speedup"):
        lines.append(f"Measured {result['speedup']:.0f} times faster than {job['node']}.")
    lines.append(f"Made {time.strftime('%Y-%m-%d')} from {job['node']}, frame "
                 f"{job['frame']:g}.")
    return "\n".join(lines)


def prove(cooker, model: fit.Model, verdict: fit.Verdict) -> dict:
    """In the worker's own scene: write the model files, build the preview, and compare it with
    what the real branch gave on settings it never saw."""
    hou, job, folder = cooker.hou, cooker.job, cooker.folder
    original = [s["value"] for s in job["sliders"]]
    for parm, value in zip(cooker.parms, original):
        parm.set(value)
    cooker.node.cook()
    geo = cooker.node.geometry()
    geo.saveToFile(os.path.join(folder, "rest.bgeo.sc"))
    write_model_geometry(hou, model, os.path.join(folder, "model.bgeo.sc"))
    normals = _normals_on(geo)

    subnet, _ = build_network(hou, cooker.node, job, folder, normals, "check")
    out = subnet.node(OUT)
    count = verdict.samples["sealed"]
    sealed = sampling_for(job)[0].sealed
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
            return {"state": "refused", "message": f"The preview did not build: {said[:300]}"}
        points = np.frombuffer(bytes(got.pointFloatAttribValuesAsString("P")),
                               np.float32).reshape(-1, 3)
        if points.shape != truth.points.shape:
            return {"state": "refused",
                    "message": "The preview gave a different number of points."}
        slow_times.append(truth.seconds)
        worst = max(worst, float(np.linalg.norm(points - truth.points, axis=1).max()))
        apart = max(apart, float(np.linalg.norm(points - (rest + model.predict(values)),
                                                axis=1).max()))
    if not fast_times:
        return {"state": "refused", "message": "The preview could not be checked."}
    if not worst <= verdict.limit or not apart <= max(AGREE * verdict.diagonal, 1e-5, round_off):
        return {"state": "refused", "message": f"The preview built in Houdini does not match "
                f"the model: off by {worst:.3g} from the real branch and {apart:.3g} from the "
                f"model. Nothing was built in your scene."}
    fast, slow = float(np.median(fast_times)), float(np.median(slow_times))
    speedup = slow / fast if fast > 0 else float("inf")
    if speedup < float(job.get("min_speedup", MIN_SPEEDUP)):
        return {"state": "refused", "message": f"The preview is only {speedup:.1f} times "
                f"faster ({fast:.3f} s against {slow:.3f} s), not worth having."}
    return {"state": "done", "speedup": speedup, "fast_seconds": fast, "slow_seconds": slow,
            "network_worst": worst, "normals": normals}


def build(hou, job_folder: str) -> dict:
    """Add the preview in the artist's session, after they say yes. One undo step: the preview
    subnet, its switch and a note. ``node`` in the answer is the switch."""
    if not enabled():
        raise BuildRefusal("Previews are switched off. Set SYNAPSE_LEARN=1 to try them.")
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
    subnet, switch = build_network(hou, target, job, folder, result.get("normals", ""),
                                   note_text(result, job))
    record = json.dumps({"node": job["node"], "job": job_folder, "preview": subnet.path(),
                         "switch": switch.path()})
    for node in (subnet, switch):
        node.setUserData(USER_DATA_KEY, record)
    capture.step("dive_preview", [subnet.path(), switch.path()], hou)
    return {"node": switch.path(), "preview": subnet.path(), "claim": result["claim"],
            "source_check": status["state"]}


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
