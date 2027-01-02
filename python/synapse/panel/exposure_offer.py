"""One step for "make the light dimmer": the light, its Exposure now, the number asked for, and a yes.

SYNAPSE doesn't choose a light's Exposure (exposure_hold). So it offers the sum and waits: a plain
yes sets exactly the numbers on screen. "Dimmer" is one stop, "a bit dimmer" half a stop. Another
amount, light or direction makes a new offer; a value the artist states is set at once. A line is
read only when every word of it is known, since a wrong number is worse than none.
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, replace

from synapse.panel import exposure_now as now
from synapse.panel.exposure_now import Light, number

logger = logging.getLogger(__name__)

ACTION = "light_exposure"
#: "On top" and "back to" are no lights.
_CLEAR_ROLES = tuple(role for role in now._ROLES if role not in ("back", "top", "spot", "area"))
MOST = 9.0                          # stops; more is a typing mistake
_SHOWN = 12

_UP = re.compile(r"\b(?:brighter|brighten(?:ing)?|higher|hotter|stronger|raise|raising|increase|boost(?:ing)?|add|plus|more|lift(?:ing)?|up|crank(?:ing)?|"
                 r"bump(?:ing)?|punch(?:ier)?|pop|push|pump|ramp up|extra|heat up|kick|oomph|juice|brightened|raised|boosted|lifted|another)\b")
_DOWN = re.compile(r"\b(?:dimmer|dim(?:ming|med)?|darker|darken(?:ing|ed)?|lower(?:ing|ed)?|reduced|weaker|reduc(?:e|ing)|decrease|drop(?:ping)?|cut|shave|trim|lose|minus|"
                   r"subtract|less|down|knock|tone|ease|off|back|pull|yank|tame|calm|quiet|soften|reel (?=in|it|that|the)|rein|softer(?= please|$))\b")
#: "Up" and "down" settle it: "push the key down", "pull the fill up".
_SETTLED = ((re.compile(r"\b(?:up|brighter|more|higher|hotter|stronger|raise|increase|brighten)\b"), 1),
            (re.compile(r"\b(?:down|dimmer|darker|less|lower|weaker|off|reduce|decrease|darken)\b"), -1))
_VERY = (r"(?:a |the |just |still |way |far |much |too |so |pretty |really |quite |kinda |kind of |rather |very |bit |little |touch |tad |hair |smidge |"
         r"slightly |somewhat |is |are |'s |looks? |feels? |reads? |looking |feeling |reading |seems? |over)")
#: What is wrong with the light now, and so which way it should go.
_TOO_MUCH = re.compile(r"\b(?:too much|%s+(?:bright|hot|strong|high|intense|heavy|harsh|loud)|(?:blow(?:n|ing)|burn(?:t|ed|ing)?|wash(?:ed|ing)) (?:\w+ )?out|"
                       r"blinding|screaming|clipp(?:ed|ing)|overpowering|overexposed|over ?lit|nuk(?:ed|ing)|nuclear|cooking|frying|flooding|bleeding|killing|blasting|eating|swallowing|dominating|obnoxious|burning)\b" % _VERY)
_TOO_LITTLE = re.compile(r"\b(?:too little|(?:not|isn't|don't) (?:\w+ ){0,2}?enough|%s+(?:dark|dim|weak|low|faint|dull|soft|thin)|barely (?:reading|there|visible)|(?:gone |going )?missing|(?:gets?|getting|is|'s) lost|disappear\w*|vanish\w*|nonexistent|anaemic|anemic|underexposed|under ?lit|not (?:bright|strong|hot) enough)\b" % _VERY)
_SLIGHT = re.compile(r"\b(?:(?:tiny |little |wee |only |just )*(?:bit|touch|tad|hair|little|smidge|smidgen)|slightly|somewhat|some)\b")
_TIMES = ((re.compile(r"\b(?:doubl(?:e|ing)|(?:make |to be )?twice (?:as (?:bright|strong|much|intense|hot)|(?=the |that |\u00ab)))\b|\btwice(?= the)"), 1.0),
          (re.compile(r"\bhalve\b|\bhalf as (?:bright|strong|much|intense|hot)\b|\b(?:in|by|to) half\b(?! (?:a|an|of|stop)\b|-)"), -1.0))
#: Shares of the light. "To 80 percent" and "80 percent of" name a level and not a step.
_SHARE = re.compile(r"(?<!\bto )(?<!\bat )(?<![\w.,/-])(?:by )?(?P<n>\d+(?:\.\d+)?) ?(?:%|percent\b|per cent\b|pct\b)(?! of\b)(?: (?:more|less) light\b)?")
_FOLD = re.compile(r"(?<!\bto )(?<!\bat )(?<![\w.,/-])(?:by )?(?P<n>\d+(?:\.\d+)?|two|three|four) ?(?:x\b|times\b)(?: (?:as|the) (?=bright|strong|hot|dim|dark))?")
_BARE_PART = re.compile(r"\b(?:by |a |an )?(?P<p>half|quarter|third|two thirds|three quarters)(?! as\b)\b")
_NUMBER_WORD = re.compile(r"\b(?:minus|plus|take|knock|add|shave|lose|drop|drops|lift|raise|bump|push) (?:it |that |them )?(?P<n>one|two|three|four|five|six)\b(?! \w*(?:lights?|thirds?|quarters?|times|frames?|units?)\b)")
_BY_WORD = re.compile(r"\bby (?P<n>one|two|three|four|five|six)\b(?! (?:thirds?|quarters?)\b)|(?<=\bup )(?P<u>one|two|three|four)\b(?! \w)|(?<=\bdown )(?P<d>one|two|three|four)\b(?! \w)")
_BY_DIGIT = re.compile(r"(?:(?<=\bup )|(?<=\bdown ))(?P<n>\d(?:\.\d+)?|\.\d+)(?![\w.,%/-])")
_VALUE = re.compile(r"(?:(?P<said>(?:\b(?:to|at|make it|make that|set it|exposure(?: of)?|be)|=|->|\u2192) ?))?(?<![\w.,/+-])(?P<n>-?(?:\d+(?:\.\d+)?|\.\d+))(?![\w%/]|\.\d)")
_ALL = re.compile(r"\b(?:(?:all|every|each)(?: of)?(?: (?:the|my|our|them|these|those|'?em|four|three|two))*(?: lights?| ones?)?|everything|everybody|everyone|the lot|(?:the |my |our )?(?:whole|entire) (?:rig|thing|lot|setup|set|scene)|"
                  r"(?:the |my |our |these |those )lights|lights)\b")
#: "That lamp on the left": one light, and SYNAPSE can't see which.
_SOMEWHERE = re.compile(r"\b(?:the|that|this|a|one) (?:\w+ )?(?:light|lamp|one)(?: (?:that's |that is )?(?:on|behind|near|by|under|over|above|beside|next to|in front of|at) (?:the |my )?(?:\w+)(?: side)?)?\b")
_LIGHT_WORD = r"(?: ?(?:light|lamp|one)s?\b)?"
_KNOWN = frozenset("""a an the my our your that this these those it its it's them they 'em em is are be on of for from by in as at with me i i'd i'm i'll we we'd we're
    us you to and or so then now just please pls plz thanks thank cheers ta ok okay hey hi yo synapse maybe perhaps lets let's can could would will like love want
    wants need needs should make makes making give gives gets get got have has take taking bring bringing turn turning dial put go going try do use set hit nudge
    that's this's there's light lights lighting lamp exposure exposures level brightness bright dark too way pretty really quite bit much lot still overall come coming if how about what gimme open
    nice great lovely mind think feel feels look looks looking feeling hmm hm um uh oh well sort kind rather very down up more less drastic nothing only
    stop stops says said wants reckons supe supervisor lead director dop dp client he she there here again than was same right 's ' ' - over whole amount
    better enough plenty good fine perfect please, one ones full each notch imo tbh honestly kindly tho though wake both even quick bigger it'd that'd""".split()) - {"if", "or"}
#: Beside an order, a remark may stand in words nobody listed, unless it could change the order.
_CAN_CHANGE = re.compile(
    r"\d|\b(?:stops?|not?|n't|don't|dont|never|except|but|only|if|when|unless|until|till|instead|actually|wait|then|also|maybe|half|double|twice|same|"
    r"than|with|while|keep|leave|before|after|either|otherwise|as|start|render|open|make|add|move|set|put|turn|save|delete|build|create|give|change|show|check|"
    r"one|two|three|four|five|six|rename|swap|switch|tint|warm|cool|rotate|aim|point|key|assign|cache|play|run|tell|and (?:the|then|a)|colou?r|temperature)\b")
#: Things that can be brighter, higher or too strong beside a light.
_OTHER_THING = re.compile(r"\b(?:colou?rs?|shader|materials?|texture|rough\w*|metal\w*|specular|bump|displac\w*|noise|samples?|camera|cam|lens|focal|frames?|resolution|units?|degrees?|"
                          r"met(?:re|er)s?|cm|closer|height|position|angle|radius|size|bigger|smaller|wider|width|scale|distance|shadows?|saturation|temp\w*|kelvin|opacity|density|"
                          r"intensity|contrast|gamma|node|nodes|network|setup|rig|one|two|three|four|five|six|percent|above|below|behind|ground|floor|ceiling|left|right|side|table)\b")
_CLAUSES = re.compile(r"\s*(?:[,;!?]+(?=\s|$)|\.(?=\s|$)|\s[-\u2013\u2014]+\s|\b(?:because|cause|cos|cuz|since)\b)\s*")
_UNSURE = re.compile(r"\b(?:except|apart from|other than|save for|aside from|but the|unless|if|until|when|than the|as the|ratio|but not|not the|without|don't|dont|do not|never)\b")

#: How it was, what somebody did, or how two things compare: nothing is asked for.
_IS_TOLD = re.compile(
    r"\b(?:used to|yesterday|earlier|last (?:week|night|time|round|version)|already|was|were|had|previously|over time|(?:other|previous) (?:shot|scene|version)|undo|revert|ctrl|go back|"
    r"signed off|happy with|goes|always|every (?:shot|version|\w+ version)|rule|correct for|on purpose|intentional\w*|by design|supposed to|meant to|"
    r"(?:i|we|he|she|they|you|someone|somebody)(?:'ve| have| has)? (?:just )?(?:made|brought|raised|lowered|took|taken|dropped|pushed|pulled|turned|bumped|dimmed|brightened|added|lifted|doubled|halved))\b|"
    r"(?:\b(?:is|are|looks?|feels?|gets?|got|reads?|seems?|went)|'s) (?:now |a bit |a touch |a little |slightly |much |way |getting |so much )*(?:brighter|dimmer|darker|hotter|stronger|weaker|higher|lower|up|down)\b")


@dataclass(frozen=True)
class Heard:
    """What one line says about light. ``names`` is None when it names no light."""
    names: "tuple[str, ...] | None" = None
    out: tuple[str, ...] = ()               # lights it takes out
    way: int = 0
    size: "float | None" = None             # stops, without a sign
    slight: bool = False
    value: "float | None" = None
    stated: bool = False                    # "to 2.5", not a bare "2.5"
    somewhere: bool = False
    missing: str = ""                       # a role no light has
    left: tuple[str, ...] = ()              # words nobody knows


def _plain(line: str) -> str:
    from synapse.panel.exposure_hold import plain_text
    text = plain_text(line)
    text = re.sub(r"(?<!\w )\b(?:whole |full )?stop and a half\b|\ba (?:whole|full|good) stop and a half\b", "a stop and a half", text)
    text = re.sub(r"\b(key|fill|rim|dome|back|bounce|top|sun|sky)lights?\b", r"\1 light", text)
    text = re.sub(r"\b(?:sky ?dome|dome ?sky)\b", "dome", text)
    text = re.sub(r"\b(wa|ye|so)(y|s|o)\2+\b", r"\1\2", text)
    text = re.sub(r",? ?\b(?:if (?:you (?:can|would|could|will|like|please|don't mind)|possible|that's ok(?:ay)?|it's not too much)|would (?:ya|you)(?= ?\W*$)|for me)\b", " ", text)
    text = re.sub(r"\b(one|two|three|four) and a half\b(?! ?-?stops?)", lambda hit: "%g" % (now._WORDS[hit.group(1)] + .5), text)
    text = re.sub(r"\ba (?:full|whole|good|solid) (one|two|three|four)\b(?! ?-?stops?)", r"\1 stops", text)
    text = re.sub(r"\bkeep (?:it|things|that) (?!at\b|the\b|same\b|as\b|there\b|on\b|off\b)[a-z]+(?=\W*$|,)", " ", text)
    text = re.sub(r"\bn\b", "and", re.sub(r"\benv(?:ironment)?(?= (?:light|map)?\b)|\bibl\b", "env", text))
    text = re.sub(r"\bwhen(?:ever)? you(?:'ve)? (?:get|got|have|can|find) ?(?:a |the )?(?:sec|second|minute|moment|chance|time)?\b", " ", text)
    return re.sub(r"(?<![\w'])[a-z]{3,}(?![\w'])", _spelled, text)


_SPELLED = ("key", "fill", "rim", "dome", "light", "down", "brighter", "dimmer", "darker", "bright", "stop", "stops", "half", "lower", "raise", "little", "slightly", "please", "exposure")


#: A light that is made, switched or moved, and not how bright one is.
_ANOTHER_JOB = re.compile(r"\b(?:add|make|create|build|get|give|want|need|put)(?: \w+)? (?:a|an|another|some|more|one more|two|three|new) (?:\w+ )?lights?\b|\bmore lights\b|"
                          r"\b(?:turn|turned|switch|shut)\b.*\b(?:on|off)\b|\blights? (?:on|off)\b(?! (?:the|my|her|his|camera|screen|frame)\b)|\badd (?:a |an |the )?\w+ lights?\b")
#: Said of a level alone. "Raise the key" and "drop the dome" can be about where it stands.
_OF_A_LEVEL = re.compile(r"\b(?:brighter|brighten\w*|dimmer|dim|dimming|darker|darken\w*|hotter|stronger|weaker|punch\w*|stops?|ev|exposure|brightness|"
                         r"doubl\w+|twice|halve|half|third|quarter|percent|pct|times|bit|touch|tad|hair|smidge\w*|slightly|more|less)\b|\d ?(?:%|x\b)")


def of_a_level(line: str) -> bool:
    """The line is about how much light, also where exposure_hold hears no order in it."""
    text = _plain(line)
    if not re.search(r"\b(?:lights?|lighting|lamps?|bright\w*|dim\w*|dark\w*|exposures?|stops?|\w+_lights?\d*|%s)\b" % "|".join(_CLEAR_ROLES), text):
        return False                        # "a bit stronger" may be about anything
    return bool(_OF_A_LEVEL.search(text) or _TOO_MUCH.search(text) or _TOO_LITTLE.search(text))


def _spelled(hit, known=()) -> str:
    """Two letters swapped, one left out or one typed twice: "rmi", "fil", "brigther"."""
    word = hit.group()
    if word in _KNOWN or word in _SPELLED or word in known or _UP.fullmatch(word) or _DOWN.fullmatch(word):
        return word
    for right in known or _SPELLED:
        if len(word) == len(right):
            near = any(word == right[:i] + right[i + 1] + right[i] + right[i + 2:] for i in range(len(right) - 1))
        elif len(word) == len(right) - 1 and len(word) > 2:
            near = any(word == right[:i] + right[i + 1:] for i in range(1, len(right)))
        else:
            near = len(word) == len(right) + 1 and any(word == right[:i] + right[i] + right[i:] for i in range(len(right)))
        if near:
            return right
    return word


def _lights_in(text: str, lights) -> "tuple[list[str], str, str]":
    """(names in the line's order, the line with a mark where each stood, a role no light has)."""
    spots = {}
    def put(pattern, names):
        nonlocal text
        def swap(hit):
            mark = "\u00ab%d\u00bb" % len(spots)
            spots[mark] = names
            return " %s " % mark
        text = re.sub(r"(?<![\w/\u00ab])%s(?:'s)?(?![\w\u00bb]| ?\d+\b(?!(?:\.\d+)? ?(?:stops?|ev|/|%%|percent|pct|x\b|times)))" % pattern, swap, text)
    for light in sorted(lights, key=lambda light: -len(light.name)):
        spoken = now._words(light.name)
        for said in dict.fromkeys((light.name.lower(), spoken)):
            if said not in ("light", "lights"):
                put(re.escape(said), (light.name,))
    missing = ""
    for role in now._ROLES:
        if role in ("back", "top", "spot", "area"):
            pattern = r"\b%s lights?" % role
        else:
            pattern = r"\b%ss?%s" % (role, _LIGHT_WORD)
        if not re.search(pattern + r"\b", text):
            continue
        has = tuple(light.name for light in lights if role in now._words(light.name).split())
        if not has and role in ("env", "hdri", "sky"):
            has = tuple(light.name for light in lights if "dome" in now._words(light.name).split())
        if not has:
            missing = missing or role
        put(pattern, has)
    order = [name for mark in re.findall(r"\u00ab\d+\u00bb", text) for name in spots[mark]]
    for mark, names in spots.items():
        text = text.replace(mark, "\u00ab%s\u00bb" % "|".join(names))
    return list(dict.fromkeys(order)), " ".join(text.split()), missing


_MARK = r"\u00ab([^\u00bb]*)\u00bb"
#: "The rim behind the teapot": where a named light stands. SYNAPSE can't check it, and doesn't have to when one light has the name.
_STANDS = re.compile(
    r"(?P<mark>%s)(?: (?:light|lamp))?(?:,? (?:that's|that is|which is|sitting|standing|up|over|out|down)(?= (?:on|behind|near|by|under|over|above|beside|next|in|at|to)\b))? "
    r"(?:(?:on|to|at|in|by|near|behind|under|over|above|beside|next to|in front of|off to|close to) (?:the |my |our |her |his |their |that |this )(?:(?:far|back|front|other|big|small|little|old) (?!needs?\b|should\b|is\b|looks?\b|feels?\b|down\b|up\b|by\b|a\b))?(?P<a>camera (?:left|right)|[a-z]+)|"
    r"(?:behind|near|beside|next to|in front of|over|above|under|on|to) (?P<b>her|him|them|it|camera(?: (?:left|right))?|frame (?:left|right)|screen (?:left|right)))(?: side)?(?: of (?:the )?(?:frame|shot|room|scene|camera|screen|table))?(?![\w'])" % _MARK)
#: "The fill next to the key": the key only says where.
_BY_A_LIGHT = re.compile(r"(?P<mark>%s)(?: (?:light|lamp))? (?:on|behind|near|beside|next to|in front of|over|above|under|below|opposite|(?:to|on) the (?:left|right) of) (?:the |my |our )?%s(?: (?:light|lamp))?" % (_MARK, _MARK))
_NO_PLACE = frozenset("whole moment same stop stops half quarter third light lights level exposure minute end time way double percent max maximum minimum".split())
_IS_MOVED = re.compile(r"\b(?:mov(?:e|ed|ing)|slid(?:e|ing)|shift|rotat\w+|aim\w*|point(?:ed|ing)?|plac(?:e|ed|ing)|swing|orbit|closer|further|farther|away|units?|degrees?|cm|met(?:re|er)s?)\b")


def _without_the_place(text: str) -> "tuple[str, bool]":
    """(the line without where its light stands, whether that place would have to tell several lights apart)."""
    if _IS_MOVED.search(text) or not (_OF_A_LEVEL.search(text) or _TOO_MUCH.search(text) or _TOO_LITTLE.search(text)):
        return text, False                  # "lower the key over the table" can be about where it hangs
    several = False
    text = _BY_A_LIGHT.sub(lambda hit: hit["mark"], text)

    def drop(hit):
        nonlocal several
        if hit["a"] in _NO_PLACE or hit["a"] and (_UP.fullmatch(hit["a"]) or _DOWN.fullmatch(hit["a"])):
            return hit.group()
        several = several or "|" in hit["mark"]
        return hit["mark"]
    return _STANDS.sub(drop, text), several


_LIST = r"(?:the |my )?%s(?:(?: |,|\+|&|and|or|the)*%s)*" % (_MARK, _MARK)
_PAIR = r"(?:the |my )?%s(?:(?: |\+|&|and|or|nor|the)*%s)*" % (_MARK, _MARK)
_TAKEN_OUT = re.compile(
    r"(?:\b(?:but )?not(?: on| for)?|\b(?:all|everything|them|everyone|any|each) but|\bexclud(?:e|ing)|\bomit|\bapart from|\bother than|\bexcept(?: for)?|\bwithout|\binstead of|\brather than|\bskip|\bleave out|\bminus) (?P<a>%s)|"
    r"\b(?:leave|keep) (?P<b>%s)(?: (?:alone|out(?: of (?:it|this))?|where (?:it|they) (?:is|are)|as (?:it is|it was|is|they are|they were)|(?:the )?same|there|untouched|unchanged|be))?(?=\W*$|,|\band\b)|"
    r"(?P<c>%s)(?: (?:is|are|looks?|seems?|feels?|stays?|can stay))?(?: (?:just )?(?:fine|good|ok|okay|right|perfect|put|the same|as is|where it is|as it is))+" % (_PAIR, _LIST, _LIST))


#: "To about 80 percent" and "up to half" name a level: no step comes out of them.
_TO_A_SHARE = re.compile(r"\b(?:to|at) (?:\w+ ){0,2}?\d+(?:\.\d+)? ?(?:%|percent\b|per cent\b|pct\b)|\b(?:up|brighten|raise|boost|increase|lift)\b.*\bto (?:\w+ )?half\b")


def _amount(text: str, toward: int = 0) -> "tuple[float | None, int, str, bool]":
    """(stops, a way it gives by itself, the rest of the line, whether that was one clear amount)."""
    if _TO_A_SHARE.search(text):
        return None, 0, text, False
    for pattern, stops in _TIMES:
        hit = pattern.search(text)
        if hit:
            return abs(stops), 1 if stops > 0 else -1, text[:hit.start()] + " " + text[hit.end():], True
    for pattern in (_SHARE, _FOLD):
        hits = list(pattern.finditer(text))
        if not hits:
            continue
        rest = text[:hits[0].start()] + " " + text[hits[0].end():]
        way = _way(rest) or (1 if pattern is _FOLD else toward)      # "2x"
        said = hits[0]["n"]
        many = now._WORDS[said] if said in now._WORDS else float(said)
        share = many / 100 if pattern is _SHARE else many
        factor = 1 + way * share if pattern is _SHARE else share
        if len(hits) > 1 or not way or factor <= 0 or pattern is _FOLD and share <= 1 or re.search(r"\bexposures?\b", text):
            return None, 0, rest, False     # 20 percent of an Exposure may mean the number or the light
        size = round(abs(math.log2(factor)), 2)
        return size, way, rest, 0 < size <= MOST
    for pattern in (now._STOPS, now._BY, _BY_WORD, _BY_DIGIT, _NUMBER_WORD, now._SIGNED, now._ADDED, _BARE_PART):
        hits = list(pattern.finditer(text))
        if not hits:
            continue
        hit = hits[0]
        rest = text[:hit.start()] + " " + text[hit.end():]
        if len(hits) > 1:
            return None, 0, rest, False
        signed = re.match(r"\s*([+-]|plus\b|minus\b)", hit.group())
        way = 0 if not signed else 1 if signed.group(1) in ("+", "plus") else -1
        if pattern is now._STOPS:
            size = now._size(hit)
            sign = re.search(r"([+-]) ?$", text[:hit.start()])
            way = way or (0 if not sign else 1 if sign.group(1) == "+" else -1)
        elif pattern is _BY_WORD:
            size = now._WORDS[hit["n"] or hit["u"] or hit["d"]]
        elif pattern is _NUMBER_WORD:
            size = now._WORDS[hit["n"]]
            rest = text[:hit.start("n")] + " " + text[hit.end("n"):]
        elif pattern is _BARE_PART:
            size = now._PARTS[hit["p"]]
        else:
            size = float(hit["n"])
        return size, way, rest, bool(size) and size <= MOST
    return None, 0, text, True


def _way(text: str) -> "int | None":
    """1, -1, 0 for no direction, None when the line says both."""
    much, little = _TOO_MUCH.search(text), _TOO_LITTLE.search(text)
    wrong = (-1 if much else 0) + (1 if little else 0)
    if much and little:
        return None
    rest = _TOO_LITTLE.sub(" ", _TOO_MUCH.sub(" ", text))
    for pattern, way in _SETTLED:
        if pattern.search(rest):
            other = _SETTLED[0 if way < 0 else 1][0].search(rest)
            if other or wrong and wrong != way:
                return None
            return way
    up, down = _UP.search(rest), _DOWN.search(rest)
    said = bool(up) - bool(down)
    if up and down:
        said = -1 if re.search(r"\b(?:pull|knock|tone|ease|cut)\b", rest) else 0
    if said and wrong and said != wrong:
        return wrong if re.search(r"\b(?:bump|push|pull|knock|punch|back|off)\b", rest) and said < 0 else None
    return said or wrong


def hear(line: str, lights, *, reply: bool = False, toward: int = 0) -> "Heard | None":
    """Every word of the order understood, or None. ``toward``: the way of the offer that ``line`` answers."""
    text = _plain(line)
    if not reply and _UNSURE.search(text) or _ANOTHER_JOB.search(text):
        return None
    text = re.sub(r"\bnot (?:up|down|brighter|dimmer|darker|less|more|lower|higher)\b", " ", text) if reply else text
    if not reply and _ASKS.match(text) and not re.search(r"\?\W*\w|,", text):
        return None                         # "why is the key so bright": nothing is ordered
    if not reply and re.search(r"(?:\b(?:to|at)|=) ?[-+]?\.?\d|\b(?:minus|less) (?:the|my)\b|/\w+/|^\W*(?:please |now |ok )?light (?:the|this|that|it|my|our|up)\b", text):
        return None                         # it gives the value itself, or leaves a light out
    if not reply and _IS_TOLD.search(text):
        return None
    names, text, missing = _lights_in(text, lights)
    several = False
    if not reply:
        text, several = _without_the_place(text)
        there = {name for marks in re.findall(_MARK, text) for name in marks.split("|")}
        names = [name for name in names if name in there]
    if missing == "bounce" and re.search(r"\b(?:more|less|much|enough|some|extra) bounce", _plain(line)):
        return None                         # a ball's, and no light has the name
    out: list[str] = []
    if reply:
        def drop(hit):
            out.extend(name for marks in re.findall(_MARK, hit.group()) for name in marks.split("|") if name)
            return " "
        text = _TAKEN_OUT.sub(drop, text)
        kept = {name for marks in re.findall(_MARK, text) for name in marks.split("|")}
        names = [name for name in names if name in kept]
    somewhere = False
    order, left, about = [], [], []
    size = value = None
    own_way, stated = 0, False
    parts = [part for part in _CLAUSES.split(text) if part and part.strip()]
    if not reply and len(parts) > 1 and any(_ASKS.match(part) for part in parts):
        return None                         # a question beside the order: the model can do both
    for part in parts:
        got = part
        if _TOO_MUCH.search(got) or _TOO_LITTLE.search(got):        # "too bright for a night scene"
            got = re.sub(r"\bfor (?:(?:a|an|the|this|my|our) )?(?!me\b|us\b)[a-z]+(?: (?:scene|shot|look|mood|sequence))?$", " ", got)
        if not re.search(_MARK, got):
            hit = _SOMEWHERE.search(got)
            if hit and not re.fullmatch(r"(?:the|that|this|a|one) (?:light|lamp|one)", hit.group()):
                somewhere, got = True, got[:hit.start()] + " " + got[hit.end():]
        by, way, rest, sure = _amount(got, toward)
        share = by is not None and (_SHARE.search(got) or _FOLD.search(got))
        if not sure:
            return None
        number_said = None
        if by is None:
            hits = list(_VALUE.finditer(rest))
            if len(hits) == 1:
                number_said = hits[0]
                rest = rest[:number_said.start()] + " " + rest[number_said.end():]
        if share and re.search(r"\bsoft\w*", rest):
            return None                     # "30 percent softer" is about its size
        rest = re.sub(_MARK, " ", _ALL.sub(" ", rest))
        for pattern in (_TOO_MUCH, _TOO_LITTLE, _SLIGHT, _UP, _DOWN):
            rest = pattern.sub(" ", rest)
        if reply:
            rest = re.sub(r"\bbut\b", " ", rest)
        odd = [word for word in re.findall(r"[^\s,.!?;:+&]+", rest) if word not in _KNOWN]
        # A light, which way, and words that name nothing else to do: it is only offered.
        loose = " ".join(odd)
        if odd and not share and ((re.search(_MARK, part) or somewhere or re.search(r"\b(?:the|that|this) (?:light|lamp)\b", got)) and _way(got) or by is not None and re.search(r"\bstops?\b", got) and (reply or _way(got))) and not (
                _CAN_CHANGE.search(loose) or _OTHER_THING.search(loose) or re.search(r"\d|\btimes\b|\bx\b", got if by is None else rest)
                or any(re.search(r"\b(?:(?:and|then)\b.*|(?:to|of(?: the)?|as|than|bright|hot|strong|high|intense|heavy|harsh|loud|dark|dim|weak|low|faint|dull|soft|thin)) %s(?!\w)" % re.escape(word), got) for word in odd if word not in ("brave", "bold"))):
            odd = []
        if odd:
            # A remark beside the order. It is left out only when it can't be part of the order.
            if len(parts) == 1 or by is not None or number_said or _CAN_CHANGE.search(got) or _way(got) and _OTHER_THING.search(" ".join(odd)):
                left += odd
                continue
            way_here = _way(re.sub(r"\b(?:up|down|back|off)\b", " ", got))
            if re.search(_MARK, got):               # "that fill is obnoxious, bring it down"
                order.append(re.sub(r"\b(?:up|down|back|off)\b", " ", got) if way_here else " ".join(re.findall(_MARK, got) and ["it"]))
                about += [name for marks in re.findall(_MARK, got) for name in marks.split("|")]
            elif _SLIGHT.search(got) and re.search(r"\b(?:it|them)\b", got):       # "thin it out a little"
                order.append("a little")
            continue
        if by is not None:
            if size is not None:
                return None
            size, own_way = by, way
        if number_said:
            if value is not None:
                return None
            value, stated = float(number_said["n"]), bool(number_said["said"])
        order.append(got)
        if re.search(_MARK, got) and (_way(got) or by is not None):
            about += [name for marks in re.findall(_MARK, got) for name in marks.split("|")]
    if about and not reply:
        names = [name for name in names if name in about]           # "the rim is lovely, the fill a bit weak"
    if left:
        return Heard(tuple(names) or None, tuple(out), 0, None, False, None, False, somewhere, missing, tuple(left))
    said = " , ".join(order)
    direction = _way(re.sub(r"\bback up\b", " ", said))
    if direction is None:
        return None
    if own_way and direction and own_way != direction:
        if any(p.search(text) for p, _ in _TIMES):
            direction = own_way             # "cut it in half", "crank the dome, twice as bright"
        else:
            return None
    direction = direction or own_way
    if not names and _ALL.search(re.sub(r"\ball (?:good|right|i)\b", " ", said)):
        names = [light.name for light in lights]
    return Heard(tuple(names) or None, tuple(out), direction, size, bool(_SLIGHT.search(said)), value, stated, somewhere or several, missing)


# -- the offer ----------------------------------------------------------------------------

def _question(lights, about, by, line, to=None, missing="", few=()):
    """``lights`` are plain tuples, as a question's values are kept as plain data."""
    from synapse.prompts.conversation import Question
    known = tuple((light.name, light.path, light.parm, light.value) for light in lights) if lights and isinstance(lights[0], Light) else tuple(lights)
    values = {"lights": known, "about": tuple(about), "by": by, "to": to, "missing": missing}
    if few and not about:
        values["few"] = tuple(few)          # only these are listed; another one can still be named
    can = tuple(name for name, _path, _parm, value in known if value is not None and (not few or name in few))
    return Question(ACTION, values, None if about else "about", () if about else can, line=line)


def _it(lights, edited) -> "tuple[str, ...]":
    """The light meant when none is named: selected, the only one, or the one just worked on. ``edited`` is
    a path, or the paths of the lights whose level was changed last. More than one can fit then."""
    if edited and not isinstance(edited, str):
        return tuple(light.name for light in lights if light.path in edited or light.selected)
    chosen = [light.name for light in lights if light.selected]
    if chosen:
        return tuple(chosen)
    if len(lights) == 1:
        return (lights[0].name,)
    last = [light.name for light in lights if light.path == edited]
    return tuple(last)


def first(line: str, lights, edited: str = ""):
    """The offer for a line that asks for more or less light, or None."""
    lights = [light for light in lights if light.parm]
    heard = hear(line, lights) if lights else None
    if heard is None or heard.left or not heard.way or heard.value is not None:
        return None
    size = heard.size if heard.size is not None else .5 if heard.slight else 1.0
    about = heard.names or (() if heard.somewhere or heard.missing else _it(lights, edited))
    if heard.missing and heard.names:
        return None
    if heard.somewhere and len(about) > 1:  # "the key on the left", and two are called key
        return _offer(lights, about, heard.way * size, line)
    return _offer(lights, about, heard.way * size, line, heard.missing, ask=not heard.names and not isinstance(edited, str))


def _offer(lights, about, by, line, missing="", ask=True):
    """``ask``: where several lights fit, SYNAPSE asks which one."""
    able = {light.name for light in lights if light.value is not None}
    if not able or about and not set(about) & able:
        return None                         # it moves or comes from an expression: the old words say so
    names = [light.name for light in lights]
    if len(set(names)) != len(names):
        return None                         # two lights of one name in two networks: which is which can't be said
    if ask and len(about) > 1:              # the one changed last and the one selected
        return _question(lights, (), by, line, missing=missing, few=about)
    return _question(lights, about, by, line, missing=missing)


_WRONG_WAY = re.compile(r"\b(?:(?:the )?other way(?: (?:round|around))?|(?:the )?opposite(?: (?:way|direction))?|wrong (?:way|direction)|reverse(?: (?:it|that))?|flip (?:it|that))\b")
_MORE_OF_IT = re.compile(r"\b(?:not enough|further|farther|deeper|even more|more than that|go more|bit more|little more|touch more)\b")
_LESS_OF_IT = re.compile(r"\b(?:too much|(?:not|less than) (?:that|so|as|quite (?:that|so)) (?:much|far|dramatic|strong)|not that|too far|less than that|too (?:drastic|big)|less drastic|gentler|smaller)\b")
_ALSO = re.compile(r"\b(?:too|as well|also)\b\W*(?:$|,)|^\W*(?:and|plus|also)\b")
_ASKS = re.compile(r"\W*(?:(?:ok|okay|so|and|but|wait|oh|well|hm+|um+|hey)\W+)*(?:is|are|am|was|were|does|did|do(?= (?:i|we|you|they)\b)|has|have|which|why|when|where|who|whose|what(?! (?:about|if)\b)|what's|whats|how(?! about\b)|should|will(?! you\b))\b")
_YES_TOO = r"(?:set (?:it|that|them)|that one|do that|that(?:'ll| will) do(?: nicely| fine)?|go on|make it so|(?:that|it|this) works|works(?: for me)?|to me|let's go|hit it|please)"
_FINE = frozenset("""where they abort off everything set ignore me it's its it that them they thing ones both alone is are as was were fine good okay ok really don't dont bother never mind nevermind nvm leave keep the for now then
    i i'll i'd we'll better actually sorry hm hmm ugh oh nah no nope not cancel scrap forget about all how way just want do did had already happy with like changed my mind thanks thank you wait stop""".split())
_CALLS_OFF = re.compile(r"\b(?:abort|hold off|leave everything|ignore (?:me|that|it)|no|nah|nope|cancel|scrap|forget|never ?mind|nvm|leave (?:it|them|that)|don't|dont|drop it|skip|stop(?! ?(?:up|down|and))|keep (?:it|them)|changed my mind|as (?:it is|is|they are|it was))\b")
_LEAD = re.compile(r"^\W*(?:(?:e+h+|er+m*|u+h+m*|mm+|no|nope|nah|yes|yeah|yep|ok|okay|sure|sorry|ugh|oh|wait|hm+|actually|well|right|good|great|cool|fine|sounds good|do it|go ahead)\b[ ,.!-]*)+")
_AGREES = re.compile(r"^\W*(?:yes|yeah|yep|yup|sure|ok|okay|go ahead|do it)\b")


def _by_level(text: str, options, lights) -> str:
    """"The one at 4.2", "the brightest one": the only light on the list with that Exposure."""
    from synapse.prompts import place
    has = [(light.value, light.name) for light in lights if light.name in options and light.value is not None]
    text = re.sub(r"\bzero\b", "0", place.trimmed(text))
    said = re.fullmatch(r"(?:the )?(?:one|light)?(?: ?(?:that's|that is|which is))?(?: ?(?:sitting|sat|set|with|at|on|exposure|an|the|of|value|has|having))+ (?P<n>-?\d*\.?\d+)(?: exposure)?|"
                        r"(?:the )(?P<m>-?\d*\.\d+|0)(?: (?:one|light))|(?P<m2>-?\d*\.\d+|0) (?:one|light)|"
                        r"(?:(?:the|one|light|that|is|with|has|it's|which) )*(?P<w>highest|brightest|strongest|hottest|lowest|dimmest|weakest|darkest)(?: (?:one|light|exposure|value|number|of (?:them|the lot)|now|right))*", text)
    if not said or not has:
        return ""
    if said["w"]:
        level = max(has)[0] if said["w"] in ("highest", "brightest", "strongest", "hottest") else min(has)[0]
    else:
        level = float(said["n"] or said["m"] or said["m2"])
    fits = [name for value, name in has if abs(value - level) < 1e-6]
    return fits[0] if len(fits) == 1 else ""


def read(line: str, waiting):
    """What ``line`` does to the waiting offer, as a ``prompts.reply.Reply``."""
    from synapse.prompts import place
    from synapse.prompts import reply as R
    values, text = waiting.values, _plain(line)
    lights = [Light(name, path, value, parm=parm) for name, path, parm, value in values["lights"]]
    choosing = waiting.asks is not None
    if not text.strip(" .!?,"):
        return R.Reply(R.OTHER)
    if choosing:
        text = place.named(text, waiting.options)       # "the first one, half a stop"
    else:
        text = re.sub(r"^\W*(?:all good|that's (?:fine|good|great|perfect))\b(?=\W+\w)", "good", text)
        text = re.sub(r"^\W*(?:mm+|mhm+|hm+|oh|aye aye)\b\W*(?=\w)", "", re.sub(r"^\W*(?:mhm+|uh ?huh|aye aye)\W*$", "yes", text))
        text = re.sub(r"^\W*(?:alright|all right|right|go on),? then\W*$", "do it", text)
        eased = re.sub(r"\b%s\b" % _YES_TOO, "do it", text)
        if (R._PLAIN_YES.fullmatch(text) or R._PLAIN_YES.fullmatch(eased) or R._PLAIN_YES.fullmatch(re.sub(r"(do it)(?: do it)+", r"\1", eased))) \
                and not R._DECLINES.fullmatch(text):
            return R.Reply(R.CONFIRM)
        if re.fullmatch("[\\s!.]*[\U0001f44d\u2705]+[\\s!.]*", text):
            return R.Reply(R.CONFIRM)
    if R._DECLINES.fullmatch(text):
        return R.Reply(R.CANCEL)
    if _CALLS_OFF.search(text) and all(word in _FINE or word in R._NO_FILL for word in re.findall(r"[a-z0-9']+", text)) \
            and not re.search(r"\bnot that\b", text):
        return R.Reply(R.CANCEL)
    if "?" not in text and R._PUT_OFF.search(text) and all(
            word in R._NO_FILL or word in R._YES or word in R._YES_FILL for word in re.findall(r"[a-z0-9']+", text)):
        return R.Reply(R.CANCEL)
    if not choosing and R._all_yes(text):       # "yes all of that"; "great" alone says neither
        return R.Reply(R.CONFIRM) if _AGREES.match(text) else R.Reply(R.CANCEL, why=R.UNCLEAR)
    if choosing:
        picked = None if re.match(r"\W*[-+] ?\d", text) else R._nth(text, waiting.options) or _by_level(text, waiting.options, lights)
        if picked:
            return R.Reply(R.ANSWER, {"about": (picked,), "missing": ""})
        if re.fullmatch(r"\W*(?:(?:ok|yes|yeah|do|oh|actually) )?(?:both|all|the lot)(?: of (?:them|'em|those))?(?: please| pls)?\W*", text):
            return R.Reply(R.ANSWER, {"about": waiting.options, "missing": ""})
    if _ASKS.match(text) or re.search(r"\b(?:if|unless|until|when|(?<!was )(?<!am )(?<!i'm )after|before)\b", text):
        return R.Reply(R.OTHER)
    turned = _WRONG_WAY.search(text)
    rest = re.sub(r"\b(?:rather than|instead of|not) (?:the |a |an |that |quite )*(?:full |whole |half |quarter )*(?:stops?|one|it)\b", " ", _LEAD.sub("", text))
    rest = re.sub(r"\b(?:(?:swap|move|switch|shift|apply|put|do|use) (?:that|it|this)|swap|switch) (?:to|on|onto|for|with)\b|\bi(?:'m| was| am) (?:talking about|after|thinking(?: of| about)?|referring to|on about|looking at)\b", " ", rest)
    rest = re.sub(r"\bwrong (?:one|light)\b|\b(?:i(?:'ve)? )?changed my mind\b", " ", rest)
    more, less = _MORE_OF_IT.search(rest), _LESS_OF_IT.search(rest)
    # Alone, "a bit less" is about the amount on offer, and not about the light.
    alone = re.fullmatch(r"\W*(?:(?:a|just|maybe|make it|go|do|little|lot|bit|touch|tad|hair|slightly|much|even|still|please) )*(?P<w>more|less|smaller|bigger)(?: (?:than that|please|then|though|maybe))*\W*", rest)
    if alone:
        more, less = (alone, None) if alone["w"] in ("more", "bigger") else (None, alone)
        rest = ""
    for pattern in (_WRONG_WAY, _LESS_OF_IT, _MORE_OF_IT):
        rest = pattern.sub(" ", rest)
    rest = re.sub(r"\b(?:instead|actually|(?:i )?mean(?:t)?|rather(?! than)|prefer|try|more like|like|that would be|that'd be|would be better|no more(?= ?\W*$)|(?:keep|leave) the (?:rest|others)(?: (?:alone|as (?:is|they are)|the same))?|i was thinking|thinking|apply|put it|do it|bigger|bolder|let's|rest|others?)\b", " ", rest)
    if re.search(r"\blights? (?:in|on|at|behind|near|by|under|over|above) ", rest):
        return R.Reply(R.OTHER)             # a place says nothing SYNAPSE can look up
    heard = hear(rest or "it", lights, reply=True, toward=-1 if values["by"] < 0 else 1)
    if heard is not None and heard.size is not None and not heard.way and not turned and re.search(r"\bby \S+\W*$", text) and "stop" not in text and heard.names is None:
        heard = None                        # "the client wants it by 5"
    if heard is None or heard.left or heard.missing or heard.somewhere:
        return R.Reply(R.OTHER)
    about, by = tuple(values["about"]), values["by"]
    if heard.names:
        about = tuple(dict.fromkeys(about + heard.names)) if _ALSO.search(text) and not choosing else heard.names
    about = tuple(name for name in about if name not in heard.out)
    if heard.out and not about and not heard.names and re.search(r"\b(?:leave|keep|forget|cancel|never ?mind|fine|good|ok|okay|as is)\b", text):
        return R.Reply(R.CANCEL)
    way = heard.way or (-1 if by < 0 else 1) * (-1 if turned else 1)
    if turned and heard.way:
        way = heard.way
    if heard.out and not set(heard.out) & set(values["about"]) and not (heard.names or heard.way or heard.size or heard.value is not None or heard.slight):
        return R.Reply(R.OTHER)             # "the fill looks fine", and the fill wasn't in it
    size = abs(by)
    if heard.names and heard.way and set(heard.names) != set(values["about"]) and not _LEAD.match(text) and not turned \
            and not _ALSO.search(text) and not re.search(r"\b(?:that much|same)\b", text):
        size = 1.0                          # "make the fill brighter": a request of its own
    if heard.way and re.search(r"\b(?:even|still)\b", text) and heard.way == (-1 if by < 0 else 1):
        size += .5
    if re.search(r"\bnotch\b", text) and heard.size is None:
        size = 1.0
    if heard.size is not None:
        size = heard.size
    elif more:
        size = size + .5
        way = -1 if by < 0 else 1
    elif heard.slight and not heard.way:
        size = .5
    elif less:
        size = size / 2
    elif heard.slight:
        size = .5
    changed = {"about": about, "by": way * size, "missing": ""}
    if heard.value is not None:
        changed["to"] = heard.value
        changed["stated"] = heard.stated
    said = bool(heard.names or heard.out or heard.way or heard.size is not None or heard.slight or heard.value is not None or turned or more or less)
    if not said:
        return R.Reply(R.OTHER)
    if heard.value is None:
        changed["to"] = values.get("to") if heard.names and not (heard.way or heard.size) else None
    if not set(about) & {light.name for light in lights if light.value is not None}:
        changed["about"] = ()
    same = all(values.get(key) == changed[key] for key in ("about", "by", "to"))
    if same:
        # "Yes, half a stop" repeats what is on screen.
        return R.Reply(R.CONFIRM if _AGREES.match(text) and not choosing else R.OTHER if choosing else R.AMEND, changed)
    return R.Reply(R.ANSWER if choosing and changed["about"] else R.AMEND, changed)


def sums(values) -> "list[tuple[str, str, str, float, float]]":
    """(name, path, parm, now, new) for each light in the offer that has one plain value."""
    return [(name, path, parm, value, values["to"] if values.get("to") is not None else round(value + values["by"], 4))
            for name, path, parm, value in values["lights"] if name in values["about"] and value is not None]


def _stops(by: float) -> str:
    size = abs(by)
    said = {.25: "A quarter stop", .5: "Half a stop", 1.0: "One stop", 1.5: "One and a half stops", 2.0: "Two stops"}.get(
        round(size, 3), "%s stops" % number(size))
    said = "%s %s" % (said, "up" if by > 0 else "down")
    # A share of the light comes out as an odd number of stops.
    odd = size < 1 and abs(size * 12 - round(size * 12)) > .05
    return "%s (about %d percent %s light)" % (said, round(abs(2 ** by - 1) * 100), "more" if by > 0 else "less") if odd else said


def question(q) -> str:
    """The offer in words, or "" for another question."""
    if q.action != ACTION:
        return ""
    values = q.values
    if q.asks:
        rows = ["%d. %s, Exposure %s" % (i, name, number(value)) for i, (name, value) in enumerate(
            ((n, v) for n, _p, _m, v in values["lights"] if v is not None and n in (values.get("few") or (n,))), 1)]
        lead = "If you want to try it: " if values.get("after") else ""
        lead += "No light here is called %s. " % values["missing"] if values.get("missing") else ""
        return "%sWhich light should go %s?\n\n%s\n\nType its name or number." % (
            lead, "up" if values["by"] > 0 else "down", "\n".join(rows))
    rows = sums(values)
    moving = [name for name, _p, _m, value in values["lights"] if name in values["about"] and value is None]
    note = "\n\nNot in this: %s. The value changes over time or comes from somewhere else." % ", ".join(moving) if moving else ""
    given = values.get("to") is not None
    if len(rows) == 1:
        name, _path, _parm, old, new = rows[0]
        said = "%s Exposure is %s now. " % (name, number(old))
        said += "Set it to %s?" % number(new) if given else "%s is %s. Set it?" % (_stops(values["by"]), number(new))
    else:
        said = "%s:\n\n" % ("All to %s" % number(values["to"]) if given else _stops(values["by"]))
        said += "\n".join("- %s: Exposure %s to %s" % (name, number(old), number(new)) for name, _p, _m, old, new in rows[:_SHOWN])
        if len(rows) > _SHOWN:
            said += "\n- and %d more" % (len(rows) - _SHOWN)
        said += "\n\nSet them?"
    if values.get("after"):
        said = "If you want to try it: " + said
    return "%s%s\n\nType yes or no, or change it, such as \u201c%s\u201d." % (
        said, note, "one stop" if abs(values["by"]) == .5 else "half a stop")


# -- in the panel ---------------------------------------------------------------------------

def _scene_lights() -> "list[Light]":
    try:
        import hou
        return now.lights(hou)
    except Exception:  # noqa: BLE001 -- no scene to read: the plain words are said instead
        logger.debug("lights not read", exc_info=True)
        return []


def _just_edited(panel) -> str:
    edits = getattr(panel, "_last_edits", None) or ()
    return str(edits[-1].get("node") or "") if edits else ""


_LEVEL_PARM = re.compile(r"exposure|intensity", re.I)


def last_lit(panel, lights) -> "tuple[str, ...]":
    """The lights whose level the last work changed, or nothing when it ended with something else."""
    there = {light.path for light in lights}
    edits = [e for e in getattr(panel, "_last_edits", None) or () if e.get("node")]
    if not edits or edits[-1]["node"] not in there or not _LEVEL_PARM.search(str(edits[-1].get("parm") or "")):
        return ()
    return tuple(dict.fromkeys(e["node"] for e in edits if e["node"] in there and _LEVEL_PARM.search(str(e.get("parm") or ""))))


def light_made(panel, made) -> None:
    """A light that SYNAPSE just built is the one changed last: "a bit less" is about it."""
    panel._last_edits = [{"op": "set_parm", "node": light.path, "parm": light.parm, "value": light.value}
                         for light in _scene_lights() if light.path in made and light.parm and light.value is not None]


def remember_levels(panel, line: str = "") -> None:
    """Before the model may change a light: "too much" afterwards is about how far it went, and which way."""
    from synapse.panel import exposure_hold
    if not line or exposure_hold._related(panel, exposure_hold._text(line)) or of_a_level(line):
        panel._levels_before = {light.path: light.value for light in _scene_lights()}


def _moved(panel, lights, paths) -> float:
    """How far the last work moved the light, in stops; 0 when that isn't known or they went different ways."""
    before = getattr(panel, "_levels_before", None) or {}
    ways = {round(light.value - before[light.path], 4) for light in lights
            if light.path in paths and light.value is not None and before.get(light.path) is not None}
    return ways.pop() if len(ways) == 1 else 0.0


#: About the change itself, so which way it goes depends on the last one.
_WENT_TOO_FAR = re.compile(r"\b(?:too much|(?:bit|little|touch|tad) much|too far|over ?did it|over ?done|over ?shot|overcooked|not (?:so|that|as|quite (?:so|that)|quite as) (?:much|far)|that far|too big a (?:jump|change|step)|"
                           r"too drastic|less drastic|(?:meet|split|go) (?:me |it |the )?(?:in the middle|the difference|halfway)|half ?way back|gone too far)\b")
_GO_ON = re.compile(r"\b(?:not (?:quite |really |nearly |far )?enough|not (?:quite )?there(?: yet)?|further|farther|keep (?:going|it coming)|carry on|go on|and again|(?:same|once|one more time|do (?:it|that)) again|again|same (?:again|amount|move)|"
                    r"more of (?:that|the same)|even more|more still|needs more|another (?:one )?like that)\b")
#: Beside those, only words that carry nothing of their own.
_BESIDE_THEM = frozenset("""a an the it it's its that that's this is was i i'd i'm we you went gone go going still just bit little touch tad hair slightly way far whoa woah oh ok okay hmm hm um uh ah no nah nope yeah yes sorry please pls plz
    thanks now then maybe think feels feel looks look like seems of same way as much more push take bring pull go move bump actually honestly quite really probably kinda kind there yet by in on so and but one direction keep got make for me mate""".split())
#: Said without a light, these are about something else: a shadow, a wish to go back, one node more.
_NOT_A_LEVEL = re.compile(r"\b(?:soft\w*|harsh\w*|shadows?|bounce\w*|(?:more|less|some|another|one) of (?:them|those|these|it)|another one|one more(?! (?:\w+ )?(?:stop|notch|step|half|third|quarter|time)\b)|(?:push|pull|move|go|come|zoom) (?:it |that )?(?:in|out|over|round|around|across|left|right|closer)\b|"
                          r"(?:put|bring|get|take|want|have|give|go|going|change|set|switch|turn|move|roll|bring) (?:it|that|this|them|me)? ?(?:one )?(?:all )?back(?! (?:up|down|off|a (?:bit|touch|tad|hair|little|smidge|stop|third|half|quarter|notch)|half|slightly|some|by|one|two|\d))|back to|as it was|"
                          r"the (?:bump|pop|push|cut|back|drop|kick|lift|pull|crank|shave|trim)|(?:i|we|they|he|she) (?:really |do |quite )?(?:like|love|prefer|liked|loved)|more or less|less is|up to|down to the|off the|higher up|on top|back in|(?:take|pull|move) (?:it|that|them) (?:back )?out|punch in|set (?:it |that |the )?(?:\w+ )?up|back (?:is|hurts)|more like|better|enough(?! for)|"
                          r"tone down the|reds?|blues?|greens?|warm\w*|cool\w*|quiet|loud|open|start|first|before)\b|^\W*(?:cut|drop|back|down|off|open|trim|pop|push|pull|plus|add|minus|lose|lift|kick)\W*$")
_FROM_MOVE = (.25, 2.0)


#: Who passes the wish on, and what only makes it polite.
_PASSED_ON = re.compile(r"^\W*(?:(?:the |my |our )?(?:sup\w*|lead|director|client|boss|dop|dp|cd|ad|producer|they|he|she)(?:'s)? (?:says?|said|notes?|wants?|wanted|reckons?|thinks?|feels?|asks? for|asked for|is asking for|would like|prefers?)|(?:sup|lead|client|director) note|note)\b[\s:,-]*(?:it's |it is |it |that |to have |to see )?")
_POLITE_END = re.compile(r"[\s,.!-]*\b(?:(?:would|will|might|should|could) (?:be (?:nicer?|lovely|good|great|better|ideal|perfect)|do(?: it)?|help|work)|fix (?:it )?(?:pls|plz|please)|(?:pls|plz|please) fix|innit|tbh|imo|if (?:poss|possible)|ta|for sure|if you can)\W*$")
_THE_PICTURE = r"(?:highlights?|whites?|face|skin|hair|eyes?|edges?|subject|shot|scene|image|frame|picture|plate|everything|it|that|this|thing)"
_AS_SAID = (
    (r"\b(didn|don|isn|wasn|doesn|won|can|wouldn|shouldn|couldn|aren)t\b", r"\1't"), (r"\b(that|it|what|there)s\b", r"\1's"),
    (r"\b(\d*\.?\d+) of an? stop\b", r"\1 stop"), (r"\b(?:reign|rein|reel) (?:it|that|this) (?:back )?in\b", "lower it"), (r"\breign\b", "rein"), (r"\b(?:ugh |ow |ouch |argh )?(?:my|the) (?:poor )?eyes\b", " "), (r"\blil'?(?=\W|$)", "little"), (r"\b(?:wind|winding|scale|scaling|roll|rolling|rein|reining|reel|reeling|walk|walking|ramp|ramping|nudging|dialing|dialling|cranking|creep|inch)\b", "bring"),
    (r"\b(?:cheeky|wee|teeny|tiny|teensy|small|good|nice|solid|gentle|quick) (?=(?:bit|touch|tad|little|hair|smidge|nudge|bump|amount|push))", ""),
    (r"\b(?:a )?(?:gnat'?s?(?: (?:whisker|bit|wing|hair|tail))?|whisker|fraction|dash|pinch|sliver|shade|teeny|nudge|smidgin|smidgeon|tick|scooch|skosh|bitty)\b", "a bit"),
    (r"\b(?:loads|heaps|tons|tonnes|lots|a lot|a ton|miles|a fair bit|a good bit|a good deal|considerably|significantly|substantially|noticeably|seriously|massively|quite a bit)\b", "way"),
    (r"\bgive (?:it|that|this|her|him) (?:some|a bit of|a bit more|a little|more|a|some more|a bit)(?: more)? (?:welly|oomph|juice|beans|gas|love|punch|kick|life|pop|zing|power|boost|push|energy|presence)\b", "raise it"),
    (r"^\W*(?:(?:nah|nope|no|naw|ugh|argh|ooh?|oof|whoa|woah|wow|yikes|blimey|crikey|jeez|christ|hmm+|umm+|err+|ehh?|meh|sorry|right|ok|okay|yeah|yep|nice|cool|great|good|perfect|lovely|better|closer|almost|nearly|so|and|but)\b[\s,.!-]*)+(?=\w)", ""),
    (r"\b(?:not|isn't|doesn't|never) (?:really |quite )?(?:punch|read|cut|show|com|pop|register)(?:ing|s|es)?(?: (?:through|up|enough|out))?\b", "too dark"),
    (r"\bextra\b", "more"), (r"\b(a (?:bit|touch|tad|hair|little)) under\b", r"\1 less"), (r"\b(a (?:bit|touch|tad|hair|little)) over\b", r"\1 too bright"),
    (r"\bnot (?:so|as|that|quite so|quite as|quite that) (?:bright|strong|hot|intense|heavy|loud|high|powerful)\b", "less"), (r"\bnot (?:so|as|that|quite so|quite as|quite that) (?:dark|dim|low|weak|dull)\b", "more"),
    (r"\b(?:soften|reduce|lower|drop) the (?:strength|level|amount|power|output)\b", "lower it"), (r"\b(?:raise|increase|boost|up) the (?:strength|level|amount|power|output)\b", "raise it"),
    (r"\b(nuk|kill|burn|blow|blast|blind|fry|cook|eat|clipp|flood)ing (?:out )?(?:(?:my|her|his|the|its|their|our) )?(?:\w*%s)\b" % _THE_PICTURE, r"\1ing"),
    (r"\b(?:the |my |her |his )?%s(?: is| are|'s|'re) (?=(?:\w+ )?(?:clipping|clipped|blown|burning|burnt|burned|nuked|too|way too|so|a (?:bit|touch|tad|little) (?:hot|bright|dark|much)))" % _THE_PICTURE, "it's "),
    (r"\b(?:can|could)(?: barely| hardly|'t|not)(?: really)? (?:tell|see|notice|spot)(?: (?:the|a|any))? (?:difference|change)\b|\b(?:barely|hardly) (?:moved|changed|noticeable|did anything|any (?:difference|change))\b|\b(?:didn't|doesn't|not) (?:go|do|went) (?:far )?enough\b|\bnot far enough\b", "not enough"),
)
_LEAVE_IT = re.compile(r"\b(?:no|not any|any) (?:more|less|brighter|dimmer|darker|higher|lower|hotter|further)\b(?! than)|\b(?:leave|keep) (?:it|that)\b|\b(?:don't|do not|never|without)\b")
#: "Half that": half as far as it went.
_HALF_OF_IT = re.compile(r"\W*(?:(?:make it|do|go|try|only|just|maybe|no|nah|ok|by|about|more like) )*half (?:of )?(?:that|the (?:amount|change|jump|move))(?: (?:please|pls|then|amount|much))*\W*")


def _as_said(text: str) -> str:
    """The same wish in the words ``hear`` knows. Only for a line that names no light."""
    for pattern, plainer in _AS_SAID:
        text = re.sub(pattern, plainer, text)
    text = _POLITE_END.sub(" ", _PASSED_ON.sub(" ", text))
    text = re.sub(r"(?<![\w'])[a-z]{3,}(?![\w'])", lambda hit: _spelled(hit, ("more", "less", "back", "much", "little", "touch", "slightly", "higher", "hotter", "stronger")), text)
    return " ".join(text.split())


def _is_about_a_thing(text: str, lights) -> bool:
    """"Text is huge, dial it down": a remark beside the order names what the order is for."""
    parts = [part for part in _CLAUSES.split(text) if part and part.strip()]
    for part in parts if len(parts) > 1 else ():
        alone = hear(part, lights, reply=True)
        if alone is not None and not alone.left:
            continue
        odd = "|".join(re.escape(word) for word in (alone.left if alone else re.findall(r"[\w'-]+", part)))
        if len(part.split()) > 5 or _SETTLED[0][0].search(part) or _SETTLED[1][0].search(part) or re.search(
                r"\b(?:the|a|an|my|our|your|his|her|their|on|in|of|with) (?:\w+ )?(?:%s)\b|\b(?:%s) (?:is|are|was|isn't|looks?|feels?|needs?|has)\b" % (odd, odd), part):
            return True
    return False


def nameless(line: str, lights, last, moved: float = 0.0):
    """The offer for "a bit less" or "too much", right after the level of ``last`` was changed. Or None."""
    lights = [light for light in lights if light.parm]
    text = _as_said(_plain(line))
    if _LEAVE_IT.search(_plain(line)):
        return None
    if _HALF_OF_IT.fullmatch(text) and moved and last:
        return _offer(lights, _it(lights, tuple(last)), -moved / 2, line)
    if not last or not text.strip(" .!?,") or _ASKS.match(text):
        return None
    far, on = _WENT_TOO_FAR.search(text), _GO_ON.search(text)
    if far or on:
        rest = _GO_ON.sub(" ", _WENT_TOO_FAR.sub(" ", text))
        if not (far and on) and all(word in _BESIDE_THEM for word in re.findall(r"[^\s,.!?;:]+", rest)):
            if not moved:
                return None                 # nobody knows which way it went: the model reads it
            still = far and re.search(r"\bstill\b", text)
            way = 1 if moved > 0 else -1
            way = -1 if still else -way if far else way
            size = abs(moved) if not far and re.search(r"\b(?:again|same)\b", text) else min(max(round(abs(moved) * 2) / 4, _FROM_MOVE[0]), _FROM_MOVE[1])
            return _offer(lights, _it(lights, tuple(last)), way * size, line)
    said = re.sub(r"\banother (?=(?:\w+ )?(?:half|third|quarter|stop|notch|\d))", " ", text) if _DOWN.search(text) else text
    said = re.sub(r"\b(?:take|knock|shave|pull) (?P<size>.+?) out(?= of it\b|\W*$)", r"\g<size> less", said)
    said = _GO_ON.sub(" ", said) if _way(_GO_ON.sub(" ", said)) else said
    if _NOT_A_LEVEL.search(said) or _NOT_A_LEVEL.search(text):
        return None
    heard = hear(said, lights)
    if heard is None or heard.names or heard.missing or heard.somewhere or _is_about_a_thing(said, lights):
        return None
    asked = first(said, lights, tuple(last))
    return asked and replace(asked, line=line)


def answers(panel, line: str) -> bool:
    """An offer waits and this line is about it. The panel then reads it before anything holds it."""
    from synapse.panel import prompt_drive
    from synapse.prompts import reply
    waiting = getattr(getattr(panel, "_prompt_talk", None), "waiting", None)
    return (waiting is not None and waiting.action == ACTION and prompt_drive.enabled()
            and read(line, waiting).kind != reply.OTHER)


def offer(panel, line: str, held: bool) -> bool:
    """Put the offer on screen for a line about how bright a light is. False: there is none to make.
    ``held``: exposure_hold stops this line otherwise."""
    from synapse.panel import prompt_drive
    if not prompt_drive.enabled() or getattr(panel, "_pending_context", None):
        return False
    asked, says_so = None, held or of_a_level(line)
    if not says_so and not getattr(panel, "_last_edits", None):
        return False
    lights = _scene_lights()
    lit = last_lit(panel, lights)
    if says_so:
        asked = first(line, lights, lit or _just_edited(panel))
    if asked is None and lit and not prompt_drive.waits(panel):     # a question that waits is what a nameless line answers
        asked = nameless(line, lights, lit, _moved(panel, lights, lit))
    if asked is None:
        return False
    panel._light_refused, panel._exposure_deferred = None, False
    panel._hide_turn_receipt()
    prompt_drive._heard(panel, line)
    prompt_drive.ask(panel, asked)
    return True


#: "Should the rim", "is the rim", "do you think the rim": what is left names the light and its way.
_ASKING = re.compile(r"^\W*(?:(?:so|and|but|ok|okay|hey|hm+|um+|honestly|also)\b\W*)*(?:(?:do you (?:think|reckon|feel)|i wonder if|wondering if|would you say|not sure if|i feel like|feels like)\b\W*)?"
                     r"(?:(?:should|shouldn't|would|wouldn't|is|isn't|are|aren't|does|doesn't|do)\b\W*(?:we (?:have|make|get)\b\W*)?)?", re.I)


def keep_for_after(panel, line: str, held: bool) -> bool:
    """"Should the rim be brighter?": the model says what it thinks first, and the offer comes under it."""
    from synapse.panel import prompt_drive
    if not prompt_drive.enabled() or getattr(panel, "_pending_context", None):
        return False
    says_so, asked = held or of_a_level(line), None
    if not says_so and not getattr(panel, "_last_edits", None):
        return False
    lights = _scene_lights()
    lit = last_lit(panel, lights)
    if says_so:
        asked = first(_ASKING.sub("", line.replace("\u2019", "'"), count=1), lights, lit or _just_edited(panel))
    elif lit:                               # "whoa, too much"
        panel._offer_after = nameless(line, lights, lit, _moved(panel, lights, lit))
        return panel._offer_after is not None
    panel._offer_after = asked
    if panel._offer_after is not None and not panel._offer_after.values["about"] and not re.search(r"\b(?:lights?|lighting|exposure)\b", line, re.I):
        panel._offer_after = None               # "do the debris bounce too much?" is about no light
    return panel._offer_after is not None


def after_answer(panel, stopped: bool = False) -> bool:
    """The answer is there: now the step, unless another question waits already."""
    from synapse.panel import prompt_drive
    asked, panel._offer_after = getattr(panel, "_offer_after", None), None
    if asked is None or stopped or prompt_drive.waits(panel):
        return False
    fresh = {light.path: light.value for light in _scene_lights()}
    lights = tuple((n, p, m, fresh.get(p)) for n, p, m, _v in asked.values["lights"] if p in fresh)
    if not lights or asked.values["about"] and not any(n in asked.values["about"] and v is not None for n, _p, _m, v in lights):
        return False
    prompt_drive.ask(panel, replace(asked, values={"after": True, **asked.values, "lights": lights}))
    return True


THINKS = ("the artist asks what you think. Nothing may change in this turn, and every change is refused. Look at what the line names, then say what you "
          "think and why, in two or three sentences. Where the scene doesn't tell, such as how a picture looks, say that. ")
STEP_FOLLOWS = "SYNAPSE shows the step with its value under your reply and asks for the yes, so give no new value and don't ask"
NO_STEP = "If a change would help, name one step with its value and ask whether to do it"


#: For the model, where the answer says where the light stands in the picture.
WHICH = ("It says which light by where it is, which SYNAPSE can't read. Look at the lights, where they stand and what they point at, and say "
         "in one or two sentences which one that is, by its node name, and how you know. Set nothing: SYNAPSE asks its question again under your reply")


#: For the model, where an offer about a light's Exposure was not answered in words SYNAPSE reads.
NOT_SET = ("If it adds to that request, go on with it, and set a light's Exposure only to a value the artist gave in words. "
           "If it is about something else, leave that request")


def by_its_look(line: str, asked) -> bool:
    """"The one behind her" answers "which light?", though not by a name or a place on the list."""
    if asked.asks is None:
        return False
    text = _plain(line)
    return bool(len(text.split()) <= 14 and not _ANOTHER_JOB.search(text) and re.fullmatch(
        r"\W*(?:(?:no|yes|ok|okay|oh|er|um|hm|just|only|i mean|i meant|it's|that's|use|take|do|for|the light)\W+)*(?:the |that |this )?(?:\w+ )?(?:one|light|lamp|guy|thing)s?(?: that's| that is| which is)? "
        r"(?:on|behind|near|by|under|over|above|below|beside|next to|in front of|in|at|from|closest|nearest|furthest|farthest|hitting|lighting|pointing|aimed|coming|facing|shining|casting|making|doing|to)\b.*", text))


def for_an_opinion(panel) -> str:
    """For the model, with a line that asks for an opinion."""
    return THINKS + (STEP_FOLLOWS if getattr(panel, "_offer_after", None) is not None else NO_STEP)


def levels_for(panel) -> str:
    """For the model, with a line SYNAPSE couldn't read right after a light's level was changed: the sums, so that it
    doesn't ask the artist for a number. "Half a stop less" is then an offer of SYNAPSE's own again."""
    if not getattr(panel, "_last_edits", None):
        return ""
    lights = _scene_lights()
    lit = last_lit(panel, lights)
    rows = ["%s Exposure is %s now, half a stop less is %s and half a stop more is %s" % (
        light.name, number(light.value), number(light.value - .5), number(light.value + .5))
        for light in lights if light.path in lit and light.value is not None][:4]
    return "" if not rows else (". %s. If the line asks for more or less light, change nothing yet and don't ask for a number: say those values and "
                                "let the artist pick, such as \"half a stop less\"" % "; ".join(rows))


def refused(panel, line: str) -> None:
    """Keep a line that was stopped without an offer: the next one may be the rest of it."""
    from synapse.panel import prompt_drive
    panel._light_just_refused = (prompt_drive._hip(),)
    before = getattr(panel, "_light_refused", None)
    panel._light_refused = "%s\", and then \"%s" % (before, line) if before and _goes_on(panel, line) else line


_WHY = re.compile(r"\b(?:why(?:'s|'d)?|how come|what's (?:stopping|wrong|the (?:problem|reason|issue|matter|hold ?up))|what (?:stopped|went wrong)|(?:the|a|any|what) reason|reasons?|explain)\b|^\W*(?:huh|what|wait)\b.*\b(?:nothing|not|didn't|no)\b")
_IN_A_WHY = frozenset("""why how come what what's is the a an any reason reasons problem issue matter wrong went holdup hold up explain being for that this it not no nope can can't cannot could couldn't
    do don't did didn't does doesn't will won't would wouldn't are aren't was wasn't isn't were weren't you your synapse just me tell please pls then so but and ok okay hey um uh huh wait hm hmm er oh seriously really exactly
    now even to of on in with about do doing done change changed changing set setting adjust adjusted touch happen happened happening nothing anything work worked working refuse refused refusing reject rejected stop stopped stopping
    say said saying no let allow allowed blocked block skip skipped ignore ignored request edit my i asked ask light lights lamp exposure brightness turn there here from go going gone through
    why's why'd how'd same moved move skipping leave left alone one those these happens turned both gives give see here's deal cause because
    still at all though tho man dude mate lol ffs wtf the""".split())


def next_line(panel) -> None:
    """Called for every line, first: "why?" is about a stop only when it comes right after it."""
    panel._light_stop_before, panel._light_just_refused = getattr(panel, "_light_just_refused", None), None


def says_why(panel, line: str) -> bool:
    """"Why?" right after SYNAPSE stopped a change to a light: the reason, from who stopped it. The
    model never saw the stop, and asked for its reason it made one up."""
    from synapse.panel import prompt_drive
    just, before = getattr(panel, "_light_stop_before", None), getattr(panel, "_light_refused", None)
    if not just or not before or just != (prompt_drive._hip(),):
        return False
    text = re.sub(r"\b(did|do|is|was|does|wo|ca|would|could|are|were)nt\b", r"\1n't", _plain(line))
    if not _WHY.search(text) or re.search(r"\bdid you (?:just )?(?:change|touch|move|set|turn|adjust)\b", text):
        return False
    lights = _scene_lights()
    names, left, _missing = _lights_in(text, lights)
    if re.match(r"\W*(?:please )?explain\b(?! (?:why|that|yourself)\b)", text) and re.search(r"\w", text.partition("explain")[2]):
        return False                        # "explain the rim light"
    if any(word not in _IN_A_WHY for word in re.findall(r"[a-z0-9']+", re.sub(r"\b(?:dim|brighten|raise|lower) (?=it\b|that\b|the\b|my\b| )", " ", re.sub(_MARK, " ", left)))):
        return False                        # "why is the teapot grey"
    asked = _plain(re.split(r'", and then "', before)[-1])
    meant = now.meant(asked, lights)
    about = [light for light in meant if light.value is not None]
    twins = sorted({light.name for light in meant if sum(other.name == light.name for other in lights) > 1})
    how = " Say the light and how much, such as \u201c%s half a stop up\u201d, and I'll show the number first." % (about[0].name if about else "key light")
    if twins:
        reason = "and more than one light is called %s, so I can't tell which one you mean" % twins[0]
        how = " Give one of them another name, or tell me its path and the value."
    elif meant and not about:
        reason = "and the Exposure of %s changes over time or comes from somewhere else, so there is no one value to start from" % meant[0].name
        how = " Tell me the value it should have, or change it where it comes from."
    else:
        reason = "and your request didn't give me one I could be sure of"
    said = ("I stopped that myself, before the model saw it. I only set a light's Exposure to a value you state or say yes to, "
            "%s. Nothing was changed." % reason)
    said += "".join(" %s Exposure is %s now." % (light.name, number(light.value)) for light in about[:_SHOWN])
    prompt_drive.say(panel, said + how)
    panel._light_just_refused = just
    return True


def _goes_on(panel, line: str) -> bool:
    from synapse.panel import exposure_hold
    text = _plain(line)
    return len(text.split()) <= 6 or exposure_hold._related(panel, text) or bool(re.search(r"\b(?:%s)\b" % "|".join(_CLEAR_ROLES), text))


def just_refused(panel, line: str) -> str:
    """For the model: the request that was stopped just before ``line``, which it never saw."""
    before = getattr(panel, "_light_refused", None)
    if not before or not _goes_on(panel, line):
        return ""
    return ("just before, the artist asked \"%s\". SYNAPSE stopped it, because it gives no new Exposure for the light, and nothing "
            "was changed. If the line below adds the value or the light, do that request with it, and set only a value the "
            "artist gave. If it is about something else, leave that request" % re.sub(r"[\[\]\s]+", " ", before).strip())


def run(panel, values: dict, line: str) -> bool:
    """Set exactly what was on screen, through the tool the model has, as one request to undo."""
    from synapse.panel import decision_hold, prompt_drive
    from synapse.prompts.conversation import Question
    rows, there = sums(values), {light.path: light for light in _scene_lights()}
    panel._exposure_deferred = False
    gone = [name for name, path, *_ in rows if path not in there]
    if gone or not rows:
        prompt_drive.say(panel, "%s is not in the scene any more, so nothing was changed." % (", ".join(gone) or "That light"))
        return True
    if any(there[path].value is None or abs(there[path].value - old) > 1e-6 for _n, path, _p, old, _new in rows) and not values.get("stated"):
        # A yes belongs to the numbers it was shown.
        fresh = tuple((n, p, m, there[p].value if p in there else None) for n, p, m, _v in values["lights"])
        if not any(there[path].value is not None for _n, path, *_ in rows):
            prompt_drive.say(panel, "That light's Exposure changes over time or comes from somewhere else now, so nothing was changed.")
            return True
        prompt_drive.say(panel, "The Exposure changed since that question, so nothing was set. Here it is with today's value.")
        prompt_drive.ask(panel, Question(ACTION, {**values, "lights": fresh}, line=line))
        return True
    calls = [{"node": path, "parm": parm, "value": new} for _n, path, parm, _old, new in rows]
    against = [(call, found) for call in calls for found in (decision_hold.conflicts(
        "houdini_set_parm", call, line=line, asked=prompt_drive.notes_asked(panel)),) if found]
    if len(calls) == 1 and against:
        call, found = against[0]
        prompt_drive.ask(panel, Question("held_edit", {"tool": "houdini_set_parm", "input": call, "found": found, "line": line}, line=line),
                         decision_hold.plan(found))
        prompt_drive.asked_about(panel, found)
        return True
    if against:
        prompt_drive.asked_about(panel, [c for _call, found in against for c in found])
        names = {path: name for name, path, *_ in rows}
        prompt_drive.say(panel, "Nothing was changed. A saved decision stands against changing %s. Name the lights to change without it." %
                         ", ".join(names[call["node"]] for call, _found in against))
        return True
    use = getattr(panel, "_held_tool_call", None) or prompt_drive._call_tool
    panel._levels_before = {path: light.value for path, light in there.items()}
    done: list = []

    def call():
        for row, given in zip(rows, calls):
            _result, error = use("houdini_set_parm", given)
            if error:
                return done, error
            done.append(row)
        return done, None

    def words(result, error):
        said = ["%s Exposure is %s now, it was %s." % (name, number(new), number(old)) for name, _p, _m, old, new in done]
        panel._last_edits = [{"op": "set_parm", "node": path, "parm": parm, "value": new} for _n, path, parm, _old, new in done] or getattr(panel, "_last_edits", None)
        if error and not done:
            return "", "The Exposure was not changed. %s" % error
        if error:
            said.append("The rest was not changed. %s" % error)
        return "\n".join(said), ""
    return prompt_drive._edit(panel, call, words, line, {"changed": [path for _n, path, *_ in rows]})
