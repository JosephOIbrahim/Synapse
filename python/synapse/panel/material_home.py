"""A question about a material, asked while the network editor stands somewhere else than the stage.

The model looks where the editor is. In /obj there is no material to find, so "why won't my material assign?" got
"please go to /stage" for an answer (seen in 22.0.508), though from /stage the cause was named at once. So the scene's
materials are looked at first, and what is seen, or else where they are, goes on the scene lines the model gets.

Read only, and it never cooks: a stage that has not cooked is said to be so. That also goes on the scene lines when
the editor is on the stage already, because nothing else tells the model that what it sees there is unconfirmed: it
named a cause as certain, a wrong one, when the stage had not cooked (seen in 22.0.508). ``unsettled`` then says under
a reply what isn't confirmed, where the reply doesn't.
"""
from __future__ import annotations

import logging
import re
from typing import Any, List

from synapse.dive.material_entries import LIKELY, cap
from synapse.panel import read_first

logger = logging.getLogger(__name__)

_FACTS, _CHARS, _NAMES = 3, 900, 4
_MATERIAL = re.compile(r"\b(?:materials?|shaders?|mtlx|materialx|assign(?:s|ed|ing|ments?)?|bind(?:s|ing)?|bound|looks? (?:library|dev)|lookdev)\b", re.I)
#: The same words with a letter wrong, left out or swapped: "materail asignment".
_SLIPS = ("material", "materials", "shader", "shaders", "assigned", "assignment", "assign")
#: What a surface looks like, when somebody misses it: "why is my ball not gold", "still grey".
_SURFACE = re.compile(r"\b(?:gold|silver|chrome|copper|brass|bronze|steel|metal|metallic|glass|rubber|plastic|wood|marble|concrete|leather|clay|ceramic|velvet|default[- ](?:shad\w+|gr[ae]y|look)|"
                      r"plain (?:white|gr[ae]y)|boring gr[ae]y|(?:still|all|just|stays?|only|is|its|it['\u2019]s|looks?|renders?) gr[ae]y)\b", re.I)
#: That something is amiss. Only for a line that already speaks of a material, so it may be wide.
_AMISS = re.compile(r"\b(?:is|are|do|does|dose|did|wo|ca|has|have|was|were|would|could|should)n['\u2019]?t\b|\b(?:not|no|none|zero|anything|never|still|off|help|wrong|gone|lost|missing|ignor\w+|default|nothing|refus\w+|fail\w*|should be|supposed to|where did|where['\u2019]?s|instead of)\b|\bwh?y\b", re.I)
_WORKS = re.compile(r"\b(?:perfect|great|love|nice|awesome|gorgeous|thanks?|looks good)\b", re.I)


def about_a_material(request: str) -> bool:
    text = read_first._CONTEXT.sub("", request or "").strip()
    if _LESSON.search(text) and not _AMISS.search(text):
        return False
    named = bool(_MATERIAL.search(text) or _slipped(text))
    if named and read_first.wants_a_reading(request):
        return True
    if not named and not _SURFACE.search(text) or _orders(text) or read_first._ORDERS.search(_HELPS.sub(" ", text)) or read_first._HOW_TO.search(text):
        return False
    return bool(_AMISS.search(text)) and not _WORKS.search(text)


def _orders(text: str) -> bool:
    """The line starts with a command. "Colour of the ball" and "looks" do not."""
    return bool(read_first._STARTS.match(text)) and not re.match(r"\W*(?:colou?r|light|surface|finish) (?:of|on|is|isn|still)\b", text, re.I)


def may_be_about_one(request: str) -> bool:
    """A complaint that names no material by itself. The names in the scene settle it: ``named_there``."""
    text = read_first._CONTEXT.sub("", request or "").strip()
    return bool(_AMISS.search(text) or _BLANK.search(text)) and not (
        _orders(text) or read_first._ORDERS.search(_HELPS.sub(" ", text)) or read_first._HOW_TO.search(text) or _WORKS.search(text) or _LESSON.search(text))


_BLANK = re.compile(r"\b(?:gr[ae]y|dull|blank|same|0|zero|disagree\w*|baffl\w*|any ideas?|why+)\b", re.I)
_LOOKS = re.compile(r"\b(?:colou?rs?|gr[ae]y|white|yellow|red|green|blue|black|shin\w+|dull|look|looks|textur\w+|reflect\w*|gloss\w*|gold\w*|metal\w*|chrome\w*|assign\w*|matte|finish|render\w*|surface)\b", re.I)
_LESSON = re.compile(r"\bdifference between\b|\bhow (?:do|can|to|does|should|would)\b|\bwhat (?:is|are|does) an? \b|\bbest (?:way|practice)\b|\brecommend\w*\b", re.I)


def named_there(request: str, found: Any) -> bool:
    """The line says the name of a material, of the node that makes or assigns one, or of an object that gets one
    together with how it looks."""
    from synapse.prompts.dive_plain import never_a_name
    low = request.lower()
    words = {w for w in re.findall(r"\w+", low) if not never_a_name(w) or re.search(r"\b%s (?:node|lop)\b" % w, low)}
    return bool(words & found.said) or bool(words & found.wear) and bool(_LOOKS.search(request))


def _names(node: Any, found: Any) -> None:
    """What this node and its materials are called, and the objects that get one."""
    from synapse.dive import material_entries as entries
    said = [node.name()]
    if entries.is_library(node):
        said += [path for _n, _shader, path, _nested in entries._named(node)]
    else:
        for line in entries.given(node):
            said.append(line.material)
            found.wear |= {p.rpartition("/")[2].lower() for p in line.prims.split() if re.fullmatch(r"[\w/]+", p)}
    found.said |= {name.rpartition("/")[2].lower() for name in said}


#: "Could you help me understand" and "when it should be metallic" order nothing.
_HELPS = re.compile(r"\b(?:can|could|would) (?:you|u) (?:please )?(?:help me|help us|tell me|see|explain|say)\b|\bplease\b|\bshould be\b|\b(?:seems?|appears?|supposed) to be\b|\bso\b", re.I)


def _slipped(text: str) -> bool:
    from synapse.prompts.no_change import _slip
    return any(_slip(word, meant) for word in re.findall(r"[a-z]+", text.lower()) if len(word) > 5 for meant in _SLIPS)


def _on_a_stage(node: Any) -> bool:
    """The network is a Solaris one, or inside it, as a Material Library is."""
    from synapse.dive import trace, walk
    while node is not None:
        if walk.category(node) == "Lop" or trace._is_lop_network(node):
            return True
        node = walk.ask(node, "parent")
    return False


def _seen(node: Any) -> List[str]:
    """What a Material Library or an Assign Material doesn't do, as far as its flags and the held stage show."""
    from synapse.dive import material_entries as entries, walk
    if walk.bypassed(node):
        return ["%s is bypassed" % node.path()]
    said = entries.fact(node)
    if said:
        return [said]
    return [entries.tells(line) for line in entries.given(node) if line.hits is False] if entries.is_assign(node) else []


def in_pieces(hou: Any, _line: str, found: Any):
    """``found.facts`` gets the sentences and ``found.nodes`` the libraries and assignments, with Houdini free in between."""
    from synapse.dive import material_entries as entries
    from synapse.panel.prompt_world import nodes_in_pieces
    found.at_home = _on_a_stage(hou.node(found.network))
    found.said, found.wear = set(), set()
    clock = read_first._Clock(read_first.SECONDS)
    nodes, whole, _unlisted = yield from nodes_in_pieces(hou, clock.rest)
    for node in nodes:
        yield from clock.rest()
        if clock.left <= 0:
            whole = False
            break
        try:
            if not (entries.is_library(node) or entries.is_assign(node)):
                continue
            found.nodes[node.path()] = "library" if entries.is_library(node) else "assign"
            _names(node, found)
            found.facts += _seen(node)
            why = entries.on_stage(node)[1]
            if why:
                found.cook.append(why)
                found.ask = found.ask if getattr(found, "ask", "") and not entries.is_assign(node) else node.path()
        except Exception:  # noqa: BLE001 -- deleted while the window was free, or refused
            logger.debug("a material node was not read", exc_info=True)
            whole = False
    if not whole:
        found.not_read.append("part of the scene")


def line_for_model(found: Any) -> str:
    """One line, or "" when the scene has no materials on a stage, or the editor already stands there."""
    at_home = getattr(found, "at_home", False)
    if not found.nodes or at_home and not found.cook:
        return ""
    # An assignment names the library entry behind it, so the entry by itself would be told twice.
    facts = sorted(dict.fromkeys(f.rstrip(".") for f in found.facts), key=lambda f: " assigns " not in f)
    said = "" if not facts else facts[0].lower()        # a likely entry stands whole in the assignment's own line
    facts = [f for n, f in enumerate(facts) if not n or not (" assigns " in facts[0] and f.partition(LIKELY)[2] and f.partition(LIKELY)[0].lower() in said)][:_FACTS]
    home = sorted({path.rsplit("/", 1)[0] for path in found.nodes})
    parts = ["The materials of this scene %s: %s%s" % ("were looked at" if at_home else "are on the stage, not in the open network",
        ", ".join(list(found.nodes)[:_NAMES]), " and %d more" % (len(found.nodes) - _NAMES) if len(found.nodes) > _NAMES else "")]
    if facts:
        parts.append("Read there for this question: " + ". ".join(facts))
    else:
        parts.append("To answer, look there with synapse_inspect_scene, root %s. The artist does not have to go there" % " or ".join(home[:3]))
    if found.cook:
        parts.append("Not known yet: " + "; ".join(dict.fromkeys(found.cook[:2])))
        parts.append("%s. Typing \"/why %s\" offers to cook and check" % (
            "Say that the likely reason isn't confirmed" if likely(found) else "No reason is confirmed, so name none as certain", found.ask))
    if found.not_read:
        parts.append("%s was not read" % " and ".join(dict.fromkeys(found.not_read)).capitalize())
    text = ". ".join(parts)
    return (text if len(text) <= _CHARS else text[:_CHARS].rsplit(" ", 1)[0] + " ...").rstrip(".") + "."


def likely(found: Any) -> str:
    """What the settings point at while the stage has not cooked, or ""."""
    return next((f.partition(LIKELY)[0] for f in found.facts if LIKELY in f), "")


_FLAG = re.compile(r"\bmaterial[\s_-]+flags?\b", re.I)
#: The reply says itself that it isn't sure, or what it would take to know.
_OPEN = re.compile(r"\b(?:not (?:yet )?(?:confirmed|known|certain|sure|cooked)|unconfirmed|(?:ha|is|do|ca)(?:s|es)?n['\u2019]?t (?:been )?(?:yet )?(?:confirm\w*|known?|cook\w*|certain|sure|tell)|"
                   r"(?:can ?not|can['\u2019]?t|could ?n['\u2019]?t) (?:yet )?(?:tell|say|confirm|know|be sure)|(?:no|any) way (?:to (?:tell|know|say)|of (?:telling|knowing))|\bunknown\b|"
                   r"(?:need|have|want) to (?:check|look|cook)\b[^.]*\b(?:first|before)|nothing (?:has|is|was) (?:been )?(?:yet )?cooked|too early|won['\u2019]?t guess|(?:unable|not able) to (?:tell|say|pin|confirm|know)|no (?:cause|reason) (?:is )?confirmed|"
                   r"(?:have|has)(?:n['\u2019]?t| not) (?:yet )?(?:found|worked out|seen) (?:the|a|any) (?:reason|cause)|can(?:['\u2019]?t|not| not) be (?:determined|told|confirmed|known)|before i can (?:say|tell)|before (?:it|houdini|the stage) (?:has )?cook\w*|until (?:it|houdini|the stage) (?:has )?cook\w*)\b", re.I)


def unsettled(found: Any, reply: str) -> str:
    """The line under a reply to a question about a material on a stage that has not cooked, or "" where the reply
    already names the likely reason, or without one says that it isn't known."""
    if found is None or not found.cook or not (reply or "").strip():
        return ""
    reason = likely(found)
    if _FLAG.search(reply) if reason else _OPEN.search(reply):
        return ""
    said = "%s. That is the likely reason, but it isn't confirmed" % cap(reason) if reason else "No reason is confirmed"
    return "\n\nCheck: %s, because the stage has not cooked. Type \"/why %s\" and SYNAPSE offers to cook it and check." % (said, found.ask)


def prepare(worker: Any) -> None:
    """Before the first round: look, and put the line on the scene block."""
    from synapse.panel.history_view import with_scene_line
    request, network = worker._asked(), getattr(worker, "_open_network", "")
    sure = about_a_material(request)
    if not network or not (sure or may_be_about_one(request)):
        return
    found = read_first._read_between(request, network, lambda: getattr(worker, "_abort", False) is True, in_pieces)
    text = "" if found is None or not (sure or named_there(request, found)) else line_for_model(found)
    if not text:
        return
    worker._material_home = found
    worker._read_first = getattr(worker, "_read_first", None) or read_first.Found(network=network)
    worker._read_line = " ".join(t for t in (getattr(worker, "_read_line", ""), text) if t)
    worker._system = with_scene_line(worker._system, text)
