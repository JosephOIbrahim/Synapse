"""Every way from a change to the picture, and what stands on each. No Houdini in here.

A way is a chain of hops: a wire, a node named by a parameter, a parameter read by another one,
a subnet's inside. A hop is OPEN, BLOCKED (with the Check that says by what) or UNSURE. The rule
of the whole "why" answer is in ``judge``: something is the reason only when no way is left that
is open or unsure. One open way is enough to clear every blocked one.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set, Tuple

from .facts import FOUND, Check

OPEN, UNSURE, BLOCKED = "open", "unsure", "blocked"


@dataclass(frozen=True)
class Hop:
    up: str                         # nearer the change
    down: str                       # nearer the picture
    state: str = OPEN
    check: Optional[Check] = None   # what blocks it, or why it is unsure


@dataclass
class Ways:
    """The hops known so far. ``blind`` holds the places whose reads could not be followed: a way
    could run through each of them unseen."""
    into: Dict[str, List[Hop]] = field(default_factory=dict)
    out: Dict[str, List[Hop]] = field(default_factory=dict)
    blind: Dict[str, str] = field(default_factory=dict)
    cut_short: str = ""             # the limit that stopped the reading, when one did
    _known: Set[Tuple[str, str, str]] = field(default_factory=set, repr=False, compare=False)

    def add(self, up: str, down: str, state: str = OPEN, check: Optional[Check] = None) -> None:
        if state == BLOCKED and check is not None and check.state != FOUND:
            state = UNSURE              # the rule behind it hasn't been seen to hold in Houdini
        hop, key = Hop(up, down, state, check), (up, down, state)
        into = self.into.setdefault(down, [])
        if up == down or key in self._known and hop in into:    # looked for only where it may be: a merge has thousands
            return
        self._known.add(key)
        self.into[down].append(hop)
        self.out.setdefault(up, []).append(hop)

    def up_from(self, end: str, states: Iterable[str]) -> Set[str]:
        """Everything that reaches ``end`` over hops in one of ``states``, ``end`` included."""
        return self._spread([end], self.into, "up", set(states))

    def down_from(self, starts: Iterable[str], states: Iterable[str]) -> Set[str]:
        return self._spread(list(starts), self.out, "down", set(states))

    @staticmethod
    def _spread(todo: List[str], table: Dict[str, List[Hop]], side: str, states: Set[str]) -> Set[str]:
        seen = set(todo)
        while todo:
            for hop in table.get(todo.pop(), ()):
                there = getattr(hop, side)
                if hop.state in states and there not in seen:
                    seen.add(there)
                    todo.append(there)
        return seen

    def path(self, starts: Iterable[str], end: str, states: Iterable[str]) -> Tuple[str, ...]:
        """The shortest way over hops in ``states``, or () when there is none."""
        states, back = set(states), {s: None for s in starts}
        todo = deque(back)
        while todo:
            here = todo.popleft()
            if here == end:
                found = []
                while here is not None:
                    found.append(here)
                    here = back[here]
                return tuple(reversed(found))
            for hop in self.out.get(here, ()):
                if hop.state in states and hop.down not in back:
                    back[hop.down] = here
                    todo.append(hop.down)
        return ()


@dataclass(frozen=True)
class Verdict:
    """What the hops say about one change."""
    known: bool                             # some way exists, blocked or not
    open_way: Tuple[str, ...] = ()          # a way with nothing in it
    unsure_way: Tuple[str, ...] = ()        # when none is open: one that could be
    stops: Tuple[Hop, ...] = ()             # the blocked hops met first, together on every way
    aside: Tuple[Hop, ...] = ()             # blocked hops on some ways, while another is not blocked
    hidden: Tuple[Tuple[str, str], ...] = ()    # (place, why) a way could run through unseen
    way: Tuple[str, ...] = ()               # the way to show, up to where it ends

    @property
    def stopped(self) -> bool:
        """Every way is blocked, and no unseen way is possible."""
        return bool(self.stops) and not (self.open_way or self.unsure_way or self.hidden)


def judge(ways: Ways, starts: Iterable[str], end: str) -> Verdict:
    starts = [s for s in dict.fromkeys(starts)]
    every, passing = (OPEN, UNSURE, BLOCKED), (OPEN, UNSURE)
    whole = ways.path(starts, end, every)
    open_way = ways.path(starts, end, (OPEN,))
    unsure_way = () if open_way else ways.path(starts, end, passing)
    touched = ways.down_from(starts, passing)       # as far as the change gets
    alive = ways.up_from(end, passing)              # what the picture really listens to
    toward = ways.up_from(end, every)
    blocked = [h for up in sorted(touched) for h in ways.out.get(up, ())
               if h.state == BLOCKED and h.down in toward and h.down not in touched]
    # A blocked hop that only leads to another place the change doesn't need is not a stop.
    hidden = [] if open_way else [(p, why) for p, why in ways.blind.items() if p in alive]
    if ways.cut_short and not open_way:
        hidden.append((end, f"reading stopped early: {ways.cut_short}"))
    if open_way or unsure_way:
        side = [h for up in sorted(ways.down_from(starts, every)) for h in ways.out.get(up, ())
                if h.state == BLOCKED and h.down in toward]
        return Verdict(True, open_way, unsure_way, (), tuple(side), tuple(hidden), open_way or unsure_way)
    shown = whole
    if whole:
        for i in range(len(whole) - 1):
            hops = [h for h in ways.out[whole[i]] if h.down == whole[i + 1]]
            if all(h.state == BLOCKED for h in hops):
                shown = whole[:i + 2]
                break
    return Verdict(bool(whole), (), (), tuple(blocked), (), tuple(hidden), shown)
