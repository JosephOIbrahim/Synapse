"""Recall probe - runs INSIDE the tree under test (a child of run.py).

    python probe_recall.py --repo <tree> --split evolve|holdout|all
                           [--model M] [--no-model] [--runs N] [--out file.json]

Two layers, scored separately:

  handler  store every decision in a scratch jsonl store, then recall each
           item's plain-words query through the tree's own recall handler.
           Deterministic, no model, no GPU, no Houdini. This is the
           store-then-recall round trip.
  model    the tree's own panel system prompt and worker roster (fitted to
           the model's window when the tree knows how) go to the local model
           with the question; the first tool call is run against the same
           scratch store. That is first-try recall as the artist sees it.

An empty model reply is its own outcome. It is never scored as a correct
"nothing stored" on a negative, and never as a miss of the store on a positive.

Never touches Houdini or any real memory store.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRIVATE = HERE / "fixtures_private"  # git-ignored: sets that quote material that never enters a repo


def fixture(name: str) -> tuple[Path, str]:
    """The fixture file to use and which set it is. A private copy on this
    machine wins, unless SCORECARD_FIXTURES=public forces the committed one."""
    private = PRIVATE / name
    if os.environ.get("SCORECARD_FIXTURES", "").lower() != "public" and private.exists():
        return private, "private"
    return HERE / name, "public"


QUESTIONS, QUESTIONS_SET = fixture("questions.json")
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")

# Sampling, pinned. Earlier recall probes sent no temperature or seed; the
# model tag's Modelfile carries temperature 0 and seed 42, so those were in
# effect. Sending them explicitly makes the run independent of the Modelfile.
TEMPERATURE = 0
SEED = 42
MAX_TOKENS = 16384  # what the earlier recall probes sent
CLEARED_ENV = ("SYNAPSE_WORKER_TOOL_ALLOWLIST", "SYNAPSE_WORKER_TOOL_MODE")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def select(items, split):
    return [i for i in items if split == "all" or i["split"] == split]


def import_tree(repo: str):
    """Import synapse from the tree under test and prove it."""
    py = str(Path(repo, "python").resolve())
    sys.path.insert(0, py)
    os.environ["SYNAPSE_MEMORY_BACKEND"] = "jsonl"
    # The shipped default roster, not this machine's: a User-env allowlist
    # (the seat caps the worker at a few tools) would make every tree look alike.
    for var in CLEARED_ENV:
        os.environ.pop(var, None)
    import synapse
    where = Path(synapse.__file__).resolve()
    if not where.is_relative_to(Path(py)):
        raise SystemExit(f"synapse imported from {where}, not the tree under test {py}")
    from synapse.memory import store
    from synapse.session import tracker
    store.HOU_AVAILABLE = False
    tracker.HOU_AVAILABLE = False
    return str(where), store, tracker


def make_bridge(store, tracker, decisions: dict):
    mem = store.SynapseMemory(tempfile.mkdtemp(prefix="scorecard_recall_"))
    b = tracker.SynapseBridge.__new__(tracker.SynapseBridge)
    b._synapse, b._markdown_sync, b._context_cache = mem, None, None
    ids = {}
    for key, d in decisions.items():
        r = b.handle_memory_decide({"decision": d["decision"], "reasoning": d["reasoning"], "scope": "scene"})
        if not r.get("recorded"):
            raise SystemExit(f"could not store decision {key}: {r}")
        ids[key] = r.get("id")
    return b, ids


def top_decision(result: dict) -> str | None:
    m = (result or {}).get("matches") or []
    if not m:
        return None
    first = m[0]
    return first.get("decision") or first.get("content") or first.get("summary") or json.dumps(first)[:200]


def judge(item, decisions, result) -> str:
    """hit / wrong_match / store_miss for a positive; clean / false_recall for a negative."""
    found = bool((result or {}).get("found"))
    top = top_decision(result)
    if item["kind"] == "negative":
        return "false_recall" if found else "clean"
    if not found:
        return "store_miss"
    want = decisions[item["expect"]]["decision"]
    return "hit" if top and want in top else "wrong_match"


def handler_layer(items, decisions, store, tracker):
    b, _ = make_bridge(store, tracker, decisions)
    rows = []
    for it in items:
        res = b.handle_memory_recall({"query": it["query"]})
        rows.append({"id": it["id"], "split": it["split"], "kind": it["kind"],
                     "outcome": judge(it, decisions, res), "top": top_decision(res)})
    return rows


# ---------------------------------------------------------------- model layer

def model_facts(model: str) -> dict:
    req = urllib.request.Request(OLLAMA + "/api/show", data=json.dumps({"model": model}).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.loads(r.read())
    params = {}
    for line in (d.get("parameters") or "").splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            params[parts[0]] = parts[1].strip().strip('"')
    digest = None
    with urllib.request.urlopen(OLLAMA + "/api/tags", timeout=10) as r:
        for m in json.loads(r.read()).get("models", []):
            if m["name"] == model:
                digest = m.get("digest")
    window = int(params["num_ctx"]) if params.get("num_ctx", "").isdigit() else None
    return {"model": model, "digest": digest, "modelfile_parameters": params, "window": window,
            "details": d.get("details")}


def tree_roster(window):
    """The worker roster the tree's panel would advertise to a model with this window."""
    from synapse.panel.tool_bridge import get_anthropic_tools_for_worker
    tools = get_anthropic_tools_for_worker()
    fitted = False
    try:
        from synapse.panel.worker_policy import fit_roster_to_window
    except ImportError:
        fit_roster_to_window = None
    if fit_roster_to_window is not None:
        tools = fit_roster_to_window(tools, window)
        fitted = True
    return tools, fitted


def chat(model, system, messages, tools, timeout=900):
    from synapse.panel.providers.nemotron_provider import _to_openai_messages, _to_openai_tools
    body = {"model": model, "max_tokens": MAX_TOKENS, "stream": False,
            "temperature": TEMPERATURE, "seed": SEED,
            "messages": _to_openai_messages(messages, system, directive=None)}
    ot = _to_openai_tools(tools)
    if ot:
        body["tools"] = ot
    req = urllib.request.Request(OLLAMA + "/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def model_layer(items, decisions, store, tracker, model, window, ctx, runs):
    from synapse.panel.system_prompt import build_system_prompt
    tools, fitted = tree_roster(window)
    rows = []
    for run in range(runs):
        b, _ = make_bridge(store, tracker, decisions)
        for it in items:
            system = build_system_prompt({"network": it.get("network", ctx["network"]),
                                          "selection": it["selection"], "frame": ctx["frame"],
                                          "hip": ctx["hip"]})
            t0 = time.time()
            row = {"run": run, "id": it["id"], "split": it["split"], "kind": it["kind"]}
            try:
                resp = chat(model, system, [{"role": "user", "content": it["question"]}], tools)
                ch = resp["choices"][0]
                msg = ch["message"]
                tcs = msg.get("tool_calls") or []
                row["finish"] = ch.get("finish_reason")
                row["prompt_tokens"] = (resp.get("usage") or {}).get("prompt_tokens")
                text = (msg.get("content") or "").strip()
                if not tcs:
                    row["outcome"] = "empty" if not text else ("answered_without_tool")
                    row["text"] = text[:200]
                else:
                    name = tcs[0]["function"]["name"]
                    row["first_tool"] = name
                    if name != "synapse_recall":
                        row["outcome"] = "other_tool"
                    else:
                        args = json.loads(tcs[0]["function"].get("arguments") or "{}")
                        row["args"] = args
                        res = b.handle_memory_recall(args)
                        row["outcome"] = judge(it, decisions, res)
                        row["top"] = top_decision(res)
            except Exception as exc:  # recorded, never hidden
                row["outcome"] = "error"
                row["error"] = repr(exc)[:300]
            row["secs"] = round(time.time() - t0, 1)
            rows.append(row)
            print(json.dumps({k: row.get(k) for k in ("run", "id", "outcome", "first_tool", "secs")}),
                  file=sys.stderr, flush=True)
    return rows, {"n_tools": len(tools), "fitted_to_window": fitted,
                  "tool_names": sorted(t["name"] for t in tools)}


def summarize(rows, layer):
    pos = [r for r in rows if r["kind"] == "positive"]
    neg = [r for r in rows if r["kind"] == "negative"]
    out = {"positives": len(pos), "negatives": len(neg),
           "hits": sum(r["outcome"] == "hit" for r in pos),
           "false_recall": sum(r["outcome"] in ("false_recall", "wrong_match") for r in rows),
           "negatives_clean": sum(r["outcome"] == "clean" for r in neg),
           "outcomes": {}}
    for r in rows:
        out["outcomes"][r["outcome"]] = out["outcomes"].get(r["outcome"], 0) + 1
    if layer == "model":
        out["empty_replies"] = out["outcomes"].get("empty", 0)
        out["errors"] = out["outcomes"].get("error", 0)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--split", default="evolve", choices=("evolve", "holdout", "all"))
    ap.add_argument("--model", default=os.environ.get("SYNAPSE_SCORECARD_MODEL", ""),
                    help="local model tag; or set SYNAPSE_SCORECARD_MODEL")
    ap.add_argument("--no-model", action="store_true")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    if not a.model and not a.no_model:
        ap.error("name the local model: --model <tag>, or set SYNAPSE_SCORECARD_MODEL, or pass --no-model")

    spec = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    items = select(spec["items"], a.split)
    where, store, tracker = import_tree(a.repo)
    t0 = time.time()
    h_rows = handler_layer(items, spec["decisions"], store, tracker)
    result = {"synapse_file": where, "questions_sha256": sha256(QUESTIONS), "fixtures": QUESTIONS_SET,
              "split": a.split,
              "memory_backend": "jsonl (scratch store; Moneta not exercised)",
              "handler": {"summary": summarize(h_rows, "handler"), "rows": h_rows,
                          "seconds": round(time.time() - t0, 2)}}
    if a.no_model:
        result["model"] = {"unmeasured": "--no-model"}
    else:
        t1 = time.time()
        try:
            facts = model_facts(a.model)
        except Exception as exc:
            facts = None
            result["model"] = {"unmeasured": f"model not reachable: {exc!r}"[:300]}
        if facts:
            m_rows, roster = model_layer(items, spec["decisions"], store, tracker, a.model,
                                         facts["window"], spec["context"], a.runs)
            per_run = [summarize([r for r in m_rows if r["run"] == k], "model") for k in range(a.runs)]
            result["model"] = {"facts": facts, "sampling": {"temperature": TEMPERATURE, "seed": SEED,
                                                           "max_tokens": MAX_TOKENS,
                                                           "endpoint": "/v1/chat/completions"},
                               "roster": roster, "runs": a.runs, "per_run": per_run,
                               "rows": m_rows, "seconds": round(time.time() - t1, 1)}
    text = json.dumps(result, indent=1)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
