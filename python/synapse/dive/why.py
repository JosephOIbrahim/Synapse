"""I changed it and nothing happened. What stops it?

``why(source)`` takes the node or the setting that was changed, finds what the artist is really
looking at, reads every way between the two, and names what stands on all of them. It reads only:
nothing is edited, nothing cooks, and the fix is always left to the artist.

A reason is FOUND only when it is proven and holds on every way: a bypassed node beside another
open way is ruled out, with that said. What could not be read stays in the answer as NOT_CHECKED.

The parts: ``why_graph`` reads the ways, ``why_ways`` judges them, ``why_output`` finds the output
and what can hide it, ``why_data`` and ``why_usd`` compare results Houdini already has.
"""
from __future__ import annotations

import logging
import re
from typing import Any, List, Optional, Tuple

from . import walk, why_data, why_output
from .facts import (FOUND, NEEDS_COOK, NOT_CHECKED, NOT_FOUND, PARTLY, PROVEN, UNKNOWN, Budget, Check,
                    Why)
from .walk import ask
from .why_checks import ORDER, Reasons, found, not_checked, ruled_out
from .why_graph import Reader
from .why_ways import BLOCKED, OPEN, UNSURE, Verdict, judge

_log = logging.getLogger(__name__)
_SEEN = "#seen"                 # the picture itself, below the output node
_READ = ("bypass", "frozen", "switch", "merge_off", "unused_input", "disk")   # read along the ways


def why(source: Any, *, output: Any = None, budget: Optional[Budget] = None, hou: Any = None) -> Why:
    """What keeps a change on ``source`` (a node, a parameter, or the path of either) from showing
    at ``output`` (a node or path; left out, the node that is displayed)."""
    meter = walk.Meter(budget)
    hou = walk._hou(hou)
    return _Question(hou, meter).answer(source, output)


class _Question:
    def __init__(self, hou: Any, meter: walk.Meter):
        self.hou, self.meter, self.reasons = hou, meter, Reasons()
        self.notes: List[str] = []
        self.node: Any = None           # the node that was changed
        self.parms: List[Any] = []      # the setting, one entry per component; [] for a whole node
        self.name = ""
        self.output = ""

    # -- the question -------------------------------------------------------------------------------

    def _resolve(self, thing: Any) -> bool:
        if not isinstance(thing, str):
            if callable(getattr(thing, "parmTemplate", None)) or callable(getattr(thing, "evalAsString", None)):
                self.node, self.parms, self.name = thing.node(), [thing], thing.path()
            elif callable(getattr(thing, "children", None)):
                self.node, self.name = thing, thing.path()
            else:                       # a parameter tuple
                self.parms = list(thing)
                self.node = thing.node()
                self.name = f"{self.node.path()}/{thing.name()}"
            return True
        text = thing.strip().rstrip("/")
        self.name = text
        self.node = ask(self.hou, "node", None, text) if text else None
        if self.node is not None:
            return True
        parm = ask(self.hou, "parm", None, text)
        self.parms = [parm] if parm is not None else list(ask(self.hou, "parmTuple", None, text) or ())
        if self.parms:
            self.node = self.parms[0].node()
        return bool(self.parms)

    def answer(self, source: Any, output: Any) -> Why:
        if not self._resolve(source):
            return self._reply(NOT_FOUND, notes=(f"There is no node or setting at {self.name}.",))
        self.meter.look(self.node)
        try:
            seen, reader = self._look(output)
        except LookupError as gone:
            return self._reply(NOT_FOUND, notes=(str(gone),))
        if seen.node is None:
            self.notes.append(seen.how + " Name the node you are looking at.")
            return self._reply(UNKNOWN)
        self.output = seen.node.path()
        self.notes += [seen.how, *seen.notes]
        starts = self._start(reader)
        for state, check in why_output.gates(seen, self.parms, self.hou, self.reasons):
            reader.ways.add(self.output, _SEEN, state, check)
        if not reader.ways.into.get(_SEEN):
            reader.ways.add(self.output, _SEEN)
        self._stack_gates(reader)
        verdict = judge(reader.ways, starts, _SEEN)
        self._from_ways(verdict, reader, seen)
        try:
            self._measure(verdict, reader, seen)
        except walk.OverBudget as limit:
            self.meter.skip(self.node.path(), f"measuring stopped: {limit}")
        self._assets(reader)
        return self._conclude(verdict, reader)

    # -- the output -----------------------------------------------------------------------------------

    def _look(self, output: Any) -> Tuple[why_output.Seen, Optional[Reader]]:
        """The output and the ways above it. A displayed stage that takes in the changed object
        comes before the object's own view."""
        if output is not None:
            node = ask(self.hou, "node", None, output) if isinstance(output, str) else output
            if node is None:
                raise LookupError(f"There is no node at {output}.")
            seen = why_output.named(node)
            return seen, self._read(seen.node)
        home = why_output.object_of(self.node)
        in_stage = why_output.lop_network(self.node) is not None
        shown = None if in_stage else why_output.stage_display(self.hou)
        if shown is not None:
            reader = self._read(shown)
            root = (home if home is not None else self.node).path()
            if any(p == root or p.startswith(root + "/") for p in reader.nodes):
                return why_output.Seen(shown, f"The output is {shown.path()}: the stage it displays takes in "
                                              f"{root}."), reader
            if reader.ways.cut_short:
                self.notes.append(f"Whether the stage takes in {root} could not be read to the end.")
        seen = why_output.in_network(self.node)
        return seen, None if seen.node is None else self._read(seen.node)

    def _read(self, output: Any) -> Reader:
        reader = Reader(self.hou, self.meter, self.node.path())
        reader.read(output)
        return reader

    def _stack_gates(self, reader: Reader) -> None:
        """What hides the output does so one after the other: any one blocked is enough."""
        hops = reader.ways.into.get(_SEEN, [])
        blocked = [h for h in hops if h.state == BLOCKED]
        if not blocked:
            return
        reader.ways.into[_SEEN] = blocked
        reader.ways.out[self.output] = [h for h in reader.ways.out[self.output]
                                        if h.down != _SEEN or h.state == BLOCKED]

    # -- where the change goes in -----------------------------------------------------------------------

    def _start(self, reader: Reader) -> List[str]:
        path, ways = self.node.path(), reader.ways
        gate = reader._gate(*reader._own(self.node))
        inside = reader._goes_inside(self.node)
        above = [p for p in reader.space.get(path, ())]
        if self.parms:
            starts = []
            for parm in self.parms:
                typed = parm.path() + "#typed"
                starts.append(typed)
                ways.add(typed, parm.path(), *self._typed(parm))
                if not inside or walk.category(self.node) == "Object":
                    ways.add(parm.path(), path, *reader.setting_gate(self.node, parm, gate))
                    for importer in above:
                        ways.add(parm.path(), importer, UNSURE)
            return starts
        own = path + "#own"
        ways.add(own, path, *gate)
        for importer in above:
            ways.add(own, importer, UNSURE)
        starts = [own]
        for key in list(ways.out):
            if not key.startswith(path + "/"):
                continue
            leaf = key[len(path) + 1:]
            if inside or ("/" not in leaf and self.node.parm(leaf) is not None):
                starts.append(key)
        return starts

    def _typed(self, parm: Any) -> Tuple[str, Optional[Check]]:
        """Whether a value typed into the setting is the one Houdini uses."""
        path = parm.path()
        stops: List[Tuple[str, Check]] = []
        locked = ask(parm, "isLocked", None)
        if locked is None:
            stops.append((UNSURE, not_checked("locked", f"The lock of {path} could not be read.", path)))
        elif locked:
            stops.append((BLOCKED, found("locked", f"{path} is locked, so typing in it changes nothing.", path,
                                         "Houdini reports the setting as locked.", f"Unlock {path} first.")))
        else:
            self.reasons.add(ruled_out("locked", f"{path} isn't locked.", path))
        driven = self._driven(parm)
        if driven is None:
            held = str(ask(parm, "evalAsString", "") or "")
            self.reasons.add(ruled_out("driven", f"{path} holds a typed value" + (f", {held[:60]}." if held else "."),
                                       path, "It has no keyframes, expression or CHOP."))
        elif driven.state == FOUND:
            stops.append((BLOCKED, driven))
        elif driven.state == NOT_CHECKED:
            stops.append((UNSURE, driven))
        else:
            self.reasons.add(driven)
        take, state = why_output.take_gate(self._output_node(), parm, self.hou)
        if state == OPEN:
            self.reasons.add(take)
        else:
            stops.append((state, take))
        blocked = [s for s in stops if s[0] == BLOCKED]
        for _state, check in (blocked[1:] if blocked else stops[1:]):
            self.reasons.add(check)
        return blocked[0] if blocked else stops[0] if stops else (OPEN, None)

    def _output_node(self) -> Any:
        return ask(self.hou, "node", None, self.output)

    def _driven(self, parm: Any) -> Optional[Check]:
        path = parm.path()
        if ask(parm, "keyframes") is None:
            return not_checked("driven", f"Whether anything drives {path} could not be read.", path)
        held = walk.holder(parm)
        if not held.driven and not held.through:
            return None
        value = str(ask(parm, "evalAsString", "") or "")
        now = f" It gives {value[:60]} now." if value else ""
        if held.through:
            return found("driven", f"{path} follows {held.parm.path()}, so a value typed on it isn't used.{now}",
                         held.parm.path(), f"{path} holds a reference that leads to {held.parm.path()}.",
                         f"Change {held.parm.path()} instead, or delete the reference on {path}.")
        if held.driven == "a CHOP":
            return found("driven", f"{path} is driven by a CHOP, so a value typed on it isn't used.{now}", path,
                         "Houdini reports an override on the setting.", "Change the CHOP, or stop its export.")
        keys = ask(parm, "keyframes", ()) or ()
        if held.driven == "keyframes":
            return self._keyed(parm, keys, now)
        text = next((str(ask(k, "expression", "")) for k in keys if ask(k, "isExpressionSet", False)), "")
        if keys and re.fullmatch(r"\s*[-+]?[\d.]+(?:e[-+]?\d+)?\s*", text):
            return ruled_out("driven", f"{path} holds an expression that is only the number {text.strip()}, so "
                             "it is as good as typed.", path, "The expression was read.")
        if not keys:            # a text setting with a piece in backquotes: the rest of it is typed
            return ruled_out("driven", f"{path} is typed text with an expression inside it.{now}", path,
                             "The text was read.")
        return found("driven", f"{path} is driven by an expression, so a value typed on it isn't used.{now}", path,
                     f"The expression is {text[:120]}", f"Change the expression, or delete it from {path}.")

    def _keyed(self, parm: Any, keys: Any, now: str) -> Check:
        path, frame = parm.path(), ask(self.hou, "frame")
        frames = [ask(k, "frame") for k in keys]
        if frame is None or None in frames:
            return not_checked("driven", f"The keyframes of {path} could not be read.", path)
        if any(abs(f - frame) < 1e-3 for f in frames):
            return ruled_out("driven", f"{path} is animated and has a key on this frame, so its value here is that "
                             f"key.{now}", path, "The keyframes were read.")
        return found("driven", f"{path} is animated and has no key on frame {frame:g}. A value typed without "
                     f"setting a key is dropped.{now}", path, f"It has {len(frames)} keys, none on this frame.",
                     f"Set a key on frame {frame:g}, or go to one of its keys.")

    # -- what the ways say ------------------------------------------------------------------------------

    def _from_ways(self, v: Verdict, reader: Reader, seen: why_output.Seen) -> None:
        reasons = self.reasons
        if v.stops and not v.hidden:
            for hop in v.stops:
                reasons.add(hop.check)
        elif v.stops:
            where, reason = v.hidden[0]
            for hop in v.stops:
                c = hop.check
                reasons.add(Check(c.name, NOT_CHECKED, f"{c.says} That stops every way that could be read, but there "
                                  f"may be another one: {self._sentence(where, reason)}", c.path, c.proof, c.fix))
        for hop in v.aside:
            c = hop.check
            free = " > ".join(self._shown(v.way)) or self.output
            sure = "It isn't what stops the change: there is another way" if v.open_way else \
                "It may not be what stops the change: there may be another way"
            made = ruled_out(c.name, f"{c.says} {sure}, {free}.", c.path, c.proof) if v.open_way else \
                Check(c.name, NOT_CHECKED, f"{c.says} {sure}, {free}.", c.path, c.proof, c.fix)
            reasons.add(made)
        for hops in reader.ways.into.values():
            for hop in hops:
                if hop.state == UNSURE and hop.check is not None and (hop.up in v.way or hop.down in v.way):
                    reasons.add(hop.check)
        self._connection(v, reader, seen)
        for name in _READ + ("disabled",):
            if reader.ways.cut_short:
                reasons.default(name, not_checked(name, f"Reading stopped early: {reader.ways.cut_short}."))
        for name in ("locked", "driven", "disabled", "take"):
            if not self.parms:
                reasons.default(name, not_checked(name, "Name the setting you changed to have it checked.",
                                                  self.node.path()))

    def _connection(self, v: Verdict, reader: Reader, seen: why_output.Seen) -> None:
        path, reasons = self.node.path(), self.reasons
        if v.known:
            reasons.add(ruled_out("upstream", f"{self.name} is on a way to {self.output}.", path,
                                  "Followed wire by wire and name by name."))
            reasons.add(ruled_out("flag"))
            return
        if v.hidden:
            why_not = self._sentence(*v.hidden[0])
            reasons.add(not_checked("upstream", f"No way from {self.name} to {self.output} was found, but {why_not}",
                                    path))
            reasons.add(not_checked("flag", f"No way to the displayed node was found, but {why_not}", self.output))
            return
        after = self._ends(self.node)
        if self.parms and path in reader.nodes and reader._goes_inside(self.node):
            says = f"Nothing inside {path} that makes the result reads {self.name}."
            fix = f"Look inside {path} for the node that should read it."
        else:
            says = f"{self.name} doesn't feed {self.output}."
            if after and after[0] != path:
                says += f" It ends at {after[0]}."
            fix = f"Connect it to the branch of {self.output}."
        reasons.add(found("upstream", says, path, f"Every wire, reference and import above {self.output} was "
                          f"followed: {len(reader.nodes)} nodes.", fix))
        same_network = walk.same(ask(seen.node, "parent"), ask(self.node, "parent"))
        if not seen.by_flag or not same_network or walk.same(seen.node, self.node):
            reasons.add(ruled_out("flag", "The display flag isn't what separates the two."))
            return
        ahead = after[0] if after else path
        reasons.add(found("flag", f"The display flag is on {self.output}. {path} isn't before it.", self.output,
                          "Read from the flags and wires of the network.",
                          f"Put the display flag on {ahead} to see it."))

    def _ends(self, node: Any) -> List[str]:
        """The last nodes of the branch the change is on."""
        ends, todo, seen = [], [node], set()
        while todo and len(seen) < 500:
            here = todo.pop()
            if here.path() in seen:
                continue
            seen.add(here.path())
            down = [f.node for f in walk.readers(here) if f.node is not None]
            if not down:
                ends.append(here.path())
            todo += down
        return sorted(ends)

    @staticmethod
    def _sentence(place: str, reason: str) -> str:
        return f"{place} could hide one, because {reason}."

    # -- what the results say ----------------------------------------------------------------------------

    def _measure(self, v: Verdict, reader: Reader, seen: why_output.Seen) -> None:
        kind, reasons = walk.category(self.node), self.reasons
        parm = self.parms[0] if self.parms else None
        if walk.category(seen.node) == "Sop":
            for name in ("opinion", "prim", "toggle", "light"):
                reasons.default(name, ruled_out(name, "The output is geometry, not a stage."))
        material = self._material_name(reader)
        if material:
            library, name = material
            self._lops(library, None, reader, seen, v, name)
            return
        if not v.known or v.stopped:
            self._not_measured("The change already stops before that.")
            return
        if kind == "Sop":
            self._sops(v, reader)
            return
        if kind == "Lop":
            self._lops(self.node, parm, reader, seen, v, "")
            return
        self._not_measured(f"{self.node.path()} is not geometry or a stage edit.")

    def _not_measured(self, reason: str) -> None:
        for name in ("pattern", "no_effect", "overwritten", "opinion", "prim", "toggle", "light", "material"):
            self.reasons.default(name, not_checked(name, reason))

    def _sops(self, v: Verdict, reader: Reader) -> None:
        reasons, node = self.reasons, self.node
        if not self._by_result(reader):
            # its settings are read by other nodes: its own geometry says nothing about the change
            for name in ("pattern", "no_effect", "overwritten"):
                reasons.default(name, ruled_out(name, f"Other nodes read the settings of {node.path()}, so what it does "
                                                "to its own geometry doesn't decide."))
        elif reader._goes_inside(node):
            why_data.check_node(node, self.meter, reasons)
        else:
            difference = why_data.check_node(node, self.meter, reasons)
            why_data.check_group(node, self.meter, reasons, difference)
            after = [reader.nodes[p] for p in v.way if p in reader.nodes and p != node.path()]
            why_data.check_later(node, tuple(after), difference, self._one_way(node, reader), self.meter, reasons)
        for name in ("opinion", "prim", "toggle", "light"):
            reasons.default(name, not_checked(name, "Geometry is not followed by value onto the stage."))
        reasons.default("material", not_checked("material", "Materials on geometry were not looked at."))

    def _by_result(self, reader: Reader) -> bool:
        """Whether the change can only get out through the node's own result."""
        path = self.node.path()
        keys = [p.path() for p in self.parms] or [k for k in reader.ways.out if k.startswith(path + "/")]
        return all(h.down in (path, *[p.path() for p in self.parms]) or h.down.startswith(path + "/")
                   for k in keys for h in reader.ways.out.get(k, ()))

    def _one_way(self, node: Any, reader: Reader) -> bool:
        """Whether every node from here to the output is fed by the change over one hop only."""
        ways = reader.ways
        touched = ways.down_from([node.path()], (OPEN, UNSURE)) & ways.up_from(_SEEN, (OPEN, UNSURE))
        return all(sum(h.down in touched and h.state != BLOCKED for h in ways.out.get(p, ())) == 1
                   for p in touched if p != _SEEN)

    def _material_name(self, reader: Reader) -> Optional[Tuple[Any, str]]:
        """(the Material Library, the material's name) when the change is on a shader in one."""
        if walk.category(self.node) != "Vop":
            return None
        node = self.node
        while node is not None:
            above = ask(node, "parent")
            if above is not None and walk.category(above) == "Lop":
                return above, node.name()
            node = above
        return None

    def _lops(self, node, parm, reader, seen, v, material: str) -> None:
        from . import why_usd  # noqa: PLC0415 -- needs pxr, which comes with Houdini

        reasons = self.reasons
        output = seen.node
        for name in ("no_effect", "overwritten"):
            reasons.default(name, ruled_out(name, "On a stage, the USD values themselves were followed."))
        if walk.category(output) != "Lop":
            self._not_measured(f"{output.path()} is not a stage.")
            return
        if material:
            if v.stopped or not v.known:
                self._not_measured("The change already stops before that.")
                return
            why_usd.check_material(self._top_shader(material), output, ask(self.hou, "frame"), self.meter,
                                   reasons)
            self._not_measured("The value of a shader setting is not followed onto the stage.")
            return
        reasons.default("material", ruled_out("material", "The change is not on a material."))
        if self._feeds_others(reader) or reader._goes_inside(node):
            self._not_measured("Other nodes read this one's settings, so its own edits don't tell the whole story.")
            return
        frame = ask(self.hou, "frame")
        stages = why_usd.Stages(reader.nodes, reader.ways, self.meter, frame)
        why_usd.check_pattern(node, self.meter, reasons)
        if any(c.name == "pattern" and c.state == FOUND for c in reasons.all()):
            self._not_measured("The change already stops before that.")
            return
        why_usd.check_values(node, parm, output, stages, reasons)

    def _top_shader(self, name: str) -> str:
        """The material's name: the node directly inside the library, following wires to the last one."""
        node = self.node
        while node is not None and walk.category(ask(node, "parent")) == "Vop":
            node = ask(node, "parent")
        ends = self._ends(node) if node is not None else []
        return ends[0].rsplit("/", 1)[-1] if len(ends) == 1 else name

    def _feeds_others(self, reader: Reader) -> bool:
        return not self._by_result(reader)

    # -- the answer -----------------------------------------------------------------------------------------

    def _assets(self, reader: Reader) -> None:
        breaks = [p for p, n in reader.nodes.items() if walk.type_name(n) == "layerbreak"]
        if breaks and why_output.is_rop(self._output_node()):
            self.notes.append(f"{breaks[0]} is a Layer Break. A USD file written after it leaves out what was edited "
                              "before it. A render still sees it.")
        for path, node in reader.nodes.items():
            if ask(ask(node, "type"), "definition") is not None and \
                    ask(node, "matchesCurrentDefinition") is False:
                self.notes.append(f"{path} is an unlocked asset that no longer matches its definition.")

    @staticmethod
    def _shown(way: Tuple[str, ...]) -> Tuple[str, ...]:
        return tuple(dict.fromkeys(p.split("#")[0] for p in way if p != _SEEN))

    def _conclude(self, v: Verdict, reader: Reader) -> Why:
        reasons = self.reasons
        for name in ORDER:
            if name in _READ or name == "disabled":
                reasons.default(name, ruled_out(name))
            else:
                reasons.default(name, not_checked(name, "Nothing looked at it for this kind of change."))
        checks = reasons.all()
        if any(c.state == FOUND for c in checks):
            state = PROVEN
            unseen = sorted(set(reader.ways.blind) & reader.ways.up_from(_SEEN, (OPEN, UNSURE)))
            if not v.stopped and v.known and unseen:    # measured on the ways that could be read
                state = PARTLY
                self.notes.append(self._sentence(unseen[0], reader.ways.blind[unseen[0]]).replace(
                    "hide one", "still use the change another way"))
        elif self._waiting(checks):
            state = NEEDS_COOK
        elif v.stops or (not v.known and v.hidden):
            state = PARTLY
        else:
            state = UNKNOWN
        way = self._shown(v.way) or (self.node.path(),)
        ends = [i for i, place in enumerate(way) for c in checks if c.state == FOUND and place in reader.nodes
                and (c.path == place or c.path.rpartition("/")[0] == place)]
        if ends:
            way = way[:min(ends) + 1]
        if state == UNKNOWN and v.open_way:
            self.notes.append(f"Nothing that was looked at stops {self.name} on its way to {self.output}. "
                              "The list says what was not checked. What the viewport itself hides or isolates "
                              "isn't read.")
        return self._reply(state, checks, way)

    @staticmethod
    def _waiting(checks: Tuple[Check, ...]) -> bool:
        return any(c.state == NOT_CHECKED and "up to date" in c.says for c in checks)

    def _reply(self, state: str, checks: tuple = (), way: tuple = (), notes: tuple = ()) -> Why:
        what = f"Why does {self.name} not show" + (f" at {self.output}?" if self.output else "?")
        return Why(what, self.name, self.output, state, tuple(checks), tuple(way), ask(self.hou, "frame"),
                   tuple(self.meter.budget.unread), tuple(dict.fromkeys((*self.notes, *notes))),
                   round(self.meter.seconds, 3))
