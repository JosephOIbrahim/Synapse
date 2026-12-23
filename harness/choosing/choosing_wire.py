"""Builds the request the panel would send, and answers its read-only tools.

The prompt, the 16-tool roster and the message shaping come from the panel's
own code: ClaudeWorker's methods are taken from its source (importing the
module needs Qt), and the body from CustomProvider. No tool runs here. A
read-only call is answered from scenes.json; knowledge lookups use the repo's
own index, which is files on disk.
"""
from __future__ import annotations

import ast
import copy
import functools
import json
import logging
import os
import types

import choosing_common as common

WINDOW = 16384
MAX_TOKENS = 4096            # registry.CUSTOM_MAX_TOKENS: what the panel asks for
#: The panel's own estimate (panel/history_view.py): characters per token.
FIXED_CHARS_PER_TOKEN, TALK_CHARS_PER_TOKEN = 3.6, 3.0
CLEARED_ENV = ("SYNAPSE_WORKER_TOOL_ALLOWLIST", "SYNAPSE_WORKER_TOOL_MODE", "SYNAPSE_WORKER_TOOL_PROFILE",
               "SYNAPSE_WORKER_TOOL_GATEWAY", "SYNAPSE_TURN_TOOLS", "SYNAPSE_SCENE_RECIPES")
BUILD_TOOL = "synapse_solaris_build_graph"
NOTE_TOOLS = ("synapse_decide",)      # writes a memory record, not the scene


def _worker_code() -> dict:
    source = common.REPO / "python/synapse/panel/claude_worker.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    names = ("_messages_for_send", "_fit_roster_to_window", "_turn_tools")
    methods = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in names]
    constants = [n for n in tree.body if isinstance(n, ast.Assign)
                 and getattr(n.targets[0], "id", "") in ("_SHORT_ROSTER_NOTE", "_NOT_LOADED_SOURCE")]
    if len(methods) != 3 or len(constants) != 2:
        raise RuntimeError("claude_worker.py changed: the request can no longer be built as the panel builds it")
    space = {"json": json, "logger": logging.getLogger("choosing"), "_window_too_small": lambda *a: None,
             "__package__": "synapse.panel", "__name__": "synapse.panel.claude_worker"}
    exec(compile(ast.Module(body=constants + methods, type_ignores=[]), str(source), "exec"), space)
    return space


class _Window:
    """Reports the seat's window, as the panel's provider does."""

    def context_window(self):
        return WINDOW

    def context_window_source(self):
        return "choosing test"


def arm_tools(tools: list, arm: str) -> list:
    """The roster for one arm. baseline is the roster as it ships."""
    tools = copy.deepcopy(tools)
    if arm == "baseline":
        return tools
    from synapse.scene_recipes import surface
    return surface.offer(tools, own_tool=arm == "shape_b")


class Builder:
    """One per process. ``conversation`` starts a case in an arm."""

    def __init__(self, base_url="http://127.0.0.1:9/v1", model="dry-run"):
        common.use_repo()
        self.cleared = {k: os.environ.pop(k) for k in CLEARED_ENV if k in os.environ}
        from synapse.panel.providers.custom_provider import CustomProvider
        from synapse.panel.tool_bridge import get_anthropic_tools_for_worker
        self.code = _worker_code()
        self.roster = get_anthropic_tools_for_worker()
        self.provider = CustomProvider(base_url=base_url, model=model, max_tokens=MAX_TOKENS)
        self.model = model
        #: empty unless the artist set a temperature or seed: the panel leaves both to the server
        self.sampling = self.provider._sampling_params()
        self.scenes = common.load_scenes()

    def conversation(self, case, arm):
        return Conversation(self, case, arm)

    def arm_facts(self, arm) -> dict:
        """Fixed text of an arm: system prompt and tools, and what the arm adds."""
        case = {"scene": "empty_stage", "wording": ""}
        here = self.conversation(case, arm)
        chars = here.fixed_chars()
        return {"tools": len(here.tools), "fixed_chars": chars,
                "added_chars": chars - self.conversation(case, "baseline").fixed_chars(),
                "tools_sha256": common.sha(json.dumps(here.tools, sort_keys=True)),
                "system_sha256": common.sha(here.system)}


class Conversation:
    def __init__(self, builder, case, arm):
        from synapse.panel import history_view
        from synapse.panel.system_prompt import build_system_prompt
        history_view.reset()          # a new chat: nothing carried from the last case
        self.builder, self.arm = builder, arm
        self.scene = builder.scenes[case["scene"]]
        self.messages = [{"role": "user", "content": case["wording"]}]
        worker = types.SimpleNamespace(_provider=_Window(), _messages=self.messages,
                                       _system=build_system_prompt(self.scene["context"]))
        fitted = builder.code["_fit_roster_to_window"](worker, builder.roster)
        fitted = builder.code["_turn_tools"](worker, builder.roster, fitted)
        worker._tools = arm_tools(fitted, arm)
        self._send = functools.partial(builder.code["_messages_for_send"], worker)
        self.system, self.tools = worker._system, worker._tools
        self.names = {t["name"] for t in self.tools}

    def body(self) -> dict:
        body = self.builder.provider._request_body(
            self.builder.model, self._send(self.system), self.tools, self.system)
        body.update(self.builder.sampling)
        return body

    def fixed_chars(self) -> int:
        body = self.body()
        return len(body["messages"][0]["content"]) + len(json.dumps(body["tools"]))

    @staticmethod
    def size(body) -> dict:
        """Characters, the panel's token estimate, and whether the prompt and a
        full-length reply fit the window together."""
        fixed = len(body["messages"][0]["content"]) + len(json.dumps(body["tools"]))
        talk = len(json.dumps(body["messages"][1:]))
        tokens = int(fixed / FIXED_CHARS_PER_TOKEN + talk / TALK_CHARS_PER_TOKEN) + 1
        return {"prompt_chars": fixed + talk, "estimated_tokens": tokens,
                "fits": tokens + body["max_tokens"] <= WINDOW}

    def kind(self, call) -> str:
        """malformed | unknown | look | scene. ``scene`` is a call that would
        change the scene if it ran."""
        from synapse.panel.worker_policy import is_read_only_tool
        name, args = call["name"], call["input"]
        if call.get("bad"):
            return "malformed"
        if name not in self.names:
            return "unknown"
        if name in NOTE_TOOLS or is_read_only_tool(name):
            return "look"
        # A preview changes nothing, unless it names a recipe: that is a choice.
        # A tool with no dry_run ignores the key and runs.
        previews = any(t["name"] == name and "dry_run" in t["input_schema"].get("properties", {})
                       for t in self.tools)
        if previews and args.get("dry_run") is True and not args.get("recipe"):
            return "look"
        return "scene"

    def answer(self, blocks, calls) -> None:
        """Add the reply and its canned tool results to the conversation."""
        self.messages.append({"role": "assistant", "content": blocks})
        results = []
        for call in calls:
            if self.kind(call) == "unknown":
                data, failed = {"error": "There is no tool called %s." % call["name"]}, True
            else:
                data, failed = look(self.scene, call["name"], call["input"])
            results.append({"type": "tool_result", "tool_use_id": call["id"],
                            "content": json.dumps(data), "is_error": failed})
        self.messages.append({"role": "user", "content": results})


# -- the canned scene ---------------------------------------------------------

_KNOWLEDGE = []


def _knowledge(args):
    from synapse.routing.knowledge import KnowledgeIndex
    from synapse.routing.knowledge_compact import compact_lookup
    if not _KNOWLEDGE:
        _KNOWLEDGE.append(KnowledgeIndex(rag_root=common.REPO / "rag"))
    return compact_lookup(_KNOWLEDGE[0], str(args.get("query") or ""), args.get("context"), args.get("parm"))


def look(scene, name, args):
    """(reply, is_error) for a call that changes nothing, in the live handlers' shape."""
    nodes = {n["path"]: n for n in scene["nodes"]}
    if name == "synapse_inspect_scene":
        return _scene_tree(scene["nodes"], args), False
    if name in ("synapse_inspect_node", "houdini_get_parm"):
        path = str(args.get("node") or "")
        if path not in nodes:
            return {"error": "Couldn't find a node at %s, double-check the path exists" % path}, True
        if name == "synapse_inspect_node":
            return _node_detail(nodes, path), False
        parms, parm = nodes[path].get("parms") or {}, str(args.get("parm") or "")
        if parm not in parms:
            return {"error": "%s has no changed parameter called %s" % (path, parm)}, True
        return {"node": path, "parm": parm, "value": parms[parm]["value"], "is_tuple": False}, False
    query = str(args.get("query") or "")
    if name == "synapse_knowledge_lookup":
        try:
            return _knowledge(args), False
        except Exception as exc:  # noqa: BLE001 -- a lookup that breaks is a lookup with no answer
            logging.getLogger("choosing").warning("knowledge lookup failed: %s", exc)
            return {"found": False, "query": query}, False
    if name in ("synapse_recall", "synapse_search"):
        words = set(query.lower().split())
        found = [{k: d[k] for k in ("summary", "content", "date")}
                 for d in scene["decisions"] if words & set(d["words"])]
        if name == "synapse_search":
            return {"query": query, "count": len(found), "results": found}, False
        rule = ("Answer the artist now with the stored reason, in its own words." if found else
                "No stored decision matches this question. Tell the artist you found no matching decision.")
        return {"query": query, "found": bool(found), "count": len(found), "matches": found,
                "answer_rule": rule}, False
    if name in NOTE_TOOLS:
        return {"recorded": True, "id": "decision-0001", "scope": args.get("scope") or "scene"}, False
    return {"status": "preview", "message": "A preview only. Nothing was built or changed."}, False


def _wanted(context_filter) -> str:
    """The category a filter asks for, as the live reader has it (server/introspection.py)."""
    common.use_repo()
    from synapse.routing.knowledge_compact import _CONTEXT_WORDS, _CTX_TO_CATEGORY
    text = "" if context_filter is None else str(context_filter).strip().casefold()
    return _CTX_TO_CATEGORY.get(_CONTEXT_WORDS.get(text, ""), text).casefold()


def _scene_tree(rows, args):
    root = str(args.get("root") or "/").rstrip("/") or "/"
    depth = args.get("max_depth")
    depth = depth if isinstance(depth, int) and not isinstance(depth, bool) else 3
    managers = [{"path": p, "type": t, "category": c} for p, t, c in (
        ("/obj", "obj", "Manager"), ("/out", "ropnet", "Manager"), ("/stage", "stage", "Manager"))]
    rows = [{"path": "/", "type": "root", "category": "Director"}] + managers + rows
    contexts, count, only = {}, [0], _wanted(args.get("context_filter"))

    def walk(row, level):
        path = row["path"]
        entry = {"path": path, "name": path.rsplit("/", 1)[-1] or "/", "type": row["type"],
                 "category": row["category"]}
        kept = not only or row["category"].casefold() == only
        if kept:
            count[0] += 1
            contexts[row["category"]] = contexts.get(row["category"], 0) + 1
        below = [r for r in rows if r["path"] != "/" and (r["path"].rsplit("/", 1)[0] or "/") == path]
        children = [c for c in (walk(r, level + 1) for r in below) if c] if level < depth else []
        if not kept:
            return {"path": path, "children": children} if children else None
        return dict(entry, children=children) if children else entry

    top = next((r for r in rows if r["path"] == root), None)
    tree = walk(top, 0) if top else None
    return {"overview": {"node_count": count[0], "contexts": contexts, "counts_complete": True},
            "network_tree": [tree] if tree else [], "issues": [], "artist_notes": [],
            "truncated": False, "complete": True}


def _node_detail(nodes, path):
    node = nodes[path]
    outputs = [{"path": n["path"], "input_index": n["inputs"].index(path), "output_index": 0}
               for n in nodes.values() if path in n.get("inputs", ())]
    return {"path": path, "name": path.rsplit("/", 1)[-1], "type": node["type"], "category": node["category"],
            "connections": {"inputs": [{"path": p, "index": i} for i, p in enumerate(node.get("inputs", ()))],
                            "outputs": outputs},
            "issues": {"warnings": [], "errors": [], "display_flag": bool(node.get("display")), "bypass": False},
            "parameters": {"Root": [dict(name=k, **v) for k, v in (node.get("parms") or {}).items()]},
            "expressions": [], "keyframed_parms": [], "spare_parms": []}
