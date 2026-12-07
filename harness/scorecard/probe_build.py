"""Network-build latency probe - headless hython, inside the tree under test.

    hython probe_build.py --repo <tree> --split evolve|holdout|all [--model M]
                          [--provider ollama|anthropic|custom] [--endpoint URL] [--out f]

--provider custom talks to an OpenAI-compatible server (a local llama.cpp, the
way the panel's Custom engine does) at --endpoint, posting to
<endpoint>/v1/chat/completions with the cap the tree's Custom provider uses
(registry.custom_max_tokens(), else 4096) and no sampling overrides: the
server's own settings stand, as they do for the artist.

The third axis next to recall and utility: wall time from the typed line to
the finished, wired network, and where that time goes.

One case = one artist line in a new conversation, on a scratch scene of a
fixed size. The model sees the tree's own panel system prompt and the roster
the case names; each tool call it makes is dispatched in-process through the
same registry entry the panel uses (TOOL_DISPATCH -> SynapseHandler.handle),
its result goes back to the model, and the turn ends when the model stops
calling tools (or at the turn cap). Then the display node is force-cooked.

The split, per case:
  model_s      sum of model calls. For a local Ollama model, Ollama's own
               counters split it: load_s, prompt_s (reading the prompt: the
               time to first token), gen_s (writing the reply), gen_tokens.
  tools_s      sum of handler time for every tool call: Houdini building
  cook_s       the final forced cook of the display node
  overhead_s   wall minus the three (this probe's own glue)
  round_trips  tool calls made. In the panel each one is also an HTTP round
               trip to the local MCP endpoint; in-process there is none, so
               the per-trip cost is NOT in these numbers. Said, not hidden.

A case passes when its expected nodes exist (fixture) or when it made at least
its minimum number of new nodes, all wired to each other (others).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import probe_latency  # noqa: E402  (shared scene builder)

import probe_recall as pr  # noqa: E402  (fixture resolver)

PROMPTS, PROMPTS_SET = pr.fixture("prompts.json")
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
TEMPERATURE, SEED, MAX_TOKENS = 0, 42, 16384
MAX_TURNS = 6


class MalformedToolCall(RuntimeError):
    """Ollama could not parse the tool call the model wrote. An outcome of the
    case (the model failed), not an infrastructure error."""


def ollama_chat(model, system, messages, tools, timeout=600):
    body = {"model": model, "stream": False, "messages": [{"role": "system", "content": system}] + messages,
            "options": {"temperature": TEMPERATURE, "seed": SEED, "num_predict": MAX_TOKENS}}
    if tools:
        body["tools"] = tools
    req = urllib.request.Request(OLLAMA + "/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read())
    except urllib.error.HTTPError as exc:  # keep Ollama's own reason, not just "500"
        body = exc.read()[:300]
        if exc.code == 500 and b"looking for beginning of value" in body:
            raise MalformedToolCall(f"{time.perf_counter() - t0:.3f}|{body!r}") from exc
        raise RuntimeError(f"ollama {exc.code}: {body!r}") from exc
    wall = time.perf_counter() - t0
    msg = d.get("message") or {}
    calls = [(c["function"]["name"], c["function"].get("arguments") or {}) for c in (msg.get("tool_calls") or [])]
    ns = 1e-9
    timing = {"wall_s": wall, "load_s": (d.get("load_duration") or 0) * ns,
              "prompt_s": (d.get("prompt_eval_duration") or 0) * ns,
              "gen_s": (d.get("eval_duration") or 0) * ns, "prompt_tokens": d.get("prompt_eval_count"),
              "thinking_chars": len(msg.get("thinking") or ""), "content_chars": len(msg.get("content") or ""),
              "gen_tokens": d.get("eval_count"), "done_reason": d.get("done_reason")}
    assistant = {"role": "assistant", "content": msg.get("content") or "",
                 **({"tool_calls": msg["tool_calls"]} if msg.get("tool_calls") else {})}
    return calls, msg.get("content") or "", timing, assistant


def custom_max_tokens() -> int:
    """The cap the tree's Custom provider would send (its setting, else its constant)."""
    from synapse.panel.providers import registry
    fn = getattr(registry, "custom_max_tokens", None)
    return fn() if callable(fn) else getattr(registry, "CUSTOM_MAX_TOKENS", 4096)


def custom_window(endpoint):
    """llama.cpp's own report of the window it runs with (GET /props), or None."""
    try:
        with urllib.request.urlopen(endpoint.rstrip("/") + "/props", timeout=5) as r:
            n = ((json.loads(r.read()).get("default_generation_settings") or {}).get("n_ctx"))
        return n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else None
    except Exception:
        return None


def custom_chat(endpoint, model, system, messages, tools, timeout=900):
    body = {"model": model, "max_tokens": custom_max_tokens(),
            "messages": [{"role": "system", "content": system}] + messages}
    if tools:
        body["tools"] = tools
    req = urllib.request.Request(endpoint.rstrip("/") + "/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read())
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"custom endpoint {exc.code}: {exc.read()[:300]!r}") from exc
    wall = time.perf_counter() - t0
    ch = (d.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    calls = []
    for j, c in enumerate(msg.get("tool_calls") or []):
        try:
            args = json.loads(c["function"].get("arguments") or "{}")
        except ValueError:
            args = {}
        calls.append((c["function"]["name"], args, c.get("id") or f"call_{j}"))
    tm, u = d.get("timings") or {}, d.get("usage") or {}
    timing = {"wall_s": wall, "prompt_s": (tm.get("prompt_ms") or 0) / 1000,
              "gen_s": (tm.get("predicted_ms") or 0) / 1000,
              "prompt_tokens": tm.get("prompt_n", u.get("prompt_tokens")), "cache_tokens": tm.get("cache_n"),
              "gen_tokens": tm.get("predicted_n", u.get("completion_tokens")),
              "content_chars": len(msg.get("content") or ""), "done_reason": ch.get("finish_reason")}
    assistant = {"role": "assistant", "content": msg.get("content") or None,
                 **({"tool_calls": [{"id": cid, "type": "function",
                                     "function": {"name": n, "arguments": json.dumps(a)}}
                                    for n, a, cid in calls]} if calls else {})}
    return calls, msg.get("content") or "", timing, assistant


def anthropic_chat(model, system, messages, tools, timeout=600):
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        raise RuntimeError("no ANTHROPIC_API_KEY in this environment")
    body = {"model": model, "max_tokens": 4096, "system": system, "messages": messages,
            "tools": [{"name": t["name"], "description": t.get("description", ""),
                       "input_schema": t.get("input_schema") or {"type": "object"}} for t in tools]}
    req = urllib.request.Request(os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com") + "/v1/messages",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "x-api-key": key,
                                          "anthropic-version": "2023-06-01"})
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read())
    wall = time.perf_counter() - t0
    blocks = d.get("content") or []
    calls = [(b["name"], b.get("input") or {}, b["id"]) for b in blocks if b.get("type") == "tool_use"]
    text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
    u = d.get("usage") or {}
    timing = {"wall_s": wall, "prompt_tokens": u.get("input_tokens"), "gen_tokens": u.get("output_tokens"),
              "done_reason": d.get("stop_reason")}
    return calls, text, timing, {"role": "assistant", "content": blocks}


def roster_for(case, window):
    from synapse.panel.tool_bridge import get_anthropic_tools
    import probe_recall as pr
    if case["roster"].startswith("only:"):
        names = set(case["roster"][5:].split(","))
        return [t for t in get_anthropic_tools() if t["name"] in names]
    tools, _ = pr.tree_roster(window)
    return tools


def node_paths(hou):
    out = set()
    for root in ("/obj", "/stage"):
        for n in hou.node(root).allSubChildren():
            out.add(n.path())
    return out


def call_matches(expect, name, args) -> bool:
    """The first call names the expected tool and carries every expected argument
    (extra arguments, such as a parent path, are allowed)."""
    if name != expect.get("name"):
        return False
    return all(args.get(k) == v for k, v in (expect.get("args") or {}).items())


def warm(model):
    """One untimed call so the first timed case does not pay the cold load. The
    load is still reported per turn (load_s), so a cold start is never hidden."""
    try:
        ollama_chat(model, "", [{"role": "user", "content": "ok /no_think"}], [], timeout=300)
    except Exception:  # a failure here shows up again, recorded, in the first case
        pass


def run_case(hou, handler, case, size_name, model, provider, window, endpoint=None):
    from synapse.core.protocol import SynapseCommand
    from synapse.mcp._tool_registry import TOOL_DISPATCH
    from synapse.panel.system_prompt import build_system_prompt
    from synapse.panel.providers.nemotron_provider import _to_openai_tools

    probe_latency.build_scene(hou, probe_latency.SIZES[size_name])
    if case["network"].startswith("/obj/") and hou.node(case["network"]) is None:
        hou.node("/obj").createNode("geo", case["network"].rsplit("/", 1)[-1])
    net = hou.node(case["network"])
    before = node_paths(hou)
    before_direct = {c.path() for c in net.children()}
    tools = roster_for(case, window)
    offered = {t["name"] for t in tools}
    system = build_system_prompt({"network": case["network"], "selection": [], "frame": 1,
                                  "hip": "scorecard_scene.hiplc"})
    wire_tools = _to_openai_tools(tools)
    messages = [{"role": "user", "content": case["prompt"]}]
    row = {"id": case["id"], "split": case["split"], "domain": case["domain"], "size": size_name,
           "provider": provider, "n_tools": len(tools), "turns": [], "tool_calls": [], "refused": []}
    t_all = time.perf_counter()
    model_s = tools_s = 0.0
    wired_at = None
    for turn in range(MAX_TURNS):
        if provider == "ollama":
            try:
                calls, text, timing, assistant = ollama_chat(model, system, messages, wire_tools)
            except MalformedToolCall as exc:
                secs, body = str(exc).split("|", 1)
                model_s += float(secs)
                row["malformed_tool_call"] = body
                row["turns"].append({"wall_s": round(float(secs), 3), "done_reason": "malformed_tool_call"})
                break
            calls = [(n, a, None) for n, a in calls]
        elif provider == "custom":
            calls, text, timing, assistant = custom_chat(endpoint, model, system, messages, wire_tools)
        else:
            calls, text, timing, assistant = anthropic_chat(model, system, messages, tools)
        model_s += timing["wall_s"]
        row["turns"].append({k: (round(v, 3) if isinstance(v, float) else v) for k, v in timing.items()})
        messages.append(assistant)
        if not calls:
            row["final_text"] = text[:200]
            break
        results = []
        for name, args, call_id in calls:
            if isinstance(args, str):
                try:
                    args = json.loads(args or "{}")
                except ValueError:
                    args = {}
            if "first_call" not in row:
                row["first_call"] = {"name": name, "args": args}
            entry = TOOL_DISPATCH.get(name)
            t = time.perf_counter()
            if name not in offered:
                # Only what this case offered ever runs: a model with a truncated
                # prompt must not reach code execution, renders or memory writes.
                ok, payload = False, {"error": f"{name} was not offered in this conversation"}
                row["refused"].append(name)
            elif entry is None:
                ok, payload = False, {"error": f"no dispatch for {name}"}
            else:
                cmd_type, builder = entry
                resp = handler.handle(SynapseCommand(type=cmd_type, id=f"b-{turn}-{name}",
                                                     payload=builder(dict(args))))
                ok, payload = resp.success, (resp.data if resp.success else {"error": resp.error})
            dt = time.perf_counter() - t
            tools_s += dt
            if ok:
                wired_at = time.perf_counter() - t_all
            row["tool_calls"].append({"name": name, "ok": ok, "secs": round(dt, 3),
                                      "args": json.dumps(args)[:200]})
            content = json.dumps(payload, default=str)[:4000]
            results.append((call_id, name, content))
        if provider == "ollama":
            messages += [{"role": "tool", "content": c} for _, _, c in results]
        elif provider == "custom":
            messages += [{"role": "tool", "tool_call_id": cid, "content": c} for cid, _, c in results]
        else:
            messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": cid, "content": c} for cid, _, c in results]})
    t_cook = time.perf_counter()
    disp = net.displayNode() if hasattr(net, "displayNode") else None
    if disp is not None:
        disp.cook(force=True)
    row["cooked"] = disp.path() if disp is not None else None
    cook_s = time.perf_counter() - t_cook
    wall = time.perf_counter() - t_all
    new = sorted(node_paths(hou) - before)
    # Pass checks read the case network's direct children only: one asset node's
    # internals must not satisfy "N chained nodes" or match an expected name.
    direct = [c for c in net.children() if c.path() not in before_direct]
    direct_set = {c.path() for c in direct}
    wired = [n for n in direct if any(i is not None and i.path() in direct_set for i in n.inputs())]
    names = {n.name() for n in direct}
    if case.get("expect_call"):
        fc = row.get("first_call") or {}
        row["expect_call_ok"] = call_matches(case["expect_call"], fc.get("name"), fc.get("args") or {})
    if case.get("diagnostic"):
        passed = None  # recorded for its numbers (gen_tokens, done_reason), not scored
    elif case.get("expect_nodes"):
        missing = [n for n in case["expect_nodes"] if n not in names]
        by_name = {n.name(): n for n in direct}
        bad_wires = []
        for child, parent in (case.get("expect_inputs") or {}).items():
            n = by_name.get(child)
            ins = [i.name() for i in n.inputs() if i is not None] if n is not None else []
            if parent not in ins:
                bad_wires.append(f"{child}<-{parent} (has {ins})")
        passed = not missing and not bad_wires
        row["missing"] = missing
        row["bad_wires"] = bad_wires
    else:
        passed = len(direct) >= case.get("min_nodes", 1) and len(wired) >= len(direct) - 1
    row.update({"passed": passed, "headline": bool(case.get("headline")),
                "new_nodes": len(direct), "new_nodes_recursive": len(new), "wired_nodes": len(wired),
                "new_names": sorted(names), "round_trips": len(row["tool_calls"]),
                "wired_s": round(wired_at, 3) if wired_at is not None else None,
                "wall_s": round(wall, 3), "model_s": round(model_s, 3), "tools_s": round(tools_s, 3),
                "cook_s": round(cook_s, 3), "overhead_s": round(wall - model_s - tools_s - cook_s, 3),
                "load_s": round(sum(t.get("load_s", 0) for t in row["turns"]), 3),
                "prompt_s": round(sum(t.get("prompt_s", 0) for t in row["turns"]), 3),
                "gen_s": round(sum(t.get("gen_s", 0) for t in row["turns"]), 3),
                "gen_tokens": sum(t.get("gen_tokens") or 0 for t in row["turns"]),
                "prompt_tokens": [t.get("prompt_tokens") for t in row["turns"]]})
    return row


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--split", default="evolve", choices=("evolve", "holdout", "all"))
    ap.add_argument("--model", default=os.environ.get("SYNAPSE_SCORECARD_MODEL", ""),
                    help="local model tag; or set SYNAPSE_SCORECARD_MODEL")
    ap.add_argument("--provider", default="ollama", choices=("ollama", "anthropic", "custom"))
    ap.add_argument("--endpoint", default=os.environ.get("SYNAPSE_SCORECARD_ENDPOINT", ""),
                    help="custom only: the OpenAI-compatible server, e.g. http://127.0.0.1:18442")
    ap.add_argument("--sizes", default="small,large")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    if not a.model:
        ap.error("name the local model: --model <tag>, or set SYNAPSE_SCORECARD_MODEL")
    if a.provider == "custom" and not a.endpoint:
        ap.error("--provider custom needs --endpoint (or SYNAPSE_SCORECARD_ENDPOINT)")

    py = str(Path(a.repo, "python").resolve())
    sys.path.insert(0, py)
    for var in ("SYNAPSE_WORKER_TOOL_ALLOWLIST", "SYNAPSE_WORKER_TOOL_MODE"):
        os.environ.pop(var, None)
    os.environ["SYNAPSE_MEMORY_BACKEND"] = "jsonl"
    import hou
    import synapse
    where = Path(synapse.__file__).resolve()
    if not where.is_relative_to(Path(py)):
        raise SystemExit(f"synapse imported from {where}, not the tree under test {py}")
    import probe_recall as pr
    from synapse.server.handlers import SynapseHandler

    spec = json.loads(PROMPTS.read_text(encoding="utf-8"))
    cases = pr.select(spec["build"], a.split)
    window = None
    facts = None
    if a.provider == "ollama":
        facts = pr.model_facts(a.model)
        window = facts["window"]
    elif a.provider == "custom":
        window = custom_window(a.endpoint)
        facts = {"model": a.model, "endpoint": a.endpoint, "window": window, "max_tokens": custom_max_tokens()}
    # A scratch hip, so anything a handler writes beside the scene lands in a temp folder.
    scratch = Path(tempfile.mkdtemp(prefix="scorecard_build_"))
    hou.hipFile.clear(suppress_save_prompt=True)
    try:
        hou.hipFile.save(str(scratch / "scorecard_scene.hip"))
    except Exception as exc:  # recorded; the probe still runs on an untitled scene
        print(f"scratch hip not saved: {exc}", file=sys.stderr)
    # The handler writes an audit entry per call. Point the log at a
    # scratch folder first, so a probe never writes into ~/.synapse/audit.
    from synapse.core.audit import AuditLog
    AuditLog.reset_instance()
    AuditLog.get_instance(log_dir=Path(tempfile.mkdtemp(prefix="scorecard_audit_")))
    handler = SynapseHandler()
    if a.provider == "ollama":
        warm(a.model)
    rows = []
    for case in cases:
        for size in a.sizes.split(","):
            try:
                row = run_case(hou, handler, case, size, a.model, a.provider, window, a.endpoint)
            except Exception as exc:  # recorded, never hidden
                row = {"id": case["id"], "split": case["split"], "domain": case["domain"], "size": size,
                       "provider": a.provider, "error": repr(exc)[:300], "passed": None}
            rows.append(row)
            print(json.dumps({k: row.get(k) for k in ("id", "size", "passed", "wall_s", "model_s",
                                                       "tools_s", "cook_s", "round_trips", "error")}),
                  file=sys.stderr, flush=True)
    hou.hipFile.clear(suppress_save_prompt=True)
    out = {"synapse_file": str(where), "houdini": hou.applicationVersionString(), "provider": a.provider,
           "fixtures": PROMPTS_SET, "scratch_dir": str(scratch),
           "model": a.model, "facts": facts,
           "sampling": ({"server_defaults": True, "max_tokens": facts["max_tokens"],
                         "endpoint": a.endpoint.rstrip("/") + "/v1/chat/completions"} if a.provider == "custom"
                        else {"temperature": TEMPERATURE, "seed": SEED, "max_tokens": MAX_TOKENS,
                              "endpoint": "/api/chat" if a.provider == "ollama" else "/v1/messages"}),
           "max_turns": MAX_TURNS, "rows": rows}
    text = json.dumps(out, indent=1)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
