"""The questions of ``dive`` in an artist's own words.

``dive.form`` wants the whole line to fit a wording. Of 150 lines somebody else wrote it caught 19, so
a right answer was mostly never asked for. This reader goes the other way round: it finds what the line
names among the things that are really in the scene (a node, a setting on the node, a value on its
geometry), puts a mark in its place, and looks for the few words that make a question of the rest.

Both halves are needed. Words alone never answer ("why is the sky blue"), and neither does a name
("make the base color warmer"). A line that orders something or wants a lesson is passed on.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from synapse.scene_recipes.names import NODE

from .world import World

TRACE, WHY, REACH = "dive_trace", "dive_why", "dive_reach"
_LONGEST = 200
#: The marks: a node, a setting or value, and "this" standing for the selected node.
N, X, T = "\u2460", "\u2461", "\u2462"
_NODE, _THING, _ANY = "[%s%s]" % (N, T), X, "[%s%s%s]" % (N, X, T)


@dataclass(frozen=True)
class Plain:
    action: str
    node: str = ""                  # a path, "" for the selected one
    what: str = ""
    setting: bool = False           # ``what`` is a setting on the node, not a value it passes on
    nodes: tuple[str, ...] = ()     # several fit: ask
    slider: bool = False            # "this slider": one of the node's, not named


# -- the words ------------------------------------------------------------------------------------

_SPELL = {"were is": "where is", "wheres": "where is", "whats": "what is", "whos": "who is", "hows": "how is", "whys": "why is",
          "how come": "why", "dose": "does", "dosent": "doesnt", "doesent": "doesnt", "happend": "happened", "anythign": "anything",
          "nothign": "nothing", "nothin": "nothing", "colour": "color", "colours": "colors", "coloring": "coloring", "colouring": "coloring", "nowt": "nothing",
          "sod all": "nothing", "fuck all": "nothing", "sweet fuck all": "nothing", "naff all": "nothing", "diddly squat": "nothing", "nowts": "nothing", "zero": "no", "from where": "where from", "jack": "nothing", "bugger all": "nothing", "zilch": "nothing", "zero effect": "no effect", "aint": "isnt",
          "whys that": "why", "is not": "isnt", "are not": "arent", "does not": "doesnt", "do not": "dont", "did not": "didnt",
          "will not": "wont", "has not": "hasnt", "can not": "cant", "cannot": "cant", "whos": "who is"}
_SPELLED = re.compile(r"\b(?:%s)\b" % "|".join(sorted(map(re.escape, _SPELL), key=len, reverse=True)))

#: The line wants something done, or a lesson, or is about something no node can tell.
_ORDER = re.compile(
    r"^(?:(?:hey|ok|okay|so|and|also|now|then|please|pls|just|lets|yo|right|cool)\b[ ,]*)*(?:"
    r"(?:how (?:do|can|could|to|would|should|might)|can (?:you|we|i)|could (?:you|we|i)|would you|will you|should i|is it (?:possible|ok)|"
    r"is there|any (?:way|tips|chance)|i (?:want|need) (?:you )?to (?!know|see|find)|id like (?:you )?to (?!know|see|find))\b|"
    r"(?:set|make|add|create|build|fix|delete|remove|rename|connect|link|copy|duplicate|move|turn|switch|change|raise|lower|increase|decrease|"
    r"reduce|bump|freeze|lock|reset|render|cache|export|save|write|give|put|replace|swap|assign|apply|group|scatter|animate|keyframe|"
    r"optimi[sz]e|clean|tidy|undo|redo|explain|describe|teach|try|use|open|load|import|bypass|disable|enable|hide|unhide|optimize|adjust|scale|"
    r"rotate|dial|crank|push|pull|bring|wire|plug|merge|blend|smooth|randomi[sz]e|convert|bake|simulate|cook|recook|stop|start|keep)\b)")
_LESSON = re.compile(
    r"\b(?:difference between|in general|generally|in theory|roughly|best (?:way|practice)|good (?:value|number|way|setting)|recommend|explain|"
    r"what does .* (?:mean|stand for|do(?: exactly| actually)?)$|meaning of|what is an? |what are |shortcut|tutorial|docs|documentation|like im|for beginners|"
    r"where (?:(?:do|can|should|would|could) (?:i|we|you)|to)\b(?! see)|how (?:long|much|many|big|fast|slow)|which is (?:better|best|faster)|would anyone|"
    r"crash\w*|what happens (?:if|when)|follow up|made (?:you|me|us)|different from|(?:would|can|should|could) (?:you|i|we) use|g[ai]ves? it (?:that|its|this)|in (?:a render|real life|nature|theory|practice)|licen[cs]e|download|install|minutes|memory|too slow|so slow|so noisy|is slow)\b|"
    r"\baffects? (?:sim|render|cook)(?:ing)? times?\b|\bin any (?:renderer|software|package)\b")
_INFORM = re.compile(r"^(?:(?:can|could|would|will) (?:you|we|i) (?:please |just |quickly )?(?:tell me|show me|see|say|find out|check|work out|figure out|trace|track down|find(?: me)?|let me know)|"
                     r"(?:i (?:want|need) to|id like to) (?:know|see|find out|find)|do you know|any idea)\b ?|"
                     r"\b(?:could|can|would|will) (?:you|we|i) (?:please |maybe |just )?(?:mind )?(?:tell(?:ing)? me|let(?:ting)? me know|show(?:ing)? me|find(?:ing)? me)\b ?")

_TOUCHED = (r"(?:chang\w*|mov(?:ed|ing|e)|set|setting|adjust\w*|tweak\w*|drag\w*|turn(?:ed|ing)|rais\w+|lower\w*|increas\w*|push\w*|crank\w*|"
            r"edit\w*|typed?|typing|switch(?:ed|ing)|toggl\w+|updat(?:ed|ing)|bump\w*|dial\w*|slid\w*|scrub\w*|play(?:ed|ing) with|rotat\w+|"
            r"scal(?:ed|ing)|key(?:ed|framed)|enabl\w+|disabl\w+|tick(?:ed|ing)|check(?:ed|ing)|add(?:ed|ing)|put|paint(?:ed|ing)|touched|messed|activat\w+|deactivat\w+|modif\w+|pushed|gave|made|override\w*|swapp\w+|plug\w+)")
_NOT = r"(?:isnt|arent|doesnt|dont|didnt|wont|cant|hasnt|havent|wasnt|werent|not|never|stopped|refuses to|fails to)"
#: That nothing came of it.
_NULL = re.compile(
    r"\b(?:nothing\b(?! (?:to do|else|wrong))|no (?:(?:\w+ )?(?:visible|real|obvious|noticeable) )?(?:effect|change|difference|result|impact|response|reaction|luck|joy|dice)\b|"
    r"(?:does|do|did) (?:absolutely )?nothing|(?:the|exactly the|exact) same\b|same (?:\w+ )?(?:result|size|look|picture|image|mesh|geo|geometry|points?|color|thing)|"
    r"looks? (?:exactly )?(?:the same|identical|unchanged|no different)|(?:is|are|stays?|stayed|its|remains?) (?:exactly )?(?:the same|identical|unchanged|dead|useless|stuck)|"
    r"\bdead\b(?! (?:body|bodies|man|tree|leaves|pixels?|end))|\b(?:dont|doesnt|didnt|not) (?:care|become|bite)\b|\bsame (?:amount|number|value|size|height|length|width|thickness)\b|"
    r"no different|identical|unchanged|(?:%s) (?:\w+ ){0,3}?(?:any different|bothered|fussed)|(?:exactly |just )?(?:as|like|how) (?:it was|they were|before)|"
    r"(?:stays?|stayed|remains?) (?:\w+ )?(?:flat|smooth|black|white|gr[ae]y|put|there|on|off|where)|(?:see|seeing|get|getting) no \w+|(?:being |gets? |getting |is )?ignor(?:ed|es|ing)\b|ignore (?:my|the|this|what)\b|contribut\w+ nothing|just sits there|without any (?:effect|change)|"
    r"%s (?:(?:\w+|%s) ){0,3}?(?:do|doing|work|works|working|chang\w*|updat\w*|mov(?:e|ed|ing)|affect\w*|tak(?:e|en|ing)|show\w*|stick\w*|respond\w*|react\w*|appear\w*|"
    r"apply\w*|kick\w*|register\w*|pick\w*|budg\w+|limit\w*|get(?:ting)?|make|making|have|having|hav\w*|\w{3,}ing|see(?:ing)?|visible|noticeable))" % (_NOT, _NOT, _ANY), re.I)
#: A line that says what it should have been: "it's at 1 but it's not red", "I'm still seeing the first input".
_BUT = re.compile(r"\b(?:but|and|yet|theyre|its|im|is|are|i)\b.*\b(?:still|not|isnt|arent)\b")
_STILL = re.compile(r"\bstill (?:\w+ ){0,2}?(?:see\w*|gett?\w*|look\w*|show\w*|the|has|have|gr[ae]y|black|white|there|on|at|same|flat|smooth|noisy|dark|bright|\d+)\b|\bwhy\b.*\bstill\b|\bstill\b.*\bwhy\b|\bbut (?:\w+ ){0,3}(?:not|isnt|arent|still)\b")


#: The artist's own change, and what it should have done: "I change thicken, trunk stays thin".
_I_DID = (r"(?:^|\b(?:i|ive|im|even|when|after|keep|been)\b)(?: \w+){0,3}? ?\b%s\b" % _TOUCHED)
_AFTER_IT = re.compile(r"%s.*%s.*\b(?:still|stays?|same|but|not|nothing|no|cant tell|look off|even going)\b|\b(?:still|stays?|same|not)\b.*%s.*%s" % (_I_DID, _ANY, _I_DID, _ANY))
#: Something later that undoes it: "exposure on key, anything downstream killing it".
_UNDOES = re.compile(r"\b(?:something|anything|some \w+|what|whats|is it|one)\b(?: \w+){0,4}? (?:%s)(?: (?:it|this|that|my change))?\b" % (
    r"block(?:s|ing|ed)?|kill(?:s|ing|ed)?|stomp(?:s|ing|ed)?|eat(?:s|ing|en)?|undo(?:es|ing|ne)?|overrid(?:e|es|ing|den)|clobber(?:s|ing|ed)?|wip(?:e|es|ing|ed)(?: out)?|cancel\w*|squash\w*"))


def _c(*parts: str) -> re.Pattern:
    return re.compile("|".join("(?:%s)" % p for p in parts))


_MAKES = (r"(?:sets?|setting|driv(?:es?|ing|en)|feed(?:s|ing)?|mak(?:es?|ing)|made|mov(?:es?|ing|ed)|creat(?:es?|ing|ed)|writ(?:es?|ing|ten)|wrote|"
          r"g[ai]v(?:es?|ing|e)|put(?:s|ting)?|add(?:s|ing|ed)?|suppl(?:y|ies|ied|ying)|provid(?:es?|ing|ed)|stamp(?:s|ing|ed)?|assign(?:s|ing|ed)?|stomp(?:s|ing|ed)?|overrid(?:es?|ing|den)|overrode|chang(?:es?|ing|ed)|"
          r"control(?:s|ling|led)?|modif(?:y|ies|ied|ying)|defin(?:es?|ing|ed)|author(?:s|ing|ed)?|edit(?:s|ing|ed)?|generat(?:es?|ing|ed)|"
          r"overwrit(?:es?|ing|ten)|mess(?:es|ing|ed)? (?:with|up)|kill(?:s|ing|ed)?|caus(?:es?|ing|ed)|introduc\w+|animat\w+|scal(?:es?|ing|ed)|touch(?:es|ed|ing)?)")
_TRACES = _c(
    r"\bwhere\b.*\b(?:from|com(?:e|es|ing)|came|set|sets|gets?|getting|got|made|created|added|assigned|assignments?|happens?|happening|starts?|originates?|"
    r"defined|authored|written|driven|changed|applied|introduced|generated)\b",
    r"\b(?:what|who|which(?: \w+)?|whatever|something)(?: (?:is|are|else|node|the hell|on earth|exactly|actually|in here|has|was|keeps|\w+ly)){0,3} %s(?: \w+| %s){0,4}? %s" % (_MAKES, _NODE, X),
    r"\bwho (?:set|sets|changed|made|did|put|added) (?:that|it|this)\b",
    r"%s.*\b(?:origin|source|referenc(?:ing|es?)|pulling from|driven by|controlled by|coming from|comes from|came from|linked to|reading from|set by|where from)(?: \w+)?$" % X,
    r"\b(?:origin|source) of .*%s" % X,
    r"%s.*\bfrom which\b|%s.*\bfrom what node\b" % (X, X),
    r"\bfrom which \w+ .*%s" % X,
    r"%s.*\bwhich (?:node|light|layer|sop|lop) (?:is |does |did )?(?:%s|give|set|make|write|put)\b" % (X, _MAKES),
    r"\b(?:who|what|which node) (?:did|does|do) (?:make|set|write|create|give|put|add|change|assign)\b.*%s" % X,
    r"\b(?:trace|follow|track)\b.*%s" % X,
    r"\bhow (?:is|are|did|does|do) .*%s (?:\w+ )?(?:end\w*|get\w*|land\w*|show\w*|being)\b" % X,
    r"\b(?:is|are) .*%s (?:being )?(?:driven|animated|referenced|controlled|keyed|linked|expression driven)\b" % X,
    r"\b(?:what|which) (?:is|are) %s (?:referencing|linked to|reading|pulling|driven|coming|getting)\b" % X,
    # The value first and then "it": "Size X is 4 and I didn't type that, where's it from".
    r"%s.*\b(?:what|who|which(?: \w+)?)(?: (?:is|are|has|node|else|just)){0,2} %s (?:it|this|that|them|these)\b" % (X, _MAKES),
    r"%s.*\bwho decided\b" % X,
    r"%s.*\bwhere (?:is|does|did|do|was) (?:it|that|this|they)\b" % X,
    r"%s.*\b(?:where from|from (?:somewhere|elsewhere|something else)|comes? from where)\b" % X,
    r"%s (?:\w+ ){0,3}?(?:source|origin)$" % X,
    r"^(?:the )?(?:source|origin) .*%s" % X,
    r"\b(?:what|which|who)(?: \w+)? (?:is|are) .*%s (?:\w+ ){0,3}?(?:set|driven|made|created|changed|written|assigned|fed) by\b" % X,
    r"\bwhat .*\b(?:expression|value|number)\b.*%s.*\b(?:from|to)$" % X,
)
_MATERIAL_ON = re.compile(r"\b(?:which|what) (?:material|shader|" + X + r")(?: \w+)? (?:is |are )?(?:\w+ )?(?:on|bound to|assigned to|does|has) (?:the |my )?%s" % _NODE)
#: "What is the seed on the scatter linked to": the seed is what follows something.
_LEADS_BACK = re.compile(r"\b(?:what|which|where|who)\b.*%s(?: \w+| %s){0,4}? (?:linked to|driven by|referencing|reading from|pulling from|controlled by)$" % (X, _NODE))
_USES = (r"(?:us(?:es?|ing|ed by)|depend(?:s|ing|ent)? on|depends|rel(?:y|ies|ying) on|read(?:s|ing)?(?: from)?|referenc(?:es?|ing)|link(?:s|ed) (?:to|with)|listen(?:s|ing)? to|"
         r"pull(?:s|ing)? from|hang(?:s|ing)? off|lean(?:s|ing)? on|shar(?:es?|ing)|inherit(?:s|ing)? from|care(?:s|ing)? about|point(?:s|ing)? (?:at|to)|look(?:s|ing) at|connected to|driven by|affected by|fed by|controlled by|need(?:s|ing)?)")
_DOES = (r"(?:control|driv|affect|chang|touch|hit|reach|feed|influenc|mess|matter|impact|light|hook|connect|move|break|recook|cook|wired|plug|linked|follow|knock|break|go(?:es)? (?:in)?to|flow)\w*")
_REACHES = _c(
    r"\b(?:what|which|who|anything|anyone|anybody|something|someone|everything|things?|nodes?|all)\b(?:(?! why ).)*\b%s (?:\w+ ){0,3}?%s" % (_USES, _ANY),
    r"\b(?:what|which|who|how far|how much|anything|everything)\b(?: \w+| %s){0,6}? (?:does|do|will|would|is|are|if|by|when|else)\b.*%s.*\b%s" % (_ANY, _ANY, _DOES),
    r"\b(?:what|which|who|anything)\b.*\b(?:downstream|blast radius|affected|after)\b.*%s" % _ANY,
    r"\bwhat .*%s (?:actually |really |even )?(?:control|drive|affect|change|touch|hit|reach|feed|influence|do to|matter)" % _ANY,
    r"%s.*\bwhat (?:does|do|will|would) (?:it|that|this|they) (?:\w+ )?(?:control|drive|affect|change|touch|hit|reach|feed|influence|break)" % _ANY,
    r"\b(?:if|before|when|after) i (?:\w+ )?(?:delete|remove|rename|bypass|change|touch|mess with|drag|kill|disable|move|edit|tweak|turn)\w*\b.*%s.*\b(?:what|who|which|anything)\b" % _ANY,
    r"\b(?:what|who|whos|anything)\b.*\b(?:if|when|by) i (?:\w+ )?(?:delete|remove|rename|bypass|change|touch|mess with|drag|kill|disable|move|edit|tweak|turn)\w*\b.*%s" % _ANY,
    r"\b(?:safe|ok|okay) to (?:delete|remove|bypass|change|rename|kill|disable|move|bin|get rid of)\b.*%s" % _ANY,
    r"\bdoes .*%s (?:\w+ ){0,2}?(?:matter|touch|affect|reach|hit|drive|change|influence)\b" % _ANY,
    r"\b(?:impact|consequences?|effects?|fallout) of (?:\w+ing)\b.*%s" % _ANY,
    r"\b(?:dependencies|dependents|dependants|dependency) (?:on|of|for)\b.*%s|%s(?: \w+){0,2} (?:dependencies|dependents|dependants)$" % (_ANY, _ANY),
    r"^(?:the )?blast radius\b.*%s" % _ANY,
    r"%s.*\b(?:what|who|which \w+|anything|something)(?: (?:is|are|else|still|nodes?)){0,2} %s(?: (?:it|this|that|them))?\b" % (_ANY, _USES),
    r"%s.*\b(?:used|referenced|read|needed) by\b" % _ANY,
    r"\b(?:if|before) i\b.*%s.*\b(?:what|which|who|anything)\b.*%s" % (_ANY, _DOES),
    r"\bhow far does .*%s" % _ANY,
    r"%s (?:\w+ )?(?:is |are |does |do )?(?:controlling|driving|affecting|feeding|changing|reaching|hitting|control|drive|affect|feed|change|reach) (?:which|what|who)\b" % _ANY,
    r"\b(?:what|which|who|anything|everything|all)\b(?: \w+){0,3}? (?:follows?|following|listens?|obeys?|tracks?) .*%s" % _ANY,
    r"%s.*\b(?:what|which \w+|who|anything|everything)(?: \w+){0,2} (?:follows?|following|wired to|linked to|hooked to|tied to)(?: (?:it|this|that|them))?\b" % _ANY,
    r"%s.*\b(?:what|whats|who|which \w+)(?: is)? (?:it|this|that) (?:wired|linked|hooked|tied|connected)(?: up)? to\b" % _ANY,
    r"%s.*\bwhich (?:nodes?|things|prims?|settings?) (?:is |are )?%s" % (_ANY, _USES),
    r"\bwhich (?:prims?|objects?|nodes?|lights?|things|geo\w*) (?:get|gets|use|uses|does|do|have|has|are|is) .*%s" % _NODE,
    r"\bwhat does (?:changing|moving|turning|dragging|editing|raising|lowering|messing with|setting) .*%s.*" % _ANY,
    r"\bwhat would (?:changing|moving|turning|dragging|editing|raising|lowering|messing with|setting) .*%s.*" % _ANY,
)


#: Before a change, not after one: "if I change the height, what else moves". And "referenced from where".
_BEFORE_I = _c(r"\b(?:if|before) i (?:\w+ )?(?:delete|remove|rename|bypass|change|touch|mess with|drag|kill|disable|move|edit|tweak|turn)\b.*\b(?:what|which|who|anything|everything)\b",
               r"\b(?:what|which|who|anything|everything)\b.*\b(?:if|before) i (?:\w+ )?(?:delete|remove|rename|bypass|change|touch|mess with|drag|kill|disable|move|edit|tweak|turn)\b")
_READ_BY = _c(r"%s.*\b(?:is|are|gets?|being) (?:\w+ )?(?:used|referenced|read|needed|picked up) (?:by|from|in)? ?(?:where|what|which|who)" % _ANY,
              r"\bwhere\b.*%s.*\b(?:is |are |gets? |being )?(?:used|referenced|needed|picked up)$" % _ANY,
              r"\bwhere (?:is|are) .*%s (?:being )?(?:used|referenced|needed|read)\b" % _ANY,
              r"%s(?: %s)?(?: \w+)? downstream$" % (_ANY, _ANY))


#: A second question beside "nothing happened", and words that could ask up or down the wires: neither is answered.
_ALSO_ASKS = re.compile(r"\b(?:who|whos|where|wheres|(?:connected|hooked|wired|linked|tied) (?:up )?to)\b")
_EITHER_WAY = re.compile(r"\belse\b|\b(?:when|if|before|while) i\b|\bfrom\b")
_OFF_IT = re.compile(r"\b(?:what|who|which \w+) %s (?:from|off)\b.*%s" % (_MAKES, X))
#: A word that stands where a setting's name stands: "res change on rs", "I changed the count on seeds".
_UNPLACED = re.compile(r"(?:^|\b(?:the|my|set|sets|changed?|changing|upped|raised|lowered) )([a-z]\w+) (?:(?:change|value|slider|setting|parameter|parm|param|number) )?(?:on|of|in) (?:the |my )?%s" % N)


def flat(line: str) -> str:
    """Lower case, no apostrophes, the common slips repaired. Marks and paths stay as they are."""
    low = line.lower()
    for mark in "\u2019\u2018'`\"\u201c\u201d":
        low = low.replace(mark, "")
    low = " ".join(re.sub(r"[?!,;:()]+|\.+(?=\s|$)| - ", " ", low).split())
    return _SPELLED.sub(lambda m: _SPELL[m.group()], low)


#: Jobs whose words are also a node's or a wire's: "hook color1 up downstream", "select everything that follows CTRL".
_A_JOB = re.compile(r"^(?:(?:please|now|then|ok|okay|and|just|lets|go) )*(?:hook|unhook|select|deselect|drop|wire|plug|connect|disconnect|pick|grab|place|append|insert|"
                    r"paste|duplicate|template|collapse|tidy|layout|align|highlight|frame|zoom) ")


def _ruled_out(text: str) -> bool:
    asked = _INFORM.sub("", text)
    if _A_JOB.match(asked) and not re.search(r"\b(?:what|whats|who|whos|where|which|why)\b", asked) and not _NULL.search(asked):
        return True
    return bool((_ORDER.search(asked) or _LESSON.search(asked)) and not _null_after_touch(asked))


#: A second job in the line: "... and make it blue", "it does nothing so bypass it".
_THEN = re.compile(
    r"(?:[,.?!;]|\b(?:and|then|so|or)\b)\s*(?:(?:then|please|just|also|maybe|and|so) )*(?:(?:can|could|would|will) you (?!see|tell|show|let|say|find|check|mind)|"
    r"(?:make|set|fix|change|delete|remove|bypass|rename|halve|double|add|create|turn|raise|lower|move|replace|reset|reduce|increase|disable|enable|put|give) (?:it|them|that|this|the|a|my)\b)|"
    r"(?<!\bi )(?<!\bto )(?<!\bwe )(?<!\byou )\b(?:delete|remove|fix|bypass|rename|halve) (?:it|them)\b", re.I)
_TWICE = re.compile(r"^(?:what|why|who|where|which|how)\b.*(?:\band\b|,)\s*(?:(?:what|why|who|how)(?:\b|')|(?:is|are|does|should) (?:it|they|that|this)\b)|\band (?:tell|show|teach|explain|write|give) ", re.I)


def _two_jobs(line: str) -> bool:
    if re.search(r"[\"\u201c\u201d]\S+ \S+ \S+", line) or _TWICE.search(line):
        return True                                 # words somebody quotes, or two questions
    then = _THEN.search(line)
    return bool(then) and not _NULL.search(flat(line[then.end():]))


def _null_after_touch(text: str) -> bool:
    """"Set Jitter Scale and nothing moved" starts like an order."""
    return bool(re.search(r"\bwhy\b|\b%s\b" % _TOUCHED, text) and _NULL.search(text)) and not re.match(r"(?:how|can|could|make|fix)\b", text)


def hears(line: str) -> bool:
    """Whether the words could be one of the questions. Cheap, errs to yes, looks at no scene."""
    if not line or "\n" in line.strip() or len(line) > _LONGEST or re.search(r"[{};]", line) or _two_jobs(line):
        return False
    text = flat(line)
    if _ruled_out(text) or re.search(r"^(?:please )?(?:dont|do not|never|avoid)\b|\bctrl [a-z]\b|\b(?:onnx|inference|neural)\b(?!\d)|\bin (?:cops?|dops?|tops?|vops?|chops?)$|\b(?:parameter|parm) (?:pane|editor|window)\b", text):
        return False
    return bool(re.search(r"\b(?:where|what|which|who|why|anything|anyone|everything|origin|source|trace|follow|track|safe to|how (?:is|did|does|far)|driven|animated|does|impact of|blast radius|dependen\w+|used by)\b", text)
                or _NULL.search(text) or _STILL.search(text) or _UNDOES.search(text)
                or re.search(_I_DID, text) and re.search(r"\b(?:still|stays?|same|but|not|no|off)\b", text) or re.search(r"\bdownstream$|\bfrom which\b", text))


#: Asks for work or a piece of advice, whatever else it tells: "I changed the colour but I want it bluer".
_WANTS_WORK = re.compile(r"\b(?:can|could|may|should) i (?:\w+ )?(?:delete|remove|bin|kill|get rid of)\b|\bdead\b.*\b(?:delete|remove|bin)\b|"
                         # which of many, or all but one: no single node is asked about
                         r"\b(?:which|what)(?: \w+){0,4} safe to\b|\b(?:except|apart from|other than|besides|all but|everything but)\b|"
                         # "don't break anything: delete merge1?"
                         r"(?<!\bto )(?<!\bi )(?<!\bwe )\b(?:delete|remove|bin) " + _NODE + r"$|"
                         # two things compared: "are scatter1 and scatter2 using the same seed"
                         r"^(?:are|is|do|does)\b.*\b(?:us(?:e|es|ing)|ha(?:ve|s|ving)|shar(?:e|es|ing)) (?:\w+ )?the same\b|\bthe same as " + _NODE + r"|"
                         r"\bmake it \S+$|\b(?:but|and|so) i want (?:it|them|that)\b|\b(?:can|could|would|will) you (?:still |then |also |please )*(?:make|set|change|turn|put|give|fix)\b|"
                         r"^(?:please )?back up\b|\bwhat (?:vex|code|(?:would|could|should) be a good)\b|\bwhat to (?:write|call|name|type)\b")


#: "How far does lift move things up": a distance, not what depends on it.
_A_MEASURE = re.compile(r"\bhow far (?:does|do|did|will|would|is|are)\b.*\b(?:mov\w+|shift\w*|lift\w*|rais\w+|lower\w*|push\w*|pull\w*|slid\w+|offset\w*|travel\w*|"
                        r"rotat\w+|turn\w*|bend\w*|extrud\w+|spread\w*|stretch\w*|up|down|apart|away|off)\b|"
                        r"\bwhat (?:does|do|is|did)\b.*\b(?:mov|shift|lift|rais|rotat|turn|scal|offset|extrud|push|bend)\w* (?:it |them |things |everything )?by\b(?!\s*-?\d)[^,;]*$", re.I)


def asks_a_measure(line: str) -> bool:
    return bool(_A_MEASURE.search(line))


def _asked(text: str) -> str:
    """The question a line with its names marked asks, "" for none of them."""
    if _ruled_out(text) or _WANTS_WORK.search(text) or _A_MEASURE.search(text):
        return ""
    text = _INFORM.sub("", text)
    null = bool(_NULL.search(text))
    if _BEFORE_I.search(text) and re.search(_ANY, text) and not re.search(r"\bnothing\b|\bwhy\b", text) or _READ_BY.search(text):
        return REACH
    starts_where = bool(re.search(r"\bwhere\b", text))
    if (starts_where or re.search(r"\b(?:origin|source)\b", text)) and _TRACES.search(text) and X in text:
        return TRACE
    if null and X not in text and re.search(r"%s work(?:s|ing|ed)?\b" % _NOT, text.replace(N + " ", "").replace(T + " ", "")):
        return ""                                   # "why doesn't this node work" is about an error or a mistake in it
    if (null or _STILL.search(text)) and _ALSO_ASKS.search(text) and not re.search(r"\bwhy\b", text) or _OFF_IT.search(text):
        return ""                                   # "I didn't paint anything, who does the colour": the null isn't the question
    if null and (re.search(_ANY, text)):
        # "What does X do nothing to" isn't said. "Anything using X" has no such words.
        return WHY
    if _MATERIAL_ON.search(text) or _LEADS_BACK.search(text):
        return TRACE
    if _REACHES.search(text):
        if X in text and re.search(r"\b(?:what|who|which(?: \w+)?)(?: (?:is|are|else|has|keeps)){0,2} %s (?:\w+ ){0,3}?%s" % (_MAKES, X), text) and not re.search(
                r"\b(?:what|which|who)\b.*\b(?:does|do|will|would)\b.*%s" % X, text):
            return "" if _EITHER_WAY.search(text) else TRACE
        return REACH
    if X in text and _TRACES.search(text):
        return TRACE
    if _UNDOES.search(text) and re.search(_ANY, text) or _AFTER_IT.search(text) and not re.search(r"\bto (?:fix|change|get|make)\b", text):
        return WHY
    if _STILL.search(text) and re.search(_ANY, text) and re.search(r"\b(?:%s|is|are|at|on|why)\b" % _TOUCHED, text):
        return WHY
    return ""


def unplaced(text: str) -> str:
    """The word that names a setting the node hasn't got under that name, "" when there is none."""
    found = _UNPLACED.search(text)
    word = found.group(1) if found else ""
    return "" if word in _SMALL or word in _MY_CHANGE or re.search(r"(?:ing|ed|s)$", word) and word not in ("res", "pixels", "samples", "points") else word


#: What an artist calls the change itself: "my tweak on color1 did nothing".
_MY_CHANGE = frozenset("tweak override fix adjustment setup knob dial".split())

#: The line says "here" of its own change, while it names a node that isn't the selected one.
_HERE_TOO = re.compile(r"\bi\b(?: \w+){0,4}? (?:%s)\b[^,.]*\bhere\b" % _TOUCHED, re.I)


# -- the names ------------------------------------------------------------------------------------

def spelled(text: str) -> str:
    return re.sub(r"[\s_:.-]+", "", text.lower())


#: Never a name by themselves, though a scene may have a node or a setting called that.
_SMALL = frozenset("""a an the my our your this that these those it its i we you is are was were be been do does did done not no nothing anything
    what where which who why how when if on in at of for from to by with and or but so as up down out off over after before all any some one
    two only just really actually still same change changes changed changing set setting settings value values node nodes slider sliders parameter
    parm thing things edit edits effect difference result render viewport scene shot look looks see show shows get gets use uses using drive
    drives affect affects control make makes made come comes coming new old more less here there now again me us them they he she name default
    delete remove update input inputs output number type data work works move moves view help time end start current read write go field""".split())
#: Words artists use for things in the world. A node called that is meant with "node", or by its whole spelling with a digit or an underscore.
_WORLDLY = frozenset("""color colour colors colours light lights noise material shader camera geo geometry object box ground sky water smoke fire dust rock rocks tree trees hair fur
    wind force file image texture mesh points particles ground wall floor car""".split())


def never_a_name(word: str) -> bool:
    """A word that means a node only with "node" after it."""
    return word.lower() in _SMALL or word.lower() in _WORLDLY


def _tokens(line: str) -> list[tuple[int, int, str]]:
    return [(m.start(), m.end(), m.group().strip("\"'.,?!:;()")) for m in re.finditer(r"[^\s,?!;()\"]+", line)]


def _clean(word: str) -> str:
    return re.sub(r"(?:'s|\u2019s|')$", "", word).rstrip(".:")


def nodes_in(line: str, world: World) -> list[tuple[int, int, tuple[str, ...]]]:
    """``(start, end, paths)`` of every node the line names: by path, by name, or as "the scatter"."""
    from . import dive                              # the lists of words are there
    worldly = _WORLDLY | dive._TOPICS | dive._NOT_NAMES
    found, words = [], _tokens(line)
    known = [(k.path, k.path.rpartition("/")[2], k.type.split("::")[0]) for k in world.things if k.kind == NODE]
    by_path, by_name, by_plain, by_type = {p for p, _n, _t in known} | {k.path for k in world.things if k.kind != NODE}, {}, {}, {}
    for path, name, kind in known:
        by_name.setdefault(name.lower(), []).append(path)
        by_plain.setdefault(spelled(re.sub(r"\d+$", "", name)), []).append(path)
        by_type.setdefault(spelled(kind), []).append(path)
    taken = 0
    for n, (start, end, raw) in enumerate(words):
        if start < taken:
            continue
        word = _clean(raw)
        low = word.lower()
        if "/" in word:
            at = word.rstrip("/")
            fits = [at] if at in by_path else [p for p in by_path if at and not at.startswith("/") and ("/" + p.lower()).endswith("/" + at.lower())]
            if fits:
                found.append((start, start + len(word), tuple(sorted(fits))))
            elif at.rpartition("/")[0]:             # "remesh1/targetsize": the node, and a setting on it
                home = at.rpartition("/")[0]
                fits = [home] if home in by_path else [p for p in by_path if not home.startswith("/") and ("/" + p.lower()).endswith("/" + home.lower())]
                if fits:
                    found.append((start, start + len(home), tuple(sorted(fits))))
            continue
        if re.fullmatch(r"[A-Z][A-Z_]+", word) and len(word) > 1 and any(p.endswith("/" + word) for p in by_name.get(low, ())):
            found.append((start, start + len(word), tuple(p for p in by_name[low] if p.endswith("/" + word))))
            continue                                # OUT and CTRL are names in any sentence, "out" is a word
        if low in by_name and (re.search(r"[\d_]", low) or low not in _SMALL and low not in worldly or
                               n + 1 < len(words) and words[n + 1][2].lower() in ("node", "sop", "lop")):
            if re.search(r"[\d_A-Z]", word) or n and words[n - 1][2].lower() in ("the", "my", "on", "at", "of", "in", "node", "this", "that", "does", "is", "why") or n == 0:
                found.append((start, start + len(word), tuple(by_name[low])))
                continue
        pointed = n and words[n - 1][2].lower() in ("the", "my", "this", "that", "our", "a")
        for size in (3, 2, 1) if pointed else (3, 2):       # "key light exposure" names key_light all the same
            run = words[n:n + size]
            if len(run) < size:
                continue
            said = spelled(" ".join(_clean(w) for _s, _e, w in run))
            last = run[-1][1]
            after = n + size < len(words) and words[n + size][2].lower() in ("node", "sop", "lop")
            if said in _SMALL or size == 1 and said in worldly and not after:
                continue
            bare = re.sub(r"lights?$", "", said)
            fits = by_plain.get(said) or pointed and by_type.get(said) or (by_plain.get(bare) if bare != said and bare else None)
            if fits:
                found.append((start, last, tuple(dict.fromkeys(fits))))
                taken = last
                break
    return found


_KIND = r"(?:node|sop|lop|dop|vop|null|wrangle|light|subnet|asset|hda|switch|merge|solver)"
_HELD_IN = re.compile(r"\b([A-Za-z_]\w*)(?P<kind> %s)?(?: (?:that's|thats|that is|which is|sitting|living|down))? (?:inside|within|in|under)(?: of)? (?:the |my )?$" % _KIND, re.I)


_ANYTHING_IN = re.compile(r"\b(?:what|what's|whats|which \w+|who|anything|something|everything|nodes?|things?)(?: else| is)? (?:inside|within|in|under)(?: of)? (?:the |my )?\Z", re.I)


def part_of(line: str, nodes: list) -> list:
    """The nodes named, less those that only say where another is: "the lift node inside rig_a" is
    about lift. [] when that other node isn't known, so nobody answers about rig_a in its place."""
    left, dropped = [], False
    for start, end, paths in nodes:
        if len(nodes) > 1 and _ANYTHING_IN.search(line[:start]):
            continue                                # "what in rig_a uses noise1" is about noise1
        held = _HELD_IN.search(line[:start])
        if held is None:
            left.append((start, end, paths))
            continue
        inner = next((n for n, (a, b, _p) in enumerate(left) if a <= held.start(1) < b), None)
        if inner is not None:
            a, b, fits = left[inner]
            below = tuple(p for p in fits if any(p.startswith(home + "/") for home in paths))
            left[inner] = (a, b, below or fits)
        elif held["kind"] or re.search(r"[\d_]", held.group(1)):
            dropped = True
        else:
            left.append((start, end, paths))        # "anything in rig_a", "the color in rig_a"
    return [] if dropped else left


_TWO = re.compile(r"\A(?: (?:light|node|sop|lop)s?)?(?:,? (?:and|or|vs|versus|plus|&) |, )(?:the |my )?\Z", re.I)


def _held_by(line: str, start: int, end: int) -> str:
    """"Lift" in "what reads the lift in rig_a": a setting of rig_a, or a node in it that the list of nodes leaves out.
    The read of the scene tells which, so rig_a itself is never answered about in its place."""
    before = re.search(r"\b(?:the|my|does|do|did|reads?|uses?|delete|remove|bypass|touch|move|change) (\w+)(?: %s)?%s (?:inside|within|in|under)(?: of)? (?:the |my )?(?:(?:%s|geo|object) )?$" % (
        _KIND, _LIVES, _KIND), line[:start], re.I)
    after = re.match(r"(?: %s)?['\u2019]s (?:own )?(\w+)\b" % _KIND, line[end:], re.I)
    first = re.match(r"\W*(?:inside|within|in|under)(?: of)? (?:the |my )?$", line[:start], re.I) and \
        re.search(r"\b(?:the|my|does|do|did) (\w+)\b", line[end:], re.I)
    said = next((m.group(1) for m in (before, after, first) if m), "")
    return "" if never_a_name(said) and not re.fullmatch(r"[A-Z]{3,}", said) or _NO_CHILD.match(said) else said


_LIVES = r"(?: (?:that's|thats|that is|that lives|that sits|which is|which lives|which sits|sitting|living|down))?"
_WHERE = r"(?P<how>inside|within|in|under|of|from)(?: of)?"
#: "The copy of rig_a" and "the rest of rig_a" aren't nodes in it.
_NO_CHILD = re.compile(r"(?:cop(?:y|ies)|duplicate|clone|rest|top|bottom|base|end|side|half|parts?|most|front|back|inside|output|result|children|contents|"
                       r"instances?|versions?|name|type|size|position|scale|rotation|center|centre|parent|owner)\Z", re.I)
_CAN_HOLD = re.compile(r"\b(?:inside|within|in|under|of|from)\b|\w['\u2019]s\b", re.I)


def placed(line: str, world: World) -> "str | None":
    """The line with "the lift in rig_a", "rig_a's lift" and "inside rig_a, what does the lift ..." written as
    /obj/rig_a/lift. Then no reading can take another lift, or rig_a itself. As it was where that isn't one node.
    None: the line is about another node too, and one answer would pass over it."""
    if "\n" in line or not (_CAN_HOLD.search(line) or hears(line)):
        return line
    met = nodes_in(line, world)
    for start, end, homes in met:
        if len(homes) != 1:
            continue
        home, below = re.escape(line[start:end]), {}
        for k in world.things:
            if k.kind == NODE and k.path.startswith(homes[0] + "/"):
                below.setdefault(k.path.rpartition("/")[2].lower(), []).append(k.path)
        beside = re.match(r" ([a-z]\w*)", line[end:], re.I) if below else None
        said = beside.group(1).lower() if beside else ""
        if said and not never_a_name(said) and said not in below and not any(       # "hero sphere" is hero's sphere1
                key.startswith(spelled(said)) for key in world.panes.get(homes[0], ())):    # "hero height" is its own slider
            near = [p for name, paths in below.items() for p in paths if re.sub(r"\d+$", "", name) == said]
            if near:
                return _alone(line[:start] + near[0] + line[end + beside.end():], near[0], world) if len(near) == 1 else None
        for a, b, word in _tokens(line):
            word = _clean(word)
            fits = below.get(word.lower(), ())
            if len(fits) != 1 or start <= a < end:
                continue
            kind = r" %s\b" % _KIND if never_a_name(word) else r"(?: %s\b)?" % _KIND
            name, spot = r"(?:\b(?:the|my) )?(?<![\w/])%s\b%s" % (re.escape(word), kind), homes[0]
            found = re.search(r"%s%s %s (?:the |my )?(?:(?:%s|geo|object) )?%s(?: %s\b)?(?![\w/])" % (name, _LIVES, _WHERE, _KIND, home, _KIND), line, re.I) or \
                re.search(r"(?:\b(?:the|my) )?(?<![\w/])%s(?: %s)?(?P<how>['\u2019]s) (?:own )?%s(?![\w/])" % (home, _KIND, name), line, re.I) or \
                not never_a_name(word) and re.search(r"(?<![\w/])%s(?P<how> )%s(?![\w/])" % (home, name), line, re.I)       # "geo2 noise_ctrl"
            if found:
                if found["how"].lower() in ("of", "from", "'s", "\u2019s") and (
                        spelled(word) in world.panes.get(spot, ()) or _NO_CHILD.match(word) and not re.search(r"%s\b" % _KIND, found.group(), re.I)):
                    continue                        # "the scale of rig_a" is its own slider
                return _alone(line[:found.start()] + fits[0] + line[found.end():], fits[0], world)
            if any(x <= a < y for x, y, _p in met) or not never_a_name(word):
                first = re.match(r"\W*(?:inside|within|in|under)(?: of)? (?:the |my )?%s(?: %s\b)?,? (?P<rest>.*)" % (home, _KIND), line, re.I)
                if first and re.search(name, first["rest"], re.I):
                    return _alone(re.sub(name, lambda _m: fits[0], first["rest"], count=1, flags=re.I), fits[0], world)
    return line


_JOINS = r"(?:or|and|nor|than|vs|versus|plus|&|\+)"


def _alone(there: str, path: str, world: World) -> "str | None":
    """The rewritten line when it names that one node only. "Lift or drop in rig_a" names two."""
    at, join = re.escape(path), r"(?:,? %s |, )" % _JOINS
    names = {k.path.rpartition("/")[2].lower() for k in world.things if k.kind == NODE} | {"one", "ones"}
    beside = [m.group(1) for m in (re.search(r"(\w+)%s%s(?!\w)" % (join, at), there, re.I), re.search(r"%s%s(?:the |my )?(\w+)" % (at, join), there, re.I)) if m]
    if any(word.lower() in names and not never_a_name(word) or word.lower() in ("one", "ones") for word in beside):
        return None
    return None if any(paths != (path,) for _a, _b, paths in nodes_in(there, world)) else there


_AXIS = re.compile(r"[xyzwrgba]\Z")


def thing_in(line: str, taken: Iterable[tuple[int, int]], keys: frozenset, carried: Iterable[str], known, action_hint: str = "") -> tuple | None:
    """``(start, end, text, is a setting, is a value)`` of the setting or value the line names. ``keys`` are the node's
    settings, spelled without spaces; ``carried`` the attributes and groups its geometry holds."""
    words = [w for w in _tokens(line) if not any(a <= w[0] < b for a, b in taken)]
    carried = {c: c for c in carried}
    best = None
    for size in (4, 3, 2, 1):
        for n in range(len(words) - size + 1):
            run = words[n:n + size]
            if any(any(a <= x[1] <= b and a > run[0][0] for a, b in taken) for x in run[:-1]):
                continue
            text = " ".join(_clean(w).lstrip("/") for _s, _e, w in run)
            lows = text.lower().split()
            after = line[run[-1][1]:].split()[:1]
            if size == 1 and lows and lows[0] in ("red", "green", "blue") and not re.search(r"\b(?:the|my|its|this|more|less)\s+$", line[:run[0][0]], re.I):
                continue                            # "still red" is what it looks like, "the red" is a slider
            if size == 1 and lows and lows[0] in _SMALL and after and re.match(r"(?:attribute|attrib|primvar)\b", after[0], re.I) and lows[0] in carried:
                return (run[0][0], run[0][1], text, False, text)
            if size == 1 and n > 1 and words[n - 1][2].lower() in ("called", "named") and words[n - 2][2].lower() in ("attribute", "group", "primvar", "attrib"):
                return (run[0][0], run[0][1], text, False, "group " + text if words[n - 2][2].lower() == "group" else text)
            if size == 1 and n and words[n - 1][2].lower() == "group" and lows[0] not in _SMALL and (text in carried or "_" in text):
                return (run[0][0], run[0][1], text, False, "group " + text)
            if not lows or lows[0] in _SMALL and size > 1 or lows[-1] in _SMALL and not (size > 1 and spelled(text) in keys) or size == 1 and lows[0] in _SMALL and not (
                    after and re.match(r"(?:attribute|attrib|primvar)\b", after[0], re.I) and known(text)):
                continue
            key = spelled(text)
            swapped = spelled(" ".join([*lows[1:], lows[0]])) if size > 1 and _AXIS.match(lows[0]) else key
            pane = key in keys or swapped in keys
            value = known(text) or (text if size == 1 and text in carried else "")
            if not value and size == 1 and re.match(r"\w?@\w", text):
                value = text.partition("@")[2]
            if size == 1 and len(text) == 1 and text not in ("P", "N", "v") and text not in carried:
                continue
            if pane or value:
                spot = (run[0][0], run[0][0] + len(line[run[0][0]:run[-1][1]].rstrip("\"'.,?!:;()")), text, pane, value)
                if best is None:
                    best = spot
        if best:
            return best
    return None


_TAIL_LIGHT = re.compile(r" lights?\b", re.I)
_DOES_IT = re.compile(r"\b(?:does|do|did|will|would|can|could) $", re.I)


def _whole_name(line: str, start: int, end: int) -> int:
    """Where the name ends: in "the exposure on the key light" the node is key, and "light" is no verb."""
    tail = _TAIL_LIGHT.match(line, end)
    return end if tail is None or _DOES_IT.search(line[:start]) else tail.end()


#: "What is the exposure on the key light": the value is asked for. Nothing is said to be reached, driven or used.
_A_VALUE = re.compile(r"^(?:(?:and|so|ok|okay|hey|please) )*(?:(?:tell|show|give) me )?(?:whats|what|which) (?:is |are |was |were )?(?:the |its |their |my )?(?P<what>(?:\w+ |%s ){1,5}?)"
                      r"(?:is |are )?(?:of|on|for|in|at) (?:the |my |this |that )?%s(?P<tail>(?: \w+){0,2})$" % (X, _ANY))
_LINKS = re.compile(r"\b(?:impact|effects?|consequences?|fallout|blast|reach\w*|depend\w*|downstream|influences?|outputs?|links?|connect\w*|wired|plugged|using|uses?|used|reads?|reading|references?|"
                    r"follow(?:s|ing)|happens?|breaks?|changes|else|nodes?|things?|stuff|prims?|\w+(?:ing|ed))\b")


def _asks_a_value(text: str) -> bool:
    said = _A_VALUE.match(text)
    return bool(said) and not _LINKS.search(said["what"] if X in said["what"] else said["what"] + said["tail"]) and not re.search(r"\w+(?:ing|ed|s) *$|\bto$", said["tail"])


def _marked(line: str, spans) -> str:
    out, at = "", 0
    for start, end, mark in sorted(spans):
        if start < at:
            continue
        out += line[at:start] + " " + mark + " "
        at = end
    return flat(out + line[at:])


_THIS = re.compile(r"\b(?:this|the selected|the current|my selected) (?:node|wrangle|sop|lop|light|null|slider|parameter|parm|setting|knob|control|one|geo|material|shader|prim|object)\b|"
                   r"(?:%s)(?:this|it)\b" % "|".join(r"(?<=\b%s )" % verb for verb in (
                       "delete", "remove", "bypass", "change", "touch", "drag", "kill", "disable", "move", "edit", "tweak", "rename", "with", "on", "to")), re.I)


#: "The colour on the leaves" with no such node: it need not be the selected one.
_ELSEWHERE = re.compile(r"%s (?:value )?(?:on|to) (?:the|my|that|our) (?!(?:points?|prims?|primitives|geo|geometry|mesh|particles|vertices|surface|object|"
                        r"selected|selection|node|output|input|left|right|top|bottom|stage|scene|viewport|shader|material|light|camera)\b)\w+" % X)


#: The artist's own change, to something the line leaves unnamed. "I turned the key light up" does name something.
_DID_IT = re.compile(r"^(?:(?:ok|so|hey|and|but|why|when|if|whenever|every time|no matter how|however|hmm|um) )*(?:i|ive|im) (?:(?:keep|just|can|try|tried|have|been|am|to) )*"
                     r"(?:%s|pull\w*|change|move|turn|set|adjust|play|mess|slide|crank|raise|lower) (?:with |around )?"
                     r"(?:it|this|that|these|stuff|things|(?:the|this|that|any|these|its) (?:value|slider|setting|number|parameter|parm|knob|control)s?)"
                     r"(?: to [\d.-]+| up| down| around| about| all the way| a lot| a bit| back)* (?:and|but|yet|then|nothing|theres|no|it|still|here)\b" % _TOUCHED)
_CAME_OF_IT = re.compile(r"\bnothing (?:\w+ )?(?:chang|happen|mov|updat|differ|react|respond)\w*|\bno (?:\w+ )?(?:change|difference|effect|update|reaction)\b|"
                         r"\b(?:looks?|stays?|is|its|stayed) (?:\w+ )?(?:the same|identical|unchanged)\b")


_HERE = (r"(?:here|this|that|it|where|somewhere|elsewhere|something|which|what|(?:the|my|this|these|our) (?:scene|stage|network|graph|points?|prims?|primitives|"
         r"geo|geometry|mesh|particles|vertices|surface|object|selected|selection|node|output|input|chain|wrangle|shader|material|light|camera|rig|setup|spreadsheet|"
         r"first|last|top|beginning|start)|particles|points|prims|[%s%s%s])" % (N, X, T))
_ABROAD = re.compile(r"\b(?:in|of|from) (?!%s(?:\W|$))(?=\w)" % _HERE)
_POINTED = re.compile(r"(?:\b(?:the|this|that|these|those|my|our|its|his|her)(?:'s)?(?: \w+)?|@|\b(?:attribute|attrib|primvar|point|prim|vertex|detail))\s*$", re.I)


def _a_lesson(line: str, thing: tuple, carried) -> bool:
    """"Where does color come from" is a lesson; "where does this color come from" isn't, nor is a name only an
    attribute has."""
    from . import dive                              # the lists of words are there
    said = thing[2].lower()
    if said not in dive._COMMON or _POINTED.search(line[:thing[0]]):
        return False
    return thing[2] not in carried or said.rstrip("s") in ("color", "colour", "normal", "material", "scale", "force", "mass", "life", "age")


#: The selected node, pointed at beside another that is named. "This material on hero" is hero's.
_THIS_ONE = re.compile(r"\b(?:this|the selected|my selected) (?:node|wrangle|sop|lop|light|null|shader|material)\b(?! (?:on|of|in|from)\b)", re.I)


MODEL = "dive_model"
#: The nodes that read a model file, by the start or end of their type's name.
_ML_TYPE = re.compile(r"^(?:onnx\b|ml_(?:regressioninference|volume|deform|computervision)|neural)|mldeformer")
_ONNX = re.compile(r"\bonnx\b", re.I)
#: The model that answers in the chat, a character, or a car.
_CHAT_MODEL = re.compile(r"\b(?:you|your|chat|qwen|claude|gpt|ollama|llama|local model|language model|synapse|api|server|token\w*|karma|kinefx|character|sculpt|poly\w*|"
                         r"train|training|download|export|convert|write|make|create|build|swap|replace|load (?:it|this|the))\b")
_FITS = re.compile(r"\b(?:fit|fits|fitting|match|matches|matching|compatible|correct|right|ok|okay|good|happy|valid|wired|hooked up|works?|working|run|running|cook\w*|busted|broken|bust|wrong|"
                   r"fail\w*|errors?|red|nonsense|garbage|rubbish|junk|sanity|check\w*|verify|validate|mismatch\w*|complain\w*|(?:shapes?|sizes?|inputs?|types?) (?:ok|good|right|fine|match\w*))\b")
_WANTS = re.compile(r"\b(?:expect\w*|wants?|needs?|requires?|takes?|taking|accepts?|inputs?|shapes?|feed\w*|give it|goes in\w*|go in\w*)\b")
_ALL_OF = re.compile(r"\b(?:every|all|each|any|list|which nodes?|what nodes?|how many)\b(?: \w+){0,4}? (?:onnx|models?|nodes?)\b|\bone of the (?:\w+ )?(?:onnx|models?|nodes?)\b|\b(?:which|what) (?:onnx|models)\b")


#: What the artist wants made of its answer, not what the model wants: "I need the second one as a point attribute called risk".
_WISHED = re.compile(r"(?<!do )(?<!does )(?<!did )\b(?:i|we)(?:'d| would|d)?(?: \w+)? (?:need|want|like|love)\b(?! to (?:know|see|check|find|understand|be sure)\b)"
                     r"(?=.*\b(?:called|named|as (?:an?|the|my|its)|into|attribute|on (?:the|every|each) points?)\b)|\b(?:give|put|write|store|save|copy|turn) (?:me )?(?:the |its |that |it )\b.*\b(?:attribute|called|named)\b")


def hears_model(line: str) -> bool:
    """Whether the words could be about a model file and the node that reads it."""
    if not line or "\n" in line.strip() or len(line) > _LONGEST or re.search(r"[{};]", line) or _THEN.search(line):
        return False
    text = flat(line)
    return bool((_ONNX.search(text) or re.search(r"\b(?:model|models|inference|ml|neural|shapes?|feeding|predict\w*)\b", text)) and not _CHAT_MODEL.search(text)
                and (_FITS.search(text) or _WANTS.search(text) or _ALL_OF.search(text)) and not _ORDER.search(_INFORM.sub("", text)) and not _LESSON.search(text) and not (_WISHED.search(text) and not re.search(r"\b(?:what|which|how|does|is it|will it)\b", text)))


def _model(line: str, world: World) -> Plain | None:
    """A model question needs a node in the scene that reads one, or the word ONNX."""
    if not hears_model(line):
        return None
    ours = {k.path for k in world.things if k.kind == NODE and _ML_TYPE.search(k.type.split("::")[0] if not k.type.startswith("apex") else k.type)}
    text, named = flat(line), nodes_in(line, world)
    about = tuple(dict.fromkeys(p for _a, _b, fits in named for p in fits if p in ours))
    if not ours or not (_ONNX.search(text) or about or re.search(r"\b(?:model|models|inference)\b", text)):
        return None
    if _ALL_OF.search(text):
        return Plain(MODEL, "/", "scene")
    if named and not about:
        return None                                 # "is the model on the table right": a thing, not a file
    mode = "" if _FITS.search(text) or re.search(r"\b(?:what|which|how many)\b", text) is None or re.search(r"\bim (?:feeding|giving)\b", text) else "expects"
    if len(about) == 1:
        return Plain(MODEL, about[0], mode)
    if about:
        return Plain(MODEL, "", mode, nodes=about)
    if len(world.selection) == 1 and (world.selection[0] in ours or any(p.startswith(world.selection[0] + "/") for p in ours)):
        return Plain(MODEL, world.selection[0], mode)
    return Plain(MODEL, "/", mode)                  # the read finds them, and asks when there are several


def _asked_about(line: str, nodes: list) -> list:
    """The nodes named, the one the line is about first: "where is OUT getting its mask from, flat_mask is off"."""
    if len({p for _a, _b, p in nodes}) < 2:
        return nodes
    for n, (start, end, _paths) in enumerate(nodes):
        if re.match(r"\W*(?:is |are )?(?:getting|gets?|got|reading|receiving)\b", line[end:], re.I) or (
                re.search(r"\b(?:on|at) (?:the |my )?$", line[:start], re.I) and not _NULL.search(flat(line))):   # "not showing on the fence" is where it's missed
            return [nodes[n], *nodes[:n], *nodes[n + 1:]]
    return nodes


_INTO = re.compile(r"\b(?:in|inside|within|under|outside)(?: of)? (?:the |my )?$", re.I)


def _in_another(line: str, named: list, node: str, fits: tuple, world: World) -> "tuple | None":
    """Where the line names a network beside the node: () when that changes nothing, the nodes to choose from when that
    network has one of the name too, None when the line would be answered about the network it only looks in."""
    if not node or len({p for _a, _b, p in named}) < 2:
        return ()
    for start, _end, homes in named:
        if len(homes) != 1 or not _INTO.search(line[:start]):
            continue
        if homes[0] == node:
            return None
        name = node.rpartition("/")[2]
        there = tuple(k.path for k in world.things if k.kind == NODE and k.path.startswith(homes[0] + "/") and k.path.endswith("/" + name))
        if there and node not in there and not node.startswith(homes[0] + "/"):
            return tuple(dict.fromkeys((node, *there)))
        if not there and not node.startswith(homes[0] + "/") and any(
                node in paths and re.fullmatch(r"(?: %s)?%s (?:in|inside|within|under)(?: of)? (?:the |my )?" % (_KIND, _LIVES), line[end:start], re.I)
                for _a, end, paths in named):
            return None                             # "the noise1 in geo3": another network's noise1 isn't meant
    return ()


def _elsewhere(line: str, node: str, world: World) -> bool:
    """Whether the line names something in another network too, a word such as "set" included."""
    said = {_clean(word).lower() for _a, _b, word in _tokens(line)}
    holds = {k.path.rpartition("/")[0] for k in world.things if k.kind == NODE}
    others = {paths[0] for _a, _b, paths in nodes_in(line, world) if len(paths) == 1} | {
        path for path in holds if path.count("/") > 1 and path.rpartition("/")[2].lower() in said}
    return any(_apart(node, path) or node.startswith("/obj/") and {node, path} <= holds for path in others - {node})


def _apart(node: str, other: str) -> bool:
    """Whether two nodes sit in networks of their own under one roof, such as /obj/hero/color1 and /obj/set."""
    one, two = node.rpartition("/")[0], other.rpartition("/")[0]
    return one != two and node.split("/")[1] == other.split("/")[1] and not node.startswith(other + "/") and not other.startswith(node + "/")


def only_a_place(line: str, node: str, world: World) -> bool:
    """Whether ``node`` is only where the line looks: "the noise in geo3", with a noise known elsewhere."""
    named = nodes_in(line, world) if node and _CAN_HOLD.search(line) else []
    return _in_another(line, named, node, (node,), world) is None


def read(line: str, world: World, known) -> Plain | None:
    """``known``: the engine's name for a value artists say in words, "" for any other word."""
    return _model(line, world) or _of_the_scene(line, world, known)


def _of_the_scene(line: str, world: World, known) -> Plain | None:
    if not hears(line):
        return None
    named = nodes_in(line, world)
    nodes = _asked_about(line, part_of(line, named))
    if named and not nodes:
        return None                                 # "the lift node inside rig_a", and no lift is known
    if named and len(world.selection) == 1 and _THIS_ONE.search(line):
        nodes = []                                  # "Base Color on this shader and the kettle doesn't change"
    fits = nodes[0][2] if nodes else ()
    picked = tuple(p for p in fits if p in world.selection)
    fits = picked if len(picked) == 1 else fits
    if len(fits) > 1 and world.network_known:
        here = tuple(p for p in fits if p.rpartition("/")[0] == world.network)
        fits = here if len(here) == 1 else fits
    # A list that was cut may hold another of that name, so a sole match is asked about too.
    node = fits[0] if len(fits) == 1 and (world.read or fits[0] in world.selection or "/" in line[nodes[0][0]:nodes[0][1]]) else ""
    spot = _in_another(line, named, node, fits, world)
    if spot is None:
        return None                                 # "mountain1 in geo3", and geo3 has none
    if spot:
        node, fits = "", spot                       # "where is noise1 used in geo2": both networks have one
    home = node or (world.selection[0] if len(world.selection) == 1 and not nodes else "")
    inside = len(world.selection) == 1 and bool(node) and world.selection[0].startswith(node + "/")
    taken = [(a, b) for a, b, _p in named]
    tail = re.match(r"/(\w+)", line[nodes[0][1]:]) if nodes else None
    if tail:                                        # "remesh1/targetsize"
        at = nodes[0][1]
        thing = (at, at + tail.end(), tail.group(1), True, "")
    else:
        thing = thing_in(line, taken, world.panes.get(home, frozenset()), world.carries.get(home, ()), known)
        if inside:                                  # "the green setting on statue", said from a node inside it
            own = thing_in(line, taken, world.panes.get(world.selection[0], frozenset()), world.carries.get(world.selection[0], ()), known)
            if own and own[3]:
                thing, home = own, world.selection[0]
    from . import no_change
    if thing is None and not named and not _THIS_ONE.search(line) and no_change._said_plainly(line, world):
        return None                                 # "fill might as well not exist, whatever I do to it"
    if thing is None and not named and not _THIS.search(line):
        said = flat(line)
        if len(world.selection) == 1 and _DID_IT.search(said) and _CAME_OF_IT.search(said):
            return Plain(WHY, home)                 # "I move it and nothing happens"
        return None
    spans = [(a, _whole_name(line, a, b), N) for a, b in taken] + ([(thing[0], thing[1], X)] if thing else [])
    if not nodes:
        spans += [(m.start(), m.end(), T) for m in _THIS.finditer(line) if thing is None or m.end() <= thing[0] or m.start() >= thing[1]]
    text = _marked(line, spans)
    action = _asked(text)
    if not action or action == REACH and (_asks_a_value(text) or re.match(r"(?:and |but |so )?why\b", text)):
        return None                                 # "why does the scatter change when I touch hero" asks for the cause
    if action == WHY and node and _elsewhere(line, node, world):
        return None                                 # "color1 isn't showing in set": the card looks no further than hero
    if len(named) > 1 and _TWO.search(line[named[0][1]:named[1][0]]) and set(named[0][2]) != set(named[1][2]):
        return None                                 # "on the key light and the fill light": one answer would pass over the other
    what, setting = "", False
    if thing:
        _a, _b, words, pane, value = thing
        if action == TRACE:
            setting = pane and (not value or len(words.split()) > 1)
            what = words if setting else value
        elif pane:
            what, setting = words, True
        elif action == REACH:                       # nobody can say yet who reads an attribute
            return None
        elif not nodes:
            return None                             # "changed the density": nothing here has such a setting
    if not what and nodes and action in (WHY, REACH):
        what = _held_by(line, *nodes[0][:2])
    if action == TRACE and not what:
        if not _MATERIAL_ON.search(text):
            return None
        what = "material"
    if action == TRACE and not nodes and _ABROAD.search(text):
        return None                                 # "exposure in karma", "the density of the smoke"
    if action == TRACE and not nodes and thing and not setting and _a_lesson(line, thing, world.carries.get(home, ())):
        return None
    if action == TRACE and not nodes and _ELSEWHERE.search(text):
        return Plain(action, "", what, setting, world.selection)
    if nodes and not node:
        return Plain(action, "", what, setting, tuple(fits)) if world.read or fits else None
    if not nodes and len(world.selection) != 1:
        return Plain(action, "", what, setting, world.selection)
    if action == WHY and nodes and not what and unplaced(text):
        return None                                 # an answer about another setting would be the wrong one
    if action == WHY and nodes and not what and len(world.selection) == 1 and world.selection[0] not in fits and not inside and _HERE_TOO.search(line):
        return Plain(action, "", "", False, (world.selection[0], *fits))        # "I changed the brick colour here"
    if action == WHY and not what and inside:
        home = world.selection[0]                   # "why is the cup still red": the change was made inside it
    slider = action == REACH and not what and bool(re.search(r"\bthis (?:slider|parameter|parm|setting|knob|control)\b", line, re.I))
    return Plain(action, home, what, setting, slider=slider)


__all__ = ["Plain", "flat", "hears", "nodes_in", "read", "spelled"]
