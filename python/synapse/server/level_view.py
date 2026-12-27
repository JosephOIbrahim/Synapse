"""One level of the scene, composed to fit a small model's window.

A 16k-token model gets 2,000 characters a reply. Cut from a whole-scene tree,
that lost the tree, ``complete: false`` and the end of "Not read". So the reply
is composed here instead: one level of ``root``, with the problems of every
depth listed by full path, so the model can jump straight to them.

Everything below ``root`` is still read (deep_look). What was not read is named
first, and what does not fit is counted. hou-free: ``hou`` is handed in.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from synapse.server import deep_look, deep_path, locked_hda, shader_read

_log = logging.getLogger(__name__)

#: Characters the serialized reply may take. model_reply allows 2,000.
REPLY_CHARS = 1900
#: Characters of one Houdini message, of one wiring line, and names in a group.
MESSAGE_CHARS = 90
LINE_CHARS = 180
GROUP_NAMES = 3
#: Nodes below a level that are few enough to list with it, saving a call per level.
FEW_BELOW = 40
#: Untroubled containers of one type beyond this share a line.
ALIKE = 3

_VERSION = re.compile(r"::\d+(\.\d+)*$")
Issue = Dict[str, Any]


def level(hou: Any, root: str = "/", find: Any = None,
          node_issues: Optional[Callable[[Any], Issue]] = None) -> Dict[str, Any]:
    """The reply for one level of ``root``. Changes nothing and cooks nothing."""
    if node_issues is None:
        from synapse.server.introspection import _node_issues as node_issues
    start = _start(hou, root or "/")
    look, issues, seen = _read(hou, start, find, node_issues)
    here, skipped = _pass_through(start)
    return _compose(here, skipped, look, issues, seen)


# -- reading ------------------------------------------------------------------

def _start(hou: Any, path: str) -> Any:
    node = hou.node(path)
    if node is None:
        node, why = deep_path.node_at(hou, path)
        if node is None:
            raise ValueError("%s. Check the path." % why)
    if deep_path.is_closed(node):
        deep_path.Opener(hou).children(node)        # asked for, so opened first
    return node


def _read(hou: Any, root: Any, find: Any, node_issues: Callable[[Any], Issue],
          seconds: float = deep_look.LOOK_SECONDS) -> Tuple[deep_look.Look, Dict[str, Issue], List[str]]:
    """Read ``root`` and all below it: the look, the problems by path (worst
    first) and the path of every node read."""
    from synapse.server.long_operation import long_operation

    ticks = [0]
    with long_operation("SYNAPSE: reading %s" % root.path()) as op:
        def tick() -> None:
            ticks[0] += 1
            if ticks[0] % 200 == 0:
                op.step(None, "%d nodes" % ticks[0])

        pieces = in_pieces(hou, root, find, node_issues, seconds, tick=tick)
        while True:
            try:
                next(pieces)
            except StopIteration as done:
                return done.value


def in_pieces(hou: Any, root: Any, find: Any, node_issues: Callable[[Any], Issue], seconds: float,
              rest: Callable[[], Any] = tuple, tick: Callable[[], None] = lambda: None) -> Iterator[None]:
    """What ``_read`` returns, as a generator that pauses whenever ``rest()`` says so."""
    from synapse.server.introspection import SCENE_VISIT_CAP

    found: Dict[str, Issue] = {}
    seen: List[str] = []

    def report(node: Any, issues: Issue) -> None:
        entry = found.setdefault(node.path(), {"path": node.path(), "errors": [], "warnings": []})
        for key in ("errors", "warnings"):
            entry[key].extend(issues.get(key) or [])

    look = deep_look.Look(root, node_issues, report, find, hou=hou,
                          seen=lambda node, _locked, _waiting: seen.append(node.path()))
    look.seconds = seconds
    look.read(root)
    for child, _depth in look.children(root):
        look.later(child, None)
    yield from look.in_pieces(tick, SCENE_VISIT_CAP, rest)
    ranked = deep_look.rank_issues(found.values())
    return look, {issue["path"]: issue for issue in ranked}, seen


def _kids(node: Any) -> List[Any]:
    try:
        return list(node.children())
    except Exception as exc:  # noqa: BLE001 -- the look already names it as unread
        _log.debug("level_view: children: %s", exc)
        return []


def _pass_through(node: Any) -> Tuple[Any, List[str]]:
    """Down through levels that hold one container and nothing else. A locked
    asset's own level is kept: it says what may be edited."""
    skipped: List[str] = []
    while not locked_hda.is_locked_hda(node):
        kids = _kids(node)
        if len(kids) != 1 or deep_path.is_closed(kids[0]) or not _kids(kids[0]):
            break
        skipped.append(node.path())
        node = kids[0]
    return node, skipped


# -- the level's lines ---------------------------------------------------------

def _type(node: Any) -> str:
    return _VERSION.sub("", str(node.type().name()))


def _below(paths: Any, top: str) -> Dict[str, int]:
    """How many of ``paths`` lie strictly inside each child of ``top``."""
    prefix = top.rstrip("/") + "/"
    out: Dict[str, int] = {}
    for path in set(paths):
        if path.startswith(prefix):
            name, slash, _rest = path[len(prefix):].partition("/")
            if slash:
                out[name] = out.get(name, 0) + 1
    return out


def _plural(count: int, word: str) -> str:
    return "%d %s%s" % (count, word, "" if count == 1 else "s")


def _group(title: str, names: List[str]) -> str:
    left = len(names) - GROUP_NAMES
    return "%s: %s%s" % (title, ", ".join(names[:GROUP_NAMES]),
                         " and %d more" % left if left > 0 else "")


def _lines(node: Any, issues: Dict[str, Issue], seen: List[str], closed: set
           ) -> List[Tuple[str, int]]:
    """``(line, how many nodes it stands for)`` for the level of ``node``:
    trouble holders first, then containers, then the rest grouped by type."""
    top = node.path()
    inside, problems = _below(seen, top), _below(issues, top)
    troubled: List[Tuple[str, int]] = []
    containers: Dict[str, List[Tuple[str, str]]] = {}
    shut: Dict[str, List[str]] = {}
    rest: Dict[str, List[str]] = {}
    for kid in _kids(node):
        name, kind, path = kid.name(), _type(kid), kid.path()
        count, bad = inside.get(name, 0), problems.get(name, 0)
        facts = []
        if path in closed:
            facts.append("closed, not read")
        elif count:
            facts.append("%d inside" % count)
            if bad:
                facts.append(_plural(bad, "problem"))
            if any(entry.startswith(path + "/") for entry in closed):
                facts.append("some closed")
            if locked_hda.is_locked_hda(kid):
                facts.append("locked")
        own = issues.get(path)
        if own:
            facts.insert(0, "error" if own["errors"] else "warning")
        line = "%s [%s] %s" % (name, kind, ", ".join(facts))
        if own or bad:
            troubled.append((line, 1))
        elif path in closed:
            shut.setdefault(kind, []).append(name)
        elif count:
            containers.setdefault(kind, []).append((name, line))
        else:
            rest.setdefault(kind, []).append(name)
    out = troubled
    for kind, held in containers.items():
        if len(held) > ALIKE:
            out.append((_group("%s x%d, each holds nodes" % (kind, len(held)),
                               [name for name, _line in held]), len(held)))
        else:
            out.extend((line, 1) for _name, line in held)
    for kind, names in shut.items():
        title = "%s x%d, closed" % (kind, len(names)) if len(names) > 1 else "[%s] closed" % kind
        out.append((_group(title, names), len(names)))
    for kind, names in sorted(rest.items(), key=lambda item: -len(item[1])):
        line = "%s [%s]" % (names[0], kind) if len(names) == 1 else _group(
            "%s x%d" % (kind, len(names)), names)
        out.append((line, len(names)))
    return out


def _further_down(node: Any, closed: set, unread: Any = ()) -> List[Tuple[str, int]]:
    """The nodes deeper than the level of ``node``, nearest first, by path from it.
    Only the ends of a branch: a path names what it goes through. A node that can't be
    edited is marked, unless the reply already says so of the whole level."""
    all_shut = locked_hda._inside_locked(node) or (
        locked_hda.is_locked_hda(node) and not locked_hda.edit_entry_points(node))
    top = len(node.path().rstrip("/")) + 1
    out: List[Tuple[str, int]] = []
    level_ = [kid for kid in _kids(node) if kid.path() not in closed]
    while level_ and len(out) <= FEW_BELOW:
        deeper = [kid for parent in level_ for kid in _kids(parent)]
        level_ = []
        for kid in deeper:
            if kid.path() in closed:
                out.append(("%s [%s] closed, not read" % (kid.path()[top:], _type(kid)), 1))
            elif _kids(kid):
                level_.append(kid)
            else:
                mark = " not read" if kid.path() in unread else ""
                mark += " locked" if not all_shut and locked_hda._inside_locked(kid) else ""
                out.append(("%s [%s]%s" % (kid.path()[top:], _type(kid), mark), 1))
    return out


def _editable_lines(node: Any, issues: Dict[str, Issue], seen: List[str]) -> List[Tuple[str, int]]:
    """A locked asset's level: its editable networks, then the rest marked."""
    out = []
    for path in locked_hda.edit_entry_points(node):
        under = path + "/"
        line = "%s: editable, %d inside" % (path[len(node.path()) + 1:],
                                            sum(1 for p in set(seen) if p.startswith(under)))
        bad = sum(1 for p in issues if p == path or p.startswith(under))
        if bad:
            line += ", " + _plural(bad, "problem")
        out.append((line, 1))
    out.append(("Read only from here:" if out else "All read only:", 0))
    return out


def _holds_shaders(node: Any) -> bool:
    return any(shader_read.is_vop(kid) and not _kids(kid) and not deep_path.is_closed(kid)
               for kid in _kids(node))


def _wiring(node: Any, issues: Dict[str, Issue]) -> List[Tuple[str, int]]:
    """``shader_read``'s line per node, the ones with trouble first."""
    top = node.path()
    problems = _below(issues, top)
    bad = {path[len(top) + 1:] for path in issues if path.startswith(top + "/")}
    out = []
    for line in shader_read.node_lines(_kids(node)):
        name = line.partition(" [")[0]
        line = _cut(line, LINE_CHARS)
        if problems.get(name):
            line += ", " + _plural(problems[name], "problem")
        out.append((0 if name in bad or problems.get(name) else 1, line))
    return [(line, 1) for _rank, line in sorted(out, key=lambda item: item[0])]


def _cut(text: str, limit: int) -> str:
    """``text`` within ``limit``, cut at a comma or a space."""
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    head = text[:limit]
    at = head.rfind(", ")
    if at < limit // 2:
        at = head.rfind(" ")
    return (head[:at] if at > limit // 2 else head) + "…"


# -- what the reply says -------------------------------------------------------

def _issue(issue: Issue) -> Dict[str, str]:
    key = "errors" if issue["errors"] else "warnings"
    said = issue[key]
    more = " (+%d more)" % (len(said) - 1) if len(said) > 1 else ""
    return {"path": issue["path"], key[:-1]: _cut(said[0], MESSAGE_CHARS) + more}


def _sentences(look: deep_look.Look, skipped: List[str],
               library: Optional[dict]) -> Tuple[List[str], List[str]]:
    """``(what must be said, what is said if there is room)``."""
    closed = list(getattr(look, "closed", None) or [])
    unreadable = list(getattr(look, "unreadable", None) or [])
    must: List[str] = []
    if closed:
        must.append("Not read: %s. Read one with it as root." % deep_path.closed_line(closed, named=1)
                    if any(why == deep_path.LIMIT for _path, _kind, why in closed)
                    else "Not read: %s." % deep_path.closed_line(closed, named=1))
    if unreadable:
        must.append("Not read: errors on %d, first %s." % (len(unreadable), unreadable[0]))
    if look.stopped:
        first = (" %s and what follows" % look.unread[0]) if look.unread else " the rest"
        must.append("Stopped at the %s. Not read:%s." % (look.stopped, first))
    missed = bool(closed or unreadable or look.stopped)
    total = look.houdini + look.checked
    quiet = look.quiet_inside + getattr(look, "quiet_warnings", 0)
    if quiet:                    # before "no problem": the reader decides whether it matters
        kind = "an error" if look.quiet_inside else "a warning"
        must.append("%d inside locked assets have trouble their assets don't report; %s has %s." % (
            quiet, look.quiet_error or look.quiet_warning, kind))
    must.append("Read %d nodes%s. %s" % (
        look.nodes, "" if missed else ", every level",
        "%s found." % _plural(total, "problem") if total else
        "No other problem found." if quiet else "No problem found."))
    more: List[str] = []
    if look.find:
        said = _cut(look.find, MESSAGE_CHARS)
        if look.by_words:
            must.append("No name holds %r. %d share words with it, best first." % (said, look.found_count))
        else:
            must.append("%r: %d found.%s" % (said, look.found_count, "" if look.found_count else
                                             " Only names and types are searched, not settings."))
    if skipped:
        more.append("Went past %s: one node per level." % (
            "1 level" if len(skipped) == 1 else "%d levels" % len(skipped)))
    # Under "no problem" these change what it means, so they can't be left out for room.
    doubt = more if total else must
    if library and library.get("needs_cook") is True:
        doubt.append("The material library has not cooked.")
    if look.uncooked:
        doubt.append("%d have not cooked, so a problem there may not show yet." % look.uncooked)
    if look._disk.unchecked:
        doubt.append("%d file paths were not checked on disk." % look._disk.unchecked)
    if look.repairable:
        more.append("One safe fix exists for %s. Offer it; only if asked, call houdini_set_parm "
                    "with that node and repair: true." % look.repairable[0])
    if not total:
        must.append("That does not show the values or the look are right.")
        unjudged = getattr(look, "unjudged", 0) or look._disk.unchecked
        if look.materials and not (missed or unjudged):
            more.append(shader_read.SOUND)
    return must, more


def _next(here: str, issues: Dict[str, Issue], look: deep_look.Look, node: Any,
          seen: List[str]) -> Dict[str, Any]:
    """The most useful next call, with its literal arguments."""
    def inspect(path: str) -> Dict[str, Any]:
        return {"tool": "synapse_inspect_node", "args": {"node": path}}

    def scene(**args: str) -> Dict[str, Any]:
        return {"tool": "synapse_inspect_scene", "args": args}

    if look.find and look.found:             # the question comes before other trouble
        return inspect(look.found[0]["path"])
    worst = next((path for path in issues if path != here), None)
    if worst:
        return inspect(worst)
    closed = [path for path, _kind, why in getattr(look, "closed", None) or []
              if why == deep_path.LIMIT and path != here]
    if closed:
        return scene(root=closed[0])
    if look.stopped and look.unread:
        return scene(root=look.unread[0])
    if issues:
        return inspect(here)
    if deep_path.is_closed(node) and node.parent() is not None:
        return scene(root=node.parent().path())      # it won't open: don't send the reader in again
    inside = _below(seen, here)
    if inside:
        name = max(inside, key=lambda n: inside[n])
        return scene(root=here.rstrip("/") + "/" + name)
    kids = _kids(node)
    return inspect(kids[0].path() if kids else here)


def _size(reply: Dict[str, Any]) -> int:
    return len(json.dumps(reply, default=str))


class _Part:
    """One list of the reply, filled an item at a time and counting the rest."""

    def __init__(self, key: str, items: List[Tuple[Any, int]], unit: str):
        self.key, self.items, self.unit = key, items, unit
        self.taken = 0
        self.full = False

    def value(self) -> List[Any]:
        out = [item for item, _count in self.items[:self.taken]]
        left = sum(count for _item, count in self.items[self.taken:])
        if left:
            out.append("%d more %s not shown" % (left, self.unit))
        return out


def _fill(reply: Dict[str, Any], parts: List[_Part]) -> None:
    """Give each list one item in turn until none fits."""
    for part in parts:
        reply[part.key] = part.value()
    while any(not part.full and part.taken < len(part.items) for part in parts):
        for part in parts:
            if part.full or part.taken >= len(part.items):
                continue
            part.taken += 1
            reply[part.key] = part.value()
            if _size(reply) > REPLY_CHARS:
                part.taken -= 1
                part.full = True
                reply[part.key] = part.value()


def _compose(node: Any, skipped: List[str], look: deep_look.Look, issues: Dict[str, Issue],
             seen: List[str]) -> Dict[str, Any]:
    here = node.path()
    closed = {entry[0] for entry in getattr(look, "closed", None) or []}
    locked = locked_hda.is_locked_hda(node) or locked_hda._inside_locked(node)
    shaders = _holds_shaders(node)
    library = shader_read.library_state(node) if shaders else None
    listed = dict(issues)
    if library and (library["errors"] or library["warnings"]) and library["path"] not in listed:
        listed[library["path"]] = library

    must, more = _sentences(look, skipped, library)
    reply: Dict[str, Any] = {
        "complete": not (closed or getattr(look, "unreadable", None) or look.stopped),
        "search_note": " ".join(must),
        "at": {"path": here, "type": _type(node), "locked" if locked else "editable": True},
    }
    if here != "/":
        reply["up"] = node.parent().path()

    if shaders:
        lines = _wiring(node, issues)
    else:
        lines = _lines(node, issues, seen, closed)
    if locked_hda.is_locked_hda(node):
        lines = _editable_lines(node, issues, seen) + lines

    parts = [_Part("issues", [(_issue(i), 1) for i in listed.values()], "problems")]
    if look.find:
        found = [("%s [%s]" % (f["path"], _VERSION.sub("", f["type"])), 1) for f in look.found]
        unlisted = look.found_count - len(found)
        if unlisted:
            found.append(("%d more matches" % unlisted, unlisted))
        parts.append(_Part("found", found, "matches"))
    parts.append(_Part("shader_nodes" if shaders else "level", lines, "nodes"))
    for part in parts:                       # keys in their order before any item
        reply[part.key] = part.value()
    step = _next(here, listed, look, node, seen)
    reply["next"] = step
    _fill(reply, parts)

    for sentence in more:                    # said only where it costs no line
        longer = reply["search_note"] + " " + sentence
        if _size(dict(reply, search_note=longer)) <= REPLY_CHARS:
            reply["search_note"] = longer
    inside = sum(_below(seen, here).values())
    if 0 < inside <= FEW_BELOW and not look.found:
        _fill_below(reply, _further_down(node, closed, getattr(look, "unreadable", None) or ()))
    return _within(reply)


def _fill_below(reply: Dict[str, Any], lines: List[Tuple[str, int]]) -> None:
    """What lies deeper, in the room the level left over."""
    step = reply.pop("next")
    part = _Part("below", lines, "nodes")
    while part.taken < len(lines):
        part.taken += 1
        if _size(dict(reply, below=part.value(), next=step)) > REPLY_CHARS:
            part.taken -= 1
            break
    if part.taken:
        reply["below"] = part.value()
    reply["next"] = step


def _within(reply: Dict[str, Any]) -> Dict[str, Any]:
    """The last guard, for paths far longer than a scene should have."""
    if _size(reply) > REPLY_CHARS:
        reply.pop("up", None)
    for key in ("level", "shader_nodes", "found", "issues"):
        if _size(reply) > REPLY_CHARS and key in reply:
            reply[key] = ["%d entries not shown, the paths are too long" % len(reply[key])]
    if _size(reply) > REPLY_CHARS:
        reply.pop("next", None)
        reply["search_note"] = "Paths too long to list. Not all is shown; ask with find."
        reply["complete"] = False
    return reply
