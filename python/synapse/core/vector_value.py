"""A vector the way a model writes one, as the list a parameter takes.

``{"x": 0, "y": 5, "z": 0}`` and ``"{0 0 3}"`` name every number and its place, and were refused
or dropped. Anything that could be read another way comes back as it was sent."""
from __future__ import annotations

import re
from typing import Any, List, Optional

_ORDERS = ("xy", "xyz", "xyzw", "rgb", "rgba")
_NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?"
_BRACKETS = re.compile(r"\s*[\[({]\s*(%s(?:(?:\s*,\s*|\s+)%s){1,3})\s*[\])}]\s*" % (_NUMBER, _NUMBER), re.I)


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def as_list(value: Any) -> Any:
    """``value``, or the list for an object whose keys are exactly x, y, z (or r, g, b)."""
    if isinstance(value, dict) and value and all(isinstance(key, str) for key in value):
        parts = {key.lower(): part for key, part in value.items()}
        for order in _ORDERS:
            if len(parts) == len(value) and set(parts) == set(order) and all(map(_number, parts.values())):
                return [parts[letter] for letter in order]
    return value


def bracketed(value: Any) -> Optional[List[float]]:
    """The numbers of ``"{0 0 3}"`` or ``"(0, 0, 3)"``, else None. For a parameter that is known
    to be a vector: on a text setting such words are the value itself."""
    match = _BRACKETS.fullmatch(value) if isinstance(value, str) else None
    return [float(part) for part in re.findall(_NUMBER, match.group(1), re.I)] if match else None
