"""I changed it and nothing happened. What stops it?

``why(source)`` takes the node or the setting that was changed, finds what the artist is really
looking at, reads every way between the two, and names what stands on all of them. It reads only:
nothing is edited, nothing cooks without ``budget.cook``, and the fix is always left to the artist.

Where Houdini has not worked the result out, the settings alone may already point at the reason. That is told
as likely, with ``would_cook`` for the question that settles it.

A reason is FOUND only when it is proven and holds on every way: a bypassed node beside another
open way is ruled out, with that said. What could not be read stays in the answer as NOT_CHECKED.

A control, as a null with sliders, shows nothing itself. The question is then asked of the places that
read it, wherever they are in the scene, and the answer is about their way to what is seen.

The parts: ``why_readers`` finds those places, ``why_graph`` reads the ways, ``why_ways`` judges
them, ``why_output`` finds the output and what can hide it, ``why_data`` and ``why_usd`` compare results Houdini already has.
"""
from __future__ import annotations

import logging
import re
from dataclasses import replace
from typing import Any, List, Optional, Tuple

from . import material_entries, walk, why_data, why_output
from .facts import (FOUND, NEEDS_COOK, NOT_CHECKED, NOT_FOUND, PARTLY, PROVEN, UNKNOWN, Budget, Check,
                    Why)
from .measured import MEANS, READ
from .walk import ask
from .scene_code import SceneCode
from .why_checks import ORDER, Lead, Reasons, found, lead, not_checked, ruled_out
from .why_graph import Reader, greyed_out
from .why_readers import Readers, User, is_control, readers_of
from .why_ways import BLOCKED, OPEN, UNSURE, Verdict, judge

_log = logging.getLogger(__name__)
_WAYS = 12                      # ways followed to see whether a change is replaced on each
_SEEN = "#seen"                 # the picture itself, below the output node
_ENDS = 4                       # ends of a branch tried as the displayed node
_OUTPUTS = 6                    # places that show a control's change, followed for one question
_PASSES = ("null", "output", "merge")
MAY_BE = "One thing may be the reason, but it isn't proven: "      # the panel leads with what follows
_READ = ("bypass", "frozen", "switch", "merge_off", "unused_input", "disk")   # read along the ways


def why(source: Any, *, output: Any = None, budget: Optional[Budget] = None, hou: Any = None) -> Why:
    """What keeps a change on ``source`` (a node, a parameter, or the path of either) from showing
    at ``output`` (the same; left out, the node that is displayed)."""
    meter = walk.Meter(budget)
    hou = walk._hou(hou)
    question = _Question(hou, meter)
    try:
        return question.answer(source, output)
    except walk.OverBudget as limit:
        meter.skip(question.name or "/", f"stopped here: {limit}")
        return question._reply(UNKNOWN)


def _listed(paths: List[str]) -> str:
    """"a", "a and b", "a, b and 3 more"."""
    paths = list(dict.fromkeys(paths))
    if len(paths) > 3:
        return f"{paths[0]}, {paths[1]} and {len(paths) - 2} more"
    return " and ".join([", ".join(paths[:-1]), paths[-1]] if len(paths) > 1 else paths)


class _Question:
    def __init__(self, hou: Any, meter: walk.Meter):
        self.hou, self.meter, self.reasons = hou, meter, Reasons()
        self.notes: List[str] = []
        self.node: Any = None           # the node that was changed
        self.parms: List[Any] = []      # the setting, one entry per component; [] for a whole node
        self.name = ""
        self.output = ""
        self.starts: List[str] = []     # where the change goes into the ways
        self.at: Any = None             # the node whose place in the network is looked at: ``node``, or what reads it
        self.users: List[User] = []     # what reads a control, on the way to this output
        self.last: Any = None           # a lead that rests on which setting was changed: told after every other
        self.alone = ""                 # why a control's change can't be followed anywhere

    # -- the question -------------------------------------------------------------------------------

    def answer(self, source: Any, output: Any) -> Why:
        asked = walk.find(source, self.hou)
        self.name, self.node, self.parms, self.at = asked.name, asked.node, list(asked.parms), asked.node
        if self.node is None:
            return self._reply(NOT_FOUND, notes=(f"There is no node or setting at {self.name}.",))
        self.meter.look(self.node)
        elsewhere = self._elsewhere() if output is None else None
        if elsewhere is not None:
            return elsewhere
        try:
            seen, reader = self._look(output)
        except LookupError as gone:
            return self._reply(NOT_FOUND, notes=(str(gone),))
        return self._along(seen, reader)

    def _along(self, seen: why_output.Seen, reader: Optional[Reader]) -> Why:
        if seen.node is None:
            self.notes.append(seen.how + " Name the node you are looking at.")
            return self._reply(UNKNOWN)
        self.output = seen.node.path()
        self.notes += [seen.how, *seen.notes]
        starts = self.starts = self._start(reader)
        for state, check in why_output.gates(seen, self.parms, self.hou, self.reasons, self.meter):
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

    # -- a control: asked of what reads it --------------------------------------------------------------

    def _is_control(self) -> bool:
        """Whether the change shows by itself nowhere, or not where it was made."""
        if is_control(self.node):
            return True
        slider = all(walk.is_added(p) for p in self.parms) if self.parms else False
        if walk.category(self.node) == "Object":
            return slider and bool(self.parms)
        shown = why_output.in_network(self.node).node
        if shown is None:
            return True
        return (slider or walk.type_name(self.node) == "null") and not self._shown_at(shown.path()).known

    def _elsewhere(self) -> Optional[Why]:
        """The answer for a control, from the way of each of its readers. None when the change is looked
        at where it was made."""
        if not self._is_control():
            return None
        try:
            all_ = readers_of(self.node, self.parms, self.hou, self.meter)
        except walk.OverBudget as limit:
            all_ = Readers(missed=f"stopped at the limit: {limit}")
        if all_.missed:
            self.meter.skip("/", all_.missed)
        inside = [u for u in all_.users if u.path.startswith(self.node.path() + "/")]
        users = [u for u in all_.users if u not in inside]
        if inside and (walk.category(self.node) != "Object" or ask(self.node, "displayNode") is not None) or \
                not is_control(self.node) and not users and why_output.in_network(self.node).node is not None:
            return None                                 # looked at where it sits: it shows there or nowhere
        if not users:
            users = [User(p.node(), p, why) for p, why in
                     ((ask(self.hou, "parm", None, path), why) for path, why in all_.maybe) if p is not None]
        else:
            for path, why in all_.maybe:
                self.meter.skip(path, why)
        if not users:
            return self._read_by_nothing(all_)
        places, nowhere = self._places(users)
        if not places:
            self.alone = f"{nowhere[0].node.path()} reads it, and which node shows that can't be told."
            return self._alone(f"Name the node you are looking at, after {nowhere[0].node.path()}.")
        for user in nowhere:
            self.meter.skip(user.path, f"it reads {self.name}, and which node shows that can't be told")
        if len(places) > _OUTPUTS:
            self.meter.skip("/", f"{len(places) - _OUTPUTS} more places that show what reads it were not followed")
        answer = self._together([self._for(seen, reader, mine) for seen, reader, mine in places[:_OUTPUTS]])
        unseen = [p for p, _why in all_.maybe if not any(u.path == p for u in users)] + [u.path for u in nowhere]
        if answer.state == PROVEN and (unseen or all_.missed or len(places) > _OUTPUTS):
            more = f"{_listed(unseen)} may use {self.name} too" if unseen else "not every place that may use it was read"
            answer = replace(answer, state=PARTLY, notes=(*answer.notes, f"This holds for {answer.output}. {more[:1].upper()}"
                                                          f"{more[1:]}, and that was not followed."))
        return answer

    def _places(self, users: List[User]) -> Tuple[list, List[User]]:
        """([(output, the ways above it, the readers it shows)], readers whose output can't be told)"""
        places: dict = {}
        nowhere = []
        for user in users:
            seen, reader = self._look(None, user.node)
            if seen.node is None:
                nowhere.append(user)
            else:
                places.setdefault(seen.node.path(), (seen, reader, []))[2].append(user)
        return list(places.values()), nowhere

    def _for(self, seen: why_output.Seen, reader: Reader, users: List[User]) -> Why:
        """The answer for one output, about the readers it shows."""
        one = _Question(self.hou, self.meter)
        one.name, one.node, one.parms, one.users = self.name, self.node, self.parms, users
        one.at = next((u.node for u in users if u.node.path() in reader.nodes), users[0].node)
        some = [u.node.path() for u in users if not u.unsure]
        if some:
            one.notes.append(f"{self.name} is used by {_listed(some)}. The answer is about the way from there.")
        for user in users:
            if user.unsure:
                one.notes.append(f"{user.path} may read {self.name}: {user.unsure}.")
                self.meter.skip(user.path, user.unsure)
        return one._along(seen, reader)

    def _read_by_nothing(self, all_: Readers) -> Optional[Why]:
        if not is_control(self.node):
            return None
        if all_.ends:
            self.alone = f"Only {_listed(all_.ends)} reads it, and nothing was found that reads that."
        else:
            self.alone = f"No setting, expression or code that was read uses {self.name}."
        if all_.missed:
            self.alone += " Not all of the scene was read."
        return self._alone("Let something read it, or name the node you are looking at.")

    def _alone(self, fix: str) -> Why:
        """A control nobody can be shown to use. That is a lead: a shelf tool or a callback may use it."""
        path = self.node.path()
        typed = [self._typed(parm) for parm in self.parms]
        stopped = bool(typed) and all(how == BLOCKED for how, _check in typed)     # the typed value isn't used at all
        for how, check in typed:
            if check is not None and (stopped or how == UNSURE):
                self.reasons.add(check)
        says = f"{path} shows nothing itself. {self.alone}"
        self.reasons.add(lead("upstream", says, path, "The settings and the code of the scene were read.", fix))
        self._greyed()
        for name in ORDER:
            self.reasons.default(name, not_checked(name, f"There is no way from {self.name} to look along."))
        if not stopped:
            self.notes.append(MAY_BE + says)
        return self._reply(PROVEN if stopped else UNKNOWN, self.reasons.all(), (path,))

    def _together(self, answers: List[Why]) -> Why:
        """One answer out of those for each output. The change is stopped only when it is on every one."""
        rank = {UNKNOWN: 0, NEEDS_COOK: 1, PARTLY: 1}
        answers = sorted(answers, key=lambda a: (rank.get(a.state, 2), a.output))
        first, others = answers[0], answers[1:]
        if not others:
            return first
        notes = list(first.notes)
        for other in others:
            why_there = other.found[0].says if other.found and other.state == PROVEN else \
                "nothing that was looked at stops it there." if other.state == first.state == UNKNOWN else \
                "whether it gets there could not be told."
            notes.append(f"{self.name} also goes to {other.output}: {why_there}")
        checks = first.checks
        if first.state == PROVEN:
            merged = Reasons()
            for check in sorted((c for a in answers for c in a.checks), key=lambda c: Reasons._RANK[c.state]):
                if not any(c.name == check.name and c.state != check.state for c in merged.all()):
                    merged.add(check)
            checks = merged.all()
        return replace(first, checks=checks, notes=tuple(dict.fromkeys(notes)), unread=tuple(self.meter.budget.unread),
                       seconds=round(self.meter.seconds, 3))

    # -- the output -----------------------------------------------------------------------------------

    def _look(self, output: Any, about: Any = None) -> Tuple[why_output.Seen, Optional[Reader]]:
        """The output and the ways above it, for the changed node or for ``about``, which reads it. A displayed stage that takes in the changed object
        comes before the object's own view."""
        if output is not None:
            node = walk.find(output, self.hou).node
            if node is None:
                raise LookupError(f"There is no node at {output}.")
            seen = why_output.named(node)
            return seen, self._read(seen.node)
        node = about if about is not None else self.node
        home = why_output.object_of(node)
        in_stage = why_output.lop_network(node) is not None
        shown = None if in_stage else why_output.stage_display(self.hou)
        if shown is not None:
            reader = self._read(shown, node)
            root = (home if home is not None else node).path()
            if any(p == root or p.startswith(root + "/") for p in reader.nodes):
                return why_output.Seen(shown, f"The output is {shown.path()}: the stage it displays takes in "
                                              f"{root}."), reader
            if reader.ways.cut_short:
                self.notes.append(f"Whether the stage takes in {root} could not be read to the end.")
        seen = why_output.in_network(node)
        return seen, None if seen.node is None else self._read(seen.node, node)

    def _read(self, output: Any, about: Any = None) -> Reader:
        reader = Reader(self.hou, self.meter, (about if about is not None else self.at).path())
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
                self._to_users(reader, parm.path())
                if self._own_use(parm, ways) and (not inside or walk.category(self.node) == "Object"):
                    ways.add(parm.path(), path, *self._nobody_reads(parm, reader.setting_gate(self.node, parm, gate)))
                    for importer in above:
                        ways.add(parm.path(), importer, UNSURE)
            return starts
        own = path + "#own"
        self._to_users(reader, own)
        if not is_control(self.node) or not self.users:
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

    def _own_use(self, parm: Any, ways: Any) -> bool:
        """Whether the node may use the setting itself. A slider somebody added is there for what reads it,
        and a null has no use for any of its own."""
        if not walk.is_added(parm):
            return not is_control(self.node) or any(u.parm is None for u in self.users) or not self.users
        return walk.type_name(self.node) != "null" and not ways.out.get(parm.path())

    def _nobody_reads(self, parm: Any, gate: Tuple[str, Optional[Check]]) -> Tuple[str, Optional[Check]]:
        """An added slider on an object with nothing that reads it. A renderer may, so it isn't a proof."""
        if gate[0] != OPEN or walk.category(self.node) != "Object" or not walk.is_added(parm):
            return gate
        self.alone = (f"{parm.path()} was added to {self.node.path()}, and nothing that makes the result was found "
                      "to read it.")
        return UNSURE, lead("upstream", self.alone, parm.path(), "", "Let something read it.")

    def _to_users(self, reader: Reader, start: str) -> None:
        """The hops to what reads a control, when reading the network didn't show them."""
        ways, every = reader.ways, (OPEN, UNSURE, BLOCKED)
        for user in self.users:
            if user.parm is not None:
                reader._setting(user.node, user.parm, reader._gate(*reader._own(user.node)), wanted=True)
        for user in self.users:
            if user.path not in ways.down_from([start], every):
                ways.add(start, user.path, UNSURE if user.unsure else OPEN)

    def _typed(self, parm: Any) -> Tuple[str, Optional[Check]]:
        """Whether a value typed into the setting is the one Houdini uses."""
        path = parm.path()
        stops: List[Tuple[str, Check]] = []
        locked = ask(parm, "isLocked", None)
        if locked is None:
            stops.append((UNSURE, not_checked("locked", f"The lock of {path} could not be read.", path)))
        elif locked:
            stops.append((BLOCKED, found("locked", f"{path} is locked, so typing in it changes nothing.", path,
                                         "Houdini reports the setting as locked.", f"Unlock {path} first.", ground=MEANS)))
        else:
            self.reasons.add(ruled_out("locked", f"{path} isn't locked.", path))
        driven = self._driven(parm) or self._wired(parm)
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

    def _wired(self, parm: Any) -> Optional[Check]:
        """A shader setting with a wire into the input of its name: Houdini takes what the wire brings."""
        if walk.category(self.node) != "Vop":
            return None
        from ..server import shader_read  # noqa: PLC0415

        path, name = parm.path(), ask(ask(parm, "tuple"), "name", "") or parm.name()
        kind = str(ask(self.node.parm("signature"), "evalAsString", "") or "")
        short = name[:-len(kind) - 1] if kind and name.endswith(f"_{kind}") else name
        try:
            wires = shader_read.inputs(self.node)
        except Exception:  # noqa: BLE001 -- a node Houdini won't describe
            _log.debug("why: the inputs of %s are unread", self.node.path(), exc_info=True)
            return not_checked("driven", f"Whether something is wired into {path} could not be read.", path)
        source = next((s for into, s, _out in wires if into in (name, short)), None)
        if source is None:
            return None
        at = source.path()
        return found("driven", f"{at} is wired into {short} on {self.node.path()}, so the value typed there isn't used.",
                     path, f"The wire was read at {self.node.path()}.", f"Change it at {at}, or take that wire out.",
                     ground=MEANS)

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
                         f"Change {held.parm.path()} instead, or delete the reference on {path}.", ground=MEANS)
        if held.driven == "a CHOP":
            return found("driven", f"{path} is driven by a CHOP, so a value typed on it isn't used.{now}", path,
                         "Houdini reports an override on the setting.", "Change the CHOP, or stop its export.", ground="T15")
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
                     f"The expression is {text[:120]}", f"Change the expression, or delete it from {path}.",
                     ground=MEANS)

    def _keyed(self, parm: Any, keys: Any, now: str) -> Check:
        path, frame = parm.path(), ask(self.hou, "frame")
        frames = [ask(k, "frame") for k in keys]
        if frame is None or None in frames:
            return not_checked("driven", f"The keyframes of {path} could not be read.", path)
        if any(abs(f - frame) < 1e-3 for f in frames):
            return ruled_out("driven", f"{path} is animated and has a key on this frame, so its value here is that "
                             f"key.{now}", path, "The keyframes were read.")
        proof, fix = f"It has {len(frames)} keys, none on this frame.", f"Set a key on frame {frame:g}, or go to one of its keys."
        if ask(parm, "isPending", False):       # Houdini's own word for a value typed over the animation and not keyed
            return lead("driven", f"{path} is animated and holds a value that has no key.{now} Typed by hand, it is gone "
                        "when the frame changes, so a render or a playback doesn't have it. One that a script put there can "
                        "stay on this frame.", path,
                        f"Houdini calls the value pending. {proof}", f"Set a key on frame {frame:g} to keep it.")
        return found("driven", f"{path} is animated and has no key on frame {frame:g}, so its value comes from the keys "
                     f"around it. A value typed without setting a key is gone when the frame changes.{now}", path, proof, fix,
                     ground=MEANS)

    # -- what the ways say ------------------------------------------------------------------------------

    def _from_ways(self, v: Verdict, reader: Reader, seen: why_output.Seen) -> None:
        reasons = self.reasons
        doubt = next((u for u in self.users if u.unsure), None) if all(u.unsure for u in self.users) else None
        if v.stops and doubt is not None:
            for hop in v.stops:
                c = hop.check
                reasons.add(lead(c.name, f"{c.says} That stops the change if {doubt.path} reads {self.name}, and that "
                                 "can't be told.", c.path, c.proof, c.fix))
        elif v.stops and not v.hidden:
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
        # Only what the change itself goes through counts. A setting that feeds a node on the way and doesn't
        # listen to the change has nothing to do with it (seen in a window: a denoiser's led the answer).
        touched = reader.ways.down_from(self.starts, (OPEN, UNSURE))
        alive = reader.ways.up_from(_SEEN, (OPEN, UNSURE))
        on = set(zip(v.way, v.way[1:]))
        doubts = [h for hops in reader.ways.into.values() for h in hops if h.state == UNSURE and h.check is not None
                  and h.up in touched and h.down in alive]
        for hop in sorted(doubts, key=lambda h: (h.up, h.down) not in on):
            c = hop.check
            if v.open_way and (hop.up, hop.down) not in on:
                c = ruled_out(c.name, f"{c.says} It isn't what stops the change: there is another way, "
                              f"{' > '.join(self._shown(v.way))}.", c.path, c.proof)
            reasons.add(c)
        self._connection(v, reader, seen)
        for name in _READ + ("disabled",):
            if reader.ways.cut_short:
                reasons.default(name, not_checked(name, f"Reading stopped early: {reader.ways.cut_short}."))
        if not self.parms and not v.stops:
            self._cannot_hold()
        for name in ("locked", "driven", "disabled", "take"):
            if not self.parms:
                reasons.default(name, not_checked(name, "Name the setting you changed to have it checked.",
                                                  self.node.path()))

    def _cannot_hold(self) -> None:
        """For a whole node: its settings on which a typed value doesn't stay. Which one was changed isn't known."""
        held = []
        for parm in self.meter.each(ask(self.node, "parms", ()) or ()):
            if (ask(parm, "keyframes", ()) or ()) and not walk.untouched(parm):
                check = self._driven(parm)
                if check is not None and (check.state == FOUND or isinstance(check, Lead)):
                    held.append((parm, check))
        if not held:
            return
        first, check = held[0]
        rest = f" The same goes for {_listed([p.path() for p, _c in held[1:]])}." if len(held) > 1 else ""
        self.last = lead("driven", f"If {first.path()} is what you changed: {check.says}{rest}", check.path, check.proof, check.fix)
        self.reasons.add(self.last)

    def _connection(self, v: Verdict, reader: Reader, seen: why_output.Seen) -> None:
        path, reasons = self.at.path(), self.reasons
        if v.known and self.users and all(u.unsure for u in self.users):
            user = self.users[0]
            reasons.add(not_checked("upstream", f"{user.path} may read {self.name}: {user.unsure}.", user.path))
            reasons.add(not_checked("flag", f"Whether {user.path} reads {self.name} can't be told.", self.output))
            return
        if self.alone and not v.open_way:
            reasons.add(ruled_out("flag"))
            return
        if v.known:
            reasons.add(ruled_out("upstream", f"{path if v.stops else self.name} is on a way to {self.output}.", path,
                                  "Followed wire by wire and name by name."))
            inner = next((h.check.path for h in v.stops if h.check is not None and h.check.name == "unused_input"), "")
            # What a subnet gives out can hang on a display flag inside it, and that one isn't read.
            reasons.add(not_checked("flag", f"The display flag inside {inner} may be what picks its result.", inner) if inner
                        else ruled_out("flag"))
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
        after = [end for end in self._ends(self.at) if end != path]
        says = f"{self.name} doesn't feed {self.output}."
        if self.users:
            says = f"{path} reads {self.name}, but {path} doesn't feed {self.output}."
        if after:
            says += f" Its wires end at {_listed(after)}."
        fix = f"Connect {after[0] if len(after) == 1 else path} to the branch of {self.output}."
        taken = self._taken_from([*after, path])
        if taken:
            says += f" {taken[1]} takes it from {taken[0]} by name, so it may show there."
        where, stop = path, self._left_out(above)
        if stop is not None and not self.users:
            says, fix, where = f"{says} {stop[0]}", stop[1], stop[2]
        elif len(after) == 1 and after[0].rpartition("/")[0] != self.output.rpartition("/")[0]:
            fix = f"Bring {after[0]} into the branch of {self.output}."
        instead = "" if stop is not None else self._taken_instead(reader)
        if instead:
            says += f" {instead}"
        if walk.type_name(self.node) == "null" and self.parms and not reads:
            fix = f"Let something on the way to {self.output} read it."
        if not reads and not self.users and walk.children(self.node, self.hou):
            says += f" Nothing that makes the result of {path} reads the setting either."
            fix = f"Look inside {path} for the node that should read it."
        reasons.add(found("upstream", says, where, proof, fix, ground=READ))
        reasons.add(flag)

    def _taken_instead(self, reader: Reader) -> str:
        """What the output does take, by name, out of the network the change is in."""
        home = ask(self.at, "parent")
        if home is None or self.output.startswith(home.path() + "/"):
            return ""
        for path in sorted(reader.nodes):
            if path.rpartition("/")[0] != home.path():
                continue
            to = next((h.down.split("#")[0] for h in reader.ways.out.get(path, ()) if h.down in reader.nodes
                       and not h.down.startswith(home.path()) and h.state != BLOCKED), "")
            if to:
                return f"What {to} takes from there is {path}."
        return ""

    def _left_out(self, above: Any) -> Optional[Tuple[str, str, str]]:
        """(what is said, what to do, the Output node) when the branch ends inside a subnet whose Output node
        takes another one."""
        child, home = self.at, ask(self.at, "parent")
        while home is not None and home.path() not in above:
            child, home = home, ask(home, "parent")
        if home is None or walk.category(home) not in ("Sop", "Lop"):
            return None
        made = walk.result(home, 0, self.hou)
        if made.node is None or made.others or walk.type_name(made.node) != "output" or made.node.path() not in above:
            return None
        fed = next((f.node.path() for f in walk.inputs(made.node) if f.node is not None), "")
        ends = [e for e in self._ends(child) if e.startswith(home.path() + "/")]
        if not fed or not ends:
            return None
        out = made.node.path()
        return (f"{out} decides what leaves {home.path()}, and it is wired from {fed}.",
                f"Wire {ends[0]} into {out}, or into the branch that goes there.", out)

    def _taken_from(self, ends: List[str]) -> Optional[Tuple[str, str]]:
        """(the end, the node) when another network takes the end of the branch in by name."""
        for end in ends:
            node = ask(self.hou, "node", None, end)
            for parm in ask(node, "parmsReferencingThis", ()) or ():
                if any(link.parm == parm.name() and link.node.path() == end for link in walk.imports(parm.node())[0]):
                    return end, parm.node().path()
        return None

    def _unread_setting(self, proof: str) -> Check:
        """The changed node is before the output, but nothing on the way takes the setting along."""
        path = self.node.path()
        if not walk.children(self.node, self.hou):
            return found("upstream", f"Nothing on the way to {self.output} reads {self.name}.", path, proof, ground=READ)
        code = SceneCode(self.hou, self.meter)
        code.read_near(self.node)
        inside = {}
        for parm in self.parms:
            for reader in [*(ask(parm, "parmsReferencingThis", ()) or ()), *(p for p, _, _ in code.of_setting(parm))]:
                if reader.node().path().startswith(path + "/"):
                    inside[reader.node().path()] = reader
        says = f"Nothing inside {path} that makes the result reads {self.name}."
        if not inside:
            return found("upstream", says, path, proof, f"Look inside {path} for the node that should read it.",
                         ground=READ)
        first = min(inside)
        return found("upstream", f"{says} {first} reads it, but isn't on the way to the result.", path, proof,
                     f"Connect {first} to the branch that makes the result of {path}.", ground=READ)

    def _flag(self, reader: Reader, seen: why_output.Seen, above: Any) -> Tuple[Check, bool]:
        """(what the display flag has to do with it, whether anything reads the change at all). The flag
        is named only where it decides, and "to see it" is said only when moving it would show it."""
        apart = self._other_branch(seen, above)
        branch = apart[0] if apart else self.at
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
        return found("flag", says, shown.path(), "Read from the flags and wires of the network.", fix, ground="W25"), reads

    def _other_branch(self, seen: why_output.Seen, above: Any) -> Optional[Tuple[Any, Any]]:
        """(the node of the change, the node with the display flag) in the network where the two part.
        None when no display flag decides."""
        child, home = self.at, ask(self.at, "parent")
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
        todo, seen = [(node, None)], set()
        while todo:
            if self.meter.late:
                return False
            here, output = todo.pop()
            for down, out, by_wire in self._down(here, output):
                if down.path() in seen:
                    continue
                seen.add(down.path())
                if by_wire and walk.type_name(down) not in _PASSES:
                    return False
                todo.append((down, out))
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
        """The last nodes of the branch the change is on, also when it goes on out of a subnet."""
        ends, todo, seen = [], [(node, None)], set()
        while todo and len(seen) < 500 and not self.meter.late:
            here, output = todo.pop()
            if (here.path(), output) in seen:
                continue
            seen.add((here.path(), output))
            down = [(n, out) for n, out, _by_wire in self._down(here, output)]
            if not down:
                ends.append(here.path())
            todo += down
        return sorted(set(ends))

    def _down(self, node: Any, output: Optional[int]) -> List[Tuple[Any, Optional[int], bool]]:
        """[(what is one on, its output or None for any, whether by a wire)]. A node that makes the result of
        its subnet goes on where the subnet is wired."""
        out = [(f.node, None, True) for f in walk.readers(node, output) if f.node is not None]
        return out + [(home, number, False) for home, number in walk.made_result(node, self.hou)
                      if walk.category(home) != "Object"]

    @staticmethod
    def _sentence(place: str, reason: str) -> str:
        return f"{place} could hide one, because {reason}."

    # -- what the results say ----------------------------------------------------------------------------

    def _measure(self, v: Verdict, reader: Reader, seen: why_output.Seen) -> None:
        kind, reasons = walk.category(self.node), self.reasons
        parm = self.parms[0] if self.parms else None
        if self.meter.budget.cook:
            self._cook(seen.node)
        if walk.category(seen.node) == "Sop":
            for name in ("opinion", "prim", "toggle", "light"):
                reasons.default(name, ruled_out(name, "The output is geometry, not a stage."))
        material = self._material_name(reader)
        if material:
            library, name = material
            self._lops(library, None, reader, seen, v, name)
            return
        if not v.known or v.stopped:
            if kind == "Sop":
                self._second_stop(v, reader)
            self._not_measured(self._too_early(v))
            return
        if kind == "Sop":
            self._sops(v, reader)
            return
        if kind == "Lop":
            self._lops(self.node, parm, reader, seen, v, "")
            return
        self._not_measured(f"{self.node.path()} is not geometry or a stage edit.")

    def _cook(self, output: Any) -> None:
        """Let Houdini work out what is compared: the output, then the changed node and what comes into it. The
        artist said yes to it."""
        library = self._material_name(None)
        node = library[0] if library else self.node
        for each in dict.fromkeys([output, *(f.node for f in walk.inputs(node) if f.node is not None), node]):
            kind = walk.category(each)
            if kind not in ("Sop", "Lop") or walk.cooked(each) or walk.held_below(each):
                continue
            self.meter.tick()
            failed = walk.work_out(each, self.meter)
            if failed:
                self.notes.append(f"{MAY_BE}{each.path()} could not be cooked: {failed}.")

    def _to_cook(self) -> Tuple[str, ...]:
        """What Houdini would work out to settle the question, nearest to the picture first."""
        from .trace import would_cook  # noqa: PLC0415

        output = self._output_node()
        first = would_cook(output, self.meter) if output is not None and walk.category(output) in ("Sop", "Lop") else ()
        return first or tuple(n.path() for n in dict.fromkeys([self.node, *(f.node for f in walk.inputs(self.node))])
                              if n is not None and walk.category(n) in ("Sop", "Lop") and not walk.cooked(n))

    def _early(self, node: Any, reader: Reader) -> None:
        """What typed settings say about the reason while nothing can be compared yet."""
        if self.meter.budget.cook or not self._waiting(self.reasons.all()):
            return
        ways = self._ways_on(node, reader) or []
        if walk.category(node) == "Lop":
            from .why_early import dark, later  # noqa: PLC0415

            check = later(node, self.parms, ways) or dark(node, self.parms)
            if check is not None:
                self.reasons.add(check)
            return
        for after, how in why_data.taken_later(node, ways, self.meter, cooked=False)[:1]:
            self.reasons.add(lead("overwritten", f"{after.path()} comes later and {how}, so what {node.path()} does to it doesn't show.",
                                  after.path(), f"Read from the settings of {after.path()}.",
                                  f"Change {after.path()}, or move {node.name()} after it."))

    def _second_stop(self, v: Verdict, reader: Reader) -> None:
        """The node itself is bypassed: turning it on again shows nothing when a later node takes what it writes."""
        if not v.stopped or not walk.bypassed(self.node):
            return
        ways = self._ways_on(self.node, reader)
        for later, how in why_data.taken_later(self.node, ways or [], self.meter):
            name = self.node.name()
            says = f"{later.path()} comes after {self.node.path()} and {how}, so it would stop the change too."
            for first in [c for c in self.reasons.all() if c.state == FOUND and c.path == self.node.path() and c.fix]:
                self.reasons.swap(first, replace(first, fix=f"{first.fix.rstrip('.')}, and see to {later.path()} as well: it {how}."))
            self.reasons.add(found("overwritten", says, later.path(), f"Read from the settings of {later.path()}.",
                                   f"Change {later.path()}, or move {name} after it.", ground="W11" if walk.type_name(later) == "color" else MEANS))

    @staticmethod
    def _too_early(v: Verdict) -> str:
        return "The change already stops before that, so what comes after was only looked at in part." if v.known else \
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
            self._container(node, reader)
        else:
            difference = why_data.check_node(node, self.meter, reasons)
            why_data.check_group(node, self.meter, reasons, difference)
            why_data.check_later(node, self._ways_on(node, reader), difference, self.meter, reasons)
            self._early(node, reader)
            if not any(c.state == FOUND or isinstance(c, Lead) for c in reasons.all()):
                from .why_early import later_code  # noqa: PLC0415 -- needs nothing of a stage, but its module does

                check = later_code(node, self._ways_on(node, reader), difference)
                if check is not None:
                    reasons.add(check)
        for name in ("opinion", "prim", "toggle", "light"):
            reasons.default(name, not_checked(name, "Geometry is not followed by value onto the stage."))
        reasons.default("material", not_checked("material", "Materials on geometry were not looked at."))

    def _container(self, node: Any, reader: Reader) -> None:
        """A subnet that changes nothing is only a sign while something inside is undecided: what stops the
        change may be that."""
        measured, inside = Reasons(), node.path() + "/"
        why_data.check_node(node, self.meter, measured)
        open_ = next((h.check for hops in reader.ways.into.values() for h in hops
                      if h.state == UNSURE and h.check is not None and h.down.startswith(inside)), None)
        blind = next((f"{p}: {why}." for p, why in reader.ways.blind.items() if p.startswith(inside)), "")
        for check in measured.all():
            if check.state == FOUND and (open_ is not None or blind):
                why = open_.proof if open_ is not None else blind
                at = open_.path if open_ is not None else node.path()
                check = lead(check.name, f"{check.says} What inside makes it so can't be told: {at}, {why}." if open_ is not None
                             else f"{check.says} What inside makes it so can't be told. {blind}", at, check.proof,
                             f"Look at {at}.")
            elif check.state == FOUND:
                shut = next((h.check for hops in reader.ways.into.values() for h in hops if h.state == BLOCKED
                             and h.check is not None and h.up.startswith(inside)), None)
                if shut is not None:
                    check = replace(check, fix=f"Look inside: {shut.says} {shut.fix}")
            self.reasons.add(check)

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
            entry = self._entry(node)
            if entry is not None and (entry.state == material_entries.LOST or entry.likely):
                reasons.add(self._gone(material_entries.says(node, entry), node.path(), entry))
                if entry.likely:
                    reasons.add(not_checked("material", f"{node.path()} is not up to date, so Houdini would have to cook.", node.path()))
            else:
                why_usd.check_material(entry.material.rpartition("/")[2] if entry is not None else self._top_shader(material),
                                       output, self._stages(reader), node, reasons)
            self._not_measured("The value of a shader setting is not followed onto the stage.")
            return
        said, entry = material_entries.missing(node) if material_entries.is_assign(node) else ("", None)
        if material_entries.is_library(node):
            entry = next((e for e in material_entries.entries(node) if e.state == material_entries.LOST or e.likely), None)
            said = material_entries.says(node, entry) if entry is not None else ""
        if said:
            reasons.add(self._gone(said, node.path(), entry))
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
        self._early(node, reader)
        # Values on a stage are compared by the check of later edits: the two for geometry follow from it.
        followed = [c for c in reasons.all() if c.name == "opinion"]
        for name in ("no_effect", "overwritten"):
            if followed and all(c.state != NOT_CHECKED for c in followed):
                reasons.default(name, ruled_out(name, "On a stage, the USD values themselves were followed."))
            else:
                reasons.default(name, not_checked(name, "The USD values could not be followed to the output."))

    @staticmethod
    def _gone(said: str, path: str, entry: Any) -> Check:
        fix = "" if entry is None else material_entries.helps(entry)
        if entry is not None and entry.likely:
            said = said.partition(material_entries.LIKELY)[0]       # the answer says that itself
            return lead("material", material_entries.cap(said) + ".", entry.shader, "Read from the flags and settings.", fix)
        return found("material", material_entries.cap(said) + ".", path, "The stage was looked through as Houdini holds it.", fix, ground=READ)

    def _entry(self, library: Any) -> Any:
        """The library's entry that names the shader, or the one the shader sits in."""
        if not material_entries.is_library(library):
            return None
        mine = self.node.path() + "/"
        return next((e for e in material_entries.entries(library) if mine.startswith(e.shader + "/")), None)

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
                    ask(node, "matchesCurrentDefinition") is False and ask(node, "isLockedHDA") is False:
                self.notes.append(f"{path} is an unlocked asset. What was changed inside it is only in this scene, and a "
                                  "change to the asset itself doesn't arrive here.")

    def _errors(self, reader: Reader) -> None:
        """Houdini's own message on a node of the way that failed. Such a node goes on saying that it needs
        to cook (measured, 22.0.508), so "cook it and ask again" alone would send the artist in a circle."""
        for path in sorted(set(reader.nodes) & reader.ways.up_from(_SEEN, (OPEN, UNSURE))):
            said = walk.failure(reader.nodes[path])
            if said:
                self.notes.append(f"{path} has an error, and while it does nothing comes through it. Houdini's last "
                                  f"message there: {said}")
                return

    @staticmethod
    def _shown(way: Tuple[str, ...]) -> Tuple[str, ...]:
        return tuple(dict.fromkeys(p.split("#")[0] for p in way if p != _SEEN))

    def _conclude(self, v: Verdict, reader: Reader) -> Why:
        reasons = self.reasons
        self._greyed()
        for name in ORDER:
            if name in _READ:
                reasons.default(name, not_checked(name, f"There is no way from {self.name} to look along.")
                                if self.alone else ruled_out(name) if v.known else not_checked(name, "No way to the output was found, so there was none to look along."))
            else:
                reasons.default(name, not_checked(name, "Nothing looked at it for this kind of change."))
        checks = reasons.all()
        self._errors(reader)
        if any(c.state == FOUND for c in checks):
            state = PROVEN
            unseen = sorted(set(reader.ways.blind) & reader.ways.up_from(_SEEN, (OPEN, UNSURE)))
            if not v.stopped and v.known and unseen:    # measured on the ways that could be read
                state = PARTLY
                self.notes.append(self._sentence(unseen[0], reader.ways.blind[unseen[0]]).replace(
                    "hide one", "still use the change another way"))
        elif self._waiting(checks) and not self.meter.budget.cook:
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
        leads = sorted((c for c in checks if isinstance(c, Lead)), key=lambda c: c is self.last)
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
        off = next((c for c in (greyed_out(self.node, p, self.meter) for p in self.parms) if c is not None), None)
        if off is None:
            self.reasons.add(ruled_out("disabled", f"{self.name} isn't greyed out.", self.node.path()))
        elif off.state == NOT_CHECKED:
            self.reasons.add(off)
        else:
            self.reasons.add(lead("disabled", f"{off.says} Whether it is used all the same can't be told.", off.path,
                                  off.proof, off.fix))

    @staticmethod
    def _waiting(checks: Tuple[Check, ...]) -> bool:
        return any(c.state == NOT_CHECKED and "up to date" in c.says for c in checks)

    def _in_asset(self, check: Check) -> Check:
        """A fix on a node inside a locked asset can't be done there as it is."""
        node = walk.find(check.path, self.hou).node if check.state == FOUND and check.fix and check.path[:1] == "/" else None
        if node is None or not walk.locked(node):
            return check
        while node is not None and walk.locked(node):
            node = ask(node, "parent")
        return check if node is None else replace(check, fix=f"{check.fix} That is inside the locked asset {node.path()}, so "
                                                  "look for a setting on the asset first, or allow editing of its contents.")

    def _reply(self, state: str, checks: tuple = (), way: tuple = (), notes: tuple = ()) -> Why:
        checks = tuple(map(self._in_asset, checks))
        what = f"Why does {self.name} not show" + (f" at {self.output}?" if self.output else "?")
        unread, notes = tuple(self.meter.budget.unread), tuple(dict.fromkeys((*self.notes, *notes)))
        return Why(what, self.name, self.output, state, tuple(checks), tuple(way), ask(self.hou, "frame"), unread, notes,
                   round(self.meter.seconds, 3), walk.labels(self.hou, [self.name], way, checks, unread, notes),
                   self._to_cook() if state == NEEDS_COOK else ())
