"""What the last request changed, with the values from before, for the artist's next line.

"Not that one, the other" asks for the first change to be put back. The change list under a
reply says what each setting was, but no model is sent that list (history_view: a small model
copies it under replies of its own). So the values go with the artist's next message instead.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Tuple

from synapse.panel import history_view

SHOWN = 6
_VALUE_CHARS = 80
_CHANGE = re.compile(r"^- Parameter on `?(/[^\s`]*?)`?: `?([\w.:]+) is (.*), was (.*?)`?$")
_DEFAULT = "at its default"


def _blocks(message: Any) -> List[dict]:
    content = message.get("content") if isinstance(message, dict) else None
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _last_turn(messages) -> List[dict]:
    """The messages since the request before the newest one."""
    turn: List[dict] = []
    for message in reversed(messages[:-1]):
        if history_view._is_typed(message):
            break
        turn.insert(0, message)
    return turn


def _results(value: Any) -> Iterable[Tuple[str, Dict[str, Any]]]:
    """``(node, {parm: value before})`` of every write in a tool's reply, a batch's steps too."""
    if isinstance(value, list):
        for item in value:
            yield from _results(item)
    elif isinstance(value, dict):
        before, node, parm = value.get("value_before"), value.get("node"), value.get("parm")
        if isinstance(node, str) and "value_before" in value:
            if isinstance(before, dict):
                yield node, before
            elif isinstance(parm, str):
                yield node, {parm: before}
        else:
            for item in value.values():
                yield from _results(item)


def _known(turn) -> Dict[Tuple[str, str], Any]:
    """The value each setting had before the turn's first write to it."""
    known: Dict[Tuple[str, str], Any] = {}
    for message in turn:
        for block in _blocks(message):
            if block.get("type") != "tool_result":
                continue
            content = block.get("content")
            texts = [content] if isinstance(content, str) else [
                p.get("text") for p in content or () if isinstance(p, dict)]
            for text in texts:
                try:
                    data = json.loads(text or "")
                except (ValueError, TypeError):
                    continue
                for node, values in _results(data):
                    for parm, value in values.items():
                        known.setdefault((node, parm), value)
    return known


def _listed(turn) -> List[Tuple[str, str, str, str]]:
    """``(node, parm, now, before)`` from the turn's change list."""
    found = []
    for message in turn:
        for block in _blocks(message):
            text = block.get("text")
            if not isinstance(text, str) or history_view._neutral_text(
                    text, block.get(history_view.ENDING_KEY)) != history_view.TURN_TEXT:
                continue
            found += [m.groups() for m in map(_CHANGE.match, text.splitlines()) if m]
    return found


def _short(value: Any) -> str:
    text = " ".join((value if isinstance(value, str) else json.dumps(value, default=str)).split())
    return text if len(text) <= _VALUE_CHARS else text[:_VALUE_CHARS - 1] + "…"


def line(messages) -> str:
    """The sentence for the newest message, or "" when the request before it changed no setting."""
    if not isinstance(messages, list) or len(messages) < 2 or not history_view._is_typed(messages[-1]):
        return ""
    from synapse.panel import other_one
    newest = messages[-1].get("content")
    newest = newest if isinstance(newest, str) else ""
    if other_one.TOOK in newest.partition("\n")[0]:
        return ""                               # these values are the scene's again
    turn = _last_turn(messages)
    changes = _listed(turn)
    if not changes:
        return ""
    known = _known(turn)
    said = []
    for node, parm, now, before in changes[:SHOWN]:
        if before == _DEFAULT and (node, parm) in known:
            before = _short(known[node, parm])
        said.append("%s %s is %s, before %s" % (node, parm, now.strip('"'), before.strip('"')))
    if len(changes) > SHOWN:
        said.append("and %d more" % (len(changes) - SHOWN))
    wrong_one = other_one.advice(newest)
    return "Changed by the request before this one: " + ", ".join(said) + (". " + wrong_one if wrong_one else "")
