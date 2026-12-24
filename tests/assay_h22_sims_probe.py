"""tests/assay_h22_sims_probe.py -- read-only H22 probe of every node type the sims recipes use.

Runs in a real hython (never plain python). For each (category, base) in
``synapse.sims.h22_recipes.RECIPE_TYPES`` it records the installed versions, the type
``resolve_type`` picks, and every parm on a live instance: name, template type, default,
menu tokens and labels. It asserts the parms the recipes write (``EXPECTED_PARMS``)
exist. Then it observes each ``PROBE_TARGETS`` entry of a probe kind (menu tokens the
22.0.508 catalogue could not settle, whether Material Preset applies on set, the bare
``filecache`` name, the constructed cache layout, ``@wedgeindex`` outside a cook, what a
new topnet contains) and the OpenCL device, if the session can report it.

Nothing is cooked except what the probe itself needs to read a parm, and nothing is
written to disk. "cook" kinds of ``PROBE_TARGETS`` are left to tests/assay_h22_sims_cook.py
and listed in the receipt under ``deferred_to_cook``.

NOT collected by pytest (the filename does not match ``test_*.py``).

Run (real hython; scripts/run_sims_assays.ps1 sets the environment):
    hython tests/assay_h22_sims_probe.py [--out <path>] [--run-root <runner temp root>]
        [--run-id <id>]

A not_run receipt carrying the run id is written first and replaced at the end.

Residue-free: every node lives under one disposable container per category, destroyed and
verified absent before exit, on success and on failure.

Receipt: {schema: "sims_h22_probe_assay/v1", houdini_version, platform, command,
exit_status, items: [{item, description, status, detail}], environment, deferred_to_cook,
blake2b, certifies}. status in {"pass","fail","not_run"}; "not_run" only if hou could not
be imported. Absolute local paths are redacted (<HIP>, <HFS>, <HOME>, <TMP>) and a final
hygiene item fails if anything path-like survived.
"""
from __future__ import annotations

import os
import platform
import subprocess
import sys
import tempfile
import traceback
import uuid

try:
    import hou  # hython only -- the live build is the authority
    HOU_AVAILABLE = True
except ImportError:
    hou = None  # type: ignore
    HOU_AVAILABLE = False

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PY = os.path.join(_REPO_ROOT, "python")
if _PY not in sys.path:
    sys.path.insert(0, _PY)

from synapse.sims import h22_recipes as R  # noqa: E402
from synapse.sims import receipt as RC  # noqa: E402

SCHEMA = "sims_h22_probe_assay/v1"
OCL_KEYS = ("CL_DEVICE_TYPE", "CL_DEVICE_NAME", "CL_DEVICE_VENDOR", "CL_DEVICE_VERSION",
            "CL_DRIVER_VERSION", "CL_DEVICE_MAX_COMPUTE_UNITS")
OCL_ENV = ("HOUDINI_OCL_DEVICETYPE", "HOUDINI_USE_HFS_OCL", "HOUDINI_OCL_VENDOR",
           "HOUDINI_OCL_DEVICENUMBER")


# --------------------------------------------------------------------------- helpers

def _enum(v):
    return R._enum_name(v)


def _safe(fn, default=None):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 -- the probe records what failed, it never stops
        return default if default is not None else f"<error {type(e).__name__}: {e}>"


def _parm_record(p):
    tmpl = p.parmTemplate()
    rec = {"name": p.name(), "template": _enum(tmpl.type())}
    rec["default"] = _safe(lambda: list(tmpl.defaultValue())
                           if isinstance(tmpl.defaultValue(), tuple) else tmpl.defaultValue())
    items = _safe(lambda: list(p.menuItems()), [])
    if items:
        rec["menu_tokens"] = items
        rec["menu_labels"] = _safe(lambda: list(p.menuLabels()), [])
    raw = _safe(lambda: p.rawValue())
    if isinstance(raw, str) and raw != str(rec.get("default")):
        rec["raw"] = raw
    return rec


def _make_containers():
    obj = hou.node("/obj")
    sub = obj.createNode(R.resolve_type("Object", "subnet"), "sims_probe_assay_obj")
    geo = obj.createNode(R.resolve_type("Object", "geo"), "sims_probe_assay_sop")
    topnet = obj.createNode(R.resolve_type("Object", "topnet"), "sims_probe_assay_top")
    return {"Object": sub, "Sop": geo, "Top": topnet}, [sub, geo, topnet]


def _destroy(nodes):
    survivors = []
    for n in nodes:
        path = "<unknown node>"
        try:
            path = n.path()
            n.destroy()
            if hou.node(path) is not None:
                survivors.append(path)
        except Exception as e:  # noqa: BLE001 -- not destroyed for sure is a failure
            survivors.append(f"{path} (destroy failed: {type(e).__name__}: {e})")
    return survivors


# --------------------------------------------------------------------------- probe kinds

def _probe_menu(node, spec):
    p = node.parm(spec["parm"])
    if p is None:
        return False, f"parm {spec['parm']!r} absent on {node.type().name()}"
    items = list(p.menuItems())
    labels = list(p.menuLabels())
    detail = {"type": node.type().name(), "parm": spec["parm"],
              "template": _enum(p.parmTemplate().type()), "tokens": items, "labels": labels,
              "value_now": _safe(lambda: p.evalAsString())}
    return bool(items), detail


def _probe_preset_apply(node, spec):
    p = node.parm(spec["parm"])
    if p is None:
        return False, f"parm {spec['parm']!r} absent"
    watch = spec["watch"]

    def snap():
        return {w: _safe(lambda w=w: node.parm(w).evalAsString()) for w in watch}

    base = snap()
    items = list(p.menuItems())
    rows = []
    for i, tok in enumerate(items):
        set_result = _safe(lambda tok=tok: p.set(tok))  # by token (22.0.508 rule); None = ok
        after = snap()
        row = {"index": i, "token": tok, "changed": {k: after[k] for k in watch
                                                     if after[k] != base[k]}}
        if set_result is not None:
            row["set_error"] = set_result
        rows.append(row)
    applies = any(r["changed"] for r in rows)
    return bool(items), {"tokens": items, "baseline": base, "per_token": rows,
                         "set_applies_preset": applies}


def _probe_bare_name(container, spec):
    n = container.createNode(spec["type"], "bare_name_probe")
    try:
        return True, {"requested": spec["type"], "created_type": n.type().name(),
                      "highest_installed": R.resolve_type("Sop", spec["type"])}
    finally:
        n.destroy()


def _probe_filecache_layout(container, spec):
    n = container.createNode(R.resolve_type("Sop", "filecache"), "layout_probe")
    try:
        R.set_menu(n, "filemethod", "constructed")
        R.set_parm(n, "basedir", "$HIP/geo")
        R.set_parm(n, "basename", "probe_base")
        R.set_parm(n, "enableversion", 1)
        R.set_parm(n, "version", 3)
        R.set_parm(n, "timedependent", 1)
        hip = hou.text.expandString("$HIP").replace("\\", "/").rstrip("/")
        out = n.parm("sopoutput").evalAtFrame(7).replace("\\", "/")
        rel = "$HIP" + out[len(hip):] if out.startswith(hip) else out
        expected = "$HIP/geo/probe_base/v3/probe_base_v3.0007.bgeo.sc"
        return rel == expected, {"observed": rel, "expected": expected,
                                 "cachedir_expr": n.parm("cachedir").unexpandedString(),
                                 "cachename_expr": n.parm("cachename").unexpandedString()}
    finally:
        n.destroy()


def _probe_wedgeindex(container, spec):
    n = container.createNode(R.resolve_type("Sop", "filecache"), "wedgeindex_probe")
    try:
        R.set_parm(n, "basename", R.wedge_basename("probe_base"))
        try:
            val = n.parm("basename").evalAsString()
            return True, {"raw": n.parm("basename").unexpandedString(), "evaluates_to": val}
        except Exception as e:  # noqa: BLE001 -- raising IS the observation
            return True, {"raw": n.parm("basename").unexpandedString(),
                          "raises": f"{type(e).__name__}: {e}"}
    finally:
        n.destroy()


def _probe_topnet_children(obj, spec):
    t = obj.createNode(R.resolve_type("Object", "topnet"), "topnet_children_probe")
    try:
        kids = [(c.name(), c.type().name()) for c in t.children()]
        return True, {"children": kids, "has_localscheduler": any(
            R.split_type_name(k[1])[1] == "localscheduler" for k in kids),
            "topscheduler": t.parm("topscheduler").evalAsString()
            if t.parm("topscheduler") else None}
    finally:
        t.destroy()


def ocl_device_info():
    """ocldeviceinfo() hscript expression (used by the MPM solver's own kerneloptions
    default) for a few keys; which keys answer is itself UNVERIFIED."""
    info = {}
    for key in OCL_KEYS:
        info[key] = _safe(lambda key=key: hou.hscriptExpression(f'ocldeviceinfo("{key}")'))
    return info


def _probe_ocl(_c, spec):
    info = ocl_device_info()
    env = {k: os.environ.get(k) for k in OCL_ENV}
    dev_type = str(info.get("CL_DEVICE_TYPE"))
    got = any(not str(v).startswith("<error") and str(v) not in ("", "0") for v in info.values())
    return got, {"device": info, "env": env,
                 "device_is_cpu": dev_type.split(".")[0] == "2",
                 "note": "CL_DEVICE_TYPE 2 = CPU, 4 = GPU (OpenCL constants). "
                         "Env var effect UNVERIFIED in the local H22 help."}


_KIND = {"menu": "node", "preset_apply": "node", "bare_name": "sop",
         "filecache_layout": "sop", "wedgeindex_eval": "sop", "topnet_children": "obj",
         "ocl_device": "none"}
_FN = {"menu": _probe_menu, "preset_apply": _probe_preset_apply,
       "bare_name": _probe_bare_name, "filecache_layout": _probe_filecache_layout,
       "wedgeindex_eval": _probe_wedgeindex, "topnet_children": _probe_topnet_children,
       "ocl_device": _probe_ocl}


# --------------------------------------------------------------------------- runner

def _run_all():
    items = []
    n = [0]

    def new(desc):
        n[0] += 1
        it = RC.AssayItem(n[0], desc)
        items.append(it)
        return it

    containers, owned = None, []
    try:
        containers, owned = _make_containers()

        # --- per-type dumps ---
        for category, base in R.RECIPE_TYPES:
            it = new(f"{category}/{base}: installed versions, resolved type, parm dump; "
                     f"recipe parms present")
            try:
                versions = R.installed_versions(category, base)
                tname = R.resolve_type(category, base)
                node = containers[category].createNode(tname, f"probe_{base}")
                try:
                    if base == "wedge":
                        # A fresh Wedge TOP has no attribute rows, so name1/values1/... only
                        # exist once the multiparm has one instance, as the recipe makes it.
                        R.set_parm(node, "wedgeattributes", 1)
                        # floatvalue1_1 is a row of the nested values1 list (22.0.508).
                        R.set_parm(node, "values1", 1)
                    parms = [_parm_record(p) for p in node.parms()]
                    names = {p["name"] for p in parms}
                    tuples = {pt.name() for pt in node.parmTuples()}
                    expected = R.EXPECTED_PARMS.get(base, ())
                    missing = [e for e in expected if e not in names and e not in tuples]
                    detail = {"installed": versions, "resolved": tname,
                              "created_type": node.type().name(),
                              "description": _safe(lambda n=node: n.type().description()),
                              "deprecated": R._is_deprecated(node.type()),
                              "parm_count": len(parms), "expected_missing": missing,
                              "parms": parms}
                finally:
                    node.destroy()
                if parms and not missing and detail["created_type"] == tname:
                    it.passed(detail)
                else:
                    it.failed(detail)
            except Exception:
                it.failed(traceback.format_exc())

        # --- PROBE_TARGETS ---
        for key, spec in R.PROBE_TARGETS.items():
            kind = spec["kind"]
            if kind not in _FN:
                continue
            it = new(f"PROBE_TARGETS[{key}]: {spec['question']}")
            try:
                where = _KIND[kind]
                if where == "node":
                    cat = spec["category"]
                    node = containers[cat].createNode(R.resolve_type(cat, spec["type"]),
                                                      f"probe_{key.replace('.', '_')}")
                    try:
                        ok, detail = _FN[kind](node, spec)
                    finally:
                        node.destroy()
                elif where == "sop":
                    ok, detail = _FN[kind](containers["Sop"], spec)
                elif where == "obj":
                    ok, detail = _FN[kind](containers["Object"], spec)
                else:
                    ok, detail = _FN[kind](None, spec)
                (it.passed if ok else it.failed)(detail)
            except Exception:
                it.failed(traceback.format_exc())
    except Exception:
        new("unhandled exception during probe").failed(traceback.format_exc())
    finally:
        survivors = _destroy(owned)
        it = new("residue-free: every probe container destroyed and absent")
        if survivors:
            it.failed(f"still present: {survivors}")
        elif owned:
            it.passed("all probe containers destroyed and verified absent")
        else:
            it.failed("no container was created, nothing to verify")
    return items


def _certification():
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=_REPO_ROOT,
                              capture_output=True, text=True, timeout=10).stdout.strip() or None
    except Exception:  # noqa: BLE001
        head = None
    rel = ("tests/assay_h22_sims_probe.py", "python/synapse/sims/h22_recipes.py",
           "python/synapse/sims/receipt.py")
    out = {f"{r}#sha256": RC.sha256_of(os.path.join(_REPO_ROOT, r)) for r in rel}
    out["git_head_at_run"] = head
    return out


def _roots(run_root=None):
    return {"<RUN>": run_root,
            "<HIP>": _safe(lambda: hou.text.expandString("$HIP"), "") if HOU_AVAILABLE else "",
            "<HFS>": os.environ.get("HFS") or (_safe(lambda: hou.text.expandString("$HFS"), "")
                                               if HOU_AVAILABLE else ""),
            "<TMP>": tempfile.gettempdir(), "<REPO>": _REPO_ROOT,
            "<HOME>": os.path.expanduser("~")}


def main():
    args = sys.argv[1:]
    out = args[args.index("--out") + 1] if "--out" in args else None
    run_root = args[args.index("--run-root") + 1] if "--run-root" in args else None
    run_id = args[args.index("--run-id") + 1] if "--run-id" in args else uuid.uuid4().hex
    command = RC.sanitize_command([sys.executable or "hython"] + sys.argv)
    deferred = {k: v["question"] for k, v in R.PROBE_TARGETS.items() if v["kind"] == "cook"}

    if not HOU_AVAILABLE:
        doc = {"schema": SCHEMA, "houdini_version": "unknown", "platform": platform.platform(),
               "run_id": run_id, "command": command, "exit_status": "not_run", "items": [],
               "deferred_to_cook": deferred, "certifies": _certification()}
        doc = RC.finalize(doc, _roots(run_root))
        print("SIMS_H22_PROBE: hou unavailable -- reporting NOT RUN (never passed)")
        if out:
            RC.write_receipt(doc, out)
        return 1

    build = hou.applicationVersionString()
    out = out or os.path.join(_REPO_ROOT, "harness", "notes", f"sims_h22_probe_assay_{build}.json")
    stub = {"schema": SCHEMA, "houdini_version": build, "platform": platform.platform(),
            "run_id": run_id, "command": command, "exit_status": "not_run", "items": [],
            "deferred_to_cook": deferred, "certifies": _certification()}
    RC.write_receipt(RC.finalize(stub, _roots(run_root)), out)   # a run that dies leaves not_run
    items = [i.to_dict() for i in _run_all()]
    doc = {"schema": SCHEMA, "houdini_version": build, "platform": platform.platform(),
           "run_id": run_id, "command": command, "exit_status": "fail", "items": items,
           "environment": {k: os.environ.get(k) for k in OCL_ENV + ("HOUDINI_USER_PREF_DIR",)},
           "deferred_to_cook": deferred, "certifies": _certification()}
    hygiene = RC.AssayItem(len(items) + 1, "receipt hygiene: no absolute local path")
    doc = RC.finalize(doc, _roots(run_root), hygiene)
    RC.write_receipt(doc, out)
    print(f"SIMS_H22_PROBE build={build} status={doc['exit_status']} -> {os.path.basename(out)}")
    for i in doc["items"]:
        print(f"  [{i['status']}] item {i['item']}: {i['description'][:110]}")
    return 0 if doc["exit_status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
