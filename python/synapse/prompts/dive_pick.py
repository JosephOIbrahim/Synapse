"""A question the reader can't place, put to the local model as one small choice.

The model picks one of the four questions of ``dive``, or none, and copies the words that name the
node and the setting. It never sees the scene and never writes the answer. Every name it copies has
to be in the line and in the scene, else the line goes to the chat as before; a name that fits two
nodes is asked about. What comes out can only be read: an order never gets here, and a cook still
needs a yes. No Qt, no hou, no network: the caller sends ``request``.
"""
from __future__ import annotations

import os
import re
from typing import Any

from synapse.scene_recipes.names import NODE

from . import dive, dive_plain
from .world import World

NONE = "none"
PICKS = {"trace": dive.TRACE, "why": dive.WHY, "reach": dive.REACH, "model": dive.MODEL}
SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["question", "node", "what"],
    "properties": {"question": {"type": "string", "enum": [*PICKS, NONE]},
                   "node": {"type": ["string", "null"]}, "what": {"type": ["string", "null"]}},
}
_SYSTEM = """You sort one line that an artist typed in Houdini. Answer with JSON only.
question:
- trace: where a value comes from or who sets it (a color, an attribute, a setting, a material, a light's exposure).
- why: the artist changed something and it doesn't show, or a node or setting has no effect.
- reach: what a node or setting affects, what uses it, what would break without it.
- model: whether an ONNX or machine learning model file fits its node, or what it expects.
- none: anything else. Use none for a request to make, change, fix or delete something, for how-to and general questions, for error messages, speed and renders, and when you are not sure.
node: the words in the line that name the node asked about, copied exactly, or null when the line says "this", "it", "here" or names none. A node only mentioned in passing is not the one.
what: the words that name the setting or value, copied exactly, or null.
Examples:
"the tint on wall3 is doing jack" {"question":"why","node":"wall3","what":"tint"}
"Cd at OUT, who's behind that" {"question":"trace","node":"OUT","what":"Cd"}
"can i kill ctrl_rig without wrecking anything" {"question":"reach","node":"ctrl_rig","what":null}
"make wall3 redder" {"question":"none","node":null,"what":null}"""

_LONGEST, _MOST_WORDS = 260, 45
_ASKS = re.compile(r"\?|\b(?:what|whats|who|whos|whose|which|where|wheres|why|how come|how is|how did|does|do|did|is|are|was|has|any|anything|something|"
                   r"nothing|trace|follow|impact|dependencies|blast radius|no idea|wondering|curious|weird|strange|cant tell|not sure|origin|source|downstream|upstream)\b")
#: No node can tell: the program itself, a render, a price, a person.
_NOT_THE_SCENE = re.compile(r"\b(?:(?:are|were|would|will) you|possible for you|do you (?!know|see)|what do you|your|yourself|hello|hi|hey there|thanks|thank|cheers|weather|houdini version|license|licence|error (?:message|code)|"
                            r"traceback|crash\w*|slow|speed|faster|minutes|hours|price|tutorial|docs?|plugin|update available|undo|save)\b")

#: "Kill the noise on box1?", "why dont you delete wall3": an order, however it ends.
_DO_IT = re.compile(r"(?:(?:please|pls|now|then|ok|okay|alright|actually|and|just|hey|yo|maybe|go ahead and|why (?:dont|not)(?: you| we)?) )*"
                    r"(?:nuke|kill|delete|remove|drop|ditch|lose|clean|wipe|get rid of|dim|brighten|darken|lighten|soften|sharpen|smooth|boost)\b"
                    r"|\S+ \w+er$")


def enabled() -> bool:
    """Off until it has been measured in Houdini with the local model. ``SYNAPSE_DIVE_PICK=1`` switches it on."""
    return os.environ.get("SYNAPSE_DIVE_PICK", "0").strip() == "1"


def worth(line: str) -> bool:
    """Whether the words could be a question about the scene. An order, a lesson and small talk pay no wait."""
    if not line or "\n" in line.strip() or len(line) > _LONGEST or len(line.split()) > _MOST_WORDS or len(line.split()) < 2:
        return False
    if re.search(r"[{};`]", line) or re.match(r"\s*/\w+(?:\s|$)", line) or dive_plain._two_jobs(line):
        return False
    text = dive_plain.flat(line)
    if _DO_IT.match(text) and not re.search(r"\b(?:what|whats|who|which|anything|something|break|breaks|safe|nothing|not|never|isnt|doesnt|why(?! (?:dont|not)\b))\b", text):
        return False
    if dive_plain._ruled_out(text) or _NOT_THE_SCENE.search(dive_plain._INFORM.sub("", text)):
        return False
    return bool("?" in line or _ASKS.search(text) or dive_plain._NULL.search(text) or dive_plain._STILL.search(text))


def has_subject(line: str, world: World) -> bool:
    """A question needs something to be about: the one selected node, or a node the line names."""
    return len(world.selection) == 1 or bool(dive_plain.nodes_in(line, world))


def request(line: str) -> tuple[str, str, dict]:
    """``(system, line, schema)`` for one answer of about 30 tokens."""
    return _SYSTEM, " ".join(line.split()), SCHEMA


_POINTS = re.compile(r"(?:this|that|it|here|selected|the selected (?:node|one)|this (?:node|one|light|null|wrangle|shader|slider|setting))\Z", re.I)


#: A word spelled like a node: a path, or a name that ends in a number.
_NAMES_ONE = re.compile(r"(?:^|\s)/\w+/\w|\b(?!(?:frame|rgb|take|usd)\d)[A-Za-z][A-Za-z_]{2,}\d+\b", re.I)


def _copied(said: Any, line: str) -> "str | None":
    """The words as they stand in the line, "" for none. None: they aren't in it."""
    if said is None or isinstance(said, str) and (not said.strip() or _POINTS.match(said.strip())):
        return ""
    if not isinstance(said, str):
        return None
    words = r"\s+".join(re.escape(w) for w in said.strip().strip("\"'?!.,").split())
    found = re.search(r"(?<!\w)%s(?!\w)" % words, line, re.I) if words else None
    return found.group() if found else None


def _nodes(said: str, line: str, world: World) -> tuple[str, ...]:
    """The nodes the copied words name: as the line names them, or by the exact name or path."""
    spot = re.search(r"(?<!\w)%s(?!\w)" % re.escape(said), line, re.I)
    if spot:
        met = [paths for start, end, paths in dive_plain.nodes_in(line, world) if start < spot.end() and spot.start() < end]
        if met:                                     # "color1 and color2": both, so it is asked which
            return tuple(dict.fromkeys(p for paths in met for p in paths))
    bare = re.sub(r"^(?:the|my|this|that|our)\s+|\s+(?:node|sop|lop|light|null)$", "", said, flags=re.I)
    return dive.named(bare, world)[0] or tuple(p for _a, _b, fits in dive_plain.nodes_in("the %s node" % bare, world) for p in fits)


#: After a node's name nobody says these. "Half the points" and "half of it" name no node.
_GONE = r"(?:vanish\w*|disappear\w*|went|goes|gone|died|dies|broke|breaks|(?:was|were|is|got|gets) (?:gone|deleted|removed|missing|bypassed|off))"
#: What is said around a thing the line is about. "Not warm" and "nothing rough" only describe.
_BEFORE_A_NAME = re.compile(r"\b(?:if|when|once|without|on|miss|misses|missed|kill\w*|delet\w+|remov\w+|los(?:e|es|ing)|lost|bypass\w*|touch\w*|nuk\w+|ditch\w*|"
                            r"break\w*|axe|axed|yank\w*|disconnect\w*|unplug\w*)\s+\Z", re.I)
_AFTER_A_NAME = re.compile(r"\s+%s\b" % _GONE, re.I)
_NOT_AFTER_A_NAME = re.compile(r"\s+(?:the|a|an|of|my|our|this|that|these|those|its|as)\b", re.I)


def _by_name_alone(line: str, world: World) -> tuple[str, ...]:
    """The nodes a plain word names with nothing beside it that says "node": "if half vanished"."""
    names: dict = {}
    for k in world.things:
        if k.kind == NODE:
            names.setdefault(k.path.rpartition("/")[2].lower(), []).append(k.path)
    here = set().union(*(world.panes.get(p, frozenset()) | {dive_plain.spelled(c) for c in world.carries.get(p, ())} for p in world.selection))
    said = [m.group().lower() for m in re.finditer(r"(?<![\w/])[A-Za-z_]\w*(?![\w/])", line)
            if (_BEFORE_A_NAME.search(line[:m.start()]) or _AFTER_A_NAME.match(line[m.end():])) and not _NOT_AFTER_A_NAME.match(line[m.end():])]
    return tuple(dict.fromkeys(p for word in said if word not in here and not dive_plain.never_a_name(word) and not dive._value(word) for p in names.get(word, ())))


def reading(answer: Any, line: str, world: World) -> "dive.Found | None":
    """The model's pick, as far as the line and the scene bear it out. None: for the chat."""
    if not isinstance(answer, dict) or not isinstance(answer.get("question"), str) or answer["question"] not in PICKS:
        return None
    action = PICKS[answer["question"]]
    if action == dive.REACH and dive_plain.asks_a_measure(line):
        return None
    at, what = _copied(answer.get("node"), line), _copied(answer.get("what"), line)
    if at is None or what is None:
        return None                                 # it made a name up, so the pick isn't trusted either
    there = dive_plain.placed(line, world)
    if there is None:
        return None
    if there != line:                               # "the lift in rig_a": one node, whichever word was picked
        spot = next((w for w in there.split() if w.startswith("/")), "").strip("?!.,;:")
        at, line = at if at and _copied(at, there) else spot, there
    fits = _nodes(at, line, world) if at else ()
    if at and not fits:
        return None
    if not at and not dive_plain.nodes_in(line, world) and any(
            word.strip() != what and word.lower() not in {c.lower() for p in world.selection for c in world.carries.get(p, ())} for word in _NAMES_ONE.findall(line)):
        return None                                 # "pyrosolver1", which isn't here: the selected node isn't meant
    if not at and any(not set(paths) & set(world.selection) for _a, _b, paths in dive_plain.nodes_in(line, world)):
        return None                                 # the line names another node than the selected one
    met = dive_plain.nodes_in(line, world)
    about = dive_plain.part_of(line, met)
    if met and not about:
        return None                                 # "the lift node inside rig_a", and no lift is known
    if fits and any(set(fits) & set(paths) for _a, _b, paths in met):
        meant = tuple(dict.fromkeys(p for _a, _b, paths in about for p in paths))
        fits = tuple(p for p in fits if p in meant) or meant    # the lift in there, also when it picked where the lift is
    if not at and not met:
        alone = _by_name_alone(line, world)
        if alone and not set(alone) & set(world.selection):
            fits = alone                            # a node that is named wins over the selected one
    if at and what and (what.lower() in at.lower() or at.lower() in what.lower()):
        what = ""                                   # one word can't be both
    if action == dive.MODEL:
        found = dive_plain._model(line, world) if dive_plain._ONNX.search(line) or not at else None
        if found:
            return dive.Found(action, {"node": found.node or "/", **({"what": found.what} if found.what else {})})
        ours = tuple(p for p in fits or world.selection if any(k.path == p and k.kind == NODE and dive_plain._ML_TYPE.search(k.type) for k in world.things))
        return dive.Found(action, {"node": ours[0]}) if len(ours) == 1 else None
    if not fits and len(world.selection) != 1:
        return None
    several = len({p.rpartition("/")[2].lower() for p in fits}) > 1
    node = "" if several else dive._meant(fits, world, action) if fits else world.selection[0]
    values: dict = {}
    if what:
        home = node or fits[0]
        thing = dive_plain.thing_in(what, (), world.panes.get(home, frozenset()), world.carries.get(home, ()), dive._value)
        if thing and action == dive.TRACE:
            setting = thing[3] and (not thing[4] or len(thing[2].split()) > 1)
            values["what"] = thing[2] if setting else thing[4]
            if setting:
                values["setting"] = True
        elif thing and thing[3]:
            values["what"] = thing[2]
        elif action == dive.TRACE and re.fullmatch(r"@?[A-Za-z_]\w*", what) and what.lower() not in dive_plain._SMALL and not dive._is_plain_word(what):
            values["what"] = what.lstrip("@")       # an attribute: the read says so when there is none
        else:
            return None                             # "the sky" is no setting here, and nothing else was named
    if action == dive.TRACE and "what" not in values:
        return None
    if node:
        return dive.Found(action, {**values, "node": node})
    return dive.Found(action, values, "node", tuple(fits)[:9])


def words(action: str, values: dict) -> str:
    """The question as it was understood, for the top of the card."""
    node, what = str(values.get("node") or "the scene"), str(values.get("what") or "")
    if action == dive.TRACE:
        return "Where does %s on %s come from?" % (what or "this", node)
    if action == dive.WHY:
        return "Why does %s have no visible effect?" % ("%s on %s" % (what, node) if what else node)
    if action == dive.REACH:
        return "What does %s reach?" % ("%s on %s" % (what, node) if what else node)
    if action == dive.MODEL:
        place = "this scene" if node == "/" else node
        return {"scene": "Which model files does this scene use?", "expects": "What does the model on %s expect?" % place}.get(what, "Does the model fit %s?" % (
            "its node" if node == "/" else node))
    return ""


__all__ = ["NONE", "PICKS", "SCHEMA", "enabled", "has_subject", "reading", "request", "words", "worth"]
