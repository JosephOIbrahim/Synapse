"""Where a SOP attribute or group comes from: who made it, and who changed it on the way.

The trace starts at the node asked about and goes up. At each node the values on its output are
compared with the values on what feeds it, and only that decides what the node did. Names of node
types are used for two things alone: to know which parameters say where data comes from (an Object
Merge's path, a rename's two names), and always checked against the values; and to know the places
that are one step by nature (loops, compiled blocks, simulations).

Where two nodes could both be the answer, it stops and says so. A wrong name is worse than none.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, List, Optional, Tuple

import numpy as np

from . import trace_values as tv
from . import walk, why_data
from .facts import (CANNOT_TELL, CHANGED, CREATED, IMPORT, INSIDE, MERGE_LINK, OPAQUE, PASSED,
                    REBUILT, WIRE, Step)
from .trace_values import WORD, Out, Reader, Want

# Two inputs, and what the second one holds can end up on the first. They never make a value up,
# so an attribute that only one input has came from that input.
_CARRIERS = {"attribtransfer", "attribcopy", "copytopoints", "copy", "attribinterpolate"}
# Nodes that write an attribute where they are told to and leave one of that name on other elements alone.
_MAKES_ITS_OWN = {"attribcreate", "attribrandomize", "attribnoise", "color", "measure", "normal"}
# Nodes whose result is read from disk, with the parameter that holds the path.
_FILES = {"alembic": "fileName", "usdimport": "filepath1", "filemerge": "file",
          "bgeo": "file", "lidarimport": "filename", "tableimport": "file"}
_BRANCHES = 12
_TWINS = 8                              # attributes that go away at one node, compared in full
# What they give at this frame may be what came in at another one.
_OTHER_TIME = {"timeshift", "retime", "timeblend", "timewarp", "trail", "cache", "cacheif"}
# Nodes that hand every element on as the one it was, whatever they do to its values. For any other
# node, as many elements out as in proves nothing: a Scatter can make as many points as came in.
_SAME_ELEMENTS = {
    "attribadjustcolor", "attribadjustfloat", "attribadjustinteger", "attribadjustvector", "attribblur",
    "attribcast", "attribcombine", "attribcopy", "attribcreate", "attribdelete", "attribexpression",
    "attribfrommap", "attribfromvolume", "attribinterpolate", "attribmirror", "attribnoise", "attribpaint",
    "attribpromote", "attribrandomize", "attribremap", "attribstringedit", "attribswap", "attribtransfer",
    "attribute", "attribvop", "attribwrangle", "bend", "bonedeform", "color", "connectivity", "deltamush",
    "enumerate", "groupcreate", "lattice", "magnet", "matchaxis", "matchsize", "material", "measure", "mountain",
    "name", "normal", "null", "output", "peak", "pointdeform", "pointjitter", "pointvelocity", "rest", "ripple",
    "smooth", "softpeak", "softxform", "twist", "uvproject", "uvtransform", "uvunwrap", "visualize", "xform"}
_REMAKES = re.compile(r"\b(?:add|remove)(?:point|prim|vertex)\b")
# Names that turn with an object, when Houdini doesn't say what kind of vector an attribute is.
_TURNS = {"P", "N", "v", "up", "orient", "rest"}
_TURNING_KINDS = {"position", "point", "vector", "normal", "quaternion", "matrix", "transform"}


@dataclass
class Trail:
    """What was found from one node upwards, the origin first."""
    steps: List[Step] = field(default_factory=list)
    passed: int = 0
    whole: bool = True                  # the origin was reached and shown
    notes: List[str] = field(default_factory=list)


@dataclass
class Move:
    """What one node did, and where the trace goes from it. ``to`` empty: the trail ends here."""
    did: str = PASSED
    proof: str = ""
    before: str = ""
    to: Tuple[Tuple[Any, int, Want], ...] = ()
    via: str = WIRE                     # how this node reaches what is above it
    setting: str = ""
    whole: bool = True                  # False when the trail ends without the origin
    show: bool = False                  # show the step even though the data only passed
    region: bool = False                # it happens somewhere in here, and the inside wasn't read
    fed: Tuple[Tuple[Any, int, Want], ...] = ()     # what goes into a region: it may be used or replaced there

    def __post_init__(self) -> None:
        """A region is never the whole story, and what lies above it is never told as the maker."""
        if self.region:
            self.whole, self.fed, self.to = False, self.fed or self.to, ()


def _input(feed: walk.Feed) -> str:
    return f"input {feed.index + 1}"


class SopTrace:
    def __init__(self, reader: Reader, meter: walk.Meter, hou: Any):
        self.reader, self.meter, self.hou = reader, meter, hou
        self.notes: List[str] = []
        self.through: dict = {}         # subnets and assets the way goes into, by path

    # -- the way up ----------------------------------------------------------------------------
    def follow(self, node: Any, output: int, want: Want) -> Trail:
        near_first: List[Step] = []
        trail = Trail()
        via, seen = WIRE, set()
        while True:
            key = (node.path(), output, want)
            if key in seen:             # a wire can't loop, a reference can
                self.meter.skip(node.path(), "the links lead back to it")
                trail.whole = False
                break
            seen.add(key)
            try:
                here = self.reader.out(node, output, want)
                move = self.step(node, output, want, here)
            except walk.OverBudget as limit:
                self.meter.skip(node.path(), f"stopped here: {limit}")
                near_first.append(self._step(node, want, None, Move(
                    CANNOT_TELL, f"The question reached its limit here: {limit}."), via))
                trail.whole = False
                break
            if move.did == PASSED and not move.show:
                trail.passed += 1
            else:
                near_first.append(self._step(node, want, here, move, via))
                via = WIRE
            if move.via != WIRE:
                via = move.via
            trail.whole = trail.whole and move.whole
            if move.fed:
                self._what_goes_in(node, move.fed)
            if not move.to:
                break
            if len(move.to) > 1:
                above = self._branches(move.to, via, trail)
                trail.steps = above + near_first[::-1]
                return trail
            (node, output, want), = move.to
        trail.steps = near_first[::-1]
        return trail

    def _what_goes_in(self, node, fed) -> None:
        """A remark on a region: who made what goes in. Whether the inside uses it isn't known."""
        kept, self.notes = self.notes, []
        try:
            above = self.follow(*fed[0]).steps
        finally:
            self.notes = kept
        makers = [s.path for s in above if s.did in (CREATED, CHANGED)]
        start, _output, want = fed[0]
        self.notes.append(f"What goes into {node.path()} has {want.name} too, " +
                          (f"last set at {makers[-1]}" if makers else f"from {start.path()}") +
                          ". Whether the inside uses that or replaces it wasn't read.")

    def _untouched(self, inside: Any, want: Want) -> bool:
        """Whether nothing in there can have set the attribute: no node names it or could without naming it."""
        return bool(inside) and all(walk.type_name(n) in ("block_begin", "block_end", "compile_begin", "compile_end", "subinput")
                                    or why_data.leaves_unwritten(n, want.name, self.meter)
                                    or why_data.leaves_alone(n, want.name, self.meter) for n in inside)

    def _named_in(self, inside: Any, want: Want) -> str:
        """" Look at ...": the nodes in there whose settings or code name the attribute."""
        hits, todo, seen = [], list(inside), 0
        while todo and seen < 300 and not self.meter.late:
            node = todo.pop(0)
            seen += 1
            if any(not why_data._silent_on(p, want.name, walk.type_name(node), self.meter)
                   for p in walk.ask(node, "parms", ()) or ()) or walk.type_name(node) == "color" and want.name == "Cd":
                hits.append(node.path())
            todo += walk.children(node, self.hou)
        more = f" and {len(hits) - 3} more" if len(hits) > 3 else ""
        return f" Look at {', '.join(hits[:3])}{more} in there: the settings name {want.name}." if hits else ""

    def _branches(self, ways, via: str, trail: Trail) -> List[Step]:
        above: List[Step] = []
        known = set()
        for i, (node, output, want) in enumerate(ways):
            if i == _BRANCHES:
                trail.whole = False
                for rest in ways[i:]:
                    self.meter.skip(rest[0].path(), f"only the first {_BRANCHES} branches are followed")
                break
            branch = self.follow(node, output, want)
            trail.passed += branch.passed
            trail.whole = trail.whole and branch.whole
            steps = branch.steps
            if via != WIRE and steps:
                last = steps[-1]
                steps = steps[:-1] + [_with(last, via=via if last.via == WIRE else last.via)]
            for step in steps:          # branches that split from one node share its steps
                if step.path not in known:
                    known.add(step.path)
                    above.append(step)
        return above

    def _step(self, node, want: Want, here: Optional[Out], move: Move, via: str) -> Step:
        return Step(path=node.path(), type=walk.type_name(node), label=walk.label(node),
                    did=move.did, proof=_cap(move.proof),
                    value=tv.show(here.values, want) if here is not None else "",
                    before=move.before, via=via, setting=move.setting, locked=walk.locked(node), placed=walk.placed(node))

    # -- one node ------------------------------------------------------------------------------
    def step(self, node, output: int, want: Want, here: Out) -> Move:
        if not here.read:
            self.meter.skip(node.path(), here.why)
            return Move(CANNOT_TELL, f"It couldn't be read: {here.why}.", whole=False)
        feeds = [f for f in walk.inputs(node) if f.node is not None]
        if walk.ask(node, "isHardLocked", False):
            return self._frozen(node, want, here, feeds)
        if walk.bypassed(node):         # the first input goes straight through, whatever it is
            return self._plain(node, want, here, feeds[:1] if feeds and feeds[0].index == 0 else [])
        name, disk = walk.type_name(node), walk.disk(node)
        if disk.on:                     # before anything that looks inside or above: neither counts
            return self._from_disk(node, want, disk, feeds)
        kind = walk.block_kind(node)
        if kind:
            block = walk.span(node, meter=self.meter)
            return self._opaque(node, want, here, block.feeds if block else tuple(feeds), kind,
                                whole=block is not None and block.whole, inside=[] if block is None else [
                                    n for n in (walk.ask(self.hou, "node", None, p) for p in block.inside) if n is not None
                                    and not walk.same(n, node)])
        kind = walk.simulation(node)
        if kind:
            return self._opaque(node, want, here, tuple(feeds), kind, whole=False)
        if walk.is_container(node, self.hou):
            if self._held_at_a_frame(node, feeds):
                return self._other_time(node, want, here, feeds)
            return self._container(node, output, want, here, feeds)
        if name == "stash":
            return self._stash(node, want, here, feeds)
        if name in _OTHER_TIME or self._held_at_a_frame(node, feeds):
            return self._other_time(node, want, here, feeds)
        if disk.on is None and feeds:
            return self._stop(node, f"{disk.why}. Where {want.name} was set above it wasn't followed", CANNOT_TELL)
        if name == "object_merge":
            return self._object_merge(node, want, here)
        if name == "lopimport":
            return self._from_solaris(node, want)
        if name == "merge" and len(feeds) > 1:
            return self._merge(node, want, here, [(f.node, f.output) for f in feeds],
                               [_input(f) for f in feeds], WIRE)
        if name in ("switch", "switchif") and feeds:
            return self._switch(node, want, here, feeds)
        if name == "block_begin":
            return self._loop_start(node, want, here, feeds)
        return self._plain(node, want, here, feeds)

    # -- places that are one step ----------------------------------------------------------------
    def _frozen(self, node, want, here, feeds) -> Move:
        """A stored copy ends the trail even when what comes in is the same: change what comes in and
        this won't follow."""
        self._live_branch(node, want, here, feeds)
        return Move(OPAQUE, "The node holds a stored copy. What comes in now doesn't reach this point.")

    def _live_branch(self, node, want, here, feeds) -> None:
        """A remark, never a step: the values could have been stored from the branch still wired in."""
        for feed in feeds[:1]:
            above = self.reader.out(feed.node, feed.output, want)
            if above.read and above.carries and tv.same(here.values, above.values):
                self.notes.append(f"What is wired into {node.path()} has the same {want.name} now, so it may have been "
                                  f"stored from there. A change at {feed.node.path()} won't show until it is stored again.")

    def _stash(self, node, want, here, feeds) -> Move:
        if feeds and _on(node, "useinputwhenempty", False):
            return self._stop(node, "it gives its stored copy, or what comes in while it holds none. Which of the two "
                                    "this is can't be told", CANNOT_TELL)
        return self._frozen(node, want, here, feeds)

    def _from_disk(self, node, want, disk: walk.Disk, feeds) -> Move:
        """The file is where the data comes from. What is wired in isn't looked at, so it isn't asked."""
        self.notes += disk.notes(node, feeds[0].node if feeds else None)
        return Move(CREATED, disk.says, setting=disk.held or disk.parm)

    def _passes(self, feeds, want, here) -> Optional[Move]:
        """The way on when the first input holds the very same elements and values."""
        for feed in feeds[:1]:
            above = self.reader.out(feed.node, feed.output, want)
            if above.read and above.carries and above.totals == here.totals and tv.same(here.values, above.values):
                return Move(to=((feed.node, feed.output, want),))
        return None

    @staticmethod
    def _held_at_a_frame(node, feeds) -> bool:
        """"Freeze" on an Erode or a Vellum Drape: it keeps one frame's result of a branch that moves on."""
        return _on(node, "dofreeze", False) and any(walk.time_dependent(f.node) is not False for f in feeds)

    def _other_time(self, node, want, here, feeds) -> Move:
        """A Time Shift and its kin. Only this frame is read, so a difference proves no change."""
        return self._passes(feeds, want, here) or self._stop(
            node, f"it can give what came in on another frame, and only this frame is read. Where {want.name} was set above it "
                  "wasn't followed", OPAQUE)

    def _opaque(self, node, want, here, feeds, kind: str, whole: bool, inside: Any = ()) -> Move:
        """A loop, compiled block, simulation or solver: compared from outside, never entered."""
        above, unread = self._above(feeds, want)
        carry = [(f, o) for f, o in above if o.carries]
        same_ = [(f, o) for f, o in carry if tv.same(here.values, o.values)]
        if len(same_) == 1 or (same_ and self._one_source(same_)):
            feed = same_[0][0]
            if whole and self._untouched(inside, want):
                return Move(to=((feed.node, feed.output, want),))
            return Move(PASSED, f"{want} comes out of {kind if kind.startswith('a ') else f'this {kind}'} with the values that "
                                "go in. Whether something inside sets them again wasn't read.",
                        to=((feed.node, feed.output, want),), whole=False, show=True)
        if same_:
            return self._stop(node, f"More than one way in has {want} "
                                    "with these values.", OPAQUE)
        place, look = kind if kind.startswith("a ") else f"this {kind}", self._named_in(inside, want)
        if not carry:
            other = [f for f, o in above if o.has]
            if unread or other or not whole or any(o.packed for _, o in above):
                why = ("part of what goes in couldn't be read" if unread else
                       "what goes in has it on other elements" if other else
                       "where it got it isn't followed")
                self.meter.skip(node.path(), f"the inside of {place} is taken as one step")
                return Move(OPAQUE, f"{want} comes out of {place} here; {why}.{look}", region=True)
            return Move(OPAQUE, f"{want} is made inside {place}: nothing that goes in has it. "
                                f"The {_short(kind)} is taken as one step.{look}", region=True)
        proof = f"{want} goes into {place} and comes out different. The inside is taken as one step.{look}"
        if len(carry) == 1 and not unread:
            feed, out = carry[0]
            return Move(OPAQUE, proof, before=tv.show(out.values, want),
                        fed=((feed.node, feed.output, want),), region=True)
        self.meter.skip(node.path(), f"{want} goes in on more than one way" if not unread
                        else "part of what goes in couldn't be read")
        return Move(OPAQUE, proof, region=True)

    def _loop_start(self, node, want, here, feeds) -> Move:
        """Only met when the question starts inside a loop."""
        move = self._plain(node, want, here, feeds)
        method = str(walk.ask(node.parm("method"), "evalAsString", ""))
        if method in ("feedback", "0") and move.did != PASSED:
            return Move(OPAQUE, "What starts this pass of the loop is not what came into the loop: "
                                "earlier passes worked on it.", before=move.before, whole=False)
        if method in ("piece", "1") and move.did in (CHANGED, CANNOT_TELL) and feeds:
            return Move(REBUILT, "The loop hands out one piece at a time here.", before=move.before,
                        to=((feeds[0].node, feeds[0].output, want),)
                        if self.reader.out(feeds[0].node, feeds[0].output, want).carries else (),
                        whole=False)
        return move

    def _from_solaris(self, node, want) -> Move:
        links, _missing = walk.imports(node)
        where = links[0].node.path() if links else "a stage that isn't named"
        prims = _token(node, "primpattern").strip()
        self.meter.skip(where, f"where {want.name} comes from in Solaris wasn't followed. Ask at that node, about "
                               f"{prims or 'the prim'}")
        return Move(OPAQUE, f"The geometry comes in from the USD stage at {where}"
                            + (f" ({prims})" if prims else "") + ".", via=IMPORT, whole=False)

    # -- subnets and assets ----------------------------------------------------------------------
    def _container(self, node, output, want, here, feeds) -> Move:
        inner = walk.result(node, output, self.hou)
        if inner.node is None:
            return self._closed(node, want, here, feeds, inner.why)
        for candidate in (inner.node,) + inner.others:
            inside = self.reader.out(candidate, inner.output, want)
            if inside.read and inside.carries and inside.totals == here.totals \
                    and tv.same(here.values, inside.values):
                self.through[node.path()] = node
                return Move(to=((candidate, inner.output, want),), via=INSIDE)
        why = inside.why if not inside.read else "its inner result is not what comes out of it"
        return self._closed(node, want, here, feeds, why)

    def _closed(self, node, want, here, feeds, why) -> Move:
        """An asset whose inside can't be followed: what it did as a whole is still shown."""
        self.meter.skip(node.path(), f"its inside couldn't be followed: {why}")
        move = self._plain(node, want, here, feeds)
        inside = walk.children(node, self.hou)
        if move.did == PASSED:
            return Move(PASSED, f"{want} comes out with the values that go in. Whether something inside sets them again "
                                "wasn't read.", to=move.to, via=move.via, whole=False, show=True) if move.to and \
                not self._untouched(inside, want) else move
        return Move(OPAQUE, f"It happens inside this node, and the inside couldn't be followed: {why}."
                            f"{self._named_in(inside, want)}", before=move.before, fed=move.to, region=True)

    # -- several sources joined --------------------------------------------------------------------
    def _object_merge(self, node, want, here) -> Move:
        links, missing = walk.imports(node)
        sources, names, apart = [], [], False
        for link in links:
            target, out = link.node, 0
            if walk.category(target) == "Object":
                inner = walk.result(target, 0, self.hou)
                if inner.node is None:
                    missing.append(target.path())
                    continue
                (target, sure), out = self._shown_or_rendered(inner, want, here), inner.output
                apart = apart or not sure
            sources.append((target, out))
            names.append(target.path())
        for path in missing:
            self.meter.skip(node.path(), f"the object it names, {path}, wasn't found")
        if not sources:
            return Move(CANNOT_TELL, "What this Object Merge brings in couldn't be found.", whole=False)
        move = self._merge(node, want, here, sources, names, MERGE_LINK, moved=True)
        return Move(**{**move.__dict__, "whole": move.whole and not missing and not apart})

    def _shown_or_rendered(self, inner: walk.Result, want, here) -> Any:
        """(the object's node whose values came over when its two flags are on different nodes, whether that
        is sure). By the values asked for, then by how much came over and where it stands. Houdini 22.0.508
        without a window took the display node, which decides nothing here: with a tie both are named."""
        if not inner.others:
            return inner.node, True
        given = [(node, self.reader.out(node, inner.output, want)) for node in (inner.node,) + inner.others]
        fits = [(n, o) for n, o in given if o.read and o.carries and tv.same(here.values, o.values)]
        for part in (lambda o: o.totals, lambda o: self._places(o)):
            if len(fits) > 1:
                fits = [(n, o) for n, o in fits if part(o) == part(here)] or fits
        if len(fits) == 1:
            return fits[0][0], True
        for other in inner.others:
            self.meter.skip(other.path(), f"it has the render flag and {inner.node.path()} the display flag, and which "
                                          "of the two came over can't be told")
        return inner.node, False

    @staticmethod
    def _places(out) -> Any:
        return walk.ask(out.geo, "pointFloatAttribValuesAsString", None, "P")

    @staticmethod
    def _turned_along(node, want, here) -> bool:
        """Whether an Object Merge may give this attribute other values than it brought in."""
        if want.group or _token(node, "xformtype") == "none":
            return False
        kind = walk.ask(here.has.get(want.cls), "qualifier")
        return want.name in _TURNS or str(kind or "").lower() in _TURNING_KINDS

    def _merge(self, node, want, here, sources, names, via, moved=False) -> Move:
        """Inputs laid end to end: each one's slice of the result is held against the input."""
        outs = [self.reader.out(n, o, want) for n, o in sources]
        unread = [(name, o) for name, o in zip(names, outs) if not o.read]
        for name, out in unread:
            self.meter.skip(out.node.path(), out.why)
        carry = [i for i, o in enumerate(outs) if o.read and o.carries]
        if not carry:
            known = [o for o in outs if o.read]
            if not unread and moved and not any(o.has or o.packed for o in known):
                return Move(CREATED, f"{want} comes out, and nothing it brings in has it.")
            return self._stop(node, f"{want} comes out, and is on no {'source' if moved else 'input'}"
                                    " in the same form.", CANNOT_TELL)
        ways = tuple((sources[i][0], sources[i][1], want) for i in carry)
        if want.cls == "detail":
            hits = [i for i in carry if tv.same(here.values, outs[i].values)]
            if unread or not hits:
                return self._stop(node, f"which input's {want} came through can't be told", CANNOT_TELL)
            return self._joined(node, want, [(sources[i][0], sources[i][1], want) for i in hits],
                                [names[i] for i in hits], len(outs), via)
        counts = [o.elements(want.cls) if o.read else None for o in outs]
        lined_up = None not in counts and sum(counts) == len(here.values)
        if not lined_up:
            if len(sources) == 1 and not unread:
                return self._compare(node, want, here, outs[0], ways[0], via,
                                     "It packs what it brings in." if here.packed and not outs[0].packed else "")
            self.meter.skip(node.path(), "its inputs don't add up to its output, so slices "
                                         "couldn't be compared")
            return Move(CANNOT_TELL if len(ways) > 1 else REBUILT,
                        "What it joins doesn't add up to its output, so what came from where "
                        "couldn't be compared.", to=ways if len(ways) == 1 else (), via=via, whole=False)
        start, moved_on = 0, []
        for i, count in enumerate(counts):
            piece = here.values.rows[start:start + count]
            start += count
            if i in carry and not tv.same(tv.Values(piece), outs[i].values):
                moved_on.append(i)
        if moved_on:
            if moved and self._turned_along(node, want, here):
                return Move(CHANGED, "The values were compared and differ: an Object Merge moves what it "
                                     "brings in into this object's space.",
                            before=tv.show(outs[carry[0]].values, want) if len(carry) == 1 else "",
                            to=ways, via=via)
            return self._stop(node, f"the {want} it gives is not what its inputs hold", CANNOT_TELL)
        if len(carry) == 1 and any(counts[i] for i in range(len(outs)) if i not in carry):
            self.notes.append(f"The {WORD[want.cls]} from the other branches of {node.path()} have no {want.name} "
                              "of their own. They get Houdini's fill-in value.")
        return self._joined(node, want, ways, [names[i] for i in carry], len(outs), via)

    def _joined(self, node, want, ways, names, total, via) -> Move:
        if len(ways) == 1:
            if total > 1:
                self.notes.append(f"{node.path()} joins {total} branches; only {names[0]} has {want}.")
            return Move(to=tuple(ways), via=via)
        some = ", ".join(names[:4]) + (" and more" if len(names) > 4 else "")
        return Move(PASSED, f"{len(ways)} of the {total} branches joined here have {want}: {some}. "
                            "Each one comes through unchanged.",
                    to=tuple(ways), via=via, show=True)

    def _switch(self, node, want, here, feeds) -> Move:
        above, unread = self._above(feeds, want)
        like = [f for f, o in above if o.carries and self._whole_same(here, o, want)]
        choice = walk.chosen_input(node)
        if choice is not None and choice.index is not None:
            pick = next((f for f in like if f.index == choice.index), None)
            if pick is None:
                return self._stop(node, f"its setting picks its {walk.nth(choice.index)} input, and the "
                                        "result is not what that input holds", CANNOT_TELL)
            return Move(to=((pick.node, pick.output, want),))
        if like and not unread and (len(like) == 1 or self._one_source([(f, None) for f in like])):
            return Move(to=((like[0].node, like[0].output, want),))
        return self._stop(node, "more than one input could be the one it takes" if like else
                          "no input holds what it gives", CANNOT_TELL)

    # -- an ordinary node --------------------------------------------------------------------------
    def _plain(self, node, want, here, feeds) -> Move:
        above, unread = self._above(feeds, want)
        carry = [(f, o) for f, o in above if o.carries]
        main = next(((f, o) for f, o in above if f.index == 0), None)
        main_same = main is not None and main[1].carries and tv.same(here.values, main[1].values)
        if walk.bypassed(node) and main_same:
            return Move(to=((main[0].node, main[0].output, want),))
        turned = self._turned(node, want, here, above)
        if turned is not None:
            return turned
        through = main_same and here.totals == main[1].totals and tv.same_kind(here.values, main[1].values)
        # Values that vary and came through untouched need no other story, even when a second attribute
        # held them too and goes away here, as "rest" does for P.
        if carry and not (through and not tv.constant(here.values)):
            over = self._vanished_twin(node, want, here, above)
            if over is not None:
                return over
        if through:
            self._note_rewrite(node, want, here)
            return Move(to=((main[0].node, main[0].output, want),))
        if carry:
            return self._carried(node, want, here, above, unread, carry, main)
        return self._appeared(node, want, here, above, unread)

    def _carried(self, node, want, here, above, unread, carry, main) -> Move:
        first = next(((f, o) for f, o in carry if main is not None and f is main[0]), None)
        exact = [(f, o) for f, o in carry if tv.same(here.values, o.values)
                 and not tv.constant(o.values)]
        others = [f for f, _ in carry if first is None or f is not first[0]]
        if first is not None:
            feed, out = first
            if len(carry) + len(unread) > 1 and len(here.values) == len(out.values) and here.totals == out.totals \
                    and not tv.same(here.values, out.values):
                return self._two_ways(node, want, here, carry, unread, exact)
            if others and len(exact) == 1 and exact[0][0] is not feed:
                taken = exact[0][0]     # it now holds, element for element, what another input holds
                return Move(CHANGED, f"The values were compared: they are now those of {_input(taken)}.",
                            before=tv.show(out.values, want), to=((taken.node, taken.output, want),))
            if others and len(here.values) != len(out.values):
                fit = [(f, o) for f, o in carry if self._drawn_from(here, o)]
                if len(fit) != 1:
                    return self._stop(node, f"{want} comes in on {len(carry)} inputs, and which one "
                                            "these values came from can't be told", REBUILT)
                feed, out = fit[0]
            if unread and out is first[1] and len(here.values) != len(out.values):
                return self._stop(node, "one of its inputs couldn't be read", REBUILT)
            return self._compare(node, want, here, out, (feed.node, feed.output, want), WIRE, "")
        # Only a side input has it. A node can make its own and never look at that input.
        feed, out = carry[0]
        if len(exact) == 1 and not unread:
            feed, out = exact[0]
            return Move(REBUILT, f"Only {_input(feed)} has {want}, and the values are the same "
                                 "element for element.", to=((feed.node, feed.output, want),))
        if len(carry) == 1 and not unread and (
                walk.type_name(node) in _CARRIERS
                or (len(tv.distinct(out.values)) > 2 and self._drawn_from(here, out))):
            return Move(REBUILT, f"{want} is brought over from {_input(feed)}, the only one that has it.",
                        before=tv.show(out.values, want), to=((feed.node, feed.output, want),))
        return self._stop(node, f"its first input has no {want} and {_input(feed)} does. Whether it "
                                "was made here or taken from there can't be told", CANNOT_TELL)

    def _two_ways(self, node, want, here, carry, unread, exact) -> Move:
        """As many elements as on the first input, other values, and more than one input that has it
        (or that couldn't be read). The new values can be this node's own or another input's."""
        feed, out = carry[0]
        way = (feed.node, feed.output, want)
        before = tv.show(out.values, want)
        setting = self._setting(node, want, here, out)
        if setting:
            return Move(CHANGED, "The values were compared with the first input's and differ, and this setting "
                                 "holds the new value.", before=before, to=(way,), setting=setting)
        if len(exact) == 1 and not unread:
            taken = exact[0][0]
            return Move(CHANGED, f"The values were compared: they are now those of {_input(taken)}.",
                        before=before, to=((taken.node, taken.output, want),))
        if walk.type_name(node) in _CARRIERS and not unread:
            kept = tv.equal_rows(here.values.rows, out.values.rows)
            new = tv.Values([r for r, k in zip(here.values.rows, kept) if not k] if here.values.text
                            else here.values.rows[~kept])
            fit = [f for f, o in carry[1:] if tv.distinct(new) <= tv.distinct(o.values)]
            if len(fit) == 1:
                over = (fit[0].node, fit[0].output, want)
                some = f"{int(kept.sum()):,} of {len(kept):,} keep the value of {_input(feed)}. " if kept.any() else ""
                return Move(CHANGED, f"{some}The others now hold values of {_input(fit[0])}." if some else
                            f"All values are now ones that {_input(fit[0])} holds.", before=before,
                            to=(way, over) if kept.any() else (over,))
        other = unread[0][0] if unread else carry[1][0]
        why = "couldn't be read" if unread else f"has {want} too"
        self.meter.skip(node.path(), f"{_input(other)}, from {other.node.path()}, {why}. Whether its values were "
                                     "used here can't be seen")
        move = self._compare(node, want, here, out, way, WIRE, f"{_cap(_input(other))} {why}, and whether it was "
                                                               "used can't be seen.")
        return Move(**{**move.__dict__, "whole": False})

    def _appeared(self, node, want, here, above, unread) -> Move:
        """On the output and on no input. It was made here, unless something hides where it was."""
        setting = self._setting(node, want, here, None)
        if setting:
            return Move(CREATED, self._made(want, above) + " This setting holds exactly the value "
                                 "that comes out.", setting=setting)
        if unread:
            feed, out = unread[0]
            return self._stop(node, f"{want} comes out, but {_input(feed)} couldn't be read: "
                                    f"{out.why}", CANNOT_TELL)
        for feed, out in above:
            if out.has and not (want.name == "P" and out.elements(want.cls) == 0):
                kinds = " and ".join(WORD[c] for c in out.has)
                if want.cls not in out.has and set(out.has) <= set(here.has) and self._writes_its_own(node, want):
                    continue
                if want.cls in out.has:
                    return self._stop(node, f"{_input(feed)} has {want}, on nothing at all", CANNOT_TELL)
                return self._stop(node, f"{want} is new here, but {_input(feed)} has {want.name} on "
                                        f"{kinds}. Whether it was made here or converted can't be told",
                                  CANNOT_TELL)
            if out.packed:
                return self._stop(node, f"{want} is new here, but {_input(feed)} holds packed geometry "
                                        "and what is inside it wasn't read", CANNOT_TELL)
            if out.packed is None:
                self.notes.append(f"Whether {out.node.path()} holds packed geometry couldn't be read.")
        gone = self._vanished_twin(node, want, here, above)
        if gone is not None:
            return gone
        path = _FILES.get(walk.type_name(node))
        parm = node.parm(path) if path else None
        if parm is not None:
            text = str(walk.ask(parm, "evalAsString", "") or "")
            self.notes.append("What made it before the file was saved is not in this scene.")
            return Move(CREATED, f"It is read from the file {text}.", setting=parm.path())
        if want.name == "P" and not above:
            return Move(CREATED, "It makes these points: nothing goes into it.")
        return Move(CREATED, self._made(want, above))

    @staticmethod
    def _writes_its_own(node, want) -> bool:
        """Whether the node writes the attribute without a look at the one of that name on other elements."""
        kind = walk.type_name(node)
        return kind in _MAKES_ITS_OWN or kind == "attribwrangle" and why_data._wrangle_replaces(node, want.cls, want.name)

    def _made(self, want, above) -> str:
        if not above:
            return f"{want} comes out, and nothing goes in."
        return f"{want} comes out, and none of its {len(above)} inputs has it." if len(above) > 1 \
            else f"{want} is there after this node and not before it."

    # -- renamed, promoted, copied to another name ---------------------------------------------------
    def _turned(self, node, want, here, above) -> Optional[Move]:
        """``want`` was under another name or on other elements before this node. The node's
        parameters say from what, and the values have to agree."""
        for index, source, word in _aliases(node, want):
            found = next(((f, o) for f, o in above if f.index == index), None)
            if found is None:
                continue
            feed, _ = found
            before = self.reader.out(feed.node, feed.output, source)
            if not before.read or not before.carries:
                continue
            fits = self._promoted(here, before) if word == "promoted" else \
                self._drawn_from(here, before) if word == "brought over" else tv.same(here.values, before.values)
            if not fits:
                return self._stop(node, f"its settings say {want} was {source} before, and the "
                                        "values don't agree", CANNOT_TELL)
            proof = f"It was {source} on {_input(feed)} and is copied to {want} here. Every value is one that " \
                    "input holds." if word == "brought over" else \
                f"It was {source} before and is {word} to {want} here." if word == "promoted" else \
                f"It was {source} before and is {word} to {want} here, with the same values."
            return Move(REBUILT, proof, before=tv.show(before.values, source),
                        to=((feed.node, feed.output, source),))
        return None

    @staticmethod
    def _promoted(here: Out, before: Out) -> bool:
        """A promoted value lies between the lowest and highest it was made from. A sum doesn't,
        so for numbers outside the range the answer is no and the trace stops there."""
        a, b = here.values, before.values
        if a.text != b.text:
            return False
        if a.text:
            return tv.distinct(a) <= tv.distinct(b)
        if a.rows.dtype.kind == "b" or a.rows.shape[1] != b.rows.shape[1]:
            return a.rows.shape[1] == b.rows.shape[1]
        slack = 1e-4 * (1 + np.abs(b.rows).max(axis=0))
        return bool((a.rows >= b.rows.min(axis=0) - slack).all()
                    and (a.rows <= b.rows.max(axis=0) + slack).all())

    def _vanished_twin(self, node, want, here, above) -> Optional[Move]:
        """An attribute that went away at this node and held these very values: a rename, or a copy and
        a delete, by a node whose settings aren't known here, as a script. It may land on a name that was already
        there, so this is asked before the two are compared."""
        if want.group or walk.type_name(node) == "attribdelete":    # that one only takes away
            return None
        size, tried = _shape(here.has[want.cls]), 0
        for feed, out in above:
            for cls, listing in _LISTINGS.items():
                left = {a.name() for a in walk.ask(here.geo, listing, ()) or ()}
                gone = {a.name() for a in walk.ask(out.geo, listing, ()) or () if _shape(a) == size} - left
                for name in sorted(gone - {want.name} if cls == want.cls else gone):
                    tried += 1
                    if tried > _TWINS:
                        self.meter.skip(node.path(), f"more than {_TWINS} attributes go away here, and whether one "
                                                     f"of the others became {want} was not looked at")
                        return None
                    source = Want(name, cls)
                    before = self.reader.out(feed.node, feed.output, source)
                    if not (before.read and before.carries and before.values.text == here.values.text):
                        continue
                    if cls != want.cls or not tv.same(here.values, before.values):
                        if (cls != want.cls or len(here.values) != len(before.values)) \
                                and self._drawn_from(here, before):
                            return self._stop(node, f"{source} goes away here and held these values too. "
                                                    f"Whether it became {want} can't be told", CANNOT_TELL)
                        continue
                    if tv.constant(here.values):
                        return self._stop(node, f"{source} goes away here and held the same value. "
                                                f"Whether it was renamed or {want} got it here can't be "
                                                "told", CANNOT_TELL)
                    return Move(REBUILT, f"{source} goes away here and {want} has the very same values from here "
                                         "on.", before=tv.show(before.values, source),
                                to=((feed.node, feed.output, source),))
        return None

    # -- comparing -----------------------------------------------------------------------------------
    def _above(self, feeds, want):
        """(the feeds that were read, with what they hold; those that couldn't be)"""
        outs = [(f, self.reader.out(f.node, f.output, want)) for f in feeds]
        for feed, out in outs:
            if not out.read:
                self.meter.skip(feed.node.path(), out.why)
        return [p for p in outs if p[1].read], [p for p in outs if not p[1].read]

    def _whole_same(self, a: Out, b: Out, want: Want) -> bool:
        """The same geometry as far as a switch can be told apart: counts, points and values."""
        if a.totals != b.totals or not tv.same(a.values, b.values):
            return False
        one, two = self.reader.positions(a), self.reader.positions(b)
        return one is None or two is None or bool(tv.equal_rows(one, two).all())

    @staticmethod
    def _one_source(ways) -> bool:
        """Whether several wires come from one and the same output."""
        return len({(f.node.path(), f.output) for f, _ in ways}) == 1

    @staticmethod
    def _drawn_from(here: Out, out: Out) -> bool:
        return here.values.text == out.values.text and \
            tv.distinct(here.values) <= tv.distinct(out.values)

    def _compare(self, node, want, here: Out, out: Out, way, via, extra: str) -> Move:
        """What the node did to values that came in on one input."""
        a, b, before = here.values, out.values, tv.show(out.values, want)
        word = WORD[want.cls]
        if len(a) != len(b):
            proof = f"{len(b):,} {word} go in and {len(a):,} come out, so the values can't be " \
                    f"compared one to one.{self._origin_of_values(want, a, b)} {extra}"
            return Move(REBUILT, proof.strip(), before=before, to=(way,), via=via)
        if tv.same(a, b):
            if tv.same_kind(a, b):
                return Move(to=(way,), via=via)
            kind = {"f": "decimal numbers", "i": "whole numbers"}.get(a.rows.dtype.kind, "another type")
            return Move(CHANGED, f"The numbers are the same, stored as {kind} from here on.", before=before,
                        to=(way,), via=via)
        if a.text != b.text or not (a.text or a.rows.shape[1] == b.rows.shape[1]):
            return Move(CHANGED, "It comes out with another type or size than it came in with.",
                        before=before, to=(way,), via=via)
        if not (tv.constant(a) and tv.constant(b)):
            if tv.reordered(a, b):
                return Move(REBUILT, "The same values come out in another order.", before=before,
                            to=(way,), via=via)
        if not self._same_elements(node, want, here, out):
            return Move(REBUILT, f"As many {word} come out as go in, but this node can make new ones, so the values "
                                 f"can't be compared one to one.{self._origin_of_values(want, a, b)}",
                        before=before, to=(way,), via=via)
        differ = int((~tv.equal_rows(a.rows, b.rows)).sum())
        proof = "The value was compared with the input's and differs." if want.cls == "detail" else \
            f"The values were compared with the input's: {differ:,} of {len(a):,} {word} differ."
        return Move(CHANGED, proof, before=before, to=(way,), via=via,
                    setting=self._setting(node, want, here, out))

    @staticmethod
    def _origin_of_values(want, a: tv.Values, b: tv.Values) -> str:
        """What can still be said when elements don't line up: whether the values were there before."""
        if want.group or a.text != b.text or not len(b):
            return ""
        if a.text or a.rows.shape[1] == b.rows.shape[1]:
            if len(a) * 4 < 2_000_000 and len(b) * 4 < 2_000_000 and tv.distinct(a) <= tv.distinct(b):
                return " Every value here is one that came in."
            if not a.text and a.rows.dtype.kind != "b":
                slack = 1e-4 * (1 + np.abs(b.rows).max(axis=0))
                if (a.rows > b.rows.max(axis=0) + slack).any() or (a.rows < b.rows.min(axis=0) - slack).any():
                    return " Some values here are outside the range that came in, so this node made or changed " \
                           "them too."
        return ""

    def _same_elements(self, node, want, here, out) -> bool:
        """Whether element 5 going in is element 5 coming out. Known for the nodes that only touch
        values; for any other it has to show in the points and in how the primitives use them."""
        if want.cls == "detail":
            return True
        if here.totals != out.totals:
            return False
        one, two = (self.reader.positions(o) for o in (here, out)) if want.name != "P" or want.cls != "point" \
            else (None, None)
        still = one is not None and two is not None and bool(tv.equal_rows(one, two).all())
        if one is not None and two is not None and not still and tv.reordered(tv.Values(one), tv.Values(two)):
            return False
        if walk.type_name(node) in _SAME_ELEMENTS and not _remakes(node):
            return True
        if still and want.cls == "point":
            return True
        return here.totals[1] > 0 and bool(why_data.wiring_same(here.geo, out.geo, self.meter))

    # -- which setting holds the value ----------------------------------------------------------------
    def _setting(self, node, want, here: Out, before: Optional[Out]) -> str:
        """The parameter whose number is the value that came out, on the few nodes whose job is to
        write a parameter's value: every element the node changed has to hold it."""
        if want.group or here.values is None or walk.bypassed(node):
            return ""
        for tuple_, count in _writers(node, want):
            parms = list(tuple_)[:count]
            typed = [walk.ask(p, "eval") for p in parms]
            if any(v is None for v in typed):
                continue
            rows = here.values.rows
            if here.values.text:
                hits = np.array([r == (typed[0] if isinstance(r, str) else tuple(typed)) for r in rows], bool)
            elif rows.shape[1] != len(typed) or any(isinstance(v, str) for v in typed):
                continue
            else:
                hits = np.isclose(rows, np.asarray(typed, float), rtol=1e-6, atol=1e-7).all(axis=1)
            if before is None:
                moved = np.ones(len(hits), bool)
            else:
                moved = ~tv.equal_rows(rows, before.values.rows)
            if len(hits) and moved.any() and hits[moved].all():
                return _held_by(parms, tuple_)
        return ""

    def _note_rewrite(self, node, want, here) -> None:
        """A color node that sets the color it already has: invisible in the values, and it would
        hide a change made further up."""
        if self._setting(node, want, here, None):
            self.notes.append(f"{node.path()} sets {want} too, to the value it already has. While it "
                              "does, a change further up won't show.")

    def _stop(self, node, why: str, did: str) -> Move:
        why = _cap(why)
        self.meter.skip(node.path(), why)
        return Move(did, why.rstrip(".") + ".", whole=False)


# ------------------------------------------------------------------ what parameters say


def _short(kind: str) -> str:
    return kind.replace("a ", "", 1).replace("for-each ", "").replace("compiled ", "")


def _with(step: Step, **changes) -> Step:
    return Step(**{**step.__dict__, **changes})


def _token(node, name: str) -> str:
    return walk.token(node.parm(name))


def _on(node, name: str, default: bool = True) -> bool:
    parm = node.parm(name)
    return default if parm is None else bool(walk.ask(parm, "eval", default))


def _cap(text: str) -> str:
    """A sentence starts with a capital, unless it starts with an attribute's own name."""
    return text if re.match(r"\S+ on (?:points|primitives|vertices|the detail)\b", text) else \
        text[:1].upper() + text[1:]


def _shape(attrib) -> tuple:
    """Size and kind of an attribute: one can't have become another without agreeing on these."""
    return int(walk.ask(attrib, "size", 1) or 1), tv._enum(walk.ask(attrib, "dataType"))


def _remakes(node) -> bool:
    """Whether a wrangle's code or a VOP network names a call that adds or removes elements. Only
    used to be less sure, never as proof."""
    if walk.type_name(node) == "attribvop":
        return any(_REMAKES.search(walk.type_name(k)) for k in walk.children(node))
    return walk.type_name(node) == "attribwrangle" and bool(_REMAKES.search(_token(node, "snippet")))


def _count(node, name: str) -> int:
    value = walk.ask(node.parm(name), "eval", 0)
    return min(int(value), 200) if isinstance(value, (int, float)) else 0


_LISTINGS = {"point": "pointAttribs", "prim": "primAttribs", "vertex": "vertexAttribs",
             "detail": "globalAttribs"}
_CLASS = {"detail": "detail", "primitive": "prim", "prims": "prim", "prim": "prim", "point": "point",
          "points": "point", "vertex": "vertex", "vertices": "vertex", "edges": "edge",
          "0": "detail", "1": "prim", "2": "point", "3": "vertex"}


def _aliases(node, want: Want):
    """(input number, what it was, word) for each setting that says ``want`` had another name or
    sat on other elements. Read from the parameters of the few nodes made for it."""
    name = walk.type_name(node)
    if name == "attribpromote" and not want.group:
        source, target = _CLASS.get(_token(node, "inclass"), ""), _CLASS.get(_token(node, "outclass"), "")
        old = _token(node, "inname").strip()
        new = _token(node, "outname").strip() if _on(node, "useoutname", False) else old
        if target == want.cls and (new or old) == want.name and old and " " not in old \
                and (source, old) != (want.cls, want.name):
            yield 0, Want(old, source), "promoted"
    elif name == "attribcopy" and not want.group:
        old = {"colorattrib": "Cd", "uvattrib": "uv"}.get(_token(node, "attrib"), _token(node, "attribname").strip())
        if _on(node, "usenewname", False) and _token(node, "newname").strip() == want.name and old != want.name \
                and old and " " not in old:
            side = 1 if any(f.index == 1 for f in walk.inputs(node)) else 0
            yield side, Want(old, want.cls), "brought over"
    elif name == "attribute" and not want.group:
        old, new, count = {"point": ("frompt", "topt", "ptrenames"), "prim": ("frompr", "topr", "primrenames"),
                           "vertex": ("fromvtx", "tovtx", "vtxrenames"),
                           "detail": ("fromdtl", "todtl", "detailrenames")}[want.cls]
        for i in range(1, _count(node, count) + 1):
            if _token(node, f"{new}{i}") == want.name and _token(node, f"{old}{i}") not in ("", want.name):
                yield 0, Want(_token(node, f"{old}{i}"), want.cls), "renamed"
    elif name == "attribswap" and not want.group:
        for i in range(1, _count(node, "numswaps") + 1):
            if not _on(node, f"enable{i}") or _CLASS.get(_token(node, f"class{i}")) != want.cls:
                continue
            old, new = _token(node, f"srcattribs{i}"), _token(node, f"dstattribs{i}")
            method = _token(node, f"method{i}")
            if new == want.name:
                yield 0, Want(old, want.cls), {"move": "renamed"}.get(method, "copied")
            elif old == want.name and method == "swap":
                yield 0, Want(new, want.cls), "swapped"
    elif name == "grouprename" and want.group:
        for i in range(1, _count(node, "renames") + 1):
            if _on(node, f"enable{i}") and _token(node, f"newname{i}") == want.name:
                yield 0, Want(_token(node, f"group{i}"), want.cls, True), "renamed"
    elif name == "grouppromote" and want.group:
        for i in range(1, _count(node, "promotions") + 1):
            old = _token(node, f"group{i}")
            source = _CLASS.get(_token(node, f"fromtype{i}"), "")
            if _on(node, f"enable{i}") and (_token(node, f"newname{i}") or old) == want.name \
                    and _CLASS.get(_token(node, f"totype{i}")) == want.cls and source \
                    and (source, old) != (want.cls, want.name):
                yield 0, Want(old, source, True), "promoted"


def _writers(node, want: Want):
    """(parameter tuple, components that count) for settings that hold the value being written."""
    name = walk.type_name(node)
    if name == "color" and want.name == "Cd" and _token(node, "colortype") in ("0", "Constant") \
            and _CLASS.get(_token(node, "class")) == want.cls and _on(node, "enable"):
        yield node.parmTuple("color"), 3
    elif name == "attribcreate":
        if node.type().name() == "attribcreate":
            entries = [("name", "class", "size", "value", "string", None)]
        else:
            entries = [(f"name{i}", f"class{i}", f"size{i}", f"value{i}v", f"string{i}", i)
                       for i in range(1, _count(node, "numattr") + 1)]
        for attrib, cls, size, value, text, i in entries:
            if _token(node, attrib) != want.name or _CLASS.get(_token(node, cls)) != want.cls:
                continue
            if i is not None and not (_on(node, f"enable{i}") and _on(node, f"writevalues{i}")):
                continue
            for parms, count in ((node.parmTuple(value), max(1, min(_count(node, size), 4))),
                                 (node.parmTuple(text), 1)):
                if parms is not None:
                    yield parms, count
            if i is not None:           # Houdini names value#v as value1v1, value1v2 ...
                loose = [node.parm(f"{value}{k}") for k in range(1, 5)]
                if all(loose):
                    yield loose, max(1, min(_count(node, size), 4))


def _held_by(parms, tuple_) -> str:
    """The path of what really holds the numbers, through channel references."""
    held = [walk.holder(p).parm for p in parms]
    if len(held) == 1:
        return held[0].path()
    tuples = {(h.node().path(), walk.ask(walk.ask(h, "tuple"), "name") or h.name()) for h in held}
    if len(tuples) == 1:
        path, name = tuples.pop()
        return f"{path}/{name}"
    return ", ".join(dict.fromkeys(h.path() for h in held))
