"""A question about how much is in the scene goes to the model with the finished count beside it.

A small model works such a number out from the settings of the node that makes the points, and leaves out what a later
node takes away. So SYNAPSE counts before it answers (server/scene_count.py). What can't be counted is said to be so,
and a reply that gives another number all the same gets a line under it with what was counted.
"""
from __future__ import annotations

import re

SECONDS = 8.0
HEAD = ("SYNAPSE counted the finished scene for this question. Every step is in these numbers, also what later nodes take away. "
        "Answer from them, and work no number out from a node's settings")
CANNOT = ("SYNAPSE tried to count the finished scene for this question and could not. Tell the artist that the number can't be "
          "read yet, why, and the step that gets it. Give no number worked out from a node's settings, not even as an estimate")
_CONTEXT = re.compile(r"\A\[Context: [^\]\n]*\]\n")
_AMOUNT = re.compile(r"\b(?:how\s+many|howmany|how\s+much|how\s+heavy|how\s+dense|number\s+of|amount\s+of|total|totals|tally|counts?|"
                     r"(?:poly|point|prim|face|vert|tri|light|instance)[\s-]*counts?)\b|#\s*(?:of\b)?", re.I)
#: These ask for a number of anything, "trees" and "fence posts" too: a scene has its own things.
_OF_ANYTHING = re.compile(r"\bhow\s*many\b|\b(?:number|quantity|amount|tally|count)\s+of\s+\w|\bcount\s+(?:up\s+)?(?:the|all|my|our|these|those|every)\s+\w|"
                          r"\b(?:the|a|final|current|total)\s+(?:\w+\s+)?\w+[\s-]counts?\b|"
                          r"\b(?:are\s+there|is\s+there|do\s+(?:we|i)\s+(?:still\s+)?have|have\s+(?:we|i)\s+(?:still\s+)?got)\b.*\b(?:more|less|fewer|at\s+least|at\s+most|over|under|exactly|\d+)\b", re.I)
#: "Is it over a million points", "more than 20 lights left": a comparison asks for the number too.
_COMPARES = re.compile(r"\b(?:over|under|above|below|more|less|fewer|at\s+least|at\s+most|still|exactly|only|enough|any(?:thing)?|left|remain\w*|"
                       r"survive[sd]?|both|all|same|really|actually|end(?:s|ed)?\s+up|between|within|exceed\w*|are\s+there|do\s+(?:we|i)\s+have)\b|\d", re.I)
_THINGS = (r"(?:points?|pts?|poly(?:gon)?s?|prim(?:itive)?s?|faces?|quads?|tri(?:angle)?s?|vert(?:ex|ices|s)?|pieces?|copy|copies|instances?|"
           r"packed|curves?|strands?|hairs?|mesh(?:es)?|geo(?:metry)?|objects?|lights?|lamps?|cam(?:era)?s?|materials?|mats|shaders?|"
           r"volumes?|voxels?|agents?)")
_THING = re.compile(r"\b" + _THINGS + r"\b", re.I)
#: "Points on the rock after the blast?", with no word for the amount.
_BARE = re.compile(r"\A\W*(?:the\s+|final\s+|finished\s+|current\s+|total\s+|remaining\s+)*" + _THINGS + r"\s+(?:on|in|at|of|after|left|remaining|now|total|for)\b", re.I)
#: Words for what a mesh is made of, or for something counted by name. Any other thing, a crate or a post, is a piece.
_PARTS = re.compile(r"\b" + _THINGS.replace("copy|copies|instances?|", "").replace("mesh(?:es)?|geo(?:metry)?|objects?|", "") + r"\b", re.I)
_PIECES = re.compile(r"(\d[\d,]*) separate connected pieces\b")
_NOT = re.compile(
    # A setting that holds a number, a time, a node, or how a thing is done
    r"\bhow\s+(?:many|much)\s+(?:\w+\s+){0,2}?(?:samples?|frames?|seconds?|minutes?|hours?|days?|times?|nodes?|sops|lops|steps?|iterations?|"
    r"substeps?|bounces?|threads?|cores?|gpus?|licen[cs]es?|versions?|takes?|inputs?|outputs?|parms?|parameters?|settings?|pixels?|"
    r"memory|ram|vram|space|disk|longer|time|stops?|degrees?|units?|met(?:er|re)s?|centimet(?:er|re)s?|cm|mm|percent|decisions?|rules?|undos?|files?|errors?|warnings?|fps|rows?|col(?:umn)?s?|people|exposure|intensity|light\s+is|brighter|darker|slower|faster|noise)\b"
    r"|\b(?:sample|frame|node|iteration|bounce|substep|pixel|force\s+total)[\s-]*(?:counts?|totals?)\b|\bnumber\s+of\s+(?:\w+\s+)?(?:samples|frames|nodes|bounces|iterations|substeps)\b"
    r"|\bhow\s+(?:do|can|could|would|should|to)\s+(?:i|we|you|one)?\b|\b(?:why|how\s+come|which\s+node|what\s+node|what\s+(?:sets|controls|drives)|where\s+(?:do|is|does|can|are))\b"
    r"|\bhow\s+many\b.*\b(?:(?:is|are)\s+(?:each|every|one|an?)\b.*\bmade\b|(?:can|could|would|will)\s+fit\b|per\s+\w+)"
    r"|\bcounts?\s+as\b|\b(?:in\s+general|generally|(?:easiest|best|quickest|fastest)\s+way|a\s+way\s+to)\b"
    r"|\b(?:set\s+to|setting|parm|parameter|slider|seed|default)\b", re.I)
_NOUN = re.compile(r"\A\W*(?:point|light|key|frame|instance|scatter|group|name|copy|mesh|need|want|check|count|cache|tally|number|material|total)\b", re.I)
_LEAD = re.compile(r"\A\W*(?:(?:(?:can|could|would|will) you (?:please |just |quickly )?|please|pls|plz|hey|hi|yo|ok|okay|so|and|quick (?:one|q|question)|(?:i|we)\s+(?:just\s+)?(?:need|want)|need|"
                   r"give me|gimme|get me|remind me|tell me|show me|check|to know|let me know|just)\b\W*)+", re.I)
#: "How many crates": the word for what is asked. "How many of them" has none.
_ASKED_FOR = re.compile(r"\b(?:how\s*many|(?:number|quantity|amount|tally|count)\s+of)\s+(?!(?:of|are|is|do|did|does|have|has|did|in|on|we|i|left|there|more|the|these|those|them|it|things?|pieces?)\b)([a-z][\w-]*)", re.I)
_NUMBER = re.compile(r"(?<![\w./])\d[\d,\u202f]*(?:\.\d+)?(?![\w/])")


def _text(request) -> str:
    return _CONTEXT.sub("", request or "").strip()


def asks(request) -> bool:
    """Whether the line asks how much there is. Counting for one that doesn't costs a moment and changes nothing,
    so this is wide; an order is never one."""
    from synapse.panel.read_first import _ORDERS, _STARTS, wants_a_reading
    text = _text(request)
    if not text or _NOT.search(text):
        return False
    bare = _LEAD.sub("", text)
    if _STARTS.match(bare) and not _NOUN.match(bare) or _ORDERS.search(bare) and not _AMOUNT.search(bare):
        return False
    if _OF_ANYTHING.search(text):
        return True
    if not _THING.search(text):
        return bool(re.search(r"\b(?:poly|point|prim|face|vert|tri|light|instance)count\b|\bhow\s+heavy\b", text, re.I))
    if _AMOUNT.search(text) or _BARE.match(bare):
        return True
    return wants_a_reading(text) and bool(_COMPARES.search(text))


def prepare(worker) -> None:
    """Before the first round: what the finished scene holds, or that it can't be told."""
    from synapse.panel.history_view import with_scene_line
    from synapse.panel.named_node import _look
    from synapse.server import scene_count
    request, network = worker._asked(), getattr(worker, "_open_network", "")
    worker._counted = None
    if not network or not asks(request):
        return
    found = _look(lambda hou: scene_count.count(hou, _text(request), network), SECONDS, "panel:counted")
    if found is None or not found.lines and not found.missing:
        return
    worker._counted = found
    worker._system = with_scene_line(worker._system, line(found, _pieces(request, found)))


def _pieces(request, found) -> str:
    """"38" when the line asks for a number of crates and the result shown is 38 separate pieces, else "". That is
    close to the number of crates, and no more: a ground plane merged in is a piece as well."""
    text = _text(request)
    held = _PIECES.search(found.lines[0]) if found.lines else None
    return held.group(1) if held and _OF_ANYTHING.search(text) and not _PARTS.search(text) else ""


def line(found, pieces: str = "") -> str:
    if not found.lines:
        return "%s: %s" % (CANNOT, "; ".join(found.missing))
    own = (" The things the artist asks for are made of points and primitives, so neither of those is their number. The closest count is the separate pieces, %s, "
           "where a ground plane or a loose part is a piece too: say it as pieces" % pieces if pieces else "")
    return "%s: %s%s%s" % (HEAD, ". ".join(found.lines), "." + own if own else "",
                         ". Not counted, so give no number for it: %s" % "; ".join(found.missing) if found.missing else "")


def _numbers(text) -> set:
    return {float(re.sub(r"[,\u202f]", "", n)) for n in _NUMBER.findall(text or "")}


def note(worker, reply) -> str:
    """What was counted, under a reply that gives numbers and none of the counted ones."""
    found = getattr(worker, "_counted", None)
    if found is None or not _OF_ANYTHING.search(_text(worker._asked())) and not (
            _AMOUNT.search(_text(worker._asked())) and _THING.search(_text(worker._asked()))):
        return ""                       # a wide net caught it: the reply may be about another number
    # A path, a list's number and "play to frame 24" count nothing
    paths = re.compile(r"/[\w/.-]+|^\s*\d+[.)]\s|\bframes?\s+\d+(?:\s*(?:-|to|through)\s*\d+)?", re.M | re.I)
    given = _numbers(paths.sub(" ", reply)) - _numbers(paths.sub(" ", _text(worker._asked())))
    pieces = _pieces(worker._asked(), found)
    if pieces and given & _numbers(_PIECES.sub("", found.lines[0])) and not given & _numbers(pieces):
        # 228 crates, when that is the number of their faces
        return "\n\nCheck: a number above is that of points or primitives, not of separate things. What the finished scene holds, counted by SYNAPSE: %s." % found.lines[0]
    if pieces and given & _numbers(pieces):
        thing = _ASKED_FOR.search(_text(worker._asked()))
        return "\n\nCounted: %s separate pieces of geometry%s. A ground plane or a loose part is a piece too." % (
            pieces, ", which SYNAPSE can't tell from the number of %s" % thing.group(1).lower() if thing else ", and no things by name")
    if not given or given & _numbers(paths.sub(" ", " ".join(found.lines + found.missing))):
        return ""
    if not found.lines:
        return "\n\nCheck: SYNAPSE could not count the finished scene, so a number above is not read from it. %s" % found.missing[0]
    return "\n\nCheck: what the finished scene holds, counted by SYNAPSE: %s." % found.lines[0]
