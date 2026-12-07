"""Recall probe - runs INSIDE the tree under test (a child of run.py).

    python probe_recall.py --repo <tree> --split evolve|holdout|all
                           [--backend jsonl|moneta]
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

--backend moneta runs the same questions with a scratch Moneta store behind
the tree's memory layer instead of jsonl: SYNAPSE_MEMORY_BACKEND=moneta, the
way the tree's own selector builds it. A fallback to jsonl is refused, never
scored. While it runs, a profile hook counts every Python call into the moneta
package and the result records where moneta was imported from and how many
calls landed there. That record ("exercised") is what lets the release gate
tell a card that moved Moneta from one that only had it on the path.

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


BACKENDS = ("jsonl", "moneta")


def import_tree(repo: str, backend: str = "jsonl"):
    """Import synapse from the tree under test and prove it."""
    py = str(Path(repo, "python").resolve())
    sys.path.insert(0, py)
    os.environ["SYNAPSE_MEMORY_BACKEND"] = backend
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


class CallCounter:
    """Counts Python calls whose code lives under one package directory.

    sys.setprofile plus threading.setprofile, so a call made on a worker thread
    the package starts after install is counted too. Calls into C extensions
    are not frames and are not counted; the Python layer around them is."""

    def __init__(self, package_dir: Path):
        self.root = str(package_dir.resolve())
        self.calls = 0
        self.by_phase: dict[str, int] = {}
        self.functions: set[str] = set()
        self.phase = "setup"
        self._seen: dict[str, bool] = {}

    def _inside(self, filename: str) -> bool:
        hit = self._seen.get(filename)
        if hit is None:
            try:
                hit = Path(filename).resolve().is_relative_to(self.root)
            except (OSError, ValueError):
                hit = False
            self._seen[filename] = hit
        return hit

    def _hook(self, frame, event, arg):
        if event == "call" and self._inside(frame.f_code.co_filename):
            self.calls += 1
            self.by_phase[self.phase] = self.by_phase.get(self.phase, 0) + 1
            self.functions.add(f"{Path(frame.f_code.co_filename).name}:{frame.f_code.co_name}")

    def start(self):
        import threading
        threading.setprofile(self._hook)
        sys.setprofile(self._hook)

    def stop(self):
        import threading
        sys.setprofile(None)
        threading.setprofile(None)

    def record(self, module_file: str) -> dict:
        return {"module": "moneta", "module_file": module_file, "package_dir": self.root,
                "calls": self.calls, "calls_by_phase": dict(self.by_phase),
                "distinct_functions": len(self.functions)}


COUNTER: CallCounter | None = None  # set only for --backend moneta


def phase(name: str):
    if COUNTER is not None:
        COUNTER.phase = name


def moneta_counter() -> tuple[CallCounter, str]:
    """The counter for the moneta package the tree's runtime will use. Refuses
    when moneta does not import here: that run would score jsonl."""
    from synapse.memory import moneta_runtime as mr
    if not mr.moneta_available():
        raise SystemExit(f"not exercised: moneta does not import ({mr.import_error()}); "
                         "the store would fall back to jsonl")
    import moneta
    module_file = str(Path(moneta.__file__).resolve())
    return CallCounter(Path(module_file).parent), module_file


def require_backend(store, mem, backend: str):
    """The store the tree built is the one asked for, or the run stops."""
    served = store._classify_backend(mem.store)
    fell = store.backend_fallback()
    if served != backend or (backend != "jsonl" and fell is not None):
        raise SystemExit(f"not exercised: asked for {backend}, the tree served {served} "
                         f"(fallback: {fell})")


def make_bridge(store, tracker, decisions: dict, backend: str = "jsonl"):
    phase("store")
    mem = store.SynapseMemory(tempfile.mkdtemp(prefix="scorecard_recall_"))
    if backend != "jsonl":  # the jsonl default reads nothing new from the tree
        require_backend(store, mem, backend)
    b = tracker.SynapseBridge.__new__(tracker.SynapseBridge)
    b._synapse, b._markdown_sync, b._context_cache = mem, None, None
    ids = {}
    for key, d in decisions.items():
        r = b.handle_memory_decide({"decision": d["decision"], "reasoning": d["reasoning"], "scope": "scene"})
        if not r.get("recorded"):
            raise SystemExit(f"could not store decision {key}: {r}")
        ids[key] = r.get("id")
    phase("between")
    return b, ids


def recall(b, args: dict):
    """The tree's recall handler, the only span counted as the "recall" phase: a
    background thread's calls while the model thinks land in "between"."""
    phase("recall")
    try:
        return b.handle_memory_recall(args)
    finally:
        phase("between")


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


def handler_layer(items, decisions, store, tracker, backend="jsonl"):
    b, _ = make_bridge(store, tracker, decisions, backend)
    rows = []
    for it in items:
        res = recall(b, {"query": it["query"]})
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


def model_layer(items, decisions, store, tracker, model, window, ctx, runs, backend="jsonl"):
    from synapse.panel.system_prompt import build_system_prompt
    tools, fitted = tree_roster(window)
    rows = []
    for run in range(runs):
        b, _ = make_bridge(store, tracker, decisions, backend)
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
                        res = recall(b, args)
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
    ap.add_argument("--backend", default="jsonl", choices=BACKENDS,
                    help="the memory backend behind the scratch store (default jsonl)")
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
    where, store, tracker = import_tree(a.repo, a.backend)
    global COUNTER
    module_file = None
    if a.backend == "moneta":
        COUNTER, module_file = moneta_counter()
        COUNTER.start()
    t0 = time.time()
    h_rows = handler_layer(items, spec["decisions"], store, tracker, a.backend)
    result = {"synapse_file": where, "questions_sha256": sha256(QUESTIONS), "fixtures": QUESTIONS_SET,
              "split": a.split, "backend": a.backend,
              "memory_backend": ("moneta (scratch store)" if a.backend == "moneta"
                                 else "jsonl (scratch store; Moneta not exercised)"),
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
                                         facts["window"], spec["context"], a.runs, a.backend)
            per_run = [summarize([r for r in m_rows if r["run"] == k], "model") for k in range(a.runs)]
            result["model"] = {"facts": facts, "sampling": {"temperature": TEMPERATURE, "seed": SEED,
                                                           "max_tokens": MAX_TOKENS,
                                                           "endpoint": "/v1/chat/completions"},
                               "roster": roster, "runs": a.runs, "per_run": per_run,
                               "rows": m_rows, "seconds": round(time.time() - t1, 1)}
    if COUNTER is not None:
        COUNTER.stop()
        result["exercised"] = COUNTER.record(module_file)
        if not COUNTER.by_phase.get("recall"):
            raise SystemExit(f"not exercised: no call reached moneta during recall ({result['exercised']})")
    text = json.dumps(result, indent=1)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
