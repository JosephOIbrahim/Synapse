"""Utility probe - runs INSIDE the tree under test (a child of run.py).

    python probe_utility.py --repo <tree> --split evolve|holdout|all [--model M] [--no-model] [--out f]

Two measures:

  schema    tool-schema size per model tier, on the wire form the panel sends
            an OpenAI-compatible provider. approx_tokens = ceil(chars / 4), a
            fixed rule so two trees compare; it is not a tokenizer count.
            Tiers: full registry, default worker roster, the demo roster (if
            the tree has one), and the roster each window size would be
            offered (if the tree fits rosters to windows).
  first_call one artist line per prompt in prompts.json; the first tool call
            counts as a success when its name is accepted AND its arguments
            satisfy the tool's own inputSchema. Nothing is executed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import probe_recall as pr  # noqa: E402  (shared plumbing: import, model facts, chat)

PROMPTS, PROMPTS_SET = pr.fixture("prompts.json")
WINDOWS = (8192, 16384, 32768)


def wire_size(tools) -> dict:
    from synapse.panel.providers.nemotron_provider import _to_openai_tools
    chars = len(json.dumps(_to_openai_tools(tools)))
    return {"n_tools": len(tools), "chars": chars, "approx_tokens": math.ceil(chars / 4)}


def schema_tiers() -> dict:
    from synapse.panel.tool_bridge import get_anthropic_tools, get_anthropic_tools_for_worker
    from synapse.panel import worker_policy
    worker = get_anthropic_tools_for_worker()
    tiers = {"full_registry": wire_size(get_anthropic_tools()), "worker_default": wire_size(worker)}
    demo = getattr(worker_policy, "demo_tool_definitions", None)
    if callable(demo):
        tiers["demo"] = wire_size(demo())
    fit = getattr(worker_policy, "fit_roster_to_window", None)
    for w in WINDOWS:
        tiers[f"window_{w}"] = wire_size(fit(worker, w) if callable(fit) else worker)
    tiers["_fits_to_window"] = callable(fit)
    return tiers


_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool,
          "array": list, "object": dict}


def args_valid(args, schema) -> tuple[bool, str]:
    """Required keys present and declared top-level types right. Enough to say the call would bind."""
    if not isinstance(args, dict):
        return False, "arguments are not an object"
    props = (schema or {}).get("properties") or {}
    for key in (schema or {}).get("required") or []:
        if key not in args:
            return False, f"missing required '{key}'"
    for key, val in args.items():
        t = (props.get(key) or {}).get("type")
        if isinstance(t, str) and t in _TYPES:
            if t in ("integer", "number") and isinstance(val, bool):
                return False, f"'{key}' is a boolean, schema says {t}"
            if not isinstance(val, _TYPES[t]):
                return False, f"'{key}' is {type(val).__name__}, schema says {t}"
    return True, ""


def first_call(prompts, model, window, ctx):
    from synapse.panel.system_prompt import build_system_prompt
    tools, fitted = pr.tree_roster(window)
    schemas = {t["name"]: t.get("input_schema") or t.get("inputSchema") or {} for t in tools}
    system = build_system_prompt(ctx)
    rows = []
    for p in prompts:
        t0 = time.time()
        row = {"id": p["id"], "split": p["split"], "domain": p["domain"]}
        try:
            resp = pr.chat(model, system, [{"role": "user", "content": p["prompt"]}], tools)
            msg = resp["choices"][0]["message"]
            tcs = msg.get("tool_calls") or []
            row["prompt_tokens"] = (resp.get("usage") or {}).get("prompt_tokens")
            if not tcs:
                row["outcome"] = "empty" if not (msg.get("content") or "").strip() else "no_tool"
            else:
                name = tcs[0]["function"]["name"]
                row["first_tool"] = name
                try:
                    args = json.loads(tcs[0]["function"].get("arguments") or "{}")
                except ValueError:
                    args = None
                if name not in p["accept"]:
                    row["outcome"] = "wrong_tool"
                else:
                    ok, why = args_valid(args, schemas.get(name))
                    row["outcome"] = "success" if ok else "bad_args"
                    if why:
                        row["why"] = why
        except Exception as exc:
            row["outcome"] = "error"
            row["error"] = repr(exc)[:300]
        row["secs"] = round(time.time() - t0, 1)
        rows.append(row)
        print(json.dumps({k: row.get(k) for k in ("id", "outcome", "first_tool", "secs")}),
              file=sys.stderr, flush=True)
    return rows, {"n_tools": len(tools), "fitted_to_window": fitted}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--split", default="evolve", choices=("evolve", "holdout", "all"))
    ap.add_argument("--model", default=os.environ.get("SYNAPSE_SCORECARD_MODEL", ""),
                    help="local model tag; or set SYNAPSE_SCORECARD_MODEL")
    ap.add_argument("--no-model", action="store_true")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    if not a.model and not a.no_model:
        ap.error("name the local model: --model <tag>, or set SYNAPSE_SCORECARD_MODEL, or pass --no-model")

    spec = json.loads(PROMPTS.read_text(encoding="utf-8"))
    prompts = pr.select(spec["prompts"], a.split)
    where, _, _ = pr.import_tree(a.repo)
    t0 = time.time()
    result = {"synapse_file": where, "prompts_sha256": hashlib.sha256(PROMPTS.read_bytes()).hexdigest(),
              "fixtures": PROMPTS_SET,
              "split": a.split, "schema": schema_tiers()}
    result["schema_seconds"] = round(time.time() - t0, 2)
    if a.no_model:
        result["first_call"] = {"unmeasured": "--no-model"}
    else:
        t1 = time.time()
        try:
            facts = pr.model_facts(a.model)
        except Exception as exc:
            facts = None
            result["first_call"] = {"unmeasured": f"model not reachable: {exc!r}"[:300]}
        if facts:
            rows, roster = first_call(prompts, a.model, facts["window"], spec["context"])
            result["first_call"] = {
                "model": facts["model"], "digest": facts["digest"], "roster": roster, "rows": rows,
                "success": sum(r["outcome"] == "success" for r in rows), "n": len(rows),
                "seconds": round(time.time() - t1, 1)}
    text = json.dumps(result, indent=1)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
