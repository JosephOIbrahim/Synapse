"""What the smart cache counts as "upstream" in each state of one scene, Houdini 22.0.508.

Run under scripts/run_sims_assays.ps1 -SmartStatesOnly (throwaway prefs, temp $HIP, CPU
OpenCL). No window, writes only into its temp folder, caches nothing. It builds the same sand
pile as tests/assay_h22_smart_cache.py and reads the fingerprint in each of these states:

  built, fresh load, cooked, edited, undone, cooked again, reopened, container moved,
  merged object moved (and moved back), Save As.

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


def _points(node, n=3):
    geo = node.geometry()
    pts = geo.points()[:n]
    return [list(p.position()) for p in pts], len(geo.points())


def _cook_to(node, last):
    for f in range(1, last + 1):
        hou.setFrame(f)
        node.cook(force=False)


def main():
    a = _args(sys.argv[1:])
    doc = {"schema": SCHEMA, "run_id": uuid.uuid4().hex, "platform": platform.platform(),
           "exit_status": "not_run", "hfs_env": bool(os.environ.get("HFS")), "states": []}

    def save(status="fail"):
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
        row = {"state": state, "fingerprint_seconds": round(time.perf_counter() - t0, 3),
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
        first["fp"] = read("fresh load")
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
        read("reopened", "saved and loaded again, not cooked")

        # --- the container object moved: does its transform reach the simulated points?
        container = hou.node(nodes["container"])
        sim = hou.node(nodes["sim"])
        _cook_to(sim, 3)
        before, count = _points(sim)
        container.parm("tx").set(5.0)
        _cook_to(sim, 3)
        after, count_after = _points(sim)
        diff = max((abs(x - y) for p, q in zip(before, after) for x, y in zip(p, q)),
                   default=None)
        read("container moved", {"tx": 5.0, "points_at_frame_3": [count, count_after],
                                 "largest_change_in_P_of_3_points": diff})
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
        merged = read("merge added")
        mover.parm("tx").set(1.0)
        read("merged object moved", "smart_mover tx 1", base=merged)
        mover.parm("tx").set(0.0)
        read("merged object moved back", base=merged)
        cache.setInput(0, feed)
        for n in (mg, om, mover, rig):
            n.destroy()
        read("merge removed")

        # --- Save As under a new name
        hou.hipFile.save(os.path.join(a.tmp, "renamed_states.hip"))
        read("Save As", "saved as renamed_states.hip")
        out = C.check(nodes["cache"])
        doc["check_after_save_as"] = {"state": out["state"], "says": out["says"]}
        save("pass")
    except Exception:  # noqa: BLE001
        doc["error"] = traceback.format_exc()
        save()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
