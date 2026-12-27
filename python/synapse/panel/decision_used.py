"""An order that needs a saved decision: the model is told the values, and the scene is looked
at when the turn is over, or when the panel has built a camera or a render setup itself. Code
picks (prompts/decision_uses.py), so the model judges nothing.

When a value that was handed over isn't in the scene, the panel says so and asks. A yes sets
exactly that value, the way a held change runs, with no model turn.
"""
from __future__ import annotations

import logging
import re

from synapse.core import undo_record
from synapse.panel import prompt_drive
from synapse.prompts import decision_uses as U
from synapse.prompts.conversation import Question
from synapse.server import decision_guard as G

logger = logging.getLogger(__name__)


def _main(call, label: str):
    from synapse.server.main_thread import run_on_main
    return run_on_main(call, label=label)


def _id(node):
    """The node itself, whatever it is renamed to."""
    ident = getattr(node, "sessionId", None)
    return ident() if ident else node.path()


def _at(path: str):
    node = prompt_drive._hou().node(path)
    return _id(node) if node is not None else None


class _Parms:
    """A node's parameter names, read once and only when asked for."""

    def __init__(self, node):
        self.node, self.names = node, None

    def __iter__(self):
        if self.names is None:
            self.names = tuple(p.name() for p in self.node.parms())
        return iter(self.names)


def _nodes() -> list:
    from synapse.panel.prompt_world import _nodes as listed
    hou = prompt_drive._hou()
    return list(listed(hou)[0]) if hou is not None else []


def _facts(kept: list):
    """The scene's node facts, read only when the words have passed (a generator)."""
    for node in _nodes():
        kept.append(U.Node(node.path(), G._types(node), _Parms(node), node))
        yield kept[-1]


#: "The key is no longer 4.25": a decision that may be over, whether or not this line is saved.
_IN_DOUBT = re.compile(r"\b(?:no longer|any ?more|scrap\w*|redo(?:ing)?|forget|ignore|retract|dead|obsolete|outdated|changed?|pulled|killed|prefers?|new \w+ (?:value|level|number|exposure)|(?:is|are) now|not (?:the )?(?:approved|agreed|right))\b|\bnow \d|\bout\b", re.I)


def heard(panel, line: str, unclear: bool = False) -> None:
    """Remembers which decisions stood when the artist said that something changed, or something that
    may be a decision and wasn't saved."""
    if not (unclear or _IN_DOUBT.search(line or "")) or U.might(line) and U.Line(U._tokens(line)).points:
        return
    ids = {d["id"] for d in _standing()}
    if ids:
        panel._in_doubt = [*(getattr(panel, "_in_doubt", None) or [])[-19:], (U.names_in(line), ids)]


def _in_doubt(panel, row: dict) -> bool:
    named = U.names_in(row["decision"])
    return any(row["id"] in ids and names & named for names, ids in getattr(panel, "_in_doubt", None) or ())


def hint(panel, line: str, rows: list) -> str:
    """What the model is told with this order, or "". Kept for the look after the turn."""
    if not U.might(line):
        return ""

    def look():
        facts: list = []
        uses = U.pick(line, rows, _facts(facts))
        if not uses:
            return None
        at = {f.path: _id(f.ident) for f in facts}
        return {"uses": uses, "line": line, "facts": facts, "at": at, "hip": prompt_drive._hip()}
    try:
        used = _main(look, "memory:decision_uses")
        if used and any(_in_doubt(panel, u.row) for u in used["uses"]):
            used = None
    except Exception:  # noqa: BLE001 -- the order goes on without it
        logger.warning("saved decisions were not picked for this order", exc_info=True)
        return ""
    panel._order_used = used
    return U.facts(used["uses"]) if used else ""


_BRIGHT = ("exposure", "intensity")


def handed(panel) -> list:
    """``(node, setting, value, decision id, session id)`` for each value that the hold on unstated exposure may
    let through: the order asks to go back to it on that light, and it was decided for this scene.
    One for the whole project, or one that came along from another shot, doesn't open the hold."""
    used = getattr(panel, "_order_used", None)
    if not used or used["hip"] != prompt_drive._hip() or not U.goes_back(used["line"]):
        return []
    return [(u.node, G._plain(u.parm), u.want["value"], u.row["id"], used["at"].get(u.node)) for u in used["uses"]
            if u.node and "value" in u.want and u.row.get("scope") == "scene" and not u.row.get("came")]


def with_values(panel) -> bool:
    """This order came with values, and none that the hold on unstated exposure would stop."""
    used = getattr(panel, "_order_used", None)
    if not used:
        return False
    free = {(node, parm) for node, parm, _value, _row, _node in handed(panel)}
    wanted = [(u.node, G._plain(u.parm)) for u in used["uses"] if u.want]
    return bool(wanted) and all(w in free or not w[1].endswith(_BRIGHT) for w in wanted)


def only_handed(worker, tool: str, given) -> bool:
    """This call sets handed values and nothing else, and their decisions still stand. Such a value was
    stated when it was decided, so the hold on unstated exposure lets it through, unless the order says
    to leave the exposure."""
    from synapse.memory.decision_links import stands
    from synapse.panel.decision_hold import edits
    values = getattr(worker, "_handed", None)
    if tool != "houdini_set_parm" or not values or not isinstance(given, dict) or set(given) - {"node", "parm", "value", "parms"} or _left_alone(worker) \
            or getattr(worker, "_exposure_read_only", False) is True:
        return False
    wanted, out = edits(tool, given), []
    for e in wanted:
        hit = next((v for v in values if e.get("node") == v[0] and G._plain(e.get("parm") or "") == v[1]
                    and stands({"value": v[2]}, e.get("value"))), None)
        if hit is None or e.get("write_source"):
            return False
        out.append(hit)
    if not out:
        return False
    try:
        standing, there = _main(lambda: ({d["id"] for d in _standing()}, {v[0]: _at(v[0]) for v in out}), "memory:decision_handed")
    except Exception:  # noqa: BLE001 -- then the hold decides, as for any other value
        logger.warning("the decisions were not read again before %s", tool, exc_info=True)
        return False
    if any(v[3] not in standing or v[4] is None or there[v[0]] != v[4] for v in out):   # put out, or another node has the name now
        return False
    worker._let_through = [*getattr(worker, "_let_through", ()), *(v for v in out if v[1].endswith(_BRIGHT))]
    return True


def _left_alone(worker) -> bool:
    """An earlier line of this request said to leave the exposure. The order itself didn't: every word of it
    is accounted for, and the guard reads "back to the approved exposure" as leaving it."""
    if not getattr(worker, "_exposure_kept", False):
        return False
    from synapse.panel import exposure_hold
    line = getattr(worker, "_order_typed", "") or ""
    return not (U.goes_back(line) and exposure_hold._left_alone(exposure_hold.plain_text(line)))


def points_back(line: str) -> bool:
    """It asks for what was decided and states nothing: no word that says how a thing stays."""
    return U.might(line) and not U.states(line)


# -- after the turn ---------------------------------------------------------------------------

def _undone() -> bool:
    """The request made steps, and they aren't in Houdini's list any more."""
    last, undos = undo_record.latest(), getattr(prompt_drive._hou(), "undos", None)
    return bool(last and last.steps) and last not in undo_record.requests(undos)


def _refused(worker) -> bool:
    from synapse.panel.claim_check import request_calls
    return any(c.get("is_error") and isinstance(c.get("result"), dict) and c["result"].get("outcome") in ("refused", "held", "denied")
               for c in request_calls(getattr(worker, "_messages", None)))


def _free(parm) -> bool:
    """Not locked, keyed or driven by an expression: a value set on it would stay."""
    locked, keys = getattr(parm, "isLocked", None), getattr(parm, "keyframes", None)
    return not (locked and locked()) and not (keys and keys())


def _missing(uses: list, there) -> list:
    """``{node, parm, value, now, decision}`` for each value that isn't there. ``there(use)`` gives its nodes."""
    from synapse.memory.decision_links import stands
    from synapse.panel.decision_action import made_in
    scene, out = G._Scene([]), []
    for use in uses:
        if not use.parm or not use.want:
            continue
        for node in there(use):
            for name in scene.setting(node, (G._plain(use.parm),))[:1]:
                parm = node.parm(name)
                if not _free(parm):
                    continue
                now = parm.eval()
                value = use.want.get("value", use.want.get("high", use.want.get("low")))
                if isinstance(value, str) and not isinstance(now, str):     # a menu, set by its word
                    continue
                if not stands(use.want, now):
                    out.append({"node": node.path(), "parm": name, "value": value, "now": now, "decision": use.row["decision"],
                                "file": made_in(use.row)})
    return out


def _standing() -> list:
    from synapse.panel.decision_action import _asked
    return _asked(lambda bridge: bridge.handle_decisions_standing({})).get("decisions") or []


def _still(used: dict) -> list:
    """The handed values that the decisions standing now would still give: none that was
    replaced or taken back since."""
    now = U.pick(used["line"], _standing(), used["facts"])
    return [u for u in used["uses"] if any((u.node, u.parm, u.want, u.new) == (n.node, n.parm, n.want, n.new) for n in now)]


def _offer(panel, sets: list, line: str) -> None:
    if not sets:
        return
    last = undo_record.latest()
    question = Question("decision_apply", {"sets": sets, "request": last.id if last and last.steps else ""}, line=line)
    prompt_drive.ask(panel, question, words(sets))


def ended(panel, worker) -> None:
    """The turn is over. Nothing is offered for an order that was refused, held, stopped or undone,
    or when the model asked something back: a yes would be for that."""
    tell(panel, worker)
    used, panel._order_used = getattr(panel, "_order_used", None), None
    if not used or used["hip"] != prompt_drive._hip() or getattr(worker, "_abort", False) or getattr(worker, "_held_call", None) \
            or getattr(worker, "_save_offer", "") or prompt_drive.talk(panel).waiting or _refused(worker) or prompt_drive.model_asked(panel):
        return

    def look():
        if _undone():
            return []
        hou, before = prompt_drive._hou(), set(used["at"].values())
        made = [n for n in _nodes() if _id(n) not in before]

        def there(use):
            if use.node:
                node = hou.node(use.node)
                return [node] if node is not None and _id(node) == used["at"].get(use.node) else []
            return [n for n in made if use.new and re.search(U._TYPE[use.new], G._types(n))]
        return _missing(_still(used), there)
    try:
        sets = _main(look, "memory:decision_used")
    except Exception:  # noqa: BLE001 -- only the offer is left out
        logger.warning("the handed values were not looked at", exc_info=True)
        return
    _offer(panel, sets, used["line"])


def tell(panel, worker) -> None:
    """Said also when the turn failed or was stopped: the value can be in the scene by then."""
    used = getattr(panel, "_order_used", None)
    if used and used["hip"] == prompt_drive._hip():
        _came_from(panel, used["uses"], {(v[0], v[1], v[3]) for v in getattr(worker, "_let_through", ())})


def _came_from(panel, uses: list, let_through: set) -> None:
    """The artist hears where a brightness came from that the order didn't state, and of a value
    that was decided in another folder's scene."""
    from synapse.panel.decision_action import made_in
    for u in uses:
        if (u.node, G._plain(u.parm), u.row["id"]) in let_through:
            prompt_drive.say(panel, "%s %s = %s comes from your decision \u201c%s\u201d." % (
                u.node, U.shown(u.parm), U.value(u.want), " ".join(u.row["decision"].split())[:240]))
    rows = {u.row["id"]: u.row for u in uses if u.want and made_in(u.row)}
    for row in rows.values():
        prompt_drive.say(panel, "This order was given \u201c%s\u201d, decided for the whole project in `%s`. If this scene "
                                "belongs to another project, set that one's folder with File > Set Project." % (" ".join(row["decision"].split())[:240], made_in(row)))


#: What the panel builds that a show decision can cover, and the settings its typed values fill.
_BUILDS = {"camera": "camera", "karma_settings": "render"}
_FILLS = {"focal_length": ("focallength",), "resolution": ("resolutionx", "resolutiony"), "engine": ("engine",)}


def built(panel, recipe: str, given, paths) -> None:
    """The panel made a camera or a render setup itself. What the show decided for every one is
    offered, except for a setting that the artist typed."""
    kind = _BUILDS.get(recipe)
    if not kind or prompt_drive.talk(panel).waiting:
        return
    typed = {name for slot in given for name in _FILLS.get(slot, ())}

    def look():
        hou, rows = prompt_drive._hou(), _standing()
        if not rows:
            return []
        made = [n for n in map(hou.node, paths or ()) if n is not None and re.search(U._TYPE[kind], G._types(n))]
        uses = [u for u in U.for_made(kind, rows, _facts([])) if G._plain(u.parm) not in typed] if made else []
        return _missing(uses, lambda use: made)
    try:
        sets = _main(look, "memory:decision_built")
    except Exception:  # noqa: BLE001 -- only the offer is left out
        logger.warning("what was built was not looked at", exc_info=True)
        return
    _offer(panel, sets, getattr(panel, "_last_request_text", ""))


def words(sets: list) -> str:
    said = lambda v: "%g" % v if isinstance(v, (int, float)) else str(v)  # noqa: E731
    out = []
    for decision in dict.fromkeys(s["decision"] for s in sets):
        off = ["%s %s is %s, not %s" % (s["node"], U.shown(s["parm"]), said(s["now"]), said(s["value"])) for s in sets if s["decision"] == decision]
        file = next((s["file"] for s in sets if s["decision"] == decision and s.get("file")), "")
        out.append("Your decision \u201c%s\u201d%s is not in the scene: %s." % (
            " ".join(decision.split())[:240], " for the whole project, made in `%s`," % file if file else "", " and ".join(off)))
    return "\n".join(out + ["Set it?"])


def apply(panel, values: dict) -> bool:
    """The yes: exactly the values the question showed, if nothing has moved since."""
    from synapse.panel.decision_hold import edits
    sets = values["sets"]

    def moved() -> bool:
        hou = prompt_drive._hou()
        last = undo_record.latest()
        undone = values.get("request") and last is not None and last.id == values["request"] and _undone()
        def gone(s):
            node = hou.node(s["node"])
            parm = None if node is None else node.parm(s["parm"])
            return parm is None or not _free(parm) or parm.eval() != s["now"]
        return bool(undone) or any(map(gone, sets))
    if _main(moved, "memory:decision_apply"):
        prompt_drive.say(panel, "The scene changed since that question, so nothing was set.")
        return True
    calls: dict = {}
    for s in sets:
        calls.setdefault(s["node"], {})[s["parm"]] = s["value"]
    call = getattr(panel, "_held_tool_call", None) or prompt_drive._call_tool

    def run():
        for node, parms in calls.items():
            result, error = call("houdini_set_parm", {"node": node, "parms": parms})
            if error:
                return result, error
        return result, None

    def told(result, error):
        if error:
            return "", "The change was not made. %s" % error
        panel._last_edits = [e for node, parms in calls.items() for e in edits("houdini_set_parm", {"node": node, "parms": parms})]
        return "Set %s, as decided." % " and ".join(calls), ""
    return prompt_drive._edit(panel, run, told, "Yes, set the decided value", {"changed": list(calls)})
