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

What is linked and not used as the scene stands is listed too, and says so: a merge entry that is off, a
bypassed or locked node, the input a switch doesn't show. So does what lies only behind such a link.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, List, Optional, Tuple

from ..server import shader_read
from . import walk
from .facts import (IMPORT, INSIDE, MERGE_LINK, NOT_FOUND, PARTLY, PASSED, PROVEN, REFERENCE, WIRE,
                    Answer, Budget, Step)
from .code_refs import only_in_a_comment
from .scene_code import SceneCode
from .trace import _answer

AT_LEAST = ("At least these. A link that a script or code works out while it runs can't be seen "
            "from here.")
NO_CODE = ("No wrangle, expression or other code in the scene's networks reads it either. Shelf tools, callbacks, "
           "scripts outside the networks and the insides of assets that come with Houdini are not looked at.")
NOT_NOW = "Some of these are linked and not used as the scene stands. Each of them says why."
_MOST_INSIDE = 300                      # nodes inside the one asked about whose own links are looked at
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
    search.in_order()
    search.left_open(asked)
    state = PARTLY if search.cut or search.unsure else PROVEN if search.steps else NOT_FOUND
    notes = [AT_LEAST] * bool(search.steps or state != NOT_FOUND) + search.notes
    if not search.steps:
        notes.insert(0, "Nothing that Houdini links to it was found.")
        if state == NOT_FOUND:
            notes.insert(1, NO_CODE)
    return _answer(search.meter, hou, said, asked.name, state, search.steps,
                   notes=notes)


@dataclass(frozen=True)
class _Hop:
    """One thing a node is linked to. ``off``: why nothing gets through as the scene stands."""
    node: Any
    via: str
    proof: str
    setting: str = ""
    output: Optional[int] = None            # the output of ``node`` this comes out of, None for any
    off: str = ""
    quiet: bool = False                     # off or greyed out by what ``proof`` says, and still followed


class _Search:
    def __init__(self, meter: walk.Meter, hou: Any, levels: int):
        self.meter, self.hou, self.levels = meter, hou, levels
        self.steps: List[Step] = []
        self.depths: List[int] = []         # how many steps away each of them is
        self.notes: List[str] = []
        self.cut = False
        self.code = SceneCode(hou, meter)
        self.unsure = False                 # a link is listed that may not count right now

    def _add(self, node: Any, via: str, proof: str, source: Any, setting: str = "", value: str = "",
             depth: int = 0, off: bool = False) -> None:
        self.depths.append(depth)
        self.steps.append(Step(node.path(), walk.type_name(node), walk.label(node), PASSED, proof, value=value,
                               via=via, setting=setting, locked=walk.locked(node), placed=walk.placed(node), source=source.path(), off=off))

    def in_order(self) -> None:
        """Nearest first, also when what isn't used now was followed after the rest."""
        self.steps = [s for _d, s in sorted(zip(self.depths, self.steps), key=lambda pair: pair[0])]

    def left_open(self, asked: walk.Asked) -> None:
        """Code that was not read, and code that may read what was asked about but names it only while
        it runs."""
        if self.code.missed:
            self.cut = True
            self.meter.skip("/", self.code.missed)
        names = {asked.node.name()} | {p.name() for p in asked.parms} | \
            {walk.ask(walk.ask(p, "tuple"), "name", "") for p in asked.parms}
        listed, maybe = {s.setting for s in self.steps}, []
        try:
            maybe = self.code.may_read(names, listed, not self.steps)
            if asked.parms:
                maybe += [(path, f"it takes {asked.node.path()}, and which of its settings it reads can't be told")
                          for path in self.code.takes(asked.node) if path not in listed]
        except walk.OverBudget as limit:
            self.cut = True
            self.meter.skip("/", f"code that works a path out while it runs was not all looked at: {limit}")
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
        for depth in range(self.levels):
            below: List[Any] = []
            for source in row:                      # grows by what lies inside, which is no step further
                for reader, proof, sure in self._followers(source):
                    if reader.path() in seen:
                        continue
                    seen.add(reader.path())
                    self.meter.look()
                    now, off = self._now(reader, proof, sure)
                    self._add(reader.node(), REFERENCE, now, source.node(), reader.path(), _value(reader), depth, off)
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
        feeds, idle = walk.readers(node), _idle(node)
        if not feeds:
            return
        self.notes.append("It is a setting of this node itself, so what the node is wired into is listed too.")
        for feed in feeds:
            self.meter.look(feed.node)
            off, note = self._not_taken(feed.node, feed.index)
            why = f"{node.path()} {idle}, so its settings aren't used now" if idle else off or note
            self._off(bool(idle or off))
            self._add(feed.node, WIRE, _but(f"{node.path()} is wired into its input {feed.index + 1}.", why), node, off=bool(idle or off))

    def _followers(self, parm: Any) -> Iterable[Tuple[Any, str, bool]]:
        for reader in self.meter.each(walk.ask(parm, "parmsReferencingThis", ()) or (), 20):
            if not only_in_a_comment(reader, parm):
                yield reader, f"It follows {parm.path()}.", True
        yield from self.code.of_setting(parm)

    def _now(self, reader: Any, proof: str, sure: bool) -> Tuple[str, bool]:
        """(the proof, with why the link may not count as the scene stands; whether something there is off)"""
        node, idle = reader.node(), _idle(reader.node())
        off, certain = self._entry_off(reader)
        quiet = True
        if idle:
            idle = f"{node.path()} {idle}, so it isn't used now"
        elif off:
            idle, sure = off, sure or certain
        elif walk.greyed(reader, self.meter.refreshed):
            idle = f"{reader.path()} is greyed out, so it may not be used now"
        elif not sure:
            idle, quiet = proof.replace("Its", f"{reader.path()}: its", 1).rstrip("."), False
        if not idle:
            return proof, False
        self.unsure = True
        self.meter.skip(reader.path(), idle)
        return proof if not sure and "its" in idle else f"{proof} But {idle}.", quiet

    # -- what is linked and not used now ----------------------------------------------------------------

    def _off(self, off: bool) -> None:
        if off and NOT_NOW not in self.notes:
            self.notes.append(NOT_NOW)

    @staticmethod
    def _entry_off(parm: Any) -> Tuple[str, bool]:
        """(that the entry of a parameter as objpath2 is off, whether that surely leaves it out)"""
        toggle = walk.entry_off(parm)
        if toggle is None:
            return "", False
        if walk.type_name(parm.node()) == "object_merge":
            return f"this entry is off ({toggle.path()}), so it isn't used now", True
        return f"{toggle.path()} is off, so it may not be used now", False

    def _not_taken(self, node: Any, index: int) -> Tuple[str, str]:
        """(why ``node`` gives nothing on of what comes in on this input as the scene stands, "") or ("", what
        to know about it). ("", "") when nothing was seen in the way."""
        if walk.category(node) not in ("Sop", "Lop"):
            return "", f"it {_idle(node)} now" if _idle(node) else ""
        if walk.ask(node, "isHardLocked", False):
            return "it is locked and keeps what it held, so this isn't used now", ""
        if walk.bypassed(node):
            if index:
                return "it is bypassed and hands on its first input only, so this isn't used now", ""
            return "", "it is bypassed now, so it hands this on unchanged"
        if walk.type_name(node) == "stash":
            fixed = walk.ask(node.parm("useinputwhenempty"), "eval", 1) == 0
            return ("it gives out its stored copy, so this isn't used now", "") if fixed else \
                ("", "it may give out its stored copy, and not this")
        disk = walk.disk(node)
        if disk.on:
            return "it plays a file from disk, so this isn't used now", ""
        if disk.on is None:
            return "", "it may play a file from disk, and not use this"
        choice = walk.chosen_input(node)
        if choice is not None and choice.index != index:
            if choice.index is None or choice.index not in {f.index for f in walk.inputs(node)}:
                return "", "it chooses between its inputs, and which one it takes now can't be told"
            when = f" on frame {walk.ask(self.hou, 'frame', 0):g}" if walk.holder(node.parm("input")).driven else " now"
            return f"it shows its {walk.nth(choice.index)} input{when}, so this one isn't used", ""
        slots = walk.ask(node, "indirectInputs", ()) or ()
        if walk.is_container(node, self.hou) and index < len(slots) and \
                not walk.ask(slots[index], "outputConnections", ()):
            return "", "nothing inside it is wired to that input, so it may not be used"
        return "", ""

    # -- a node ---------------------------------------------------------------------------------------
    def from_node(self, node: Any) -> None:
        """First all that is used as the scene stands, then what is only linked. So a node that is reached
        both ways is listed for the way that counts."""
        self.code.read_around(node)
        self.code.read_all()
        idle = _idle(node)
        if idle:
            self.notes.append(f"{node.path()} itself {idle} now, so " + (
                "what it does isn't used." if "bypassed" in idle else "a change to it doesn't show."))
        listed, been, late = {node.path()}, set(), []
        self._spread({0: [(node, None, "")]}, listed, been, late)
        rows: dict = {}
        self._into(node, listed, rows, late)
        self._spread(rows, listed, been, late)
        rows = {}
        for depth, source, hop in late:
            if hop.node.path() not in listed:
                self._off(True)
                self._list(depth, source, hop, hop.off, listed)
                rows.setdefault(depth + (not _border(hop.node, source)), []).append(
                    (hop.node, hop.output, hop.node.path()))
        self._spread(rows, listed, been, None)

    def _into(self, top: Any, listed: set, rows: dict, late: list) -> None:
        """What outside ``top`` is linked to a node inside it: an Object Merge of /obj/geo1/OUT needs geo1 too."""
        row, looked = [top], 0
        while row:
            at = row.pop(0)
            if walk.ask(at, "isDelayedDefinition", False):
                self.cut = True
                self.meter.skip(at.path(), "it isn't loaded, so what is linked to the nodes inside it wasn't looked at")
                continue
            for child in walk.ask(at, "children", ()) or ():
                looked += 1
                if looked > _MOST_INSIDE:
                    self.cut = True
                    self.meter.skip(top.path(), f"only the first {_MOST_INSIDE} nodes inside it were looked at for links from outside")
                    return
                self.meter.look(child)
                for hop in self._next(child):
                    path = hop.node.path()
                    if path in listed or _holds(top, hop.node) or _holds(hop.node, top) or hop.via in (INSIDE, WIRE):
                        continue
                    if hop.off:                     # another of its links may count now
                        late.append((0, child, hop))
                        continue
                    self._list(0, child, hop, "", listed)
                    rows.setdefault(1, []).append((hop.node, hop.output, ""))
                row.append(child)

    def _list(self, depth: int, source: Any, hop: _Hop, but: str, listed: set) -> None:
        listed.add(hop.node.path())
        self.meter.look(hop.node)
        self._add(hop.node, hop.via, _but(hop.proof, but), source, hop.setting, depth=depth,
                  off=bool(but) or hop.quiet)

    def _spread(self, rows: dict, listed: set, been: set, late: Optional[list]) -> None:
        """``rows``: steps away -> [(node, its output or None, the unused link it lies behind)]. A row grows
        by the borders crossed, which are no step further. With ``late``, unused links are put there."""
        for depth in range(self.levels + 1):
            for source, output, behind in rows.setdefault(depth, []):
                if (source.path(), None) in been or (source.path(), output) in been:
                    continue
                been.add((source.path(), output))
                for hop in self._next(source, output):
                    new = hop.node.path() not in listed
                    if depth == self.levels:                # one step too far: only told that there is more
                        if new and not self.cut:
                            self.cut = True
                            self.meter.skip(hop.node.path(), f"what lies more than {self.levels} steps away is not listed")
                        continue
                    if late is not None and hop.off:
                        late.append((depth, source, hop))
                        continue
                    if new:
                        self._list(depth, source, hop, hop.off or behind and
                                   f"that is only by way of {behind}, which doesn't use it now", listed)
                    rows.setdefault(depth + (not _border(hop.node, source)), []).append(
                        (hop.node, hop.output, behind))

    def _shaders(self, source: Any, home: Any):
        """Shader subnets hand values in and out through connector nodes, not through their wires."""
        if walk.category(source) != "Vop" or home is None:
            return
        kids = [k for k in walk.children(source, self.hou) if walk.type_name(k) in ("subnetconnector", "subinput")]
        for kid in kids:
            if walk.type_name(kid) == "subinput" or shader_read._connector_kind(kid) in ("input", "inputoutput"):
                yield _Hop(kid, INSIDE, f"What goes into {source.path()} comes in here.")
        gives = walk.type_name(source) == "suboutput" or walk.type_name(source) == "subnetconnector" and \
            shader_read._connector_kind(source) in ("output", "inputoutput")
        if walk.category(home) == "Vop" and gives:
            yield _Hop(home, INSIDE, f"{source.path()} hands its result out.")
        elif walk.category(home) == "Lop" and not walk.readers(source):
            yield _Hop(home, INSIDE, f"It puts {source.path()} on the stage with its materials.")

    def _next(self, source: Any, output: Optional[int] = None) -> Iterable[_Hop]:
        """Each thing one step on."""
        # said by its wire or its setting, with what stops it: not once more without
        given = {source.path(), *(f.node.path() for f in walk.readers(source))}
        for feed in walk.readers(source, output):
            inside = source.path().rsplit("/", 1)[0] != feed.node.path().rsplit("/", 1)[0]
            off, note = self._not_taken(feed.node, feed.index)
            yield _Hop(feed.node, INSIDE if inside else WIRE, _but(
                f"{source.path()} is wired into its input {feed.index + 1}.", note), off=off)
        for home, number in walk.made_result(source, self.hou):
            idle = _idle(home)
            yield _Hop(home, INSIDE, f"{source.path()} makes its result.", "", number,
                       f"{home.path()} {idle}, so what is inside isn't used now" if idle else "")
        yield from self._shaders(source, walk.ask(source, "parent"))
        parms = list(walk.ask(source, "parmsReferencingThis", ()) or ())
        for parm in self.meter.each(parms, 20):
            other = parm.node()
            if walk.same(other, source):
                continue
            given |= {other.path(), parm.path()}
            via = next((link.via for link in walk.imports(other)[0] if link.parm == parm.name()
                        and walk.same(link.node, source)), REFERENCE)
            word = {MERGE_LINK: "merges it in", IMPORT: "imports it"}.get(via, "names it")
            idle, (off, sure) = _idle(other), self._entry_off(parm)
            if idle:
                off, sure = f"{other.path()} {idle}, so it isn't used now", True
            yield _Hop(other, via, _but(f"Its {parm.name()} {word}: {source.path()}.", "" if sure else off),
                       parm.path(), off=off if sure else "", quiet=bool(off))
        # without what depends on the nodes inside it, or all that names one of them would be listed here
        depend = walk.ask(source, "dependents", None, False)
        for other in self.meter.each(depend if depend is not None else walk.ask(source, "dependents", ()) or (), 20):
            if other.path() not in given and not other.path().startswith(source.path() + "/"):
                idle = _idle(other)
                yield _Hop(other, REFERENCE, f"Houdini lists it as depending on {source.path()}.",
                           off=f"{other.path()} {idle}, so it isn't used now" if idle else "")
        for reader, proof, sure in self.code.of_node(source):
            if not walk.same(reader.node(), source) and reader.path() not in given:
                idle = _idle(reader.node())
                now, quiet = (proof, True) if idle else self._now(reader, proof, sure)
                yield _Hop(reader.node(), REFERENCE, now, reader.path(), quiet=quiet,
                           off=f"{reader.node().path()} {idle}, so it isn't used now" if idle else "")


def _idle(node: Any) -> str:
    """Why nothing the node itself does counts as the scene stands, or ""."""
    return "is locked" if walk.ask(node, "isHardLocked", False) else "is bypassed" if walk.bypassed(node) else ""


def _but(proof: str, why: str) -> str:
    return f"{proof} But {why}." if why else proof


def _border(one: Any, other: Any) -> bool:
    return _holds(one, other) or _holds(other, one)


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
