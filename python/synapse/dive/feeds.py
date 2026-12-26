"""What feeds this? Every node whose data goes into a node, as far as wires and the nodes it names show.

    feeds(node_or_path, budget=None, hou=None, levels=6) -> facts.Answer

The other way round from ``reach``: what is wired in, what an Object Merge, a SOP Import or a Fetch brings in by
name, and what makes the result inside a subnet. Nearest first. ``Step.source`` is the node a step feeds. Nothing
cooks and no value is compared. What is linked and not taken as the scene stands, such as the inputs a switch leaves
out, is listed too and marked off.
"""
from __future__ import annotations

from typing import Any, Iterable, List, Optional, Tuple

from . import walk
from .facts import INSIDE, NOT_FOUND, PARTLY, PROVEN, WIRE, Answer, Budget
from .reach import NOT_NOW, _border, _but, _Hop, _Search
from .trace import _answer

WIRES_ONLY = "Settings that an expression or code reads from other nodes are not listed here."


def feeds(thing: Any, *, budget: Optional[Budget] = None, hou: Any = None, levels: int = 6) -> Answer:
    hou = walk._hou(hou)
    search, asked = _Up(walk.Meter(budget), hou, levels), walk.find(thing, hou)
    said = f"what feeds {asked.name}"
    if asked.node is None:
        return _answer(search.meter, hou, said, asked.name, NOT_FOUND, notes=[f"There is no node at {asked.name}."])
    try:
        search.climb(asked.node)
    except walk.OverBudget as limit:
        search.meter.skip(asked.name, f"stopped at the limit: {limit}")
        search.cut = True
    search.in_order()
    state = PARTLY if search.cut else PROVEN if search.steps else NOT_FOUND
    return _answer(search.meter, hou, said, asked.node.path(), state, search.steps, notes=search.notes + [WIRES_ONLY])


class _Up(_Search):
    def climb(self, node: Any) -> None:
        """First all that is taken as the scene stands, then what is only linked and what lies behind that."""
        rows: List[Tuple[int, Any, int, bool]] = [(0, node, 0, False)]
        listed, been, late = {node.path()}, set(), []
        while rows or late:
            if not rows:
                self._off(True)
                rows, late = late, []
            depth, at, output, off = rows.pop(0)
            if (at.path(), output) in been:
                continue
            been.add((at.path(), output))
            for hop in self._above(at, output):
                new, unused = hop.node.path() not in listed, off or bool(hop.off)
                if depth == self.levels:
                    if new and not self.cut:
                        self.cut = True
                        self.meter.skip(hop.node.path(), f"what lies more than {self.levels} steps away is not listed")
                    continue
                if hop.off and not off:             # looked at again once all that is taken has been listed
                    late.append((depth, at, output, True))
                    been.discard((at.path(), output))
                    continue
                if new:
                    listed.add(hop.node.path())
                    self.meter.look(hop.node)
                    self._add(hop.node, hop.via, _but(hop.proof, hop.off or unused and
                                                      f"{at.path()} isn't used now"), at, hop.setting, depth=depth, off=unused)
                rows.append((depth + (not _border(hop.node, at)), hop.node, hop.output or 0, unused))
                rows.sort(key=lambda row: row[0])

    def _above(self, node: Any, output: int) -> Iterable[_Hop]:
        """Each thing one step up. ``off``: why it isn't taken now."""
        if walk.is_container(node, self.hou):
            if walk.locked(node):
                self._say(f"What is inside {node.path()} is not listed.")
            else:
                made = walk.result(node, output, self.hou)
                if made.node is not None:
                    yield _Hop(made.node, INSIDE, f"It makes the result of {node.path()}.", output=0)
                else:
                    self._blind(node, made.why)
        for feed in walk.inputs(node):
            if feed.node is None:
                continue
            off, note = self._not_taken(node, feed.index)
            yield _Hop(feed.node, WIRE, _but(f"It is wired into input {feed.index + 1} of {node.path()}.", note), output=feed.output, off=off)
        links, unread = walk.imports(node)
        for link in links:
            yield _Hop(link.node, link.via, f"{node.path()} brings it in by name.", f"{node.path()}/{link.parm}" if link.parm else "",
                       output=0)
        for text in unread:
            self._blind(node, f"it names {text}, and which node that is can't be told")

    def _say(self, note: str) -> None:
        if note not in self.notes:
            self.notes.append(note)

    def _blind(self, node: Any, why: str) -> None:
        self.cut = True
        self.meter.skip(node.path(), why)


__all__ = ["NOT_NOW", "WIRES_ONLY", "feeds"]
