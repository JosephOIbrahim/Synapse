"""Seat latency probe: the latency thread's 20 tasks, driven through the panel's own provider.

    python -B probe_loop.py <base_url> <label> --repo <tree> [--alias] [--reps N] [--only i ...]
                            [--pid PID] [--out-dir DIR]
                            [--score --max-failed-creates N --min-completed N]

Origin: C:/Users/User/synapse-latency-probe/session-1207/probe2.py (the latency
thread's harness, 2026-12-07). Its tasks, scene and seat allowlist are copied
into seat_tasks.json, and the LOP type names it checks creates against into
lop_types_h22.0.400.json, each with a provenance block. What differs from probe2:

- every round goes through the tree's registry.build_provider("custom") ->
  CustomProvider.stream, the transport the seat uses, so SYNAPSE_CUSTOM_MAX_TOKENS
  and the provider's own message conversion are in the path;
- after a round with tool calls, the tree's claude_worker._end_turn_after_build
  (loaded from source, no Qt) decides whether the turn ends there, as the worker
  loop does with SYNAPSE_END_TURN_ON_BUILD=1;
- prompt_ms and pred_ms are not visible through the stream (None here); the
  prefill/decode split still needs probe2.

Not the Qt worker: nothing else the worker does between rounds runs here.

--score prints one line for the substrate loop's command metric:
    LOOP_SCORE median_done_s=<x> p90_done_s=<y> failed_creates=<n> completed=<m>/<k>
median_done_s is 1e9 when failed creates exceed --max-failed-creates or fewer than
--min-completed tasks completed, so a faster but wrong tree never scores better.

Knobs (environment): SYNAPSE_END_TURN_ON_BUILD=1, SYNAPSE_CUSTOM_MAX_TOKENS=<n>.
"""
from __future__ import annotations

import argparse
import ast
import difflib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SEAT = json.load(open(os.path.join(HERE, "seat_tasks.json"), encoding="utf-8"))
TASKS = [(t["cls"], t["prompt"], set(t["expect"]) if t["expect"] else None, t["needs_scene"])
         for t in SEAT["tasks"]]
SCENE = SEAT["scene"]
SEAT_ALLOW = ",".join(SEAT["seat_allow"])
LOP = set(json.load(open(os.path.join(HERE, "lop_types_h22.0.400.json"), encoding="utf-8"))["types"])
LOP_BARE = {t.split("::")[0] if t.count("::") == 1 else t for t in LOP} | LOP
FAILED_SCORE = 1e9
MAX_ROUNDS = 6


def _exists(t):
    return t in LOP_BARE


def _creates(args):
    out = []

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k in ("type", "node_type") and isinstance(v, str):
                    out.append(str(v).split("/")[-1])
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(args)
    return out


class Canned:
    """probe2's canned tool results: creates checked against the catalogue, a
    small neutral scene for edit and read tasks."""

    def __init__(self, alias, scene, repo):
        self.alias = alias
        self.scene = list(scene)
        self.ta = None
        if alias:
            sys.path.insert(0, os.path.join(repo, "python"))
            try:
                from synapse.core import type_alias
                self.ta = type_alias
            except ImportError:  # a tree without the alias layer: names are checked as written
                self.alias = False

    def __call__(self, name, args):
        """Returns (result, failed_create_count)."""
        if name.startswith("synapse_inspect") or name in ("houdini_network_explain", "synapse_recall",
                                                         "houdini_layout_network"):
            return ({"status": "ok", "context": "/stage", "nodes": self.scene if self.scene else [],
                     "note": "" if self.scene else "empty stage"}, 0)
        if name == "houdini_get_parm":
            return ({"status": "ok", "value": 1.0}, 0)
        types = _creates(args) if name == "houdini_create_node" or "type" in json.dumps(args) else []
        if not types:
            return ({"status": "ok"}, 0)
        created, bad = [], []
        for t in types:
            if _exists(t.lower()) or _exists(t):
                created.append(t)
                continue
            if self.alias:
                r = (self.ta.resolve(t, lambda c: _exists(c), "Lop")
                     if "category" in self.ta.resolve.__code__.co_varnames
                     else self.ta.resolve(t, lambda c: _exists(c)))
                if r:
                    created.append(r)
                    continue
            bad.append(t)
        if bad:
            close = difflib.get_close_matches(bad[0].lower(), sorted(LOP_BARE), n=5, cutoff=0.5)
            hint = getattr(self.ta, "no_such_type_hint", None) if self.alias else None
            h = hint(bad[0], "Lop") if hint else None
            err = "Couldn't find node type '%s' under /stage." % bad[0]
            return (({"status": "error", "error": err, "hint": h} if h
                     else {"status": "error", "error": err, "suggestions": close}), len(bad))
        paths = []
        for c in created:
            stem = c.split("::")[0]
            n = 1 + sum(1 for x in self.scene if x["type"].split("::")[0] == stem)
            paths.append("/stage/%s%d" % (stem, n))
            self.scene.append({"path": paths[-1], "type": c})
        return ({"status": "ok", "created": paths}, 0)


def sampler(pid, path, stop):
    """GPU memory and the model server's RAM every 2 s (probe2's sampler)."""
    with open(path, "a", encoding="utf-8") as f:
        while not stop.is_set():
            try:
                g = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,utilization.gpu",
                                    "--format=csv,noheader,nounits"], capture_output=True, text=True,
                                   timeout=5).stdout.strip()
                rss = None
                if pid:
                    o = subprocess.run(["powershell", "-NoProfile", "-Command",
                                        "(Get-Process -Id %d).WorkingSet64" % pid],
                                       capture_output=True, text=True, timeout=10).stdout.strip()
                    rss = int(o) // (1 << 20) if o.isdigit() else None
                f.write(json.dumps({"t": time.time(), "gpu": g, "llama_rss_mib": rss}) + "\n")
                f.flush()
            except Exception as e:  # the sampler must never kill the run
                f.write(json.dumps({"t": time.time(), "err": str(e)}) + "\n")
            stop.wait(2)


def load_end_turn_check(repo):
    """claude_worker._end_turn_after_build from the tree's source, without importing Qt.
    None for a tree that has no such check."""
    path = os.path.join(repo, "python", "synapse", "panel", "claude_worker.py")
    tree = ast.parse(open(path, encoding="utf-8").read())
    keep = [n for n in tree.body
            if (isinstance(n, ast.FunctionDef) and n.name == "_end_turn_after_build")
            or (isinstance(n, ast.Assign) and any(getattr(t, "id", "") in ("END_TURN_ON_BUILD_ENV", "BUILD_TOOLS")
                                                   for t in n.targets))]
    if not any(isinstance(n, ast.FunctionDef) for n in keep):
        return None
    ns = {"os": os}
    exec(compile(ast.Module(body=keep, type_ignores=[]), path, "exec"), ns)
    return ns["_end_turn_after_build"]


def make_provider(base, scratch):
    """The tree's own Custom provider for the server at base, with a scratch model-access policy."""
    os.environ["SYNAPSE_MODEL_POLICY"] = os.path.join(scratch, "model-policy.json")
    os.environ["SYNAPSE_PANEL_SETTINGS"] = os.path.join(scratch, "panel-settings.json")
    from synapse import model_access
    from synapse.panel.connections import provider_spec
    from synapse.panel.providers import registry
    registry._custom_config = lambda: {"base_url": base.rstrip("/") + "/v1", "model": "x", "key_env": ""}
    prov = registry.build_provider("custom")
    model_access.save_policy("ask", (provider_spec(prov),))
    return prov


def run_task(prov, system, tools, task, alias, repo, end_check, on_round=None):
    """One task, up to MAX_ROUNDS model rounds. Returns its summary row."""
    cls, prompt, expect, needs_scene = task
    canned = Canned(alias, SCENE if needs_scene else [], repo)
    msgs = [{"role": "user", "content": prompt}]
    t_task, failed, first_types, rounds, ended_by, t_wired = 0.0, 0, None, 0, None, None
    for rnd in range(1, MAX_ROUNDS + 1):
        t0 = time.perf_counter()
        stop_reason, blocks = prov.stream(messages=msgs, tools=tools, system=system, api_key="",
                                          emit_token=lambda s: None, should_abort=lambda: False)
        wall = time.perf_counter() - t0
        rounds, t_task = rnd, t_task + wall
        usage = getattr(prov, "last_usage", None) or {}
        calls = [b for b in blocks if b.get("type") == "tool_use"]
        results = [canned(b["name"], b.get("input") or {}) for b in calls]
        rf = sum(x[1] for x in results)
        failed += rf
        types = [t for b in calls for t in _creates(b.get("input") or {})]
        if first_types is None and types:
            first_types = types
        if t_wired is None and not rf and any(isinstance(r, dict) and r.get("created") for r, _ in results):
            t_wired = t_task
        if on_round:
            on_round({"round": rnd, "wall_s": round(wall, 2), "prompt_n": usage.get("input_tokens"),
                      "pred_n": usage.get("output_tokens"), "stop_reason": stop_reason,
                      "tools": [b["name"] for b in calls], "types": types, "failed_creates": rf})
        if not calls:
            ended_by = "model" if stop_reason != "length" else "length"
            break
        tool_results = [{"type": "tool_result", "tool_use_id": b["id"], "content": json.dumps(r),
                         "is_error": r.get("status") == "error"} for b, (r, _) in zip(calls, results)]
        msgs = msgs + [{"role": "assistant", "content": blocks}, {"role": "user", "content": tool_results}]
        if end_check is not None and end_check(calls, tool_results, [None] * len(calls)):
            ended_by = "build_landed"
            break
    ok_first = None
    if expect is not None and first_types is not None:
        ft = {t.lower().split("::")[0] for t in first_types}
        ok_first = expect.issubset(ft) and ft.issubset(expect)
    return {"cls": cls, "task_wall_s": round(t_task, 2), "rounds": rounds, "failed_creates": failed,
            "first_types": first_types, "first_ok": ok_first, "ended_by": ended_by or "round_cap",
            "completed": ended_by in ("model", "build_landed"),
            "wired_s": None if t_wired is None else round(t_wired, 2)}


def quantile(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))] if xs else None


def score(rows, max_failed_creates, min_completed):
    """The command-metric line. The correctness gate is inside the number."""
    walls = [r["task_wall_s"] for r in rows]
    failed = sum(r["failed_creates"] for r in rows)
    done = sum(1 for r in rows if r["completed"])
    med, p90 = quantile(walls, 0.5), quantile(walls, 0.9)
    gated = (not rows or (max_failed_creates is not None and failed > max_failed_creates)
             or (min_completed is not None and done < min_completed))
    value = FAILED_SCORE if gated else med
    return ("LOOP_SCORE median_done_s=%s p90_done_s=%s failed_creates=%d completed=%d/%d%s"
            % (value, p90, failed, done, len(rows), " GATED" if gated else ""))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("label")
    ap.add_argument("--repo", required=True)
    ap.add_argument("--alias", action="store_true")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--only", type=int, nargs="*")
    ap.add_argument("--pid", type=int)
    ap.add_argument("--out-dir", default=HERE)
    ap.add_argument("--score", action="store_true")
    ap.add_argument("--max-failed-creates", type=int)
    ap.add_argument("--min-completed", type=int)
    a = ap.parse_args(argv)
    if a.score and (a.max_failed_creates is None or a.min_completed is None):
        ap.error("--score needs --max-failed-creates and --min-completed: an ungated score could keep a wrong tree")
    os.makedirs(a.out_dir, exist_ok=True)
    os.environ["SYNAPSE_WORKER_TOOL_ALLOWLIST"] = SEAT_ALLOW
    py = os.path.join(a.repo, "python")
    sys.path.insert(0, py)
    import synapse
    if not os.path.abspath(synapse.__file__).startswith(os.path.abspath(py)):
        raise SystemExit("synapse imported from %s, not %s" % (synapse.__file__, a.repo))
    from synapse.panel.system_prompt import build_system_prompt
    from synapse.panel.tool_bridge import get_anthropic_tools_for_worker
    system = build_system_prompt({})
    tools = get_anthropic_tools_for_worker()
    prov = make_provider(a.base, tempfile.mkdtemp(prefix="probe_loop_"))
    end_check = load_end_turn_check(a.repo)
    knobs = {k: os.environ.get(k) for k in ("SYNAPSE_END_TURN_ON_BUILD", "SYNAPSE_CUSTOM_MAX_TOKENS")}
    rounds_path = os.path.join(a.out_dir, "p2-%s.jsonl" % a.label)
    tasks_path = os.path.join(a.out_dir, "p2-%s-tasks.jsonl" % a.label)
    stop = threading.Event()
    threading.Thread(target=sampler, args=(a.pid, os.path.join(a.out_dir, "mem-%s.jsonl" % a.label), stop),
                     daemon=True).start()
    print(json.dumps({"system_chars": len(system), "tools": len(tools), "max_tokens": prov._max_tokens,
                      "end_turn_check": end_check is not None, "knobs": knobs}), flush=True)
    rows = []
    try:
        for rep in range(a.reps):
            for i, task in enumerate(TASKS):
                if a.only and i not in a.only:
                    continue
                head = {"label": a.label, "rep": rep, "task": i, "cls": task[0]}

                def log_round(r, head=head):
                    with open(rounds_path, "a", encoding="utf-8") as f:
                        f.write(json.dumps({**head, **r}) + "\n")
                row = {**head, **run_task(prov, system, tools, task, a.alias, a.repo, end_check, log_round)}
                rows.append(row)
                with open(tasks_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(row) + "\n")
                print(json.dumps(row), flush=True)
    finally:
        stop.set()
    if a.score:
        print(score(rows, a.max_failed_creates, a.min_completed), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
