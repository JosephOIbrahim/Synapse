"""Cook-check ONE knowledge card inside headless hython. Run by run_cook.py, never by hand.

Usage (hython): cook_one.py <index.json> <topic_id> <out.json> <tmpdir>

Two tiers, both recorded in <out.json>:
  structural - every node type the card names is created in its context; every parm it
               names exists on that type (multiparm '#' names resolve through the parm
               template group); every input index is below the type's max inputs; the
               input label Houdini reports is recorded beside the card's label.
  cook       - the topic's builder from builders.py builds the card's network and reads
               back the numbers its cook_check plan expects. Its "pass" is the builder's
               own verdict, computed from those numbers.
Exceptions are caught per tier and recorded with their message, so one bad card never hides
another. This proves cards; it trains nothing and touches no SYNAPSE state.
"""
from __future__ import annotations

import json
import sys
import time
import traceback

import hou

_CONTAINERS = {
    "Object": lambda: hou.node("/obj"),
    "Sop": lambda: hou.node("/obj").createNode("geo"),
    "Lop": lambda: hou.node("/stage"),
    "Top": lambda: hou.node("/obj").createNode("topnet"),
    "Dop": lambda: hou.node("/obj").createNode("dopnet"),
    "Cop": lambda: hou.node("/obj").createNode("geo").createNode("copnet"),
}


class Ctx:
    def __init__(self, tmpdir: str):
        self.obj = hou.node("/obj")
        self.stage = hou.node("/stage")
        self.tmpdir = tmpdir

    def fresh(self, kind: str) -> hou.Node:
        kind = kind.lower()
        if kind == "sop":
            return self.obj.createNode("geo")
        if kind == "lop":
            return self.obj.createNode("lopnet")
        if kind == "top":
            return self.obj.createNode("topnet")
        if kind == "dop":
            return self.obj.createNode("dopnet")
        if kind == "cop":
            return self.obj.createNode("geo").createNode("copnet")
        raise ValueError(f"unknown container kind {kind!r}")


def _structural(card: dict) -> dict:
    out = {"nodes": [], "parms": [], "inputs": []}
    made: dict[tuple[str, str], hou.Node] = {}

    def node_for(ctx: str, ntype: str):
        key = (ctx, ntype)
        if key not in made:
            parent = _CONTAINERS[ctx]()
            made[key] = parent.createNode(ntype)
        return made[key]

    for ctx, ntype in card.get("nodes", []):
        try:
            n = node_for(ctx, ntype)
            out["nodes"].append({"node": f"{ctx}/{ntype}", "ok": True, "resolved": n.type().name()})
        except Exception as e:  # noqa: BLE001 - recorded, per entry
            out["nodes"].append({"node": f"{ctx}/{ntype}", "ok": False, "error": str(e)[:300]})
    for ctx, ntype, parm in card.get("parms", []):
        try:
            n = node_for(ctx, ntype)
            ok = n.parm(parm) is not None or n.parmTuple(parm) is not None \
                or n.parmTemplateGroup().find(parm) is not None
            out["parms"].append({"parm": f"{ctx}/{ntype}.{parm}", "ok": bool(ok)})
        except Exception as e:  # noqa: BLE001
            out["parms"].append({"parm": f"{ctx}/{ntype}.{parm}", "ok": False, "error": str(e)[:300]})
    for ctx, ntype, idx, label in card.get("inputs", []):
        try:
            n = node_for(ctx, ntype)
            mx = n.type().maxNumInputs()
            labels = n.inputLabels() if hasattr(n, "inputLabels") else ()
            houdini_label = labels[int(idx)] if int(idx) < len(labels) else None
            out["inputs"].append({"input": f"{ctx}/{ntype}[{idx}]", "ok": int(idx) < mx,
                                  "card_label": label, "houdini_label": houdini_label})
        except Exception as e:  # noqa: BLE001
            out["inputs"].append({"input": f"{ctx}/{ntype}[{idx}]", "ok": False, "error": str(e)[:300]})
    out["ok"] = all(e["ok"] for k in ("nodes", "parms", "inputs") for e in out[k])
    return out


def _graph() -> list:
    """The network the builder actually made, as it stands after the cook: every node
    under /obj and /stage with its type, wired inputs and non-default parm values. This
    is the record a training example is later derived from (only when the cook passed)."""
    nodes = []
    for root in (hou.node("/obj"), hou.node("/stage")):
        for n in root.allSubChildren():
            parms = {}
            for p in n.parms():
                try:
                    if p.isAtDefault() or p.parmTemplate().type() in (
                            hou.parmTemplateType.Button, hou.parmTemplateType.FolderSet,
                            hou.parmTemplateType.Folder):
                        continue
                    try:
                        parms[p.name()] = {"expr": p.expression()}
                    except hou.OperationFailed:
                        v = p.eval()
                        parms[p.name()] = v if isinstance(v, (int, float, str)) else str(v)
                except Exception:  # noqa: BLE001 - one odd parm never drops the node
                    continue
            nodes.append({
                "path": n.path(), "type": n.type().name(),
                "category": n.type().category().name(),
                "inputs": [[i, c.inputNode().path(), c.outputIndex()]
                           for i, c in ((c.inputIndex(), c) for c in n.inputConnections())],
                "parms": parms,
            })
    return nodes


def main() -> int:
    index_path, topic, out_path, tmpdir = sys.argv[1:5]
    card = json.load(open(index_path, encoding="utf-8"))[topic]["h22_card"]
    rec: dict = {"topic": topic, "build": hou.applicationVersionString(), "context": card.get("context")}

    hou.hipFile.clear(suppress_save_prompt=True)
    t0 = time.perf_counter()
    try:
        rec["structural"] = _structural(card)
    except Exception as e:  # noqa: BLE001
        rec["structural"] = {"ok": False, "error": f"{type(e).__name__}: {e}"[:500]}
    rec["structural_s"] = round(time.perf_counter() - t0, 3)

    hou.hipFile.clear(suppress_save_prompt=True)
    hou.setFrame(1)
    t0 = time.perf_counter()
    try:
        sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
        from builders import BUILDERS  # noqa: E402
        res = BUILDERS[topic](Ctx(tmpdir))
        rec["cook"] = {"pass": bool(res.get("pass")), "metrics": res.get("metrics", {}),
                       "notes": res.get("notes", "")}
    except Exception as e:  # noqa: BLE001
        rec["cook"] = {"pass": False, "error": f"{type(e).__name__}: {e}"[:800],
                       "trace": traceback.format_exc()[-1500:]}
    rec["cook_s"] = round(time.perf_counter() - t0, 3)
    try:
        rec["graph"] = _graph()
    except Exception as e:  # noqa: BLE001
        rec["graph"] = {"error": f"{type(e).__name__}: {e}"[:300]}

    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(rec, fh, indent=2, default=str)
        fh.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
