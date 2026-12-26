"""Where the value of a setting comes from: typed here, animated, or taken from settings elsewhere.

References are followed setting by setting, up through the assets they lead out of, to the ones that
hold a typed value. Nothing is worked out that isn't already: an expression could cook something.
"""
from __future__ import annotations

from typing import Any, List, Tuple

from . import code_refs, walk
from .facts import CREATED, PARTLY, PASSED, PROVEN, REBUILT, REFERENCE, WIRE, Answer, Step

_MOST = 24                              # settings followed for one question


class _Follow:
    def __init__(self, meter: walk.Meter):
        self.meter, self.whole, self.steps, self.seen = meter, True, [], set()

    def step(self, parm: Any, via: str) -> None:
        """What holds this setting's value goes in first, then the setting itself."""
        path, node = parm.path(), parm.node()
        if path in self.seen:
            return
        if len(self.seen) >= _MOST:
            self.whole = False
            self.meter.skip(path, f"only the first {_MOST} settings are followed")
            return
        self.seen.add(path)
        self.meter.look(node)
        did, proof, value, sources = self._read(parm)
        for source in sources:
            self.step(source, REFERENCE)
        self.steps.append(Step(node.path(), walk.type_name(node), walk.label(node), did, proof, value=value, via=via,
                               setting=path, locked=walk.locked(node), placed=walk.placed(node)))

    def _read(self, parm: Any) -> Tuple[str, str, str, List[Any]]:
        """(what it does, how that is known, its value, the settings it reads)"""
        held, path = walk.holder(parm), parm.path()
        if held.through:                    # one step at a time, so the way down is on show
            text = code_refs.written(parm)
            near = [p for t in text for r in code_refs.read(t.text, t.language).refs
                    for p in walk.parms_at(parm.node(), r.path)]
            return PASSED, "It is a reference" + (f" to {near[0].path()}." if near else "."), "", near[:1]
        if not held.driven:
            return CREATED, "The value is typed here.", str(walk.ask(parm, "evalAsString", "") or ""), []
        if held.driven != "an expression":
            if held.driven == "a CHOP":
                self.whole = False
                self.meter.skip(path, "which channel of the CHOP drives it wasn't followed")
            return CREATED, f"It is driven by {held.driven} here.", "", []
        sources, sure = [], True
        texts = code_refs.written(parm)
        for text in texts:
            code = code_refs.read(text.text, text.language)
            found = [walk.parms_at(parm.node(), ref.path) for ref in code.refs if not ref.node]
            sure = sure and not code.worked_out and all(found) and not any(r.node for r in code.refs)
            sources += [p for group in found for p in group if p.path() != path]
        if not sure:
            self.whole = False
            self.meter.skip(path, "its expression also reads something that couldn't be followed")
        said = " ".join(" ".join(t.text.split()) for t in texts)[:120]
        names = list(dict.fromkeys(p.path() for p in sources))
        return (REBUILT if names else CREATED), f"An expression works it out here: {said}", "", sources


def trace(parms: List[Any], name: str, meter: walk.Meter, hou: Any) -> Answer:
    from .trace import _answer  # noqa: PLC0415 -- trace asks this module

    follow = _Follow(meter)
    try:
        for parm in parms:
            follow.step(parm, WIRE)
    except walk.OverBudget as limit:
        follow.whole = False
        meter.skip(name, f"stopped here: {limit}")
    return _answer(meter, hou, name, parms[0].node().path(), PROVEN if follow.whole else PARTLY, follow.steps)
