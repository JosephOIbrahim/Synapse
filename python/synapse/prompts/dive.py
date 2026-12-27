"""Where does it come from, why did nothing change, what does it reach, who touched it.

Four questions about the open scene that SYNAPSE answers by reading it, with no model. As with
``cache_check`` the whole line has to fit one of the wordings below. A line that wants an
explanation, an edit, or two things at once is passed on, because a wrong catch costs the artist
more than a missed one.

``form`` looks only at the words. ``read`` then finds the node: named in the line, or selected.
A name that fits several nodes is asked about and never picked.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping

from synapse.scene_recipes.names import NODE, PRIM

from . import commands, dive_plain, no_change
from .world import World

TRACE, WHY, REACH, LEARN = "dive_trace", "dive_why", "dive_reach", "dive_learn"
#: Whether SYNAPSE set it, from the records on the nodes.
WHO = "dive_who"
#: A yes to a cook, and a yes to adding the preview. Asked by the panel, never typed first.
COOK, BUILD = "dive_cook", "dive_build"
#: About a .onnx file and the node that uses it: ``what`` is "expects", "scene", or "" for why it fails.
MODEL = "dive_model"
QUESTIONS = (TRACE, WHY, REACH, WHO)
ACTIONS = (*QUESTIONS, MODEL, LEARN, COOK, BUILD)
_LONGEST = 200


@dataclass(frozen=True)
class Form:
    """The words of the line: ``at`` is the node as it was typed, "" for the selected one."""
    action: str
    what: str = ""                 # trace: the attribute or value. why and reach: the setting
    at: str = ""
    mode: str = ""                 # learn: "xray" or "learn"
    sure: bool = True              # the wording can only mean this, so an unknown name is asked about
    slider: bool = False           # "this slider": one setting of the node, not all of it
    loose: bool = False            # a thing was named and no node: it has to be in the scene


@dataclass(frozen=True)
class Found:
    action: str
    values: Mapping[str, Any] = field(default_factory=dict)
    asks: str | None = None
    options: tuple[str, ...] = ()
    left: tuple[str, ...] = ()


# -- the words -------------------------------------------------------------------------

_PATH = r"/[\w./-]*\w"
_NAME = r"(?:[A-Za-z_][\w.-]*\w|[A-Za-z_])"
#: A name, or the end of a path as "sub3/tint".
_TAILED = r"(?:(?:%s/)*%s)" % (_NAME, _NAME)
#: Words that stand for the selected node. Never read as a name.
_THIS = r"(?:this|it|that|here|(?:the |my )?(?:selected|current) (?:node|one|light|null|prim)|the selection|this (?:node|one|thing|light|null|wrangle|sop|lop|geo|geometry|object|control)|my selection)"
#: Never a node's name, even if a node is called that: the line is then about something else.
_NOT_NAMES = frozenset("""a an the my our your his her their its this that these those it he she they we you i me us everything
    anything nothing something someone everyone all any both one houdini solaris karma synapse usd render renders rendering viewport
    scene shot frame python vex memory disk ram gpu cpu so again then now and or but if when to in on at of for with yet
    there here too either""".split())


def is_said(words: str) -> bool:
    """Whether these words are one of the names the artist says for a value, as "point color"."""
    return words.removeprefix("the ") in _WORDS or words.removeprefix("the ") in _KNOWN


def _node(tag: str = "at") -> str:
    return (r"(?:(?P<%s_this>%s)|(?P<%s_the>the )?(?:node |null |light |prim )?(?P<%s>%s|(?!(?:this|it|that|here|my|the)\b)%s)"
            r"(?: node| null| light| sop| lop| prim)?)" % (tag, _THIS, tag, tag, _PATH, _TAILED))


def _on(tag: str = "at") -> str:
    return r"(?: (?:on|at|in|for|of|from) %s)" % _node(tag)


_AT, _MID = _on(), _on("mid")
#: Attributes every artist types bare. Case only matters for the ones that differ by it.
_KNOWN = {k.lower(): k for k in (
    "Cd", "Alpha", "N", "P", "Cs", "uv", "pscale", "orient", "width", "rest", "velocity", "density", "temperature",
    "v", "id", "up", "scale", "mass", "force", "age", "life", "piece", "class", "variant", "instancepath",
    "shop_materialpath", "displayColor", "displayOpacity", "primvars:displayColor")}
#: Said as words. The engine knows which attribute or light setting each one is.
_WORDS = {"color": "color", "colour": "color", "point color": "point Cd", "point colour": "point Cd", "vertex color": "vertex Cd",
          "prim color": "primitive Cd", "primitive color": "primitive Cd", "colors": "color", "colours": "color",
          "normal": "normals", "normals": "normals", "uvs": "uvs", "position": "P", "positions": "P", "velocity": "velocity",
          "opacity": "opacity", "alpha": "Alpha", "exposure": "exposure", "intensity": "intensity", "material": "material",
          "shader": "material", "material binding": "material", "material assignment": "material", "color temperature": "colorTemperature", "point scale": "pscale", "point size": "pscale",
          "transform": "transform", "visibility": "visibility", "purpose": "purpose", "focal length": "focalLength", "focus distance": "focusDistance",
          "aperture": "fStop", "f stop": "fStop", "f-stop": "fStop", "fstop": "fStop"}
_SAID = "|".join(sorted((re.escape(w) for w in _WORDS), key=len, reverse=True))
#: The attributes by the letters they are written in.
ATTRIBUTES = frozenset(_KNOWN.values())
_BARE = "|".join(sorted((re.escape(w) for w in _KNOWN), key=len, reverse=True))
_TYPED = r"(?:[fuvpi234]|s)?@(?P<at_name>[A-Za-z_]\w*)"
_KIND = r"(?:(?P<owner>point|prim|primitive|vertex|detail) )?"
_ATTR = (r"(?:(?:(?P<the>the|this|that|these|those|its|my|all the|all of the) )?%s(?:"
         r"(?P<typed>%s)|(?:attribute|attrib|primvar) (?P<named>[A-Za-z_][\w:]*)|(?P<group>group [A-Za-z_]\w*)|"
         r"(?P<named2>[A-Za-z_][\w:]*) (?:attribute|attrib|primvar)|(?P<group2>[A-Za-z_]\w*) group|"
         r"(?P<said>%s)|(?P<bare>%s)|(?P<other>[A-Za-z_][\w:]*))(?: values?)?)" % (_KIND, _TYPED, _SAID, _BARE))

_LEAD = (r"(?:(?:(?:show|tell) me|find(?: out| me)?|work out|figure out|check|see|i want to (?:know|see)|i need to (?:know|see|find(?: out)?)|"
         r"(?:do you |you )?know|any idea) )")
_SETS = (r"(?:made|makes?|making|sets?|setting|creates?|created|creating|writes?|wrote|writing|adds?|added|adding|changes|changed|"
         r"changing|modif(?:y|ies|ied)|overrides?|overwrites?|overwrote|assigns?|assigned|assigning|binds?|bound|drives?|driving|"
         r"controls?|controlling|overriding|overwriting|mess(?:es|ed|ing) with|gives?|gave|defines?|defined|edits?|edited|touches|touched|authors?|authored)")
_WHO = r"(?:what|who|which (?:node|light|sop|lop|wrangle|one|layer)s?|what (?:node|sop|lop|layer)s?)"
_BEEN = r"(?:come|comes|came|coming|set|made|created|changed|written|authored|assigned|bound|defined|added|modified|overridden|originate|originates|get set|gets set|getting set|get created|get assigned|get made)"
_FROM = r"(?: from| in| up)?(?: originally| first| exactly| actually)?"
_BACK = r"(?: back)?(?: to (?:its|the) (?:source|origin|start|root|beginning))?"

#: ``(what the line is, whether it names what it asks about)``. The whole line, politeness aside.
_TRACES = tuple(re.compile(says, re.I) for says in (
    r"%s?where(?: exactly)?(?:'s| is| are| does| do| did| was| were) %s%s?(?: being| getting)? %s%s%s?" % (_LEAD, _ATTR, _MID, _BEEN, _FROM, _AT),
    r"%swhere(?: exactly)? %s%s? (?:(?:is|are|was|were|gets?|got) )?%s%s%s?" % (_LEAD, _ATTR, _MID, _BEEN, _FROM, _AT),
    r"%s?(?:where|how) (?:does|did|do) %s get (?:its|the|that|this|their) %s%s" % (_LEAD, _node(), _ATTR.replace("<the>", "<the2>"), _FROM),
    r"%s?%s(?: is| are|'s)? %s %s%s?(?: like (?:this|that)| here)?" % (_LEAD, _WHO, _SETS, _ATTR, r"(?: (?:on|at|in|for|of|to) %s)" % _node()),
    r"%s?(?:what(?:'s| is| was| are) )?(?:the )?(?:source|origin) of %s%s?" % (_LEAD, _ATTR, _AT),
    r"%s?%s(?: is| are|'s) responsible for %s%s?" % (_LEAD, _WHO, _ATTR, _AT),
    r"%s?what (?:gives|gave) %s (?:its|the|that|this|their) %s" % (_LEAD, _node(), _ATTR.replace("<the>", "<the2>")),
    r"(?:trace|track down) %s%s%s?" % (_ATTR, _BACK, _AT),
    r"(?:trace|track|follow) %s back%s?(?: to (?:its|the) (?:source|origin|start))?" % (_ATTR, _AT),
    r"(?:trace|follow) %s'?s? %s" % (_node(), _ATTR.replace("<the>", "<the2>")),
))

_NOTHING = r"(?:nothing (?:happen(?:s|ed|ing)?|chang(?:e|es|ed|ing)|updat(?:es|ed)|moved?|is happening|is changing|at all happened)|(?:it )?(?:does|did|has|had|is) nothing|it didn'?t (?:do anything|change anything|work)|(?:it )?(?:has|had) no effect|i (?:don'?t|can'?t|do not) see (?:it|any(?:thing| change| difference)|a (?:change|difference))|i see no (?:change|difference)|there(?:'s| is| was) no (?:change|difference|effect))"
_IDLE = r"(?:do(?:es|ing)? nothing|not do(?:ing)? anything|do(?:es)? not do anything|ha(?:ve|s|ving) no effect|not hav(?:e|ing) (?:any|an) effect|not chang(?:e|ing) (?:anything|the result)|chang(?:e|ing) nothing|not affect(?:ing)? anything|make no difference|not mak(?:e|ing) (?:a|any) difference|not show(?:ing)?(?: up)?|not (?:visible|updating)|(?:being )?ignored|not (?:taking|take) effect)"
_ANY = r"(?:do(?:ing)? anything|hav(?:e|ing) (?:any|an) effect|chang(?:e|ing) anything|chang(?:e|ing) the result|affect(?:ing)? anything|show(?:ing)? up|show|mak(?:e|ing) (?:a|any) difference|(?:take|taking) effect|do(?:ing)? a thing|visible)"
_SETTING = r"(?:the |my |its )?(?P<what>[A-Za-z][\w:-]*(?: [\w:-]+){0,2}?)(?: (?:slider|parameter|parm|setting|value))?"
_TOUCHED = r"(?:chang(?:ed|e|ing)|mov(?:ed|e|ing)|set|setting|adjust(?:ed|ing)?|tweak(?:ed|ing)?|drag(?:ged|ging)?|turn(?:ed|ing)? (?:up|down)|rais(?:ed|e|ing)|lower(?:ed|ing)?|increas(?:ed|e|ing)|push(?:ed|ing)?|crank(?:ed|ing)?(?: up)?|edit(?:ed|ing)?)"
_CHANGE = r"(?:(?:my|the|this|that) (?:change|edit|tweak)s?)"
_TO = r"(?: (?:up|down|to -?[\d.]+|a lot|a bit))?"
_WHYS = tuple(re.compile(says, re.I) for says in (
    r"(?:so )?why(?: (?:did|does|is|has))? nothing (?:chang(?:e|es|ed|ing)|happen(?:s|ed|ing)?|updat(?:e|es|ed|ing))(?: here)?%s?" % _AT,
    r"why (?:did|does) nothing (?:change|happen|update) when i (?:change|move|set|adjust|tweak|drag|raise|lower|edit)(?:e?d)? %s(?: (?:on|of|in) %s)?" % (_SETTING, _node()),
    r"(?:i|i've|i have|we|we've)(?: just)? %s %s (?:on|of|in) %s%s,?(?: (?:and|but|yet|now))? %s(?:,? why)?" % (_TOUCHED, _SETTING, _node(), _TO, _NOTHING),
    r"(?:i|i've|i have|we|we've)(?: just)? %s %s%s,?(?: (?:and|but|yet))? %s(?:,? why)?" % (_TOUCHED, _SETTING, _TO, _NOTHING),
    r"why (?:does|is|do|are|did) (?:(?:changing|moving|setting|adjusting) )?%s (?:on|of|in) %s %s" % (_SETTING, _node(), _IDLE),
    r"why (?:doesn'?t|isn'?t|does not|didn'?t|won'?t) (?:(?:changing|moving|setting|adjusting) )?%s (?:on|of|in) %s %s" % (_SETTING, _node(), _ANY),
    # A setting in two or three words, as the pane writes it: "Size X". It has to be on the selected node.
    r"(?:so )?why(?: (?:did|does|is|has))? nothing (?:chang(?:e|es|ed|ing)|happen(?:s|ed|ing)?|updat(?:e|es|ed|ing)) (?:on|with|for|to|from) %s" % _SETTING,
    r"why (?:does|is|did) %s %s" % (_node(), _IDLE),
    r"why (?:doesn'?t|isn'?t|does not|didn'?t|won'?t) %s %s" % (_node(), _ANY),
    r"why (?:can'?t|don'?t|do not|cannot) (?:i|we) see (?:any(?:thing| change| difference| effect)(?: from| on| of)? |the (?:change|effect|result) (?:on|of|from) )?%s" % _node(),
    r"why (?:is|are|does|did|do) %s%s? %s" % (_CHANGE, r"(?: (?:to|on|in|at) %s)" % _node(), _IDLE),
    r"why (?:isn'?t|aren'?t|doesn'?t|didn'?t|don'?t|won'?t) %s%s? %s" % (_CHANGE, r"(?: (?:to|on|in|at) %s)" % _node(), _ANY),
    r"why (?:is|are|does|did) %s to %s (?:on|of|in) %s %s" % (_CHANGE, _SETTING, _node(), _IDLE),
    r"why (?:isn'?t|doesn'?t|didn'?t|won'?t) %s to %s (?:on|of|in) %s %s" % (_CHANGE, _SETTING, _node(), _ANY),
    r"why (?:isn'?t|aren'?t|doesn'?t|didn'?t|don'?t|won'?t) %s %s(?: (?:on|in|at) %s)?" % (_CHANGE, _ANY, _node()),
    r"why am i not seeing (?:%s|any (?:change|difference|effect))%s?" % (_CHANGE, _AT),
    r"%s (?:isn'?t|aren'?t|doesn'?t|didn'?t|won'?t) %s%s?(?:,? why)?" % (_CHANGE, _ANY, _AT),
    r"%s (?:isn'?t|doesn'?t|does not|is not) %s,? why" % (_node(), _ANY),
    r"%s (?:does nothing|has no effect),? why" % _node(),
    r"nothing (?:happens|changes|happened|changed|updates) when i (?:change|move|set|adjust|tweak|drag|raise|lower|edit|changed|moved|raised|lowered) %s (?:on|of|in) %s" % (_SETTING, _node()),
    r"is %s (?:even |actually |really )?doing anything(?: at all)?" % _node(),
    r"why (?:does|did|is) (?:changing|moving|dragging|adjusting) (?:this|the|that) (?:slider|setting|parameter|parm)(?: on %s)? %s" % (_node(), _IDLE),
    r"why (?:does|is|did) (?:(?:changing|moving|setting|adjusting|dragging) )?%s %s" % (_SETTING, _IDLE),
    r"why (?:doesn'?t|isn'?t|does not|didn'?t|won'?t) (?:(?:changing|moving|setting|adjusting|dragging) )?%s %s" % (_SETTING, _ANY),
    r"%s (?:does nothing|has no effect|doesn'?t do anything|isn'?t doing anything),? why" % _SETTING,
    r"(?:(?:changing|moving|adjusting|dragging|setting) )?%s (?:on|of|in) %s %s(?:,? why)?" % (_SETTING, _node(), r"(?:does nothing|does not do anything|doesn'?t do anything|has no effect|doesn'?t change anything|changes nothing|makes no difference)"),
))

_DRIVES = r"(?:drive|reach|affect|feed|feed into|influence|touch|control|connect to|go into|flow into|end up in)"
_SLIDER = r"(?:slider|parameter|parm|setting|control|knob)"
_USES = (r"(?:uses|use|used|is using|are using|depends? on|references?|reads?(?: from)?|is reading|relies on|rely on|refers? to|listens? to|"
         r"links? to|is linked to|is driven by|are driven by|is fed by|is affected by|is connected to|pulls? from|imports?|points? (?:to|at))")
_REACHES = tuple(re.compile(says, re.I) for says in (
    r"%s?what(?: all| else| nodes?)? (?:does|do|will|would|can) (?:this|the|that) (?P<slider>%s)(?: (?:on|of|in) %s)? %s" % (_LEAD, _SLIDER, _node(), _DRIVES),
    r"%s?what(?: all| else| nodes?)? (?:does|do|will|would|can) %s (?:on|of|in) %s %s" % (_LEAD, _SETTING, _node(), _DRIVES),
    r"%s?what(?: all| else| nodes?)? (?:does|do|will|would|can) %s %s" % (_LEAD, _node(), _DRIVES),
    r"%s?(?:what|who|which nodes?|what nodes?)(?: all| else)? %s %s" % (_LEAD, _USES, _node()),
    r"%s?what(?: else)?(?:'s| is) %s (?:driving|feeding|affecting|influencing|controlling|connected to|wired (?:in)?to|linked to)" % (_LEAD, _node()),
    r"(?:is|are) (?:anything|any nodes?|something)(?: else)? (?:using|reading(?: from)?|referencing|depending on|relying on|linked to|driven by|connected to) %s" % _node(),
    r"(?:does|do) (?:anything|any nodes?|something)(?: else)? (?:use|read(?: from)?|reference|depend on|rely on|link to|refer to) %s" % _node(),
    r"(?:list|show me|find) (?:everything|all the nodes|all nodes|every node|the nodes)(?: that)? (?:uses|use|using|references?|referencing|depends? on|reads?(?: from)?) %s" % _node(),
    r"%s?who's (?:using|reading(?: from)?|referencing) %s" % (_LEAD, _node()),
    r"%s?where(?:'s| is| else is| all is) %s (?:used|referenced|being used|read|wired|connected|imported)" % (_LEAD, _node()),
    r"%s?what(?:'s| is) (?:downstream (?:of|from)|driven by|fed by|linked to|connected to|using|reading|affected by|after) %s" % (_LEAD, _node()),
    r"what (?:breaks|would break|will break|else breaks|happens downstream|do i break|would i break) if i (?:delete|remove|change|bypass|touch|move|rename) %s" % _node(),
))

# Who touched it: only what was done, in the past. "Who sets" and "who is overriding" ask which node, and are a trace.
# A line with a value in it, a second job or another subject fits none of these.
_DONE = r"(?:touch(?:ed)?|chang(?:ed|e)|edit(?:ed)?|modif(?:ied|y)|set|mov(?:ed|e)|adjust(?:ed)?|tweak(?:ed)?)"
_PAST = r"(?:touched|changed|edited|modified|moved|adjusted|tweaked)"
_OURS = r"(?:synapse|the ai)"
_THAT = (r"(?:(?P<at_this>this|it|that|(?:this|that) (?:node|one|thing|light|camera|material|setting|value)|"
         r"(?:the |my )?(?:selected|current) (?:node|one|light)|the selection))")
_WHAT = r"(?:the |its |my |this |that )?(?P<what>[A-Za-z][\w:-]*(?: (?!on |of |in )[\w-]+){0,2})"
_OF = (r"(?:(?P<at_this2>(?:this|that|it)(?: (?:node|one|light|camera))?)|(?P<the>the |my )?(?:node |light |prim )?"
       r"(?P<at>%s|(?!(?:this|it|that|here|my|the)\b)%s)(?: node| light| lop| sop| prim)?)") % (_PATH, _TAILED)
_TARGET = r"(?:%s|%s (?:on|of|in|for|to|at) %s|%s)" % (_THAT, _WHAT, _OF, _OF.replace("at_this2", "at_this3").replace("<at>", "<at2>").replace("<the>", "<the2>"))
_WHOS = tuple(re.compile(says, re.I) for says in (
    r"who(?:'s| has| was it that)? %s %s" % (_PAST, _TARGET),
    r"(?:did|has) %s %s %s" % (_OURS, _DONE, _TARGET),
    r"(?:did|has) %s (?:do|done) (?P<at_this>this|it|that)(?: to (?:this|that|it))?" % _OURS,
    r"(?:is|was) (?P<at_this>this|it|that) (?:changed|set|made|edited|done|touched) by %s" % _OURS,
    r"what (?:did|have|has) (?:you|%s) %s (?:on|to|in|at) %s" % (_OURS, _DONE, _OF.replace("at_this2", "at_this")),
    r"who (?:has )?%s the (?P<at2>%s) (?P<what>exposure|intensity|color|colour|color temperature)" % (_PAST, _NAME),
))


def _who(text: str) -> Form | None:
    for says in _WHOS:
        found = says.fullmatch(text)
        if not found:
            continue
        got = found.groupdict()
        what = " ".join((got.get("what") or "").split())
        at = got.get("at") or got.get("at2") or ""
        pointer = next((got[k] for k in ("at_this", "at_this2", "at_this3") if got.get(k)), "")
        words = what.lower().split()
        if at and not _names_a_node(at) or words and (words[-1] in _NOT_NAMES or words[0] in _NOT_NAMES):
            continue
        if what.lower() in {a.lower() for a in ATTRIBUTES}:
            continue                              # "who touched N": geometry, which the trace answers
        if not what and (got.get("the") or got.get("the2")) and _is_plain_word(at):
            continue                              # "who changed the file": a thing, not a node of the scene
        # A bare "it" or "that" may be about something just said, so it needs a selected node.
        return Form(WHO, what, at, sure=pointer.lower() not in ("", "it", "that") and " " in pointer,
                    loose=bool(what) and not at and not pointer)
    return None


#: Where the thing itself comes from. Which value of it is meant is asked, as for /trace alone.
_WHENCE = re.compile(r"%s?where (?:does|did) (?P<this>this|this node|this geo|this geometry|the selected node|the selection) come from(?: originally)?" % _LEAD, re.I)

_LEARNS = tuple((re.compile(says, re.I), mode) for says, mode in (
    (r"what do (?:these|the|its|all these|my) (?:sliders|parameters|parms|settings|controls)(?: (?:on|of|in) %s)? (?:do|really do|actually do)" % _node(), "xray"),
    (r"(?:which|what) (?:of (?:these|the) )?(?:sliders|parameters|parms|settings|controls)(?: (?:on|of|in) %s)? (?:matter|matters|matter most|matter the most|do anything|do the most|do something)" % _node(), "xray"),
    (r"(?:x-?ray|test) (?:the sliders (?:on|of) )?%s" % _node(), "xray"),
    (r"learn %s" % _node(), "learn"),
    (r"(?:make|build|create|train|give me) a (?:fast|faster|quick|learned|real[- ]?time) (?:copy|version|stand-?in|approximation) of %s" % _node(), "learn"),
))
#: "Model" alone is a character, or the language model. The line has to say ONNX or machine learning,
#: name a node called that, or use the one wording nobody says of a character: what it expects.
_ML = r"(?:onnx|ml|machine[- ]learning|neural)"
_MY = r"(?:this|that|the|my)"
_ONNX = (r"(?:%s (?:(?:onnx|ml|neural|regression|onnx runtime|ml regression)(?: inference)?|inference) (?:node|sop|cop|model|file)(?: (?:on |in |called )?(?P<at>%s|%s))?|"
         r"(?:the node )?(?P<at2>/[\w./-]*onnx[\w.-]*|(?=\w*onnx)(?!onnx\b)[A-Za-z_]\w*)|(?:the|my|this) (?:onnx )?model (?:on|in) (?:the node )?(?P<at3>%s|%s))"
         % (_MY, _PATH, _NAME, _PATH, _NAME))
_WANT = r"(?:expect|want|take|need|require)s?"
_INPUTS = r"(?:(?:input |tensor )?(?:shapes?|size|data|values?|attributes?)|inputs?(?: and outputs?)?|tensors?|kind of (?:data|input))"
_BROKEN = r"(?:fail(?:s|ed|ing)?|error(?:s|ed|ing)?(?: out)?|break(?:s|ing)?|broken|red|not work(?:ing)?|not cook(?:ing)?|not run(?:ning)?|not load(?:ing)?|(?:giv(?:e|es|ing)|throw(?:s|ing)?)(?: me)? (?:an |this )?errors?)"
_MODELS = tuple((re.compile(says, re.I), mode) for says, mode in (
    (r"%s?(?:what|how many)(?: %s)? (?:does|do|did) %s model expects?(?: as (?:an )?input)?" % (_LEAD, _INPUTS, _MY), "expects"),
    (r"%swhat %s model expects" % (_LEAD, _MY), "expects"),
    (r"%s?(?:what|how many)(?: %s)? (?:does|do|did) %s %s(?: as (?:an )?input)?" % (_LEAD, _INPUTS, _ONNX, _WANT), "expects"),
    (r"%swhat %s %s(?: as (?:an )?input)?" % (_LEAD, _ONNX, _WANT), "expects"),
    (r"%s?what(?:'s| is| are) the (?:inputs?|outputs?|input shapes?|inputs? and outputs?) (?:of|to|for|on) %s" % (_LEAD, _ONNX), "expects"),
    (r"(?:so )?why (?:doesn'?t|won'?t|didn'?t|does not|isn'?t|can'?t) %s (?:work(?:ing)?|run(?:ning)?|cook(?:ing)?|load(?:ing)?)" % _ONNX, ""),
    (r"(?:so )?why (?:does|did|is|do) %s (?:always |still )?%s" % (_ONNX, _BROKEN), ""),
    (r"%s (?:doesn'?t work|does not work|won'?t cook|fails|is broken|is red),? why" % _ONNX, ""),
    (r"what(?:'s| is) wrong with %s" % _ONNX, ""),
    (r"check %s" % _ONNX, ""),
    (r"(?:does|will|would) (?:this|the|my) (?:onnx )?model fit (?:this|the|my) (?:onnx )?node", ""),
    (r"(?:does|will|would) %s (?:onnx )?model fit(?: here)?" % _MY, ""),
    (r"(?:is|are) %s onnx (?:model|file) compatible(?: with (?:this|the|my) (?:onnx )?node)?" % _MY, ""),
    (r"(?:does|will|would) %s onnx (?:model|file) (?:match|work with) (?:this|the|my) (?:data|geometry|node|input|inputs)" % _MY, ""),
    (r"%s?(?:what|which)(?: %s)? models (?:does|do) %s scene (?:use|depend on)" % (_LEAD, _ML, _MY), "scene"),
    (r"%s?(?:what|which) onnx (?:models?|files?) (?:does|do) %s scene (?:use|load|reference|need|depend on)" % (_LEAD, _MY), "scene"),
    (r"%s?(?:what|which) %s (?:models?|files?|nodes?) are (?:there |used |loaded )?in %s scene" % (_LEAD, _ML, _MY), "scene"),
    (r"(?:list|show(?: me)?|find) (?:all |every |all the |all of the |the )(?:onnx|ml) (?:models?|files?|nodes?)(?: (?:used )?in %s scene)?" % _MY, "scene"),
    (r"%s?(?:what|which) nodes? (?:use|uses|run|runs|load|loads) (?:an? |the |any )?(?:%s (?:models?|files?)|neural networks?)" % (_LEAD, _ML), "scene"),
    (r"%s?where (?:are|is) (?:the |any |an )?onnx (?:models?|files?) used(?: in %s scene)?" % (_LEAD, _MY), "scene"),
    (r"(?:does %s scene use|are there|is there) (?:any|an) onnx (?:models?|files?|nodes?)(?: in %s scene)?" % (_MY, _MY), "scene"),
))


def _model(text: str) -> Form | None:
    for says, mode in _MODELS:
        found = says.fullmatch(text)
        if not found:
            continue
        got = found.groupdict()
        at = next((got[tag] for tag in ("at", "at2", "at3") if got.get(tag)), "")
        if mode == "scene":
            return Form(MODEL, mode)
        if at.lower() in ("this", "it", "here"):
            at = ""
        if at and (not _names_a_node(at) or _is_plain_word(at)):
            continue
        return Form(MODEL, mode, at)
    return None


#: Cheap, and errs to yes. The panel reads the scene only for a line this finds.
MIGHT = re.compile(
    r"onnx|model fit|\bsynapse\b|\bthe ai\b|\bdid you\b|\bhave you\b|\b(?:where|how did|how many|everything|trace|track down|follow|dive|source|origin|who|which|what|why|nothing|anything|no effect|no change|(?:don'?t|can'?t) see|showing|show up|no difference|learn|x-?ray|fast(?:er)? copy|"
    r"(?:fast|faster|quick|learned|real[- ]?time) (?:copy|version|stand-?in|approximation)|does nothing|sliders?)\b", re.I)


def plain(line: str) -> str:
    """The line without the polite words, in the letters it was typed in: ``P`` and ``p`` are
    two attributes. ``words.norm`` isn't used because it also rewrites parts of node names."""
    text = unicodedata.normalize("NFC", line or "")
    for old, new in (("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"'), ("\u00a0", " ")):
        text = text.replace(old, new)
    text = " ".join(text.split()).strip(" .!?")
    if len(text.lower()) != len(text):
        return text
    start = commands._BEFORE.match(text.lower())
    text = text[start.end():] if start else text
    end = commands._AFTER.search(text.lower())
    return (text[:end.start()] if end else text).strip(" ,.!?")


def _what(got: dict) -> tuple[str, bool]:
    """The attribute the line asks about, and whether it can be nothing else."""
    owner = {"prim": "primitive"}.get((got.get("owner") or "").lower(), (got.get("owner") or "").lower())
    typed = got.get("at_name") or got.get("named") or got.get("named2")
    group = got.get("group") or got.get("group2")
    if group:
        name, sure = (group if group.lower().startswith("group ") else "group " + group), True
        if name.split()[1].lower() in _NOT_NAMES:
            return "", False
    elif typed:
        name, sure = typed, typed.lower() not in _NOT_NAMES
        if not sure:
            return "", False
    elif got.get("said"):
        said = " ".join(got["said"].lower().split())
        name, sure = _WORDS[said], True
        if owner and name == "color":
            name = "Cd"
    elif got.get("bare"):
        bare = got["bare"]
        name, sure = _KNOWN[bare.lower()], True
        if got.get("the") and bare.lower() not in ("cd", "n", "p", "uv", "pscale", "orient", "displaycolor", "v"):
            sure = False                          # "the life", "the force": more likely the word
    else:
        name, sure = got.get("other") or "", False
    return ("%s %s" % (owner, name)).strip(), sure


def _at(got: dict, names=("at", "mid")) -> tuple[str, bool]:
    """The node as typed, and whether the line pointed at one at all."""
    for tag in names:
        if got.get(tag):
            return got[tag], True
        if got.get(tag + "_this"):
            return "", True
    return "", False


#: Things artists talk about in general. "What does roughness affect" is a lesson even in a scene
#: that has a node called roughness. A path, or "the node roughness", still means the node.
_TOPICS = frozenset("""color colour noise render camera light lights lighting shadow shadows smoke fire water pyro geometry exposure
    intensity roughness metalness displacement curve gpu cpu memory file files vex python vellum rbd flip mantra gravity wind
    material materials texture textures density temperature velocity normals pscale volume volumes motion blur samples
    denoiser depth fog car hair fur skin""".split())


def _a_topic(at: str) -> bool:
    return at.lower() in _TOPICS


def _names_a_node(at: str) -> bool:
    return at.lower() not in _NOT_NAMES


_COMMON = frozenset("color colour colors colours normal normals position positions opacity material shader exposure intensity transform "
                    "visibility purpose velocity density temperature width age life mass force scale rest up id class piece".split())


def _trace(text: str) -> Form | None:
    for says in _TRACES:
        found = says.fullmatch(text)
        if not found:
            continue
        got = found.groupdict()
        at, pointed = _at(got)
        what, sure = _what(got)
        if _a_topic(at) and (got.get("at_the") or got.get("mid_the")):
            continue                              # "the density of the smoke"
        article = got.get("the") or got.get("the2")
        if not what or at and not _names_a_node(at):
            continue
        if got.get("other") and (article or not at or what.lower() in _NOT_NAMES or _is_plain_word(what)):
            continue                              # "where does the noise come from": a thing, not an attribute
        if not pointed and not sure:
            continue
        if not pointed and not article and what.lower() in _COMMON:
            continue                              # "where does color come from" is a lesson
        if got.get("at_this", "") == "it" and re.match(r"(?:\w+ me )?what (?:gives|gave)", text, re.I):
            continue                              # "what gives it that color" is about the look
        # "on OUT2" is a name that isn't there. "in the pipeline" was never a node.
        loose = bool(got.get("at_the") or got.get("mid_the")) or bool(re.search(r"\b(?:in|of|for|from) %s\b" % re.escape(at), text)) if at else False
        return Form(TRACE, what, at, sure=not loose)
    return None


#: One word that is no attribute's name, though it stands where one would.
_PLAIN_WORDS = frozenset("""noise light lights shadow shadows flicker flickering geometry geo mesh smoke fire water dust particles points
    grain error errors warning lag crash problem issue artifacts artifact seam seams spill glow hair fur texture textures reflection
    reflections highlight highlights displacement data stuff motion movement animation curve curves path paths rays camera image
    version file files money gravity wind heat sound edge edges fog haze banding fireflies black white red green blue pink""".split())


def _is_plain_word(what: str) -> bool:
    return what.split()[-1].lower() in _PLAIN_WORDS


#: "I changed the version and nothing happened" isn't about a setting on a node.
_NOT_SETTINGS = frozenset("""samples resolution samplers version versions file files model models scene renderer engine license driver drivers preferences prefs
    preference color scheme theme desktop layout font mind plan name names everything anything it this that them code frame camera
    range install environment variable workspace settings shot project job path render houdini computer monitor""".split())


def _why(text: str) -> Form | None:
    for says in _WHYS:
        found = says.fullmatch(text)
        if not found:
            continue
        got = found.groupdict()
        at, pointed = _at(got)
        what = " ".join((got.get("what") or "").split())
        words = what.lower().split()
        if at and not _names_a_node(at) or _a_topic(at) and not what or words and (words[-1] in _NOT_NAMES or words[0] in ("a", "an") or "to" in words):
            continue
        if what and not pointed and set(words) & _NOT_SETTINGS:
            continue
        nothing = not at and not what
        what = "" if what.lower() in ("settings", "setting", "value", "values", "slider") else what
        in_prose = bool(got.get("at_the"))         # "on the table": a name only if a node has it
        return Form(WHY, what, at, sure=nothing or bool(what) and not in_prose, loose=bool(what) and not pointed)
    return None


def _reach(text: str) -> Form | None:
    for says in _REACHES:
        found = says.fullmatch(text)
        if not found:
            continue
        got = found.groupdict()
        at, pointed = _at(got)
        what = " ".join((got.get("what") or "").split())
        if at and not _names_a_node(at) or _a_topic(at) and not what or what.lower() in _NOT_NAMES and what:
            continue
        slider = bool(got.get("slider"))
        if re.match(r"who", text, re.I) and not at:
            continue                              # "who's reading this" is about a person
        if not pointed and not slider:
            continue
        if got.get("at_this") and got["at_this"].lower() in ("it", "that", "here") and not slider:
            continue                              # "what does it affect": it was talked about, not selected
        return Form(REACH, what, at, sure=slider, slider=slider)
    return None


def _whence(text: str) -> Form | None:
    return Form(TRACE) if _WHENCE.fullmatch(text) else None


def _learn(text: str) -> Form | None:
    for says, mode in _LEARNS:
        found = says.fullmatch(text)
        if found:
            at, pointed = _at(found.groupdict())
            if at and not _names_a_node(at) or found.groupdict().get("at_this", "") in ("it", "that", "here"):
                continue
            return Form(LEARN, "", at, mode, sure=not at)
    return None


def learning() -> bool:
    """Learning a node is a trial, off until it is switched on."""
    from synapse.dive.learn import enabled
    return bool(enabled())


def form(line: str) -> Form | None:
    """What the words ask for, before anything in the scene is looked at."""
    if not line or "\n" in line.strip() or len(line) > _LONGEST or not MIGHT.search(line):
        return None
    text = plain(line)
    if not text or re.search(r"[\"`{};]", text):
        return None
    got = _model(text) or _who(text) or _trace(text) or _why(text) or _reach(text) or _whence(text)
    return got or (_learn(text) if learning() else None)


# -- the node ---------------------------------------------------------------------------

def _name(path: str) -> str:
    return path.rstrip("/").rpartition("/")[2]


def _called(path: str, at: str) -> bool:
    """Whether ``at``, a name or the end of a path, is what ``path`` ends in. Whole parts only."""
    return ("/" + path.lower().strip("/")).endswith("/" + at.lower())


def named(at: str, world: World) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``(nodes, prims)`` the typed name or path fits, in the letters of the scene."""
    if at.startswith("/"):
        nodes = tuple(k.path for k in world.things if k.kind == NODE and k.path == at)
        prims = tuple(k.path for k in world.things if k.kind == PRIM and k.path == at)
        return nodes, prims
    nodes = [k.path for k in world.things if k.kind == NODE and _called(k.path, at)]
    nodes = [p for p in nodes if p.endswith(at)] or nodes
    prims = [k.path for k in world.things if k.kind == PRIM and _called(k.path, at)]
    prims = [p for p in prims if p.endswith(at)] or prims
    return tuple(dict.fromkeys(nodes)), tuple(dict.fromkeys(prims))


def spoken(names: Iterable[str], world: World) -> tuple[str, ...]:
    """The nodes one of these names is said for: "key light" for key_light or keyLight."""
    said = {re.sub(r"[ _.-]+", "", name).lower() for name in names if "/" not in name}
    return tuple(dict.fromkeys(k.path for k in world.things if k.kind == NODE
                               and re.sub(r"[_.-]+", "", k.path.rsplit("/", 1)[-1]).lower() in said))


#: These work the node: it is cooked over and over, or something is added to the scene.
_WRITES = (LEARN, BUILD)


def _meant(nodes: tuple[str, ...], world: World, action: str) -> str:
    """The one of the nodes so called that the line means, or "" to ask.

    A selected one is meant. A sole one is, when nothing that could share its name is unread.
    Of several, a question takes the one directly in the open network; work asks."""
    picked = [p for p in nodes if p in world.selection]
    if len(picked) == 1:
        return picked[0]
    writes = action in _WRITES
    if len(nodes) == 1:
        return nodes[0] if world.read and not (writes and world.unlisted) else ""
    if writes or not world.read or not world.network_known:
        return ""
    here = [p for p in nodes if p.rpartition("/")[0] == world.network]
    return here[0] if len(here) == 1 else ""


def _values(got: Form) -> dict:
    values: dict = {"what": got.what} if got.what else {}
    if got.mode:
        values["mode"] = got.mode
    if got.slider:
        values["slider"] = True
    return values


def place(got: Form, world: World) -> Found | None:
    if got.action == TRACE and not got.what:        # "where does this come from", or /trace alone
        found = place(replace(got, action=REACH), world)
        return Found(TRACE, found.values, "what") if found else None
    if got.loose:
        # "I moved the chair and nothing happened" is about a chair. The selected node answers only
        # when it has such a setting; a node of that name is the thing itself.
        thing = re.sub(r"^(?:this|that|these|those|the|a) ", "", got.what, flags=re.I)
        fits = bool(named(thing, world)[0])     # a node: a primitive's name isn't one to ask about
        held = any(path in world.holds for path in world.selection)
        if not held and any(path in world.called for path in world.selection):
            got = Form(got.action)                  # "the box" is the selected box itself
        elif fits and not held:
            got = Form(got.action, "", thing)
        elif not held and (world.selection or thing.lower() not in _WORDS and thing.lower() not in _KNOWN):
            return None
    if got.action in (WHY, REACH, WHO) and got.at and not got.what and "/" not in got.at and not named(got.at, world)[0] \
            and any(path in world.holds for path in world.selection):
        got = replace(got, what=got.at, at="", slider=False)        # "on sizex": a setting of the selected node
    values = _values(got)
    if got.action == MODEL and not got.at and (got.what == "scene" or not world.selection):
        return Found(got.action, {**values, "node": "/"})       # there are never many: the read finds them all
    if not got.at:
        if len(world.selection) == 1:
            return Found(got.action, {**values, "node": world.selection[0]})
        if got.action == WHO and not world.selection and not got.sure:
            return None
        return Found(got.action, values, "node", world.selection[:9])
    nodes, prims = named(got.at, world)
    if got.action == WHO and not nodes and not prims:       # the pattern leaves "light" out of "the key light"
        nodes = spoken((got.at, got.at + " light", got.at + " camera"), world)
    if nodes:
        node = _meant(nodes, world, got.action)
        if node:
            return Found(got.action, {**values, "node": node})
        return Found(got.action, values, "node", nodes[:9])
    if got.at.startswith("/"):
        # A node inside a locked asset, a setting, or a prim. Only the scene itself can tell.
        return Found(got.action, {**values, "node": got.at})
    if prims and got.action in (TRACE, WHO):
        if len(prims) == 1:
            return Found(got.action, {**values, "node": prims[0]})
        return Found(got.action, values, "node", prims[:9])
    if prims or got.sure:
        return Found(got.action, values, "node", (), (got.at,))
    return None


def _value(words: str) -> str:
    """The engine's name for a value said in words: "colour" is color, "point scale" is pscale."""
    low = words.lower()
    return _WORDS.get(low) or _KNOWN.get(low, "")


#: What only the stage holds. "The hero material" is bound to the prim, whatever /obj/hero is.
_ON_STAGE = frozenset(("material", "exposure", "intensity", "colorTemperature", "purpose", "visibility"))


def _on_the_stage(got: "dive_plain.Plain", world: World) -> "dive_plain.Plain":
    if got.action != TRACE or got.setting or got.what not in _ON_STAGE or not got.node.startswith("/obj/"):
        return got
    kind = next((k.type for k in world.things if k.path == got.node), "")
    prims = named(_name(got.node), world)[1]
    if re.match(r"hlight|envlight|cam\b|geo\b", kind) and got.what != "material":
        return got
    if len(prims) == 1:
        return replace(got, node=prims[0])
    if prims or any(p.startswith("/stage/") for p in world.selection):
        return replace(got, node="", nodes=(prims or (*world.selection[:4], got.node)))
    return got


def _in_plain_words(line: str, world: World) -> Found | None:
    got = dive_plain.read(line, world, _value) or no_change.read(line, world, _value)
    if got is None:
        return None
    values: dict = {"what": got.what} if got.what else {}
    got = _on_the_stage(got, world)
    if got.setting and got.action == TRACE:
        values["setting"] = True
    if got.slider:
        values["slider"] = True
    if got.node:
        return Found(got.action, {**values, "node": got.node})
    return Found(got.action, values, "node", got.nodes[:9])


def read(line: str, world: World) -> Found | None:
    """The question that is all of the line. "Don't change anything" is an order, and no complaint that nothing changed."""
    found = _read_whole(line, world)
    if found and found.action == WHY:
        rest = no_change.without_hands_off(line)
        if rest != line:
            found = _read_whole(rest, world) if rest else None
            return found if found and found.action == WHY else None
    return found


def _read_whole(line: str, world: World) -> Found | None:
    line = dive_plain.placed(line, world)
    if line is None:
        return None
    got = form(line)
    found = got and place(got, world)
    if found and got.action != MODEL and dive_plain.only_a_place(line, found.values.get("node", ""), world):
        found = None
    return found or _in_plain_words(line, world)


def might(line: str) -> bool:
    """Whether the words could be one of these questions, before anything in the scene is looked at."""
    return form(line) is not None or dive_plain.hears(line) or dive_plain.hears_model(line) or no_change.hears(line)


_ANSWER = re.compile(r"(?:(?:the|on|use|it's|its|i mean|i meant|node) )*(?P<at>%s|%s)(?: node| one)?" % (_PATH, _TAILED), re.I)


def answer(line: str, values: Mapping[str, Any], options: tuple[str, ...], world: World) -> Found | dict | None:
    """The node, typed as the answer to "which node?". A ``Found`` asks again among several."""
    text = plain(line)
    if re.fullmatch(_THIS, text, re.I) and len(world.selection) == 1:
        return {**values, "node": world.selection[0]}
    said = _ANSWER.fullmatch(text)
    if not said or not _names_a_node(said["at"]):
        return None
    at = said["at"]
    near = () if at.startswith("/") else tuple(p for p in options if _called(p, at))
    nodes, prims = named(at, world)
    fits = near or nodes or prims
    if len(fits) == 1:
        return {**values, "node": fits[0]}
    if fits:
        return Found("", values, "node", fits[:9])
    return {**values, "node": at} if at.startswith("/") else None


# -- /trace, /why and /reach ------------------------------------------------------------

SLASH = re.compile(r"\s*/(trace|why|reach|who)(?:\s+(.*\S))?\s*", re.I | re.S)
_SLASH_ACTION = {"trace": TRACE, "why": WHY, "reach": REACH, "who": WHO}


def slash(line: str, world: World) -> Found | None:
    """"/trace Cd on OUT", "/trace OUT Cd", "/why noise1", "/reach". The order was given, so the
    words may be loose: what fits a node is the node, the rest is what to look for."""
    said = SLASH.fullmatch(line or "")
    if not said:
        return None
    action, rest = _SLASH_ACTION[said.group(1).lower()], (said.group(2) or "").strip(" ?.!")
    words = [w for w in re.split(r"[\s,]+", rest) if w]
    at, what = "", list(words)
    for n, word in enumerate(words):
        if word.lower() in ("on", "at", "of", "in", "from") and n + 1 < len(words):
            at, what = words[n + 1], words[:n] + words[n + 2:]
            break
    if not at:
        fits = [w for w in words if w.startswith("/") or any(named(w, world))]
        known = [w for w in fits if w.lower() not in _KNOWN and w.lower() not in _WORDS]
        for word in (known or (fits if action != TRACE or len(words) > 1 else ()))[:1]:
            at = word
            what.remove(word)
    if at.lower() in ("this", "it", "here"):
        at = ""
    filler = ("the", "this", "node", "does", "do", "is", "why", "nothing")
    if action == WHO:
        filler += ("touched", "changed", "set", "light", "who", "it")
    asked = " ".join(w for w in what if w.lower() not in filler)
    if action == TRACE:
        bare = re.sub(r"^\w?@", "", asked)
        asked = _WORDS.get(bare.lower()) or _KNOWN.get(bare.lower()) or bare
        if not asked:
            return place(Form(action, "", at), world)
    elif asked and not at and action == REACH:
        at, asked = asked.split()[-1], ""
    found = place(Form(action, asked, at), world)
    return found


__all__ = ["ACTIONS", "ATTRIBUTES", "BUILD", "COOK", "LEARN", "MIGHT", "MODEL", "QUESTIONS", "REACH", "TRACE", "WHO", "WHY",
           "Form", "Found", "answer", "form", "learning", "named", "place", "plain", "read", "slash"]
