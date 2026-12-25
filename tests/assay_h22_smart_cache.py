"""Smart file cache in Houdini 22.0.508, headless: what the cloud tests can't prove.

Run under scripts/run_sims_assays.ps1 -SmartCacheOnly (throwaway prefs, temp $HIP,
CPU OpenCL unless -Device GPU). In order, writing the receipt after every item:

1. Session, build and OpenCL device.
2. The sand pile is built twice, independently. Both are cooked live, frame by frame, and
   compared by point id: **live against live** sets the noise floor. The pass threshold
   for "cached equals live" is fixed from that floor and written to the receipt *before*
   anything is cached.
3. Reading the state cooks nothing (cook counts before and after), and says not cached.
4. Pre-cook: asks first; with the yes, 3 frames written and measured; a record is kept.
5. The full cache after it keeps those 3 frames and writes the rest into the same version.
   State: up to date.
6. **Cached against live** (this is also the truth check for kept pre-cook frames: frames
   4+ were cooked by a separate process that had to simulate 1-3 again): count, ids, P, v.
7. A second, plain full cache (v2) against v1 at the last frame.
8. An upstream edit makes it out of date and names the node; undoing it makes it up to
   date again.
9. Forecast against actual: the pre-cook's forecast and the real totals, with per-frame
   times, so the early-frame bias can be seen.
10. The MPM solver's checkpoint and export settings (names and values only; a checkpoint
    restart run is a separate test).
11. Live samples are saved (``--samples-out``) so a run on the other device can be
    compared with ``--compare-with``: CPU against GPU.

Nothing outside the temp folder is written. The container is destroyed only after the
cache reports done (which, since 5.107, means the TOP cook has closed).
"""
from __future__ import annotations

import argparse
import json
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

SCHEMA = "smart_cache_h22_assay/v1"
BUILD = "22.0.508"


def _args(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--tmp", required=True, help="an empty folder for the scene and caches")
    ap.add_argument("--frames", type=int, default=48)
    ap.add_argument("--device-label", default="cpu")
    ap.add_argument("--samples-out")
    ap.add_argument("--compare-with")
    ap.add_argument("--cache-timeout", type=float, default=1800.0)
    return ap.parse_args(argv)


def _sample(geo):
    ids = list(geo.pointIntAttribValues("id")) if geo.findPointAttrib("id") else []
    p = list(geo.pointFloatAttribValues("P"))
    v = list(geo.pointFloatAttribValues("v")) if geo.findPointAttrib("v") else []
    return {"n": len(geo.points()), "id": ids, "P": p, "v": v}


def _by_id(s, name):
    vals, out = s[name], {}
    for i, pid in enumerate(s["id"]):
        out[pid] = vals[3 * i:3 * i + 3]
    return out


def _diff(a, b):
    """Largest per-component difference of P and v, matched by id."""
    if a["n"] != b["n"] or sorted(a["id"]) != sorted(b["id"]):
        return {"same_points": False, "n": [a["n"], b["n"]]}
    out = {"same_points": True, "n": a["n"]}
    for name in ("P", "v"):
        if not a[name] or not b[name]:
            out[name] = None
            continue
        pa, pb = _by_id(a, name), _by_id(b, name)
        out[name] = max(abs(x - y) for k in pa for x, y in zip(pa[k], pb[k]))
    return out


def _cook_live(out_node, frames, keep):
    samples, times = {}, []
    for f in frames:
        hou.setFrame(f)
        t0 = time.perf_counter()
        out_node.cook(force=False)
        geo = out_node.geometry()
        times.append(round(time.perf_counter() - t0, 4))
        if f in keep:
            samples[f] = _sample(geo)
    return samples, times


def _wait(path, seconds):
    end = time.monotonic() + seconds
    out = C.status(path)
    while out.get("state") == "running" and time.monotonic() < end:
        time.sleep(0.5)
        out = C.status(path)
    return out


def _read(path):
    g = hou.Geometry()
    g.loadFromFile(path)
    return _sample(g)


def main():
    a = _args(sys.argv[1:])
    items, n = [], [0]
    doc = {"schema": SCHEMA, "run_id": uuid.uuid4().hex, "platform": platform.platform(),
           "device_label": a.device_label, "exit_status": "not_run", "items": []}

    def save(status="fail"):
        doc["items"] = [i.to_dict() for i in items]
        doc["exit_status"] = status
        RC.write_receipt(RC.finalize(doc, {"<TMP>": tempfile.gettempdir(), "<REPO>": _REPO,
                                           "<WORK>": a.tmp}), a.out)

    def new(desc):
        n[0] += 1
        it = RC.AssayItem(n[0], desc)
        items.append(it)
        return it

    if hou is None:
        save("not_run")
        return 1
    save()
    if os.listdir(a.tmp):
        new("temp folder is empty").failed("not empty; nothing was done")
        save()
        return 1
    frames = list(range(1, a.frames + 1))
    keep = {1, frames[len(frames) // 2], frames[-1]}
    container = twin = None
    try:
        it = new(f"session: build {BUILD}, scene saved in the temp folder, OpenCL device")
        hou.hipFile.clear(suppress_save_prompt=True)
        hou.hipFile.save(os.path.join(a.tmp, "smart.hip"))
        from assay_h22_sims_cook import _device_kind, _ocl_device
        dev = _ocl_device()
        doc["opencl_device"] = {"kind": _device_kind(dev), "info": dev}
        build = hou.applicationVersionString()
        ok = build == BUILD and RC.is_under(hou.text.expandString("$HIP"), a.tmp)
        (it.passed if ok else it.failed)({"build": build, "device": doc["opencl_device"]})
        save()
        if not ok:
            return 1

        # --- live against live
        it = new("live against live: two independent sand piles cooked frame by frame; the "
                 "difference by id sets the noise floor and the pass threshold")
        container = hou.node("/obj").createNode("geo", "smart_a")
        twin = hou.node("/obj").createNode("geo", "smart_b")
        built = R.mpm_sand_pile(container)
        built_b = R.mpm_sand_pile(twin)
        cache = hou.node(R.cache_sim_versioned(hou.node(built["sim_node"]), name="sand_cache",
                                               frame_range=(frames[0], frames[-1]))["cache_node"])
        live_a, times_a = _cook_live(hou.node(built["sim_node"]), frames, keep)
        live_b, _ = _cook_live(hou.node(built_b["sim_node"]), frames, keep)
        floor = {f: _diff(live_a[f], live_b[f]) for f in sorted(keep)}
        worst = max((d.get("P") or 0.0) for d in floor.values()) if all(
            d["same_points"] for d in floor.values()) else None
        threshold = max(1e-5, 2.0 * worst) if worst is not None else None
        doc["threshold_fixed_before_caching"] = threshold
        (it.passed if threshold is not None else it.failed)(
            {"floor_by_frame": floor, "threshold": threshold, "live_seconds_per_frame": times_a})
        if a.samples_out:
            with open(a.samples_out, "w", encoding="utf-8") as fh:
                json.dump({"device": a.device_label, "frames": frames,
                           "samples": {str(k): v for k, v in live_a.items()}}, fh)
        hou.hipFile.save()
        save()

        # --- state cooks nothing
        it = new("reading the state cooks nothing and says not cached")
        solver = hou.node(built["nodes"]["solver"])
        before = solver.cookCount()
        st = C.check(cache.path())
        after = solver.cookCount()
        (it.passed if before == after and st["state"] == "not_cached" else it.failed)(
            {"state": st["state"], "says": st["says"], "solver_cooks": [before, after]})
        save()

        # --- pre-cook
        it = new("pre-cook: asks first; with the yes writes 3 frames, measures them, keeps a record")
        asked = C.precook(cache.path())
        started = C.precook(cache.path(), confirmed=True)
        done = _wait(cache.path(), a.cache_timeout)
        recs = S.read_records(cache)
        pre = next((r for r in reversed(recs) if r["kind"] == "precook"), None)
        fpr = (pre or {}).get("fingerprint") or {}
        ok = (asked["state"] == "needs_yes" and started["state"] == "running"
              and started.get("upstream_read") is True
              and done["state"] == "complete" and pre is not None
              and len(pre["actual"]["frames"]) == 3
              and fpr.get("nodes") and not fpr.get("unread") and not fpr.get("blind"))
        (it.passed if ok else it.failed)({"asked": asked["says"], "started": started["says"],
                                          "done": done["says"],
                                          "fingerprint": {"nodes": len(fpr.get("nodes") or {}),
                                                          "blind": fpr.get("blind"),
                                                          "unread": fpr.get("unread")},
                                          "record": pre and {k: pre[k] for k in
                                                             ("frames", "actual", "ended")}})
        save()

        # --- full cache keeps the pre-cook frames
        it = new("full cache after the pre-cook: same version, starts at frame 4, then up to date")
        q = C.start(cache.path())
        run = C.start(cache.path(), confirmed=True)
        done_full = _wait(cache.path(), a.cache_timeout)
        st = C.check(cache.path())
        ok = (q.get("version") == pre["version"] and q.get("first") == 4
              and done_full["state"] == "complete" and st["state"] == "up_to_date")
        (it.passed if ok else it.failed)({"question": q["says"], "run": run["says"],
                                          "done": done_full["says"], "check": st["says"]})
        save()

        # --- cached against live
        it = new("cached against live by id at the first, middle and last frame, within the "
                 "threshold fixed above (frames 4+ came from a process that re-simulated 1-3)")
        paths = {f: cache.parm("sopoutput").evalAtFrame(f) for f in keep}
        cmp = {f: _diff(live_a[f], _read(paths[f])) for f in sorted(keep)}
        ok = threshold is not None and all(
            d["same_points"] and d["P"] is not None and d["P"] <= threshold
            and (d["v"] is None or d["v"] <= max(threshold, 1e-5) * 10) for d in cmp.values())
        (it.passed if ok else it.failed)({"by_frame": cmp, "threshold": threshold})
        save()

        # --- a plain full cache against the kept one
        it = new("a plain full cache (no pre-cook, next version) against the kept one at the "
                 "last frame")
        last_v = cache.parm("sopoutput").evalAtFrame(frames[-1])
        C.start(cache.path())
        C.start(cache.path(), confirmed=True)
        plain = _wait(cache.path(), a.cache_timeout)
        last_plain = cache.parm("sopoutput").evalAtFrame(frames[-1])
        d = _diff(_read(last_v), _read(last_plain)) if plain["state"] == "complete" else None
        ok = bool(d and d["same_points"] and threshold is not None and d["P"] <= threshold)
        (it.passed if ok else it.failed)({"done": plain["says"], "diff": d})
        save()

        # --- out of date, named
        it = new("an upstream edit makes it out of date and names the node; undoing it does not")
        # 22.0.508 catalogue: mpmsolver's substeprange is a 2-component tuple, so
        # parm("substeprange") is None there; cflcondition is a plain float on the solver.
        sub = solver.parm("cflcondition") or solver.parm("globalsubsteps")
        cache.parm("version").set(pre["version"])
        old = sub.eval()
        with hou.undos.group("assay edit"):
            sub.set(old * 0.5 if isinstance(old, float) and old else (old or 0) + 1)
        st_edit = C.check(cache.path())
        hou.undos.performUndo()
        st_back = C.check(cache.path())
        ok = (st_edit["state"] == "out_of_date" and solver.path() in st_edit["says"]
              and st_back["state"] == "up_to_date")
        (it.passed if ok else it.failed)({"edited": st_edit["says"], "undone": st_back["says"]})
        save()

        # --- the smart-layer test: friction changed, "is it cached?" and "is it up to date?"
        it = new("friction changed with Load from Disk on: status and check both say out of "
                 "date and name the solver; moving a node does not")
        fr = solver.parm("groundfriction")
        if fr is None:
            it.failed({"why": "no groundfriction parm on " + solver.path()})
        else:
            cache.parm("loadfromdisk").set(1)
            old_fr = fr.eval()
            with hou.undos.group("assay friction"):
                fr.set(old_fr * 1.5 if old_fr else 0.5)
            st_status = C.status(cache.path())
            st_check = C.check(cache.path())
            hou.undos.performUndo()
            x, y = solver.position()
            solver.setPosition((x + 3.0, y - 2.0))           # a layout move only
            st_moved = C.check(cache.path())
            ok = (st_check["state"] == "out_of_date" and solver.path() in st_check["says"]
                  and st_status.get("check") == "out_of_date"
                  and "no longer matches" in st_status["says"]
                  and st_moved["state"] == "up_to_date")
            (it.passed if ok else it.failed)({"status": st_status["says"],
                                              "check": st_check["says"],
                                              "after_move": st_moved["says"]})
            cache.parm("loadfromdisk").set(0)
        save()

        # --- forecast against actual
        it = new("forecast against actual: the pre-cook's forecast, the real totals, per-frame times")
        full = next((r for r in reversed(S.read_records(cache)) if r["kind"] == "cache"
                     and r["version"] == pre["version"]), None)
        fc = S.forecast(pre["actual"]["frames"], frames, restart=True)
        # The full cache's record already holds the kept pre-cook frames (run 5: 48 frames,
        # 1-3 first), so its totals are the real ones. Add the pre-cook only if they aren't.
        pa = pre["actual"]
        kept = full and {m["frame"] for m in pa["frames"]} <= \
            {m["frame"] for m in full["actual"]["frames"]}
        actual_t = full and ((full["actual"]["total_seconds"] or 0)
                             + (0 if kept else (pa["total_seconds"] or 0)))
        actual_b = full and ((full["actual"]["total_bytes"] or 0)
                             + (0 if kept else (pa["total_bytes"] or 0)))
        detail = {"forecast": {k: fc.get(k) for k in ("time_low", "time_high", "disk_low",
                                                        "disk_high", "restart_seconds", "why")},
                  "actual_seconds": actual_t, "actual_bytes": actual_b,
                  "pre_cook_frames_in_the_cache_record": kept,
                  "per_frame": full and (full["actual"]["frames"] if kept
                                         else pa["frames"] + full["actual"]["frames"])}
        if actual_b and fc["disk_low"]:
            detail["disk_low_error"] = (fc["disk_low"] - actual_b) / actual_b
        if actual_t and fc["time_low"]:
            detail["time_low_error"] = (fc["time_low"] - actual_t) / actual_t
        # pass: both low ends really are lower bounds, and disk is within 25% of the truth
        ok = (detail.get("disk_low_error") is not None
              and -0.25 <= detail["disk_low_error"] <= 0
              and detail.get("time_low_error") is not None and detail["time_low_error"] <= 0)
        (it.passed if ok else it.failed)(detail)
        save()

        # --- Save As under a new name: a $HIPNAME path points at an empty folder
        it = new("after Save As under a new name, check says where the last cache is")
        raw_dir = cache.parm("cachedir").unexpandedString() if cache.parm("cachedir") else ""
        if "HIPNAME" not in raw_dir and "HIPNAME" not in cache.parm("basename").unexpandedString():
            it.passed({"note": "this File Cache's path does not use $HIPNAME", "path": raw_dir})
        else:
            renamed = os.path.join(os.path.dirname(hou.hipFile.path()), "renamed_scene.hip")
            hou.hipFile.save(renamed)
            st = C.check(cache.path())
            (it.passed if st["state"] == "moved" else it.failed)({"says": st["says"]})
        save()

        # --- restart offered?
        it = new("MPM solver parameters that could restart from a cached frame (names only)")
        names = [p.name() for p in solver.parms()
                 if any(w in p.name().lower() for w in ("restart", "resume", "checkpoint", "startframe",
                                                       "exportf", "exportc"))]
        it.passed({"candidates": {k: solver.parm(k).eval() for k in names},
                   "note": "a checkpoint restart run is not attempted here; SideFX documents "
                           "checkpoints for resuming, and they are off by default"})
        save()

        # --- a merged object that moves
        it = new("an Object Merge upstream (Into This Object): moving the merged object or "
                 "its parent makes it out of date and names it; moving it back does not")
        rig = hou.node("/obj").createNode("null", "smart_rig")
        mover = hou.node("/obj").createNode("geo", "smart_mover")
        box = mover.createNode("box", "box1")
        mover.setFirstInput(rig)
        om = container.createNode("object_merge", "merge_in")
        om.parm("objpath1").set(box.path())
        om.parm("xformtype").set("local")                 # Into This Object, set by token
        mg = container.createNode("merge", "merge_mover")
        feed = cache.inputs()[0]
        mg.setInput(0, feed)
        mg.setInput(1, om)
        cache.setInput(0, mg)
        try:
            cframes = C._full_frames(cache, hou)
            base = S.fingerprint(cache, hou, cframes)

            def now():
                return S.compare(base, S.fingerprint(cache, hou, cframes))
            mover.parm("tx").set(1.0)
            moved = now()
            mover.parm("tx").set(0.0)
            back = now()
            rig.parm("ty").set(2.0)
            parent = now()
            rig.parm("ty").set(0.0)
            om.parm("xformtype").set("none")
            base_none = S.fingerprint(cache, hou, cframes)
            mover.parm("tx").set(3.0)
            none_moved = S.compare(base_none, S.fingerprint(cache, hou, cframes))
            mover.parm("tx").set(0.0)
            ok = (moved["changed"] and any(mover.path() in r for r in moved["reasons"])
                  and not back["changed"]
                  and parent["changed"] and any(rig.path() in r for r in parent["reasons"])
                  and not none_moved["changed"] and not base["blind"])
            (it.passed if ok else it.failed)({"moved": moved["reasons"], "back": back["reasons"],
                                              "parent": parent["reasons"],
                                              "none_moved": none_moved["reasons"],
                                              "blind": base["blind"]})
        finally:
            cache.setInput(0, feed)
            for n in (mg, om, mover, rig):
                n.destroy()
        save()

        # --- CPU against GPU
        if a.compare_with:
            it = new("this device against the other run's live samples (CPU against GPU)")
            with open(a.compare_with, encoding="utf-8") as fh:
                other = json.load(fh)
            d = {f: _diff(live_a[int(f)], s) for f, s in other["samples"].items()
                 if int(f) in live_a}
            ok = threshold is not None and all(x["same_points"] and x["P"] <= threshold
                                               for x in d.values())
            (it.passed if ok else it.failed)({"other": other["device"], "by_frame": d,
                                              "threshold": threshold})
            save()
    except Exception:  # noqa: BLE001
        new("unexpected error").failed(traceback.format_exc())
        save()
    finally:
        save()
        for node in (container, twin):
            if node is not None:
                try:
                    node.destroy()
                except Exception:  # noqa: BLE001
                    pass
    status = "pass" if items and all(i.status == "pass" for i in items) else "fail"
    save(status)
    print(f"SMART_CACHE status={status}")
    for i in items:
        print(f"  [{i.status}] {i.item}: {i.description[:100]}")
    return 0 if status == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
