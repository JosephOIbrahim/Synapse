"""Grade a probe_loop task from its record, on the side.

The model is fed exactly what probe2 fed it (probe_loop.Canned); nothing here
changes a reply. Grading reads the record afterwards: every call the model
wrote, what the canned scene answered, and the tree's own tool table.

    grade(check, calls, scene_before, scene_after, tree) -> dict

A task is `correct` when every call passed the per-call checks AND the task's
`check` (seat_tasks.json) is satisfied. Per call:

- the tool is in the seat allowlist;
- its input validates against the TREE's own JSON schema;
- the tree's payload builder accepts it;
- the probe's frozen reading of the payload (`interpret`) finds what the call
  asks for: a create needs a type, a set needs a node and at least one parm,
  a connect needs a source and a target;
- a set names a node that exists (scene or created this task).

Parm-name validity against the H22.0.400 catalogue is counted (`bad_parms`),
not made part of `correct`: the base model's own rate decides the gate.

What landed (2026-12-08). The canned replies now refuse what live Houdini
refuses, and each record carries a `side` the model never sees: the
(node, parm, value) writes that landed under their resolved parm names, the
parm names the node lacks, and the paths that did not resolve. With a side,
only landed writes and wires count toward the task check, and `bad_parms`
counts the names the reply refused (so a tree that repairs a name lowers it).
Records without a side (older runs, unit tests) are read the old way.

Task checks read the scene the way it was built: only nodes created under
/stage count as creates, and a `light` whose lighttype landed as
UsdLuxDistantLight (or index 1) counts as a distantlight.

Accepted set_parm payload shapes, and the only ones (the mission names them):
    {"node": n, "parm": p, "value": v}           the existing form
    {"node": n, "parms": {p1: v1, p2: v2, ...}}  one call, several parms
"""
from __future__ import annotations

import math

READ_TOOLS = {"synapse_inspect_scene", "synapse_inspect_node", "houdini_network_explain",
              "synapse_recall", "houdini_get_parm"}
MUTATING = {"houdini_create_node", "houdini_set_parm", "houdini_connect_nodes"}
LIGHT_STEMS = {"light", "domelight", "distantlight", "portallight", "geometrylight",
               "karmaskydomelight", "rectlight", "spotlight", "arealight"}


class Tree:
    """What grading needs from the tree under test, gathered once."""

    def __init__(self, allow, schemas, builders, parms, usd_aliases=None, resolve_param=None,
                 validate=None):
        self.allow = set(allow)
        self.schemas = schemas          # tool name -> input JSON schema
        self.builders = builders        # tool name -> payload builder(args) -> payload
        self.parms = parms              # node type -> set of parm names (catalogue)
        self.usd_aliases = usd_aliases or {}
        self.resolve_param = resolve_param or (lambda p, k, required=False: p.get(k))
        self.validate = validate        # validate(instance, schema) -> raises on invalid


def stem(type_name):
    return str(type_name).split("::")[0].lower()


def _num_eq(a, b):
    try:
        return math.isclose(float(a), float(b), rel_tol=1e-6, abs_tol=1e-6)
    except (TypeError, ValueError):
        return False


def interpret(name, payload, tree):
    """The probe's frozen reading of a built payload. Returns (kind, detail) or
    (None, reason) when the payload does not carry what the call needs."""
    rp = tree.resolve_param
    if name == "houdini_create_node":
        t = payload.get("type")
        if not isinstance(t, str) or not t:
            return None, "create without a type in the payload"
        return "create", {"type": t, "parent": payload.get("parent")}
    if name == "houdini_set_parm":
        node = rp(payload, "node", required=False)
        if not isinstance(node, str) or not node:
            return None, "set without a node in the payload"
        sets = []
        if isinstance(payload.get("parms"), dict) and payload["parms"]:
            sets += [(node, str(p), v) for p, v in payload["parms"].items()]
        parm = rp(payload, "parm", required=False)
        if parm is not None:
            if "value" not in payload and rp(payload, "value", required=False) is None:
                return None, "set of %s without a value" % parm
            sets.append((node, str(parm), rp(payload, "value", required=False)))
        if not sets:
            return None, "set without a parm in the payload"
        return "set", sets
    if name == "houdini_connect_nodes":
        s, t = payload.get("source"), payload.get("target")
        if not s or not t:
            return None, "connect without source and target"
        return "connect", {"source": s, "target": t}
    if name in READ_TOOLS:
        return "read", None
    return "other", None


def parm_known(tree, node_type, parm):
    names = tree.parms.get(node_type) or tree.parms.get(stem(node_type))
    if names is None:
        return None  # no catalogue entry: not counted either way
    return parm in names or tree.usd_aliases.get(parm.lower()) in names


def grade(check, calls, scene_before, scene_after, tree):
    """check: the task's check block. calls: [{"name", "input", "result"}] in order.
    scene_before/after: [{"path", "type"}] the canned scene held."""
    problems, bad_parms, pairs = [], 0, set()
    types = {n["path"]: n["type"] for n in scene_after}
    created = [n for n in scene_after if n not in scene_before]
    sets, connects, kinds = [], [], []
    for c in calls:
        name, args = c["name"], c.get("input") or {}
        if name not in tree.allow:
            problems.append("%s is not in the seat allowlist" % name)
            continue
        schema = tree.schemas.get(name)
        if schema is None:
            problems.append("%s has no schema in the tree" % name)
            continue
        if tree.validate is not None:
            try:
                tree.validate(args, schema)
            except Exception as e:  # jsonschema.ValidationError and friends
                problems.append("%s input does not match the tree's schema: %s"
                                % (name, str(e).splitlines()[0][:160]))
                continue
        try:
            payload = tree.builders[name](dict(args))
        except Exception as e:
            problems.append("%s payload builder raised %s" % (name, type(e).__name__))
            continue
        made = (c.get("result") or {}).get("created") or []
        if name == "houdini_create_node" and len(made) > 1:
            problems.append("one create call made %d nodes" % len(made))
            continue
        if name != "houdini_create_node" and made:
            problems.append("%s created nodes" % name)
            continue
        kind, detail = interpret(name, payload, tree)
        if kind is None:
            problems.append("%s: %s" % (name, detail))
            continue
        kinds.append(kind)
        side = c.get("side")
        if kind == "set" and side is not None:  # what landed, under its resolved names
            for node in side.get("missing", []):
                problems.append("set on %s, which is not in the scene" % node)
            bad_parms += len(side.get("unknown_parms", []))
            for node, parm, value in side.get("written", []):
                pairs.add((node, parm))
                sets.append((node, parm, value))
        elif kind == "connect" and side is not None:
            if side.get("wired"):
                connects.append((detail["source"], detail["target"]))
        elif kind == "set":
            for node, parm, value in detail:
                if node not in types:
                    problems.append("set on %s, which is not in the scene" % node)
                    continue
                known = parm_known(tree, types[node], parm)
                if known is False:
                    bad_parms += 1
                pairs.add((node, parm))
                sets.append((node, parm, value))
        elif kind == "connect":
            connects.append((detail["source"], detail["target"]))
    problems += _check(check or {}, created, types, sets, connects, kinds)
    return {"correct": not problems, "problems": problems[:6], "bad_parms": bad_parms,
            "set_pairs": len(pairs)}


DISTANT = ("UsdLuxDistantLight", 1)  # light::2.0's lighttype token and its index


def _check(check, created, types, sets, connects, kinds):
    out = []
    created = [n for n in created if n["path"].startswith("/stage/")]  # the stage is what the tasks ask for
    eff = {p: stem(t) for p, t in types.items()}
    for node, parm, value in sets:  # a light set to distant is a distant light
        if (parm == "lighttype" and eff.get(node) == "light" and not isinstance(value, bool)
                and value in DISTANT):
            eff[node] = "distantlight"
    types = {p: s for p, s in eff.items()}
    stems = [eff[n["path"]] for n in created]
    for group in check.get("creates", []):
        if not any(s in [g.lower() for g in group] for s in stems):
            out.append("no %s was created" % "/".join(group))
    if check.get("lights"):
        lights = [n["path"] for n in created if eff[n["path"]] in LIGHT_STEMS]
        if len(lights) < check["lights"]:
            out.append("%d lights created, %d wanted" % (len(lights), check["lights"]))
        elif check.get("set_each"):
            touched = {node for node, _, _ in sets}
            bare = [p for p in lights if p not in touched]
            if bare:
                out.append("no parm set on %s" % ", ".join(bare))
    for src, tgt in check.get("connects", []):
        if not any(stem(types.get(s, "")) in src and stem(types.get(t, "")) in tgt
                   for s, t in connects):
            out.append("no connection from %s into %s" % ("/".join(src), "/".join(tgt)))
    for want in check.get("sets", []):
        if not any(node == want["node"] and parm in want["parm"] and _value_ok(parm, value, want)
                   for node, parm, value in sets):
            out.append("%s %s was not set to %s" % (want["node"], "/".join(want["parm"]), want["value"]))
    if check.get("read_only"):
        if any(k in ("create", "set", "connect") for k in kinds):
            out.append("a read-only question changed the scene")
        if "read" not in kinds:
            out.append("answered without reading the scene")
    return out


def _value_ok(parm, value, want):
    target, index = want["value"], want.get("index", {}).get(parm)
    if index is not None:
        return isinstance(value, (list, tuple)) and len(value) > index and _num_eq(value[index], target)
    return _num_eq(value, target)
