"""What a held "a bit less" would come to: today's Exposure and the number asked for.

SYNAPSE doesn't change a light's Exposure without a stated value (exposure_hold). The stop
that says so reads the light and does the sum, because an artist who has to look the value up
types a wrong one, and a model asked for it guessed twice. One stop is 1 in Exposure, and twice
the light is one stop. A light whose value moves over time, or comes from an expression, gets no sum.
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass

from synapse.panel import exposure_hold

logger = logging.getLogger(__name__)

RULE = "I only set a light's Exposure to a value you state. "
SENT = "I did not send this edit."
_PARMS = (("xn__inputsexposure_vya", "xn__inputsexposure_control_wcb"), ("light_exposure", None))
_SHOWN = 6

# Which way. A plain word or verb always counts; "bump" and "pull" only when nothing else says.
_UP = re.compile(r"\b(?:up|more|higher|brighter|hotter|stronger|raise|increase|boost|brighten|add|plus|too (?:dark|dim|low))\b|(?<![\w.])\+(?=\s?\.?\d)")
_DOWN = re.compile(r"\b(?:down|less|lower|darker|dimmer|weaker|reduce|decrease|drop|cut|dim|darken|shave|trim|lose|minus|subtract|too (?:bright|hot|high|strong))\b|(?<![\w.])-(?=\s?\.?\d)")
_UP_LOOSE = re.compile(r"\b(?:bump|push|lift|crank|another|open)\b")
_DOWN_LOOSE = re.compile(r"\b(?:pull|knock|tone|ease|kill|take)\b")
_WORDS = {"a": 1.0, "an": 1.0, "one": 1.0, "single": 1.0, "full": 1.0, "another": 1.0, "couple": 2.0, "couple of": 2.0,
          "two": 2.0, "three": 3.0, "four": 4.0, "five": 5.0, "six": 6.0}
_PARTS = {"half": .5, "quarter": .25, "third": 1 / 3, "two thirds": 2 / 3, "three quarters": .75}
_NUM = r"(?:\d+(?:\.\d+)?|\.\d+)"
_COUNT = "|".join(sorted(_WORDS, key=len, reverse=True))
# Each is a whole amount: a digit, "of", "or" or "and a half" left beside it means it was not understood.
_STOPS = re.compile(
    r"(?<![\w.,/-])(?:(?P<whole>\d+)(?: and)? )?(?P<top>\d+) ?/ ?(?P<bottom>\d+)(?: of an?| an?)?[ -]?(?:stops?|ev)\b"
    r"|(?<![\w.,/-])[+-]? ?(?P<n>%s)(?P<nhalf> and a half)?(?: (?:full|whole|more))?[ -]?(?:ev|stops?)\b"
    r"|\b(?P<pre>(?:%s) and (?:a|one) (?:half|quarter|third)|(?:a |one )?(?:%s)(?: of)?(?: an?| one)?)[ -]stops?\b"
    r"|\b(?P<w>(?:a )?(?:%s)(?: (?:full|whole|more))?) (?:ev|stops?)\b(?P<half> and (?:a|one)[ -]half\b(?: stops?\b)?)?"
    % (_NUM, _COUNT, "|".join(sorted(_PARTS, key=len, reverse=True)), _COUNT))
_BY = re.compile(r"\bby (?P<n>%s)(?![\w.,%%/-]| ?(?:%%|x\b|times|percent|of|and|or|to)\b)" % _NUM)
_SIGNED = re.compile(r"(?:(?<![\w.])[+-] ?|\b(?:plus|minus) )(?P<n>%s)(?![\w.,%%/-])" % _NUM)
_ADDED = re.compile(r"\b(?:add|subtract|knock|take|shave|trim) (?P<n>%s) (?=(?:to|from|off)\b)" % _NUM)
_PERCENT = re.compile(r"\bby (?P<n>%s) ?(?:%%|percent\b)|(?<![\w.,/-])(?P<m>%s) ?(?:%%|percent) (?=brighter|darker|dimmer|more|less|up|down|hotter)" % (_NUM, _NUM))
# These say how much light by themselves, and which way.
_TIMES = ((re.compile(r"\b(?:double|(?:make |to be )?twice as bright)\b"), 1.0), (re.compile(r"\bhalve\b|\b(?:cut|reduce|drop|bring) .*\b(?:in|by) half\b(?! (?:a|an|of|stop)\b|-)|\bhalf as bright\b"), -1.0),
          (re.compile(r"\bquarter\b(?= (?:the|that|this|its) )"), -2.0))
_ROLES = ("key", "fill", "rim", "back", "kicker", "bounce", "dome", "sun", "sky", "env", "hdri", "moon", "top", "spot", "area")
_VAGUE = re.compile(r"\b(?:a |the |just )*(?:(?:tiny |little |wee )?(?:bit|touch|tad|hair|little|smidge)|slightly|some|somewhat)\b")
# What may stand beside the amount and the light. Any other word can change what is asked for
# ("don't", "except", "to 80%", "the fill is fine"), and then no sum is given.
_BESIDE = frozenset("""a an the my our that this it its it's is be on of for from by in as at with me i i'd we we'd us you to
    please pls plz thanks thank cheers now just then so ok okay hey hi synapse maybe lets let's can could would will like love want wants need needs
    should make makes making give get have take taking bring bringing turn dial put go try crank bump push pull lift knock tone ease kill
    raise raising increase boost brighten add lower lowering reduce decrease drop dropping cut dim dimming darken shave trim lose off mind bringing
    exposure exposures brightness level light lights lighting too bright dark hot dim up down more less higher lower brighter darker dimmer hotter
    lovely nice great overall come coming if how about what gimme yo ta u another open much so very subtract""".split())


@dataclass(frozen=True)
class Light:
    name: str
    path: str
    value: "float | None"           # None: it moves or comes from an expression
    selected: bool = False
    parm: str = ""


def direction(text: str) -> int:
    """1 for more light, -1 for less, 0 when the line says both or neither."""
    # "less dark" and "not so bright" turn the word round, and then no sum is safe.
    if re.search(r"\b(?:not|less|no longer|isn't|never|don't|without) (?:(?:so|as|too|quite|that) )?(?:bright|dark|dim|hot|low|high)\b", text):
        return 0
    up, down = _UP.search(text), _DOWN.search(text)
    if not up and not down:
        up, down = _UP_LOOSE.search(text), _DOWN_LOOSE.search(text)
    return bool(up) - bool(down)


def _size(hit) -> "float | None":
    if hit["top"]:
        return float(hit["whole"] or 0) + float(hit["top"]) / float(hit["bottom"]) if float(hit["bottom"]) else None
    if hit["n"]:
        return float(hit["n"]) + (.5 if hit["nhalf"] else 0)
    if hit["pre"]:
        said = re.sub(r"^(?:a|one) (?!and\b)|(?: of)?(?: an?| one)?$", "", hit["pre"]) if " and " not in hit["pre"] else hit["pre"]
        whole, _, part = said.partition(" and ")
        return _WORDS[whole] + _PARTS[part.split()[-1]] if part else _PARTS.get(said)
    said = re.sub(r" (?:full|whole|more)$", "", hit["w"])
    return _WORDS.get(said, _WORDS.get(said[2:])) + (.5 if hit["half"] else 0)


def _amount(text: str) -> "tuple[float | None, str]":
    """The stops asked for, below 0 for less light, and the line without the words that said so."""
    way = direction(text)
    for pattern, stops in _TIMES:
        hit = pattern.search(text)
        if hit:
            # Twice an Exposure of 3 may mean the number or the light.
            sure = "exposure" not in text and way * stops >= 0
            return (stops if sure else None), text[:hit.start()] + (" " if sure else " ? ") + text[hit.end():]
    hits = list(_STOPS.finditer(text)) or list(_PERCENT.finditer(text)) or list(_BY.finditer(text)) or list(_SIGNED.finditer(text)) or list(_ADDED.finditer(text))
    if len(hits) != 1 or not way:
        return None, text
    hit = hits[0]
    if hit.re is _PERCENT:
        factor = 1 + way * float(hit["n"] or hit["m"]) / 100
        size = way * math.log2(factor) if factor > 0 and "exposure" not in text else None
    else:
        size = _size(hit) if hit.re is _STOPS else float(hit["n"])
    return (way * size if size else None), text[:hit.start()] + " " + text[hit.end():]


# A reason after the order: "rim down a stop, it's burning the hair". Left out only when it can't change the order.
_REASON = re.compile(r"(?:[,.;?!]+ |\b(?:because|cause|cos|cuz|since)\b).*$")
_MATTERS = re.compile(r"\d|\b(?:stops?|not?|n't|don't|never|except|but|only|if|when|unless|until|till|instead|actually|wait|then|and|or|also|maybe|half|double|twice|up|down|more|less|"
                      r"higher|lower|brighter|darker|raise|same|than|as|too|light|lights|back|again|while|with|keep|leave|%s)\b" % "|".join(_ROLES))


def asked(text: str, all_lights) -> "tuple[float | None, bool]":
    """(the stops asked for or None, whether every word of the line was understood)."""
    why = _REASON.search(text)
    if why and why.start() and not _MATTERS.search(why.group()) and not any(light.name.lower() in why.group() for light in all_lights):
        text = text[:why.start()]
    names = sorted({light.name.lower() for light in all_lights}, key=len, reverse=True)
    for name in names:
        text = re.sub(r"(?<!\w)%s(?:'s)?(?!\w)" % re.escape(name), " light ", text)
        spoken = _words(name)
        if " " in spoken:
            text = re.sub(r"(?<!\w)%s(?:'s)?(?!\w)" % re.escape(spoken), " light ", text)
    text = re.sub(r"\b(?:%s)(?:'s)?(?: lights?\b)?" % "|".join(_ROLES), " light ", text)
    text = " ".join(text.split())
    text = re.sub(r"\blights?(?:\s*(?:,|\band\b)+\s*(?:the )?lights?)+", " light ", text)
    text = re.sub(r"\b(?:all|every|each|both)\b(?= (?:of )?(?:the |my )?lights?)|\beverything\b(?! (?:but|except))", " ", text)
    if re.search(r"\bas (?:the |my |our )?lights?\b", text):        # "half as bright as the key"
        return None, False
    by, rest = _amount(text)
    rest = re.sub(r"\bplus\b|\bminus\b", " ", _VAGUE.sub(" ", rest))
    # "1.5 stops up" leaves "up"; a number, a "?" or a second sum left over was not understood.
    return by, all(word in _BESIDE for word in re.findall(r"[^\s,.!?;:]+", re.sub(r"[?!.]+\s*$", "", rest))) and " ? " not in rest


def lights(hou) -> "list[Light]":
    """Every light node with an Exposure of its own. It reads stored values and cooks nothing."""
    found, seen = [], set()
    for category in (hou.lopNodeTypeCategory(), hou.objNodeTypeCategory()):
        for name, kind in category.nodeTypes().items():
            if "light" not in name.lower():
                continue
            for node in kind.instances():
                if node.path() in seen or node.isInsideLockedHDA():
                    continue
                for parm_name, control_name in _PARMS:
                    parm = node.parm(parm_name)
                    if parm is None:
                        continue
                    seen.add(node.path())
                    control = node.parm(control_name) if control_name else None
                    plain = not parm.keyframes() and (control is None or control.eval() == "set")
                    found.append(Light(node.name(), node.path(), float(parm.eval()) if plain else None, node.isSelected(), parm_name))
                    break
    return sorted(found, key=lambda light: light.path)


def _words(name: str) -> str:
    return " ".join(re.findall(r"[a-z]+|\d+", re.sub(r"([a-z])([A-Z])", r"\1 \2", name).lower()))


def meant(text: str, all_lights) -> "list[Light]":
    """The lights a line is about: named in full, else by role, else all, selected, or the only one."""
    left, found = text, []
    for light in sorted(all_lights, key=lambda light: -len(light.name)):    # key_light2 before key_light
        for name in (re.escape(light.name.lower()), re.escape(_words(light.name))):
            left, hits = re.subn(r"(?<![\w/])%s(?:'s)?(?!\w| ?\d)" % name, " ", left)
            if hits:
                found.append(light)
                break
    roles = [role for role in _ROLES if re.search(r"\b%s(?:s|'s)?%s" % (role, r"\b(?= light)" if role in ("back", "top", "spot", "area") else r"(?![a-z\d])"), left.replace("_", " "))]
    if roles:
        # A role that no light has, or a number that isn't in a name, gives nothing: another light's
        # number would be the wrong one.
        numbered = re.search(r"\b(?:%s)[ _]?(?:light)?[ _]?\d+\b(?!\.\d|[\d.]|,\d| ?(?:stops?|ev|%%|x\b|/|-|(?:and|or|to)\b))" % "|".join(roles), left)
        for role in roles:
            named = [] if numbered else [light for light in all_lights if role in _words(light.name).split() and light not in found]
            if not named:
                return []
            found += named
    if found:
        return [light for light in all_lights if light in found]
    if re.search(r"\b(?:all|every|each|everything|lights)\b", text):
        return list(all_lights)
    chosen = [light for light in all_lights if light.selected]
    if chosen:
        return chosen
    return all_lights if len(all_lights) == 1 else []


def number(value: float) -> str:
    return "%g" % (round(value, 2) + 0.0)


def words(text: str, all_lights) -> str:
    """The stop for a line that gives no value, with the number where there is one."""
    about = [light for light in meant(text, all_lights) if light.value is not None]
    if not about:
        known = [light for light in all_lights if light.value is not None]
        if not known or meant(text, all_lights):
            return exposure_hold.STOP
        now = ", ".join("%s %s" % (light.name, number(light.value)) for light in known[:_SHOWN])
        more = " and %d more" % (len(known) - _SHOWN) if len(known) > _SHOWN else ""
        return "%sExposure is now: %s%s. Tell me which light, and the value it should have. %s" % (RULE, now, more, SENT)
    (by, understood), way = asked(text, all_lights), direction(text)
    if not understood:
        by, way = None, 0
    each = by if by is not None else way * .5 if _VAGUE.search(text) or not re.search(r"\d|\bstops?\b", text) else None
    lines = []
    for light in about[:_SHOWN]:
        line = "%s Exposure is %s now." % (light.name, number(light.value))
        if each:
            line += (" What you ask comes to %s." if by is not None else " Half a stop %s is %%s." % ("more" if way > 0 else "less")) % number(light.value + each)
        lines.append(line)
    if len(about) > _SHOWN:
        lines.append("%d more lights are not shown." % (len(about) - _SHOWN))
    if not each:
        return "%s%s Tell me the value it should have. %s" % (RULE, " ".join(lines), SENT)
    send = "set the %s Exposure to %s." % (about[0].name, number(about[0].value + each))
    if len(about) > 1:
        return "%s%s To do it, send a line for each light, for example: %s %s" % (RULE, " ".join(lines), send, SENT)
    return "%s%s To do it, send: %s %s" % (RULE, " ".join(lines), send, SENT)


def stop_message(line: str) -> str:
    """The words for a held line, read from the open scene; without one, the plain rule."""
    try:
        import hou
        found = lights(hou)
    except Exception:  # noqa: BLE001 -- the stop is still said, without the numbers
        logger.debug("lights not read", exc_info=True)
        found = []
    return words(exposure_hold.plain_text(line), found)
