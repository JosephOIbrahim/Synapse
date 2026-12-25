"""What the smart cache counts as "upstream" in each state of one scene, Houdini 22.0.508.

Run under scripts/run_sims_assays.ps1 -SmartStatesOnly (throwaway prefs, temp $HIP, CPU
OpenCL). No window, writes only into its temp folder, caches nothing. It builds the same sand
pile as tests/assay_h22_smart_cache.py and reads the fingerprint in each of these states:

  built, fresh load (read twice), cooked, edited, undone, cooked again, reopened,
  container moved (and back), merged object moved (and back), Save As.

It also records whether reading a just-loaded scene marks it as changed (the reading syncs
delayed asset definitions).

For each state it writes the upstream list (key, path, read for its transform only), the
"can't tell" entries, what compare() says against the fresh load and against the state
before, and what node.references() lists for every node in the container that links out of
itself. The last part shows which links come and go with cooking; the fingerprint no longer
uses it. "container moved" also cooks frames 1 to 3 before and after moving the object, to
show whether the object's transform reaches the simulated points.

Paths and parameter names only: no node code or other SideFX text goes into the receipt.
"""
from __future__ import annotations

import argparse
import os
import platform
import sys
import tempfile
import time
import traceback
import uuid

try:
    import hou  # hython only
except ImportError:
    hou = None  # type: ignore

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_REPO, "python"))
sys.path.insert(0, os.path.join(_REPO, "tests"))

from synapse.sims import cache_control as C  # noqa: E402
from synapse.sims import h22_recipes as R  # noqa: E402
from synapse.sims import receipt as RC  # noqa: E402
from synapse.sims import smart_cache as S  # noqa: E402

SCHEMA = "smart_cache_states_probe/v1"
BUILD = "22.0.508"


def _args(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--tmp", required=True, help="an empty folder for the scene")
    ap.add_argument("--frames", type=int, default=48)
    return ap.parse_args(argv)


def _raw_links(container):
    """node.references() for every node in the container that links outside itself."""
    out = {}
    for node in [container] + list(container.allSubChildren()):
        base = node.path().rstrip("/") + "/"
        try:
            refs = node.references(include_children=False)
        except Exception as exc:  # noqa: BLE001 -- recorded, not fatal
            out[node.path()] = [f"<{type(exc).__name__}>"]
            continue
        far = sorted(r.path() for r in refs if not r.path().startswith(base))
        if far:
            out[node.path()] = far
    return out


def _track(node, at):
    """P of every point by id, at each frame in ``at``, cooking forward from frame 1."""
    out = {}
    for f in range(1, max(at) + 1):
        hou.setFrame(f)
        node.cook(force=False)
        if f in at:
            geo = node.geometry()
            ids = geo.pointIntAttribValues("id") if geo.findPointAttrib("id") else \
                range(len(geo.points()))
            pos = geo.pointFloatAttribValues("P")
            out[f] = {i: pos[3 * k:3 * k + 3] for k, i in enumerate(ids)}
    return out


def _change(a, b):
    out = {}
    for f in a:
        same = set(a[f]) == set(b[f])
        out[f] = {"points": [len(a[f]), len(b[f])], "same_ids": same,
                  "largest": max((abs(x - y) for i in a[f] if i in b[f]
                                  for x, y in zip(a[f][i], b[f][i])), default=None)}
    return out


def _cook_to(node, last):
    for f in range(1, last + 1):
        hou.setFrame(f)
        node.cook(force=False)


def main():
    a = _args(sys.argv[1:])
    doc = {"schema": SCHEMA, "run_id": uuid.uuid4().hex, "platform": platform.platform(),
           "exit_status": "not_run", "hfs_env": bool(os.environ.get("HFS")), "states": [],
           "items": []}
    items = []

    def save(status="fail"):
        # finalize() reads "items": one per state read, pass when the reading finished.
        doc["items"] = [i.to_dict() for i in items]
        doc["exit_status"] = status
        RC.write_receipt(RC.finalize(doc, {"<TMP>": tempfile.gettempdir(), "<REPO>": _REPO,
                                           "<WORK>": a.tmp}), a.out)

    if hou is None:
        save("not_run")
        return 1
    if os.listdir(a.tmp):
        doc["error"] = "temp folder not empty; nothing was done"
        save()
        return 1
    frames = list(range(1, a.frames + 1))
    first = {}
    prev = {}
    nodes = {}

    def read(state, note=None, base=None):
        cache = hou.node(nodes["cache"])
        t0 = time.perf_counter()
        fpr = S.fingerprint(cache, hou, frames)
        it = RC.AssayItem(len(items) + 1, f"state: {state}")
        items.append(it)
        row = {"state": state, "fingerprint_seconds": round(time.perf_counter() - t0, 3),
               "inside_nodes": {e["path"]: e["inside"].get("nodes")
                                for e in fpr["nodes"].values() if e.get("inside")},
               "upstream": sorted([k, e["path"], bool(e.get("transform_only"))]
                                  for k, e in fpr["nodes"].items()),
               "blind": fpr["blind"],
               "object_space": {e["path"]: e.get("object_space") or
                                (e.get("inside") or {}).get("object_space")
                                for e in fpr["nodes"].values()
                                if e.get("object_space") or
                                (e.get("inside") or {}).get("object_space")},
               "sidefx_assets": sorted(e["path"] for e in fpr["nodes"].values()
                                       if (e.get("hda") or {}).get("sidefx")),
               "vs_fresh_load": S.compare(base or first.get("fp") or fpr, fpr)["reasons"],
               "vs_before": S.compare(prev.get("fp") or fpr, fpr)["reasons"],
               "references_now": _raw_links(hou.node(nodes["container"]))}
        if note:
            row["note"] = note
        doc["states"].append(row)
        prev["fp"] = fpr
        summary = {"upstream": len(row["upstream"]), "blind": len(row["blind"]),
                   "vs_fresh_load": len(row["vs_fresh_load"])}
        # The sim's own object must not be upstream: moving it doesn't move the pile (run 5).
        # One exception: the probe's own Object Merge set to Into This Object really does
        # take the object's transform, under a ">x" key of that merge.
        own = [u for u in row["upstream"] if u[1] == nodes["container"]
               and not (nodes.get("merge_key") and u[0].startswith(nodes["merge_key"] + ">x"))]
        if own:
            it.failed(dict(summary, own_object_upstream=own))
        else:
            it.passed(summary)
        save()
        print(f"[{state}] upstream {len(row['upstream'])}, blind {len(row['blind'])}, "
              f"vs fresh load: {row['vs_fresh_load'] or 'unchanged'}")
        return fpr

    try:
        hou.hipFile.clear(suppress_save_prompt=True)
        hip = os.path.join(a.tmp, "states.hip")
        hou.hipFile.save(hip)
        doc["build"] = hou.applicationVersionString()
        if doc["build"] != BUILD or not RC.is_under(hou.text.expandString("$HIP"), a.tmp):
            doc["error"] = "wrong build or $HIP outside the temp folder"
            save()
            return 1
        container = hou.node("/obj").createNode("geo", "smart_a")
        built = R.mpm_sand_pile(container)
        cache = hou.node(R.cache_sim_versioned(hou.node(built["sim_node"]), name="sand_cache",
                                               frame_range=(frames[0], frames[-1]))["cache_node"])
        nodes.update(container=container.path(), cache=cache.path(),
                     sim=built["sim_node"], solver=built["nodes"]["solver"])
        read("built")
        hou.hipFile.save()
        hou.hipFile.load(hip, suppress_save_prompt=True)
        dirty_before = hou.hipFile.hasUnsavedChanges()
        first["fp"] = read("fresh load")
        # Reading syncs delayed asset definitions: does that mark a clean scene as changed?
        doc["unsaved_changes_after_load"] = {"before_reading": dirty_before,
                                             "after_reading": hou.hipFile.hasUnsavedChanges()}
        read("fresh load, read again", "nothing done in between: must equal the first")
        _cook_to(hou.node(nodes["sim"]), 3)
        read("cooked", "frames 1 to 3 cooked live")
        solver = hou.node(nodes["solver"])
        sub = solver.parm("cflcondition")
        with hou.undos.group("probe edit"):
            sub.set(sub.eval() * 0.5)
        read("edited", "solver cflcondition halved, one undo step")
        hou.undos.performUndo()
        read("undone", "that edit undone, not cooked")
        _cook_to(hou.node(nodes["sim"]), 3)
        read("cooked again")
        hou.hipFile.save()
        hou.hipFile.load(hip, suppress_save_prompt=True)
        dirty_before = hou.hipFile.hasUnsavedChanges()
        read("reopened", "saved and loaded again, not cooked")
        doc["unsaved_changes_after_reopen"] = {"before_reading": dirty_before,
                                               "after_reading": hou.hipFile.hasUnsavedChanges()}

        # --- the container object moved: does its transform reach the simulated points?
        # Every point, matched by id, at frames 4, 8 and 12, moved in x and turned in y.
        container = hou.node(nodes["container"])
        sim = hou.node(nodes["sim"])
        before = _track(sim, (4, 8, 12))
        container.parm("tx").set(5.0)
        container.parm("ry").set(30.0)
        after = _track(sim, (4, 8, 12))
        read("container moved", {"tx": 5.0, "ry": 30.0,
                                 "largest_change_in_P_by_frame": _change(before, after)})
        container.parm("ry").set(0.0)
        container.parm("tx").set(0.0)
        _cook_to(sim, 3)
        read("container moved back")

        # --- a merged object that moves (as in the assay's Object Merge item)
        rig = hou.node("/obj").createNode("null", "smart_rig")
        mover = hou.node("/obj").createNode("geo", "smart_mover")
        box = mover.createNode("box", "box1")
        mover.setFirstInput(rig)
        cache = hou.node(nodes["cache"])
        om = container.createNode("object_merge", "merge_in")
        om.parm("objpath1").set(box.path())
        om.parm("xformtype").set("local")
        mg = container.createNode("merge", "merge_mover")
        feed = cache.inputs()[0]
        mg.setInput(0, feed)
        mg.setInput(1, om)
        cache.setInput(0, mg)
        nodes["merge_key"] = None
        fp_merge = S.fingerprint(hou.node(nodes["cache"]), hou, frames)
        nodes["merge_key"] = next((k for k, e in fp_merge["nodes"].items()
                                   if e["path"] == om.path()), None)
        merged = read("merge added")
        mover.parm("tx").set(1.0)
        read("merged object moved", "smart_mover tx 1", base=merged)
        mover.parm("tx").set(0.0)
        read("merged object moved back", base=merged)
        cache.setInput(0, feed)
        for n in (mg, om, mover, rig):
            n.destroy()
        nodes["merge_key"] = None
        read("merge removed")

        # --- Save As under a new name
        hou.hipFile.save(os.path.join(a.tmp, "renamed_states.hip"))
        read("Save As", "saved as renamed_states.hip")
        out = C.check(nodes["cache"])
        doc["check_after_save_as"] = {"state": out["state"], "says": out["says"]}
        ok = bool(items) and all(i.status == "pass" for i in items)
        save("pass" if ok else "fail")
        if not ok:
            return 1
    except Exception:  # noqa: BLE001
        doc["error"] = traceback.format_exc()
        save()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
