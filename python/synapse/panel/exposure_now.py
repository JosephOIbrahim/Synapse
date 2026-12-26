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

_UP = r"(?:up|more|higher|brighter|hotter|stronger|double|doubled|twice|triple|tripled|too (?:dark|dim|low))"
_DOWN = r"(?:down|less|lower|darker|dimmer|weaker|half(?! (?:a |an )?stops?\b)|halve|halved|quarter(?! (?:of )?(?:a |an )?stops?\b)|too (?:bright|hot|high|strong))"
_UP_VERB = r"(?:another|raise|increase|boost|bump|push|lift|brighten|crank|add)"
_DOWN_VERB = r"(?:reduce|decrease|drop|cut|dim|pull|knock|tone|darken|ease|kill|take|shave|trim|lose|shed)"
_COUNT = {"a": 1.0, "an": 1.0, "one": 1.0, "single": 1.0, "full": 1.0, "another": 1.0, "two": 2.0, "couple": 2.0, "three": 3.0, "four": 4.0, "five": 5.0,
          "half": .5, "quarter": .25, "third": 1 / 3}
_NUM = r"\d+(?:\.\d+)?|\.\d+"
_STOPS = re.compile(r"(?:(?P<whole>\d+) (?:and )?)?(?P<top>\d+)\s*/\s*(?P<bottom>\d+)(?: (?:of )?an?)?[ -]?stops?\b"
                    r"|(?P<n>%s)[ -]*(?:ev|stops?)\b"
                    r"|\b(?P<w>%s)(?: (?:of|an?|full|whole|more))*[ -]stops?\b(?P<and> and (?:a|one) half\b)?" % (_NUM, "|".join(_COUNT)))
_BY = re.compile(r"\bby (?P<n>%s)(?!\s*(?:%%|x\b|times|percent))" % _NUM)
_SIGNED = re.compile(r"(?<![\w.])(?P<sign>[+-])\s?(?P<n>%s)\b" % _NUM)
_PERCENT = re.compile(r"(?P<n>%s)\s*(?:%%|percent\b)" % _NUM)
_TIMES = re.compile(r"\b(?:(?P<n>%s) ?(?:x|times)\b|(?P<w>double|doubled|twice|triple|tripled|halve|halved|(?:in |by )?half(?! (?:a |an )?stops?\b)|quarter(?! (?:of )?(?:a |an )?stops?\b)))" % _NUM)
_FACTOR = {"double": 2.0, "doubled": 2.0, "twice": 2.0, "triple": 3.0, "tripled": 3.0, "halve": .5, "halved": .5, "half": .5, "quarter": .25}
# Too many things in the line to do one sum for.
_COMPARED = re.compile(r"\b(?:than|match|same as|like the|between|ratio|under|over|below|above)\b")


@dataclass(frozen=True)
class Light:
    name: str
    path: str
    value: "float | None"           # None: it moves or comes from an expression
    selected: bool = False


def _plain(text: str) -> str:
    """"A stop and a half" as a number, so that its "half" is not taken for halving."""
    return re.sub(r"\b(?:a |one )?stop and (?:a|one)[ -]half\b(?: stops?\b)?", "1.5 stops", text)


def direction(text: str) -> int:
    """1 for more light, -1 for less, 0 when the line says both or neither."""
    text = _plain(text)
    # "less dark" and "not so bright" turn the word round, and then no sum is safe.
    if re.search(r"\b(?:not|less|isn't|never|don't) (?:(?:so|as|too|quite) )?(?:bright|dark|dim|hot|low|high)\b", text):
        return 0
    up, down = re.search(r"\b%s\b" % _UP, text), re.search(r"\b%s\b" % _DOWN, text)
    if not up and not down:
        up, down = re.search(r"\b%s\b" % _UP_VERB, text), re.search(r"\b%s\b" % _DOWN_VERB, text)
    if not up and not down:
        signs = {hit["sign"] for hit in _SIGNED.finditer(text)}
        up, down = "+" in signs, "-" in signs
    return bool(up) - bool(down)


def change(text: str) -> "float | None":
    """The stops the line asks for, below 0 for less light; None when it gives no amount."""
    text, way = _plain(text), direction(text)
    if not way or _COMPARED.search(text):
        return None
    amounts = list(_STOPS.finditer(text))
    if len(amounts) > 1:
        return None
    if amounts:
        hit = amounts[0]
        if hit["top"]:
            size = float(hit["whole"] or 0) + (float(hit["top"]) / float(hit["bottom"]) if float(hit["bottom"]) else 0)
        else:
            size = float(hit["n"]) if hit["n"] else _COUNT[hit["w"]] + (.5 if hit["and"] else 0)
        return way * size if size else None
    percent = _PERCENT.search(text)
    if percent:
        factor = 1 + way * float(percent["n"]) / 100
        return math.log2(factor) if factor > 0 else None
    times = _TIMES.search(text)
    if times:
        factor = float(times["n"]) if times["n"] else _FACTOR[times["w"].split()[-1]]
        if factor <= 0:
            return None
        return way * abs(math.log2(factor)) or None
    plain = _BY.search(text) or _SIGNED.search(text)
    return way * float(plain["n"]) if plain and float(plain["n"]) else None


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
                    found.append(Light(node.name(), node.path(), float(parm.eval()) if plain else None, node.isSelected()))
                    break
    return sorted(found, key=lambda light: light.path)


_ROLES = ("key", "fill", "rim", "back", "kicker", "bounce", "dome", "sun", "sky", "env", "hdri", "top", "spot", "area")


def _words(name: str) -> str:
    return " ".join(re.findall(r"[a-z]+|\d+", re.sub(r"([a-z])([A-Z])", r"\1 \2", name).lower()))


def meant(text: str, all_lights) -> "list[Light]":
    """The lights a line is about: named in full, else by role, else selected, else the only one."""
    exact = [light for light in all_lights if re.search(r"(?<!\w)%s(?!\w)" % re.escape(light.name.lower()), text)]
    if exact:
        return exact
    said = " %s " % _words(text)
    full = [light for light in all_lights if " %s " % _words(light.name) in said]
    if full:
        return full
    roles = [role for role in _ROLES if re.search(r"\b%s(?:s|'s)?\b(?! (?:off|down|up|to)\b)" % role if role in ("back", "top") else r"\b%s(?:s|'s)?\b" % role, text)]
    if roles:
        # A role that no light has gives nothing: another light's number would be the wrong one.
        return [light for light in all_lights if set(roles) & set(_words(light.name).split())]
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
    by, way = change(text), direction(text)
    lines = []
    for light in about[:_SHOWN]:
        line = "%s Exposure is %s now." % (light.name, number(light.value))
        if by is not None:
            line += " What you ask comes to %s." % number(light.value + by)
        elif way:
            line += " Half a stop %s is %s." % ("more" if way > 0 else "less", number(light.value + way * .5))
        lines.append(line)
    first = about[0]
    to = first.value + (by if by is not None else (way or 1) * .5)
    return "%s%s To do it, send: set the %s Exposure to %s. %s" % (RULE, " ".join(lines), first.name, number(to), SENT)


def stop_message(line: str) -> str:
    """The words for a held line, read from the open scene; without one, the plain rule."""
    try:
        import hou
        found = lights(hou)
    except Exception:  # noqa: BLE001 -- the stop is still said, without the numbers
        logger.debug("lights not read", exc_info=True)
        found = []
    return words(exposure_hold.plain_text(line), found)
