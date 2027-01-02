"""SYNAPSE's history, for the USD file. This whole text runs inside a Python Script LOP, also where SYNAPSE
isn't installed, so it needs nothing but Houdini and USD.

It reads SYNAPSE's records on the nodes above it, and notes on each USD attribute that still holds what
SYNAPSE set: the day, the kind of model, the number before and the number now. Nothing else goes in the file.
Anybody can type such a record, so it is a note, not proof. Bypass or delete this node and the file has none.
Houdini rewrites a backtick, a dollar sign or a backslash in this text before it runs, so there is none in it.
"""
import json
import logging
import math
import re

SPACE = "synapse"
BY = {"local": "local model", "cloud": "cloud model"}


def records(node):
    """The records on a node, newest first. Whatever isn't one is passed over."""
    try:
        held = json.loads(node.userData("synapse_touched") or "{}")
        return [c for c in reversed(held["changes"]) if re.fullmatch("[0-9a-f]{32}", c["id"]) and isinstance(c["set"], dict)
                and isinstance(c["when"], str) and isinstance(c["by"], str)]
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return []


def number(value):
    return isinstance(value, (bool, int, float)) and abs(value) < 2 ** 63 and math.isfinite(value)


def scales(stage, prim, name):
    """What a setting may be multiplied by on its way to USD: a camera node holds its lens in millimetres, USD in tenths of a scene unit."""
    if prim.GetTypeName() != "Camera" or not (name == "focalLength" or "Aperture" in name):
        return (1,)
    metres = stage.GetMetadata("metersPerUnit") or 0.01
    return (1, 0.01 / metres, 0.01)                     # the last: a stage that doesn't say its units


def used(node):
    """The nodes above that have a say in what comes out: no bypassed one, and only the input a Switch picks."""
    out, seen, waiting = [], set(), [node]
    while waiting:
        node = waiting.pop()
        if node is None or node.path() in seen:
            continue
        seen.add(node.path())
        inputs = list(node.inputs())
        if node.isBypassed():
            waiting += inputs[:1]
            continue
        out.append(node)
        if node.type().name().split("::")[0] == "switch" and node.evalParm("chooseinputbyname") == 0:
            pick = node.evalParm("input")
            inputs = inputs[pick:pick + 1] if pick >= 0 else []
        waiting += inputs
        ends = [n for n in node.children() if n.type().name() == "output"]
        waiting += ends or ([node.displayNode()] if hasattr(node, "displayNode") else [])
    return out[1:]


def notes(nodes, scene, stage):
    """A list of (attribute, change id, what to note). scene: records of another scene are left out."""
    held = [(node, records(node)) for node in nodes]
    ids = [change["id"] for _, changes in held for change in changes]
    found = []
    for node, changes in held:
        try:
            path = node.parm("primpath").evalAsString() if changes else ""
        except Exception:  # noqa: BLE001 -- no such setting, or its expression fails: an export must not stop for a note
            logging.getLogger("synapse_history").debug("%s names no prim", node, exc_info=True)
            continue
        prim = stage.GetPrimAtPath(path) if re.fullmatch("(/[A-Za-z0-9_]+)+", path) else None
        if not prim or prim.IsInstanceProxy():
            continue
        public = {re.sub("[^A-Za-z0-9_]", "", name): name for name in prim.GetPrimDefinition().GetPropertyNames()}
        seen = set()
        for change in changes:
            for setting, values in change["set"].items():
                if setting in seen:                             # a later record decides
                    continue
                seen.add(setting)
                spelled = re.fullmatch("xn__([A-Za-z0-9_]+)_[a-z0-9]{2,8}", setting)
                name = public.get(spelled.group(1) if spelled else setting)
                attribute = prim.GetAttribute(name) if name else None
                if not (change.get("scene") == scene and ids.count(change["id"]) == 1 and attribute
                        and isinstance(values, list) and len(values) == 2 and number(values[1])
                        and not attribute.GetNumTimeSamples() and not attribute.HasAuthoredConnections()):
                    continue
                now = attribute.Get()                           # USD keeps fewer digits than the setting
                size = next((s for s in scales(stage, prim, name) if number(now) and math.isclose(now, values[1] * s, rel_tol=1e-6)), None)
                if size is None:
                    continue
                note = {"to": values[1] if size == 1 else round(values[1] * size, 6)}
                if number(values[0]):
                    note["from"] = values[0] if size == 1 else round(values[0] * size, 6)
                if re.fullmatch("[0-9]{4}-[0-9]{2}-[0-9]{2}", change["when"][:10]):
                    note["date_utc"] = change["when"][:10]
                if change["by"] in BY:
                    note["by"] = BY[change["by"]]
                found.append((attribute, change["id"], note))
    return found


def write(nodes, scene, stage):
    for attribute, change, note in notes(nodes, scene, stage):
        attribute.SetCustomDataByKey("%s:%s" % (SPACE, change), note)


def scene_of(root):
    try:
        return json.loads(root.userData("synapse_scene") or "{}").get("id")
    except (ValueError, AttributeError):
        return None


try:
    here = hou.pwd()  # noqa: F821 -- there inside the node, and not where this is imported
except NameError:
    here = None
if here is not None:
    above = here.input(0)
    if above is not None:
        picks = [str(path) for path in above.lastModifiedPrims()]       # what a Transform after this node would move
        write(used(here), scene_of(hou.node("/")), here.editableStage())  # noqa: F821
        here.setLastModifiedPrims(picks)
