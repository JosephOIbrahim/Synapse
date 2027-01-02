"""What a saved decision replaces, who made it, and which edits go against it.

Everything here is read from words and edits that already exist. Nothing is
guessed: when the words don't say, the answer is empty. Plain Python with no
``hou``, so it runs on any thread.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional

from .models import LinkType, Memory, MemoryTier

# --- who decided -------------------------------------------------------------

_ROLE = (r"(?:(?:art|creative|render|look\s?dev|camera|technical|film|vfx|cg|lighting|lookdev|fx|comp|compositing|"
         r"animation|layout|edit|texture|sequence|surfacing|matchmove|grooming|post|agency|brand|marketing|production|studio|show|"
         r"executive|assistant|environment|modeling|rigging|editorial|colou?r|sound)\s+){0,2}"
         r"(?:client|customer|director|lead|supervisor|sup|producer|agency|editor|artist|dp|"
         r"cinematographer|photographer|designer|animator|compositor|colou?rist|manager|"
         r"coordinator|team|department|studio|production|td|owner)")
_NAME = r"(?-i:[A-Z][a-z]+(?:\s[A-Z][a-z]+)?)"
_WHO = (r"(?P<who>%s\s\([\w /-]{2,30}\)|%s,\s+(?:the|our)\s+%s(?=,)|(?:(?:the|our|their|my)\s+)?%s(?:\s+%s)?|%s)"
        % (_NAME, _NAME, _ROLE, _ROLE, _NAME, _NAME))
_DECIDES = (r"(?:asked\s+(?:for|to|us|that|if)|asks\s+for|wants|wanted|decided|chose|picked|"
            r"selected|approved|rejected|vetoed|locked|overruled|requested|requests|prefers|preferred|insisted|insists|"
            r"signed\s+(?:it\s+|this\s+|that\s+)?off|confirmed|called\s+for|ruled|agreed|demanded|specified|told\s+us|"
            r"said\s+(?:to|yes|no|go)|made\s+the\s+call|went\s+with|settled\s+on)")
_ADVERB = r"(?:\s+(?:also|really|just|finally|then|has|have|had|already|specifically|explicitly|clearly))?"
_WHO_FORMS = [re.compile(form, re.IGNORECASE) for form in (
    r"\b%s,?%s\s+%s\b" % (_WHO, _ADVERB, _DECIDES),
    r"\b(?:requested|approved|chosen|picked|decided|asked\s+for|signed\s+off|specified|wanted)"
    r"\s+by\s+%s" % _WHO,
    r"\b(?:per|at)\s+%s(?:'s\s+(?:request|call|note|direction))\b" % _WHO,
    r"\bper\s+%s\b" % _WHO,
    r"\b%s's\s+(?:new\s+|own\s+|final\s+)?(?:call|decision|request|pick|choice|direction)\b" % _WHO,
)]
#: Capitalised words that open a sentence and are nobody's name.
_NOT_A_NAME = frozenset(
    "we they it this that he she you i nobody everyone someone anyone who shot scene decision "
    "both all none one".split())
_WISH = re.compile(r"\b(?:ask|want|request|prefer|insist|demand)", re.IGNORECASE)
#: "asked for X, but ..." and "wanted X, not used": what was asked is not what was decided.
_BUT = re.compile(r"\A(?:[^.;]|\.(?=\d))*(?:\b(?:but|however|though|although|not)\b|n't\b)", re.IGNORECASE)
#: Said just before, these make it something that has not happened.
_NOT_YET = re.compile(r"(?:\b(?:if|until|unless|once|when|before|whether|in\s+case|not|never|nobody|no)"
                      r"|n't)\s+(?:[a-z]+\s+)?\Z", re.IGNORECASE)


def who_decided(decision: str, reasoning: str = "") -> str:
    """The person or role the saved words say made the decision, as written, or
    "" when they name nobody, or more than one."""
    found: Dict[str, str] = {}
    for text in (decision or "", reasoning or ""):
        for form in _WHO_FORMS:
            for hit in form.finditer(text):
                who = " ".join(hit.group("who").split())
                bare = re.sub(r"\A(?:the|our|their|my)\s+", "", who, flags=re.IGNORECASE)
                if bare.split()[0].lower() in _NOT_A_NAME or (
                        _NOT_YET.search(text[:hit.start()]) 
                        or (_WISH.search(hit.group()) and _BUT.match(text[hit.end():]))):
                    continue
                found.setdefault(bare.lower(), who[0].lower() + who[1:]
                                 if who.split()[0].lower() in ("the", "our", "their", "my") else who)
    return next(iter(found.values())) if len(found) == 1 else ""


# --- which decision it replaces ----------------------------------------------

def replaced_by(new: Memory, earlier: Iterable[Memory]) -> Optional[Memory]:
    """The standing decision ``new`` replaces, or None when no single one is
    clear. Strict, because a wrong link would hide a decision that still
    stands; a missing link only costs a question."""
    from .store import _recall_is_change, _recall_shared_opening

    earlier = list(earlier)
    gone = replaced_ids(earlier)
    holds = [m for m in earlier if m.id != new.id and m.id not in gone and m.tier == new.tier and WITHDRAWN not in (m.tags or ())]
    same_places = [m for m in holds if _same_places(new, m.targets)]
    if len(same_places) == 1:
        return same_places[0]
    words, left = _words(_decision_text(new)), _left_behind(new)
    scored = []
    for m in holds:
        if _other_place(m, new):
            continue
        before = _words(_decision_text(m))
        shared = words & before
        # One of three: the two lines differ in their numbers only; the new
        # line names what it moves away from ("from teal to sand") and the old
        # one holds that on the same subject; or both open on the same subject
        # and the new one says it is a change.
        if _only_numbers_differ(words, before) or (left & before and shared - left) or (
                _recall_is_change(new) and _recall_shared_opening(m, new) >= 3):
            scored.append((len(shared), m))
    if not scored:
        return None
    best = max(score for score, _ in scored)
    top = [m for score, m in scored if score == best]
    return top[0] if len(top) == 1 else None


def _only_numbers_differ(a: set, b: set) -> bool:
    first, second = ({w for w in words if not w[0].isdigit()} for words in (a, b))
    return a != b and first == second and len(first) >= 2


_LEFT_BEHIND = re.compile(
    r"\b(?:(?<!separate )(?<!different )(?<!apart )(?<!away )from|instead\s+of|rather\s+than|replac(?:es|ing|e)|not|no\s+longer|down\s+from|up\s+from)"
    r"\s+(?:the\s+|a\s+|an\s+)?((?:[\w.]+\s*){1,3}?)(?=\s*(?:\bto\b|\bon\b|\bfor\b|\bwith\b|[,;()]|\.\s|\.?\Z))",
    re.IGNORECASE)


def _left_behind(memory: Memory) -> set:
    """The words of what a decision line says it moves away from."""
    return {w for hit in _LEFT_BEHIND.finditer(_decision_text(memory)) for w in _words(hit.group(1))}


def left_for(line: str, old: Memory) -> bool:
    """The line names what it moves away from, and that is in the old decision. "On the lid, not the whole crate"
    names the thing once more, which is no value it leaves."""
    from ..prompts.decision_notes import _ONE
    left = {w for hit in _LEFT_BEHIND.finditer(line) for w in _words(hit.group(1))}
    kept = _words(_LEFT_BEHIND.sub(" ", line)) | set(_ONE)
    return bool(left & _words(_decision_text(old)) - kept)


# "Lower the key to 2" and "Key is 3" are about the same key.
_CHANGE_VERBS = frozenset(
    "one now go use lower raise drop bring push pull switch change swap move increase reduce "
    "bump up down back".split())


def _words(text: str) -> set:
    """Folded subject words, with a number and its unit kept together."""
    from .recall_question import shots
    from .store import _RECALL_FILLER_KEYS, _RECALL_OPENERS, _fold_recall_word
    text = shots(text).lower()
    folded = {_fold_recall_word(w) for w in re.findall(r"\d+(?:\.\d+)?\w*|[^\W\d]\w*", text)}
    return folded - set(_RECALL_FILLER_KEYS) - _RECALL_OPENERS - {
        _fold_recall_word(w) for w in _CHANGE_VERBS}


def replaced_ids(decisions: Iterable[Memory]) -> set:
    """Ids of the decisions that a later one says it replaces."""
    return {link.target_id for m in decisions for link in m.links
            if link.link_type == LinkType.SUPERSEDES}


#: On a record that only says an earlier decision no longer holds.
WITHDRAWN = "withdrawn"


#: Tag on a decision that may replace the one with this id. The artist hasn't said so far.
MAY_REPLACE = "may_replace:"


def unsettled(decisions: Iterable[Memory]) -> List[tuple]:
    """``(newer, older)`` for each two standing decisions of which one may replace the other."""
    decisions = list(decisions)
    now, text = {m.id: m for m in standing(decisions)}, {m.id: _decision_text(m) for m in decisions}
    after = {link.target_id: m.id for m in decisions for link in m.links if link.link_type == LinkType.SUPERSEDES
             and text.get(link.target_id) == text[m.id]}        # the same words saved again, with a setting to guard

    def today(i: str) -> str:
        seen = set()
        while i in after and i not in seen:
            seen.add(i)
            i = after[i]
        return i
    pairs = {(m.id, today(t[len(MAY_REPLACE):])) for m in now.values() for t in m.tags or () if t.startswith(MAY_REPLACE)}
    return [(now[a], now[b]) for a, b in sorted(pairs) if b in now and a != b]


def open_with(decisions: Iterable[Memory], decision_id: str) -> List[str]:
    """Ids of the standing decisions that this one may replace, or that may replace it."""
    return [b.id if a.id == decision_id else a.id for a, b in unsettled(decisions) if decision_id in (a.id, b.id)]


def standing(decisions: Iterable[Memory]) -> List[Memory]:
    """The decisions that nothing replaced or took back, newest first."""
    decisions = list(decisions)
    gone = replaced_ids(decisions)
    return sorted((m for m in decisions if m.id not in gone and WITHDRAWN not in (m.tags or ())),
                  key=lambda m: m.created_at or "", reverse=True)


def _numbers(memory: Memory) -> set:
    return _places(re.split(r"\*\*Reasoning:\*\*", memory.content or "", maxsplit=1)[0])


def _places(line: str) -> set:
    """The numbered shots, cameras and lights that a line names."""
    from .recall_question import shots
    return set(re.findall(r"\b(?:sh|sequence|take|camera|cam|light|version)\s*_?\d+(?!\w*\.\d)\w*",
                          shots(line).lower()))


def _other_place(a: Memory, b: Memory) -> bool:
    """True when the two name different shots, cameras or lights."""
    first, second = _numbers(a), _numbers(b)
    return first != second and bool(first or second)


def _same_places(a: Memory, targets: List[Dict[str, Any]]) -> bool:
    first = {(t["node"], t["parm"]) for t in a.targets if t.get("parm")}
    second = {(t["node"], t["parm"]) for t in targets or () if t.get("parm")}
    return bool(first) and first == second


# --- edits that go against a decision ----------------------------------------

_NODE_EDITS = ("delete", "bypass", "rewire")


def clean_targets(raw: Any) -> List[Dict[str, Any]]:
    """The well-formed entries of a ``targets`` list: a node path, and a
    parameter with its value when one was set. Anything else is left out."""
    out: List[Dict[str, Any]] = []
    for item in raw if isinstance(raw, (list, tuple)) else ():
        node = item.get("node") if isinstance(item, dict) else None
        if not (isinstance(node, str) and node.startswith("/") and len(node) > 1):
            continue
        entry: Dict[str, Any] = {"node": node.rstrip("/")}
        parm, value = item.get("parm"), item.get("value")
        if isinstance(parm, str) and parm:
            entry["parm"] = parm
            for bound in ("low", "high"):
                if isinstance(item.get(bound), (int, float)) and not isinstance(item[bound], bool):
                    entry[bound] = item[bound]
            if isinstance(value, (str, int, float, bool)) or (
                    isinstance(value, (list, tuple))
                    and all(isinstance(v, (str, int, float, bool)) for v in value)):
                entry["value"] = list(value) if isinstance(value, tuple) else value
        elif item.get("whole") is True:
            entry["whole"] = True
        # Set twice in one turn: the last value is the decided one.
        out = [t for t in out if (t["node"], t.get("parm")) != (entry["node"], entry.get("parm"))]
        out.append(entry)
    return out[:64]


def same_value(a: Any, b: Any) -> bool:
    """Numbers within a small tolerance, whether sent as text or not; anything
    else as text."""
    if isinstance(a, (list, tuple)) or isinstance(b, (list, tuple)):
        first = list(a) if isinstance(a, (list, tuple)) else [a]
        second = list(b) if isinstance(b, (list, tuple)) else [b]
        return len(first) == len(second) and all(map(same_value, first, second))
    try:
        x, y = float(a), float(b)
    except (TypeError, ValueError, OverflowError):
        return str(a).strip() == str(b).strip()
    return x == y or abs(x - y) <= 1e-5 * max(1.0, abs(x), abs(y))


def stands(target: Dict[str, Any], value: Any) -> bool:
    """``value`` keeps to what was decided: the value itself, or its limits."""
    if "low" not in target and "high" not in target:
        return "value" not in target or same_value(target["value"], value)
    for one in value if isinstance(value, (list, tuple)) else [value]:
        try:
            number = float(one)
        except (TypeError, ValueError, OverflowError):
            return False                # an expression can go anywhere
        slack = 1e-5 * max(1.0, abs(number))
        if not (target.get("low", number) - slack <= number <= target.get("high", number) + slack):
            return False
    return True


def in_words(target: Dict[str, Any]) -> Any:
    """The decided value, or its limits as they are said."""
    low, high = target.get("low"), target.get("high")
    if low is not None and high is not None:
        return "%g to %g" % (low, high)
    if high is not None:
        return "at most %g" % high
    return "at least %g" % low if low is not None else target.get("value")


_COMPONENTS = ("xyzw", "rgba", "1234")


def _asked_value(decided_parm: str, edit: Dict[str, Any]) -> Optional[tuple]:
    """(whole decided parameter?, value asked for) when ``edit`` sets the
    decided parameter, one component of it, or the tuple it belongs to."""
    parm, value = edit.get("parm"), edit.get("value")
    if parm == decided_parm:
        return None, value
    for letters in _COMPONENTS:
        for i, letter in enumerate(letters):
            if decided_parm == "%s%s" % (parm, letter):  # tx decided, t asked
                return (None, value[i]) if isinstance(value, (list, tuple)) and i < len(value) else None
            if parm == "%s%s" % (decided_parm, letter):  # t decided, tx asked
                return i, value
    return None


def _plain(name: Any) -> str:
    """A parameter's name without USD's encoding."""
    name = str(name or "").lower().replace("inputs:", "")
    usd = re.fullmatch(r"xn__(?:inputs)?(\w+?)_[a-z0-9]{2,4}", name)
    return usd.group(1) if usd else name


#: Both say how bright a light is, so one of them can undo what was decided about the other.
_EXPOSURE = frozenset(("exposure", "light_exposure"))
_INTENSITY = frozenset(("intensity", "light_intensity"))


def beside_exposure(edit: Dict[str, Any]) -> bool:
    """This write changes a light's Intensity, or switches it off, on a light that is there. ``was`` is
    today's value (server/decided_nodes.py): writing the same one again changes nothing, except as a key."""
    name = _plain(edit.get("parm"))
    if edit.get("gone"):
        return False
    if name == "intensity_control":
        return str(edit.get("value")).strip().lower() in ("none", "block") and edit.get("value") != edit.get("was")
    return name in _INTENSITY and not ("was" in edit and not edit.get("key") and same_value(edit["was"], edit.get("value")))


def conflicts(decisions: Iterable[Memory], edits: Any) -> List[Dict[str, Any]]:
    """The standing decisions that ``edits`` would go against, newest first.

    A value conflicts only with the newest decision about that very parameter,
    and only when it differs or passes the limit. A node that was decided as a whole
    conflicts with every setting on it. Deleting, bypassing or rewiring a node conflicts
    with every standing decision linked to it; a delete also reaches the nodes
    inside it. ``names`` on an edit lists every path its node was decided under
    (server/decided_nodes.py). A rewire with a ``parm`` is about that input: it
    conflicts only with a decision about the wire. A write to a light's Intensity
    conflicts with what was decided about its Exposure (``beside``), unless its Intensity
    was decided as well. Every other edit is harmless, and so is a decision with no link."""
    linked = [m for m in decisions if m.targets]
    if not linked or not isinstance(edits, (list, tuple)):
        return []
    gone = replaced_ids(decisions)
    linked = sorted((m for m in linked if m.id not in gone),
                    key=lambda m: m.created_at or "", reverse=True)
    out: List[Dict[str, Any]] = []
    seen = set()
    for edit in edits:
        node = edit.get("node") if isinstance(edit, dict) else None
        if not isinstance(node, str) or not node:
            continue
        node, op, parm = node.rstrip("/"), edit.get("op"), edit.get("parm")
        known = {n.rstrip("/") for n in edit.get("names") or () if isinstance(n, str)} | {node}
        settled = set()
        beside = op == "set_parm" and beside_exposure(edit) and not any(
            t["node"] in known and _plain(t.get("parm")) in _INTENSITY for m in linked for t in m.targets)
        for m in linked:
            for t in m.targets:
                if op == "set_parm":
                    name = t.get("parm")
                    if t.get("whole") and parm and (t["node"] in known or any(n.startswith(t["node"] + "/") for n in known)):
                        if parm in settled or (m.id, node, parm) in seen:
                            continue        # a newer decision about this very setting allows it
                        seen.add((m.id, node, parm))
                        out.append(_row(m, t, edit, op, node))
                        continue
                    if t["node"] not in known or not parm or not name or name in settled:
                        continue
                    if beside and _plain(name) in _EXPOSURE:
                        beside = False      # the newest decision about it speaks for all
                        out.append({**_row(m, t, edit, op, node), "beside": parm, "was": edit.get("was")})
                        continue
                    asked = _asked_value(name, edit)
                    if asked is None:
                        continue
                    settled.add(name)  # an older decision on this parameter no longer stands
                    part, value = asked
                    whole = t.get("value")
                    if part is not None and isinstance(whole, (list, tuple)) and part < len(whole):
                        whole = whole[part]
                    if stands({**t, "value": whole} if "value" in t else t, value):
                        continue
                elif op == "rewire" and parm:
                    if t["node"] not in known or t.get("parm") != parm or parm in settled:
                        continue
                    settled.add(parm)
                    if t.get("value") in (edit.get("values") or [edit.get("value")]):
                        continue
                elif op in _NODE_EDITS:
                    if t["node"] not in known and not (
                            op == "delete" and t["node"].startswith(node + "/")):
                        continue
                    if (m.id, node, op) in seen:
                        continue
                    seen.add((m.id, node, op))
                else:
                    continue
                out.append(_row(m, t, edit, op, node))
    return out


def kept_by(decisions: Iterable[Memory], edits: Any) -> List[str]:
    """The decisions that ``edits`` set back to their value, in their own words. Every edit has to give the very
    value that the newest decision about that parameter holds, or there are none. A limit holds no value.
    Only what the artist typed counts, and only while nothing puts it in doubt (:func:`_doubted`)."""
    decisions = list(decisions)
    now = standing(decisions)
    linked = [m for m in now if m.targets]
    open_ = {m.id for pair in unsettled(decisions) for m in pair}
    out: List[str] = []
    for edit in edits if isinstance(edits, (list, tuple)) else ():
        node = edit.get("node") if isinstance(edit, dict) and edit.get("op") == "set_parm" else None
        if not isinstance(node, str) or not node or not edit.get("parm"):
            return []
        known = {n.rstrip("/") for n in edit.get("names") or () if isinstance(n, str)} | {node.rstrip("/")}
        about = next(((m, t, asked) for m in linked for t in m.targets if t["node"] in known and t.get("parm")
                      for asked in (_asked_value(t["parm"], edit),) if asked is not None), None)
        if about is None:
            return []
        m, t, (part, value) = about
        if part is not None or "value" not in t or "low" in t or "high" in t or not same_value(t["value"], value):
            return []
        if m.source != "user" or m.id in open_ or _doubted(m, now, t["node"]):
            return []
        out.append(_decision_text(m))
    return out


_ANY_LIGHT = re.compile(r"\b(?:lights?|lighting|everything|exposures?|brightness|levels?|stops?|brighter|darker|dimmer)\b", re.I)


def _doubted(m: Memory, now: List[Memory], node: str) -> bool:
    """A decision made since (``now``, newest first) guards nothing and can be about this light: it names it, or
    speaks of lights or their level without a name. "The key drops 2 stops" says that its value is over, not where it is."""
    from ..prompts.decision_uses import names_in
    general = {"light", "exposure", "intensity", "level", "stop", "brightness", "everything"}
    lamps = {"key", "fill", "rim", "back", "kicker", "bounce", "dome", "sun", "sky", "practical", "ambient"}
    ours = (names_in(node.rstrip("/").rsplit("/", 1)[-1]) | names_in(_decision_text(m)) & lamps) - general
    for later in now[:next(i for i, d in enumerate(now) if d.id == m.id)]:
        if later.targets:
            continue                            # what it guards is known, and it isn't this setting
        text = _decision_text(later)
        named = names_in(text)
        if named & ours or (_ANY_LIGHT.search(text) and not named & lamps):
            return True
    return False


def _origin(m: Memory) -> Dict[str, Any]:
    """Which scene it was made in, for a decision that holds in others too."""
    return {"scope": "project", "file": m.hip_file} if m.tier == MemoryTier.SHOW and m.hip_file else {}


def _row(m: Memory, t: Dict[str, Any], edit: Dict[str, Any], op: Any, node: str) -> Dict[str, Any]:
    return {
        "id": m.id, "decision": _decision_text(m), "reasoning": m.reasoning,
        "date": m.created_at, "decided_by": m.decided_by, "op": op, **_origin(m),
        "node": t["node"], "parm": t.get("parm") or (edit.get("parm") if op == "set_parm" else "") or "",
        **({"on": edit.get("on") or node, "now": node} if "names" in edit else {}),
        **({"whole": True} if t.get("whole") else {}),
        "decided": in_words(t), "asked": edit.get("value")}


def _decision_text(memory: Memory) -> str:
    line = re.split(r"\*\*Reasoning:\*\*", memory.content or "", maxsplit=1)[0]
    return " ".join(re.sub(r"\A\s*\*\*Decision:\*\*", "", line).split())
