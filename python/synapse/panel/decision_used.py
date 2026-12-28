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


def _cut(facts: list) -> bool:
    """The scene has more nodes than are listed, so "the camera" could be one that isn't seen."""
    from synapse.panel.prompt_world import MAX_NODES
    return len(facts) >= MAX_NODES


def _facts(kept: list):
    """The scene's node facts, read only when the words have passed (a generator)."""
    for node in _nodes():
        kept.append(U.Node(node.path(), G._types(node), _Parms(node), node))
        yield kept[-1]


#: "The key is no longer 4.25": a decision that may be over, whether or not this line is saved.
_IN_DOUBT = re.compile(r"\b(?:no longer|any ?more|scrap\w*|redo(?:ing)?|forget|ignore|retract|dead|obsolete|outdated|changed?|pulled|killed|prefers?|new \w+ (?:value|level|number|exposure)|(?:is|are) now|not (?:the )?(?:approved|agreed|right))\b|\bnow \d|\bout\b", re.I)


#: The line speaks of what was settled, or of somebody who settles things.
_SETTLING = re.compile(r"\b(?:(?:un)?approv\w*|agreed|sign(?:ed)?(?: |-)?offs?|signed|locked|decided|decisions?|client|director|sup|supervisor|dp)\b", re.I)
_TAKES_BACK = re.compile(r"\b(?:take|took|taking) (?:that|it|this) back\b|\bnever ?mind\b|\bcancel (?:that|it|this)\b|\bout\b|\bdead\b|\bgone\b|\bscrap"
                         r"|\b(?:delete|remove|drop|lose) (?:that|it|this)\b|\bthat one off\b", re.I)
#: An order with one of these can be the new rule, or end the old one.
_LASTS = re.compile(r"\b(?:from (?:now|here|today) on|instead|lock\w*|always|only|still|stands?|keep|stays?|check|make sure|whether|"
                    r"open up|reopen|throw|toss|kill|ditch|lose|drop the)\b|[,;:]|[.!] *\w", re.I)
#: It holds under a condition, so whether it holds now isn't known.
_IF = re.compile(r"\b(?:if|unless|until|depend\w*|for now|provided|as long as|only)\b", re.I)
_THAT = re.compile(r"\b(?:that|it|this|these|those|she|he|they|we|i)\b", re.I)
#: No word against anything. "Perfect, love it" after a try can mean that the try is the level now.
_FINE = re.compile(r"(?:(?:yes|yep|yeah|ok|okay|thanks?|thank you|thx|cheers|cool|good|done|next|please|got it|go ahead)[\s,.!]*)+", re.I)
#: "Set the key to 4", "make the key a bit brighter": a try, with no word that makes more of it.
_TRY = re.compile(r"(?:(?:can|could|would) you )?(?:set|make|bring|turn|dim|raise|lower|drop|push|pull|take|put|move) (?:the |my |our )?(?!(?:that|it|this|these|those)\b)[a-z_]\w*(?: light)?(?: (?:exposure|level|brightness|intensity))?"
                  r"(?: (?:to|at|by|up|down|a|bit|little|lot|touch|half|one|two|stops?|more|less|much|brighter|darker|dimmer|warmer|cooler|softer|lower|higher|and|-?\d+(?:\.\d+)?))+\??", re.I)
_TELL_ME = re.compile(r"(?:(?:what|which|where|how many|how big|how long) [a-z_ ]*?(?:is|are|does|do)|(?:what|where)(?:.s| is| are))\b", re.I)
#: It can be about a light's level without naming the light.
_LEVELS = re.compile(r"\b(?:levels?|exposures?|brightness|intensity|value|number|ratio|look|lower|higher|brighter|darker|dimmer|up|down|hot|bright|dark|approval)\b", re.I)


#: "Render the shot", "add a new rim light": work, in so few words that nothing else is said.
_WORK = re.compile(r"(?:(?:can|could|would) you )?(?:add|create|build|delete|select|render|frame|play|save|undo|redo|duplicate|copy|rename|show|hide|open|cache|cook)"
                   r"(?: (?!(?:that|it|this|these|those|key|keys|levels?|decisions?|values?|numbers?|approval|main|hero|old|older|newer|baseline|target|one|her|his|their|its|ok|notes?)\b)[a-z_]+){0,5}\??", re.I)
#: "The fill stays at 2" says something about the fill only.
_STATED = re.compile(r"(?:the |my |our )?[\w.]+(?: light)?(?: (?:exposure|level|color|intensity))? (?:stays|stay|remains) (?:locked )?(?:at |on )?(?:exposure |frame )?-?[\d.]+\W*", re.I)


def _harmless(text: str, saved: bool, answers: bool) -> bool:
    """A line that leaves every decision as it was. Only the few kinds known here do: any other may have ended
    one, in words that no list holds ("the main is cooked, fill is fine")."""
    plain = re.sub(r"[\s,.!]*\b(?:please|pls|thanks|thank you|thx|cheers|cool|nice(?: one)?|great|ok|okay|now)\b[\s,.!]*", " ", text).strip(" .!,")
    if _FINE.fullmatch(text):
        return not answers                      # "Should 4 be the approved level from here on?" "Yes"
    if _TRY.fullmatch(plain) or saved and _STATED.fullmatch(text):
        return True
    if any(w.search(plain) for w in (_SETTLING, _LASTS, _THAT, _LEVELS, _IF)) or U._NUMBER.search(plain) or re.search(r"\b(?:about|because|cause|cos|half|quarter)\b", plain):
        return False
    return bool(_WORK.fullmatch(plain)) or text.endswith("?") and bool(_TELL_ME.match(plain))


#: "For all of the shots", "every episode": wider than this scene, whatever it was saved for.
_WIDER = re.compile(r"\b(?:all|every|each|any|across|whole|everywhere|shows?|shots|episodes?|sequences?|seasons?|projects?|films?)\b", re.I)
_NOT_TO = re.compile(r"(?:don.?t|do not|never|stop)\b", re.I)


def heard(panel, line: str, unclear: bool = False, saved: bool = False) -> None:
    """Marks the standing decisions that may have ended with this line, which wasn't saved in their place.
    "The key is no longer 4.25": until it is decided again, the value is handed to nobody. After any other
    line that isn't known to be harmless ("way too hot now", "make the key 4 going forward", "is 5.5 still
    right?") it still goes along with an order, but no longer past the hold on unstated exposure."""
    text = " ".join((line or "").lower().split())
    if not text or U.goes_back(line):
        return
    over, ends = bool(U.OVER.search(text)), unclear or bool(_IN_DOUBT.search(text))
    points = U.might(line) and U.Line(U._tokens(line)).points and not _NOT_TO.match(text)
    off = over or ends and not points
    rows = _standing()
    if not rows or not off and _harmless(text, saved, bool(prompt_drive._model_asked(panel))):
        return
    named = U.names_in(line)
    about = {d["id"] for d in rows if named & U.names_in(d["decision"])}
    everything = {d["id"] for d in rows}
    # Which light "the main" is, or "that level", isn't known here. So it can be any of them.
    marks = dict(getattr(panel, "_in_doubt", None) or {})
    panel._in_doubt = {**marks, **{i: marks.get(i, False) for i in everything}, **{i: True for i in (about or (everything if over else ())) if off}}


def said_again(panel, line: str, decision_id) -> None:
    """The artist decided the same thing again, in plain words, so what was said in between doesn't count any more."""
    if not _STATED.fullmatch(" ".join((line or "").split())):
        return                                  # "the key stays at 5.5 because it's a placeholder"
    panel._in_doubt = {i: off for i, off in (getattr(panel, "_in_doubt", None) or {}).items() if i != decision_id}


def _in_doubt(panel, row: dict, off: bool = False) -> bool:
    """``off``: the words said that it no longer holds, and not only something that may mean so."""
    mark = (getattr(panel, "_in_doubt", None) or {}).get(row["id"])
    return mark is not None and (mark or not off)


#: "The client pushed it 1 stop yesterday": how the value came about. It says nothing against the value.
_HOW_IT_CAME = re.compile(r"(?:^|[,;:.(]|\band|\bafter|\bsince|\bbecause)\s*(?:(?:the|our|my|their) )?(?:client|dp|director|sup|supe|supervisor|agency|studio|we|they|he|she|i) "
                          r"(?:just |already )?(?:pushed|took|brought|raised|lowered|bumped|dropped|opened|moved|nudged) (?:it|her|him|that|this|the \w+)(?: up| down)?(?: by)?"
                          r" (?:(?:a|one|two|three|half an?|\d+(?:\.\d+)?|\.\d+)(?: and a half| half)?) ?stops?(?: up| down)?"
                          r"(?: (?:yesterday|today|tonight|earlier|last (?:night|week)|this (?:morning|afternoon|week)|(?:in|at|on) \w+))?(?=\s*(?:$|[,;.)]))", re.I)


def _by_its_guard(row: dict) -> dict:
    """"The key stays at exposure 5.5, the client pushed it 1 stop": that clause makes the number unsure. Without it the
    decision is read again. Any other word stays, so "5.5 was the old one" still gives no value."""
    guards = row.get("guards") or ()
    if row.get("typed") is not True or len(guards) != 1 or "value" not in guards[0] or not G._plain(guards[0].get("parm") or "").endswith(_BRIGHT) or _open(row):
        return row
    said = _HOW_IT_CAME.sub("", row["decision"])
    return row if said == row["decision"] else {**row, "decision": said, "of": row}


def _pick(line: str, rows: list, facts) -> tuple:
    """``(uses, the decisions whose value comes from their guard)``. The model isn't given such a value: the artist is asked."""
    uses = U.pick(line, [_by_its_guard(r) for r in rows], facts)
    asked = {u.row["id"] for u in uses if "of" in u.row and u.node and u.want}
    return [u._replace(row=u.row["of"], want={"value": u.row["guards"][0]["value"]} if u.want else {}) if "of" in u.row else u for u in uses], asked


def hint(panel, line: str, rows: list) -> str:
    """What the model is told with this order, or "". Kept for the look after the turn."""
    if not U.might(line):
        return ""

    def look():
        facts: list = []
        uses, asked = _pick(line, rows, _facts(facts))
        if any(u.node for u in uses) and _cut(facts or list(_facts([]))):
            uses = [u for u in uses if not u.node]
        if not uses:
            return None
        facts = facts or list(_facts([]))       # picked by its words alone, without a look at the scene
        at = {f.path: _id(f.ident) for f in facts}
        return {"uses": uses, "asked": asked, "line": line, "facts": facts, "at": at, "hip": prompt_drive._hip()}
    try:
        used = _main(look, "memory:decision_uses")
        if used and any(u.row.get("unsettled") or _in_doubt(panel, u.row, off=True) for u in used["uses"]):
            used = None
    except Exception:  # noqa: BLE001 -- the order goes on without it
        logger.warning("saved decisions were not picked for this order", exc_info=True)
        return ""
    panel._order_used = used
    if not used:
        return ""
    held, left = _held_back(panel, used)
    used["uses"] = [u for u in used["uses"] if u not in left]
    used["asks"] = {(u.node, G._plain(u.parm)) for u in held}
    told = [U.facts([u for u in used["uses"] if u not in held])]
    if held:
        told.append(ASKS_ITSELF % "; ".join("%s %s = %s" % (u.node, U.shown(u.parm), U.value(u.want)) for u in held))
    return "\n".join(filter(None, told))


_BRIGHT = ("exposure", "intensity")
ASKS_ITSELF = ("SYNAPSE itself asks the artist about this decided brightness when you are done: %s. "
               "Don't set it and don't ask about it. Do the rest of the order.")


_LEAVES = re.compile(r"\b(?:leav(?:e|ing)|left|keep\w*|kept|touch\w*|untouched|alone|unchanged|chang(?:e|ing)|stays?|not|never|without|as (?:it )?is)\b|n.t\b", re.I)
#: The order sets the light aside in other words, or has moved on from what was decided. An offer would go against it.
_SETS_ASIDE = re.compile(r"\b(?:except|besides|apart from|other than|hands off|off|skip\w*|ignor\w*|forget\w*|drop\w*|no|only|same|fine|good|right|wrong|changed)\b", re.I)


def _held_back(panel, used: dict) -> tuple:
    """The decided brightnesses that the hold on unstated exposure would stop in this turn, so the model isn't
    told to set them: those the panel asks about itself, and those it leaves, as the order says to."""
    from types import SimpleNamespace
    from synapse.panel import exposure_hold
    free = {(node, parm) for node, parm, _value, _row, _node in handed(panel)}
    held, left = [], []
    for u in used["uses"]:
        if u.row["id"] in used["asked"]:
            (left if _LEAVES.search(used["line"]) or _SETS_ASIDE.search(used["line"]) else held).append(u)
            continue
        if not u.node or "value" not in u.want or not G._plain(u.parm).endswith(_BRIGHT) or (u.node, G._plain(u.parm)) in free:
            continue
        alone = SimpleNamespace()
        exposure_hold.bind(alone, used["line"], panel)
        if exposure_hold.blocks(alone, "houdini_set_parm", {"node": u.node, "parm": u.parm, "value": u.want["value"]}):
            # "Restore the key to the approved exposure" reads as leaving it there too, and says nothing of the kind.
            (left if alone._exposure_kept and _LEAVES.search(used["line"]) else held).append(u)
    return held, left


def _open(row: dict) -> bool:
    """Its own words leave it open: "stays at 5.5 unless the dp says otherwise", "because it's only temporary"."""
    words = "%s %s" % (row["decision"], row.get("reasoning") or "")
    return bool(_IF.search(words) or U.OVER.search(words) or re.search(r"\bn(?:o|')t yet\b|\bnot (?:final|approved)\b", words, re.I))


def handed(panel) -> list:
    """``(node, setting, value, decision id, session id)`` for each value that the hold on unstated exposure may
    let through: the order asks to set that light back to it, and the artist typed that decision, for this scene.
    One that a model saved, one for the whole project and one from another shot don't open the hold."""
    used = getattr(panel, "_order_used", None)
    light = U.goes_back(used["line"]) if used and used["hip"] == prompt_drive._hip() else None
    if not light:
        return []
    return [(u.node, G._plain(u.parm), u.want["value"], u.row["id"], used["at"].get(u.node)) for u in used["uses"]
            if u.node and u.row["id"] not in used.get("asked", ()) and light <= set(re.split(r"[_\W]+", u.node.rsplit("/", 1)[-1].lower())) and "value" in u.want
            and u.row.get("typed") is True and not _in_doubt(panel, u.row) and u.row.get("scope") == "scene" and not _WIDER.search(u.row["decision"]) and not _open(u.row) and not u.row.get("came")]


def with_values(panel) -> bool:
    """This order came with values, and none that the hold on unstated exposure would stop."""
    used = getattr(panel, "_order_used", None)
    if not used:
        return False
    free = {(node, parm) for node, parm, _value, _row, _node in handed(panel)}
    wanted = [(u.node, G._plain(u.parm)) for u in used["uses"] if u.want]
    return bool(wanted) and all(w in free or not w[1].endswith(_BRIGHT) for w in wanted)


def asks_after(panel) -> bool:
    """The panel asks about this order's decided brightness itself, so no other amount is offered for it."""
    return bool((getattr(panel, "_order_used", None) or {}).get("asks"))


def only_handed(worker, tool: str, given) -> bool:
    """This call sets handed values and nothing else, and their decisions still stand. Such a value was
    stated when it was decided, so the hold on unstated exposure lets it through, unless the order says
    to leave the exposure."""
    from synapse.memory.decision_links import stands
    from synapse.panel.decision_hold import edits
    values = getattr(worker, "_handed", None)
    if tool != "houdini_set_parm" or not values or isinstance(given, dict) and "parms" in given and {"parm", "value"} & set(given) or not isinstance(given, dict) or set(given) - {"node", "parm", "value", "parms"} or _left_alone(worker) \
            or _read_only(worker):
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
        standing, there = _main(lambda: ({d["id"] for d in _standing() if not d.get("unsettled")}, {v[0]: _at(v[0]) for v in out}), "memory:decision_handed")
    except Exception:  # noqa: BLE001 -- then the hold decides, as for any other value
        logger.warning("the decisions were not read again before %s", tool, exc_info=True)
        return False
    if any(v[3] not in standing or v[4] is None or there[v[0]] != v[4] for v in out):   # put out, or another node has the name now
        return False
    worker._let_through = [*getattr(worker, "_let_through", ()), *(v for v in out if v[1].endswith(_BRIGHT))]
    return True


def _read_only(worker) -> bool:
    """No exposure is to be written in this turn, and that isn't only because the order goes back to
    the "exposure" and gives no number: the number is the decision's."""
    if getattr(worker, "_exposure_read_only", False) is not True:
        return False
    from types import SimpleNamespace
    from synapse.panel import exposure_hold
    line, alone = getattr(worker, "_order_typed", "") or "", SimpleNamespace()
    exposure_hold.bind(alone, line)
    return not (U.goes_back(line) and alone._exposure_read_only)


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


def _refusals(worker) -> list:
    from synapse.panel.claim_check import request_calls
    return [c for c in request_calls(getattr(worker, "_messages", None))
            if c.get("is_error") and isinstance(c.get("result"), dict) and c["result"].get("outcome") in ("refused", "held", "denied")]


def _asks_about(call: dict, asks: set) -> bool:
    """The model tried to set nothing but a brightness that the panel asks about itself."""
    from synapse.panel.decision_hold import edits
    given = call.get("input")
    if call.get("name") != "houdini_set_parm" or not isinstance(given, dict) or call["result"].get("outcome") != "refused":
        return False
    tried = edits("houdini_set_parm", given)
    return bool(tried) and all((e.get("node"), G._plain(e.get("parm") or "")) in asks for e in tried)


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
                                "file": made_in(use.row), "typed": use.row.get("typed") is True})
    return out


def _standing() -> list:
    from synapse.panel.decision_action import _asked
    return _asked(lambda bridge: bridge.handle_decisions_standing({})).get("decisions") or []


def _still(used: dict) -> list:
    """The handed values that the decisions standing now would still give: none that was
    replaced or taken back since."""
    now, _ = _pick(used["line"], _standing(), used["facts"])
    return [u for u in used["uses"] if any((u.node, u.parm, u.want, u.new) == (n.node, n.parm, n.want, n.new) for n in now if not n.row.get("unsettled"))]


def _offer(panel, sets: list, line: str) -> None:
    if not sets:
        return
    last = undo_record.latest()
    question = Question("decision_apply", {"sets": sets, "request": last.id if last and last.steps else ""}, line=line)
    prompt_drive.ask(panel, question, words(sets))


def beside(panel, line: str) -> None:
    """The model got a list of saved decisions with this order, and no value to set."""
    panel._order_used = {"uses": [], "line": line, "facts": [], "at": {}, "hip": prompt_drive._hip(), "asks": set()}


def _decided_all_the_same(panel, calls: list, line: str) -> list:
    """What to offer when the hold on unstated exposure stopped the model from setting brightnesses that the artist did
    decide, and nothing else was stopped. Without it the artist is told to type a value that is saved already.
    Nothing is offered when the order leaves a light alone, nor a value that the model saved by itself."""
    from synapse.memory.decision_links import stands
    from synapse.panel.decision_action import made_in
    from synapse.panel.decision_hold import edits
    if not calls or _LEAVES.search(line) or _SETS_ASIDE.search(line):
        return []
    rows = [d for d in _standing() if d.get("typed") is True and not d.get("unsettled") and not _in_doubt(panel, d, off=True)]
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
            if not real or not _free(node.parm(real[0])):
                return []
            now, value = node.parm(real[0]).eval(), next(t["value"] for t in row["guards"] if t.get("node") == e["node"] and G._plain(t.get("parm") or "") == name)
            if not stands({"value": value}, now):
                out.append({"node": node.path(), "parm": real[0], "value": value, "now": now, "decision": row["decision"], "file": made_in(row), "typed": True})
    return list({(s["node"], s["parm"]): s for s in out}.values())


def ended(panel, worker) -> None:
    """The turn is over. Nothing is offered for an order that was refused, held, stopped or undone,
    or when the model asked something back: a yes would be for that. A brightness that the model
    was stopped from setting is asked about here, and nowhere else."""
    tell(panel, worker)
    used, panel._order_used = getattr(panel, "_order_used", None), None
    if not used or used["hip"] != prompt_drive._hip() or getattr(worker, "_abort", False) or getattr(worker, "_held_call", None) \
            or getattr(worker, "_save_offer", "") or prompt_drive.talk(panel).waiting:
        return
    refused, asks = _refusals(worker), used.get("asks") or set()
    given = {(u.node, G._plain(u.parm)) for u in used["uses"] if u.node and "value" in u.want and G._plain(u.parm).endswith(_BRIGHT)}
    others = [c for c in refused if not _asks_about(c, asks) and not (c["result"].get("reason") == "exposure_value_not_stated" and _asks_about(c, given))]
    if prompt_drive.model_asked(panel) and not refused and not asks and not given:
        return                                  # with a decided brightness left to ask about, that question comes last, and a yes is for it

    def look():
        if _undone():
            return []
        stopped = _decided_all_the_same(panel, others, used["line"])
        if others and not stopped:
            return []
        hou, before = prompt_drive._hou(), set(used["at"].values())
        made = [n for n in _nodes() if _id(n) not in before]

        def there(use):
            if use.node:
                node = hou.node(use.node)
                return [node] if node is not None and _id(node) == used["at"].get(use.node) else []
            return [n for n in made if use.new and re.search(U._TYPE[use.new], G._types(n))]
        missing = _missing(_still(used), there) if used["uses"] else []
        have = {(s["node"], s["parm"]) for s in missing}
        return missing + [s for s in stopped if (s["node"], s["parm"]) not in have]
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
        uses = [u for u in U.for_made(kind, rows, _facts([])) if G._plain(u.parm) not in typed and not u.row.get("unsettled")] if made else []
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
        whose = "Your decision" if all(s.get("typed", True) for s in sets if s["decision"] == decision) else "The decision that the chat model saved,"
        out.append("%s \u201c%s\u201d%s is not in the scene: %s." % (
            whose, " ".join(decision.split())[:240], " for the whole project, made in `%s`," % file if file else "", " and ".join(off)))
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
