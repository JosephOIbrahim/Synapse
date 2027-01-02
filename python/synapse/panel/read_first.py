"""A question about the scene is read by code before the model answers it, and to its end.

5.111.0 with a local model: the same question got a deep reading once and a shallow one the next
time. It stopped one node short of the source, named the asset and not the node in it, called a node
missing that was there, or found nothing wrong above a broken node. Each time it sounded sure. An
instruction to look deeper did not change that, so the reading no longer depends on the model.

``prepare`` reads what the question names, before the first round: nodes at any depth, where a
setting's value starts, what keeps a node from showing, and problems below. The model gets it as one
scene line. ``note`` compares the finished reply with it and adds what the reply left out or got
wrong, and where the reading stopped. ``only_asks`` tells a question from an order, and the worker
refuses every change while it is a question.

Nothing here cooks, changes the scene or picks between two nodes of one name. The reading and the lines
under the reply are switched off (``reading``, ``lines``). The refusal of changes on a question is on.
"""
from __future__ import annotations

import importlib
import logging
import os
import re
import time
from dataclasses import dataclass, field, replace

logger = logging.getLogger(__name__)

SECONDS = 4.0                       # what one question may read for, all pieces together
_PIECE, _ANSWER = 0.1, 0.4          # Houdini's window is held for one piece, or for one answer of the dive engine, at a time
_VALUES = 12_000_000                # numbers one answer may compare: between two looks at the clock nothing can stop it
_REST = 0.02                        # what the window gets in between
_WAIT = 10.0                        # and how long the request waits in all, when Houdini is busy
_LINE_CHARS, _FACT_CHARS = 1400, 320
_NODES, _SETTINGS, _FAULTS, _FITS = 3, 3, 3, 4
_NAMES, _SHOWN, _LOOKED_UP, _ASKED_CHARS = 6, 3, 4, 1000
_ASK_CHARS = 2000                   # a longer line holds something pasted, and is not taken for a question alone

REASON = "question_only"
REFUSED = ("The artist asked a question, so SYNAPSE changed nothing. Answer it from what was read. "
           "If a change would help, say which one and ask first.")

# -- question or order ------------------------------------------------------------------------------

_CONTEXT = re.compile(r"\A\[Context: [^\]\n]*\]\n")
_KNOW = r"to (?:know|understand|find out|see (?:why|where|how|what|which|who|if|whether))"
_LOOK = (r"(?:tell|explain|describe|check|look|see|find|show me|list|trace|inspect|read|say|figure out|work out)")
#: How a line begins that asks.
_ASKS = re.compile(
    r"(?:(?:so|and|but|ok|okay|hey|hi|hmm+|um+|well|now|wait|also|because|quick(?: question)?|(?:dumb|stupid|silly) question|question|please|pls)\W+)*"
    r"(?:what|which|why(?! not\b)|y (?=is|are|does|do)|how|where|who|whose|when|is|are|was|were|does|do(?= (?:you|we|i|they|these|those|the|all|any|both)\b)|did|has|"
    r"have(?= (?:you|we|i|they|these|those)\b|\b.* been\b)|can i(?= (?:edit|delete|remove|bypass|change|rename|move|unlock)\b)|isn|aren|doesn|don|didn|any(?! chance\b)|anything|am i|have i|will(?= (?:the|my|this|it)\b(?!.*\bplease\b))|could (?:it|the problem|this) be|can i (?:see|tell|check|find out)|would(?= \w+ing\b)|should(?= i\b)|if i\b|"
    r"tell me|show me (?:where|what|which|why|how|who|all|every|if|whether)|find(?! (?:me|us)\b)|diagnose|debug|summari[sz]e|walk me through|count|compare|"
    r"(?:i|we)(?:['\u2019]d| would)? (?:want|need|like) " + _KNOW + r"|(?:i was |i['\u2019]?m |just )?(?:wondering|curious|confused|lost)|"
    r"(?:i['\u2019]?m )?not sure (?:why|what|how|where|which|if)|i (?:don['\u2019]?t|do not|dont) (?:understand|get|know) (?:why|what|how|where|which)|"
    r"see (?:if|whether|why)|explain|describe|check|look|inspect|trace|list|would you mind telling|"
    r"(?:can|could|would|will) (?:you|u) (?:please |just |quickly )?" + _LOOK + r"|(?:what|where|who|how|why)(?:s|['\u2019](?:s|re|d)))\b", re.I)
#: "Find", "check", "compare": commands to look, and a second command after them can be of any kind.
_LOOKS = re.compile(r"\W*(?:please )?(?:find|diagnose|debug|summari[sz]e|count|compare|check|look|inspect|trace|list|see|explain|describe)\b", re.I)
_SMALL_NEXT = (r"(?:the|a|an|my|your|this|that|these|those|its?|their|his|her|all|any|every|each|both|what|which|why|how|where|who|when|if|whether|is|are|was|does|do|did|has|have|"
               r"not|no|in|on|at|of|from|to|for|with|i|we|you|they|he|she|there|tell|explain|describe|show|say|report|list)\b")
_CHANGE = (r"(?:set|change|update|edit|adjust|fix|repair|delete|remove|bypass|unbypass|disable|enable|hide|unhide|move|rotate|scale|resize|raise|"
           r"lower|increase|decrease|brighten|darken|dim|soften|sharpen|rename|reset|turn|make|give|put|switch|use|assign|swap|replace|clear|add|"
           r"keyframe|animate|bump|reduce|drop|tweak|nudge|create|build|wire|connect|disconnect|unplug|plug|hook|rewire|copy|duplicate|paste|merge|"
           r"insert|apply|cook|recook|render|save|export|load|import|reload|lock|unlock|group|ungroup|collapse|extract|layout|tidy|clean|undo|redo|"
           r"revert|restore|remember|note|write|generate|run|start|stop|cache|do(?! (?:you|we|i|they|these|those|the|all|any|both)\b)|go|try|let|lets|let['\u2019]s|link|unlink|mute|unmute|flip|invert|"
           r"double|halve|get|light|name|leave|keep|scatter|place|throw|sprinkle|frame|shoot|mark|tag|call|push|pull|match|align|center|centre|aim|point|key|convert|bake|split|"
           r"unify|correct|mend|sort|kill|bin|want|need|open|select|ask|repath|relink|dial|tone|boost|crank|shrink|grow|drag|take|patch|balance|prune|pump|ramp|slide|spin|bring|cut|"
           r"trim|strip|crop|fade|warm|cool|tint|paint|colou?r|blur|smooth|subdivide|remesh|simplify|optimi[sz]e|speed|slow|freeze|kick|ditch|lose|nuke|wipe|refresh|redo|swing|tilt|pan|"
           r"zoom|spread|stretch|squash|bend|twist|fill|empty|expand|extend|shorten|lengthen|thicken|thin|flatten|round|bevel|extrude|mirror|clone|instance|parent|unparent|wrap|"
           r"toggle|repaint|recolou?r|retime|finish|complete|implement|have(?!\b.* been\b)|yes|yep|sure)")
#: A change is asked for: "can you make", "please set", "I want", or a part of the line that starts with it.
_ORDERS = re.compile(
    r"\b(?:can|could|would|will|can['\u2019]?t|won['\u2019]?t|why don['\u2019]?t|how about) (?:you|u|we)\b(?! (?:please |just |quickly )?(?:" + _LOOK + r"|mind telling)\b)"
    r"|\b(?:please|pls|go ahead)\b|\b(?:do|would|will) (?:you|u) mind\b(?! telling)|\binstead\b(?! of)|\bwhy not\b"
    r"|\b(?:i|we)(?:['\u2019]d| would)? (?:want|need|like|prefer|rather)\b(?! " + _KNOW + r"\b)"
    r"|\b(?:is|would) (?:it|there) (?:be )?(?:possible|ok|okay|any way|a way|any chance|too much)\b(?! that\b| to (?:tell|see|check|know|find out)\b)"
    r"|\b(?:you|u) could\b|\bare (?:you|u) able\b|\bjust (?:" + _CHANGE + r") (?:it|them|that|this)\b|\b(?:i|we) could (?:use|do with)\b|\b(?:i|we)(?:['\u2019]d| would) (?:love|like|prefer)\b|\bany chance\b|\b(?:how|what) about\b|\bwhat if\b(?! i\b)"
    r"|(?<!what )(?<!where )(?<!which )(?<!could the problem )\b(?:can|could|may|might|must|should) (?!it be (?:the|a|that)\b|the problem be\b|this be\b)(?:the|this|that|it|these|those|they|we|i|my|a)\b(?:[^,;?]* )?(?:be|have|get|go|look)\b|\b(?:should|needs? to|must|has to) (?:be|have|go|look)\b"
    r"|\bif (?:so|not|it (?:is|isn|does|doesn)|there (?:is|are)|yes|possible|needed)\b"
    r"|\bso (?:" + _CHANGE + r") (?:it|the|them|that|this|my|a|an)\b"
    r"|\b(?:and|then|but|or) (?:then |just |also |please )*(?:" + _CHANGE + r"|(?!(?:is|are|was|were|does|do|did|has|have|had|can|will|would|where|what|how|why|when|which|if|in|on|of|from|for|with|to|by|at|not|see|know)\b)\w+ (?:it|them|that|those|these|this|up|down|back|off|out|in half))\b", re.I)
_PARTS = re.compile(r"[.!?;:\n]+\s*|,\s+|\s[-\u2013\u2014]+\s|\u2014")
_STARTS = re.compile(r"\W*(?:(?:and|then|so|but|ok|okay|now|just|also|yes|yeah|no|hey|hi)\W+)*(?!name (?:the|every|all)\b.*\bthat\b)" + _CHANGE + r"\b", re.I)
#: "How do I set it?" holds the word, and asks for no change.
_HOW_TO = re.compile(r"\bhow (?:do|can|could|would|should|did|does) (?:i|we|one|you|it|this|that)\b", re.I)
#: "What it's missing is a rim light." No question, and maybe an order.
_IS_WHAT = re.compile(r"\bwhat (?:i|we|it|this|that|you|they|would|the \w+)\b.* (?:is|are)\b", re.I)


#: What a sentence after a question begins with when it only tells something.
_TELLS = re.compile(r"\W*(?:i|i['\u2019]\w+|im|it|its|it['\u2019]s|he|she|they|we|there|this|that|these|those|the|my|our|nothing|everything|thanks|thx|because|no|sorry|just (?:asking|curious|wondering)|in|on)\b", re.I)


_VERB = re.compile(r"\b(?:is|are|was|were|be|been|am|has|have|had|does|do|did|works?|looks?|seems?|feels?|shows?|says?|keeps?|gets?|goes|thought|think|know|see|saw|made|moved?|\w+ed|\w+n['\u2019]?t)\b|['\u2019](?:s|m|ve|re)\b(?! thinking)", re.I)
_POLITE = re.compile(r"\W*(?:thanks?\b.*|thx\b.*|sorry\b.*|just (?:asking|curious|wondering)\b.*|nothing|no)\W*", re.I)


def _left_over(text) -> bool:
    """A sentence after the question that is neither one nor tells something: "Exposure 4.", "Show it"."""
    said = [s for s in re.split(r"[.!?\n]+(?:\s+|\Z)", text) if re.search(r"\w", s)]
    first = next((n for n, s in enumerate(said) if _ASKS.match(s)), len(said))
    return any(not _ASKS.match(s) and not (_TELLS.match(s) and (_VERB.search(s) or _POLITE.fullmatch(s))) for s in said[first + 1:]) or \
        any(re.fullmatch(r"(?!.*\b(?:frames?|take|version|inputs?|or|and)\b)[a-z_ ]+ -?\d+(?:\.\d+)?", p.strip(), re.I) and not _ASKS.match(p.strip()) for p in text.split(",")[1:])


def only_asks(request) -> bool:
    """The whole line is a question, and no order. A line that asks for an opinion is one, also where it
    could be meant as an order ("could the key be softer?"): prompts/opinion.py."""
    from synapse.prompts import opinion
    return opinion.asks(request) or _asks_for_a_fact(request) and not opinion.orders(request)


def _asks_for_a_fact(request) -> bool:
    """Nothing in the line could be meant as an order. When unsure, False."""
    text = _CONTEXT.sub("", request or "").strip()
    if len(text) > _ASK_CHARS or _left_over(text):
        return False
    parts = [p.strip() for p in _PARTS.split(text) if p and p.strip()]
    if not any(_ASKS.match(p) for p in parts) or any(_STARTS.match(p) for p in parts):
        return False
    if "?" not in text and _IS_WHAT.search(text):
        return False
    if any(_LOOKS.match(p) and re.search(r"\b(?:and|then) (?!" + _SMALL_NEXT + r")\w", p, re.I) for p in parts):
        return False
    return not _ORDERS.search(_HOW_TO.sub(" ", text))


def wants_a_reading(request) -> bool:
    """A question, or something said to be wrong ("cranked the density and it looks the same"). Reading
    for a line that turns out to be an order costs a moment, so this one is wide."""
    text = _CONTEXT.sub("", request or "").strip()[:_ASK_CHARS]
    return only_asks(text) or not _STARTS.match(text) and bool(text.endswith("?") or re.match(r"\W*(?:can|could) (?:i|we)\b", text, re.I) or _TROUBLE.search(text) or any(_ASKS.match(p.strip()) for p in _PARTS.split(text) if p))


#: They write to SYNAPSE's own notes and reports, or read: the scene stays as it is.
_NOT_THE_SCENE = frozenset({"synapse_doctor", "synapse_add_memory", "synapse_memory_write", "synapse_write_report", "tops_monitor_stream"})
#: These both read and change, by their "action". None: what they do without one.
_READS = {"synapse_sim_cache": ("status", "estimate"), "houdini_manage_variant_set": ("list", None), "houdini_manage_collection": ("list", None)}


_A_CAMERA = r"(?:(?:the|my|our|this|that|same|main) )*(?:\w*cam(?:era)?\w*)"
_ONTO = r"(?:(?:look|point|aim) (?:at|to|toward|towards|up at|down at|over at)|face|turn (?:to|toward|towards)|(?:swing|pan|tilt) (?:over |up |down )?(?:to|toward|towards))"
#: "Can the camera look at the vase?", "look at the vase with shot_cam": to look is the camera's work there, not SYNAPSE's.
_THE_CAMERA_LOOKS = re.compile(
    r"(?:\b(?:can|could|may|can['\u2019]?t) %s (?:please |just |now )?%s (?!%s\b)\w|\b(?:look|point|aim|face)\b(?: at)? (?:the |my |that |this )?(?!%s\b)[\w ]+?,? (?:with|through|using) %s\b"
    r"|\blook at (?:the |my |that |this )?(?!%s\b)[\w ]+, same cam(?:era)?\b)" % (_A_CAMERA, _ONTO, _A_CAMERA, _A_CAMERA, _A_CAMERA, _A_CAMERA), re.I)
_ASKS_WHAT = re.compile(r"\b(?:what|which|why|how|where|who|whether|if|is|are|does|do|did|was|were|tell|check|see|explain|describe|without)\b", re.I)


def _turns_the_camera(request) -> bool:
    """A line that reads as a question and tells a camera what to look at."""
    text = _CONTEXT.sub("", request or "").strip()
    return bool(_THE_CAMERA_LOOKS.search(text)) and not _ASKS_WHAT.search(text)


def refuses(worker, tool_name, given=None) -> bool:
    """Whether this call would change the scene on a question."""
    if getattr(worker, "_only_asked", False) is not True:
        return False
    if tool_name == "synapse_place_camera" and _turns_the_camera(worker._asked()):
        return False
    if tool_name in _READS and isinstance(given, dict) and given.get("action") in _READS[tool_name]:
        return False
    from synapse.panel.claim_check import NO_BACKING_TOOLS, _changes_scene
    held = tool_name not in NO_BACKING_TOOLS | _NOT_THE_SCENE and _changes_scene(tool_name)
    if held:
        worker._held_back = True
    return held


def begin(worker) -> None:
    """At the start of a request, before anything that can fail."""
    worker._read_first, worker._read_line, worker._held_back, worker._material_home = None, "", False, None
    worker._only_asked = only_asks(worker._asked()) or getattr(worker, "_asks_why", False) is True


# -- reading ------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Fact:
    """Something that was read, and what a reply has to hold to have said it."""
    text: str
    needs: tuple = ()               # each one is a tuple of ways to say it: a path, a "=3" value, a ".setting"
    asked: bool = False             # it answers the question, so it is shown when the reply leaves it out
    fault: bool = False             # naming the node is not enough when the reply says that it is fine
    above: str = ""                 # shown only under a reply that names a network around this node


@dataclass
class Found:
    network: str = ""
    off: list = field(default_factory=list)         # the nodes that are bypassed, for a reply that rests on one
    nodes: dict = field(default_factory=dict)       # path -> type, one for each name the line holds
    several: dict = field(default_factory=dict)     # name -> paths, when it isn't clear which
    facts: list = field(default_factory=list)
    not_read: list = field(default_factory=list)
    cook: list = field(default_factory=list)        # (question to type, nodes that would cook)
    index: dict = field(default_factory=dict)       # every node seen: path -> type, to check a "not there"

    def add(self, text, *needs, **more):
        if text not in [f.text for f in self.facts]:
            self.facts.append(Fact(text, needs, **more))


_TROUBLE = re.compile(r"\b(?:wrong|same|identical|dead|no (?:change|effect|difference)|broke\w*|break\w*|errors?|erroring|fail\w*|warnings?|issues?|problems?|missing|faults?|faulty|bad|"
                      r"not (?:work|show|cook|render)\w*|(?:does|is|do|did|are|won|can)n?['\u2019]?t (?:work|show|cook|render|appear|do|update|change)\w*|"
                      r"nothing|vanish\w*|gone|disappear\w*|odd|weird|healthy|everything|(?:ok|okay|fine|good|clean)(?=\W*(?:\?|\Z)))\b", re.I)
_ERRORS = re.compile(r"\b(?:broken|errors?|erroring|failing|warnings?|problems?|faults?|(?:anything|something|whats|what['\u2019]s|what is) wrong)\b", re.I)
_UNSEEN = re.compile(r"\b(?:show\w*|see\w*|appear\w*|visible|invisible|display\w*|render\w*|same|identical|nothing|no (?:change|effect|difference)|vanish\w*|gone|disappear\w*|update\w*|missing|"
                     r"empty|work\w*|do(?:es)?n['\u2019]?t do|isn['\u2019]?t doing)\b", re.I)
_SOURCE = re.compile(r"\b(?:where|from|source|origin\w*|driv\w+|controls?|controll\w+|why|set by|sets|linked|links|express\w*|typed|comes?|coming|gets?|getting|"
                     r"reads?|reading|trace|made|makes?|making|caus\w+|does .* depend|respons\w+|behind|determin\w+|decid\w+)\b", re.I)
_USERS = re.compile(r"\b(?:depends? on (?!the \w+$|\w+$)|(?:what|which|who|anything|nothing|else) depends?|referenc\w*|affect\w*|uses?|using|reads?|follow\w*|if i (?:change|move|delete|edit|touch|bypass)|what (?:else )?(?:moves|breaks|changes)|"
                    r"connected to|break anything)\b", re.I)
_INPUTS = re.compile(r"\b(?:feed\w*|inputs?|goes into|go into|going into|comes? into|wired into|merges?|takes|connected)\b", re.I)
_INSIDE = re.compile(r"\b(?:inside|contains?|holds?|empty|what(?:['\u2019]?s| is| nodes are)? in)\b", re.I)
_PLACE = re.compile(r"\b(?:where(?:['\u2019]?s| is| are| do i find| can i find)|find|locate)\b", re.I)
_LISTS = re.compile(r"\b(?:how many|number of|count|list|which|what|show me|any|is there|are there|name)\b", re.I)
_VALUE = re.compile(r"\b(?:what(?:['\u2019]?s| is| are)?|whats|how (?:big|bright|tall|wide|high|long|many|much|strong|dense|far)|value|at)\b", re.I)
_WHICH = re.compile(r"\b(?:which|what|whats|where|wheres|who|whos|is there|are there|any|find|list)\b", re.I)
_HOW_MANY = re.compile(r"\b(?:how many|number of|count)\b[^?]*\b(?:points?|pts|prims?|primitives?|polys?|polygons?|faces?)\b", re.I)
_CARRIES = {"cd": "Cd", "pscale": "pscale", "normals": "N", "uv": "uv", "uvs": "uv", "velocity": "v", "material": "material",
            **dict.fromkeys(("color", "colour", "colors", "colours", "red", "blue", "green", "yellow", "orange", "purple", "pink", "white", "black", "grey", "gray"), "Cd")}
#: What artists say for a setting, on the kinds of node that have it.
_SAID = {"bright": ("exposure", "intensity"), "brightness": ("exposure", "intensity"), "dark": ("exposure", "intensity"), "dim": ("exposure", "intensity"), "hot": ("exposure", "intensity"),
         "lens": ("focallength",), "tall": ("sizey",), "height": ("sizey",), "wide": ("sizex",), "width": ("sizex",)}
#: Asked for a slider or a switch that somebody built.
_CONTROL = re.compile(r"\b(?:control\w*|sliders?|toggles?|switch(?:es)?|knobs?|dials?|turn \w+(?: \w+)? (?:on|off)|(?:from|in) one place|way to|how much|adjust\w*|(?:can|could) (?:i|we) (?:control|change|adjust|set|turn|make|get|scale|dial)|decid\w+|driv\w+|how (?:warm|tall|big|wide|high|dense|strong|dark|bright|long|thick))\b", re.I)
_COLORS = {"red": (0, 1), "orange": (18, 50), "yellow": (45, 70), "green": (70, 165), "teal": (150, 200), "cyan": (165, 200), "blue": (180, 260),
           "purple": (255, 310), "violet": (255, 300), "pink": (290, 350), "magenta": (290, 330), "warm": (0, 70), "cool": (165, 260), "cold": (165, 260)}
#: Words in a material's name that say nothing about which one it is.
_COMMON = {"mat", "mats", "material", "materials", "assign", "geo", "mesh", "shader", "shaders", "surface", "the"}
_REFERENCE = re.compile(r"\bchf?\(|\bch[ivsr]\(|\bhou\.|\bchramp\(")


class _Clock:
    """The time a question has read for, without the pauses, and how long this piece has held the window."""

    def __init__(self, seconds):
        self._now, self._left = time.monotonic, seconds
        self._began = self._now()

    @property
    def left(self):
        return self._left - (self._now() - self._began)

    def rest(self):
        """Pauses when the piece has been long enough. For ``yield from``."""
        return self._pause() if self._now() - self._began >= _PIECE else ()

    def _pause(self):
        self._left = self.left
        yield
        self._began = self._now()

    def budget(self):
        from synapse.dive.facts import Budget
        return Budget(seconds=max(0.1, min(_ANSWER, self.left)), values=_VALUES)


#: What the reading uses. The first question of a session would otherwise load all of it while it holds the window.
_CODE = ("synapse.server.main_thread", "synapse.panel.prompt_world", "synapse.prompts.dive", "synapse.prompts.dive_plain", "synapse.server.dive_read",
         "synapse.server.introspection", "synapse.server.level_view", "synapse.server.deep_look", "synapse.server.shader_read", "synapse.server.lost_files",
         "synapse.dive.material_entries", "synapse.dive.why", "synapse.dive.why_early", "synapse.dive.why_output", "synapse.dive.reach", "synapse.dive.trace_parm",
         "synapse.dive.trace_shader", "synapse.dive.trace_sop", "synapse.dive.trace_lop", "synapse.dive.why_usd", "synapse.sims.smart_cache", "pxr.UsdShade", "pxr.UsdLux")


def load():
    """Load the code of the reading, on the thread that calls. A part that doesn't load is left to the reading, which
    says what it couldn't read."""
    for name in _CODE:
        try:
            importlib.import_module(name)
        except Exception:  # noqa: BLE001 -- the piece that needs it meets the same error and says so
            logger.debug("%s did not load ahead of a reading", name, exc_info=True)


def _late(answer) -> bool:
    """The engine ran out of time or numbers before it had the answer."""
    return any(re.search(r"\bstopped (?:here|at the limit)\b|\blonger than \S+ seconds|\bmore than [\d,]+ (?:numbers|nodes)", str(t))
               for t in [*(u.why for u in answer.unread), *answer.notes])


def _words(line):
    return [(m.start(), m.end(), m.group().strip("\"'`.,?!:;()")) for m in re.finditer(r"[^\s,?!;()\"]+", line)]


def _kind(type_name):
    """"light" for "light::2.0" and "studio::light::2.0"."""
    return next((part for part in reversed(type_name.split("::")) if not part[:1].isdigit()), type_name).lower()


def _prim(node):
    """Where a LOP puts its light, camera or import on the stage, when that is typed."""
    from synapse.dive import walk
    name = "pathprefix" if _kind(node.type().name()) == "sopimport" else "primpath"
    text = str(walk.ask(node.parm(name), "rawValue", "") or "").rstrip("/")
    return text if text.startswith("/") and "$" not in text and "`" not in text else ""


def _prims_named(hou, line, kinds, taken, clock, found):
    """"The streetlamp" is a light node called key that writes /lights/streetlamp."""
    said = {w.lower(): (a, b) for a, b, w in _words(line) if len(w) > 2 and not any(a < y and x < b for x, y in taken)}
    fits: dict = {}
    for path, kind in kinds.items():
        yield from clock.rest()
        if (_is_light(kind) or _kind(kind) in ("camera", "sopimport")) and hou.node(path) is not None:
            leaf = _prim(hou.node(path)).rpartition("/")[2].lower()
            if leaf in said and path.rpartition("/")[2].lower() != leaf:
                fits.setdefault(leaf, []).append(path)
    for leaf, paths in fits.items():
        if len(paths) == 1:
            found.nodes.setdefault(paths[0], kinds[paths[0]])
            taken.append(said[leaf])
            found.add("%s writes %s" % (paths[0], _prim(hou.node(paths[0]))))
    if not found.nodes and re.search(r"\b(?:lens|focal)\b", line, re.I) and not _ERRORS.search(line) and not _USERS.search(line):
        cameras = [p for p, k in kinds.items() if _kind(k) == "camera"]
        if len(cameras) == 1:
            found.nodes.setdefault(cameras[0], kinds[cameras[0]])


def _nodes_named(hou, line, network, clock, found):
    """Fill ``nodes`` and ``several``. A network named beside a node says which one is meant."""
    from synapse.panel.prompt_world import _at_hand, nodes_in_pieces
    from synapse.prompts import dive_plain
    from synapse.prompts.world import World
    from synapse.scene_recipes.names import NODE, Known
    from synapse.server import dive_read
    listed, whole, unlisted = yield from nodes_in_pieces(hou, clock.rest)
    kinds, there = found.index, []
    for node in listed:
        yield from clock.rest()
        try:
            kinds[node.path()] = node.type().name()
            there.append(node)
        except Exception:  # noqa: BLE001 -- deleted while the window was free
            logger.debug("a node is gone", exc_info=True)
    listed, selection = [n for n in there if hou.node(n.path()) is not None] if len(there) < len(listed) else there, ()
    for node in _at_hand(hou, listed, network):
        kinds[node.path()] = node.type().name()
    selection = tuple(n.path() for n in hou.selectedNodes())
    world = World(tuple(Known(p, t, NODE) for p, t in kinds.items()), network or "/stage", selection, network_known=bool(network))
    if not whole:
        found.not_read.append("the list of nodes stops at %d" % len(listed))
    names: dict = {}
    for path in kinds:
        names.setdefault(path.rpartition("/")[2].lower(), []).append(path)
    spans = dive_plain.nodes_in(line, world)
    said = set(re.findall(r"\w+", line.lower()))

    def held(path):         # how many of the networks around it the line names: "move19 in part2 of rock_3"
        return sum(part.lower() in said for part in path.split("/")[2:-1])
    taken = []
    for start, end, paths in spans:
        taken.append((start, end))
        most = max(map(held, paths), default=0)
        fits = tuple(p for p in paths if held(p) == most)
        for near in (selection, {p for p in fits if p.rpartition("/")[0] == network}):
            here = tuple(p for p in fits if p in near)
            fits = here if len(here) == 1 else fits
        if len(fits) == 1:
            if fits[0] in kinds:                    # a primitive on the stage is the model's to read
                found.nodes.setdefault(fits[0], kinds[fits[0]])
        else:
            found.several.setdefault(line[start:end], fits)
    yield from _prims_named(hou, line, kinds, taken, clock, found)
    looked, own_kinds = set(), None
    for start, end, word in _words(line):
        yield from clock.rest()
        low = word.lower()
        if any(start < b and a < end for a, b in taken) or low in looked or len(looked) >= _LOOKED_UP or not re.fullmatch(r"[A-Za-z_]\w+", word):
            continue
        if len(names.get(low, ())) == 1 and len(word) > 2 and low not in dive_plain._SMALL and low not in _CARRIES and low not in _SAID and low not in ("left", "right", "light", "lights"):
            found.nodes.setdefault(names[low][0], kinds[names[low][0]])         # "the wall", and one node is called that
            taken.append((start, end))
            continue
        plain = not re.search(r"_|\d", word)
        if plain and own_kinds is None and not found.nodes and not found.several:
            own_kinds = False               # whether there are locked assets with an inside that artists name
            for path, kind in kinds.items():
                yield from clock.rest()
                if (kind.count("::") > 1 or path.count("/") == 2) and hou.node(path).isLockedHDA():
                    own_kinds = True
                    break
        if plain and (found.nodes or found.several or len(word) < 3 or low in dive_plain._SMALL or low in dive_plain._WORLDLY or low in _CARRIES or low in _SAID or
                      not own_kinds) or any(dive_read.settings(hou.node(p), word) for p in list(found.nodes)[:_NODES]):
            continue
        if clock.left <= 0:
            found.not_read.append("the insides of locked assets, for %s" % word)
            break
        looked.add(low)
        paths, closed = yield from dive_read.called_in_pieces(hou, None, word, rest=clock.rest, left=lambda: clock.left)
        inside = tuple(p for p in paths if any(p.startswith(q + "/") for q in found.nodes)) or paths
        if closed.startswith("the nodes after the first"):          # there may be another one
            found.not_read.append("%s, while looking for %s%s" % (closed, word, "" if not inside else "; seen so far: " + ", ".join(inside[:3])))
        elif len(inside) == 1:
            found.nodes.setdefault(inside[0], hou.node(inside[0]).type().name())
            taken.append((start, end))
        elif inside:
            found.several.setdefault(word, inside)
        elif closed:
            found.not_read.append("%s, while looking for %s" % (closed, word))
        elif whole and not plain:
            found.add("no node is called %s (it can be a setting or an attribute)" % word)
    if not found.nodes and not found.several and len(selection) == 1 and re.search(r"\b(?:this|it|that|selected|here)\b", line, re.I):
        found.nodes[selection[0]] = kinds.get(selection[0], "") or hou.node(selection[0]).type().name()
    for path in list(found.nodes):          # "the tint in the shading asset", with a tint in the open that isn't in it
        leaf = path.rpartition("/")[2]
        for other in [q for q in found.nodes if q != path and not path.startswith(q + "/") and re.search(r"\bin(?:side)? (?:the |my |this )?%s\b" % re.escape(q.rpartition("/")[2]), line, re.I)]:
            inner = hou.node(other + "/" + leaf)
            if inner is not None:
                del found.nodes[path]
                found.nodes.setdefault(inner.path(), inner.type().name())
                break
    _kinds_named(line, kinds, unlisted, found)
    return taken


#: Kinds that artists count as one, and their words for a kind.
_SORT = {"dome": "domelight", "sun": "distantlight", "cam": "camera", "cams": "camera"}


def _is_light(type_name):
    return _kind(type_name) in ("light", "domelight", "distantlight", "hlight", "envlight", "ambient", "karmaphysicalsky", "portallight")


def _kinds_named(line, kinds, unlisted, found):
    """"How many lights", "is there a camera": every node of that kind."""
    if not _LISTS.search(line) and not re.search(r"\b(?:do|have) (?:we|i) (?:have|got)\b", line, re.I):
        return
    sorts: dict = {}
    for path, kind in kinds.items():
        sorts.setdefault(_kind(kind), []).append(path)
    sorts["light"] = [p for p, k in kinds.items() if _is_light(k)]
    many = re.search(r"\b(?:how many|number of|count|list|show me|(?:do|have) (?:we|i) (?:have|got)%s)\b" % ("" if found.nodes else "|is there|are there|any"), line, re.I)
    for _a, _b, word in _words(line):
        low = _SORT.get(word.lower(), word.lower())
        low = low[:-1] if low == "lights" else low
        paths = sorts.get(low) or sorts.get(low[:-1] if low.endswith("s") else low)
        if not paths or any(p.rpartition("/")[2].lower() == low for p in found.nodes):
            continue
        rest = " and %d more" % (len(paths) - _NAMES) if len(paths) > _NAMES else ""
        found.add("the scene has %d %s %s%s: %s%s" % (len(paths), low if low == "light" else _kind(kinds[paths[0]]), "node" if len(paths) == 1 else "nodes",
                                                    " outside locked assets" if unlisted else "", ", ".join(paths[:_NAMES]), rest),
                  *([(p,) for p in paths] if len(paths) <= _NAMES and not re.search(r"\bhow many|number of|count\b", line, re.I) else [("=%d" % len(paths),)]), asked=bool(many))


def _settings_named(hou, line, path, taken):
    """The settings of the node that the line names, the longest reading first."""
    from synapse.dive import walk
    from synapse.prompts import dive_plain
    from synapse.server import dive_read
    words = [w for w in _words(line) if w[2] and not any(w[0] < b and a < w[1] for a, b in taken)]
    node, out, used = hou.node(path), [], set()
    # On an object "color" and "display" are the viewport's own switches, and nobody means those.
    aside = set(_CARRIES) | {"display", "render"} if walk.category(node) == "Object" else {"display", "render"}
    pane = dive_read.pane(node)
    for size in (3, 2, 1):
        for n in range(len(words) - size + 1):
            run = words[n:n + size]
            if used & set(range(n, n + size)) or size == 1 and (run[0][2].lower() in dive_plain._SMALL or len(run[0][2]) < 2 or run[0][2].lower() in aside):
                continue
            text = " ".join(w[2] for w in run)
            if re.sub(r"[\s_:-]+", "", text.lower()) not in pane:
                continue
            groups = dive_read.settings(node, text)
            if len(groups) == 1:
                used |= set(range(n, n + size))
                out.append(groups[0])
    if not out and re.search(r"\bset (?:to|at)\b", line, re.I) and _is_light(node.type().name()):
        words = words + [(0, 0, "bright")]          # "what is the fill set to"
    for _a, _b, word in words if not out else ():
        for name in _SAID.get(word.lower(), ()):
            groups = dive_read.settings(node, name) if name in pane else []
            if len(groups) == 1 and groups[0] not in out:
                out.append(groups[0])
                break                               # the exposure of a light, and its intensity only without one
    if not out and (pane := {n for n in pane if len(n) > 3}) and node.isLockedHDA():
        for _a, _b, word in words:                  # "how warm" is the setting called warmth
            near = {n for n in pane if len(word) > 3 and n.startswith(word.lower())}
            groups = dive_read.settings(node, near.pop()) if len(near) == 1 else []
            if len(groups) == 1:
                out.append(groups[0])
    return out[:_SETTINGS]


def _linked(node):
    """The numbers of the node that follow something, for "why is the wall 4 tall"."""
    out = []
    for group in node.parmTuples():
        for parm in tuple(group):
            try:
                if parm.parmTemplate().type().name() in ("Float", "Int", "Toggle", "Menu") and _REFERENCE.search(str(parm.rawValue())):
                    out.append(parm)
            except Exception:  # noqa: BLE001 -- a setting without text of its own
                logger.debug("setting not read: %s", parm, exc_info=True)
    return out[:_SETTINGS]


def _shown(path, labels):
    """"/stage/key/exposure" for "/stage/key/xn__inputsexposure_vya"."""
    node, _slash, name = path.rpartition("/")
    plain = re.fullmatch(r"xn__(?:inputs)?([A-Za-z]+?)_\w{2,4}", name)
    return "%s/%s" % (node, plain.group(1)) if plain else path


def _now(node, at):
    """What the setting holds now, when asking for it can't cook the stage."""
    from synapse.dive import walk
    if walk.category(node) == "Lop" and node.needsToCook() is not False:
        return ""
    value = walk.ask(at, "eval")
    return "%g" % round(value, 4) if isinstance(value, (int, float)) and not isinstance(value, bool) else ""


def _source(hou, node, group, line, clock, found, named=True):
    from synapse.dive.facts import NEEDS_COOK, PROVEN
    from synapse.server import dive_read
    at = dive_read._one_parm(group)
    asked = "%s/%s" % (node.path(), at.name())
    answer = dive_read._of_setting(hou, "trace", group, clock.budget()).answer
    if answer is None:
        return
    if _late(answer) and not answer.steps:
        found.add("where %s comes from was not read: that is more than a quick look can read" % _shown(asked, ()), ("~stop",), asked=True)
        return
    if answer.state == NEEDS_COOK:
        found.cook.append(("where does %s come from on %s" % (_shown(asked, ()).rpartition("/")[2], node.path()), len(answer.would_cook)))
        return
    if not answer.steps:
        return
    steps, first = answer.steps, answer.steps[0]
    way = [_shown(s.setting or s.path, answer.labels) for s in reversed(steps)]
    here = _shown(asked, ())
    if answer.state != PROVEN or answer.unread:
        why = "; ".join("%s %s" % (u.path, u.why) for u in answer.unread[:2]) or "; ".join(answer.notes[:1]) or first.proof
        found.add("%s was followed back to %s, and the reading stopped there: %s" % (here, way[-1], why), ("~stop",), asked=named or bool(_SOURCE.search(line)))
        return
    end, single = first.setting or first.path, "," not in first.value and len(first.value) < 24
    if end == asked:
        found.add("%s is typed there%s" % (here, ": %s" % first.value if first.value else ""), *([("=" + first.value,)] if first.value and single else []), asked=named)
        return
    now = _now(node, at) if hasattr(at, "eval") else ""
    by = ", by way of %s" % " and ".join(way[1:-1][:3]) if len(way) > 2 else ""
    owner, _slash, setting = end.rpartition("/")
    needs = [(owner,), tuple(x for x in ("." + _shown(end, ()).rpartition("/")[2], "=" + first.value if first.value and single else "") if x)] if first.setting else [(end,)]
    if now and _VALUE.search(line) and not _SOURCE.search(line):
        needs = [("=" + now,)]
    found.add("%s%s comes from %s%s%s" % (here, " is %s and" % now if now else "", _shown(end, ()), " (%s)" % first.value if first.value else "", by),
              *needs, asked=named or bool(_SOURCE.search(line)))


def _carried(hou, line, path, clock, found):
    """A value the geometry carries, such as Cd, traced to the node that makes it."""
    from synapse.dive import walk
    from synapse.dive.facts import NEEDS_COOK, PROVEN
    from synapse.server import dive_read
    node = hou.node(path)
    what = next((_CARRIES[w.lower()] for _a, _b, w in _words(line) if w.lower() in _CARRIES), "")
    if not what or walk.category(node) not in ("Sop", "Lop", "Object") or not _SOURCE.search(line) and not _WHICH.search(line):
        return
    answer = dive_read.read(hou, "trace", path, what, budget=clock.budget()).answer
    if answer is None:
        return
    if _late(answer):
        found.add("where %s on %s comes from was not read to its end: that is more than a quick look can read" % (what, path), ("~stop",), asked=True)
    elif answer.state == NEEDS_COOK:
        found.cook.append(("where does %s come from on %s" % (what, path), len(answer.would_cook)))
    elif answer.state == PROVEN and answer.steps and not answer.unread:
        # What is there now is what the last one to change it left, and not what the first one made.
        made = [s for s in answer.steps if s.did in ("created", "changed", "rebuilt")] or [answer.steps[0]]
        last, first = made[-1], made[0]
        found.add("%s on %s comes from %s%s%s" % (what, path, last.path, " (%s)" % last.value if last.value else "",
                                                  ", which changes what %s made" % first.path if first is not last else ""), (last.path,), asked=True)


def _users(hou, node, groups, clock, found):
    """What reads this node or this setting."""
    from synapse.dive.facts import PROVEN, WIRE
    from synapse.server import dive_read
    answer = (dive_read._of_setting(hou, "reach", groups[0], clock.budget()) if groups else
              dive_read.read(hou, "reach", node.path(), budget=clock.budget())).answer
    if answer is None:
        return
    steps = [s for s in answer.steps if not s.off and s.path != node.path()]
    paths = list(dict.fromkeys(s.path for s in sorted(steps, key=lambda s: s.via == WIRE)))       # who reads it, before who is wired after it
    readers = list(dict.fromkeys(s.path for s in steps if s.via != WIRE))
    if not paths:
        if _late(answer):
            found.add("what uses %s was not read to its end: that is more than a quick look can read" % node.path(), ("~stop",), asked=True)
        return
    about = "%s/%s" % (node.path(), dive_read._one_parm(groups[0]).name()) if groups else node.path()
    more = " and %d more" % (len(paths) - _NAMES) if len(paths) > _NAMES else ""
    found.add("%s reaches %s%s%s" % (about, ", ".join(paths[:_NAMES]), more, "" if answer.state == PROVEN and not answer.unread else ", and more may not have been read"),
              *([(p,) for p in readers] if 0 < len(readers) <= 4 else [tuple(readers or paths)]), asked=True)


def _obstacle(hou, path, clock, found):
    from synapse.server import dive_read
    answer = dive_read.read(hou, "why", path, budget=clock.budget()).answer
    if answer is not None and not answer.found and _late(answer):
        found.not_read.append("all that can keep %s from showing, for lack of time" % path)
    for check in answer.found[:1] if answer is not None else ():
        found.add("%s: %s" % (path, re.sub(r"^%s(?: |$)" % re.escape(path), "it ", check.says).rstrip(".")), (check.path or path,), ("~off",), asked=True)


def _wires(hou, line, path, found):
    """What goes into a node, and what a network holds."""
    from synapse.server import deep_path
    node = hou.node(path)
    if deep_path.is_closed(node):
        return
    kids = node.children()
    if kids and _INSIDE.search(line):
        rest = " and %d more" % (len(kids) - _NAMES) if len(kids) > _NAMES else ""
        found.add("%s holds %d %s: %s%s" % (path, len(kids), "node" if len(kids) == 1 else "nodes",
                                            ", ".join("%s (%s)" % (k.name(), _kind(k.type().name())) for k in kids[:_NAMES]), rest),
                  *([(k.path(),) for k in kids] if len(kids) <= _NAMES else [("=%d" % len(kids),)]), asked=True)
    shown = getattr(node, "displayNode", lambda: None)() if kids and re.search(r"\bdisplay", line, re.I) else None
    if shown is not None:
        found.add("the display flag in %s is on %s" % (path, shown.path()), (shown.path(),), asked=True)
    into = [n.path() for n in node.inputs() if n is not None]
    if into and _INPUTS.search(line):
        found.add("%s takes %s" % (path, ", ".join(into[:_NAMES])), *[(p,) for p in into[:_NAMES]], asked=True)


def _origins(hou, issues, clock, named):
    """The nodes a problem starts at. One below a broken node, or around it, that says the same only passes it on.
    A node that the line names stays."""
    broken = {p: str(i["errors"][0]) for p, i in issues.items() if i["errors"]}
    around: dict = {}                               # a network -> what the broken nodes inside it say
    for path, text in broken.items():
        for up in _above(path):
            around.setdefault(up, set()).add(text)

    def same(text, other):
        return text == other or len(other) > 5 and other in text
    first = {}
    for path, issue in issues.items():
        yield from clock.rest()
        said = broken.get(path)
        if said is None or path in named:
            first[path] = issue
            continue
        node = hou.node(path)
        passed = any(same(said, t) for t in around.get(path, ()))
        seen, todo = {path}, list(node.inputs()) if node is not None and not passed else []
        while todo and len(seen) < 20 and not passed:       # past nodes that are fine themselves, such as a null
            above = todo.pop()
            if above is None or above.path() in seen:
                continue
            seen.add(above.path())
            if above.path() in broken:
                passed = same(said, broken[above.path()])
            else:
                todo += list(above.inputs())
        if not passed:
            first[path] = issue
    return first if any(p in broken for p in first) or not broken else issues


def _look_through(hou, line, network, clock, found):
    """Every level below the network that is meant, for problems and for nodes that fit the words."""
    from synapse.prompts import dive_plain
    from synapse.server import introspection, level_view
    named = [p for p in found.nodes if (hou.node(p).children() if hou.node(p) is not None else ())]
    trouble, why = _TROUBLE.search(line), re.search(r"\bwhy\b", line, re.I)
    taken = {p.rpartition("/")[2].lower() for p in found.nodes} | {n.lower() for n in found.several}
    called = [m.group(1) for m in re.finditer(r"\b(?:called|named)\W+([A-Za-z]\w*)", line, re.I)]
    words = [w for w in called or [w for _a, _b, w in _words(line)] if w.lower() not in taken]
    if not called:
        words = [w for w in words if len(w) > 2 and w.lower() not in dive_plain._SMALL and w.lower() not in dive_plain._WORLDLY and w.lower() not in _CARRIES
                 and not any(p.fullmatch(w) for p in (_TROUBLE, _SOURCE, _WHICH, _USERS, _INSIDE, _INPUTS, _UNSEEN))
                 and w.lower() not in ("node", "nodes", "network", "scene", "asset", "subnet", "currently", "now")]
    find = " ".join(words[:4]) if _WHICH.search(line) and words else None
    if not (trouble or why or find):
        return
    root = hou.node(named[0] if named else "/" if find and not trouble else network or "/") or hou.node("/")
    look, every, _seen = yield from level_view.in_pieces(hou, root, find, introspection._node_issues, max(0.1, min(2.0, clock.left)), clock.rest)
    said = level_view._sentences(look, [], None)[0]
    issues = yield from _origins(hou, every, clock, found.nodes)
    faults = [(p, i) for p, i in issues.items() if not found.nodes or any((p + "/").startswith(q + "/") for q in found.nodes)]
    if trouble or why:
        for n, (path, issue) in enumerate(faults[:_FAULTS]):
            text = " ".join(str((issue["errors"] or issue["warnings"] or [""])[0]).split())[:160].rstrip(".")
            found.add("%s reports: %s" % (path, text), (path,), asked=bool(trouble or found.nodes) and n < 2, fault=True)
        if len(faults) > _FAULTS:
            found.add("%d more nodes report problems" % (len(faults) - _FAULTS))
        extent = [t for t in said if t.startswith("Read ") or "locked assets" in t] if not faults else []
        if look.stopped:
            extent = [t.replace("No problem found.", "No problem found in those, and the rest was not read.") for t in extent]
        if look.uncooked:
            extent.append("%s not cooked, so a problem there may not show yet." % ("1 node has" if look.uncooked == 1 else "%d nodes have" % look.uncooked))
        if extent:
            found.add("%s and below: %s" % (root.path(), " ".join(extent).rstrip(".")), ("~fine",), asked=bool(_ERRORS.search(line)) and extent[0].startswith("Read "))
    fits = []
    for hit in look.found if find else ():
        if hit["path"].rpartition("/")[2].lower() in {w.lower() for w in words}:
            found.nodes.setdefault(hit["path"], hit["type"])
        elif look.found_count <= 12:
            fits.append((hit["path"], hit["type"]))
    # The node, not the network it sits in.
    fits = [f for f in fits if not any(g[0].startswith(f[0] + "/") for g in fits)][:_FITS]
    if fits:
        found.add("by name these fit the question: " + ", ".join("%s (%s)" % f for f in fits), tuple(p for p, _k in fits), asked=True, above=fits[0][0])
    found.not_read += [t.rstrip(".").replace("Not read: ", "") for t in said if t.startswith(("Not read", "Stopped"))]


_KIND_ASKED = re.compile(r"\b(?:what|which) (?:kind|type|sort) of (?:node|sop|lop|object|operator|thing)\b|\bnode type\b", re.I)
_MATERIAL = re.compile(r"\b(?:materials?|shaders?|textures?|surfaces?|look|grey|gray|mats?|assigned|untextured|unshaded|shaded)\b", re.I)


def _materials(line, hou, network, clock, found):
    """What each library puts on the stage and what is assigned. A shader node that is there proves neither. What the
    line doesn't name goes to the model, and not under the reply."""
    from synapse.dive import material_entries as made, walk
    kinds = {p: _kind(k) for p, k in found.index.items()}
    libraries = [p for p, k in kinds.items() if k == "materiallibrary"]
    users = [p for p, k in kinds.items() if k == "assignmaterial"]
    said = {w.lower() for _a, _b, w in _words(line)}

    def leaf(path):
        return path.rstrip("/*").rpartition("/")[2].lower()
    inside = {leaf(p) for p in kinds if any(p.startswith(q + "/") for q in libraries)} & said
    if not libraries and not users or not _MATERIAL.search(line) and not inside:
        return
    for name, paths in (("Material Library", libraries), ("Assign Material", users)):
        if len(paths) > _NAMES:
            found.not_read.append("%d more %s nodes" % (len(paths) - _NAMES, name))
    given, entries = [], []
    for out, paths, read_one in ((given, users, made.given), (entries, libraries, made.entries)):
        for path in paths[:_NAMES]:
            yield from clock.rest()
            if clock.left <= 0:
                found.not_read.append("the materials of %s, for lack of time" % path)
                break
            out += [(path, one) for one in read_one(hou.node(path))]
    named = said & ({leaf(p) for p, _g in given} | {leaf(p) for p, _e in entries} | {leaf(t) for _p, g in given for t in [g.material, *g.prims.split()]} |
                    {leaf(t) for _p, e in entries for t in (e.shader, e.material)})

    # "The table" is /props/table_geo, and a question about the rocks isn't one about the moss.
    parts = {t for p, g in given for n in (p, g.material, *g.prims.split()) for t in leaf(n).split("_")} | {t for _p, e in entries for n in (e.shader, e.material) for t in leaf(n).split("_")}
    near = said & {t for t in parts - _COMMON if len(t) > 2} if not named else set()
    plain = re.search(r"\b(?:materials?|shaders?|mats?|textures?|assigned|untextured|unshaded|shaded)\b", line, re.I)

    def meant(*names):
        if named or near:
            return bool(named & {leaf(n) for n in names} or near & {t for n in names for t in leaf(n).split("_")})
        return bool(plain) or not found.nodes and bool(re.search(r"\b(?:gr[ea]y|look)\b", line, re.I)) and network.startswith("/stage")
    about = {g.material for p, g in given if meant(p, g.material, *g.prims.split())}
    trouble = re.search(r"\b(?:why|no|not|\w+n['\u2019]?t|missing|wrong|lost|grey|gray)\b", line, re.I)
    faults = False
    for path, entry in entries:
        there = entry.state == made.THERE
        ours = meant(path, entry.shader, entry.material) or entry.material in about and not there
        faults = faults or ours and not there
        fix = ". " + made.helps(entry) if entry.state == made.LOST and entry.flagged is False and entry.number == 1 and entry.nested else ""
        found.add(made.says(hou.node(path), entry) + fix, (path, *(() if trouble else (entry.shader,))), *([] if there else [("~nothing",)]), 
                  asked=ours and not there and (entry.state == made.LOST or bool(trouble)), fault=ours and entry.state == made.LOST)
    for path, g in given:
        gone, ours = g.there is False or g.hits is False, g.material in about and meant(path, g.material, *g.prims.split())
        faults = faults or ours and gone
        found.facts = [f for f in found.facts if not (gone and f.text.startswith("%s reports: " % path))]
        found.add(made.tells(g), (path, "/" + leaf(g.material if g.there is False else g.prims.split()[0])) if gone else (g.material.rpartition("/")[2],), *([("~nothing",)] if gone else []),
                  asked=ours and (gone or bool(named) or len(given) <= 2 and not trouble), fault=ours and gone)
    own = any(int(walk.ask(hou.node(p).parm("assign%d" % n), "eval", 0) or 0) and str(walk.ask(hou.node(p).parm("geopath%d" % n), "rawValue", "") or "").strip() for p in libraries for n in range(1, 1 + min(50, int(walk.ask(hou.node(p).parm("materials"), "eval", 0) or 0))))
    typed = not own and not any(k in ("componentmaterial", "assignmaterialnetworks", "editmaterialproperties", "reference", "pythonscript", "sublayer", "attribwrangle") for k in kinds.values()) and all(int(walk.ask(hou.node(p).parm("nummaterials"), "eval", 0) or 0) == sum(q == p for q, _g in given) for p in users)
    for path, entry in entries if typed and len(users) <= _NAMES and (named or near) else ():
        if entry.state == made.THERE and meant(entry.shader, entry.material) and entry.material not in {g.material for _p, g in given}:
            found.add("no Assign Material node outside locked assets uses %s" % entry.material, ("~nothing",),
                      asked=bool(re.search(r"\b(?:doing|us(?:es?|ed|ing)|assigned|on|show\w*)\b", line, re.I)), fault=True)
    for path in libraries[:_NAMES]:
        for number, pattern in made.patterns(hou.node(path)):
            found.add("entry %d of %s picks shaders by the pattern %s, and what that gives was not checked" % (number, path, pattern))
    found.cook = [c for c in found.cook if "does material come" not in c[0]]
    for path in (libraries + users)[:_NAMES * 2]:
        if hou.node(path).isBypassed():
            found.add("%s is bypassed, so it gives no material" % path, ("~off",), asked=meant(path) or faults and path in libraries)
    if faults or re.search(r"\b(?:materials?|shaders?)\b", line, re.I):      # then the color of the points isn't the answer
        found.facts = [replace(f, asked=False) if f.text.startswith("Cd on ") else f for f in found.facts]


def _switched(hou, line, path, found):
    """A node that is bypassed, and which input a switch takes."""
    from synapse.dive import walk
    node = hou.node(path)
    if walk.bypassed(node):
        found.add("%s is bypassed" % path, ("~bypassed",), asked=not _PLACE.search(line))
    elif _kind(node.type().name()) == "switch":
        at, into = walk.ask(node.parm("input"), "eval"), list(node.inputs())
        if isinstance(at, (int, float)) and 0 <= int(at) < len(into) and into[int(at)] is not None:
            source = into[int(at)].path()
            found.add("%s takes input %d, %s" % (path, int(at), source), (source,), asked=bool(_INPUTS.search(line) or _UNSEEN.search(line) or re.search(r"\b(?:set|on|why|which|pick\w*|choos\w*)\b", line, re.I)))


def _off(hou, clock, found):
    """Every node that is bypassed."""
    for path in found.index:
        yield from clock.rest()
        node = hou.node(path)
        if node is not None and getattr(node, "isBypassed", lambda: False)() is True:
            found.off.append(path)


def _controls(hou, line, clock, found):
    """A slider or switch that somebody added, by a word of its name: "proxy" is use_proxy on CONTROLS."""
    from synapse.dive import walk
    if not _CONTROL.search(line):
        return
    said = {w.lower().rstrip("s") for _a, _b, w in _words(line) if len(w) > 2} - _COMMON - {"control", "slider", "switch", "toggle", "how", "way", "turn", "one", "place", "many", "much"}
    said |= {"height"} if "tall" in said or "high" in said else set()
    fits = []
    for path, kind in found.index.items():
        yield from clock.rest()
        if _kind(kind) not in ("null", "subnet", "geo", "topnet"):
            continue
        for parm in walk.ask(hou.node(path), "spareParms", ()) or ():
            name = parm.name().lower()
            words = {t.rstrip("s") for t in re.split(r"[_\d]+", name) if t}
            hit = [w for w in said if w in words or len(w) > 3 and any(t.startswith(w) for t in words)]
            if hit:
                fits.append((len(hit), parm))
    most, whole = max((n for n, _p in fits), default=0), {}
    for n, parm in fits:                            # a color is one control, not three
        if n == most:
            whole.setdefault((parm.node().path(), parm.tuple().name()), parm)
    best = list(whole.values())
    if not best or len(best) > 3:
        return
    for parm in best:
        users = [r.path() for r in walk.ask(parm, "parmsReferencingThis", ()) or ()][:2]
        name = parm.tuple().name() if len(parm.tuple()) > 1 else parm.name()
        found.add("%s/%s is a control%s%s" % (parm.node().path(), name, _shown_value(parm) if name == parm.name() else "", ", read by " + " and ".join(users) if users else ""),
                  ("." + name.lower().replace("_", ""), "." + parm.parmTemplate().label().lower().replace(" ", "")), asked=True)


def _shown_value(parm):
    """ at 250", without working out an expression."""
    from synapse.dive import walk
    raw = str(walk.ask(parm, "rawValue", "") or "")
    return " at %s" % raw if re.fullmatch(r"-?\d+(?:\.\d+)?", raw) else ""


def _typed_color(node):
    from synapse.dive import walk
    if str(walk.ask(node.parm("xn__inputscolor_control_06a"), "rawValue", "set") or "") not in ("set", "setexisting"):
        return None                                 # typed, and not written
    raw = [str(walk.ask(node.parm(n), "rawValue", "") or "") if node.parm(n) is not None else "" for n in ("xn__inputscolor_ztar", "xn__inputscolor_ztag", "xn__inputscolor_ztab")]
    return [float(r) for r in raw] if all(re.fullmatch(r"-?\d+(?:\.\d+)?", r) for r in raw) else None


def _lights(hou, line, clock, found):
    """"Which light is the blue one", by the color typed on it."""
    import colorsys
    asked = [w.lower() for _a, _b, w in _words(line) if w.lower() in _COLORS]
    if not asked or found.nodes or not (re.search(r"\b(?:lights?|lamps?|lit|glow\w*)\b", line, re.I) or
                                        found.network.startswith("/stage") and re.search(r"\bwhere (?:does|do|is|are)\b.*\b(?:com(?:e|es|ing)) from\b", line, re.I)):
        return
    low, high = _COLORS[asked[0]]
    fits = []
    for path, kind in found.index.items():
        yield from clock.rest()
        color = _typed_color(hou.node(path)) if _is_light(kind) and path not in found.off else None
        if color:
            hue, much, _v = colorsys.rgb_to_hsv(*(max(0.0, c) for c in color))
            if much > 0.15 and (low <= hue * 360 <= high or asked[0] == "red" and hue * 360 > 345):
                fits.append("%s%s has the color %s" % (path, " (%s)" % _prim(hou.node(path)) if _prim(hou.node(path)) else "", ", ".join("%g" % c for c in color)))
    if fits:
        paths = tuple(f.split(" ")[0] for f in fits)
        found.add("lights that are %s: %s" % (asked[0], ". ".join(fits[:_FITS])), paths, asked=len(fits) <= _FITS)


def _shot_camera(hou, line, found):
    """The camera that the render settings name, against the ones the scene makes."""
    from synapse.dive import material_entries, walk
    if not re.search(r"\b(?:cameras?|cam|lens|render\w*|framing)\b", line, re.I):
        return
    stage = {p: k for p, k in found.index.items() if p.startswith("/stage/") and p not in found.off}
    made = {_prim(hou.node(p)): p for p, k in stage.items() if _kind(k) == "camera" and hou.node(p) is not None}
    if not made or "" in made:
        return
    for path in [p for p, k in stage.items() if _kind(k) in ("karmarendersettings", "rendersettings")]:
        named = str(walk.ask(hou.node(path).parm("camera"), "rawValue", "") or "")
        if named.startswith("/") and named not in made and material_entries.hits_any(hou.node(path), named) is False:
            found.add("%s renders through %s, and nothing is on the stage there. The scene's cameras are %s" % (path, named, ", ".join("%s (%s)" % (c, n) for c, n in list(made.items())[:3])),
                      (named,), asked=True, fault=True)


def _bypassed(line, network, found):
    """For "anything bypassed here"."""
    root = network.rstrip("/") + "/" if network and re.search(r"\b(?:here|this network)\b", line, re.I) else "/"
    off = [p for p in found.off if p.startswith(root)]
    where = root.rstrip("/") or "the scene"
    if off:
        found.add("bypassed in %s: %s%s" % (where, ", ".join(off[:_NAMES]), " and %d more" % (len(off) - _NAMES) if len(off) > _NAMES else ""), *[("~off " + p,) for p in off[:_NAMES]], asked=True)
    else:
        found.add("no node outside locked assets is bypassed in %s" % where, ("~nothing",), asked=True)


def _count(hou, path, found):
    """How many points and primitives, when they are there to read. Never by a cook."""
    from synapse.dive import walk
    from synapse.server.introspection import _intrinsic_count
    node = hou.node(path)
    if walk.category(node) != "Sop":
        return
    if node.needsToCook() is not False:
        found.add("%s has not cooked, so its points are not counted yet. Set its display flag to cook it, then ask again" % path, ("~cook",), asked=True)
        return
    geo = node.geometry()
    points, prims = _intrinsic_count(geo, "pointcount"), _intrinsic_count(geo, "primitivecount")
    if points is not None and prims is not None:
        found.add("%s has %d points and %d primitives" % (path, points, prims), ("=%d" % points, "=%d" % prims), asked=True)


def read(hou, line, network="", seconds=SECONDS) -> Found:
    """All of ``in_pieces`` at once. On Houdini's main thread."""
    found = Found(network=network)
    for _pause in in_pieces(hou, line, found, seconds):
        pass
    return found


def in_pieces(hou, line, found, seconds=SECONDS):
    """Fill ``found``, as a generator: each ``next`` holds Houdini's main thread for one piece. Each part is read on
    its own: one that fails leaves the others."""
    line, network, clock = _CONTEXT.sub("", line or "")[:_ASKED_CHARS], found.network, _Clock(seconds)
    taken = yield from _nodes_named(hou, line, network, clock, found)

    def part(fn, *args, **more):
        yield from clock.rest()
        if clock.left <= 0:
            if "the rest, for lack of time" not in found.not_read:
                found.not_read.append("the rest, for lack of time")
            return None
        try:
            made = fn(*args, **more)
            return (yield from made) if hasattr(made, "send") else made
        except Exception:  # noqa: BLE001 -- said as not read, and the model can still look itself
            logger.debug("a part of the scene was not read for a question", exc_info=True)
            found.not_read.append("one part, because Houdini refused it")
            return None
    if not found.nodes and not found.several or _TROUBLE.search(line) or _WHICH.search(line):
        yield from part(_look_through, hou, line, network, clock, found)
    meant = list(found.nodes) + [p for paths in found.several.values() if len(paths) <= _NODES for p in paths]
    around = {p for p in meant if any(q.startswith(p + "/") for q in meant)}       # "tx on move19 in rock_3": no tx of rock_3
    traced = False
    for path in sorted(meant, key=lambda p: p in around)[:_NODES]:
        groups, node = [], hou.node(path)
        if node is None:
            found.not_read.append("%s, which is gone now" % path)
            continue
        if path not in around:
            groups = (yield from part(_settings_named, hou, line, path, taken)) or []
        users = _USERS.search(line) and len(found.nodes) <= 2 and path not in around
        for group in groups:
            yield from part(_source, hou, node, group, line, clock, found, named=not users)
            traced = True
        if users:
            yield from part(_users, hou, node, groups, clock, found)
        if not groups and path not in around:
            yield from part(_carried, hou, line, path, clock, found)
            if _SOURCE.search(line) and not node.children():
                for parm in (yield from part(_linked, node)) or ():
                    yield from part(_source, hou, node, parm, line, clock, found, named=False)
        yield from part(_wires, hou, line, path, found)
        yield from part(_switched, hou, line, path, found)
        if _HOW_MANY.search(line) or not groups and re.search(r"\bhow many\b", line, re.I) and not node.children():
            yield from part(_count, hou, path, found)
        if _UNSEEN.search(line) and len(found.nodes) == 1 and not _INSIDE.search(line):
            yield from part(_obstacle, hou, path, clock, found)
        place = path.rpartition("/")[0]
        kind = found.nodes.get(path) or found.index.get(path, "node")
        of_kind = bool(_KIND_ASKED.search(line))
        found.facts.insert(0, Fact("%s is a %s" % (path, kind), ((_kind(kind),),) if of_kind else ((path,), (place,)),
                                   asked=of_kind or bool(_PLACE.search(line)) and not groups and len(found.nodes) == 1 and place.count("/") > 1 or
                                   bool(re.search(r"\b(?:is|are) there\b.*\b(?:called|named)\b", line, re.I))))
    yield from part(_materials, line, hou, network, clock, found)
    yield from part(_off, hou, clock, found)
    if re.search(r"\b(?:anything|something|nodes?|what|which|all|every\w*|left)\b.*\b(?:bypassed|(?:turned|switched) off|disabled)\b", line, re.I) and not found.nodes:
        yield from part(_bypassed, line, network, found)
    yield from part(_controls, hou, line, clock, found)
    yield from part(_lights, hou, line, clock, found)
    yield from part(_shot_camera, hou, line, found)
    if not meant and network.count("/") > 1:
        yield from part(_carried, hou, line, network, clock, found)
    for name, paths in found.several.items():
        found.add("%s can be %s" % (name, " or ".join(paths[:4])), ("~which", "~all " + " ".join(paths), *(() if not traced else paths[:4])), asked=True)


# -- what the model is given ----------------------------------------------------------------------------

def line_for_model(found) -> str:
    facts = [f.text for f in found.facts if f.asked]
    facts += ["not known without a cook of %d nodes; the artist can type \"%s\" and answer yes" % (count, ask) for ask, count in found.cook]
    facts += ["not read: %s" % n for n in found.not_read] + [f.text for f in found.facts if not f.asked]
    out, room = [], _LINE_CHARS
    for fact in facts:
        fact = " ".join(fact.split())[:_FACT_CHARS].rstrip(".")
        if len(fact) > room:
            break
        out.append(fact)
        room -= len(fact)
    return "Read in the scene for this question, at every depth: %s." % ". ".join(out) if out else ""


def reading() -> bool:
    """Off until it has been measured with the local model in Houdini. ``SYNAPSE_READ_FIRST=1`` switches it on."""
    return os.environ.get("SYNAPSE_READ_FIRST", "0").strip() == "1"


def lines() -> bool:
    """The lines under the reply, off: 6 of 40 right replies of a sealed set got one they didn't need, and 3 was the
    most allowed. ``SYNAPSE_READ_LINES=1`` switches them on, together with the reading."""
    return os.environ.get("SYNAPSE_READ_LINES", "0").strip() == "1"


def prepare(worker):
    """Before the first round of a question: read, and put the line on the scene block."""
    from synapse.panel.history_view import with_scene_line
    request, network = worker._asked(), getattr(worker, "_open_network", "")
    if not reading() or not network or not wants_a_reading(request):
        return
    found = _read_between(request, network, lambda: getattr(worker, "_abort", False) is True)
    if found is None:
        return
    worker._read_first, worker._read_line = found, line_for_model(found)
    worker._system = with_scene_line(worker._system, worker._read_line)


def _read_between(request, network, stopped=lambda: False, read=None):
    """The reading, one piece at a time, with Houdini's window free in between. None when it was stopped or another
    scene was opened meanwhile, since what was read then belongs to neither. ``read``: another reader, as ``in_pieces``."""
    from synapse.panel.named_node import _look
    from synapse.server.main_thread import quiet_history
    found, end, scene = Found(network=network), time.monotonic() + _WAIT, []
    pieces = []

    def one(hou):
        name = hou.hipFile.path()
        if not pieces:
            scene.append(name)
            pieces.append((read or in_pieces)(hou, request, found))
        if name != scene[0]:
            return "other"
        with quiet_history(hou):
            return "more" if next(pieces[0], found) is None else "done"

    load()                              # here, on the worker's thread, and not in the first piece
    state = "more"
    while state == "more":
        if stopped():
            return None
        try:
            state = _look(one, max(0.1, end - time.monotonic()), "panel:read_first")
        except Exception:  # noqa: BLE001 -- what was read so far is still true
            logger.debug("the reading for a question ended early", exc_info=True)
            found = replace(found, facts=list(found.facts), index=dict(found.index), nodes=dict(found.nodes), several=dict(found.several),
                            cook=list(found.cook), not_read=[*found.not_read, "the rest, because Houdini was busy or the scene changed"])
            break
        if state == "more":
            time.sleep(_REST)
    return None if state == "other" else found


# -- the reply against what was read ----------------------------------------------------------------------

_NOT_THERE = r"(?:(?:there(?:'s| is| are)|i (?:see|found|find)) (?:currently )?no|no (?:node|such)|(?:can't|cannot|couldn't|could not|don't|didn't|did not) (?:find|see|locate)|does(?:n't| not) exist|" \
             r"is(?:n't| not) (?:there|here|in (?:the|your|this))|not (?:found|present)|(?:is|are) missing)"
_ALL_FINE = re.compile(r"\b(?:no|any|without) (?:\w+ )?(?:errors?|problems?|issues?|warnings?|faults?)\b|\bnothing (?:is |seems |looks )?(?:wrong|broken)\b|\b(?:is|looks?|seems?) (?:fine|ok|okay|healthy|clean|good)\b", re.I)
_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}


def _plain_reply(reply):
    return reply.replace("\u2019", "'").replace("`", "").replace("*", "").replace("\u2212", "-")


def _numbers(text):
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
    return {float(n) for n in re.findall(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w])", text)} | {
        float(v) for w, v in _NUMBERS.items() if re.search(r"\b%s\b" % w, text, re.I)}


def _names(text, path) -> bool:
    """The reply holds the node: its path, or its name on its own. "work out" is not the node OUT."""
    name = path.rpartition("/")[2]
    if re.search(re.escape(path) + r"(?!\w)", text, re.I):
        return True
    return bool(re.search(r"(?<!\w)%s(?![A-Za-z0-9_])" % re.escape(name), text, 0 if len(name) < 4 else re.I))


def _holds(text, need) -> bool:
    if need == "~stop":
        return bool(re.search(r"\bstop|\bcan't tell|\bnot read|\bcould(?:n't| not)", text, re.I))
    if need == "~fine":
        return bool(_ALL_FINE.search(text) or re.search(r"\b(?:don't|do not|didn't|can't|cannot) (?:see|find) any|\bno\b", text, re.I))
    if need == "~nothing":
        return bool(re.search(r"\b(?:no|not|never|n't|nothing|without|\w+n't|fails?|missing|unknown|cannot)\b", text, re.I))
    if need == "~bypassed":
        return bool(re.search(r"\bbypass|\b(?:off|disabled|skip\w*)\b", text, re.I)) and not re.search(r"\b(?:not|\w+n't|nothing is|none (?:is|are)|no nodes? (?:is|are)) (?:currently |being )?bypassed\b", text, re.I)
    if need == "~off":
        return bool(re.search(r"\b(?:no|not|never|\w+n't|nothing|without|only|bypass\w*|off|unused|hidden|side branch|skip\w*|ignor\w*|stops?|same|exactly|disabled?|on input|input \d)\b", text, re.I))
    if need.startswith("~off "):               # named, and not in a sentence that says it runs
        return any(_names(s, need[5:]) and not re.search(r"\b(?:nothing|none|no nodes?|no lights?)\b(?! else| other)[^.,;:]*\b(?:bypassed|off|disabled)\b", s, re.I) for s in re.split(r"(?<=[.!?;:])\s+|\n+", text))
    if need == "~cook":
        return bool(re.search(r"\b(?:not|n't|hasn't|needs?|until|once|without)\b[^.]*\bcook", text, re.I))
    if need == "~which":
        return bool(re.search(r"\b(?:which (?:one|of|\w+ (?:do|did) you)|(?:do|did) you mean)\b", text, re.I))
    if need.startswith("~all "):
        return all(path in text for path in need[5:].split())
    if need.startswith("="):
        try:
            return any(abs(n - float(need[1:])) < 1e-3 * max(1.0, abs(n)) for n in _numbers(text))
        except ValueError:
            return need[1:].strip("'\"").lower() in text.lower()
    if need.startswith("."):
        return need[1:].lower() in re.sub(r"[^a-z0-9.]+", "", text.lower())
    return _names(text, need)


def _says(text, fact) -> bool:
    if not all(any(_holds(text, way) for way in ways) for ways in fact.needs):
        return False
    return not (fact.fault and _ALL_FINE.search(text))


def _denied(sentence, name, kind=""):
    """The sentence says that there is no node ``name``, and not that ``name`` has none of something."""
    word = r"[\"']?%s[\"']?" % re.escape(name)
    return re.search(r"(?:%s)[\s\"']+(?:(?:a|an|any|the|single|node|nodes|such|(?:\w+ )?(?:called|named))[\s\"']+)*%s(?=(?:\s+(?:%s|node))?(?:\W*$|[.,;:!]|\s+(?:nodes?|in|here|on|under|at|inside|anywhere|or|and|there)\b))|"
                     r"(?<![\w/])%s\s+(?:node\s+)?(?:does(?:n't| not) exist|is(?:n't| not) (?:there|here|in|present)|(?:was|is) not (?:found|there|in)|(?:is|seems|appears) (?:to be )?missing(?=\W*$|\s+from))" % (
                         _NOT_THERE, word, re.escape(kind or "node"), word), sentence)


def _denies(found, text) -> list:
    """Nodes that the reply says are not there and are."""
    out, names = [], {}
    kinds = {**found.index, **found.nodes}
    for path in kinds:
        names.setdefault(path.rpartition("/")[2].lower(), []).append(path)
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", text.lower()):
        if not re.search(_NOT_THERE + r"|^\W*(?:no,? )?no \w+ (?:in|here)\b", sentence) or re.match(r"\W*if\b", sentence):
            continue
        # "I can't see the dome in the camera view": there is no node missing.
        where = re.search(r"\b(?:in|from|on|under|inside|at) (?:the |your |this |my )(?:whole |entire |current |open )?(\w+)", sentence)
        if where and where.group(1) not in names and where.group(1) not in ("scene", "network", "stage", "file", "hip", "asset", "subnet", "list", "obj"):
            continue
        said = set(re.findall(r"\w+", sentence)) | set(re.findall(r"/\w[\w/]*", sentence))
        for name in [n for n in names if n in said]:
            if not _denied(sentence, name, _kind(kinds[names[name][0]])):
                continue
            places = [n for n in said if n != name and (n in names or n in ("stage", "obj", "out") or n.startswith("/"))]
            fits = [p for p in names[name] if all("/%s/" % n.strip("/") in p.lower() for n in places)]
            if not places and re.search(r"\b(?:here|this network|current network)\b", sentence):
                fits = [p for p in fits if p.rpartition("/")[0] == found.network]
            if fits:
                out.append("%s is in the scene, at %s." % (fits[0].rpartition("/")[2], " and ".join(fits[:3])))
        kind = re.search(r"\b(?:no|any|a) (\w+?)s? (?:nodes? )?(?:in|anywhere in) (?:the|your|this) (?:whole |entire |current |open )?scene\b", sentence)
        fits = [p for p, k in found.index.items() if kind and (kind.group(1) == _kind(k) or kind.group(1) == "light" and _is_light(k))]
        if fits:
            out.append("The scene has %s." % ", ".join("%s (%s)" % (p, _kind(found.index[p])) for p in fits[:3]))
    return out


def _above(path):
    """The networks a node sits in, without the scene's own."""
    parts = path.split("/")
    return ["/".join(parts[:n]) for n in range(3, len(parts))]


def _rests_on_off(found, text, shown) -> list:
    """Nodes that the reply names, by one that only they have, and that are bypassed without it saying so."""
    names: dict = {}
    for path in found.index:
        names.setdefault(path.rpartition("/")[2].lower(), []).append(path)
    if re.search(r"\bbypass|\b(?:turned|switched|is|are|it's|currently|flagged) off\b|\b(?:disabled|inactive|muted|deactivated|not (?:active|on|running|doing))\b|\bskip", text, re.I):
        return []
    out = [p for p in found.off if p not in shown and (re.search(re.escape(p) + r"(?!\w)", text) or
           len(names.get(p.rpartition("/")[2].lower(), ())) == 1 and re.search(r"[_\d]", p.rpartition("/")[2]) and _names(text, p))]
    return ["%s is bypassed" % p for p in out[:2]]


def note(found, request, reply) -> str:
    """What was read and the reply leaves out or denies, "" when it holds it all. "From the scene" does not
    say that the reply is wrong. "Check" does."""
    if not found or not (reply or "").strip():
        return ""
    text = _plain_reply(reply)
    checks, facts = _denies(found, text), []
    if not re.match(r"\W*(?:which (?:one|\w+) (?:do|did) you|do you mean|did you mean)\b", text, re.I):
        for fact in found.facts:
            if fact.asked and not _says(text, fact) and (not fact.above or any(_names(text, up) for up in _above(fact.above))):
                facts.append(fact.text)
    if not re.search(r"\bbypass|\boff\b|\bdisabled\b", request, re.I):
        facts += _rests_on_off(found, text, " ".join(facts))
    for ask, count in found.cook[:1]:
        leaves = [p for p in found.index if p not in ask and not any(q.startswith(p + "/") for q in found.index)]
        if ask.lower() not in text.lower() and not any(_names(text, p) for p in leaves):      # it may have read the code
            checks.append("that value needs a cook of %d %s first. To let SYNAPSE do it, type \"%s\" and answer yes." % (count, "node" if count == 1 else "nodes", ask))
    if found.not_read and _TROUBLE.search(request) and not any(f.fault for f in found.facts) and not re.search(r"\bnot read\b|\bcould(?:n't| not) (?:read|look)", text, re.I):
        checks.append("not read: %s." % found.not_read[0])
    out = ["Check: %s" % c for c in dict.fromkeys(checks)]
    if facts:
        out.append("From the scene: %s." % ". ".join(f.rstrip(".") for f in facts[:_SHOWN]))
    return "\n\n" + "\n\n".join(out) if out else ""


def held_note(worker) -> str:
    """A change was kept back. An artist who did mean one is told how to get it."""
    if getattr(worker, "_held_back", False) is not True:
        return ""
    return "\n\nNothing was changed, because your message read as a question. If you want a change, say what to change."


def was_read(found, line, reply) -> bool:
    """Every path and number the reply gives was read for it, so "SYNAPSE did not read the scene" would be untrue."""
    from synapse.panel.unread_facts import _NOT_THERE as gone, _PATH
    if not found or not isinstance(line, str):
        return False
    text = _plain_reply(reply or "")
    paths, known = set(_PATH.findall(text)), set(_PATH.findall(line or ""))
    if not paths or gone.search(text):
        return False
    return all(any(k == p or k.startswith(p + "/") for k in known) for p in paths) and _numbers(_PATH.sub(" ", text)) <= _numbers(_PATH.sub(" ", line))
