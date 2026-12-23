"""Checks the model's values against a recipe's slots. Nothing here reads a scene.

``validate`` returns every slot by name (an unfilled one holds its default, or
None), or a Refusal that names the value to fix. A slot whose default is None
lets the recipe pick, so the receipt can say that SYNAPSE chose it.
"""
from __future__ import annotations

import math
import re
from typing import Any, Mapping

from .contract import Recipe, Refusal, Slot

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_PRIM_PATH = re.compile(r"(/[A-Za-z_][A-Za-z0-9_]*)+")
_NODE_PATH = re.compile(r"(/[A-Za-z_][A-Za-z0-9_]*([.-][A-Za-z0-9_]+)*)+")
_NUMBER = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d{1,3})?")
_SIZE = re.compile(r"(\d{1,6})\s*[xX\u00d7]\s*(\d{1,6})")
_LONGEST_PATH = 512

#: Scene-linear RGB for plain colour words. Any other word is refused, not guessed.
COLORS: Mapping[str, tuple[float, float, float]] = {
    "white": (0.8, 0.8, 0.8), "grey": (0.18, 0.18, 0.18), "gray": (0.18, 0.18, 0.18),
    "black": (0.02, 0.02, 0.02), "red": (0.6, 0.03, 0.03), "green": (0.05, 0.35, 0.06),
    "blue": (0.03, 0.09, 0.55), "yellow": (0.75, 0.55, 0.04), "orange": (0.75, 0.22, 0.03),
    "purple": (0.2, 0.04, 0.4), "brown": (0.16, 0.07, 0.03),
}


class Word(tuple):
    """A color that was given as a word: the numbers are SYNAPSE's, not the artist's."""


class _Bad(ValueError):
    """The message completes "<slot> needs ..."."""


def _number(value: Any, slot: Slot) -> float:
    if isinstance(value, str) and _NUMBER.fullmatch(value.strip()):
        value = value.strip()
    elif isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _Bad("a number")
    try:
        number = float(value)
    except OverflowError:
        raise _Bad("a finite number") from None
    if not math.isfinite(number):
        raise _Bad("a finite number")
    low, high = slot.minimum, slot.maximum
    if (low is not None and number < low) or (high is not None and number > high):
        raise _Bad(_range(low, high))
    return number


def _range(low, high) -> str:
    if high is None:
        return "a number of at least %g" % low
    if low is None:
        return "a number of at most %g" % high
    return "a number from %g to %g" % (low, high)


def _integer(value: Any, slot: Slot) -> int:
    number = _number(value, slot)
    if number != int(number):
        raise _Bad("a whole number")
    return int(number)


def _flag(value: Any, _slot: Slot) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    raise _Bad("true or false")


def _choice(value: Any, slot: Slot) -> str:
    for choice in slot.choices:
        if isinstance(value, str) and value.strip().lower() == choice.lower():
            return choice
    raise _Bad("one of: " + ", ".join(slot.choices))


def _matching(pattern, what):
    def check(value: Any, _slot: Slot) -> str:
        if not isinstance(value, str) or len(value) > _LONGEST_PATH or not pattern.fullmatch(value):
            raise _Bad(what)
        return value
    return check


def _color(value: Any, _slot: Slot) -> tuple[float, ...]:
    if isinstance(value, str) and value.strip().lower() in COLORS:
        return Word(COLORS[value.strip().lower()])
    channel = Slot("", "number", "", minimum=0.0, maximum=1.0)
    if isinstance(value, (list, tuple)) and len(value) == 3:
        try:
            return tuple(_number(v, channel) for v in value)
        except _Bad:
            pass
    raise _Bad("three numbers from 0 to 1, or one of: " + ", ".join(COLORS))


def _resolution(value: Any, slot: Slot) -> tuple[int, int]:
    if isinstance(value, str):
        found = _SIZE.fullmatch(value.strip())
        value = found.groups() if found else None
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise _Bad("a width and height, such as 1920x1080")
    return _integer(value[0], slot), _integer(value[1], slot)


_CHECKS = {
    "choice": _choice, "number": _number, "integer": _integer, "flag": _flag,
    "name": _matching(_NAME, "a plain name: letters, numbers and underscores, not starting with a number"),
    "prim_path": _matching(_PRIM_PATH, "one full prim path, such as /world/chair, with no wildcards"),
    "node_path": _matching(_NODE_PATH, "one full node path, such as /obj/geo1, with no wildcards"),
    "color": _color, "resolution": _resolution,
}


def is_node_path(value: Any) -> bool:
    return isinstance(value, str) and len(value) <= _LONGEST_PATH and bool(_NODE_PATH.fullmatch(value))


def shown(value: Any) -> str:
    """What the model sent, short enough for a message."""
    text = repr(value)
    return text if len(text) <= 60 else text[:57] + "..."


def validate(recipe: Recipe, raw: Any) -> "dict[str, Any] | Refusal":
    if raw is None:
        raw = {}
    if not isinstance(raw, Mapping):
        return Refusal("values.shape", "The recipe values must be a set of named values.")
    known = [slot.name for slot in recipe.slots]
    unknown = [shown(name) for name in raw if name not in known]
    if unknown:
        return Refusal("values.unknown", "%s has no value called %s." % (recipe.title, ", ".join(unknown)),
                       "It takes: %s." % ", ".join(known))
    values = {}
    for slot in recipe.slots:
        value = raw.get(slot.name)
        if value is None or (isinstance(value, str) and not value.strip()):
            if slot.required:
                return Refusal("values.missing", "%s needs %s." % (recipe.title, slot.name),
                               "%s: %s." % (slot.name, slot.says))
            values[slot.name] = slot.default
            continue
        try:
            values[slot.name] = _CHECKS[slot.kind](value, slot)
        except _Bad as bad:
            return Refusal("values.invalid", "%s needs %s. It was given %s."
                           % (slot.name, bad, shown(value)))
    return values
