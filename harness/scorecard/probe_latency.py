"""Latency probe - runs under HEADLESS hython, inside the tree under test.

    hython probe_latency.py --repo <tree> [--reps 30] [--out f.json]

Times the live handler path (SynapseHandler().handle(), the same call the
/synapse transport makes) for a few fixed ops at two scene sizes, on scratch
scenes this process builds. Never loads, saves or touches an artist's file.

Why not scripts/bench_scale.py: its offline tier emits counts only and
refuses any wall-clock key by design; its live tier needs a running bridge.
This probe is the in-process wall-clock measurement that sits between them.

Scene sizes (fixed; part of the claim, never context around it):
  small  SOP: 10 nodes in /obj/geo1     LOP: 10 prims
  large  SOP: 500 nodes in /obj/geo1    LOP: 5,000 prims

Every number is milliseconds of wall-clock on a SHARED machine. p95 moves
when another session renders; compare runs taken close together.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

SIZES = {"small": {"sop_nodes": 10, "lop_prims": 10}, "large": {"sop_nodes": 500, "lop_prims": 5000}}

LOP_SCRIPT = """\
from pxr import Sdf
stage = hou.pwd().editableStage()
layer = stage.GetRootLayer()
with Sdf.ChangeBlock():
    Sdf.CreatePrimInLayer(layer, '/world').specifier = Sdf.SpecifierDef
    for i in range({n}):
        p = Sdf.CreatePrimInLayer(layer, '/world/p%d' % i)
        p.specifier = Sdf.SpecifierDef
        p.typeName = 'Xform'
"""


def percentile(values, q):
    s = sorted(values)
    if not s:
        return None
    k = max(0, min(len(s) - 1, int(round(q * (len(s) - 1)))))
    return s[k]


def build_scene(hou, size):
    hou.hipFile.clear(suppress_save_prompt=True)
    geo = hou.node("/obj").createNode("geo", "geo1")
    prev = geo.createNode("sphere", "sphere1")
    for i in range(size["sop_nodes"] - 1):
        n = geo.createNode("xform", f"xform{i + 1}")
        n.setInput(0, prev)
        prev = n
    prev.setDisplayFlag(True)
    lop = hou.node("/stage").createNode("pythonscript", "prims")
    lop.parm("python").set(LOP_SCRIPT.format(n=size["lop_prims"]))
    lop.setDisplayFlag(True)
    lop.cook(force=True)
    return {"sop_leaf": prev.path(), "lop": lop.path()}


def ops_for(paths):
    """(name, domain, command type, payload). Read ops plus one write that sets a value back."""
    return [
        ("get_parm", "sop", "get_parm", {"node": "/obj/geo1/sphere1", "parm": "rad"}),
        ("set_parm", "sop", "set_parm", {"node": "/obj/geo1/sphere1", "parm": "freq", "value": 2}),
        ("scene_info", "sop", "get_scene_info", {}),
        ("network_explain", "sop", "network_explain", {"node": "/obj/geo1"}),
        ("stage_info", "solaris", "get_stage_info", {"node": paths["lop"]}),
        ("query_prims", "solaris", "query_prims", {"node": paths["lop"], "root_path": "/world"}),
    ]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--reps", type=int, default=30)
    ap.add_argument("--out")
    a = ap.parse_args(argv)

    py = str(Path(a.repo, "python").resolve())
    sys.path.insert(0, py)
    import hou
    import synapse
    where = Path(synapse.__file__).resolve()
    if not where.is_relative_to(Path(py)):
        raise SystemExit(f"synapse imported from {where}, not the tree under test {py}")
    from synapse.core.protocol import SynapseCommand
    from synapse.server.handlers import SynapseHandler

    # The handler writes an audit entry per call. Point the log at a
    # scratch folder first, so a probe never writes into ~/.synapse/audit.
    import tempfile
    from synapse.core.audit import AuditLog
    AuditLog.reset_instance()
    AuditLog.get_instance(log_dir=Path(tempfile.mkdtemp(prefix="scorecard_audit_")))
    handler = SynapseHandler()
    out = {"synapse_file": str(where), "houdini": hou.applicationVersionString(),
           "reps": a.reps, "sizes": SIZES, "unit": "ms", "ops": {}}
    seq = 0
    for size_name, size in SIZES.items():
        t0 = time.perf_counter()
        paths = build_scene(hou, size)
        out.setdefault("build_ms", {})[size_name] = round((time.perf_counter() - t0) * 1000, 1)
        for name, domain, ctype, payload in ops_for(paths):
            times, errors = [], []
            for rep in range(a.reps + 2):  # two warm-ups, never counted
                seq += 1
                cmd = SynapseCommand(type=ctype, id=f"lat-{seq}", payload=dict(payload), sequence=seq)
                t = time.perf_counter()
                resp = handler.handle(cmd)
                ms = (time.perf_counter() - t) * 1000
                if not resp.success:
                    errors.append(str(resp.error)[:160])
                elif rep >= 2:
                    times.append(ms)
            key = f"{name}@{size_name}"
            row = {"domain": domain, "op": ctype, "size": size_name, "n": len(times)}
            if times:
                row.update(p50=round(percentile(times, 0.5), 2), p95=round(percentile(times, 0.95), 2))
            if errors:
                row["errors"] = len(errors)
                row["first_error"] = errors[0]
            out["ops"][key] = row
            print(json.dumps({key: row}), file=sys.stderr, flush=True)
    hou.hipFile.clear(suppress_save_prompt=True)
    text = json.dumps(out, indent=1)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
