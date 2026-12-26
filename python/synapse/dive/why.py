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
from .scene_code import SceneCode
from .why_checks import ORDER, Lead, Reasons, found, lead, not_checked, ruled_out
from .why_graph import Reader, greyed_out
from .why_ways import BLOCKED, OPEN, UNSURE, Verdict, judge

_log = logging.getLogger(__name__)
_WAYS = 12                      # ways followed to see whether a change is replaced on each
_SEEN = "#seen"                 # the picture itself, below the output node
_ENDS = 4                       # ends of a branch tried as the displayed node
_PASSES = ("null", "output", "merge")
MAY_BE = "One thing may be the reason, but it isn't proven: "      # the panel leads with what follows
_READ = ("bypass", "frozen", "switch", "merge_off", "unused_input", "disk")   # read along the ways


def why(source: Any, *, output: Any = None, budget: Optional[Budget] = None, hou: Any = None) -> Why:
    """What keeps a change on ``source`` (a node, a parameter, or the path of either) from showing
    at ``output`` (the same; left out, the node that is displayed)."""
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
        self.starts: List[str] = []     # where the change goes into the ways

    # -- the question -------------------------------------------------------------------------------

    def answer(self, source: Any, output: Any) -> Why:
        asked = walk.find(source, self.hou)
        self.name, self.node, self.parms = asked.name, asked.node, list(asked.parms)
        if self.node is None:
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
        starts = self.starts = self._start(reader)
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
            node = walk.find(output, self.hou).node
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
                reasons.add(lead(c.name, f"{c.says} That stops every way that could be read, but there "
                                 f"may be another one: {self._sentence(where, reason)}", c.path, c.proof, c.fix))
        for hop in v.aside:
            c = hop.check
            free = " > ".join(self._shown(v.way)) or self.output
            sure = "It isn't what stops the change: there is another way" if v.open_way else \
                "It may not be what stops the change: there may be another way"
            made = ruled_out(c.name, f"{c.says} {sure}, {free}.", c.path, c.proof) if v.open_way else \
                lead(c.name, f"{c.says} {sure}, {free}.", c.path, c.proof, c.fix)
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
        for start in self.starts:           # what stops it before it gets anywhere at all
            for hop in reader.ways.out.get(start, ()):
                if hop.state == BLOCKED and hop.check is not None:
                    reasons.add(hop.check)
        proof = f"Every wire, reference and import above {self.output} was followed: {len(reader.nodes)} nodes."
        above = reader.ways.up_from(_SEEN, (OPEN, UNSURE, BLOCKED))
        if path in above or self.output.startswith(path + "/"):     # the node is there, the setting isn't read
            reasons.add(self._unread_setting(proof))
            reasons.add(ruled_out("flag", f"{path} is on the way to {self.output}, so the display flag isn't what "
                                  "separates the two.", path))
            return
        flag, reads = self._flag(reader, seen, above)
        after = self._ends(self.node)
        says = f"{self.name} doesn't feed {self.output}."
        if after and after[0] != path:
            says += f" It ends at {after[0]}."
        fix = f"Connect it to the branch of {self.output}."
        if not reads:
            says += f" Nothing that makes the result of {path} reads the setting either."
            fix = f"Look inside {path} for the node that should read it."
        reasons.add(found("upstream", says, path, proof, fix))
        reasons.add(flag)

    def _unread_setting(self, proof: str) -> Check:
        """The changed node is before the output, but nothing on the way takes the setting along."""
        path = self.node.path()
        if not walk.children(self.node, self.hou):
            return found("upstream", f"Nothing on the way to {self.output} reads {self.name}.", path, proof)
        code = SceneCode(self.hou, self.meter)
        code.read_near(self.node)
        inside = {}
        for parm in self.parms:
            for reader in [*(ask(parm, "parmsReferencingThis", ()) or ()), *(p for p, _, _ in code.of_setting(parm))]:
                if reader.node().path().startswith(path + "/"):
                    inside[reader.node().path()] = reader
        says = f"Nothing inside {path} that makes the result reads {self.name}."
        if not inside:
            return found("upstream", says, path, proof, f"Look inside {path} for the node that should read it.")
        first = min(inside)
        return found("upstream", f"{says} {first} reads it, but isn't on the way to the result.", path, proof,
                     f"Connect {first} to the branch that makes the result of {path}.")

    def _flag(self, reader: Reader, seen: why_output.Seen, above: Any) -> Tuple[Check, bool]:
        """(what the display flag has to do with it, whether anything reads the change at all). The flag
        is named only where it decides, and "to see it" is said only when moving it would show it."""
        apart = self._other_branch(seen, above)
        branch = apart[0] if apart else self.node
        # the end of the branch when nothing on the way there could replace the change, else the node itself
        ends = [end for end in self._ends(branch)[:_ENDS] if self._only_passes(branch, end)] or [branch.path()]
        tried = [(end, self._shown_at(end)) for end in ends]
        reads = any(v.known or v.hidden for _end, v in tried)
        if apart is None or not reads:
            return ruled_out("flag", "The display flag isn't what separates the two." if reads else
                             "Moving the display flag alone would not show the change."), reads
        shown = apart[1]
        says = f"The display flag is on {shown.path()}. {branch.path()} isn't before it."
        end, v = min(tried, key=lambda t: 0 if t[1].open_way else 1 if t[1].unsure_way or t[1].hidden else 2)
        fix = f"Put the display flag on {end} to see it."
        if not v.open_way:
            fix = f"Put the display flag on {end} to look there."
            stop = next((h.check for h in v.stops if h.check is not None), None)
            if stop is not None:
                fix = f"Put the display flag on {end}. That alone isn't enough: {stop.says}"
        return found("flag", says, shown.path(), "Read from the flags and wires of the network.", fix), reads

    def _other_branch(self, seen: why_output.Seen, above: Any) -> Optional[Tuple[Any, Any]]:
        """(the node of the change, the node with the display flag) in the network where the two part.
        None when no display flag decides."""
        child, home = self.node, ask(self.node, "parent")
        while home is not None:
            if walk.same(home, ask(seen.node, "parent")):
                return (child, seen.node) if seen.by_flag and not walk.same(child, seen.node) else None
            if home.path() in above:
                made = walk.result(home, 0, self.hou)
                if made.node is None or made.others or walk.type_name(made.node) == "output" or \
                        walk.same(made.node, child):
                    return None
                return child, made.node
            child, home = home, ask(home, "parent")
        return None

    def _only_passes(self, node: Any, end: str) -> bool:
        """Whether all that ``node`` is wired into, down to ``end``, hands on what comes in."""
        todo, seen = [node], set()
        while todo:
            here = todo.pop()
            for feed in walk.readers(here):
                if feed.node.path() in seen:
                    continue
                seen.add(feed.node.path())
                if walk.type_name(feed.node) not in _PASSES:
                    return False
                todo.append(feed.node)
        return end == node.path() or end in seen

    def _shown_at(self, end: str) -> Verdict:
        """What the ways would say with the display flag on ``end``."""
        kept, self.reasons = self.reasons, Reasons()
        try:
            reader = self._read(ask(self.hou, "node", None, end))
            return judge(reader.ways, self._start(reader), end)
        finally:
            self.reasons = kept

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
            self._not_measured(self._too_early(v))
            return
        if kind == "Sop":
            self._sops(v, reader)
            return
        if kind == "Lop":
            self._lops(self.node, parm, reader, seen, v, "")
            return
        self._not_measured(f"{self.node.path()} is not geometry or a stage edit.")

    @staticmethod
    def _too_early(v: Verdict) -> str:
        return "The change already stops before that." if v.known else \
            "No way to the output was found, so there was nothing to compare."

    def _stages(self, reader: Reader):
        from . import why_usd  # noqa: PLC0415

        return why_usd.Stages(reader.nodes, reader.ways, self.meter, ask(self.hou, "frame"))

    def _not_measured(self, reason: str) -> None:
        for name in ("pattern", "no_effect", "overwritten", "opinion", "prim", "toggle", "light", "material"):
            self.reasons.default(name, not_checked(name, reason))

    def _sops(self, v: Verdict, reader: Reader) -> None:
        reasons, node = self.reasons, self.node
        if not self._by_result(reader):
            # its settings are read by other nodes: its own geometry says nothing about the change
            for name in ("pattern", "no_effect", "overwritten"):
                reasons.default(name, not_checked(name, f"Other nodes read the settings of {node.path()}, so what it "
                                                  "does to its own geometry doesn't decide."))
        elif reader._goes_inside(node):
            why_data.check_node(node, self.meter, reasons)
        else:
            difference = why_data.check_node(node, self.meter, reasons)
            why_data.check_group(node, self.meter, reasons, difference)
            why_data.check_later(node, self._ways_on(node, reader), difference, self.meter, reasons)
        for name in ("opinion", "prim", "toggle", "light"):
            reasons.default(name, not_checked(name, "Geometry is not followed by value onto the stage."))
        reasons.default("material", not_checked("material", "Materials on geometry were not looked at."))

    def _by_result(self, reader: Reader) -> bool:
        """Whether the change can only get out through the node's own result."""
        path = self.node.path()
        keys = [p.path() for p in self.parms] or [k for k in reader.ways.out if k.startswith(path + "/")]
        return all(h.down in (path, *[p.path() for p in self.parms]) or h.down.startswith(path + "/")
                   for k in keys for h in reader.ways.out.get(k, ()))

    @staticmethod
    def _ways_on(node: Any, reader: Reader) -> Optional[List[Tuple[Any, ...]]]:
        """The nodes after this one, for each way to the output. None when a way goes through a setting,
        or when there are too many to follow."""
        ways, found, todo = reader.ways, [], [(node.path(),)]
        alive = ways.up_from(_SEEN, (OPEN, UNSURE))
        while todo:
            way = todo.pop()
            on = {h.down for h in ways.out.get(way[-1], ()) if h.state != BLOCKED and h.down in alive}
            if _SEEN in on:
                found.append(tuple(reader.nodes[p] for p in way[1:]))
            on.discard(_SEEN)
            if len(found) + len(todo) + len(on) > _WAYS or any(p not in reader.nodes or p in way for p in on):
                return None
            todo += [(*way, p) for p in sorted(on)]
        return found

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
        if walk.category(output) != "Lop":
            self._not_measured(f"{output.path()} is not a stage.")
            return
        if material:
            if v.stopped or not v.known:
                self._not_measured(self._too_early(v))
                return
            why_usd.check_material(self._top_shader(material), output, self._stages(reader), node, reasons)
            self._not_measured("The value of a shader setting is not followed onto the stage.")
            return
        reasons.default("material", not_checked("material", f"What {node.path()} does to materials was not followed.")
                        if "material" in walk.type_name(node) else
                        ruled_out("material", "The change is not on a material."))
        if self._feeds_others(reader) or reader._goes_inside(node):
            self._not_measured("Other nodes read this one's settings, so its own edits don't tell the whole story.")
            return
        why_usd.check_pattern(node, self.meter, reasons)
        if any(c.name == "pattern" and c.state == FOUND for c in reasons.all()):
            self._not_measured("The change already stops before that.")
            return
        why_usd.check_values(node, parm, output, self._stages(reader), reasons)
        # Values on a stage are compared by the check of later edits: the two for geometry follow from it.
        followed = [c for c in reasons.all() if c.name == "opinion"]
        for name in ("no_effect", "overwritten"):
            if followed and all(c.state != NOT_CHECKED for c in followed):
                reasons.default(name, ruled_out(name, "On a stage, the USD values themselves were followed."))
            else:
                reasons.default(name, not_checked(name, "The USD values could not be followed to the output."))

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
        self._greyed()
        for name in ORDER:
            if name in _READ:
                reasons.default(name, ruled_out(name) if v.known else
                                not_checked(name, "No way to the output was found, so there was none to look along."))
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
        leads = [c for c in checks if isinstance(c, Lead)]
        if state != PROVEN and leads:
            self.notes.append(MAY_BE + leads[0].says)
        elif state == UNKNOWN and v.open_way:
            self.notes.append(f"Nothing that was looked at stops {self.name} on its way to {self.output}. "
                              "The list says what was not checked. What the viewport itself hides or isolates "
                              "isn't read.")
        return self._reply(state, checks, way)

    def _greyed(self) -> None:
        """A setting whose grey-out didn't come up on the ways: on a subnet, or on a node that is
        stopped already."""
        if self.reasons.has("disabled"):
            return
        off = next((c for c in (greyed_out(self.node, p) for p in self.parms) if c is not None), None)
        if off is None:
            self.reasons.add(ruled_out("disabled", f"{self.name} isn't greyed out.", self.node.path()))
        else:
            self.reasons.add(lead("disabled", f"{off.says} Whether it is used all the same can't be told.", off.path,
                                  off.proof, off.fix))

    @staticmethod
    def _waiting(checks: Tuple[Check, ...]) -> bool:
        return any(c.state == NOT_CHECKED and "up to date" in c.says for c in checks)

    def _reply(self, state: str, checks: tuple = (), way: tuple = (), notes: tuple = ()) -> Why:
        what = f"Why does {self.name} not show" + (f" at {self.output}?" if self.output else "?")
        return Why(what, self.name, self.output, state, tuple(checks), tuple(way), ask(self.hou, "frame"),
                   tuple(self.meter.budget.unread), tuple(dict.fromkeys((*self.notes, *notes))),
                   round(self.meter.seconds, 3))
