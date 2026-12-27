"""tests/assay_h22_sims_cook.py -- build and cook every sims recipe in a fresh H22 session.

Runs in a real hython (never plain python). In order:

1. Fresh session: clear the scene, save it into a temp folder so ``$HIP`` (and ``$JOB``)
   point there. Every cache is written under that folder; nothing goes near a project.
2. Environment: the runner (scripts/run_sims_assays.ps1) sets HOUDINI_OCL_DEVICETYPE=CPU
   and a temp HOUDINI_USER_PREF_DIR before hython starts -- an env var set from inside
   hython is too late for OpenCL. UNVERIFIED: that the env var is what selects the CPU
   (it is not in the local H22 help).
3. OpenCL device: read before the cooks and again after them, and both readings go in
   the receipt (``opencl_device``) and in every MPM cook item, so the device that actually
   ran is on record. MPM is OpenCL. If the device is not a CPU the MPM cook items FAIL
   with the reason (never a silent skip) unless ``--allow-non-cpu`` is given; if the
   device cannot be read at all, the device item fails.
4. ``mpm_sand_pile`` and ``mpm_jello_drop``: build in a disposable container, cook frame by
   frame from the start frame (<= 24 frames), run ``synapse.sims.qc`` every frame
   (point count, NaN in P/v, bounds, floor, max speed, attributes), then a stuck-sim
   check first -> last frame, and a check that the grains moved along X and Z alike, on
   the processor and on a graphics card (``-Device GPU``). Wall time is recorded against a per-recipe budget.
5. ``cache_sim_versioned`` on the sand sim, written through ``synapse.sims.cache_control``
   (the one write path): ``start`` without a yes must ask and write nothing; ``start``
   with ``confirmed=True`` (this assay is the artist-run test, so it gives the artist's
   yes) runs the background job; every frame must land non-empty under ``$HIP``. A second
   yes must take the next version, in a new folder.
6. ``wedge_sim_cache``: a second cache on the sand sim and a topnet (wedge -> ROP Fetch
   with ``batchall`` -> waitforall). Built and its wedge items generated only: cooking it
   would be a second write path beside ``cache_control``, so the assay never cooks it.
   Checks: one wedge item per value (Value List count), ROP Fetch range holds the asked
   frames (its $FSTART/$FEND keys were cleared).
7. Residue: the container is destroyed and verified absent; the temp work folder is
   removed unless ``--keep-temp``. Only a work folder this run made is removed: an
   existing ``<tmp>/work`` is refused and left alone.

A not_run receipt carrying the run id is written first and replaced at the end. A failed
isolation or Houdini build check stops the run before anything is built.

Houdini 22.0.508 only: on any other build the build item fails.

NOT collected by pytest (the filename does not match ``test_*.py``).

Run:
    hython tests/assay_h22_sims_cook.py --tmp <empty temp folder> [--out <path>]
        [--frames 24] [--wedge-frames 8] [--wedge-values 20,45] [--budget 900]
        [--cache-timeout 900]
        [--allow-non-cpu] [--keep-temp] [--run-root <runner temp root>] [--run-id <id>]

Receipt: {schema: "sims_h22_cook_assay/v1", houdini_version, platform, command,
exit_status, items, environment, blake2b, certifies}; per-item status pass/fail/not_run,
run_id; "not_run" for the whole receipt only if hou could not be imported or the run
did not finish. Absolute paths are
redacted (<WORK>, <HFS>, <HOME>, <TMP>); a hygiene item fails if any survived.
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import uuid

try:
    import hou  # hython only
    HOU_AVAILABLE = True
except ImportError:
    hou = None  # type: ignore
    HOU_AVAILABLE = False

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PY = os.path.join(_REPO_ROOT, "python")
if _PY not in sys.path:
    sys.path.insert(0, _PY)

from synapse.sims import cache_control as C  # noqa: E402
from synapse.sims import h22_recipes as R  # noqa: E402
from synapse.sims import qc as Q  # noqa: E402
from synapse.sims import receipt as RC  # noqa: E402

SCHEMA = "sims_h22_cook_assay/v1"
MAX_FRAMES = 24
SUPPORTED_BUILD = "22.0.508"
# How alike the grains must move along X and Z: the shorter way as a share of the longer.
# Both limits are read from the graphics card in 22.0.508, not from the processor. Five sand
# piles gave 0.97 to 0.99. A soft body wobbles and hardly moves sideways, so four drops gave
# 0.31 to 0.60, 0.53 for the one cooked here; its limit sits just under the lowest.
# With Houdini's own Kernel Options the processor gives 0 for all nine.
SPREAD = {"mpm_sand_pile": 0.8, "mpm_jello_drop": 0.3}

ENV_KEYS = ("HOUDINI_OCL_DEVICETYPE", "HOUDINI_USE_HFS_OCL", "HOUDINI_USER_PREF_DIR",
            "HOUDINI_TEMP_DIR")


def _args(argv):
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--out")
    ap.add_argument("--tmp", help="empty temp folder for the scene and caches")
    ap.add_argument("--run-root", help="the runner's temp root (prefs, temp, work); "
                                       "redacted as <RUN> and used for the isolation check")
    ap.add_argument("--frames", type=int, default=24)
    ap.add_argument("--wedge-frames", type=int, default=8)
    ap.add_argument("--wedge-values", default="20,45")
    ap.add_argument("--budget", type=float, default=900.0, help="seconds per recipe")
    ap.add_argument("--cache-timeout", type=float, default=900.0,
                    help="seconds to wait for one background cache job")
    ap.add_argument("--allow-non-cpu", action="store_true")
    ap.add_argument("--keep-temp", action="store_true")
    ap.add_argument("--run-id", help="id written into the receipt (the runner's)")
    a = ap.parse_args(argv)
    a.frames = max(1, min(int(a.frames), MAX_FRAMES))
    a.wedge_frames = max(1, min(int(a.wedge_frames), MAX_FRAMES))
    a.wedge_values = [float(x) for x in a.wedge_values.split(",") if x.strip()]
    return a


def _ocl_device():
    info = {}
    for key in ("CL_DEVICE_TYPE", "CL_DEVICE_NAME", "CL_DEVICE_VENDOR", "CL_DEVICE_VERSION"):
        try:
            info[key] = hou.hscriptExpression(f'ocldeviceinfo("{key}")')
        except Exception as e:  # noqa: BLE001 -- unobtainable is recorded, not fatal
            info[key] = f"<error {type(e).__name__}: {e}>"
    return info


def _is_cpu(info):
    return str(info.get("CL_DEVICE_TYPE", "")).split(".")[0] == "2"   # CL_DEVICE_TYPE_CPU


def _device_read(info):
    return bool(info) and not all(str(v).startswith("<error") or not str(v).strip()
                                  for v in info.values())


def _device_kind(info):
    if not _device_read(info):
        return "unknown"
    return "cpu" if _is_cpu(info) else "non-cpu"


def _wait_cache(path, seconds):
    end = time.monotonic() + seconds
    out = C.status(path)
    while out.get("state") == "running" and time.monotonic() < end:
        time.sleep(0.5)
        out = C.status(path)
    if out.get("state") == "running":
        C.stop(path)
        out = dict(C.status(path), timed_out=True)
    return out


def _node_errors(*nodes):
    errs = []
    for n in nodes:
        try:
            errs.extend(f"{n.name()}: {e}" for e in n.errors())
        except Exception:  # noqa: BLE001
            pass
    return errs


def _cook_frames(out_node, solver_path, limits, frames, budget, spread):
    """Cook ``out_node`` frame by frame; QC each frame. Returns (ok, detail)."""
    solver = hou.node(solver_path)
    per_frame, first_p, last_p, last_sample = [], None, None, None
    t_start = time.perf_counter()
    all_checks_ok = True
    for f in frames:
        hou.setFrame(f)
        t0 = time.perf_counter()
        out_node.cook()
        geo = out_node.geometry()
        dt = time.perf_counter() - t0
        errs = _node_errors(out_node, solver)
        sample = Q.geometry_sample(geo)
        checks = Q.run_frame_qc(sample, limits)
        if errs:
            checks.append({"check": "node_errors", "ok": False, "detail": "; ".join(errs)})
        ok = Q.all_ok(checks)
        all_checks_ok = all_checks_ok and ok
        per_frame.append({"frame": f, "npoints": sample["npoints"], "cook_s": round(dt, 3),
                          "substepcount": sample["detail"].get("substepcount"), "ok": ok,
                          "failed": Q.failed(checks)})
        pts = Q.vectors_from_flat(sample["P"]) if sample["P"] else []
        if first_p is None:
            first_p = pts
        last_p, last_sample = pts, sample
        if time.perf_counter() - t_start > budget:
            break
    elapsed = time.perf_counter() - t_start
    tail = [Q.check_not_stuck(first_p or [], last_p or [], limits.get("stuck_eps", 1e-6)),
            Q.check_spreads_both_ways(first_p or [], last_p or [], share=spread),
            Q.check_within_budget(elapsed, budget),
            {"check": "all_frames_cooked", "ok": len(per_frame) == len(frames),
             "detail": f"{len(per_frame)}/{len(frames)} frames"}]
    ok = all_checks_ok and Q.all_ok(tail)
    detail = {"frames": [frames[0], frames[-1]], "elapsed_s": round(elapsed, 2),
              "budget_s": budget, "tail_checks": tail, "per_frame": per_frame,
              "last_frame_bbox": Q.bbox(last_p) if last_p else None,
              "point_attribs": last_sample["point_attribs"] if last_sample else [],
              "detail_attribs": last_sample["detail_attribs"] if last_sample else []}
    return ok, detail


def _paths_for(cache, frames):
    return {f: cache.parm("sopoutput").evalAtFrame(f) for f in frames}


_DEVICE_LOG = {}


def _run_all(a, work, env_report, run_root, checkpoint=None):
    items = []
    n = [0]

    def new(desc):
        n[0] += 1
        it = RC.AssayItem(n[0], desc)
        items.append(it)
        return it

    container = None
    frames = list(range(1, a.frames + 1))
    device_log = _DEVICE_LOG
    try:
        # --- 1: fresh session, $HIP/$JOB in the temp folder ---
        it = new("fresh session saved into the temp work folder; $HIP and $JOB point there")
        hou.hipFile.clear(suppress_save_prompt=True)
        hou.putenv("JOB", work)
        hou.hipFile.save(os.path.join(work, "sims_assay.hip"))
        hip = hou.text.expandString("$HIP")
        job = hou.text.expandString("$JOB")
        if RC.is_under(hip, work) and RC.is_under(job, work):
            it.passed({"hip_under_work": True, "job_under_work": True,
                       "hipname": hou.text.expandString("$HIPNAME")})
        else:
            it.failed({"hip": hip, "job": job})
            return items           # never cook with $HIP outside the temp folder

        # --- 2: runner environment ---
        it = new("runner environment: HOUDINI_OCL_DEVICETYPE (CPU, or GPU with --allow-non-cpu) and "
                 "a temp HOUDINI_USER_PREF_DIR were set before hython started")
        pref = os.environ.get("HOUDINI_USER_PREF_DIR") or ""
        env_ok = (os.environ.get("HOUDINI_OCL_DEVICETYPE", "").upper()
                  in (("CPU", "GPU") if a.allow_non_cpu else ("CPU",))
                  and bool(pref) and RC.is_under(pref.replace("__HVER__", ""), run_root))
        (it.passed if env_ok else it.failed)(env_report)
        if not env_ok:
            return items           # never build or cook outside the isolated environment

        it = new(f"Houdini build is {SUPPORTED_BUILD} (the only supported build)")
        build = hou.applicationVersionString()
        (it.passed if build == SUPPORTED_BUILD else it.failed)({"build": build})
        if build != SUPPORTED_BUILD:
            return items

        # --- 3: OpenCL device observed ---
        it = new("OpenCL device the session reports before the cooks (UNVERIFIED that the "
                 "env var selects it); must be readable, and a CPU unless --allow-non-cpu")
        dev = _ocl_device()
        kind = _device_kind(dev)
        cpu = kind == "cpu"
        may_cook = cpu or (a.allow_non_cpu and kind == "non-cpu")
        device_log["before"] = {"kind": kind, "info": dev}
        dev_detail = {"device": dev, "kind": kind, "allow_non_cpu": a.allow_non_cpu}
        if kind == "unknown":
            it.failed(dict(dev_detail, reason="the OpenCL device could not be read"))
        elif cpu or a.allow_non_cpu:
            it.passed(dev_detail)
        else:
            it.failed(dict(dev_detail, reason="not a CPU device; MPM cooks refused. Re-run "
                                              "with --allow-non-cpu to use it"))

        container = hou.node("/obj").createNode(R.resolve_type("Object", "geo"),
                                                "sims_cook_assay")
        built = {}

        # --- 4-7: MPM recipes ---
        for recipe_name, builder in (("mpm_sand_pile", R.mpm_sand_pile),
                                     ("mpm_jello_drop", R.mpm_jello_drop)):
            it = new(f"{recipe_name}: build in the disposable container; every created "
                     f"node has the resolved type")
            try:
                res = builder(container)
                types_ok = all(hou.node(p) is not None and hou.node(p).type().name()
                               == res["types"][role] for role, p in res["nodes"].items())
                (it.passed if types_ok else it.failed)(
                    {"types": res["types"], "parm_sets": len(res["parms"]),
                     "notes": res["notes"]})
            except Exception:
                it.failed(traceback.format_exc())
                continue
            if not types_ok:
                continue               # a wrong build is never cooked or cached
            built[recipe_name] = res

            it = new(f"{recipe_name}: cook frames {frames[0]}-{frames[-1]} one by one with "
                     f"per-frame QC and a stuck-sim check; within the time budget")
            if not may_cook:
                it.failed({"reason": "refused: OpenCL device is "
                                     f"{device_log['before']['kind']} (see the device item)",
                           "opencl_device": device_log["before"]})
                continue
            try:
                ok, detail = _cook_frames(hou.node(res["sim_node"]), res["nodes"]["solver"],
                                          res["qc"], frames, a.budget, SPREAD[recipe_name])
                detail["opencl_device"] = device_log["before"]
                (it.passed if ok else it.failed)(detail)
            except Exception:
                it.failed(traceback.format_exc())

        sand = built.get("mpm_sand_pile")
        it_attr = new("PROBE_TARGETS[mpmsolver.written_attributes] and "
                      "[mpmcontainer.no_input_uses_size_center] observed on the sand cook")
        sand_cook = next((i for i in items if i.description.startswith("mpm_sand_pile: cook")),
                         None)
        if sand_cook is not None and isinstance(sand_cook.detail, dict):
            d = sand_cook.detail
            (it_attr.passed if d.get("point_attribs") else it_attr.failed)(
                {"point_attribs": d.get("point_attribs"),
                 "detail_attribs": d.get("detail_attribs"),
                 "last_frame_bbox": d.get("last_frame_bbox"),
                 "container_box": [sand["qc"]["box_min"], sand["qc"]["box_max"]]})
        else:
            it_attr.detail = "sand cook did not run"

        it = new("OpenCL device read again after the MPM cooks: the device that ran")
        after = _ocl_device()
        device_log["after"] = {"kind": _device_kind(after), "info": after}
        same = device_log["after"] == device_log["before"]
        if device_log["after"]["kind"] == "unknown":
            it.failed({"after": device_log["after"], "reason": "device unreadable after cook"})
        else:
            (it.passed if same else it.failed)({"after": device_log["after"],
                                                "same_as_before": same})

        # --- cache_sim_versioned, written through cache_control (the one write path) ---
        it = new("cache_sim_versioned: File Cache 2.0+ after the sand sim, constructed path, "
                 "versioning on; cache_control.estimate plans a free version under $HIP")
        cache = None
        if sand is None or not may_cook:
            it.failed("not exercised: sand recipe not built or cooking refused")
        else:
            try:
                cres = R.cache_sim_versioned(hou.node(sand["sim_node"]),
                                             name="sand_pile_cache",
                                             frame_range=(frames[0], frames[-1]))
                cache = hou.node(cres["cache_node"])
                est = C.estimate(cache.path())
                ok = (est.get("state") == "estimated" and est.get("version", 0) >= 1
                      and est.get("frames") == len(frames) and not est.get("overwrites")
                      and str(est.get("folder", "")).startswith("$HIP"))
                (it.passed if ok else it.failed)(
                    {"type": cache.type().name(), "estimate": est, "rewired": cres["rewired"],
                     "basename_raw": cache.parm("basename").unexpandedString()})
            except Exception:
                it.failed(traceback.format_exc())

        it = new("cache_control.start without a yes asks (needs_yes) and writes nothing")
        if cache is None:
            it.failed("not exercised: no cache node")
        else:
            try:
                before = sorted(os.listdir(work))
                out = C.start(cache.path())
                ok = out.get("state") == "needs_yes" and sorted(os.listdir(work)) == before
                (it.passed if ok else it.failed)({"reply": out})
            except Exception:
                it.failed(traceback.format_exc())

        it = new("cache_control.start(confirmed=True) (the artist's yes, given by this "
                 "artist-run assay) writes every frame non-empty under $HIP; within the "
                 "time budget")
        first_version = None
        if cache is None:
            it.failed("not exercised: no cache node")
        else:
            try:
                t0 = time.perf_counter()
                started = C.start(cache.path(), True)
                done = _wait_cache(cache.path(), a.cache_timeout)
                elapsed = time.perf_counter() - t0
                first_version = done.get("version")
                paths = _paths_for(cache, frames)
                disk = Q.check_frames_on_disk(paths)
                inside = all(RC.is_under(p, work) for p in paths.values())
                budget = Q.check_within_budget(elapsed, a.budget)
                ok = (started.get("state") == "running" and done.get("state") == "complete"
                      and disk["ok"] and inside and budget["ok"])
                (it.passed if ok else it.failed)(
                    {"started": started, "done": done, "frames_on_disk": disk,
                     "under_work": inside, "time": budget, "first_path": paths[frames[0]],
                     "errors": _node_errors(cache)})
            except Exception:
                it.failed(traceback.format_exc())

        it = new("cache_control: a second yes takes the next version in a new folder "
                 "(never writes into an existing version)")
        if cache is None or first_version is None:
            it.failed("not exercised: the first cache run did not finish")
        else:
            try:
                C.start(cache.path(), True)
                again = _wait_cache(cache.path(), a.cache_timeout)
                ok = again.get("state") == "complete" and again.get("version") == first_version + 1
                (it.passed if ok else it.failed)({"first_version": first_version,
                                                  "second": again})
            except Exception:
                it.failed(traceback.format_exc())

        # --- wedge_sim_cache: built and generated, never cooked ---
        wf = list(range(1, a.wedge_frames + 1))
        it = new("wedge_sim_cache: topnet (wedge -> ropfetch batchall -> waitforall) on a "
                 "second sand cache; wedge pushes the friction angle; ROP Fetch range set")
        wres = None
        if sand is None:
            it.failed("not exercised: sand recipe not built")
        else:
            try:
                c2 = R.cache_sim_versioned(hou.node(sand["sim_node"]), name="sand_wedge_cache",
                                           frame_range=(wf[0], wf[-1]), rewire_outputs=False)
                sim_parm = hou.node(sand["nodes"]["source"]).parm("sandfrictionangle").path()
                wres = R.wedge_sim_cache(container, hou.node(c2["cache_node"]),
                                         sim_parm=sim_parm, values=a.wedge_values,
                                         frame_range=(wf[0], wf[-1]), name="sand_wedge")
                f = hou.node(wres["nodes"]["ropfetch"])
                rng = [p.eval() for p in f.parmTuple("range")]
                ok = (int(f.parm("batchall").eval()) == 1
                      and f.parm("roppath").evalAsString() == c2["cache_node"]
                      and rng[:2] == [float(wf[0]), float(wf[-1])])
                (it.passed if ok else it.failed)(
                    {"types": wres["types"], "version": wres["version"],
                     "values": wres["wedge_values"], "notes": wres["notes"], "range": rng,
                     "basename_raw": hou.node(c2["cache_node"]).parm("basename")
                     .unexpandedString()})
            except Exception:
                it.failed(traceback.format_exc())
                wres = None

        it = new("wedge_sim_cache: generating the wedge (no cook, no write) gives one item "
                 "per value (PROBE_TARGETS[wedge.value_list_count])")
        if wres is None:
            it.failed("not exercised: wedge network not built")
        else:
            try:
                wnode = hou.node(wres["nodes"]["wedge"])
                wnode.generateStaticWorkItems(True)
                witems = list(wnode.getPDGNode().workItems)
                nv = len(wres["wedge_values"])
                (it.passed if len(witems) == nv else it.failed)(
                    {"wedge_items": len(witems), "values": nv,
                     "note": "the wedge is never cooked here: its writes would bypass "
                             "cache_control"})
            except Exception:
                it.failed(traceback.format_exc())
    except Exception:
        new("unhandled exception during cook assay").failed(traceback.format_exc())
    finally:
        it = new("residue-free: the assay container is destroyed and absent")
        if container is None:
            it.failed("no container was created, nothing to verify")
        else:
            path = container.path()
            if checkpoint is not None:
                # Deleting a container that holds a finished background cache job and a
                # generated wedge has hung natively in 22.0.508 (2 of 2): write what we have
                # first, so a hang still leaves the items behind.
                try:
                    checkpoint(items)
                except Exception:  # noqa: BLE001
                    pass
            try:
                container.destroy()
            except Exception:  # noqa: BLE001
                pass
            (it.passed if hou.node(path) is None else it.failed)(
                f"container {'absent' if hou.node(path) is None else 'STILL PRESENT'}")
    return items


def _certification():
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=_REPO_ROOT,
                              capture_output=True, text=True, timeout=10).stdout.strip() or None
    except Exception:  # noqa: BLE001
        head = None
    rel = ("tests/assay_h22_sims_cook.py", "python/synapse/sims/h22_recipes.py",
           "python/synapse/sims/qc.py", "python/synapse/sims/receipt.py")
    out = {f"{r}#sha256": RC.sha256_of(os.path.join(_REPO_ROOT, r)) for r in rel}
    out["git_head_at_run"] = head
    return out


def main():
    a = _args(sys.argv[1:])
    command = RC.sanitize_command([sys.executable or "hython"] + sys.argv)
    run_id = a.run_id or uuid.uuid4().hex
    roots = {"<TMP>": tempfile.gettempdir(), "<REPO>": _REPO_ROOT,
             "<HOME>": os.path.expanduser("~"), "<HFS>": os.environ.get("HFS")}

    if not HOU_AVAILABLE:
        doc = {"schema": SCHEMA, "houdini_version": "unknown", "platform": platform.platform(),
               "run_id": run_id, "command": command, "exit_status": "not_run", "items": [],
               "certifies": _certification()}
        doc = RC.finalize(doc, roots)
        print("SIMS_H22_COOK: hou unavailable -- reporting NOT RUN (never passed)")
        if a.out:
            RC.write_receipt(doc, a.out)
        return 1

    build = hou.applicationVersionString()
    out = a.out or os.path.join(_REPO_ROOT, "harness", "notes", f"sims_h22_cook_assay_{build}.json")
    stub = {"schema": SCHEMA, "houdini_version": build, "platform": platform.platform(),
            "run_id": run_id, "command": command, "exit_status": "not_run", "items": [],
            "certifies": _certification()}
    RC.write_receipt(RC.finalize(stub, roots), out)    # a run that dies leaves not_run

    created_tmp = a.tmp is None
    root = a.tmp or tempfile.mkdtemp(prefix="synapse_sims_")
    work = os.path.join(root, "work")
    if os.path.lexists(work):
        refused = RC.AssayItem(1, "temp work folder is new (an existing one is never reused "
                                  "or removed)")
        refused.failed("<tmp>/work already exists; nothing was built, cooked or removed")
        doc = dict(stub, exit_status="fail", items=[refused.to_dict()])
        RC.write_receipt(RC.finalize(doc, roots), out)
        print("SIMS_H22_COOK: <tmp>/work already exists; refusing to use it")
        return 1
    os.makedirs(work)
    roots = dict(roots, **{"<WORK>": work, "<HFS>": roots["<HFS>"] or
                           hou.text.expandString("$HFS")})
    env_report = {k: os.environ.get(k) for k in ENV_KEYS}

    run_root = a.run_root or tempfile.gettempdir()
    roots["<RUN>"] = a.run_root
    def checkpoint(done):
        part = dict(stub, exit_status="fail", items=[i.to_dict() for i in done],
                    opencl_device=_DEVICE_LOG,
                    note="partial: written before the container is destroyed; "
                         "a full receipt replaces it if cleanup returns")
        RC.write_receipt(RC.finalize(part, roots), out)

    items = _run_all(a, work, env_report, run_root, checkpoint=checkpoint)

    try:
        hou.hipFile.clear(suppress_save_prompt=True)
    except Exception:  # noqa: BLE001
        pass
    cleanup = RC.AssayItem(len(items) + 1, "temp work folder removed (unless --keep-temp)")
    if a.keep_temp:
        cleanup.passed("kept on request (--keep-temp)")
    else:
        shutil.rmtree(work, ignore_errors=True)
        if created_tmp:
            shutil.rmtree(root, ignore_errors=True)
        (cleanup.passed if not os.path.exists(work) else cleanup.failed)(
            f"work folder {'removed' if not os.path.exists(work) else 'STILL PRESENT'}")
    items.append(cleanup)

    doc = {"schema": SCHEMA, "houdini_version": build, "platform": platform.platform(),
           "run_id": run_id, "command": command, "exit_status": "fail",
           "items": [i.to_dict() for i in items],
           "environment": env_report,
           "opencl_device": _DEVICE_LOG,
           "options": {"frames": a.frames, "wedge_frames": a.wedge_frames,
                       "wedge_values": a.wedge_values, "budget_s": a.budget,
                       "cache_timeout_s": a.cache_timeout,
                       "allow_non_cpu": a.allow_non_cpu},
           "certifies": _certification()}
    hygiene = RC.AssayItem(len(items) + 1, "receipt hygiene: no absolute local path")
    doc = RC.finalize(doc, roots, hygiene)
    RC.write_receipt(doc, out)
    print(f"SIMS_H22_COOK build={build} status={doc['exit_status']} -> {os.path.basename(out)}")
    for i in doc["items"]:
        print(f"  [{i['status']}] item {i['item']}: {i['description'][:110]}")
    return 0 if doc["exit_status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
