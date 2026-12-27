"""Reading every level below inspect_scene's printed tree.

``inspect_scene`` prints a tree down to ``max_depth``. Asked from the top, the
default stops at ``/stage/<Material Library>/<material>``: a broken shader node
inside that material was never read, ``issues`` came back empty, and the reply
still said ``complete: true``. The depth limit is about what is PRINTED. This
module reads everything below it: errors, warnings, names, and in a material
the faults Houdini does not flag (``shader_read``). What it could not read, it
names.

Locked assets are read too, after everything the artist can edit. Those
Houdini has not loaded are opened last, through ``deep_path.Opener``, so only so
many per call; the rest are named. Their nodes are not listed, and an error or
warning inside one is reported only when the asset itself reports trouble:
SideFX assets carry inner warnings that mean nothing, and those are counted
instead.

hou-free: every Houdini call goes through the node the caller hands in.
"""
from __future__ import annotations

import logging
import time
from collections import deque
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Tuple

from synapse.dive import material_entries
from synapse.server import deep_path, find_words, locked_hda, lost_files, shader_read

_log = logging.getLogger(__name__)

#: Seconds the reading below the printed depth may take. The command has 30.
LOOK_SECONDS = 10.0
#: Matches of ``find`` returned, and unread places named.
FOUND_CAP = 40
NAMED_CAP = 5
#: Nodes counted inside one container, and names listed for it.
BELOW_CAP = 2000
FIRST_CAP = 8
#: Shader networks one question about a material or a library reads.
NETWORK_CAP = 400
#: Characters of ``find`` used.
FIND_CHARS = 200

Issues = Dict[str, Any]


class Look:
    """One inspect_scene call's reading of every level.

    ``node_issues`` is introspection's per-node read; ``report_issue`` receives
    ``(node, issues)`` for each node that has a problem. ``seen`` receives
    ``(node, is it inside a locked asset, has it yet to cook)`` for every node
    read; ``name_cap`` is how many unread places are named. ``hou`` and
    ``open_limit`` are for opening assets Houdini has not loaded."""

    def __init__(self, root: Any, node_issues: Callable[[Any], Issues],
                 report_issue: Callable[[Any, Issues], None], find: Any = None,
                 clock: Callable[[], float] = time.monotonic,
                 seen: Optional[Callable[[Any, bool, bool], None]] = None, name_cap: int = NAMED_CAP,
                 hou: Any = None, open_limit: Optional[int] = None):
        self._root = root
        self._node_issues = node_issues
        self._report = report_issue
        self._clock = clock
        self._seen = seen
        self._name_cap = name_cap
        self.find = self.find_text(find)
        self._finder = find_words.Finder(self.find)
        self._near: List[Tuple[int, int, Dict[str, Any]]] = []
        self.by_words = False            # nothing matched the text itself, only its words
        self.quiet_error = ""            # the first node counted in quiet_inside
        self.quiet_warning = ""          # the first node counted in quiet_warnings
        self._disk = shader_read.Disk(clock)
        self._pending: deque = deque()   # (node, the tree record it is inside)
        self._locked: deque = deque()    # (node, asset path, does the asset report trouble, editable)
        self._shut: deque = deque()      # (unloaded asset, what it is inside)
        self._hou = hou
        self._open_limit = open_limit or (deep_path.OPEN_LIMIT_FIND if self.find_text(find)
                                          else deep_path.OPEN_LIMIT)
        self._opener: Optional[deep_path.Opener] = None    # made at the first opening, for its clock
        self.unreadable: List[str] = []  # nodes Houdini would not let us read
        self.unjudged = 0                # shader networks read but not checked
        self.quiet_warnings = 0          # inner warnings their locked asset does not report
        self.nodes = 0                   # nodes read in all
        self.deeper = 0                  # of those, below the printed tree
        self.houdini = 0                 # nodes Houdini reports an error or warning on
        self.checked = 0                 # faults the shader checks found
        self.repairable: List[str] = []  # nodes with a fault that has one safe fix
        self.quiet_inside = 0            # inner errors their locked asset does not report
        self.stopped: Optional[str] = None
        self.unread: List[str] = []
        self.seconds = LOOK_SECONDS
        self.uncooked = 0
        self.materials = 0               # networks the shader checks could judge
        self.outside_filter = 0          # problems a context_filter hid
        self.found: List[Dict[str, Any]] = []
        self.found_count = 0
        self.library: Optional[Dict[str, Any]] = None

    @staticmethod
    def find_text(find: Any) -> str:
        return "" if find is None else " ".join(str(find).split()).strip("*")[:FIND_CHARS]

    @property
    def closed(self) -> List[Tuple[str, str, str]]:
        """``(path, asset type, why)`` for each asset whose inside was not read."""
        out = list(self._opener.closed) if self._opener else []
        for node, _context in self._shut:
            entry = (node.path(), str(node.type().name()), deep_path.LIMIT)
            if entry not in out:
                out.append(entry)
        return out

    def _issues(self, node: Any) -> Issues:
        try:
            issues = self._node_issues(node)
        except Exception as exc:  # noqa: BLE001 -- counted below, never "no errors"
            _log.debug("deep_look: issues: %s", exc)
            issues = {"warnings": [], "errors": [], "not_read": "errors could not be read"}
        if issues.get("not_read"):
            self._cannot_read(node)
        return issues

    def _cannot_read(self, node: Any) -> None:
        path = node.path()
        if path not in self.unreadable:
            self.unreadable.append(path)

    def _kids(self, node: Any) -> List[Any]:
        try:
            return list(node.children())
        except Exception as exc:  # noqa: BLE001
            _log.debug("deep_look: children: %s", exc)
            self._cannot_read(node)
            return []

    # -- one node --------------------------------------------------------------

    def read(self, node: Any) -> bool:
        """Read ``node``; True when it has a problem."""
        self.nodes += 1
        issues = self._issues(node)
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
        told = bool(issues["warnings"] or issues["errors"])
        lost = None if issues["errors"] else lost_files.fact(node, self._disk, self._hou) or material_entries.fact(node)
        if lost:
            issues = dict(issues, warnings=[shader_read.CHECK + lost, *issues["warnings"]])
        self.houdini += told
        self.checked += bool(lost) and not told         # one node, one problem
        if told or lost:
            self._report(node, issues)
        return bool(told or lost)

    def _match(self, node: Any) -> None:
        if not self.find:
            return
        name, kind, path = str(node.name()), str(node.type().name()), node.path()
        above = path[len(self._root.path()):].rpartition("/")[0]
        score = self._finder.score(name, kind, above, path)
        if score == find_words.LITERAL:
            self.found_count += 1
            if len(self.found) < FOUND_CAP:
                self.found.append({"path": path, "type": kind})
        elif score and not self.found_count:
            self._near.append((-score, len(self._near), {"path": path, "type": kind}))

    def _use_near(self) -> None:
        """No name holds the text: the nodes whose names share its words, best first."""
        if self.found_count or not self._near:
            return
        self.by_words = True
        ranked = sorted(self._near, key=lambda n: n[:2])
        # A long sentence shares some word with half the scene. Only what comes close to the best counts.
        near = [entry for score, _order, entry in ranked if 2 * -score >= -ranked[0][0]]
        self.found_count = len(near)
        self.found = near[:FOUND_CAP]

    # -- what is inside a node -------------------------------------------------

    def children(self, node: Any, depth: int = 0, troubled: bool = False,
                 record: Optional[Dict[str, Any]] = None) -> List[Tuple[Any, int]]:
        """``(child, its depth)`` for each node to list under ``node``. The
        inside of a locked asset is queued, apart from the networks in it the
        artist can edit. A look that starts at a locked asset lists it. An
        unloaded asset is queued to be opened by ``below``, and lists nothing."""
        if deep_path.is_closed(node):
            self._shut.append((node, ("own", record, troubled)))
            return []
        kids = self._kids(node)
        if node is not self._root and kids and locked_hda.is_locked_hda(node):
            path = node.path()
            out = []
            for sub in locked_hda._entry_nodes(node):
                steps = sub.path()[len(path):].count("/")
                out.append((sub, depth + max(steps, 1)))
            editable = {sub.path() for sub, _ in out}
            self._locked.extend((kid, path, troubled, editable) for kid in kids)
            if _is_material(node):
                self.unjudged += 1
            return out
        if kids and shader_read.is_vop(kids[0]):
            self._check_shaders(node, kids)
        return [(kid, depth + 1) for kid in kids]

    def _check_shaders(self, network: Any, kids: List[Any]) -> None:
        if shader_read.outputs_of(kids):
            self.materials += 1
        elif shader_read.is_vop(network):
            self.unjudged += 1       # inside a material, with no output to judge from
        for at, fact in shader_read.checks(kids, self._disk):
            self.checked += 1
            if shader_read.repairable(fact) and at.path() not in self.repairable:
                self.repairable.append(at.path())
            self._report(at, {"warnings": [shader_read.CHECK + fact], "errors": []})

    def later(self, node: Any, record: Optional[Dict[str, Any]]) -> None:
        """``node`` is below the printed tree, inside ``record``."""
        self._pending.append((node, record))

    # -- everything below the printed tree -------------------------------------

    def below(self, tick: Callable[[], None], room: int) -> None:
        """Read all that is left: what the artist can edit, then loaded locked
        insides, then unloaded ones one at a time, until done, ``room`` nodes
        are read, or ``LOOK_SECONDS`` pass."""
        for _pause in self.in_pieces(tick, room):
            pass

    def in_pieces(self, tick: Callable[[], None], room: int, rest: Callable[[], Any] = tuple) -> Iterator[None]:
        """``below``, handing control back whenever ``rest()`` has something to give, so that
        Houdini's window can move in between. The time spent away does not count."""
        yield from self._read_rest(tick, room, rest)
        self._use_near()

    def _read_rest(self, tick: Callable[[], None], room: int, rest: Callable[[], Any]) -> Iterator[None]:
        deadline = self._clock() + self.seconds
        while self._pending or self._locked or self._shut:
            for _due in rest():
                away = self._clock()
                yield
                deadline += self._clock() - away
            queue = self._pending or self._locked or self._shut
            if self.deeper >= room:
                self.stopped = "node limit"
            elif self._clock() > deadline:
                self.stopped = "time limit"
            if self.stopped:
                self.unread = [entry[0].path() for entry in list(queue)[:self._name_cap]]
                return
            if queue is self._pending:
                self._read_own(*queue.popleft(), tick)
            elif queue is self._locked:
                self._read_locked(*queue.popleft(), tick)
            else:
                self._open(*queue.popleft())

    def _read_own(self, node: Any, record: Optional[Dict[str, Any]], tick: Callable[[], None]) -> None:
        tick()
        self.deeper += 1
        faults = self.houdini + self.checked
        troubled = self.read(node)
        for kid, _depth in self.children(node, troubled=troubled, record=record):
            self._pending.append((kid, record))
        if record is not None:
            inside = record.setdefault("inside", {"nodes": 0, "problems": 0})
            inside["nodes"] += 1
            inside["problems"] += self.houdini + self.checked - faults

    def _read_locked(self, node: Any, asset: str, troubled: bool, editable: set,
                     tick: Callable[[], None]) -> None:
        if node.path() in editable:
            return               # read already, as the artist's own network
        tick()
        self.deeper += 1
        self.nodes += 1
        if self._seen is not None:
            self._seen(node, True, False)
        self._match(node)
        issues = self._issues(node)
        errors, warnings = issues["errors"], issues["warnings"]
        if troubled and (errors or warnings):
            self.houdini += 1
            self._report(node, {"warnings": warnings, "errors": errors, "inside_locked_asset": asset})
        elif errors or warnings:
            if errors:
                self.quiet_inside += 1
                self.quiet_error = self.quiet_error or node.path()
            else:
                self.quiet_warnings += 1
                self.quiet_warning = self.quiet_warning or node.path()
        if deep_path.is_closed(node):
            self._shut.append((node, ("locked", asset, troubled, editable)))
            return
        self._locked.extend((kid, asset, troubled, editable) for kid in self._kids(node))

    def _open(self, node: Any, context: tuple) -> None:
        """Open one unloaded asset and queue what is in it; past the limit it
        stays closed and is named."""
        if self._opener is None:
            self._opener = deep_path.Opener(self._hou, limit=self._open_limit)
        try:
            kids = self._opener.children(node)
        except Exception as exc:  # noqa: BLE001
            _log.debug("deep_look: open: %s", exc)
            self._cannot_read(node)
            return
        if deep_path.is_closed(node):
            return
        if context[0] == "own":
            _kind, record, troubled = context
            self._pending.extend(
                (kid, record) for kid, _depth in self.children(node, troubled=troubled, record=record))
        else:
            _kind, asset, troubled, editable = context
            self._locked.extend((kid, asset, troubled, editable) for kid in kids)

    # -- what the reply says ---------------------------------------------------

    def report(self, listed_all: bool) -> Dict[str, Any]:
        """The reply's keys for this look, {} when the tree already shows all
        there was to read. ``search_note`` is written for the model to pass on;
        panel/model_reply.py never drops a key containing "note"."""
        closed = self.closed
        missed = bool(closed or self.unreadable or self.stopped or not listed_all)
        if not (self.deeper or missed or self.find or self.checked or self.library or self.materials
                or self.outside_filter or self._disk.unchecked):
            return {}
        # What was not read goes first, so a cut reply cannot lose it.
        lines = []
        if closed:
            lines.append("Not read: %s. Read one with it as root." % deep_path.closed_line(closed))
        if self.unreadable:
            lines.append("Not read: errors on %s." % unreadable_line(self.unreadable))
        if self.stopped or not listed_all:
            lines.append("Stopped early at the %s after %d nodes." % (
                self.stopped or "node limit", self.nodes))
            if self.unread:
                lines.append("Not read: %s and what follows; read again with one of these as "
                             "root." % ", ".join(self.unread))
        elif missed:
            lines.append("Read %d nodes." % self.nodes)
        else:
            lines.append("Read all %d nodes, every level." % self.nodes)
        lines.append("Houdini reports a problem on %s." % (
            "%d of them" % self.houdini if self.houdini else "none of them"))
        if self.checked:
            lines.append("SYNAPSE's own checks found %d." % self.checked)
        if not self.houdini and not self.checked:
            lines.append("That does not show the values or the look are right.")
            if self.materials and not (missed or self.unjudged or self._disk.unchecked):
                lines.append(shader_read.SOUND)
        if self.uncooked:
            lines.append("%d have not cooked, so a problem there may not show yet." % self.uncooked)
        if self._disk.unchecked:
            lines.append("%d file paths were not checked on disk." % self._disk.unchecked)
        if self.quiet_inside:
            lines.append("%d nodes inside locked assets have errors the assets do not report, first %s."
                         % (self.quiet_inside, self.quiet_error))
        if self.quiet_warnings:
            lines.append("%d nodes inside locked assets have warnings the assets do not report, first %s."
                         % (self.quiet_warnings, self.quiet_warning))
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
            out["found_note"] = "%s%d nodes match %s%r by name or type%s%s." % (
                "No name holds the text itself. " if self.by_words else "",
                self.found_count, "words of " if self.by_words else "", self.find, " in what was read" if missed else "",
                ", first %d listed" % FOUND_CAP if self.found_count > FOUND_CAP else "")
        return out


def unreadable_line(paths: List[str], named: int = 3) -> str:
    left = len(paths) - named
    return "%d node%s could not be read (%s%s)" % (
        len(paths), "" if len(paths) == 1 else "s", ", ".join(paths[:named]),
        " and %d more" % left if left > 0 else "")


def _is_material(node: Any) -> bool:
    try:
        return shader_read.is_vop(node) and node.isMaterialFlagSet() is True
    except Exception as exc:  # noqa: BLE001 -- not a node that can be one
        _log.debug("deep_look: material flag: %s", exc)
        return False


def shader_networks(node: Any, opener: deep_path.Opener) -> Tuple[List[Tuple[Any, List[Any]]], List[str]]:
    """``([(network, its nodes)], not read)`` for ``node`` and every shader
    network inside it. A locked asset nested in a material is one shader node,
    as Houdini shows it, unless it is a material itself."""
    found: List[Tuple[Any, List[Any]]] = []
    unread: List[str] = []
    todo: deque = deque([node])
    while todo and len(found) < NETWORK_CAP:
        here = todo.popleft()
        try:
            kids = opener.children(here)
        except Exception as exc:  # noqa: BLE001
            _log.debug("deep_look: shader network: %s", exc)
            kids = None
        if kids is None or deep_path.is_closed(here):
            unread.append(here.path())
            continue
        shaders = [kid for kid in kids if shader_read.is_vop(kid)]
        if shaders:
            found.append((here, kids))
        todo.extend(kid for kid in shaders if not shader_read.is_vop(here) or _is_material(kid)
                    or not locked_hda.is_locked_hda(kid))
    unread.extend(here.path() for here in todo)
    return found, unread


def container_facts(node: Any) -> Optional[Dict[str, Any]]:
    """What is inside ``node``, for the reply about one node; None for a node
    with nothing inside. Opens nothing: an unloaded asset is counted as closed."""
    if deep_path.is_closed(node):
        why = deep_path.closed_line([(node.path(), str(node.type().name()), deep_path.REFUSED)])
        return {"closed": 1, "note": "Not read: %s." % why}
    try:
        kids = list(node.children())
        if not kids:
            return None
        first = ["%s (%s)" % (kid.name(), kid.type().name()) for kid in kids[:FIRST_CAP]]
    except AttributeError:
        return None                  # not a node that holds nodes
    except Exception as exc:  # noqa: BLE001
        _log.debug("deep_look: inside: %s", exc)
        return {"note": "Not read: what is inside %s could not be read." % node.path()}
    below, closed, unread = 0, 0, 0
    todo: deque = deque(kids)
    while todo and below < BELOW_CAP:
        here = todo.popleft()
        below += 1
        if deep_path.is_closed(here):
            closed += 1
            continue
        try:
            todo.extend(here.children())
        except Exception as exc:  # noqa: BLE001
            _log.debug("deep_look: inside: %s", exc)
            unread += 1
    out: Dict[str, Any] = {"nodes": len(kids), "below": below, "closed": closed, "first": first}
    out["note"] = "Problems inside are not read here; synapse_inspect_scene with this root reads them."
    if closed or unread or todo:
        out["note"] += " 'below' counts only what is loaded and could be read."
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
