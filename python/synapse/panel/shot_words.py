"""A shot answer in the panel's words. No Qt and no hou.

``check`` and ``compare`` turn the reading side's plain data (``synapse.shot.report``) into the
View that the dive card draws. An unfinished read says so in the answer's first line, and no line
says why a picture looks as it does.
"""
from __future__ import annotations

import os.path
from datetime import datetime

from synapse.panel import dive_words as W
from synapse.prompts.shot import ask_since
from synapse.shot import report as R

#: More lines of one kind than this fold into one line with a count.
FOLD_AT = 5
_GROUPS = ((R.WILL_BITE, "Will bite"), (R.UNSURE, "Unsure"), (R.STANDS_IN, "Stands in for something"))
NO_MARK = "no mark"
#: On every card, also when nothing was found.
MAY_MISS = "SYNAPSE may miss a thing it can't read."


def _file(line) -> str:
    return line.target + (" (named in %s)" % line.setting if line.setting else "")


def _clip(line, verb: str) -> str:
    return "%s%s by the camera's %s clipping" % (verb, " whole" if line.whole else "", line.target or "near or far")


#: kind -> (the sure words, the unsure words, the words over a folded list)
_SAYS = {
    R.BARE: (lambda l: "no material", None, "objects have no material"),
    R.BROKEN: (lambda l: "its material %s leads nowhere or shades nothing" % l.target if l.target else "its material path leads nowhere",
               lambda l: "its material %smay be broken" % (l.target + " " if l.target else ""), "objects have a broken material"),
    R.CLIPPED: (lambda l: _clip(l, "cut"), lambda l: _clip(l, "may be cut"), "objects are cut by the camera's clipping"),
    R.SEES_NOTHING: (lambda l: "the camera sees no object", lambda l: "the camera may see no object", "cameras see no object"),
    R.LIGHT_MISSES: (lambda l: "every object is behind this light", lambda l: "every object may be behind this light",
                     "lights have every object behind them"),
    R.FILE: (lambda l: "can't find %s" % _file(l), lambda l: "may not find %s" % _file(l), "file paths lead to a file that isn't found here"),
    R.PART: (lambda l: "part of it may have no material", None, "objects may have no material on a part of them"),
    R.NO_CAMERA: (lambda l: "the camera named for the render isn't in the shot" if l.path else "No camera was found for the render",
                  None, "cameras are missing"),
    R.NO_LIGHT: (lambda l: "No light was found in the shot", None, "shots have no light"),
    R.LINKED_TO_NOTHING: (lambda l: "linked to no object, so it isn't counted as a light", None, "lights are linked to no object"),
    R.NO_OBJECTS: (lambda l: "No object was found in the shot", None, "shots have no object"),
    R.BOX: (lambda l: "renders as a box", None, "objects render as a box"),
    R.PROXY: (lambda l: "has only a proxy shape, which doesn't render", None, "objects have only a proxy shape"),
}
#: With these the words are about the whole shot when there is no path.
_UNSURE_FOLD = {R.SEES_NOTHING: "cameras may see no object", R.BROKEN: "objects may have a broken material", R.CLIPPED: "objects may be cut by the camera's clipping",
                R.LIGHT_MISSES: "lights may have every object behind them", R.FILE: "file paths may lead to a file that isn't found here"}


def _line(line) -> W.Item:
    sure, unsure, _many = _SAYS.get(line.kind, (lambda l: l.kind, None, ""))
    said = (unsure if line.group == R.UNSURE and unsure else sure)(line)
    if not line.path:
        return W.Item(W.cap(said), line.node)
    stands = line.kind in (R.BOX, R.PROXY)
    return W.Item("%s%s %s" % (line.path, "" if stands else ":", said), line.node)


def _by_kind(rows, key):
    out: dict = {}
    for row in rows:
        out.setdefault(key(row), []).append(row)
    return out


def _fold(title: str, items) -> W.Section:
    return W._cut(W.Section(title, tuple(items), False, counted=False))


def _groups(lines) -> list:
    out = []
    for group, title in _GROUPS:
        mine = [l for l in lines if l.group == group]
        if not mine:
            continue
        single, folds = [], []
        for kind, rows in _by_kind(mine, lambda l: l.kind).items():
            if len(rows) <= FOLD_AT:
                single += map(_line, rows)
                continue
            many = _UNSURE_FOLD.get(kind) if group == R.UNSURE else None
            folds.append(_fold("%s %s" % (format(len(rows), ","), many or _SAYS.get(kind, (0, 0, kind))[2]), map(_line, rows)))
        out += [W.Section("%s (%s)" % (title, format(len(mine), ",")), tuple(single)), *folds]
    return out


def _unread(unread) -> tuple:
    """``(items in plain sight, a folded list or None)``."""
    items = [W.Item("%s: %s." % (path or "The shot", str(why).rstrip("."))) for path, why in unread]
    if len(items) <= FOLD_AT:
        return items, None
    return [], _fold("%s places weren't read" % format(len(items), ","), items)


def _missed(report) -> str:
    """What an unfinished read did not get to, to end the answer's first line."""
    paths = [p for p, _why in report.unread if p]
    if paths:
        named = paths[:3]
        if len(paths) > 3:
            named.append("%s more" % format(len(paths) - 3, ","))
        return "%s %s read" % (W.listed(named), "wasn't" if len(paths) == 1 else "weren't")
    left = report.total - report.read
    if left > 0:
        return "the other %s %s read" % (format(left, ","), "wasn't" if left == 1 else "weren't")
    return "the rest of the shot wasn't read"


def _foot(report) -> str:
    said = "Read from %s, frame %g." % (report.node or report.source or "the scene", report.frame)
    if not report.total and not report.finished:
        return "%s %s objects read; how many there are wasn't counted." % (said, format(report.read, ","))
    return "%s %s of %s objects." % (said, format(report.read, ","), format(report.total, ","))


def partial(report) -> bool:
    return report.stopped or not report.finished or report.read < report.total


def check(report, note: str = "") -> W.View:
    lines = list(report.lines)
    found = [("%s will bite", "%s will bite", R.WILL_BITE), ("%s unsure", "%s unsure", R.UNSURE),
             ("%s stand-in", "%s stand-ins", R.STANDS_IN)]
    counts = ", ".join((one if n == 1 else more) % format(n, ",") for one, more, group in found
                       if (n := sum(l.group == group for l in lines)))
    unnamed = any(path for path, _why in report.unread)
    if partial(report):
        if report.total:
            seen = "in the %s of %s objects I read" % (format(report.read, ","), format(report.total, ","))
        else:
            seen = "in the %s objects I read" % format(report.read, ",")
        headline = "%s%s %s; %s." % ("Stopped. " if report.stopped else "", counts or "Nothing found", seen, _missed(report))
    elif report.unread:                             # counted, and still not read: named here too
        missed = _missed(report) if unnamed else "some of the shot wasn't read"
        headline = "%s; %s." % (counts or "Nothing found in these checks", missed)
    else:
        headline = "%s." % counts if counts else "Nothing found in these checks."
    items = [W.Item(W.cap(W.listed(report.not_checked)) + ".")] if report.not_checked else []
    if report.no_aim:
        named = ", ".join(report.no_aim[:4]) + (" and %d more" % (len(report.no_aim) - 4) if len(report.no_aim) > 4 else "")
        items.append(W.Item("Where these lights aim, as they have no aim to check: %s." % named))
    items.append(W.Item(MAY_MISS))
    unread, folded = _unread(report.unread)
    sections = [*_groups(lines), W.Section("Not checked", (*items, *unread)), *([folded] if folded else [])]
    return W.View("shot", "Check this shot", headline, note, None, (), None, "",
                  tuple(s for s in sections if s.items or s.title != "Not checked"), _foot(report))


# -- what changed ---------------------------------------------------------------------------

def when(marked: str, now: datetime | None = None) -> str:
    """"Tuesday 18:10" for the last week, "3 Nov 18:10" before that."""
    try:
        then = datetime.fromisoformat(marked)
    except ValueError:
        return marked
    now = now or datetime.now(then.tzinfo)
    clock = "%02d:%02d" % (then.hour, then.minute)
    if 0 <= (now.date() - then.date()).days < 7:
        return "%s %s" % (then.strftime("%A"), clock)
    return "%d %s%s %s" % (then.day, then.strftime("%b"), "" if then.year == now.year else " %d" % then.year, clock)


def value(got, digits: int = 6) -> str:
    if isinstance(got, bool):
        return "on" if got else "off"
    if isinstance(got, float):
        return "%.*g" % (digits, got)
    if isinstance(got, (tuple, list)):
        said = "(%s)" % ", ".join(value(v, digits) for v in got[:4]) if len(got) <= 4 else "%d values" % len(got)
    else:
        said = str(got) if str(got) != "" else "empty"
    return said if len(said) <= 80 else "\u2026" + said[-79:]


def _pair(change) -> tuple:
    before, after = change.before, change.after
    if change.kind == R.BOUND_TO:                   # a material goes by its name
        short = [W.name(str(v)) if v else v for v in (before, after)]
        if short[0] != short[1]:
            before, after = short
    said = [None if v is None or v == "" else value(v) for v in (before, after)]
    if said[0] is not None and said[0] == said[1]:  # they differ further on than was written
        said = [value(before, 17), value(after, 17)]
        if said[0] == said[1] and isinstance(before, str) and isinstance(after, str):      # cut off alike
            at = max(0, len(os.path.commonprefix([before, after])) - 20)
            said = [("\u2026" if at else "") + v[at:at + 58] + ("\u2026" if v[at + 58:] else "") for v in (before, after)]
    return said[0], said[1]


def _change(change) -> W.Item:
    what = change.setting or {R.BOUND_TO: "material", R.WIRED: "wiring"}.get(change.kind, "")
    before, after = _pair(change)
    if change.kind in (R.ADDED, R.GONE):
        said = "added" if change.kind == R.ADDED else "gone"
        said = "%s %s" % (what, said) if change.setting else said
    elif change.kind == R.MOVED:
        said = "moved"
    elif before is None and after is None:
        said = "%s changed" % (what or "something")
    elif before is None:
        said = "%s now %s (it had none)" % (what, after)
    elif after is None:
        said = "%s was %s, now none" % (what, before)
    else:
        said = "%s %s, now %s" % (what, before, after)
    return W.Item("%s: %s" % (change.path or "The shot", said.strip()), change.node)


def _many(change, n: int) -> str:
    n = format(n, ",")
    if change.kind == R.ADDED:
        return "%s were added" % n
    if change.kind == R.GONE:
        return "%s are gone" % n
    if change.kind == R.MOVED:
        return "%s moved" % n
    if change.kind == R.BOUND_TO:
        return "%s have another material" % n
    return "%s changes of %s" % (n, change.setting or "wiring")


def compare(diff, note: str = "", now: datetime | None = None) -> W.View:
    since = diff.name or "the marked look"
    stamp = " (%s)" % when(diff.marked, now) if diff.marked else ""
    n = len(diff.changes)
    cut = diff.stopped or not diff.finished
    found = W.count(n, "change") if n else "No change found"
    if cut:
        unread = [p for p, _why in diff.unread if p]
        missed = "%s %s read" % (W.listed(unread[:3]), "wasn't" if len(unread) == 1 else "weren't") if unread else "the rest of the shot wasn't read"
        headline = "%s%s in what I read since %s%s; %s." % ("Stopped. " if diff.stopped else "", found, since, stamp, missed)
    else:
        headline = "%s since %s%s%s." % (found, since, stamp, "" if n else " in what is compared")
    single, folds = [], []
    for rows in _by_kind(diff.changes, lambda c: (c.kind, c.setting)).values():
        if len(rows) <= FOLD_AT:
            single += map(_change, rows)
        else:
            folds.append(_fold(_many(rows[0], len(rows)), map(_change, rows)))
    more = [note] if note else []
    if diff.marked_frame != diff.frame:
        more.append("Marked at frame %g, read at frame %g." % (diff.marked_frame, diff.frame))
    if diff.marked_node and diff.node and diff.marked_node != diff.node:
        more.append("Marked from %s, read from %s." % (diff.marked_node, diff.node))
    unread, folded = _unread(diff.unread)
    left = [W.Item(W.cap("; ".join(diff.not_compared)) + ".")] if diff.not_compared else []
    if n:
        left.append(W.Item("SYNAPSE doesn't know which of these changed the picture."))
    left.append(W.Item(MAY_MISS))
    sections = [*([W.Section("Changed", tuple(single))] if single else []), *folds,
                *([W.Section("Not read", tuple(unread))] if unread else []), *([folded] if folded else []),
                *([W.Section("Not compared", tuple(left))] if left else [])]
    foot = "Read from %s, frame %g." % (diff.node or diff.source or "the scene", diff.frame)
    return W.View("shot", "What changed", headline, " ".join(more), None, (), None, "", tuple(sections), foot)


# -- marking, and the questions ---------------------------------------------------------------

def marked(reply) -> str:
    if reply.why:
        return "Nothing was marked. %s" % reply.why
    if reply.stopped or not reply.finished:
        return "%sthe read didn't finish, so nothing was marked." % ("Stopped: " if reply.stopped else "")
    said = "%s %s, at frame %g, read from %s." % ("Replaced the mark" if reply.replaced else "Marked this look as", reply.name,
                                                 reply.frame, reply.node or "the scene")
    if reply.file:
        said += " It is saved in %s." % reply.file
    return said + " Ask \u201c%s\u201d later." % ask_since(reply.name)


def no_mark() -> str:
    return "Nothing has been marked for this scene yet, so there is no earlier look to compare with."


def offer(name: str) -> str:
    return "%s\n\nMark the look as it is now, as %s?" % (no_mark(), name)


def not_there(asked: str) -> str:
    """No offer here: who asks for a name may mean something else than a mark."""
    return "There is no mark called %s, and no look has been marked for this scene yet. To mark one, type \u201cmark this look\u201d." % asked


def replacing(name: str, scene: str = "", other_shot: bool = False) -> str:
    """``scene`` is the file the old mark was made in, "" when that isn't known."""
    made = ""
    if scene:
        made = " It was made in %s%s." % (scene, ", which is another shot" if other_shot else "")
    elif other_shot:
        made = " It belongs to another shot."
    return "There is already a mark called %s.%s Replace it? The old one is lost." % (name, made)


def choose(options) -> str:
    return "Which render node?\n\n%s\n\nType its number or name." % "\n".join("%d. %s" % (i, o) for i, o in enumerate(options, 1))
