"""Ask before a change that goes against a saved decision.

The model asks for a change. Before it runs, the edit is compared in code with what was
decided about that node (``handle_decision_check``, session/tracker.py), also after a
rename, and also when a new wire would take that node out of the chain. When it differs,
the call is held, the turn ends, and the artist is asked. Only a typed yes runs it, and
it runs exactly the held call. A decision that names no node holds a change only when it gives
another value for that very setting (prompts/decision_notes.py), and only once: ordered again,
the change goes through.

Also the other half: which edits a new decision is about. That comes from the calls that
ran, never from the model.
"""
from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

HELD = "Held one change, because it goes against a saved decision. It was not made."
NOT_RUN = "Not run: SYNAPSE is waiting for the artist's answer about the call before this one."
_FLAGS = {"bypass"}
_SHOWN = 3


def edits(tool: str, given) -> list[dict]:
    """What a call would do to nodes that exist, in the shape the check reads."""
    if not isinstance(given, dict):
        return []
    if tool == "houdini_connect_nodes":
        target, source = given.get("target"), given.get("source")
        if not all(isinstance(p, str) and p.startswith("/") for p in (target, source)):
            return []
        return [{"op": "rewire", "node": target, "input": given.get("target_input") or 0, "source": source}]
    if tool == "synapse_solaris_build_graph":
        return _replaced(given) + _set_by_graph(given)
    if tool == "houdini_set_usd_attribute":     # set on the prim; a node's parameter may hold the same
        prim, name = given.get("prim_path"), given.get("attribute_name")
        return [{"op": "set_parm", "node": "", "prim": prim, "parm": name, "value": given.get("value")}] if (
            isinstance(prim, str) and isinstance(name, str) and prim and name) else []
    node = given.get("node")
    if not isinstance(node, str) or not node.startswith("/"):
        return []
    if tool == "houdini_delete_node":
        return [{"op": "delete", "node": node}]
    if tool == "houdini_set_keyframe" and isinstance(given.get("parm"), str):
        return [{"op": "set_parm", "node": node, "parm": given["parm"], "value": given.get("value"), "key": True}]
    if tool == "houdini_render_settings" and isinstance(given.get("settings"), dict):
        return [{"op": "set_parm", "node": node, "parm": name, "value": value} for name, value in given["settings"].items()]
    if tool != "houdini_set_parm":
        return []
    flags = given.get("flags")
    if isinstance(flags, dict):
        return [{"op": "bypass", "node": node} for name in _FLAGS if flags.get(name) is True]
    parms = given.get("parms") if isinstance(given.get("parms"), dict) else {}
    if isinstance(given.get("parm"), str) and "value" in given:
        parms = {**parms, given["parm"]: given["value"]}
    # Karma works one side of the size out itself in every mode but this one (server/parm_write.py),
    # so another mode changes a decided size without naming it.
    side = {"autoheight": "resolutiony", "manual": None}.get(parms.get("res_mode"), "resolutionx") if isinstance(parms.get("res_mode"), str) else None
    if side:
        parms = {**parms, side: "worked out by Houdini"}
    more = {"write_source": True} if given.get("mode") == "write_source" else {}
    return [{"op": "set_parm", "node": node, "parm": name, "value": value, **more}
            for name, value in parms.items()]


def _set_by_graph(given: dict) -> list[dict]:
    """The values a graph writes. A node of that name and type is used again, not made twice."""
    parent = str(given.get("parent") or "/stage").rstrip("/")
    out = []
    for n in given.get("nodes") or ():
        if not isinstance(n, dict) or n.get("existing") or not isinstance(n.get("parms"), dict):
            continue
        name = str(n.get("name") or n.get("id") or "")
        if name:
            out += [{"op": "set_parm", "node": name if name.startswith("/") else "%s/%s" % (parent, name), "parm": parm, "value": value}
                    for parm, value in n["parms"].items()]
    return out


def _replaced(given: dict) -> list[dict]:
    """The wires a graph takes over (``replace``). ``feeds`` is what still reaches each
    one through the new nodes. An ``insert`` keeps the old source, so it isn't here."""
    parent = str(given.get("parent") or "/stage").rstrip("/")
    paths = {}
    there = {n.get("id") for n in given.get("nodes") or () if isinstance(n, dict) and n.get("existing")}
    for n in given.get("nodes") or ():
        if isinstance(n, dict) and n.get("id"):
            path = str(n.get("path") or n.get("name") or n["id"])
            paths[n["id"]] = path if path.startswith("/") else "%s/%s" % (parent, path)
    links = [c for c in given.get("connections") or () if isinstance(c, dict)
             and c.get("from") in paths and c.get("to") in paths]
    out = []
    for link in links:
        if link.get("replace") is not True or (link["to"] in there and "input" not in link):
            continue            # without an input, an existing node gets the wire on a free one
        feeds, todo = [], [link["from"]]
        while todo:
            here = todo.pop()
            if here not in feeds:
                feeds.append(here)
                todo.extend(c["from"] for c in links if c["to"] == here)
        out.append({"op": "rewire", "node": paths[link["to"]], "input": link.get("input") or 0,
                    "source": paths[link["from"]], "feeds": [paths[n] for n in feeds]})
    return out


def node_of(given) -> str:
    """The node a held call changes: a wire changes the node it goes into."""
    if given.get("connections"):
        return next((e["node"] for e in _replaced(given) + _set_by_graph(given)), "")
    if given.get("attribute_name"):
        return str(given.get("prim_path") or "")
    return str(given.get("node") or given.get("target") or "")


def _landing(wanted: list[dict]) -> list[dict]:
    """A write_source edit lands on another node's setting; that one may be decided."""
    if not any(e.get("write_source") for e in wanted):
        return []
    try:
        import hou
        from synapse.server.deep_hands import driven_edits
        return driven_edits(hou, wanted)
    except Exception:  # noqa: BLE001 -- the node named is still checked
        logger.warning("the setting write_source would write was not checked", exc_info=True)
        return []


def _read(payload) -> dict:
    """The bridge's check of ``payload()``, made and answered on the main thread."""
    from synapse.server.main_thread import run_on_main
    from synapse.session.tracker import get_bridge

    def look():
        check = getattr(get_bridge(), "handle_decision_check", None)
        return check(payload()) if callable(check) else {}
    return run_on_main(look, label="memory:decision_check") or {}


def _check(wanted: list[dict], line: str = "") -> list[dict]:
    return _read(lambda: {"edits": wanted + _landing(wanted), **({"line": line} if line else {})}).get("conflicts") or []


def brings_back(tool: str, given, line: str) -> bool:
    """The artist asked to go back to what was decided, and this call sets exactly the decided values, on the
    light that the line names. The number was said once, when it was decided. Only a decision that the artist typed
    counts, and only while no other one puts it in doubt (memory/decision_links.kept_by). With the trial on, the
    panel asks about it instead (decision_used)."""
    from synapse.panel import decision_action, exposure_hold
    if decision_action.NEARBY != "0" or tool != "houdini_set_parm" or not exposure_hold.goes_back(line):
        return False
    wanted = edits(tool, given)
    if not wanted or any(e.get("write_source") for e in wanted):     # that one lands on another node
        return False
    try:
        kept = _read(lambda: {"edits": wanted, "back": True}).get("kept") or []
    except Exception:  # noqa: BLE001 -- without an answer the value counts as not stated
        logger.warning("saved decisions were not read before %s", tool, exc_info=True)
        return False
    return len(kept) == len(wanted) and all(
        exposure_hold.names_this(line, node_of(given), said) for said in kept)


def note_keys(found: list[dict]) -> set:
    """What was asked about: a decision that is only words, and the setting it was held against."""
    return {(c["id"], c.get("node"), c.get("parm")) for c in found if c.get("note")}


def _asked_for(c: dict, line: str, worker) -> bool:
    """The artist asked for this Intensity. A reading that fails has read no order, and the rest stays held."""
    from synapse.panel import intensity_asked
    try:
        return intensity_asked.asked(worker, c.get("now") or c["node"], c["decision"], c.get("asked"), line, c.get("was"))
    except Exception:  # noqa: BLE001
        logger.warning("the order was not read for an Intensity", exc_info=True)
        return False


def conflicts(tool: str, given, line: str = "", asked=(), worker=None) -> list[dict]:
    """Saved decisions this call would go against. A check that fails holds nothing back.

    ``line``: the artist's order. With it, a decision that names no node counts too, by the
    value it gives. ``asked``: the ones the artist was asked about already (:func:`note_keys`). Ordered
    again after that, the change goes through. A light's Intensity is held for what was decided about
    its Exposure (``beside``), unless the line asks for it, or the talk before it, which ``worker`` holds."""
    wanted = edits(tool, given)
    if not wanted:
        return []
    try:
        found = [dict(c) for c in _check(wanted, line) if isinstance(c, dict) and c.get("decision")]
        found = [c for c in found if not (c.get("note") and note_keys([c]) & set(asked))]
        if any(c.get("beside") for c in found):
            found = [c for c in found if not c.get("beside") or not _asked_for(c, line, worker)]
    except Exception:  # noqa: BLE001 -- memory must not stop an edit the artist asked for
        logger.warning("saved decisions were not checked before %s", tool, exc_info=True)
        return []
    for c in found:                 # deleting a network takes the decided node inside it along
        c.setdefault("op", "set_parm")
        if c.get("on"):
            continue
        c["on"] = next((e["node"] for e in wanted if e["op"] == c["op"]
                        and str(c.get("node", "")).startswith(e["node"].rstrip("/") + "/")), c.get("node"))
    return found


def _line(text) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= 240 else text[:239] + "\u2026"


def _change(c: dict) -> str:
    now = c.get("now") or c.get("node")
    if c["op"] == "rewire":
        if c.get("parm", "").startswith("input ") and now == c.get("on"):
            return "This would wire %s into %s of %s. The decision was %s." % (
                c.get("asked"), c["parm"], now, _line(c.get("decided")))
        return "This would wire %s into %s in its place, so %s would no longer feed it." % (
            c.get("asked"), c.get("on"), now)
    if c["op"] == "set_parm" and now != c.get("node"):
        c = {**c, "node": now}
    if c.get("beside"):
        was = "Its Exposure was decided: %s." % _line(c["decided"]) if c.get("decided") is not None else "The decision was about its Exposure."
        return "This would set %s.%s to %s, which changes how bright that light is. %s" % (c.get("node"), c["beside"], _line(c.get("asked")), was)
    where = "%s.%s" % (c.get("node"), c["parm"]) if c.get("parm") else str(c.get("node"))
    if c["op"] != "set_parm":
        on = c.get("on", c.get("node"))
        if on == c.get("node"):
            about = ""
        elif str(c.get("node", "")).startswith(on.rstrip("/") + "/"):
            about = ", and %s is inside it" % c.get("node")
        else:
            about = ". The decision was made about %s, its name back then" % c.get("node")
        return "This would %s %s%s." % (c["op"], on, about)
    if c.get("whole"):
        return "This would set %s to %s. The decision was to leave %s as it is." % (where, _line(c.get("asked")), c.get("node"))
    if c.get("decided") is None:
        return "This would set %s to %s." % (where, _line(c.get("asked")))
    return "This would set %s to %s. The decision was %s." % (where, _line(c.get("asked")), _line(c["decided"]))


def plan(found: list[dict]) -> str:
    """What was decided and why, and what would change, in the record's own words."""
    from synapse.panel.decision_action import made_in
    parts = []
    for c in found[:_SHOWN]:
        by = " by %s" % _line(c["decided_by"]) if c.get("decided_by") else ""
        by += " for the whole project, in %s" % made_in(c) if made_in(c) else ""
        parts.append("Decided%s%s: %s" % (" on %s" % str(c["date"])[:10] if c.get("date") else "", by, _line(c["decision"])))
        parts.append("Why: %s" % _line(c["reasoning"]) if c.get("reasoning") else "No reason was saved with it.")
        parts.append(_change(c))
        for d in c.get("unsettled") or ():
            parts.append("Not settled: %s \u201c%s\u201d." % ("it may have been replaced by" if d["newer"] else "it may replace", _line(d["decision"])))
    if len(found) > _SHOWN:
        parts.append("%d more saved decisions are affected." % (len(found) - _SHOWN))
    return "\n".join(parts + ["Change it anyway?"])


# -- what a new decision is about -------------------------------------------------------

def _says(text: str, edit: dict) -> bool:
    """The decision names this edit: its value, or its node. 0, 1 and on/off are too common to count."""
    if re.search(r"(?<!\w)%s(?!\w)" % re.escape(edit["node"].rsplit("/", 1)[-1].lower()), text):
        return True
    value = edit.get("value")
    if isinstance(value, bool) or value in (0, 1, "0", "1", "", None):
        return False
    try:
        number = float(value)
    except (TypeError, ValueError):
        return isinstance(value, str) and len(value) > 2 and value.lower() in text
    return any(abs(float(n) - number) <= 1e-6 * max(1.0, abs(number)) for n in re.findall(r"-?\d+(?:\.\d+)?", text))


def targets(decision, done: list[dict]) -> list[dict]:
    """The edits a decision is about, newest value of each parameter. Only ones its words name."""
    text = str(decision or "").lower()
    newest = {(e["node"], e.get("parm")): e for e in done if e.get("op") == "set_parm"}
    wires = {(e["node"], e["input"]): e for e in done if e.get("op") == "rewire"
             and str(e["input"]).isdigit()}
    return [{k: e[k] for k in ("node", "parm", "value")} for e in newest.values() if _says(text, e)] + [
        {"node": e["node"], "parm": "input %s" % e["input"], "value": e["source"]}
        for e in wires.values() if _says_wire(text, e)]


_WIRE_WORDS = re.compile(r"\b(?:wire[ds]?|wiring|input|connect(?:s|ed)?|feeds?|into|after|before|order|goes)\b")


def _says_wire(text: str, edit: dict) -> bool:
    """The decision names both ends of the wire and says something about order or wiring."""
    return bool(_WIRE_WORDS.search(text)) and all(
        re.search(r"(?<!\w)%s(?!\w)" % re.escape(p.rsplit("/", 1)[-1].lower()), text)
        for p in (edit["node"], edit["source"]))
