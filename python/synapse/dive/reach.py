"""What does this reach? Everything a node or one setting feeds, as far as Houdini's own links and the
scene's code show.

    reach(node_or_parm, budget=None, hou=None, levels=6) -> facts.Answer

``node_or_parm`` can be a path too. For a node: what it is wired into, what brings it in by name (Object Merge, SOP Import, Fetch), what
inside a subnet uses it, and the parameters and the code elsewhere that read it. For a setting: every parameter
that follows it, level by level, down into locked assets too, and code anywhere in the scene that reads it by name.
``levels`` counts steps along wires and references. Going into a subnet or out of it is not a step.

Steps are listed nearest first. Nothing cooks and no value is compared, so a step here says "is
linked", never "changes". Code counts only where it really reads the setting: a comment doesn't, and a reading in a
branch that may not run is listed as one and leaves the answer partly shown. Code that was not read, or that puts a path
together while it runs, is named and leaves the answer partly shown too.
"""
from __future__ import annotations

from typing import Any, Iterable, List, Optional, Tuple

from ..server import shader_read
from . import code_refs, walk
from .facts import (IMPORT, INSIDE, MERGE_LINK, NOT_FOUND, PARTLY, PASSED, PROVEN, REFERENCE, WIRE,
                    Answer, Budget, Step)
from .scene_code import SceneCode
from .trace import _answer

AT_LEAST = ("At least these. A link that a script or code works out while it runs can't be seen "
            "from here.")
NO_CODE = ("No wrangle, expression or other code in the scene's networks reads it either. Shelf tools, callbacks, "
           "scripts outside the networks and the insides of assets that come with Houdini are not looked at.")
_MOST_MAYBE = 5                         # places named that may read it, before the rest are counted


def reach(thing: Any, *, budget: Optional[Budget] = None, hou: Any = None, levels: int = 6) -> Answer:
    hou = walk._hou(hou)
    search, asked = _Search(walk.Meter(budget), hou, levels), walk.find(thing, hou)
    said = f"what {asked.name} reaches"
    if asked.node is None:
        return _answer(search.meter, hou, said, asked.name, NOT_FOUND,
                       notes=[f"There is no node or setting at {asked.name}."])
    try:
        if asked.parms:
            search.from_parms(asked.parms)
        else:
            search.from_node(asked.node)
    except walk.OverBudget as limit:
        search.meter.skip(asked.name, f"stopped at the limit: {limit}")
        search.cut = True
    search.left_open(asked)
    notes = [AT_LEAST] + search.notes
    state = PARTLY if search.cut or search.unsure else PROVEN if search.steps else NOT_FOUND
    if not search.steps:
        notes.insert(0, "Nothing that Houdini links to it was found.")
        if state == NOT_FOUND:
            notes.insert(1, NO_CODE)
    return _answer(search.meter, hou, said, asked.name, state, search.steps,
                   notes=notes)


class _Search:
    def __init__(self, meter: walk.Meter, hou: Any, levels: int):
        self.meter, self.hou, self.levels = meter, hou, levels
        self.steps: List[Step] = []
        self.notes: List[str] = []
        self.cut = False
        self.code = SceneCode(hou, meter)
        self.unsure = False                 # a link is listed that may not count right now

    def _add(self, node: Any, via: str, proof: str, source: Any, setting: str = "", value: str = "") -> None:
        self.steps.append(Step(node.path(), walk.type_name(node), walk.label(node), PASSED, proof, value=value,
                               via=via, setting=setting, locked=walk.locked(node), source=source.path()))

    def left_open(self, asked: walk.Asked) -> None:
        """Code that was not read, and code that may read what was asked about but names it only while
        it runs."""
        if self.code.missed:
            self.cut = True
            self.meter.skip("/", self.code.missed)
        names = {asked.node.name()} | {p.name() for p in asked.parms} | \
            {walk.ask(walk.ask(p, "tuple"), "name", "") for p in asked.parms}
        listed = {s.setting for s in self.steps}
        maybe = self.code.may_read(names, listed, not self.steps)
        if asked.parms:
            maybe += [(path, f"it takes {asked.node.path()}, and which of its settings it reads can't be told")
                      for path in self.code.takes(asked.node) if path not in listed]
        for path, why in maybe[:_MOST_MAYBE]:
            self.meter.skip(path, why)
        if len(maybe) > _MOST_MAYBE:
            self.meter.skip("/", f"{len(maybe) - _MOST_MAYBE:,} more settings hold code like that")
        self.unsure = self.unsure or bool(maybe)

    # -- a setting ----------------------------------------------------------------------------------
    def from_parms(self, parms: Tuple[Any, ...]) -> None:
        node = parms[0].node()
        self.code.read_around(node)
        self.code.read_all()
        seen, row = {p.path() for p in parms}, list(parms)
        for _ in range(self.levels):
            below: List[Any] = []
            for source in row:                      # grows by what lies inside, which is no step further
                for reader, proof, sure in self._followers(source):
                    if reader.path() in seen:
                        continue
                    seen.add(reader.path())
                    self.meter.look()
                    self._add(reader.node(), REFERENCE, self._now(reader, proof, sure), source.node(), reader.path(),
                              _value(reader))
                    (row if _holds(source.node(), reader.node()) else below).append(reader)
                    if walk.ask(reader.node(), "isNetwork", False):     # it may drive an asset's inside
                        self.code.read_near(reader.node())
            row = below
            if not row:
                break
        more = next((r for source in row for r, *_ in self._followers(source) if r.path() not in seen), None)
        if more is not None:
            self.cut = True
            self.meter.skip(more.path(), f"links more than {self.levels} deep are not listed")
        if walk.children(node, self.hou):
            if not self.steps:
                self.notes.append(f"Nothing inside {node.path()} was found to read it.")
            return
        self.notes.append("It is a setting of this node itself, so what the node is wired into is listed too.")
        for feed in walk.readers(node):
            self.meter.look(feed.node)
            self._add(feed.node, WIRE, f"{node.path()} is wired into its input {feed.index + 1}.", node)

    def _followers(self, parm: Any) -> Iterable[Tuple[Any, str, bool]]:
        for reader in walk.ask(parm, "parmsReferencingThis", ()) or ():
            if not _only_in_a_comment(reader, parm):
                yield reader, f"It follows {parm.path()}.", True
        yield from self.code.of_setting(parm)

    def _now(self, reader: Any, proof: str, sure: bool) -> str:
        """The proof, and why the link may not count as the scene stands."""
        node, idle = reader.node(), ""
        if walk.ask(node, "isHardLocked", False):
            idle = f"{node.path()} is locked, so it isn't used now"
        elif walk.bypassed(node):
            idle = f"{node.path()} is bypassed, so it isn't used now"
        elif walk.ask(reader, "isDisabled", False):
            idle = f"{reader.path()} is greyed out, so it may not be used now"
        elif not sure:
            idle = proof.replace("Its", f"{reader.path()}: its", 1).rstrip(".")
        if not idle:
            return proof
        self.unsure = True
        self.meter.skip(reader.path(), idle)
        return proof if not sure and "its" in idle else f"{proof} But {idle}."

    # -- a node ---------------------------------------------------------------------------------------
    def from_node(self, node: Any) -> None:
        levels = self.levels
        self.code.read_around(node)
        self.code.read_all()
        seen, row = {node.path()}, [node]
        for _ in range(levels):                     # a row grows by borders crossed, which are no step further
            below = []
            for source in row:
                for target, via, proof, setting in self._next(source):
                    if target.path() in seen:
                        continue
                    seen.add(target.path())
                    self.meter.look(target)
                    self._add(target, via, proof, source, setting)
                    (row if _holds(target, source) or _holds(source, target) else below).append(target)
            row = below
            if not row:
                return
        more = [t for source in row for t, *_ in self._next(source) if t.path() not in seen]
        if more:
            self.cut = True
            self.meter.skip(more[0].path(), f"what lies more than {levels} steps away is not listed")

    def _shaders(self, source: Any, home: Any):
        """Shader subnets hand values in and out through connector nodes, not through their wires."""
        if walk.category(source) != "Vop" or home is None:
            return
        kids = [k for k in walk.children(source, self.hou) if walk.type_name(k) in ("subnetconnector", "subinput")]
        for kid in kids:
            if walk.type_name(kid) == "subinput" or shader_read._connector_kind(kid) in ("input", "inputoutput"):
                yield kid, INSIDE, f"What goes into {source.path()} comes in here.", ""
        gives = walk.type_name(source) == "suboutput" or walk.type_name(source) == "subnetconnector" and \
            shader_read._connector_kind(source) in ("output", "inputoutput")
        if walk.category(home) == "Vop" and gives:
            yield home, INSIDE, f"{source.path()} hands its result out.", ""
        elif walk.category(home) == "Lop" and not walk.readers(source):
            yield home, INSIDE, f"It puts {source.path()} on the stage with its materials.", ""

    def _next(self, source: Any):
        """(node, how, proof, parameter) for each thing one step on."""
        for feed in walk.readers(source):
            inside = source.path().rsplit("/", 1)[0] != feed.node.path().rsplit("/", 1)[0]
            yield feed.node, INSIDE if inside else WIRE, \
                f"{source.path()} is wired into its input {feed.index + 1}.", ""
        home = walk.ask(source, "parent")
        if home is not None and walk.category(home) in ("Sop", "Lop", "Object"):
            made = walk.result(home, 0, self.hou) if walk.category(home) != "Object" or \
                walk.category(source) == "Sop" else None
            if made is not None and any(walk.same(n, source) for n in (made.node,) + made.others):
                yield home, INSIDE, f"{source.path()} makes its result.", ""
        yield from self._shaders(source, home)
        parms = list(walk.ask(source, "parmsReferencingThis", ()) or ())
        for parm in parms:
            other = parm.node()
            if walk.same(other, source):
                continue
            via = next((link.via for link in walk.imports(other)[0] if link.parm == parm.name()
                        and walk.same(link.node, source)), REFERENCE)
            word = {MERGE_LINK: "merges it in", IMPORT: "imports it"}.get(via, "names it")
            yield other, via, f"Its {parm.name()} {word}: {source.path()}.", parm.path()
        for other in walk.ask(source, "dependents", (), False) or walk.ask(source, "dependents", ()) or ():
            if not walk.same(other, source) and not any(walk.same(p.node(), other) for p in parms) \
                    and not other.path().startswith(source.path() + "/"):
                yield other, REFERENCE, f"Houdini lists it as depending on {source.path()}.", ""
        for reader, proof, sure in self.code.of_node(source):
            if not walk.same(reader.node(), source):
                yield reader.node(), REFERENCE, self._now(reader, proof, sure), reader.path()


def _holds(outer: Any, node: Any) -> bool:
    """Whether ``node`` lies in ``outer``: then only a border is between them, and no step."""
    return node.path().startswith(outer.path() + "/")


def _value(parm: Any) -> str:
    """What is typed there, as text. Not worked out: an expression could cook something."""
    for key in walk.ask(parm, "keyframes", ()) or ():
        text = walk.ask(key, "expression")
        if text and walk.ask(key, "isExpressionSet", False):
            return str(text).strip().splitlines()[0][:80]
    return ""


def _only_in_a_comment(reader: Any, parm: Any) -> bool:
    """Houdini lists ``reader`` as a follower, but its text names the setting in a comment alone."""
    texts = [(t.text, code_refs.read(t.text, t.language)) for t in code_refs.written(reader)]
    return any(parm.name() in raw for raw, _ in texts) and not any(parm.name() in code.plain for _, code in texts)
