"""One step for "put the key back to the approved exposure": the decision, the light, and a yes.

The order is answered here, before any model is called. SYNAPSE looks up what the artist decided, finds
the node that decision was about, and shows one line: the setting, its value now and the decided one.
A plain yes writes exactly that value, once. Everything the yes was for is read again first. If anything
of it has changed, nothing is written and the new state is shown.

Only a decision the artist typed counts, and only a value it gives. One setting at a time.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Mapping

from synapse.prompts import restore_order

logger = logging.getLogger(__name__)

ACTION = "restore_approved"
_TO_THE_MODEL = re.compile(r"(?:please )?(?:send|give) (?:it|that|the (?:whole |full )?line)(?: all)?(?: to the model)?(?: instead)?(?: please)?|ask the model(?: instead)?")
_MOST = 8                                       # settings listed in one question
_SAME = ("id", "decision", "node", "session", "parm", "value", "now", "take", "hip", "beside", "stop", "found", "doubt")
#: What a yes wrote, and how the settings are called.
_UNITS = {"exposure": "stops", "focal length": "mm"}


def _main(call, label: str):
    from synapse.server.main_thread import run_on_main
    return run_on_main(call, label=label)


def _read(panel) -> dict:
    from synapse.panel.decision_action import _asked
    found = _asked(lambda bridge: bridge.handle_decided_settings({}))
    doubted = getattr(panel, "_in_doubt", None) or ()
    for row in found.get("rows") or ():
        row["doubt"] = bool(row["doubt"] or row["id"] in doubted)       # "the client changed their mind", said since
    return found


# -- words ------------------------------------------------------------------------------------

def _num(value) -> str:
    return "%g" % (round(float(value), 4) + 0.0)


def _said(row) -> str:
    """The decided value, or its limits."""
    from synapse.memory.decision_links import in_words
    value = in_words({k: row[k] for k in ("value", "low", "high") if k in row})
    return _num(value) if isinstance(value, (int, float)) else str(value)


def _title(key: str) -> str:
    return key[:1].upper() + key[1:]


def _what(row, rows=()) -> str:
    """"Key · Exposure", with the path where two things share the name."""
    shared = any(other["name"] == row["name"] and other["node"] != row["node"] for other in rows)
    return "%s · %s" % (row["node"] if shared else row["name"], _title(row["key"]))


def _step(row, rows=()) -> str:
    unit = _UNITS.get(row["key"], "")
    return "%s %s → %s%s" % (_what(row, rows), _num(row["now"]), _said(row), " " + unit if unit else "")


def _whence(row) -> str:
    """Who decided it, when, and in which words."""
    from synapse.panel.decision_action import made_in, spoken
    head = "Decided%s%s" % (" %s" % row["date"] if row["date"] else "", " by %s" % row["by"] if row["by"] else "")
    file = made_in(row)
    return "%s%s: “%s”%s" % (head, " in `%s`" % file if file else "", spoken(row["decision"]), ". Why: %s" % spoken(row["why"]) if row["why"] else "")


def _left_over(values) -> list:
    """What the line said beyond the order, and the way on to the model."""
    aside = values.get("aside")
    if not aside and not values.get("loose"):
        return []
    return [("Not acted on: %s. " % ", ".join("“%s”" % a for a in aside) if aside else "This is all that SYNAPSE took from your line. ")
            + "Type “send it” to give the whole line to the model instead."]


def question(q) -> str:
    """The question in words, or "" for another one."""
    if q.action != ACTION:
        return ""
    rows = q.values["rows"]
    if q.asks:
        lines = ["%d. %s" % (i, _step(row, rows)) + ("  \n   %s" % _whence(row)) for i, row in enumerate(rows, 1)]
        return "\n\n".join(["More than one decided setting fits. Which one first?", "\n".join(lines), *_left_over(q.values),
                            "Type its number or its name. SYNAPSE puts back one setting at a time, and asks before it does."])
    row = rows[q.values["row"]]
    beside = row.get("beside")
    parts = ["**%s.**" % " · ".join([_step(row), *(["%s stays %s" % (_title(beside["key"]), _num(beside["value"]))] if beside else [])])]
    parts.append(_whence(row))
    if row.get("take") and row["take"] != "Main":
        parts.append("This goes into the take %s." % row["take"])
    if row.get("over"):
        parts.append(row["over"])
    parts.extend(_left_over(q.values))
    parts.append("Set it back? Type yes or no.")
    return "\n\n".join(parts)


# -- the order --------------------------------------------------------------------------------------

def _fits(row, heard, paths=None) -> bool:
    if paths is not None and row["node"] not in paths:
        return False
    if heard.kinds and row["kind"] not in heard.kinds:
        return False
    return not heard.keys or row["key"] in heard.keys


def _off(row) -> bool:
    from synapse.memory.decision_links import stands
    return not stands({k: row[k] for k in ("value", "low", "high") if k in row}, row["now"])


def _ready(row) -> bool:
    """A yes could put this one back."""
    return "value" in row and "low" not in row and "high" not in row and row["found"] == "note" and not row["stop"] and not row["doubt"] and row["now"] is not None


def _newest(rows) -> list:
    """Two decisions in the same words about one setting are one."""
    seen, out = set(), []
    for row in rows:
        mark = (row["node"], row["session"], row["parm"], _said(row))
        if mark not in seen:
            seen.add(mark)
            out.append(row)
    return out


def _cannot(row, rows) -> str:
    """Why a decided setting that isn't as decided can't be offered."""
    what, value = _what(row, rows), _said(row)
    if not row["found"]:
        return "%s was decided as %s, and `%s` is not in this scene any more." % (what, value, row["node"])
    if row["doubt"]:
        return "%s was decided as %s, but something said later may have ended that. Say what holds now, such as “the %s %s stays at %s”." % (
            what, value, row["name"], row["key"], value)
    if row["found"] == "path":
        return ("%s was decided as %s. `%s` has the same path, but it can't be told that it is the one the decision was about. "
                "If it is, %s." % (what, value, row["node"], "type “set the %s %s to %s”" % (row["name"], row["key"], value) if "value" in row else "say which value you want"))
    if row["stop"]:
        return "%s was decided as %s, and SYNAPSE can't set it: %s." % (what, value, row["stop"])
    return "%s is %s and was decided as %s. That gives no single value to go back to. Say which one you want." % (what, _num(row["now"]), value)


def _answer(panel, line: str, text: str) -> bool:
    """Words only. Nothing is written, and no model is asked."""
    from synapse.panel import prompt_drive
    prompt_drive.went_on(panel)
    panel._hide_turn_receipt()
    if line:
        prompt_drive._heard(panel, line)
    prompt_drive.say(panel, text)
    return True


def _subject(heard, things) -> str:
    names = {t["path"]: t["name"] for t in things}
    said = ", ".join(" or ".join(names.get(p, p) for p in group) for group in heard.nodes)
    key = " or ".join(sorted(heard.keys)) if heard.keys else ""
    return "the %s of %s" % (key, said) if key and said else said or ("the %s" % key if key else "this scene's %ss" % sorted(heard.kinds)[0] if heard.kinds else "this scene")


def _in_words_only(heard, things, words) -> str:
    """What was decided about the named lights without a value that SYNAPSE can set."""
    names = {restore_order.spoken(t["name"]) for t in things if any(t["path"] in group for group in heard.nodes)}
    about = [w for w in words if any(re.search(r"\b%s\b" % re.escape(n), restore_order.spoken(w)) for n in names)]
    return "".join("\n\nDecided in words: “%s”" % w for w in about[:3])


def take(panel, line: str) -> "bool | None":
    """None: no such order, and the line goes where it goes anyway."""
    from synapse.panel import prompt_drive
    if not prompt_drive.enabled() or getattr(panel, "_pending_context", None) or (line or "").lstrip().startswith("/"):
        return None
    waiting = prompt_drive.talk(panel).waiting
    if waiting is not None and waiting.action == ACTION and waiting.line and _TO_THE_MODEL.fullmatch(" ".join(line.lower().split()).rstrip(".! ")):
        prompt_drive.put_away(panel)
        return panel._send(waiting.line, to_model=True)
    if waiting is not None and waiting.action == ACTION and read(line, waiting).kind != "other":
        return prompt_drive.take(panel, line)
    if not restore_order.maybe(line):
        return None
    found = _read(panel)
    things, rows = found.get("things") or [], found.get("rows") or []
    heard = restore_order.hear(line, things)
    if heard is None:
        return None
    groups = [set(g) for g in heard.nodes] or [None]
    mine = _newest(row for row in rows if any(_fits(row, heard, paths) for paths in groups))
    if heard.loose and (found.get("error") or not any(_ready(row) and _off(row) for row in mine)):
        return None                                     # freer words count only when there is something to offer
    if found.get("error"):
        return _answer(panel, line, "The saved decisions could not be read, so nothing was changed. %s" % str(found["error"]).rstrip(".")[:300] + ".")
    if heard.missing:
        return _answer(panel, line, "No light or camera here is called %s, so nothing was changed." % heard.missing)
    if not mine:
        others = _newest(row for row in rows if any(paths is None or row["node"] in paths for paths in groups)) if heard.nodes else []
        more = " What was decided there: %s." % ", ".join("%s %s" % (_what(r, others), _said(r)) for r in others[:_MOST]) if others else ""
        return _answer(panel, line, "No saved decision gives a value for %s, so nothing was changed.%s%s" % (
            _subject(heard, things), more, _in_words_only(heard, things, found.get("words") or ())))
    return _offer(panel, line, mine, aside=heard.aside, loose=heard.loose)


def _offer(panel, line: str, mine: list, lead: str = "", aside: tuple = (), loose: bool = False) -> bool:
    """``lead``: this follows a yes, which is on screen already, so only what is new goes there."""
    from synapse.panel import prompt_drive
    from synapse.prompts.conversation import Question
    known = [row for row in mine if row["now"] is not None]
    off = [row for row in known if _off(row) or row["doubt"]] + [row for row in mine if row["now"] is None]
    able = [row for row in off if _ready(row)]
    # Two decisions give one setting two values: neither is offered as the one that holds.
    both = {(r["node"], r["parm"]) for r in mine for o in mine if r["node"] == o["node"] and r["parm"] == o["parm"] and _said(r) != _said(o)}
    if both:
        able = [row for row in known if _ready(row) and ((row["node"], row["parm"]) in both or _off(row))]
    cannot = [_cannot(row, mine) for row in off if row not in able and (row["node"], row["parm"]) not in both]
    if not able:
        fine = [row for row in known if row not in off]
        said = cannot + (["%s as decided: %s." % ("These are" if len(fine) > 1 else "This is", ", ".join("%s %s" % (_what(r, mine), _num(r["now"])) for r in fine[:_MOST]))] if fine else [])
        return _answer(panel, "" if lead else line, "%s\n\nNothing was changed." % "\n\n".join(([lead] if lead else []) + said[:_MOST]))
    panel._hide_turn_receipt()
    if not lead:
        prompt_drive._heard(panel, line)
    for words in ([lead] if lead else []) + cannot[:3]:
        prompt_drive.say(panel, words)
    if len(able) > _MOST:
        prompt_drive.say(panel, "%d settings differ from what was decided. These are the first %d." % (len(able), _MOST))
        able = able[:_MOST]
    one = len(able) == 1
    if one:
        able = [{**able[0], "over": _covered(able[0])}]
    prompt_drive.ask(panel, Question(ACTION, {"rows": tuple(able), "row": 0 if one else None, "aside": aside, "loose": loose}, None if one else "row",
                                     () if one else tuple(_what(row, able) for row in able), line=line))
    return True


def read(line: str, waiting):
    """What ``line`` does to the question that waits, as a ``prompts.reply.Reply``."""
    from synapse.prompts import place
    from synapse.prompts import reply as R
    from synapse.prompts.restore_order import spoken
    from synapse.prompts.world import World
    text = " ".join((line or "").lower().replace("’", "'").split())
    bare = re.sub(r"[\s.!]+$", "", text)
    if not bare:
        return R.Reply(R.OTHER)
    if R._DECLINES.fullmatch(text):
        return R.Reply(R.CANCEL)
    if waiting.asks is None:
        yes = re.fullmatch(r"(?:yes|yeah|yep|yup|sure|ok|okay|go ahead|do it|please do|confirm|y)(?:,? (?:please|pls|thanks|thank you|do it|go ahead|set it(?: back)?))*", bare)
        said = R.Reply(R.CONFIRM) if yes else R._read(line, waiting, World(read=False), own=False)
        return said if said.kind in (R.CONFIRM, R.CANCEL) else R.Reply(R.OTHER)
    rows = waiting.values["rows"]
    number = re.fullmatch(r"(?:the |number |no\.? |#)?(\d+)(?:\.|\))?(?: please| first)?", bare)
    if number:
        at = int(number[1]) - 1
        return R.Reply(R.ANSWER, {"row": at}) if 0 <= at < len(rows) else R.Reply(R.OTHER)
    first = R._nth(place.named(bare, waiting.options), waiting.options) if re.search(r"\b(?:first|second|third|last)\b", bare) and len(bare.split()) < 5 else None
    if first in waiting.options and waiting.options.count(first) == 1:
        return R.Reply(R.ANSWER, {"row": waiting.options.index(first)})
    said = re.sub(r"^(?:the|my|our) |,? (?:please|pls|first|one)$", "", re.sub(r",? (?:please|pls|first)$", "", bare)).replace("·", " ")
    said = " ".join(re.sub(r"'s\b", "", said).split())
    fit = [i for i, row in enumerate(rows) for name in {row["name"].lower(), spoken(row["name"]), row["node"].lower()}
           if said in (name, name + " " + row["key"], row["key"], "%s on %s" % (row["key"], name), "%s on the %s" % (row["key"], name), name + " light")]
    fit = list(dict.fromkeys(fit))
    if len(fit) == 1:
        return R.Reply(R.ANSWER, {"row": fit[0]})
    return R.Reply(R.CANCEL) if R._read(line, waiting, World(read=False), own=False).kind == R.CANCEL else R.Reply(R.OTHER)


# -- the yes -------------------------------------------------------------------------------------------

def _now(panel, row) -> "tuple[dict | None, list, str]":
    """(the same row read again, or None; the other rows about that setting; why nothing could be read)."""
    found = _read(panel)
    if found.get("error"):
        return None, [], str(found["error"])
    rows = [r for r in found["rows"] if r["id"] == row["id"] and r["decided_at"] == row["decided_at"] and r["key"] == row["key"]]
    same = next((r for r in rows if all(r.get(k) == row.get(k) for k in _SAME)), None)
    rivals = [r for r in found["rows"] if r["node"] == row["node"] and r["parm"] == row["parm"]]
    return same, rivals or rows, ""


def run(panel, values: Mapping[str, Any], line: str) -> bool:
    """The yes to one question: one write of the value it showed, or none."""
    from synapse.panel import decision_hold, prompt_drive
    row = values["rows"][values["row"]]
    same, today, unread = _now(panel, row)
    if unread:
        prompt_drive.say(panel, "The saved decisions could not be read, so nothing was changed. %s." % unread.rstrip(".")[:300])
        return True
    if same is None:
        gone = "The scene or the decision changed since that question, so nothing was set."
        today = _newest(r for r in today if r["id"] == row["id"] or _ready(r))
        if not today:
            prompt_drive.say(panel, gone + " That decision no longer stands, or its setting isn't there any more.")
            return True
        return _offer(panel, line or "yes", today, gone)
    call = {"node": row["node"], "parm": row["parm"], "value": row["value"], "expect": {"value": row["now"]}}
    against = [c for c in decision_hold.conflicts("houdini_set_parm", call, line=line, asked=prompt_drive.notes_asked(panel)) if c.get("id") != row["id"]]
    if against:
        prompt_drive.say(panel, "Nothing was changed. Another saved decision stands against it: “%s”." % against[0]["decision"])
        return True
    use = getattr(panel, "_held_tool_call", None) or prompt_drive._call_tool
    after: dict = {}

    def write():
        result, error = use("houdini_set_parm", call)
        if not error:
            after.update(_after(row))
        return result, error

    def words(_result, error):
        if error:
            return "", "Nothing was set back. %s" % error
        panel._last_edits = [{"op": "set_parm", "node": row["node"], "parm": row["parm"], "value": row["value"]}]
        said = "%s is %s again, as decided. It was %s." % (_what(row), _said(row), _num(row["now"]))
        if after.get("held") is None:
            said = "%s was set to %s. Its value could not be read afterwards, so check it." % (_what(row), _said(row))
        elif not _close(after["held"], row["value"]):
            said = "%s was set to %s, but the node shows %s now. Something else changes it." % (_what(row), _said(row), _num(after["held"]))
        beside = after.get("beside")
        if row["beside"] and beside is not None:
            said += " %s %s %s." % (_title(row["beside"]["key"]), "stayed" if _close(beside, row["beside"]["value"]) else "is", _num(beside))
        if after.get("over"):
            said += "\n\n" + after["over"]
        return said, ""
    return prompt_drive._edit(panel, write, words, values.get("asked") or line, {"changed": [row["node"]]})


def _close(a, b) -> bool:
    from synapse.memory.decision_links import same_value
    return same_value(a, b)


def _after(row) -> dict:
    """What the scene holds after the write. Reading it never undoes or repeats the write."""
    from synapse.panel import prompt_drive

    def look():
        hou = prompt_drive._hou()
        node = hou.node(row["node"])
        parm = node.parm(row["parm"])
        beside = node.parm(row["beside"]["parm"]) if row["beside"] else None
        _bring_up_to_date(hou, node)
        return {"held": parm.eval(), "beside": None if beside is None else beside.eval()}
    try:
        out = _main(look, "restore:read back")
    except Exception:  # noqa: BLE001 -- the reply says that it wasn't read
        logger.warning("the setting was not read back", exc_info=True)
        return {"held": None}
    return {**out, "over": _covered(row, written=True)}


def _bring_up_to_date(hou, node) -> None:
    """The stage on screen, worked out once more, as the viewer does after any edit. Not in manual mode."""
    try:
        shown = node.parent().displayNode()
        if shown is not None and node.type().category().name() == "Lop" and hou.updateModeSetting() == hou.updateMode.AutoUpdate:
            shown.cook(force=False)
    except Exception:  # noqa: BLE001 -- then the check below says that it can't tell
        logger.debug("the displayed stage was not brought up to date", exc_info=True)


#: What a check on the way to the picture can find about a value that was set.
_IN_THE_WAY = ("opinion", "prim", "toggle", "light", "bypass", "typed")


def _covered(row, written: bool = False) -> str:
    """"" or a sentence: something after this node gives the light another value, or the value never gets
    to the picture. It reads only what Houdini holds already (dive/why)."""
    from synapse.panel import prompt_drive

    def look():
        from synapse.dive.facts import Budget
        from synapse.dive.why import why
        from synapse.server.main_thread import quiet_history
        hou = prompt_drive._hou()
        parm = hou.node(row["node"]).parm(row["parm"])
        with quiet_history(hou):
            return why(parm, budget=Budget(seconds=2.0), hou=hou)
    try:
        answer = _main(look, "restore:stage")
    except Exception:  # noqa: BLE001 -- only the remark is left out
        logger.debug("the stage was not read", exc_info=True)
        return "The finished stage could not be read, so look at the picture." if written else ""
    hit = next((c for c in answer.checks if c.state == "found" and c.name in _IN_THE_WAY), None)
    if hit is not None:
        return "%s: %s%s" % ("It won't show in the picture yet" if written else "Good to know before you answer", hit.says, " %s" % hit.fix if hit.fix else "")
    unread = next((c for c in answer.checks if c.name == "opinion" and c.state == "not_checked"), None)
    return "Whether a later node changes it again could not be told: %s" % unread.says if written and unread is not None else ""
