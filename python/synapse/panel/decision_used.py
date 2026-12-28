"""An order that the model got with the saved decisions, once its turn is over.

No value is picked for the model: it is given the decisions in the artist's own words. When it then
tries a brightness that the artist did decide, and the hold on unstated exposure stops it, the
panel shows that decision and asks. A yes sets exactly that value, the way a held change runs, with
no model turn.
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


#: "The key is no longer 4.25": a decision that may be over, whether or not this line is saved.
_IN_DOUBT = re.compile(r"\b(?:no longer|any ?more|scrap\w*|redo(?:ing)?|forget|ignore|retract|dead|obsolete|outdated|changed?|pulled|killed|prefers?|new \w+ (?:value|level|number|exposure)|(?:is|are) now|not (?:the )?(?:approved|agreed|right))\b|\bnow \d|\bout\b", re.I)
#: "The fill stays at 2" says something about the fill only.
_STATED = re.compile(r"(?:the |my |our )?[\w.]+(?: light)?(?: (?:exposure|level|color|intensity))? (?:stays|stay|remains) (?:locked )?(?:at |on )?(?:exposure |frame )?-?[\d.]+\W*", re.I)
#: "The client changed their mind", "5.5 is out": about a decision, without a word that says which.
_NO_NAME = re.compile(r"\b(?:clients?|director|dp|sup\w*|they|he|she|mind|levels?|values?|numbers?|brightness|decisions?|(?:last|old|first|other) one|approv\w*|agreed|signed|(?:that|it|this)(?:.?s| is| was|$))\b|^\W*-?[\d.]+ (?:is|was)\b", re.I)
_NOT_TO = re.compile(r"(?:don.?t|do not|never|stop)\b", re.I)


def heard(panel, line: str, unclear: bool = False) -> None:
    """Marks the standing decisions that may have ended with this line, which wasn't saved in their place.
    "The key is no longer 4.25": until it is decided again, its value is offered no more."""
    text = " ".join((line or "").lower().split())
    over = bool(U.OVER.search(text))
    if not over and not ((unclear or _IN_DOUBT.search(text)) and (_NOT_TO.match(text) or not U.points_back(line))):
        return
    rows, named = _standing(), U.names_in(line)
    about = {d["id"] for d in rows if named & U.names_in(d["decision"])}
    # Which light "the main" is, or "that level", isn't known here. So it can be any of them.
    panel._in_doubt = getattr(panel, "_in_doubt", None) or set()
    panel._in_doubt |= about or ({d["id"] for d in rows} if over or _NO_NAME.search(text) else set())


def said_again(panel, line: str, decision_id) -> None:
    """The artist decided the same thing again, in plain words, so what was said in between doesn't count any more."""
    if _STATED.fullmatch(" ".join((line or "").split())):      # not "the key stays at 5.5 because it's a placeholder"
        panel._in_doubt = (getattr(panel, "_in_doubt", None) or set()) - {decision_id}


def beside(panel, line: str) -> None:
    """The model got the saved decisions with this order."""
    panel._order_used = {"line": line, "hip": prompt_drive._hip()}


# -- after the turn ---------------------------------------------------------------------------

_BRIGHT = ("exposure", "intensity")
_LEAVES = re.compile(r"\b(?:leav(?:e|ing)|left|keep\w*|kept|touch\w*|untouched|alone|unchanged|chang(?:e|ing)|stays?|not|never|without|as (?:it )?is)\b|n.t\b", re.I)
#: The order sets the light aside in other words, or has moved on from what was decided. An offer would go against it.
_SETS_ASIDE = re.compile(r"\b(?:except|besides|apart from|other than|hands off|(?<!signed.)(?<!sign.)off|skip\w*|ignor\w*|forget\w*|drop\w*|no|only|same|fine|good|right|wrong|changed|hold\w*|hid(?:e|den)|mut(?:e|ed)|fr(?:eez\w*|ozen)|wait|later)\b", re.I)


def _undone() -> bool:
    """The request made steps, and they aren't in Houdini's list any more."""
    last, undos = undo_record.latest(), getattr(prompt_drive._hou(), "undos", None)
    return bool(last and last.steps) and last not in undo_record.requests(undos)


def _refusals(worker) -> list:
    from synapse.panel.claim_check import request_calls
    return [c for c in request_calls(getattr(worker, "_messages", None))
            if c.get("is_error") and isinstance(c.get("result"), dict) and c["result"].get("outcome") in ("refused", "held", "denied")]


def _free(parm) -> bool:
    """Not locked, keyed or driven by an expression: a value set on it would stay."""
    locked, keys = getattr(parm, "isLocked", None), getattr(parm, "keyframes", None)
    return not (locked and locked()) and not (keys and keys())


def _standing() -> list:
    from synapse.panel.decision_action import _asked
    return _asked(lambda bridge: bridge.handle_decisions_standing({})).get("decisions") or []


def _offer(panel, sets: list, line: str) -> None:
    if not sets:
        return
    last = undo_record.latest()
    question = Question("decision_apply", {"sets": sets, "request": last.id if last and last.steps else ""}, line=line)
    prompt_drive.ask(panel, question, words(sets))


def _the_last_word(row: dict, standing: list, node: str) -> bool:
    """Every decision made since (``standing``, newest first) guards something, and nothing on this node.
    What one that guards nothing speaks of isn't known."""
    newer = [d.get("guards") or () for d in standing[:standing.index(row)]]
    return all(guards and all(t.get("node") != node for t in guards) for guards in newer)


_THE_LIGHTS = re.compile(r"\b(?:the|all|every|each|both|my|our|these|those) lights?\b", re.I)      # not "the back light"


def _named(line: str, row: dict, node: str) -> bool:
    """The order is about this light. "Set the fill back" isn't about the key, whatever the model tried."""
    ours = U.names_in(row["decision"]) | U.names_in(node.rsplit("/", 1)[-1])
    said = U.names_in(line) - {"exposure", "intensity", "level", "look"}
    return bool((said - {"light"}) & ours or said == {"light"} and _THE_LIGHTS.search(line))


def _decided_all_the_same(panel, calls: list, line: str) -> list:
    """What to offer when the hold on unstated exposure stopped the model from setting brightnesses that the artist did
    decide, and nothing else was stopped. Without it the artist is told to type a value that is saved already.
    Nothing is offered when the order leaves a light alone, nor a value that the model saved by itself."""
    from synapse.memory.decision_links import stands
    from synapse.panel.decision_action import made_in
    from synapse.panel.decision_hold import edits
    if _LEAVES.search(line) or _SETS_ASIDE.search(line):
        return []
    standing, doubted = _standing(), getattr(panel, "_in_doubt", None) or ()
    rows = [d for d in standing if d.get("typed") is True and not d.get("unsettled") and d["id"] not in doubted
            and not U.OVER.search(d["decision"].lower())]       # "5.5 on the key was a mistake"
    scene, hou, out = G._Scene([]), prompt_drive._hou(), []
    for call in calls:
        given = call.get("input")
        tried = edits("houdini_set_parm", given) if call.get("name") == "houdini_set_parm" and isinstance(given, dict) else []
        if not tried or call["result"].get("reason") != "exposure_value_not_stated":
            return []
        for e in tried:
            name = G._plain(e.get("parm") or "")
            row = next((d for d in rows for t in d.get("guards") or () if name.endswith(_BRIGHT) and t.get("node") == e.get("node")
                        and G._plain(t.get("parm") or "") == name and "value" in t and stands({"value": t["value"]}, e.get("value"))), None)
            node = hou.node(e["node"]) if row and e.get("node") else None
            real = scene.setting(node, (name,))[:1] if node is not None else ()
            if not real or not _free(node.parm(real[0])) or not _named(line, row, e["node"]) or not _the_last_word(row, standing, e["node"]):
                return []
            now, value = node.parm(real[0]).eval(), next(t["value"] for t in row["guards"] if t.get("node") == e["node"] and G._plain(t.get("parm") or "") == name)
            if not stands({"value": value}, now):
                out.append({"node": node.path(), "parm": real[0], "value": value, "now": now, "decision": row["decision"], "file": made_in(row)})
    return list({(s["node"], s["parm"]): s for s in out}.values())


def ended(panel, worker) -> None:
    """The turn is over. Nothing is offered for an order that was held, stopped or undone, nor when
    anything else was refused."""
    used, panel._order_used = getattr(panel, "_order_used", None), None
    if not used or used["hip"] != prompt_drive._hip() or getattr(worker, "_abort", False) or getattr(worker, "_held_call", None) \
            or getattr(worker, "_save_offer", "") or prompt_drive.talk(panel).waiting:
        return
    refused = _refusals(worker)
    if not refused:
        return
    try:
        sets = _main(lambda: [] if _undone() else _decided_all_the_same(panel, refused, used["line"]), "memory:decision_used")
    except Exception:  # noqa: BLE001 -- only the offer is left out
        logger.warning("the refused values were not held against the saved decisions", exc_info=True)
        return
    _offer(panel, sets, used["line"])


def words(sets: list) -> str:
    from synapse.panel.decision_action import spoken
    said = lambda v: "%g" % v if isinstance(v, (int, float)) else str(v)  # noqa: E731
    out = []
    for decision in dict.fromkeys(s["decision"] for s in sets):
        off = ["%s %s is %s, not %s" % (s["node"], U.shown(s["parm"]), said(s["now"]), said(s["value"])) for s in sets if s["decision"] == decision]
        file = next((s["file"] for s in sets if s["decision"] == decision and s.get("file")), "")
        out.append("Your decision \u201c%s\u201d%s is not in the scene: %s." % (
            spoken(decision), " for the whole project, made in `%s`," % file if file else "", " and ".join(off)))
    return "\n".join(out + ["Set it?"])


def moved_since(values: dict) -> bool:
    """The scene isn't as the question said, or the request it was about was undone."""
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
    return bool(_main(moved, "memory:decision_apply"))


def apply(panel, values: dict) -> bool:
    """The yes: exactly the values the question showed, if nothing has moved since."""
    from synapse.panel.decision_hold import edits
    sets = values["sets"]
    if moved_since(values):
        prompt_drive.say(panel, "The scene changed since that question, so nothing was set.")
        return True
    if not {s["decision"] for s in sets} <= {d["decision"] for d in _standing() if not d.get("unsettled")}:     # taken back in another Houdini, say
        prompt_drive.say(panel, "That decision no longer stands as it did, so nothing was set.")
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
