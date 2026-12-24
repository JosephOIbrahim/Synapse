"""Reading every level below inspect_scene's printed tree.

``inspect_scene`` prints a tree down to ``max_depth``. Asked from the top, the
default stops at ``/stage/<Material Library>/<material>``: a broken shader node
inside that material was never read, ``issues`` came back empty, and the reply
still said ``complete: true``. The depth limit is about what is PRINTED. This
module reads everything below it: errors, warnings, names, and in a material
the faults Houdini does not flag (``shader_read``). What it could not read, it
names.

Locked assets are read too, after everything the artist can edit. Their nodes
are not listed, and an error inside one is reported only when the asset itself
reports trouble: SideFX assets carry inner warnings that mean nothing, and
those are counted instead.

hou-free: every Houdini call goes through the node the caller hands in.
"""
from __future__ import annotations

import logging
import time
from collections import deque
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from synapse.server import locked_hda, shader_read

_log = logging.getLogger(__name__)

#: Seconds the reading below the printed depth may take. The command has 30.
LOOK_SECONDS = 10.0
#: Matches of ``find`` returned, and unread places named.
FOUND_CAP = 40
NAMED_CAP = 5

Issues = Dict[str, Any]


class Look:
    """One inspect_scene call's reading of every level.

    ``node_issues`` is introspection's per-node read; ``report_issue`` receives
    ``(node, issues)`` for each node that has a problem. ``seen`` receives
    ``(node, is it inside a locked asset, has it yet to cook)`` for every node
    read; ``name_cap`` is how many unread places are named."""

    def __init__(self, root: Any, node_issues: Callable[[Any], Issues],
                 report_issue: Callable[[Any, Issues], None], find: Any = None,
                 clock: Callable[[], float] = time.monotonic,
                 seen: Optional[Callable[[Any, bool, bool], None]] = None, name_cap: int = NAMED_CAP):
        self._root = root
        self._node_issues = node_issues
        self._report = report_issue
        self._clock = clock
        self._seen = seen
        self._name_cap = name_cap
        self.find = "" if find is None else str(find).strip().strip("*")
        self._needle = self.find.casefold()
        self._disk = shader_read.Disk(clock)
        self._pending: deque = deque()   # (node, the tree record it is inside)
        self._locked: deque = deque()    # (node, asset path, does the asset report trouble)
        self.nodes = 0                   # nodes read in all
        self.deeper = 0                  # of those, below the printed tree
        self.houdini = 0                 # nodes Houdini reports an error or warning on
        self.checked = 0                 # faults the shader checks found
        self.repairable: List[str] = []  # nodes with a fault that has one safe fix
        self.quiet_inside = 0            # inner errors their locked asset does not report
        self.stopped: Optional[str] = None
        self.unread: List[str] = []
        self.uncooked = 0
        self.materials = 0               # networks the shader checks could judge
        self.outside_filter = 0          # problems a context_filter hid
        self.found: List[Dict[str, Any]] = []
        self.found_count = 0
        self.library: Optional[Dict[str, Any]] = None

    # -- one node --------------------------------------------------------------

    def read(self, node: Any) -> bool:
        """Read ``node``; True when it has a problem."""
        self.nodes += 1
        issues = self._node_issues(node)
        waiting = False
        try:
            # A shader node is read when its library cooks; the library counts for it.
            if node.needsToCook() is True and not shader_read.is_vop(node):
                self.uncooked += 1
                waiting = True
        except Exception as exc:  # noqa: BLE001 -- not every node type has it
            _log.debug("deep_look: cook state: %s", exc)
        if self._seen is not None:
            self._seen(node, False, waiting)
        self._match(node)
        if issues["warnings"] or issues["errors"]:
            self.houdini += 1
            self._report(node, issues)
            return True
        return False

    def _match(self, node: Any) -> None:
        if not self._needle:
            return
        name, kind = str(node.name()), str(node.type().name())
        if self._needle in name.casefold() or self._needle in kind.casefold():
            self.found_count += 1
            if len(self.found) < FOUND_CAP:
                self.found.append({"path": node.path(), "type": kind})

    # -- what is inside a node -------------------------------------------------

    def children(self, node: Any, depth: int = 0, troubled: bool = False) -> List[Tuple[Any, int]]:
        """``(child, its depth)`` for each node to list under ``node``. The
        inside of a locked asset is queued, apart from the networks in it the
        artist can edit. A look that starts at a locked asset lists it."""
        kids = list(node.children())
        if node is not self._root and kids and locked_hda.is_locked_hda(node):
            path = node.path()
            out = []
            for sub in locked_hda._entry_nodes(node):
                steps = sub.path()[len(path):].count("/")
                out.append((sub, depth + max(steps, 1)))
            editable = {sub.path() for sub, _ in out}
            self._locked.extend((kid, path, troubled, editable) for kid in kids)
            return out
        if kids and shader_read.is_vop(kids[0]):
            self.materials += bool(shader_read.outputs_of(kids))
            for at, fact in shader_read.checks(kids, self._disk):
                self.checked += 1
                if shader_read.repairable(fact) and at.path() not in self.repairable:
                    self.repairable.append(at.path())
                self._report(at, {"warnings": [shader_read.CHECK + fact], "errors": []})
        return [(kid, depth + 1) for kid in kids]

    def later(self, node: Any, record: Optional[Dict[str, Any]]) -> None:
        """``node`` is below the printed tree, inside ``record``."""
        self._pending.append((node, record))

    # -- everything below the printed tree -------------------------------------

    def below(self, tick: Callable[[], None], room: int) -> None:
        """Read all that is left, shallowest first and locked insides last,
        until done, ``room`` nodes are read, or ``LOOK_SECONDS`` pass."""
        deadline = self._clock() + LOOK_SECONDS

        def out_of_room(queue: deque) -> bool:
            if self.deeper >= room:
                self.stopped = "node limit"
            elif self._clock() > deadline:
                self.stopped = "time limit"
            if self.stopped:
                self.unread = [entry[0].path() for entry in list(queue)[:self._name_cap]]
            return bool(self.stopped)

        while self._pending:
            if out_of_room(self._pending):
                return
            node, record = self._pending.popleft()
            tick()
            self.deeper += 1
            faults = self.houdini + self.checked
            troubled = self.read(node)
            for kid, _depth in self.children(node, troubled=troubled):
                self._pending.append((kid, record))
            if record is not None:
                inside = record.setdefault("inside", {"nodes": 0, "problems": 0})
                inside["nodes"] += 1
                inside["problems"] += self.houdini + self.checked - faults
        while self._locked:
            if out_of_room(self._locked):
                return
            node, asset, troubled, editable = self._locked.popleft()
            if node.path() in editable:
                continue             # read already, as the artist's own network
            tick()
            self.deeper += 1
            self.nodes += 1
            if self._seen is not None:
                self._seen(node, True, False)
            self._match(node)
            issues = self._node_issues(node)
            if issues["errors"]:
                if troubled:
                    self.houdini += 1
                    self._report(node, {"warnings": [], "errors": issues["errors"],
                                        "inside_locked_asset": asset})
                else:
                    self.quiet_inside += 1
            self._locked.extend((kid, asset, troubled, editable) for kid in node.children())

    # -- what the reply says ---------------------------------------------------

    def report(self, listed_all: bool) -> Dict[str, Any]:
        """The reply's keys for this look, {} when the tree already shows all
        there was to read. ``search_note`` is written for the model to pass on;
        panel/model_reply.py never drops a key containing "note"."""
        if not (self.deeper or self.stopped or self.find or self.checked or self.library or self.materials
                or self.outside_filter or self._disk.unchecked or not listed_all):
            return {}
        if self.stopped or not listed_all:
            lines = ["Stopped early at the %s after %d nodes." % (
                self.stopped or "node limit", self.nodes)]
            if self.unread:
                lines.append("Not read: %s and what follows; read again with one of these as "
                             "root." % ", ".join(self.unread))
        else:
            lines = ["Read all %d nodes, every level." % self.nodes]
        lines.append("Houdini reports a problem on %s." % (
            "%d of them" % self.houdini if self.houdini else "none of them"))
        if self.checked:
            lines.append("SYNAPSE's own shader checks found %d." % self.checked)
        if not self.houdini and not self.checked:
            lines.append("That does not show the values or the look are right.")
            if self.materials and not self.stopped and listed_all and not self._disk.unchecked:
                lines.append(shader_read.SOUND)
        if self.uncooked:
            lines.append("%d have not cooked, so a problem there may not show yet." % self.uncooked)
        if self._disk.unchecked:
            lines.append("%d texture paths were not checked on disk." % self._disk.unchecked)
        if self.quiet_inside:
            lines.append("%d nodes inside locked assets have errors the assets do not report."
                         % self.quiet_inside)
        if self.outside_filter:
            lines.append("context_filter hid %d problems; read again without it."
                         % self.outside_filter)
        out: Dict[str, Any] = {"search_note": " ".join(lines)}
        if self.repairable:
            out["repair_note"] = (
                "One safe fix exists for %s%s. Offer it. Only if the artist asks, call houdini_set_parm "
                "with that node and repair: true." % (
                    ", ".join(self.repairable[:NAMED_CAP]),
                    " and %d more" % (len(self.repairable) - NAMED_CAP)
                    if len(self.repairable) > NAMED_CAP else ""))
        if self.library:
            out["library"] = self.library
        if self.find:
            out["found"] = self.found
            out["found_note"] = "%d nodes match %r by name or type%s." % (
                self.found_count, self.find,
                ", first %d listed" % FOUND_CAP if self.found_count > FOUND_CAP else "")
        return out


def rank_issues(issues: Iterable[Issues]) -> List[Issues]:
    """Errors before warnings, and a node before the networks around it that
    report an error too: the inner one is the place to look first."""
    issues = list(issues)
    broken = {i["path"] for i in issues if i["errors"]}
    holders = set()
    for path in broken:
        parent = path.rpartition("/")[0]
        while parent:
            holders.add(parent)
            parent = parent.rpartition("/")[0]
    return sorted(issues, key=lambda i: (not i["errors"], bool(i["errors"]) and i["path"] in holders))
