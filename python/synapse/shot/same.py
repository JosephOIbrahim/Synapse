"""When two values of a look are the same, and what a setting is called. Plain data: no pxr."""
from __future__ import annotations

import re

CLOSE = 1e-5               # part of the number that is float noise: 0.35 and 0.349999994 are one value
TINY = 1e-6
FLOAT_NOISE = 1.2e-7       # the same for a position, see ``apart``

VERSIONED = r"(?<![a-z])v\d+"           # v012, as a scene's name says which version it is

_FIRST = re.compile(r"^(inputs|primvars:karma:object|primvars:karma|karma:(global|light|camera|cam|object|product|pass)|karma|primvars:ri|primvars|ri):")
_NAMES = {"f stop": "f-stop"}


class Scene:
    """Compares values of two looks. The scene's own name in a file's path is no change: shot_v011
    reads its caches from shot_v011, and shot_v012 from shot_v012. Only a name that says more than
    its version is left out: a.hip or v1.hip would hide a texture that moved from a/ to b/ or from
    v1/ to v2/."""

    def __init__(self, before: str = "", now: str = ""):
        names = stem(before), stem(now)
        ours = names[0] != names[1] and all(_shot_and_version(n) for n in names)
        self._names = tuple(_named(n) for n in names) if ours else (None, None)

    def value(self, a, b) -> bool:
        if _is_file(a) or _is_file(b):
            a, b = ({"file": v} if isinstance(v, str) else v for v in (a, b))   # a shader's default can be a bare text
            return _is_file(a) and _is_file(b) and self.file(a, b)
        if isinstance(a, dict) and isinstance(b, dict):
            return a.keys() == b.keys() and all(self.value(a[k], b[k]) for k in a)
        if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
            if len(a) != len(b):
                return False
            if all(_number(v) for v in (*a, *b)):
                size = max((abs(v) for v in (*a, *b)), default=0)
                return all(_near(x, y, size) for x, y in zip(a, b))
            return all(self.value(x, y) for x, y in zip(a, b))
        if _number(a) and _number(b):
            return _near(a, b, max(abs(a), abs(b)))
        return a == b

    def file(self, a, b) -> bool:
        from .mark import absolute, fingerprint
        if self._text(a["file"], 0) == self._text(b["file"], 1):
            return True
        places = [f.get("at") or absolute(f["file"]) and fingerprint(f["file"]) for f in (a, b)]
        return bool(places[0]) and places[0] == places[1]

    def _text(self, text, side):
        name = self._names[side]
        return (name.sub("<scene>", text) if name else text).replace("\\", "/")


def stem(scene: str) -> str:
    return re.sub(r"\.hip(nc|lc)?$", "", re.split(r"[\\/]", scene)[-1], flags=re.IGNORECASE)


def _named(name):
    return re.compile(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(name), re.IGNORECASE)


def _shot_and_version(name) -> bool:
    rest, found = re.subn(VERSIONED, "", name, flags=re.IGNORECASE)
    return bool(found) and bool(rest.strip("._ -"))


def _is_file(value) -> bool:
    return isinstance(value, dict) and "file" in value


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _near(a, b, size) -> bool:
    if a == b or a != a and b != b:
        return True
    if isinstance(a, int) and isinstance(b, int):
        return False
    return abs(a - b) <= max(TINY, CLOSE * size) if size < float("inf") else False


def apart(far) -> float:
    """How far two positions may differ and still be one, ``far`` out from the origin. The same
    scene saved and opened again gives the same numbers, and one written in floats instead of
    doubles is off by 6e-8 of the distance at most (measured: 300 matrices each, from 1 to 1e8 out).
    Twice that, so a light a million units out that moves by 0.9 is told."""
    return max(TINY, FLOAT_NOISE * far)


def place(a, b) -> bool:
    """Two matrices that put a thing in the same spot."""
    size = max(abs(v) for v in (*a[:12], *b[:12]))
    far = max(abs(v) for v in (*a[12:], *b[12:]))
    return (all(abs(x - y) <= max(1e-9, CLOSE * size) for x, y in zip(a[:12], b[:12]))
            and all(abs(x - y) <= apart(far) for x, y in zip(a[12:], b[12:])))


def words(name: str) -> str:
    """"inputs:colorTemperature" is "color temperature" to an artist."""
    text = _FIRST.sub("", name)
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    text = re.sub(r"[:_\s]+", " ", text).strip().lower()
    return _NAMES.get(text, text) or name


def shown(value):
    """A kept value as a line has it: a file by its path, a list as a tuple."""
    if isinstance(value, dict):
        if "file" in value:
            return value["file"]
        if "wires" in value:
            return ", ".join(value["wires"])
        return "%d values (%s)" % (value.get("count", 0), value.get("print", "")[:6])
    if isinstance(value, (list, tuple)):
        return tuple(shown(v) for v in value)
    if isinstance(value, float):
        return float("%.6g" % value)        # 0.349999994 was typed as 0.35
    return value
