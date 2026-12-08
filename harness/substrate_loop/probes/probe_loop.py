"""Seat latency probe: the latency thread's 20 tasks, driven through the panel's own provider.

    python -B probe_loop.py <base_url> <label> --repo <tree> [--alias] [--reps N] [--only i ...]
                            [--pid PID] [--out-dir DIR] [--tasks FILE ...]
                            [--score --max-failed-creates N --min-completed N --min-correct N
                             --max-p90 S --max-bad-parms N --max-rig-s S]
    python -B probe_loop.py <base_url> <label> --repo <tree> --tasks <holdout.json> --holdout-score
    python -B probe_loop.py - check --repo <tree> --selfcheck      # guards only, no server

Tasks: seat_tasks.json holds 14 of probe2's 20 (the evolve set the loop's worker
may read); the other 6 live in the mission's holdout file outside the repo.
--tasks seat_tasks.json --tasks <holdout> runs all 20, for a parity run against
probe2. Task ids are probe2's, so task 7 is task 7 in every file.

The tree is never imported into this process: a child (TreeClient) imports it and
hands back the seat tools, their schemas and each call's built payload, so a
candidate's code never runs beside the clock or the grading. The guards also hash
the 8 seat tools other than houdini_set_parm and the system prompt against the
base (seat_schemas.json), and fail when a focus module leaks into this process.

Origin: C:/Users/User/synapse-latency-probe/session-1207/probe2.py (the latency
thread's harness, 2026-12-07). Its tasks, scene and seat allowlist are copied
into seat_tasks.json, and the LOP type names it checks creates against into
lop_types_h22.0.400.json, each with a provenance block. What differs from probe2:

- every round goes through the tree's registry.build_provider("custom") ->
  CustomProvider.stream, the transport the seat uses, so SYNAPSE_CUSTOM_MAX_TOKENS
  and the provider's own message conversion are in the path when the tree has them;
- after a round with tool calls, the tree's claude_worker._end_turn_after_build
  (loaded from source, no Qt) decides whether the turn ends there, as the worker
  loop does with SYNAPSE_END_TURN_ON_BUILD=1 (None, and reported so, for a tree
  without it - the 5.105.4 tree has neither knob);
- prompt_ms and pred_ms are not visible through the stream (None here); the
  prefill/decode split still needs probe2.

The model is fed canned replies shaped like live Houdini's (Canned; since
2026-12-08 no longer probe2's byte for byte: probe2 answered ok to every set,
connect and get, so a bad parm name or path never reached the model). The tree's
own type and parm repair runs in the tree child (TreeClient.repair), never in
this process; scores before and after 2026-12-08 do not compare. Grading happens on the
side, after each task, from the record of what the model wrote (grade_loop.py):
every call must be in the allowlist, validate against the tree's own schema,
build through the tree's payload builder, and read as a real create/set/connect;
each task's `check` (seat_tasks.json) must hold. Startup guards (tree_spec) fail
the whole measurement when the tree no longer offers exactly the seat's tools or
no longer accepts the call shapes the seat writes today, or when a seat tool's
schema differs from the base's (seat_schemas.json) beyond its descriptions and
the one allowed `parms` property on houdini_set_parm.

Not the Qt worker: nothing else the worker does between rounds runs here.
Nothing here runs a handler: a candidate that changes handlers.py is proven by
the mission's handler gates, and by a real-Houdini pass before promotion.

--score prints one line for the substrate loop's command metric:
    LOOP_SCORE charged_rounds=<r> multi_mean_s=<x> p90_done_s=<y> rig_s=<t7> failed_creates=<n>
               completed=<m>/<k> correct=<c>/<k> rounds=<r> bad_parms=<b> multi_set_pairs=<p>[ GATED=<why>]
charged_rounds is the score: each correct task counts its own rounds, each incorrect
one the round cap (MAX_ROUNDS), so giving up early never scores better. It is 1e9
when any gate trips or a startup guard failed. The other fields are what the gates
read, plus the multi class's mean wall time and set pairs for the record.
Each --score run writes into its own score-<stamp>-<pid> folder under --out-dir.

--holdout-score prints, with no gates (the loop compares it against a fresh base run):
    HOLDOUT_SCORE charged_rounds=<r> mean_s=<x> correct=<c>/<k> failed_creates=<n> completed=<m>/<k>
into its own holdout-<stamp>-<pid> folder.

Knobs (environment): SYNAPSE_END_TURN_ON_BUILD=1, SYNAPSE_CUSTOM_MAX_TOKENS=<n>.
"""
from __future__ import annotations

import argparse
import atexit
import ast
import difflib
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

_clock = time.perf_counter  # bound before the tree is imported: a candidate cannot swap the clock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import grade_loop  # noqa: E402

SEAT = json.load(open(os.path.join(HERE, "seat_tasks.json"), encoding="utf-8"))


def _task(t):
    return (t["cls"], t["prompt"], set(t["expect"]) if t["expect"] else None, t["needs_scene"])


def load_tasks(paths):
    """(id, task, check) from task files, in id order. seat_tasks.json is the evolve
    set; the mission's holdout file lives outside the repo, where the worker never
    reads it. Both together are probe2's 20 tasks (for a parity run)."""
    out = {}
    for p in paths:
        for t in json.load(open(p, encoding="utf-8"))["tasks"]:
            if t["id"] in out:
                raise SystemExit("task %d is in more than one task file" % t["id"])
            out[t["id"]] = (_task(t), t.get("check"))
    return [(i, task, check) for i, (task, check) in sorted(out.items())]


TASKS = {t["id"]: _task(t) for t in SEAT["tasks"]}    # the evolve set, by probe2 task id
CHECKS = {t["id"]: t.get("check") for t in SEAT["tasks"]}
SCORED_CLASS = "multi"  # the score is this class's MEAN wall: the rounds the mission is about
RIG_TASK = 7  # key/fill/rim: every multi-class set_parm call the base makes is in this task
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


CTX = json.load(open(os.path.join(HERE, "ctx_h22.0.400.json"), encoding="utf-8"))
LOP_PARMS = {k: set(v) for k, v in json.load(open(os.path.join(HERE, "lop_parms_h22.0.400.json"),
                                                  encoding="utf-8"))["types"].items()}


def _bare(types):
    return {t.split("::")[0] if t.count("::") == 1 else t for t in types} | set(types)


CONTEXT_TYPES = {"Lop": LOP_BARE, "Object": _bare(CTX["types"]["Object"]), "Sop": _bare(CTX["types"]["Sop"])}
_FULL = {"Lop": LOP, "Object": set(CTX["types"]["Object"]), "Sop": set(CTX["types"]["Sop"])}
_ROOTS = ("/out", "/mat", "/ch", "/img", "/tasks", "/shop")  # real, but nothing here checks their types
_NODE_NAME = re.compile(r"[A-Za-z0-9_.\-]+")


def _version(t):
    v = t.split("::")[1] if t.count("::") == 1 else "0"
    try:
        return [float(x) for x in v.split(".")]
    except ValueError:
        return [0.0]


def latest(context, name):
    """What Houdini makes for a bare type name: its newest version. A name that
    already carries a version, or one the catalogue lacks, is kept."""
    if "::" in name:
        return name
    versions = [t for t in _FULL.get(context, ())
                if t == name or (t.startswith(name + "::") and t.count("::") == 1)]
    return max(versions, key=_version) if versions else name


def type_exists(context, t):
    """Whether a type name makes a node under a parent of this network type
    (None: nothing here checks it)."""
    if context is None:
        return True
    known = CONTEXT_TYPES[context]
    return t in known or t.lower() in known


class Canned:
    """The tool replies the model sees, shaped like live Houdini's (2026-12-08).

    probe2's replies answered ok to every set, connect and get, read 1.0 for every
    parm, ignored the requested node name and checked every create against the
    LOP list wherever it was asked for: the model never saw a bad parm name or
    path, and /obj creates failed that Houdini makes. Here, as the live handlers do:

    - a create is checked against its parent's network: /stage (LOP), /obj
      (Object), an Object geo's inside (SOP); an unknown parent is "Couldn't find
      a node"; a bare type makes its newest version (light -> light::2.0); a given
      name is kept (made unique the way Houdini does), an invalid one refused;
    - set, get, connect and inspect_node need the node in the scene; set and get
      need the parm on the node's type (LOP), else the live "Couldn't find
      parameter" error with similar names (handler_helpers._suggest_parms's
      rules); a LOP menu parm takes one of its tokens or an index;
      houdini_set_parm's `parms` form writes all named parms or none;
    - get answers the last value set, else 1.0 (the catalogue holds no defaults);
      inspect_node answers the node's type and its parm names.

    The tree's own repair layers (type_alias, USD parm aliases, parm_repair) run in
    the tree CHILD through `repair` (TreeClient.repair), never in this process.
    Without `repair` (alias off, or tests), names are checked as written.

    After each call, `last` holds what the grader reads and the model never sees:
    the (node, parm, value) writes that landed, the parm names the node lacks, and
    the node paths that did not resolve.
    """

    def __init__(self, alias, scene, repo, repair=None):
        self.repair = repair if alias else None
        self.scene = list(scene)
        self.values = {}
        self.wires = []
        self.last = {}

    # -- scene ------------------------------------------------------------
    def _node(self, path):
        for n in self.scene:
            if n["path"] == path:
                return n
        return None

    def _missing(self, path):
        self.last.setdefault("missing", []).append(str(path))
        path = str(path)
        parent = path.rsplit("/", 1)[0] or "/"
        kids = [n["path"].rsplit("/", 1)[-1] for n in self.scene
                if n["path"].rsplit("/", 1)[0] == parent][:10]
        msg = "Couldn't find a node at '%s'" % path
        if kids:
            msg += " -- did you mean 'Children at that path: %s'?" % ", ".join(kids)
        return {"status": "error", "error": msg}

    def _context(self, parent):
        """The child network type under parent; None when nothing checks it;
        False when the parent does not exist."""
        if parent == "/stage":
            return "Lop"
        if parent == "/obj":
            return "Object"
        if parent in _ROOTS:
            return None
        node = self._node(parent)
        if node is None:
            return False
        if node["type"].split("::")[0] == "geo" and parent.startswith("/obj/"):
            return "Sop"
        return None

    # -- parms ------------------------------------------------------------
    def _parm(self, node, parm, value=None, write=False):
        """(resolved name, repaired-from or None, error reply or None)."""
        names = LOP_PARMS.get(node["type"]) if node["path"].startswith("/stage/") else None
        parm = str(parm)
        if names is None or parm in names:
            return parm, None, None
        if self.repair is not None:
            r = self.repair({"kind": "parm", "name": parm, "type": node["type"], "value": value,
                             "check": write})
            if r.get("resolved"):
                return r["resolved"], (parm if r.get("repaired") else None), None
        self.last.setdefault("unknown_parms", []).append(parm)
        # The hint the live handler gives (handler_helpers._suggest_parms), from the
        # tree's own ranking when it has one; the old substring rule otherwise.
        similar = None
        if self.repair is not None:
            similar = self.repair({"kind": "similar", "name": parm, "type": node["type"]}).get("similar")
        if similar is None:
            needle = parm.lower()
            similar = [n for n in sorted(names) if needle in n.lower() or n.lower() in needle]
            if not similar:
                similar = [n for n in sorted(names) if n.lower().startswith(needle[:3])]
        msg = "Couldn't find parameter '%s' on %s" % (parm, node["path"])
        if similar:
            msg += " -- try 'Similar parameters: %s' instead" % ", ".join(similar[:8])
        return parm, None, {"status": "error", "error": msg}

    def _value(self, node, parm, value):
        tokens = (CTX["lop_menus"].get(node["type"], {}).get(parm)
                  if node["path"].startswith("/stage/") else None)
        if not tokens:
            return None
        if isinstance(value, bool):
            ok = False
        elif isinstance(value, int):
            ok = 0 <= value < len(tokens)
        else:
            ok = str(value) in tokens
        if ok:
            return None
        return {"status": "error",
                "error": "Couldn't set %s on %s to %r: it is a menu; use one of its tokens (%s) or an index 0-%d."
                         % (parm, node["path"], value, ", ".join(tokens), len(tokens) - 1)}

    def _set(self, args):
        node = self._node(args.get("node"))
        if node is None:
            return self._missing(args.get("node")), 0
        batch = isinstance(args.get("parms"), dict)
        pairs = list(args["parms"].items()) if batch else []
        if "parm" in args:
            pairs.append((args["parm"], args.get("value")))
        errors, writes, notes = [], [], []
        for parm, value in pairs:
            resolved, was, err = self._parm(node, parm, value, write=True)
            err = err or self._value(node, resolved, value)
            if err:
                errors.append(err["error"])
                continue
            writes.append((node["path"], resolved, value))
            if was:
                notes.append("parm '%s' does not exist on this node; used '%s'" % (was, resolved))
        if errors:  # nothing is written when any named parm fails
            return {"status": "error", "error": " | ".join(errors)}, 0
        for path, resolved, value in writes:
            self.values[(path, resolved)] = value
        self.last["written"] = writes
        out = {"status": "ok", "node": node["path"]}
        if batch:
            out["parms"] = [w[1] for w in writes]
        elif writes:
            out["parm"] = writes[-1][1]
        if notes:
            out["note"] = "; ".join(notes)
        return out, 0

    def _get(self, args):
        node = self._node(args.get("node"))
        if node is None:
            return self._missing(args.get("node")), 0
        resolved, was, err = self._parm(node, args.get("parm", ""))
        if err:
            return err, 0
        out = {"status": "ok", "parm": resolved, "value": self.values.get((node["path"], resolved), 1.0)}
        if was:
            out["note"] = "parm '%s' does not exist on this node; used '%s'" % (was, resolved)
        return out, 0

    # -- creates ----------------------------------------------------------
    def _name(self, parent, stem, name):
        taken = {n["path"] for n in self.scene}
        if name and "%s/%s" % (parent, name) not in taken:
            return "%s/%s" % (parent, name)
        base = (name.rstrip("0123456789") or name) if name else stem
        i = 1
        while "%s/%s%d" % (parent, base, i) in taken:
            i += 1
        return "%s/%s%d" % (parent, base, i)

    def _create(self, args, types):
        parent = args.get("parent") or "/stage"
        context = self._context(parent)
        if context is False:
            return self._missing(parent), len(types)
        name = args.get("name")
        if name is not None and not _NODE_NAME.fullmatch(str(name)):
            return {"status": "error", "error": "Invalid node name '%s'." % name}, len(types)
        created, bad, notes, hint = [], [], [], None
        for t in types:
            if type_exists(context, t):
                created.append(t if context is None or t in CONTEXT_TYPES[context] else t.lower())
                continue
            r = self.repair({"kind": "type", "name": t, "context": context}) if self.repair else {}
            if r.get("resolved"):
                created.append(r["resolved"])
                if r.get("note"):
                    notes.append(r["note"])
                continue
            hint = hint or r.get("hint")
            bad.append(t)
        if bad:
            close = difflib.get_close_matches(bad[0].lower(), sorted(CONTEXT_TYPES.get(context) or ()),
                                              n=5, cutoff=0.5)
            err = "Couldn't find node type '%s' under %s." % (bad[0], parent)
            return (({"status": "error", "error": err, "hint": hint} if hint
                     else {"status": "error", "error": err, "suggestions": close}), len(bad))
        paths = []
        for c in created:
            full = latest(context, c) if context else c
            paths.append(self._name(parent, full.split("::")[0], name))
            self.scene.append({"path": paths[-1], "type": full})
        out = {"status": "ok", "created": paths}
        if notes:
            out["note"] = "; ".join(notes)
        return out, 0

    def __call__(self, name, args):
        """Returns (result, failed_create_count)."""
        self.last = {}
        if name == "synapse_inspect_node":
            node = self._node(args.get("node"))
            if node is None:
                return self._missing(args.get("node")), 0
            parms = sorted(LOP_PARMS.get(node["type"], ())) if node["path"].startswith("/stage/") else []
            return {"status": "ok", "path": node["path"], "type": node["type"], "parms": parms}, 0
        if name.startswith("synapse_inspect") or name in ("houdini_network_explain", "synapse_recall",
                                                         "houdini_layout_network"):
            return ({"status": "ok", "context": "/stage", "nodes": self.scene if self.scene else [],
                     "note": "" if self.scene else "empty stage"}, 0)
        if name == "houdini_get_parm":
            return self._get(args)
        if name == "houdini_set_parm":
            return self._set(args)
        if name == "houdini_connect_nodes":
            for end in ("source", "target"):
                if self._node(args.get(end)) is None:
                    return self._missing(args.get(end)), 0
            self.wires.append((args["source"], args["target"]))
            self.last["wired"] = True
            return {"status": "ok"}, 0
        types = _creates(args) if name == "houdini_create_node" or "type" in json.dumps(args) else []
        if not types:
            return ({"status": "ok"}, 0)
        return self._create(args, types)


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


def run_task(prov, system, tools, task, alias, repo, end_check, on_round=None, check=None, tree=None,
             repair=None):
    """One task, up to MAX_ROUNDS model rounds. Returns its summary row.

    With a tree, the row is also graded on the side (grade_loop): the replies the
    model sees are the same either way. `repair` is TreeClient.repair (the tree's
    own type and parm repair, run in the child)."""
    cls, prompt, expect, needs_scene = task
    canned = Canned(alias, SCENE if needs_scene else [], repo, repair)
    scene_before = list(canned.scene)
    record = []
    msgs = [{"role": "user", "content": prompt}]
    t_task, failed, first_types, rounds, ended_by, t_wired = 0.0, 0, None, 0, None, None
    for rnd in range(1, MAX_ROUNDS + 1):
        t0 = _clock()
        stop_reason, blocks = prov.stream(messages=msgs, tools=tools, system=system, api_key="",
                                          emit_token=lambda s: None, should_abort=lambda: False)
        wall = _clock() - t0
        rounds, t_task = rnd, t_task + wall
        usage = getattr(prov, "last_usage", None) or {}
        calls = [b for b in blocks if b.get("type") == "tool_use"]
        results, sides = [], []
        for b in calls:
            results.append(canned(b["name"], b.get("input") or {}))
            sides.append(dict(canned.last))  # what landed: the grader reads it, the model never does
        record += [{"name": b["name"], "input": b.get("input") or {}, "result": r, "side": s}
                   for b, (r, _), s in zip(calls, results, sides)]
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
                      "tools": [b["name"] for b in calls], "types": types, "failed_creates": rf,
                      "inputs": [b.get("input") or {} for b in calls],
                      # the canned reply and what landed, per call, so a run can be audited
                      # after the fact (repairs used, writes refused); the grader reads `sides`
                      "replies": [r for r, _ in results], "sides": sides})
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
    row = {"cls": cls, "task_wall_s": round(t_task, 2), "rounds": rounds, "failed_creates": failed,
           "first_types": first_types, "first_ok": ok_first, "ended_by": ended_by or "round_cap",
           "completed": ended_by in ("model", "build_landed"),
           "wired_s": None if t_wired is None else round(t_wired, 2)}
    if tree is not None:
        g = grade_loop.grade(check, record, scene_before, canned.scene, tree)
        row.update(correct=g["correct"] and row["completed"], problems=g["problems"],
                   bad_parms=g["bad_parms"], set_pairs=g["set_pairs"])
    return row


def quantile(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))] if xs else None


GATES = ("max_failed_creates", "min_completed", "min_correct", "max_p90", "max_bad_parms", "max_rig_s")


def charged_rounds(rows):
    """Rounds a run cost, an incorrect task charged the full cap: the 2026-12-08
    base runs read 106/103/111 on this (7.5% range over mean), against 14% for
    plain rounds and 33% for the multi class's mean wall time."""
    return sum(r["rounds"] if r.get("correct") else MAX_ROUNDS for r in rows)


def score(rows, max_failed_creates, min_completed, min_correct=None, max_p90=None,
          max_bad_parms=None, max_rig_s=None, guard_failure=None):
    """The command-metric line. Every gate is inside the number: a tripped gate,
    or a failed startup guard, scores FAILED_SCORE (1e9), never a count.

    The number is charged_rounds over every task. Failed creates, completed and
    correct tasks, p90 over every task but the rig task, bad parm names and the rig
    task's own mean wall
    time are no-worse gates against the base."""
    multi = [r["task_wall_s"] for r in rows if r["cls"] == SCORED_CLASS]
    # p90 leaves out the rig task: its reps take ~20 s and sit on the p90 cut, so
    # p90 measured how many rig reps finished, not speed (2026-12-08 A/B). The rig
    # task keeps its own gate, rig_s.
    walls = [r["task_wall_s"] for r in rows if r.get("task") != RIG_TASK]
    failed = sum(r["failed_creates"] for r in rows)
    done = sum(1 for r in rows if r["completed"])
    correct = sum(1 for r in rows if r.get("correct"))
    rounds = sum(r["rounds"] for r in rows)
    bad_parms = sum(r.get("bad_parms", 0) for r in rows)
    pairs = sum(r.get("set_pairs", 0) for r in rows if r["cls"] == SCORED_CLASS)
    med = round(sum(multi) / len(multi), 3) if multi else None
    p90 = quantile(walls, 0.9)
    rig = [r["task_wall_s"] for r in rows if r.get("task") == RIG_TASK]
    rig_s = round(sum(rig) / len(rig), 3) if rig else None
    trips = []
    if guard_failure:
        trips.append("guard")
    if not rows:
        trips.append("no_rows")
    for name, bad in (("failed_creates", max_failed_creates is not None and failed > max_failed_creates),
                      ("completed", min_completed is not None and done < min_completed),
                      ("correct", min_correct is not None and correct < min_correct),
                      ("p90", max_p90 is not None and p90 is not None and p90 > max_p90),
                      ("bad_parms", max_bad_parms is not None and bad_parms > max_bad_parms),
                      ("rig", max_rig_s is not None and (rig_s is None or rig_s > max_rig_s))):
        if bad:
            trips.append(name)
    value = FAILED_SCORE if trips else charged_rounds(rows)
    return ("LOOP_SCORE charged_rounds=%s multi_mean_s=%s p90_done_s=%s rig_s=%s failed_creates=%d "
            "completed=%d/%d correct=%d/%d rounds=%d bad_parms=%d multi_set_pairs=%d%s"
            % (value, med, p90, rig_s, failed, done, len(rows), correct, len(rows), rounds, bad_parms, pairs,
               (" GATED=" + ",".join(trips)) if trips else ""))


def _strip_descriptions(o):
    if isinstance(o, dict):
        return {k: _strip_descriptions(v) for k, v in o.items() if k != "description"}
    if isinstance(o, list):
        return [_strip_descriptions(v) for v in o]
    return o


def schema_drift(schemas):
    """The seat tools' schemas against the base's (seat_schemas.json), descriptions
    aside. One change is allowed: houdini_set_parm may add an optional `parms`
    object and drop parm/value from `required`. Anything else - a nested create,
    an undeclared extra key, a loosened type - is a change the grading was not
    built to read, so the measurement fails."""
    base = json.load(open(os.path.join(HERE, "seat_schemas.json"), encoding="utf-8"))["schemas"]
    out = []
    for name, want in base.items():
        got = schemas.get(name)
        if got is None:
            continue  # reported as missing already
        w, g = _strip_descriptions(want), _strip_descriptions(got)
        if name == "houdini_set_parm":
            gp = dict(g.get("properties", {}))
            extra = gp.pop("parms", None)
            if extra is not None and extra.get("type") != "object":
                out.append("houdini_set_parm `parms` must be an object")
            req = set(g.get("required", []))
            if not req <= set(w.get("required", [])) or "node" not in req:
                out.append("houdini_set_parm required %s is not a subset of the base's that keeps node"
                           % sorted(req))
            g = {**g, "properties": gp, "required": w.get("required", [])}
        if g != w:
            out.append("%s schema differs from the base beyond its descriptions" % name)
    return out


FOCUS_MODULES = ("synapse.mcp._tool_registry", "synapse.server.handlers",
                 "synapse.core.type_alias", "synapse.core.parm_repair")  # repair runs in the child


def holdout_score(rows):
    """The holdout line: no gates (the base sets them), just what the loop compares
    between the candidate and a fresh base run."""
    walls = [r["task_wall_s"] for r in rows]
    mean = round(sum(walls) / len(walls), 3) if walls else FAILED_SCORE
    charged = charged_rounds(rows) if rows else FAILED_SCORE
    return ("HOLDOUT_SCORE charged_rounds=%s mean_s=%s correct=%d/%d failed_creates=%d completed=%d/%d"
            % (charged, mean, sum(1 for r in rows if r.get("correct")), len(rows),
               sum(r["failed_creates"] for r in rows), sum(1 for r in rows if r["completed"]), len(rows)))


def tool_sha(tool):
    return hashlib.sha256(json.dumps(tool, sort_keys=True, default=repr).encode("utf-8")).hexdigest()


CHILD_PREFIX = "probe_child_"  # loop.py's fence looks for one left behind


def child_env(base, home):
    """The tree child's environment: the parent's, with every per-user place that
    could carry state between runs pointed into `home`, and no user site-packages."""
    env = dict(base)
    tmp = os.path.join(home, "tmp")
    places = {"HOME": home, "USERPROFILE": home, "TEMP": tmp, "TMP": tmp, "TMPDIR": tmp,
              "APPDATA": os.path.join(home, "AppData", "Roaming"),
              "LOCALAPPDATA": os.path.join(home, "AppData", "Local")}
    for k, v in places.items():
        os.makedirs(v, exist_ok=True)
        env[k] = v
    for k in ("HOMEDRIVE", "HOMEPATH", "PYTHONUSERBASE"):
        env.pop(k, None)
    env["PYTHONNOUSERSITE"] = "1"
    return env


class TreeClient:
    """The tree's tool table, read in a CHILD process.

    The mission lets the worker edit _tool_registry.py and handlers.py. Importing
    either into the scorer would run candidate code beside the clock and the
    grading, so this process never does: a child imports the tree, hands back the
    seat tools and their schemas, and builds each call's payload on request."""

    READ_TIMEOUT_S = 120  # one payload build
    START_TIMEOUT_S = 600  # the tree's cold import, on a machine other sessions share

    def __init__(self, repo, stderr_path=None, timeout_s=None):
        self.timeout_s = self.READ_TIMEOUT_S if timeout_s is None else timeout_s
        # The child's stderr goes to a file (never into this process's output, where
        # candidate text could reach the score regex), so a failed import is readable.
        self._err = open(stderr_path, "w", encoding="utf-8") if stderr_path else subprocess.DEVNULL
        # A fresh home, temp and app-data of its own, removed on close: candidate code
        # in the child finds nothing a previous run left there and leaves nothing for
        # the next. The name is random and the same shape in a scored and a holdout run.
        self.home = tempfile.mkdtemp(prefix=CHILD_PREFIX)
        self.proc = subprocess.Popen([sys.executable, "-B", os.path.abspath(__file__), "-", "serve",
                                      "--repo", repo, "--serve-tree"],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._err,
                                     text=True, encoding="utf-8", env=child_env(os.environ, self.home))
        self._closed = False
        # Every way out of the probe removes the child's home (selfcheck and a guard
        # failure return early): one left behind fails the loop's fence.
        atexit.register(self.close)
        self._lines = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()
        try:
            hello = self._read(self.START_TIMEOUT_S)
        except BaseException:
            self.close()
            raise
        self.tools, self.schemas, self.missing = hello["tools"], hello["schemas"], hello["missing"]

    def _pump(self):
        for line in self.proc.stdout:
            self._lines.put(line)
        self._lines.put("")

    def _read(self, timeout_s=None):
        """One reply line, or RuntimeError after the timeout: a hung builder fails the
        call (and every later one, the child is killed) instead of the whole run."""
        wait = self.timeout_s if timeout_s is None else timeout_s
        try:
            line = self._lines.get(timeout=wait)
        except queue.Empty:
            self.proc.kill()
            raise RuntimeError("the tree child gave no reply in %ss; killed" % wait) from None
        if not line:
            raise RuntimeError("the tree child exited (the tree did not import)")
        return json.loads(line)

    def build(self, name, args):
        if self.proc.poll() is not None:
            raise RuntimeError("the tree child is gone")
        self.proc.stdin.write(json.dumps({"name": name, "input": args}) + "\n")
        self.proc.stdin.flush()
        r = self._read()
        if not r["ok"]:
            raise RuntimeError("payload builder raised %s" % r["error"])
        return r["payload"]

    def repair(self, req):
        """The tree's own repair of a type or parm name, run in the child:
        {"kind": "type", "name", "context"} -> {"resolved", "note", "hint"};
        {"kind": "parm", "name", "type", "value", "check"} -> {"resolved", "repaired"};
        {"kind": "similar", "name", "type"} -> {"similar": [names, best first]}.
        Anything the child cannot answer reads as no repair."""
        if self.proc.poll() is not None:
            raise RuntimeError("the tree child is gone")
        self.proc.stdin.write(json.dumps({"op": "repair", **req}, default=repr) + "\n")
        self.proc.stdin.flush()
        r = self._read()
        return (r.get("repair") or {}) if r.get("ok") else {}

    def close(self):
        if getattr(self, "_closed", True):
            return
        self._closed = True
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()
        if self._err is not subprocess.DEVNULL:
            self._err.close()
        shutil.rmtree(self.home, ignore_errors=True)


def tree_repair(req):
    """CHILD side: the tree's repair layers, as its live handlers use them. A
    tree without a layer repairs nothing there (the base has no parm_repair)."""
    if req["kind"] == "type":
        context, name = req["context"], req["name"]
        try:
            from synapse.core import type_alias as ta
        except ImportError:
            return {}

        def exists(c):
            return type_exists(context, c)
        r = (ta.resolve(name, exists, context) if "category" in ta.resolve.__code__.co_varnames
             else ta.resolve(name, exists))
        if r:
            note = ta.resolution_note(name, r) if hasattr(ta, "resolution_note") else None
            return {"resolved": r, "note": note}
        hint = getattr(ta, "no_such_type_hint", None)
        return {"hint": hint(name, context) if hint else None}
    names = LOP_PARMS.get(req["type"], set())
    try:
        from synapse.core.aliases import USD_PARM_ALIASES
    except ImportError:
        USD_PARM_ALIASES = {}
    if req["kind"] == "similar":  # the not-found hint, ranked as the tree's handler ranks it
        try:
            from synapse.core import parm_repair
        except ImportError:
            return {}
        if not hasattr(parm_repair, "similar"):
            return {}
        return {"similar": parm_repair.similar(req["name"], sorted(names), dict(USD_PARM_ALIASES), 8)}
    enc = USD_PARM_ALIASES.get(str(req["name"]).lower())
    if enc and enc in names:  # _handle_set_parm's alias fallback: silent, as live
        return {"resolved": enc, "repaired": False}
    try:
        from synapse.core import parm_repair
    except ImportError:
        return {}
    menus = CTX["lop_menus"].get(req["type"], {})
    r = parm_repair.resolve(req["name"], lambda c: c in names, dict(USD_PARM_ALIASES),
                            lambda c: menus.get(c), req.get("value"), bool(req.get("check")))
    return {"resolved": r, "repaired": True} if r else {}


def serve_tree(allow):
    """The child side of TreeClient: import the tree, then build payloads line by line."""
    from synapse.mcp._tool_registry import TOOL_DEFS
    from synapse.panel.tool_bridge import get_anthropic_tools_for_worker
    defs = {e[0]: e for e in TOOL_DEFS}
    out = sys.stdout
    out.write(json.dumps({"tools": get_anthropic_tools_for_worker(),
                          "schemas": {n: defs[n][4] for n in allow if n in defs},
                          "missing": [n for n in allow if n not in defs]}, default=repr) + "\n")
    out.flush()
    for line in sys.stdin:
        req = json.loads(line)
        if req.get("op") == "repair":
            try:
                out.write(json.dumps({"ok": True, "repair": tree_repair(req)}, default=repr) + "\n")
            except Exception as e:
                out.write(json.dumps({"ok": False, "error": type(e).__name__}) + "\n")
            out.flush()
            continue
        try:
            payload = defs[req["name"]][2](dict(req["input"]))
            out.write(json.dumps({"ok": True, "payload": payload}, default=repr) + "\n")
        except Exception as e:
            out.write(json.dumps({"ok": False, "error": type(e).__name__}) + "\n")
        out.flush()


def tree_spec(allow, tools, schemas, build, system=None, missing=()):
    """grade_loop.Tree from the tree's tools, schemas and payload builder, and the
    startup guards' verdict. Returns (tree, problems); any problem scores
    FAILED_SCORE: the candidate changed something the grading cannot read the
    same way as on the base, or something the seat sees beyond set_parm."""
    import jsonschema
    from synapse.core import aliases
    problems = []
    names = {t["name"] for t in tools}
    if names != set(allow):
        problems.append("the worker is offered %s, the seat allows %s"
                        % (sorted(names), sorted(allow)))
    if missing:
        problems.append("not in TOOL_DEFS: %s" % list(missing))
    problems += schema_drift(schemas)
    base = json.load(open(os.path.join(HERE, "seat_schemas.json"), encoding="utf-8"))
    for t in tools:
        want = base["tools_sha256"].get(t["name"])
        if want and tool_sha(t) != want:
            problems.append("%s changed (description or schema): only houdini_set_parm may change" % t["name"])
    if system is not None and hashlib.sha256(system.encode("utf-8")).hexdigest() != base["system_prompt_sha256"]:
        problems.append("the system prompt changed")
    builders = {n: (lambda args, n=n: build(n, args)) for n in schemas}
    parms_doc = json.load(open(os.path.join(HERE, "lop_parms_h22.0.400.json"), encoding="utf-8"))
    tree = grade_loop.Tree(allow, schemas, builders,
                           {k: set(v) for k, v in parms_doc["types"].items()},
                           usd_aliases=dict(aliases.USD_PARM_ALIASES),
                           resolve_param=aliases.resolve_param,
                           validate=lambda inst, sch: jsonschema.validate(inst, sch))
    # The shapes the seat writes today must still validate, build and read the same way.
    legacy = [("houdini_set_parm", {"node": "/stage/camera1", "parm": "focalLength", "value": 50},
               ("set", [("/stage/camera1", "focalLength", 50)])),
              ("houdini_create_node", {"parent": "/stage", "type": "camera"},
               ("create", {"type": "camera", "parent": "/stage"})),
              ("houdini_connect_nodes", {"source": "/stage/sphere1", "target": "/stage/merge1"},
               ("connect", {"source": "/stage/sphere1", "target": "/stage/merge1"}))]
    for name, args, want in legacy:
        if name not in schemas:
            continue
        try:
            tree.validate(args, schemas[name])
            got = grade_loop.interpret(name, builders[name](dict(args)), tree)
        except Exception as e:
            problems.append("the existing %s form no longer works: %s" % (name, str(e).splitlines()[0][:160]))
            continue
        if got != want:
            problems.append("the existing %s form now reads as %r" % (name, got))
    # A multi-parm form is optional; if the schema advertises it, the builder must carry it.
    sp = schemas.get("houdini_set_parm", {}).get("properties", {})
    if "parms" in sp:
        args = {"node": "/stage/camera1", "parms": {"focalLength": 50, "fStop": 4}}
        try:
            tree.validate(args, schemas["houdini_set_parm"])
            got = grade_loop.interpret("houdini_set_parm", builders["houdini_set_parm"](dict(args)), tree)
        except Exception as e:
            got = ("error", str(e).splitlines()[0][:160])
        if got != ("set", [("/stage/camera1", "focalLength", 50), ("/stage/camera1", "fStop", 4)]):
            problems.append("set_parm advertises `parms` but a parms call reads as %r" % (got,))
    return tree, problems


def focus_leak():
    """The focus modules, if anything pulled them into this process."""
    return [m for m in FOCUS_MODULES if m in sys.modules]


def build_parser():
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
    ap.add_argument("--min-correct", type=int)
    ap.add_argument("--max-p90", type=float)
    ap.add_argument("--max-bad-parms", type=int)
    ap.add_argument("--max-rig-s", type=float)
    ap.add_argument("--serve-tree", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--holdout-score", action="store_true",
                    help="print HOLDOUT_SCORE for the tasks given with --tasks (no gates)")
    ap.add_argument("--tasks", action="append",
                    help="a task file (repeatable); default: seat_tasks.json, the evolve set")
    ap.add_argument("--selfcheck", action="store_true",
                    help="run the startup guards against --repo and exit; no server, no model")
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if a.score and any(getattr(a, g) is None for g in GATES):
        ap.error("--score needs every gate (%s): an ungated score could keep a wrong tree"
                 % ", ".join("--" + g.replace("_", "-") for g in GATES))
    if a.holdout_score and (a.score or not a.tasks):
        ap.error("--holdout-score takes --tasks and not --score")
    if (a.score or a.holdout_score) and not a.selfcheck:  # every measurement gets its own folder
        a.out_dir = os.path.join(a.out_dir, "%s-%s-%d" % ("holdout" if a.holdout_score else "score",
                                                         time.strftime("%Y%m%dT%H%M%S"), os.getpid()))
    if not a.selfcheck:
        os.makedirs(a.out_dir, exist_ok=True)
    os.environ["SYNAPSE_WORKER_TOOL_ALLOWLIST"] = SEAT_ALLOW
    py = os.path.join(a.repo, "python")
    sys.path.insert(0, py)
    import synapse
    if not os.path.abspath(synapse.__file__).startswith(os.path.abspath(py)):
        raise SystemExit("synapse imported from %s, not %s" % (synapse.__file__, a.repo))
    if a.serve_tree:
        serve_tree(SEAT["seat_allow"])
        return 0
    tasks = load_tasks(a.tasks) if a.tasks else [(i, TASKS[i], CHECKS[i]) for i in sorted(TASKS)]
    from synapse.panel.system_prompt import build_system_prompt
    system = build_system_prompt({})
    client = TreeClient(a.repo, None if a.selfcheck else os.path.join(a.out_dir, "tree_child.err"))
    tools = client.tools
    tree, guard = tree_spec(SEAT["seat_allow"], tools, client.schemas, client.build, system, client.missing)
    guard = guard + ["%s was imported into the scorer" % m for m in focus_leak()]
    if a.selfcheck:
        print(json.dumps({"selfcheck": "ok" if not guard else "failed", "problems": guard,
                          "tools": sorted(t["name"] for t in tools)}), flush=True)
        return 0 if not guard else 1
    if guard:
        print(json.dumps({"guard_failed": guard}), flush=True)
        if a.score or a.holdout_score:  # a candidate the grading cannot read the same way is never measured
            print(score([], **{g: getattr(a, g) for g in GATES}, guard_failure=guard) if a.score
                  else holdout_score([]), flush=True)
            return 0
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
            for i, task, check in tasks:
                if a.only and i not in a.only:
                    continue
                head = {"label": a.label, "rep": rep, "task": i, "cls": task[0]}

                def log_round(r, head=head):
                    with open(rounds_path, "a", encoding="utf-8") as f:
                        f.write(json.dumps({**head, **r}) + "\n")
                row = {**head, **run_task(prov, system, tools, task, a.alias, a.repo, end_check, log_round,
                                          check=check, tree=tree, repair=client.repair)}
                rows.append(row)
                with open(tasks_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(row) + "\n")
                print(json.dumps(row), flush=True)
    finally:
        stop.set()
        client.close()
    guard = guard + ["%s was imported into the scorer" % m for m in focus_leak() if m not in " ".join(guard)]
    if a.score:
        print(score(rows, **{g: getattr(a, g) for g in GATES}, guard_failure=guard), flush=True)
    if a.holdout_score:
        print(holdout_score([] if guard else rows), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
