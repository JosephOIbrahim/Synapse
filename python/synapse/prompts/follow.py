"""Does a line go on about the thing SYNAPSE just worked on? "Softer, and grey", right after a
material, names nothing, and is about that material.

A line that names another thing in the scene, asks about the scene, starts another job or only
chats does not. In doubt the answer is no: the model then reads the line as it always has.
"""
from __future__ import annotations

import re

from . import detail, words
from .words import Text

_SOFT = re.compile(r"^(?:\W*\b(?:yes+|yeah+|yep|ok(?:ay)?|no+|nah|nope|hm+|mm+|um+|uh+|oh+|ah+|wait|actually|and|but|so|now|then|cool|nice|great|good|perfect|"
                   r"lovely|right|well|fine|sorry|also|please|pls|just|maybe|lol|almost|close|better)\b[ ,.!-]*)+")
_POLITE = re.compile(r"^(?:(?:can|could|would|will|may|should) (?:we|you|it|that|this|they|i)\b|what about|how about|how bout|what if|why not|"
                     r"(?:is|are) (?:it|that|this|they) (?:possible|able)|do you mind|any chance)")
_QUESTION = re.compile(r"^(?:what|which|how|who|whose|when|where|why|is|are|am|was|were|does|did|do|has|have|had|whats|what's|wheres|where's|hows|how's|any idea|"
                       r"(?:can|could|would|will|should) (?:i|houdini|karma|synapse)|(?:can|could|would) you (?:even|tell|show|explain|check|do|see|find|list)|"
                       r"tell me|show me|explain|remind me)\b")
_THINGS_MADE = (r"(?:camera|cam|light|dome|sun|hdri|material|shader|texture|sphere|cube|box|grid|plane|sphere|torus|tube|null|node|network|subnet|sticky|note|"
                r"turntable|animation|keyframes?|smoke|fire|pyro|cloth|vellum|sim(?:ulation)?|particles|fur|hair|grass|trees?|rocks?|copies|scatter|instances|"
                r"backdrop|wall|floor|sky|fog|haze|volume|render(?: settings)?|aov|denoiser|layer|variant|cache|asset|hda|file|version|scene|shot|sequence)")
_JOB = re.compile(
    r"^(?:(?:can|could|would|will) you |please |just |now |let's |lets |time to |i (?:want|need) (?:you )?to |go |and |go ahead and |then )*(?:"
    r"(?:scatter|render|save|export|import|load|open|list|undo|redo|find|organi[sz]e|lay out|clean|cache|simulate|sim|submit|publish|bake|"
    r"hide|unhide|select|deselect|frame all|play|stop|cancel|kick|fire|launch|collapse|reload|restart|clear|check|count|explain|help|version up)\b|"
    r"(?:start|run|set up|setup|build|create|add|make|do|put|give me|drop in|bring in|throw in|insert|spawn|generate)(?: (?:me|us|in))? (?:a|an|another|some|the|two|three|four|\d+|new|second)?(?: \w+){0,2} ?%s\b|"
    r"(?:set|switch|change|turn) (?:the )?(?:karma|render\w*|engine|res(?:olution)?|samples|viewport|fps|frame|timeline|units|project|local only|sight)\b|"
    r"(?:look through|go to frame|jump to|switch to) )" % _THINGS_MADE)
_CHAT = re.compile(r"\b(?:thanks|thank you|thx|cheers mate|cheers|ta|lunch|coffee|brb|afk|back in|be right back|tomorrow|tonight|monday|weekend|meeting|dailies|"
                   r"client|boss|day|week|morning|nap|bed|home|bye|goodnight|good night|love it|nailed it|looks? (?:great|good|perfect|amazing|lovely)|"
                   r"that's (?:great|lovely|perfect|it)|hello|hi|hey|lol|haha|man|dude|crash\w*|slow|houdini|laptop|machine|fan|gpu|xpu|cpu|karma)\b")
#: Small talk, whatever else the line holds: "ugh my coffee went cold".
_SMALL_TALK = re.compile(r"\b(?:thanks|thank you|thx|lunch|coffee|tea|brb|afk|tomorrow|tonight|monday|friday|weekend|meeting|dailies|client|boss|day|today|week|morning|"
                         r"good ?night|laptop|remind|forget|aovs?|compositors?|farm)\b")
_WANTS = re.compile(
    r"\b(?:too|more|less|bit|touch|tad|hair|smidge|notch|slight(?:ly)?|still|again|instead|halve|half|double|twice|enough|rather|prefer|"
    r"back (?:to|a|it|off)|down|up|in|out|off|finish|tint|tone|make|give|take|try|go|use|set|change|drop|bump|nudge|push|pull|knock|crank|dial|bring|lose|kill|"
    r"add|remove|swap|rename|call|name|should|need|needs|want|would|could|can|like|looks?|feels?|reads?|not|isn'?t|without|no|with|yes)\b")
_VALUE = re.compile(r"\d|\b(?:three|four|five|six|seven|eight|nine|ten|dozen|hundred)\b|\b(?!(?:other|another|after|under|over|never|ever|whether|either|together|number|render|layer|folder|computer|paper|user|her|per|"
                    r"water|summer|winter|master|filter|matter|consider|remember|order|supervisor|customer|later)\b)\w{3,}(?:er|ier)\b|"
                    r"\b(?:matte?|satin|gloss\w*|shin\w*|metal\w*|rough\w*|smooth|soft|sharp|chrome|wood\w*|plastic|leather|glass|ceramic|rubber|stone|marble|concrete|"
                    r"velvet|clay|rust\w*|worn|clean|dirty|polished|brushed|wide|tight|long|short|warm|cool|cold|dim|bright|dark|light|deep|pale|rich|flat|punchy|moody|"
                    r"contrasty|saturated|desaturated|neutral|subtle|strong|heavy|harsh|hard|intense|low|high|left|right|closer|full|max|minimum)\b")
#: The panel, the file or the work as a whole.
_AROUND = re.compile(r"\b(?:panel|fonts?|text|letter(?:s|ing)|chat|synapse|updates?|notifications?|alerts?|noodles?|wires?|network|nodes?|file|scene|stage|show|"
                     r"session|model|report|install|setups|settings|conversation|tab|workspace|rop|hip|usd)\b")
#: "The robot": a thing of its own, unless the word is a side of what was just worked on.
_THE = re.compile(r"\b(?:the|that|those|these|this|my|our|your|each|every|any|a|an) ((?:\w+(?:'s)? )?)(\w+)")
_SIDES = re.compile(
    r"(?:colou?rs?|tones?|tints?|shades?|hues?|rough\w*|metal\w*|shin\w*|sheen|gloss\w*|spec\w*|highlights?|reflect\w*|finish|surface|look|feel|vibe|lens|focal|length|mm|"
    r"framing|frame|angle|height|position|tilt|pan|crop|zoom|exposure|intensity|brightness|warmth|temp\w*|saturation|contrast|softness|shadows?|edges?|size|spread|"
    r"falloff|count|number|amount|spacing|density|whole|thing|bit|touch|tad|hair|little|smidge|notch|lot|half|third|quarter|stop|stops|couple|few|other|others|"
    r"second|first|last|previous|old|new|same|ones?|way|minute|rest|values?|name|much|more|less|too|is|was|isn't|should|would|could|will|needs?|looks?|feels?|to|"
    r"and|but|for|with|by|of|in|on|at|from|down|up|off|out|back|over|again|instead|please|pls|now|then|so|very|really|please|fraction|degrees?|dash|hint|be|been|do|did|does|has|had|goes|went|mirror\w*|dull\w*|moody|metres?|meters?|inch(?:es)?|foot|feet|left|right|side|subject|\w{3,}(?:ier|ish)|"
    r"nudge|step|good|nice|slight\w*|chrome|satin|matte?|wood\w*|leather|plastic|glass|ceramic|rubber|stone|marble|concrete|velvet|clay|dark\w*|light\w*|deep\w*|"
    r"warm\w*|cool\w*|cold\w*|soft\w*|hard\w*|wide\w*|tight\w*|long\w*|short\w*|high\w*|low\w*|%s|\d+)" % "|".join(detail.COLORS))
_TAKES_BACK = re.compile(r"\b(?:undo\w*|undid|undone|redo|udno|revert\w*|scrap|restore|(?:go|take (?:it|that)|roll (?:it|that)|put (?:it|that)|bring (?:it|that)) back(?! (?:to|a|up|off|in)\b))\b")
#: Somebody's plans, a report, a rule.
_OTHERS = re.compile(r"\b(?:we(?:'re|'ll|'d|'ve)?|they(?:'re)?|you|someone|somebody|nobody|everyone|he|she|comp|editorial|tomorrow|always|never|approved|banned|finished|rendered|"
                     r"changing|changed|don'?t (?:touch|change)|must not|nothing)\b")
_NAMES = re.compile(r"\b(?:re)?(?:nam(?:e|ed|ing)|call(?:ed)?)\b|^make it \w+$")
_LIGHTS = re.compile(r"\b(?:key|fill|rim|dome|kicker|spot|sun|hdri|environment)(?:[ _-]?lights?)?\b")
_PART_OF_A_RIG = re.compile(r"\b(?:rim|back|edge|kicker|hair)(?:[ _-]?lights?)?\b")


#: A new one is asked for, or the kind of setup is named.
_A_NEW_ONE = re.compile(r"\b(?:new|add|another|second|set ?up|build|create|material|mat|mtl|shader|camera|cam|rig|copies|scatter|karma)\b")


def opens_a_second(line: str, kind: str, action: str, about: str) -> bool:
    """"Roughness 0.45", right after a material: read by itself it would open a second one."""
    low = words.norm(line).lower()
    return action == kind and not _A_NEW_ONE.search(low) and not re.search(r"\b%s\b" % re.escape(about.lower()), low)


def goes_on(line: str, about: str, things, *, rig: bool = False, many: bool = False) -> bool:
    """``about`` is the name of what was worked on, ``things`` the scene's ``Known`` prims and nodes.
    ``rig``: a whole light rig was, so its rim is a part of it. ``many``: copies were, so "they" are it."""
    said = words.norm(line)
    low = said.lower()
    if not low or len(low.split()) > 10 or "\n" in line or "/" in low.split()[0] or _AROUND.search(low) or _SMALL_TALK.search(low):
        return False
    text = Text(said)
    mine = about.lower()
    for start, end, path in detail._find(text, things):
        if path.rsplit("/", 1)[-1].lower() != mine:
            if rig and _PART_OF_A_RIG.fullmatch(low[start:end]):
                continue
            return False
    for light in _LIGHTS.finditer(low):
        if not (rig and _PART_OF_A_RIG.fullmatch(light.group())) and light.group().split("_")[0].split()[0] not in mine:
            return False
    if re.search(r"\b\w+_\w+\b", low) and not _NAMES.search(low) and mine not in low:
        return False
    theirs = _POLITE.sub("", _SOFT.sub("", low))
    if many:
        theirs = re.sub(r"\bthey(?:'re)?\b", "", theirs)
    if _TAKES_BACK.search(low) or _OTHERS.search(theirs) or not _NAMES.search(low) and any(
            w != mine and not re.fullmatch(r"\d+(?:k|mm|cm|m|x|px|p|deg|ev|%)?|f\d+", w) for w in re.findall(r"\b[a-z]*\d+[a-z0-9]*\b", low)):
        return False
    for the in _THE.finditer(low):
        first, last = the.group(1).strip(), the.group(2)
        if mine in (first, last) or _SIDES.fullmatch(first or last) or _SIDES.fullmatch(last):
            continue
        if not (rig and _PART_OF_A_RIG.search(the.group())) and not detail._SHADES.search(the.group()):
            return False
    core = _SOFT.sub("", low) or low
    if _JOB.match(core) or _JOB.match(low):
        return False
    polite = _POLITE.match(core)
    if not polite and (_QUESTION.match(core) or "?" in low and not _VALUE.search(low)) or polite and _QUESTION.match(core) and not _VALUE.search(low):
        return False
    wants = bool(_VALUE.search(low)) or bool(re.search(r"\b(?:%s)\b" % "|".join(detail.COLORS), low)) or bool(detail._SHADES.search(low))
    wants = wants or rig and bool(_PART_OF_A_RIG.search(low))
    if _CHAT.search(low) and not wants:
        return False
    return wants or bool(_WANTS.search(low)) and len(core.split()) < 14
