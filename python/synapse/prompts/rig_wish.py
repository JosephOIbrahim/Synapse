"""A whole light rig, wished for outright: "honestly this vase deserves some three point lighting".

The reader knows many ways to ask and stops at a word it can't place, an opinion or a time. Then the local model
gets the line, and builds a rig of its own. Here a line counts when the rig has its name and the wish stands
directly beside it, whatever else is told. It is asked last, and what it finds is only ever offered on a card.
"""
from __future__ import annotations

import re

from . import leftover, whole, words
from .world import World

_SMALL = r"(?:(?:an?|the|some|any|my|usual|classic|really|just|only|basic|simple|proper|real|clean|clear|standard|full|little|small|decent|good|nice|plain|normal|to|have|get|see|with|on it|for it) )*"
_BEFORE = re.compile(
    r"(?:\b(?:needs?|wants?|deserves?|lacks|craves?)|\b(?:in (?:desperate |dire )?need of|missing(?: is)?|begging for|crying out for|calls? for|dying for|after|looking for|hoping (?:for|to)|could (?:\w+ )?(?:use|do with))|"
    r"\b(?:i|we)(?:'d| would|d)(?: \w+)? (?:love|like)|\bwish (?:it|this|that|i|we|there|the \w+) (?:had|was|were)|\bbe (?:\w+ )?(?:nice|great|good|lovely|cool|helpful|perfect|ideal)(?: if (?:it|this|we|i) (?:had|could))?|"
    r"\bwhat (?:\w+ ){1,3}(?:needs?|wants?|lacks|is missing|i'm after|im after) is|\bwithout|\bstuck without:?) " + _SMALL + r"\Z")
_AFTER = re.compile(
    r"\A(?: (?:on|for|around|in) (?:\w+ ){1,3}?)? ?(?:(?:is|are|'s) (?:\w+ )?(?:what (?:i|we|it|this|that|the \w+)(?:'m|'re| am| are|m)? (?:need|want|miss|after|looking for|lack)|(?:needed|missing|required|overdue|in order(?! now)))|"
    r"would (?:\w+ )?(?:be (?:an? )?(?:nice|great|good|lovely|perfect|ideal|mercy|blessing|dream|relief|help|lifesaver|welcome)|help|fix|save|solve))\b")
#: "I can't read it without a rig" wishes for one. "It looks better without a rig" doesn't.
_CANT = re.compile(r"\b(?:can't|cant|cannot|can not|impossible|hard|unable|stuck|hopeless|nothing|just a|only a|is a)\b")
#: Not now, not here, not mine, or not a wish at all.
_VETO = re.compile(
    r"\b(?:don't|dont|doesn't|doesnt|didn't|didnt|not|never|no longer|nobody|hardly|barely) (?:\w+ )?(?:need|want|deserve|like|love|have|use|miss|after)\w*\b|\b(?:no need|instead of|rather than|used to|should(?:'ve| have)|would(?:'ve| have)|could(?:'ve| have)|"
    r"eventually|someday|some day|one day|later|next (?:weeks?|time|show|shot|months?|year)|last (?:week|time|show|shot|month|year|night)|yesterday|already|by myself|on my own|(?:build|do|make|set) it myself|not (?:for )?us|another (?:shot|file|scene|department)|other (?:shot|file|scene|team|show|department)s?|"
    r"in general|usually|always|often|sometimes|every (?!(?:turntable|time i)\b)|if|when|whether|learn\w*|teach\w*|tutorial|course|book|video|article|how (?:to|do|does)|why|who|which|than|too much|overkill|i'll|we'll|i will|we will)\b|\?")
#: What they want is told, and may be all it is.
_OTHERS = re.compile(r"\b(?:clients?|directors?|supervisors?|supes?|leads?|producers?|teachers?|friends?|teams?|people|others?|everyone|everybody|someone|somebody|students?|interns?|lighters?|artists?|studios?|boss|colleagues?|"
                     r"he|she|they|you|who)(?: (?:also|really|still|just|only|always|\w+ly))? (?:needs?|wants?|deserves?|lacks|craves?|would|wished?|asked|likes?|loves?)\b[^.,;:!]*\Z")
#: Something else to make, joined to the wish.
_MORE = re.compile(r"(?:\b(?:and|with|plus|also)|[,&+]) (?:(?:an?|some|the|new|proper|also|maybe) )*(?:cam(?:era)?|material|shader|turntable|floor|backdrop|render settings|animation|dome|sky|sun)\b|"
                   r"\b(?:cam(?:era)?|material|shader|turntable|floor|backdrop|render settings|animation|dome|sky|sun) (?:and|plus|with|as well as)\b")
#: Told, and nobody here asks for it now. This also takes back what the wider reading offers.
_TOLD = re.compile(
    r"\b(?:refuse|refused) to\b|\b(?:eventually|some ?day|one day)\b|\b(?:that|it)(?:'s| is|s) (?:for )?next (?:week|month|year)(?:'?s)? (?:problem|worry|job|thing|headache|task|topic)\b|\b(?:i|we) needed\b[^.!?]*\b(?:last|previous|other) (?:show|shot|job|project|film|week|month|year)\b|"
    r"\b(?:learn|understand|know|read|hear)\w* (?:\w+ )?(?:how|why|about|more)\b|\b(?:good|nice|great|lovely) to (?:finally )?(?:see|hear|know)\b|\bwe said no\b|"
    r"\bwish my (?!(?:scene|shot|render|vase|frame|image|picture|still|stage|table|setup|turntable|comp)\b)")
#: Somebody else and what they want, in one clause with the rig and with nothing of this scene.
_THEIRS = re.compile(
    r"\b(?:he|she|they|my (?!(?:scene|shot|render|vase|frame|image|picture|still|stage|table|setup|turntable|lighting|look|comp)\b)\w+)(?: (?:also|really|still|just|only|always))? (?:needs?|wants?|says?|said|likes?|loves?|swears by)\b"
    r"(?![^.,;!?]*\b(?:this|it|here|i|we|mine|me)\b)([^.;!?]*)")
_HONEST = re.compile(r"\A\W*(?:no )?(?:honestly|tbh|seriously|frankly|ngl|imo|well|ok|okay|so|and)\W+")


def _rig(low: str):
    for rig in leftover._RIG.finditer(low):
        before, after = low[:rig.start()], low[rig.end():]
        clause = re.split(r"[.!;]\s|[,(]\s*(?!(?:a|an|some|the)\b)", before)[-1]
        near = _BEFORE.search(before)
        if near and (not near.group().startswith("without") or _CANT.search(clause)) and not _OTHERS.search(before[:near.start()] + " " + near.group().split(" ")[0]) or _AFTER.match(after):
            return rig
    return None


def told(line: str) -> bool:
    """Whether the line only tells of a rig: another person's, an earlier one, or one that is turned down."""
    low = words.norm(line or "").lower()
    return bool(_TOLD.search(low)) or any(leftover._RIG.search(clause) for clause in _THEIRS.findall(low))


def wished(line: str, world: World) -> str:
    """The plain order that the wish comes to, or ""."""
    text = words.norm(line or "")
    low = _HONEST.sub("", text.lower())
    rig = _rig(low)
    if not rig or told(line) or _VETO.search(low) or _MORE.search(low) or leftover.says(line, "light_rig", {}, world):
        return ""
    if any(whole._MAKES.match(part) and rig.group() not in part for _a, _b, part in whole._parts(low)):
        return ""                                   # another order beside it
    about = {path for _start, _end, path in words.mentions(words.Text(text), world.things) if path}
    return "add a three point light rig" + (" for %s" % about.pop() if len(about) == 1 else "")
