"""Ask the original, here and now, how far off the preview is; keep the answer; try again.

A preview cannot promise anything about settings nobody measured, so the one reliable
question is about the setting in hand. :func:`check_here` cooks the original at the sliders
as they stand and compares. The answers are kept in ``checks.json`` beside the model, and
:func:`improve` fits again with the settings that were off, judged on a fresh sealed set.
"""
from __future__ import annotations

import json
import logging
import os
import time

import numpy as np

from . import enabled, fit, job as jobs, network, store, worker, xray

logger = logging.getLogger(__name__)

CHECKS = "checks.json"
MOST_AT_ONCE = 8            # settings that were off, worst first, added in one new try
OFF = "Previews are switched off. Set SYNAPSE_LEARN=1 to try them."


def checks(folder: str) -> list:
    """Every setting checked so far, oldest first."""
    return store.read_json(os.path.join(folder, CHECKS)) or []


def checks_line(folder: str) -> str:
    """"Checked at N settings, M were off." for a card or a note."""
    seen = checks(folder)
    off = sum(not c["good"] for c in seen)
    return (f"Checked at {len(seen)} setting{'s' if len(seen) != 1 else ''}, "
            f"{off} {'was' if off == 1 else 'were'} off.")


def _cannot(message: str) -> dict:
    return {"state": "cannot_tell", "message": message, "text": "I can't tell. " + message}


def _record_on(node) -> dict:
    try:
        return json.loads(node.userData(network.USER_DATA_KEY) or "")
    except (ValueError, TypeError, AttributeError):
        return {}


def _find(hou, what):
    """``(job folder, preview subnet or None, switch or None)`` from a folder, a path or a node."""
    if isinstance(what, str) and os.path.isdir(what):
        folder = what
        data = store.read_json(os.path.join(folder, "job.json")) or {}
        target = hou.node(data.get("node", ""))
        for child in (target.parent().children() if target is not None else ()):
            kept = _record_on(child)
            if kept.get("job") == folder:
                return folder, hou.node(kept["preview"]), hou.node(kept["switch"])
        return folder, None, None
    node = hou.node(what) if isinstance(what, str) else what
    kept = _record_on(node) if node is not None else {}
    if not kept:
        return None, None, None
    return kept["job"], hou.node(kept["preview"]), hou.node(kept["switch"])


def _points(hou, node):
    node.cook()
    geo = node.geometry()
    if geo is None:
        raise hou.OperationFailed("no geometry")
    return worker.read_points(geo)


def check_here(hou, folder_or_node, yes: bool = False) -> dict:
    """Cook the original at the sliders as they stand and compare the preview with it.

    ``folder_or_node``: the job folder, or the preview or its switch (node or path). It cooks
    in the artist's session, so without ``yes`` it only answers ``needs_yes``; show ``text``.
    It moves no slider. With ``yes`` the answer is ``checked`` (show ``text``; also ``good``,
    ``worst`` and ``limit`` in scene units, ``worst_point``, ``position``, ``where``,
    ``values``, ``note``) or ``cannot_tell`` with the reason.
    """
    if not enabled():
        return _cannot(OFF)
    folder, preview, switch = _find(hou, folder_or_node)
    data = store.read_json(os.path.join(folder, "job.json")) if folder else None
    result = store.read_json(os.path.join(folder, "result.json")) if folder else None
    if not data or not result or "verdict" not in result or result.get("state") != "done":
        return _cannot("There is no preview here to check.")
    target = hou.node(data["node"])
    if target is None:
        return _cannot(f"{data['node']} is gone from the scene.")
    writer = worker.writes_files(target)
    if writer:
        return _cannot(f"{writer} writes a file when it cooks, so I won't cook it.")
    parms = [hou.parm(s["parm"]) for s in data["sliders"]]
    if any(p is None for p in parms):
        return _cannot("A slider the preview learned is gone from the scene.")
    if not yes:
        took = result.get("cook_seconds") or 0.0
        cost = f" The last measured cook took {took:.2g} s." if took else ""
        return {"state": "needs_yes",
                "text": f"This cooks {data['node']} and the preview at the sliders as they are "
                        f"now.{cost} It moves nothing. The answer is kept with the model. OK?"}

    names = [s["name"] for s in data["sliders"]]
    values = [float(p.eval()) for p in parms]
    model = fit.Model.load(os.path.join(folder, "model.npz"))
    outside = model.out_of_range(values)
    try:
        true = _points(hou, target)
        if preview is not None:
            shown = _points(hou, preview.node(network.OUT))
        else:       # not added to the scene yet: what it would show
            rest = store.read_sample(worker.sample_path(folder, [s["value"] for s in data["sliders"]]))
            if rest is None:
                return _cannot("The measured shape is no longer in the job folder.")
            shown = rest.points + model.predict(values)
    except hou.OperationFailed as exc:
        return _cannot(f"It did not cook here: {str(exc)[:200]}")

    limit = float(result["verdict"]["limit"])
    changed = network.stale(hou, target, data.get("fingerprint"), data["sliders"])["state"]
    at = ", ".join(f"{n}={v:.4g}" for n, v in zip(names, values))
    if shown.shape != true.shape or len(true) == 0:
        worst, point, position, where = None, -1, None, "the number of points differs"
        good = False
        lines = [f"Not good here ({at}): the original has {len(true)} points and the preview "
                 f"{len(shown)}."]
    else:
        miss = np.linalg.norm(true - shown, axis=1)
        point = int(np.nan_to_num(miss, nan=np.inf).argmax())
        worst = float(miss[point])
        good = bool(worst <= limit)
        position = [float(v) for v in true[point]]
        where = xray.where_words(true, miss >= 0.5 * worst) if worst > 0 else ""
        lines = [f"{'Good' if good else 'Not good'} here ({at}). The worst point is off by "
                 f"{worst:.3g} units; the limit is {limit:.3g}."]
        if not good:
            lines.append(f"Worst at point {point} ({position[0]:.3g}, {position[1]:.3g}, "
                         f"{position[2]:.3g})" + (f", {where}." if where else "."))
    if outside:
        lines.append(f"{', '.join(outside)} is outside the measured range.")
    if changed == "changed":
        lines.append("The original has changed since it was measured. Learn it again.")
    elif changed == "cannot_tell":
        lines.append("I couldn't check whether the original changed since it was measured.")
    lines.append("This says nothing about other settings.")

    entry = {"values": values, "worst": worst, "good": good, "point": point,
             "outside": outside, "changed": changed == "changed",
             "when": time.strftime("%Y-%m-%d %H:%M")}
    kept = [c for c in checks(folder) if not np.allclose(c["values"], values, rtol=0, atol=1e-9)]
    store.write_json(os.path.join(folder, CHECKS), kept + [entry])
    note = checks_line(folder)
    if switch is not None:
        with network._one_undo(hou, "SYNAPSE: note the preview check"):
            network._label(hou, switch, "PREVIEW SWITCH. Gives the original unless Show "
                                        f"preview is on. {note}")
    lines.append(note)
    return {"state": "checked", "good": good, "worst": worst, "limit": limit,
            "worst_point": point, "position": position, "where": where,
            "values": dict(zip(names, values)), "note": note, "text": " ".join(lines)}


def improve(hou, folder: str, yes: bool = False, **start) -> dict:
    """Fit again with the settings that :func:`check_here` found off.

    Measures at each of them and close beside it, then judges the new model on a sealed set
    that was never used for anything. It either gets a preview that repeats those settings
    within the limit, or refuses with the reason. The preview in the scene is not touched.
    Without ``yes`` answers ``needs_yes`` (show ``text``); with it, ``started`` and ``job``
    (poll it like ``job.start``'s; ``result["there"]`` says how far off it is now at each
    setting that was off; add it with ``network.build``). ``nothing`` when nothing was off.
    ``start`` is passed to ``job.start``.
    """
    if not enabled():
        return _cannot(OFF)
    data = store.read_json(os.path.join(folder, "job.json"))
    if not data:
        return _cannot("There is no model here.")
    off = [c for c in checks(folder) if not c["good"] and not c["outside"] and not c["changed"]
           and c["worst"] is not None]
    off = sorted(off, key=lambda c: -c["worst"])[:MOST_AT_ONCE]
    if not off:
        return {"state": "nothing", "text": "No checked setting inside the measured ranges was "
                                            "off, so there is nothing to add."}
    try:
        planned = jobs.plan(hou, data["node"],
                            [{k: s[k] for k in ("parm", "lo", "hi", "name")} for s in data["sliders"]],
                            "learn")
        text = (f"Measure {data['node']} again at and around {len(off)} setting"
                f"{'s' if len(off) != 1 else ''} that were off, then fit again and check it on "
                f"settings never used before. It may still be refused. The preview you have "
                f"now is not touched. " + planned["text"])
        if not yes:
            return {"state": "needs_yes", "text": text}
        running = jobs.start(hou, planned, yes=True, improve_from=folder,
                             added=[c["values"] for c in off], **start)
    except jobs.PlanRefusal as no:
        return _cannot(str(no))
    return {"state": "started", "job": running, "text": text}
