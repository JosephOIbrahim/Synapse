"""What does this reach? Everything a node or one setting feeds, as far as Houdini's own links show.

    reach(node_or_parm, budget=None, hou=None, levels=6) -> facts.Answer

For a node: what it is wired into, what brings it in by name (Object Merge, SOP Import, Fetch), what
inside a subnet uses it, and the parameters elsewhere that read it. For a setting: every parameter
that follows it, level by level, down into locked assets too, and code that reads it by name.

Steps are listed nearest first. Nothing cooks and no value is compared, so a step here says "is
linked", never "changes". The list is always "at least these": a path a script puts together while
it runs leaves no link to read.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import walk
from .facts import (IMPORT, INSIDE, MERGE_LINK, NOT_FOUND, PARTLY, PASSED, PROVEN, REFERENCE, WIRE,
                    Answer, Budget, Step)
from .trace import _answer

AT_LEAST = ("At least these. A link that a script or code works out while it runs can't be seen "
            "from here.")
# Where code sits, and how it reads a parameter of another node or its own.
_CODE = {"snippet", "vexsnippet", "python", "code", "pythoncode", "vex_code", "script", "kernelcode"}
_READS = re.compile(r"""\b(?:ch|chs|chf|chi|chv|chp|chu|ch2|ch3|ch4|chramp|chsraw|evalParm|parm|parmTuple)\s*"""
                    r"""\(\s*(["'])([^"'`$]+)\1""")


def reach(thing: Any, *, budget: Optional[Budget] = None, hou: Any = None, levels: int = 6) -> Answer:
    hou = walk._hou(hou)
    search = _Search(walk.Meter(budget), hou, levels)
    parm = callable(getattr(thing, "keyframes", None)) or callable(getattr(thing, "parmTemplate", None))
    try:
        if parm:
            search.from_parm(thing)
        else:
            search.from_node(thing)
    except walk.OverBudget as limit:
        search.meter.skip(thing.path(), f"stopped at the limit: {limit}")
        search.cut = True
    notes = [AT_LEAST] + search.notes
    state = PARTLY if search.cut else PROVEN if search.steps else NOT_FOUND
    if not search.steps:
        notes.insert(0, "Nothing that Houdini links to it was found.")
    return _answer(search.meter, hou, f"what {thing.path()} reaches", thing.path(), state, search.steps,
                   notes=notes)


class _Search:
    def __init__(self, meter: walk.Meter, hou: Any, levels: int):
        self.meter, self.hou, self.levels = meter, hou, levels
        self.steps: List[Step] = []
        self.notes: List[str] = []
        self.cut = False
        self._readers: Dict[str, List[Tuple[Any, str]]] = {}    # setting -> parms and code that read it
        self._scanned: set = set()

    def _add(self, node: Any, via: str, proof: str, setting: str = "", value: str = "") -> None:
        self.steps.append(Step(node.path(), walk.type_name(node), walk.label(node), PASSED, proof, value=value,
                               via=via, setting=setting, locked=walk.locked(node)))

    # -- a setting ----------------------------------------------------------------------------------
    def from_parm(self, parm: Any) -> None:
        node = parm.node()
        home = node.parent()
        self._scan([node] + self._inside(node))
        if home is not None:
            self._scan(walk.children(home, self.hou))
        seen, row = {parm.path()}, [parm]
        for _ in range(self.levels):
            below: List[Any] = []
            for source in row:
                for reader, proof in self._followers(source):
                    if reader.path() in seen:
                        continue
                    seen.add(reader.path())
                    self.meter.look()
                    self._add(reader.node(), REFERENCE, proof, reader.path(), _value(reader))
                    below.append(reader)
            row = below
            if not row:
                break
            for source in row:                  # what follows may itself drive an asset's inside
                if walk.ask(source.node(), "isNetwork", False):
                    self._scan(self._inside(source.node()))
        else:
            if row:
                self.cut = True
                self.meter.skip(row[0].path(), f"links more than {self.levels} deep are not listed")
        if walk.children(node, self.hou):
            if not self.steps:
                self.notes.append(f"Nothing inside {node.path()} was found to read it.")
            return
        self.notes.append("It is a setting of this node itself, so what the node is wired into is listed too.")
        for feed in walk.readers(node):
            self._add(feed.node, WIRE, f"{node.path()} is wired into its input {feed.index + 1}.")

    def _followers(self, parm: Any) -> Iterable[Tuple[Any, str]]:
        for reader in walk.ask(parm, "parmsReferencingThis", ()) or ():
            yield reader, f"It follows {parm.path()}."
        for reader, proof in self._readers.get(parm.path(), ()):
            yield reader, proof

    def _inside(self, node: Any) -> list:
        """Everything below ``node``, locked assets loaded on the way."""
        out, todo = [], [node]
        while todo:
            kids = walk.children(todo.pop(), self.hou)
            for kid in kids:
                self.meter.look(kid)
            out += kids
            todo += kids
        return out

    def _scan(self, nodes: Iterable[Any]) -> None:
        """Note which settings each parameter's expression or code reads. Houdini's own list of
        followers can miss assets it hasn't loaded, and knows nothing of code."""
        for node in nodes:
            if node.path() in self._scanned:
                continue
            self._scanned.add(node.path())
            self.meter.tick()
            for parm in walk.ask(node, "parms", ()) or ():
                texts = [str(walk.ask(k, "expression", "") or "") for k in walk.ask(parm, "keyframes", ()) or ()
                         if walk.ask(k, "isExpressionSet", False)]
                raw = "" if texts else walk.ask(parm, "unexpandedString", "")
                code = parm.name().lower() in _CODE
                if isinstance(raw, str) and raw and (code or "`" in raw):
                    texts = [raw]
                for text in texts:
                    for hit in _READS.finditer(text):
                        target = walk.ask(node, "parm", None, hit.group(2)) or self._tuple(node, hit.group(2))
                        if target is None or target.path() == parm.path():
                            continue
                        proof = f"Its code names {target.path()}." if code else f"Its expression reads {target.path()}."
                        known = self._readers.setdefault(target.path(), [])
                        if all(p.path() != parm.path() for p, _ in known):
                            known.append((parm, proof))

    @staticmethod
    def _tuple(node: Any, path: str) -> Any:
        group = walk.ask(node, "parmTuple", None, path)
        return next(iter(group), None) if group is not None else None

    # -- a node ---------------------------------------------------------------------------------------
    def from_node(self, node: Any) -> None:
        levels = self.levels
        seen, row = {node.path()}, [node]
        for _ in range(levels):
            below = []
            for source in row:
                for target, via, proof, setting in self._next(source):
                    if target.path() in seen:
                        continue
                    seen.add(target.path())
                    self.meter.look(target)
                    self._add(target, via, proof, setting)
                    below.append(target)
            row = below
            if not row:
                return
        more = [t for source in row for t, *_ in self._next(source) if t.path() not in seen]
        if more:
            self.cut = True
            self.meter.skip(more[0].path(), f"what lies more than {levels} steps away is not listed")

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


def _value(parm: Any) -> str:
    """What is typed there, as text. Not worked out: an expression could cook something."""
    for key in walk.ask(parm, "keyframes", ()) or ():
        text = walk.ask(key, "expression")
        if text and walk.ask(key, "isExpressionSet", False):
            return str(text).strip().splitlines()[0][:80]
    return ""
