"""What changed inside a material: the shaders are followed from its outputs, by their wires.

Two shaders are held against each other when they feed the same input, so a node's name alone is no
change. A wire is a change when what feeds the input is another kind of shader, or has another name
and other settings; then what lies behind it isn't told as well.
"""
from __future__ import annotations

from typing import Dict, List, Tuple

from .report import VALUE, WIRED
from .same import shown, words

NOT_SET = "not set"         # and the default isn't known here


def shader_default(shader: str, name: str) -> Tuple[bool, object]:
    """(is it known, the default) of a shader's input, from USD's own list of shaders."""
    from pxr import Sdr

    from .mark import plain
    node = Sdr.Registry().GetShaderNodeByIdentifier(shader) if shader else None
    if not node:
        return False, None
    ask = getattr(node, "GetShaderInput", None) or node.GetInput
    port = ask(name)
    value = None
    if port:
        as_written = getattr(port, "GetDefaultValueAsSdfType", None)
        value = plain(as_written() if as_written else port.GetDefaultValue())
    return value is not None, value


class Materials:
    def __init__(self, before, now, same, defaults=None):
        self.before, self.now, self.same = before, now, same
        self._default = defaults or shader_default
        self._known: Dict[tuple, tuple] = {}
        self._done: Dict[tuple, dict] = {}

    def lines(self, path, before, after) -> List[tuple]:
        """``before`` and ``after``: {"surface": {context: [shader, output]}, ...}."""
        found: Dict[tuple, tuple] = {}
        for kind in sorted({**before, **after}):
            a, b = _rendered(before.get(kind, {})), _rendered(after.get(kind, {}))
            if len(a) < 2 and len(b) < 2:               # one renderer: its name says nothing new
                a, b = ({"": wire for wire in side.values()} for side in (a, b))
            for context in sorted({**a, **b}):
                self._wire(found, path, (context + " " + kind).strip(), a.get(context), b.get(context))
        return list(found.values())

    def forget(self):
        self._done.clear()

    def default(self, shader, name):
        if (shader, name) not in self._known:
            self._known[shader, name] = self._default(shader, name)
        return self._known[shader, name]

    # -- walking -----------------------------------------------------------------------

    def _wire(self, found, path, setting, one, two):
        """The wire at one input. ``one`` and ``two`` are [shader, output] or None."""
        if one and two:
            a, b = self.before.get(one[0]), self.now.get(two[0])
            if a and b and a["id"] == b["id"] and one[1] == two[1]:
                behind = self._pair(one[0], two[0])
                if one[0] == two[0]:
                    found.update(behind)
                    return
                if not behind:
                    return
            elif not a and not b and one == two:
                return
        _put(found, WIRED, path, setting, *self._named(one, two))

    def _named(self, one, two):
        """Both ends by path, with what tells them apart when the path is the same."""
        names = [w and w[0] for w in (one, two)]
        if one and two and one[0] == two[0]:
            kinds = [side.get(w[0], {}).get("id", "") for side, w in ((self.before, one), (self.now, two))]
            tell = kinds if kinds[0] != kinds[1] else [w[1] for w in (one, two)]
            names = ["%s (%s)" % pair for pair in zip(names, tell)]
        return names

    def _pair(self, one, two) -> dict:
        """The lines of two shaders and all that feeds them."""
        if (one, two) in self._done:
            return self._done[one, two]
        found = self._done[one, two] = {}               # a loop of wires ends here
        a, b, shader = self.before[one]["in"], self.now[two]["in"], self.now[two]["id"]
        for name in {**a, **b}:
            self._input(found, two, name, shader, a.get(name), b.get(name))
        return found

    def _input(self, found, path, name, shader, one, two):
        wires = [(side or {}).get("wires") for side in (one, two)]
        if all(wires) and len(wires[0]) == len(wires[1]):
            for number, (a, b) in enumerate(zip(*wires)):
                self._wire(found, path, words(name) + (" %d" % (number + 1) if len(wires[0]) > 1 else ""), a, b)
            return
        known, default = (True, None) if one and two else self.default(shader, name)
        if any(wires):
            ends = [", ".join(w[0] for w in wire) if wire else shown(side["value"]) if side else shown(default) if known else NOT_SET
                    for wire, side in zip(wires, (one, two))]
            _put(found, WIRED, path, words(name), *ends)
            return
        values = [side["value"] if side else default for side in (one, two)]
        if not all((one, two)) and not known or not self.same.value(*values):
            where, setting = path, name
            on = [side.get("on") for side in (one, two) if side]
            if on[0] and all(o == on[0] for o in on):
                where, setting = on[0]                  # one knob on the material, not one line for each shader
            _put(found, VALUE, where, words(setting),
                 *(shown(v) if side or known else NOT_SET for v, side in zip(values, (one, two))))
        if one and two and one.get("space", "") != two.get("space", ""):
            _put(found, VALUE, path, words(name) + " color space", one.get("space") or "auto", two.get("space") or "auto")


def _put(found, kind, path, setting, before, after):
    found.setdefault((kind, path, setting), (kind, path, setting, before, after))


def _rendered(contexts) -> dict:
    """The plain surface is only for renderers that find none of their own: Houdini writes one for the
    viewport beside every MaterialX or Karma material, so it would tell each change twice."""
    if len(contexts) > 1 and ("mtlx" in contexts or "kma" in contexts):
        return {c: w for c, w in contexts.items() if c}
    return contexts
