"""A dive answer in the panel's words. No Qt and no hou.

``story`` turns what ``synapse.dive`` found into one ``View``: the sentence that answers, the
steps, and what was not read. The card draws the View and ``text`` writes the same View out, so
what the artist copies, what the model reads next and what is on screen can't differ.
"""
from __future__ import annotations

import re
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import Any, Optional, Tuple

from synapse.dive import facts as F

UNTOUCHED = "nothing was changed"
SIGNED = "SYNAPSE · no model request"
SORTED = "SYNAPSE · sorted by your local model, answered from the scene"
NOTE = "(Read from the open scene by the panel. Later edits are not in it.)"
MOST_ROWS = 14
#: Lines under one heading. A node with thousands of readers would otherwise freeze the panel
#: drawing them, and fill the model's history with their names.
MOST_ITEMS = 50


def signed(values: dict) -> str:
    """Who answered. A question the local model sorted did take a model request."""
    return SORTED if values.get("sorted") else SIGNED


@dataclass(frozen=True)
class Color:
    low: Tuple[float, float, float]
    high: Optional[Tuple[float, float, float]] = None


@dataclass(frozen=True)
class Row:
    path: str
    name: str
    kind: str = ""                          # what the artist calls the node
    did: str = ""                           # "Made here", "Changed here"
    before: str = ""
    value: str = ""
    proof: str = ""
    setting: str = ""
    level: int = 0                          # network levels below the shallowest row
    hop: str = ""                           # how the line gets here from the row above
    origin: bool = False                    # the row the eye should land on
    hollow: bool = False                    # it could not be told
    locked: bool = False
    colors: Tuple[Optional[Color], Optional[Color]] = (None, None)      # before, after
    apart: bool = False                     # it does not come from the row above, so no line joins them
    titled: str = ""                        # what the pane calls ``setting``, when Houdini encoded its name


@dataclass(frozen=True)
class Item:
    text: str
    path: str = ""


@dataclass(frozen=True)
class Section:
    title: str
    items: Tuple[Item, ...]
    open: bool = True
    total: int = 0                          # how many there are, when not all of them are listed
    counted: bool = True                    # off: a closed list's title already says how many


@dataclass(frozen=True)
class View:
    kind: str                               # "trace", "why", "reach", "model" or "shot"
    asked: str
    headline: str
    more: str = ""                          # one more sentence, in plain sight
    move: Optional[Item] = None             # why: the artist's next move
    rows: Tuple[Row, ...] = ()
    stop: Optional[int] = None              # why: the line breaks after this row
    stop_says: str = ""
    sections: Tuple[Section, ...] = ()
    foot: str = ""
    named: Tuple[str, ...] = field(default=())
    read_as: str = ""                       # the question as it was understood, when it wasn't asked in set words


# -- small words ------------------------------------------------------------------------

def name(path: str) -> str:
    return path.rstrip("/").rpartition("/")[2] or path


def _parent(path: str) -> str:
    return path.rstrip("/").rpartition("/")[0]


def _depth(path: str) -> int:
    return max(path.strip("/").count("/"), 0)


def count(n: int, one: str, many: str = "") -> str:
    return "%s %s" % (format(n, ","), one if n == 1 else many or one + "s")


def listed(words) -> str:
    words = list(words)
    return words[0] if len(words) == 1 else "%s and %s" % (", ".join(words[:-1]), words[-1]) if words else ""


def cap(text: str) -> str:
    return text[:1].upper() + text[1:]


_NODE_PATH = re.compile(r"(?<![\w/.])/(?:obj|stage|mat|out|tasks|img|shop|ch)(?:/[\w.-]*\w)+")


#: What the parameter pane calls the settings of the answer that is being told: path -> label.
_LABELS: ContextVar[dict] = ContextVar("dive_labels", default={})


def setting(path: str) -> str:
    """A setting as an artist knows it. "xn__inputsexposure_vya" is how Houdini spells inputs:exposure in a
    parameter's name: the pane's label stands for it, or the word inside it when the label isn't known."""
    parm = name(path)
    spelled = re.fullmatch(r"xn__(?:inputs)?(\w+?)(?:_control)?_[a-z0-9]{2,8}", parm)
    if not spelled:
        return parm
    label = _LABELS.get().get(path, "")
    return label if label and label.lower() != spelled.group(1).lower() else spelled.group(1)


def _titled(path: str) -> str:
    return setting(path) if name(path).startswith("xn__") else ""


def shown(path: str) -> str:
    """A path to read. One that ends in an encoded name is told by its label."""
    return "%s on %s" % (setting(path), _parent(path)) if name(path).startswith("xn__") else path


def unspelled(text: str) -> str:
    """The text with no encoded name in it, and every other path whole."""
    return re.sub(r"/[\w./-]*/xn__\w+", lambda found: shown(found.group()), text)


def short(text: str, nodes=()) -> str:
    """Node paths as names. The whole path is on the row, and in the copied text. ``nodes`` are
    paths known to be nodes, so that a setting on one reads "input on pick_version"."""
    def said(found) -> str:
        path = found.group()
        home = _parent(path)
        if name(path).startswith("xn__") or path not in nodes and home in nodes:
            return "%s on %s" % (setting(path), name(home))
        return name(path)
    return re.sub(r"\binputs:", "", _NODE_PATH.sub(said, text))


def _number(text: str) -> Optional[float]:
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return None


def color(what: str, value: str) -> Optional[Color]:
    """The color, or the two ends of a range of colors, that ``value`` spells out."""
    last = re.split(r"[\s.:]+", what.lower())[-1] if what else ""
    if last not in ("cd", "color", "colour", "displaycolor", "diffuse", "tint", "basecolor", "base_color", "cs"):
        return None
    low, high = [], []
    for part in value.replace(" ...", "").split(", ")[:3]:
        ends = re.fullmatch(r"(?:[rgbxyz] )?(-?[\d.,e+-]+)(?: to (-?[\d.,e+-]+))?", part.strip())
        first = _number(ends.group(1)) if ends else None
        if first is None:
            return None
        last_one = _number(ends.group(2)) if ends.group(2) else first
        low.append(first)
        high.append(first if last_one is None else last_one)
    if len(low) != 3:
        return None
    return Color(tuple(low), None if low == high else tuple(high))


# -- trace ------------------------------------------------------------------------------

_DID = {F.CREATED: "Made here", F.CHANGED: "Changed here", F.REBUILT: "Rebuilt here", F.PASSED: "Passed on",
        F.OPAQUE: "Taken as one step", F.CANNOT_TELL: "Can't tell"}


def _what(answer) -> str:
    """"Cd on /obj/geo1/OUT" and "/lights/key exposure on /stage/OUT" without the node."""
    tail = " on " + answer.target
    return answer.asked[:-len(tail)] if answer.asked.endswith(tail) else answer.asked


def _inside(path: str, home: str) -> Tuple[str, ...]:
    """The networks between ``home`` and the node, outermost first."""
    rest = path[len(home):].strip("/") if home and path.startswith(home.rstrip("/") + "/") else ""
    return tuple(rest.split("/")[:-1]) if rest else ()


def _hop(step, above: str) -> str:
    """How the line gets from the row above, the later node, to this one."""
    into = _inside(step.path, _parent(above))
    how = {F.MERGE_LINK: "brought in by an Object Merge", F.IMPORT: "imported into the stage",
           F.REFERENCE: "read through a reference", F.FILE: "read from a file"}.get(step.via, "")
    if into:
        return "inside " + " \u203a ".join(into)
    if _parent(step.path) != _parent(above):
        if _parent(above).startswith(_parent(step.path)):
            return how or "back up in %s" % _parent(step.path)
        return "in %s%s" % (_parent(step.path), ", " + how if how else "")
    return how


def _step_row(step, what: str, above: str, base: int, *, origin=False) -> Row:
    return Row(step.path, name(step.path), step.label, _DID.get(step.did, ""), step.before, step.value, cap(unspelled(step.proof).replace("inputs:", "")), step.setting,
               max(step.depth - base, 0), _hop(step, above) if above else "", origin, step.did == F.CANNOT_TELL, step.locked,
               (color(what, step.before), color(what, step.value)), titled=_titled(step.setting))


def _where(path: str, target: str) -> str:
    """", inside hero_look, 3 levels down"."""
    into = _inside(path, _parent(target))
    if not into:
        return "" if _parent(path) == _parent(target) else ", in %s" % _parent(path)
    return ", inside %s, %s down" % (into[0], count(len(into), "level"))


def _known(step) -> str:
    """The node the artist put there. What makes the value can be a part inside it, as in a Color."""
    return step.placed or step.path


def trace(answer, stage: bool = False) -> View:
    what, end = _what(answer), name(answer.target)
    prim = re.match(r"(/[\w/.-]+)[ .](?:inputs:)?(.+)", what)
    own = what.startswith("/") and what.rpartition("/")[0] in {answer.target, answer.target.rpartition("/")[0]}    # a setting, not a value the node passes on
    if own:
        prim, stage, end = None, False, name(what.rpartition("/")[0])
    said = "%s on %s" % (setting(what) if own else what, end) if not prim else "%s on %s" % (prim.group(2), prim.group(1))
    steps, notes = list(answer.steps), list(answer.notes)
    tells = [s for s in steps if s.did in (F.CREATED, F.CHANGED, F.OPAQUE)]
    # On a stage the last node that writes a value decides it. In geometry the value has one maker,
    # and what follows changes it.
    decides = (tells[-1] if stage else answer.origin) if tells and steps[0].did != F.CANNOT_TELL else None
    more = ""
    if answer.state == F.NOT_FOUND:
        headline = "There is no %s." % said
        more, notes = (short(notes[0]), notes[1:]) if notes else ("", notes)
    elif answer.state == F.UNKNOWN and not steps:
        headline = "SYNAPSE can't tell where %s comes from." % said
    elif decides is None:
        first = steps[0] if steps else None
        headline = "Where %s comes from can't be told in full." % said
        if first is not None:
            more = "It was followed back to %s%s." % (name(first.path), _where(first.path, answer.target))
    elif own and decides.path == what.rpartition("/")[0]:
        headline = "%s is set on %s itself." % (setting(what), end)
        more = decides.proof
    elif own:
        headline = "%s comes from %s%s%s." % (said, "%s on " % setting(decides.setting) if decides.setting else "", name(decides.path), _where(decides.path, answer.target))
    elif answer.target in (decides.path, decides.placed):
        headline = "%s itself %s %s." % (end, "sets" if stage or decides.did == F.CHANGED else "makes", said if prim else what)
    elif stage:
        headline = "%s is set by %s%s." % (cap(said), name(_known(decides)), _where(_known(decides), answer.target))
        earlier = [n for n in (name(_known(s)) for s in tells[:-1]) if n != name(_known(decides))]
        if earlier:
            more = "%s set it first, and that no longer counts." % listed(dict.fromkeys(earlier))
    else:
        headline = "%s comes from %s%s." % (cap(said) if prim else said, name(_known(decides)), _where(_known(decides), answer.target))
        later = [name(_known(s)) for s in steps if s.did in (F.CHANGED, F.REBUILT) and s is not decides
                 and _known(s) != _known(decides)]
        if later:
            more = "%s change%s it after that." % (listed(dict.fromkeys(later)), "s" if len(set(later)) == 1 else "")
    if decides is not None and decides.placed and answer.state != F.NOT_FOUND:
        inner = "%s does it, %s down inside %s." % (name(decides.path), count(len(_inside(decides.path, _parent(decides.placed))), "level"),
                                                    name(decides.placed))
        more = "%s %s" % (inner, more) if more else inner
    rows = []
    if steps:
        base = min([_depth(answer.target), *(s.depth for s in steps)])
        above = answer.target
        if steps[-1].path != answer.target:
            sampled = any("values were compared, spread over" in n for n in answer.notes)
            told = "%s pass%s it on. No change was seen in the values compared." if sampled else "%s pass%s it on unchanged."
            passed = told % (count(answer.passed, "node"), "es" if answer.passed == 1 else "") if answer.passed else ""
            rows.append(Row(answer.target, end, "", "You asked here", proof=passed, level=_depth(answer.target) - base))
        for step in reversed(steps):
            rows.append(_step_row(step, what, above, base, origin=step is decides))
            above = step.path
    lost = [Item("%s sets %s" % (s.path, s.value) if s.value else s.path, s.path) for s in reversed(answer.loses)
            if not any(s.path == t.path and s.value == t.value for t in steps)]
    rows, _stop, gone = _fold(rows)
    return View("trace", answer.asked, headline, more, None, rows, None, "",
                _sections([_left_out(gone, "More on the way"), Section("Set there too, and does not count", tuple(lost))], answer.unread, notes),
                _foot(answer.frame, answer.looked), (answer.target,))


# -- why --------------------------------------------------------------------------------

def _not_checked(checks) -> Tuple[Item, ...]:
    """One line for each reason that was not looked at, those with one cause together."""
    groups: dict = {}
    for check in checks:
        thing = re.sub(r"^Not checked:\s*", "", check.says).rstrip(".")
        if check.proof and thing.endswith(check.proof.rstrip(".")):
            thing = thing[:-len(check.proof.rstrip("."))].rstrip(" .")
        groups.setdefault(check.proof, []).append((thing, check.path))
    out = []
    for proof, things in groups.items():
        words = "; ".join(thing for thing, _ in things if thing)
        out.append(Item(unspelled(" ".join(p for p in (cap(words) + "." if words else "", proof) if p)), things[0][1] if len(things) == 1 else ""))
    return tuple(out)


#: How a check says that it holds for some of what the node writes, and not for all of it.
_MAY_BE = "One thing may be the reason"
_NOT_ALL = "That isn't true of everything the node writes"


def _parts_of_why(answer) -> tuple:
    """What holds for a part of what the node writes, and the likeliest thing nobody could prove."""
    return ([c for c in answer.checks if c.state == F.RULED_OUT and _NOT_ALL in c.says],
            next((n for n in answer.notes if n.startswith(_MAY_BE)), ""))


def no_reason(answer) -> bool:
    """The reading ended without a reason, and without a likely one. A model may see what it missed."""
    return not answer.found and not any(_parts_of_why(answer))


def why(answer, stage: bool = False) -> View:
    found, notes = list(answer.found), list(answer.notes)
    known = {*answer.way, answer.output, *(_parent(p) for p in answer.way[:1])} - {answer.source if _is_setting(answer.source, answer.way) else ""}
    source, output = short(answer.source, known), name(answer.output) if answer.output else ""
    move, more, rows, stop = None, "", (), None
    partly, maybe = _parts_of_why(answer)
    notes = [n for n in notes if n != maybe]
    if answer.state == F.NOT_FOUND:
        headline = notes.pop(0) if notes else "%s isn't there." % answer.source
    elif found:
        headline = short(found[0].says, known)
        if found[0].fix:
            move = Item(short(found[0].fix, known), found[0].path)
        if answer.state != F.PROVEN:
            more = "That is not shown for every way from %s to %s." % (source, output) if output else ""
    elif answer.state == F.NEEDS_COOK and not maybe:
        headline = "This can't be told before Houdini cooks."
        more = "SYNAPSE found no sign of the reason in the settings, wires and flags it read."
    elif partly:
        headline = short(partly[0].says.split(_NOT_ALL)[0].strip(), known)
        more = "That isn't everything %s does, so it may not be the whole reason. Name the setting you changed to be sure." % setting(answer.source)
        notes = [n for n in notes if not n.startswith("Nothing that was looked at stops")]
    elif maybe:
        headline = short(maybe.partition(": ")[2], known)
        more = "That isn't proven to be the reason. What was not checked is below."
        pointed = next((c for c in answer.checks if c.says and maybe.endswith(c.says)), None)
        if answer.state == F.NEEDS_COOK:
            seen_in = short(pointed.proof, known) + " " if pointed is not None and pointed.proof and pointed.proof != pointed.says else ""
            more = "%sThis is the likeliest reason so far. It isn't confirmed, because Houdini has not cooked %s." % (
                seen_in, name(answer.would_cook[0]) if answer.would_cook else "this")
        if pointed is not None and pointed.fix:
            move = Item(short(pointed.fix, known), pointed.path)
    else:
        headline = "None of the reasons SYNAPSE looked at holds %s back." % setting(answer.source)
        more = "What was not checked is below. The reason may be there."
        notes = [n for n in notes if not n.startswith("Nothing that was looked at stops")]
    hidden = any(c.name == "object_off" and c.state != F.RULED_OUT for c in answer.checks)
    seen_there = "Looked at up to here" if hidden else "What you see"      # nobody sees the inside of a hidden object from above
    nodes = [p for p in answer.way if p != answer.source or len(answer.way) == 1 or not _is_setting(p, answer.way)]
    if nodes:
        base = min(_depth(p) for p in nodes)
        rows = tuple(Row(p, setting(p), did="You changed this" if i == 0 else "", level=_depth(p) - base,
                         hop=_way_hop(nodes[i - 1], p) if i else "") for i, p in enumerate(nodes))
        if found and answer.output:
            stop = next((i for i, p in enumerate(nodes) if found[0].path == p or found[0].path.startswith(p + "/")
                         and not any(q != p and found[0].path.startswith(q + "/") and q.startswith(p + "/") for q in nodes)), None)
            last = len(nodes) - 1 if stop is None else stop         # None: what stops it isn't on this way
            rows = tuple(rows[:last + 1])
            if nodes[last] != answer.output:
                rows += (Row(answer.output, output, did=seen_there, level=max(_depth(answer.output) - base, 0)),)
            rows = tuple(_marked(r, i == stop) for i, r in enumerate(rows))
        elif answer.output and nodes[-1] == answer.output:
            rows = (*rows[:-1], Row(answer.output, output, did=seen_there, level=rows[-1].level, hop=rows[-1].hop))
    seen = next((n for n in notes if n.startswith("The output is ")), "")
    if rows and rows[-1].did == "What you see" and seen:        # said on the step it is about
        notes.remove(seen)
        tail = short(seen, known).partition(", ")[2].rstrip(".")
        rows = (*rows[:-1], replace(rows[-1], proof=cap(tail) + "." if tail else ""))
    others = tuple(Item(short(c.says, known) + (" " + short(c.fix, known) if c.fix else ""), c.path) for c in found[1:])
    ruled = tuple(dict.fromkeys(Item(short(c.says, known), "") for c in answer.checks if c.state == F.RULED_OUT and c not in partly[:1]))
    left = _not_checked(answer.not_checked)
    rows, stop, gone = _fold(rows, stop)
    sections = _sections([Section("Also in the way", others), _left_out(gone, "More on the way")], answer.unread, notes)
    return View("why", answer.asked, headline, more, move, rows, stop, "It stops here" if stop is not None else "",
                (*sections, *(s for s in (Section("Ruled out", ruled, False), Section("Not checked", left, not found)) if s.items)),
                _foot(answer.frame), (answer.source,))


def _marked(row: Row, stops: bool) -> Row:
    return replace(row, origin=True) if stops else row


def _is_setting(path: str, way) -> bool:
    return len(way) > 1 and _parent(path) == way[1]


def _way_hop(before: str, path: str) -> str:
    into = _inside(path, _parent(before))
    if into:
        return "inside " + " \u203a ".join(into)
    if _parent(path) != _parent(before) and _parent(before).startswith(_parent(path)):
        return "back up in %s" % _parent(path)
    return "" if _parent(path) == _parent(before) else "in %s" % _parent(path)


# -- reach ------------------------------------------------------------------------------

def _off_too(n: int) -> str:
    return " %s more %s off." % (format(n, ","), "is" if n == 1 else "are") if n else ""


def reach(answer, stage: bool = False, setting_of: str = "") -> View:
    """``setting_of``: the node, when what was asked about is one of its settings.
    The headline counts what is in use. What is linked and off is counted apart."""
    steps, notes, more = list(answer.steps), list(answer.notes), ""
    said = "%s on %s" % (setting(answer.target), name(setting_of)) if setting_of else name(answer.target)
    # A limit was reached, so there may be more than what is counted here. A node's own name doesn't count.
    cut = any("limit" in why or "not listed" in why for why in (re.sub(r"/\S+", "", u.why) for u in answer.unread))
    least = "at least " if cut else ""
    if not steps:
        # Some code wasn't read, or doesn't say what it reads: "nothing" is only as wide as what was read.
        partly = cut or answer.state == F.PARTLY
        headline = "Nothing that Houdini links to %s was found%s." % (
            said, " in the part that was read" if partly else "")
        notes = [n for n in notes if not n.startswith("Nothing that Houdini links")]
    else:
        used = [s for s in steps if not s.off]
        nodes = list(dict.fromkeys(s.path for s in used))
        off = list(dict.fromkeys(s.path for s in steps if s.off and s.path not in nodes))
        settings = [s for s in steps if s.setting]
        if not used:
            links = count(len(steps), "link")
            # A greyed out setting may still count, so "nothing" isn't said for sure.
            maybe = any("may not be used now" in s.proof for s in steps)
            headline = "%s %s nothing as the scene stands. %s %s off." % (
                said, "may reach" if maybe else "reaches", links, "is" if len(steps) == 1 else "are")
        elif len(settings) == len(steps):
            headline = "%s drives %s%s on %s.%s" % (said, least, count(len(used), "setting"), count(len(nodes), "node"),
                                                    _off_too(len(steps) - len(used)))
        else:
            headline = "%s reaches %s%s.%s" % (said, least, count(len(nodes), "node"), _off_too(len(off)))
        first = [name(p) for p in nodes if _parent(p) == _parent(answer.target)][:1]
        # "First, and on to" is only said of one line: each step reached from the one before it.
        chain = all(s.source == (steps[i - 1].path if i else answer.target) for i, s in enumerate(steps))
        direct = sum(s.source == answer.target for s in used)
        if off:
            pass
        elif first and len(nodes) > 1 and not settings and chain:
            more = "It goes into %s first, and on to %s." % (first[0], name(nodes[-1]))
        elif direct > 1 and not settings:
            more = "%s%s of them take it straight from %s." % (least.capitalize(), format(direct, ","), name(answer.target))
    # A reader that is off was read, and its own row says that it is off.
    unread = [u for u in answer.unread if not (u.why.endswith(("so it isn't used now", "so it may not be used now")) and any(s.off and u.why in s.proof for s in steps))]
    rows, rest = [], []
    if steps:
        base = min([_depth(answer.target), *(s.depth for s in steps)])
        rows.append(Row(setting_of or answer.target, said, did="You asked here", level=_depth(answer.target) - base, origin=True))
        before = answer.target
        for i, step in enumerate(steps):
            apart = bool(step.source) and step.source != before
            hop = " \u00b7 ".join(p for p in ("from %s" % name(step.source) if apart else "", _reach_hop(step, before)) if p)
            row = Row(step.path, name(step.path), step.label, "", "", step.value, short(step.proof), step.setting,
                      max(step.depth - base, 0), hop, False, step.did == F.CANNOT_TELL, step.locked, apart=apart, titled=_titled(step.setting))
            if len(rows) <= MOST_ROWS:
                rows.append(row)
                before = step.path
            else:
                rest.append(Item("%s. %s" % (step.path, step.proof), step.path))
    return View("reach", answer.asked, headline, more, None, tuple(rows), None, "",
                _sections([Section("More it reaches", tuple(rest), False)], unread, notes),
                _foot(answer.frame, answer.looked), (answer.target,))


#: About one node, named or pointed at, and nothing after it: "everything except OUT" isn't.
_MAY_IT_GO = re.compile(r"^(?!.*\b(?:which|what|every\w*|all|any\w*|except|but|nodes|ones|things|stuff|them|these|those)\b).*\b(?:safe|ok|okay|fine|alright) to (?:just )?"
                        r"(?:delete|remove|kill|bin|get rid of) (?!.*\b(?:or|and)\b)(?:the |this |my |that )?\S+(?: \w+){0,2}(?: (?:in|inside) (?:the |my )?\S+)?\W*$", re.I)


def may_it_go(view: View, answer, line: str) -> View:
    """"Is it safe to delete this?" asks for a yes or a no first. A yes is never given: what was read can only
    show a reason against it."""
    if view.kind != "reach" or not _MAY_IT_GO.search(line):
        return view
    used = list(dict.fromkeys(s.path for s in answer.steps if not s.off and s.did != F.CANNOT_TELL))
    near = [p for p in used if any(s.path == p and s.source in ("", answer.target) for s in answer.steps)] or used
    if used:
        others = len(used) - 1
        first = "No, %s %s on it." % (name(near[0]) + (" and %s" % count(others, "other node") if others else ""), "depend" if others else "depends")
    elif answer.steps:
        first = "Not proven safe. What was found doesn't use it now, and may on another frame or setting."
    else:
        first = "Not proven safe."
    return replace(view, headline="%s %s" % (first, view.headline))


def _reach_hop(step, before: str) -> str:
    into = _inside(step.path, _parent(before))
    return "inside " + " \u203a ".join(into) if into else (
        "in %s" % _parent(step.path) if _parent(step.path) != _parent(before) and not _parent(before).startswith(_parent(step.path)) else "")


# -- who --------------------------------------------------------------------------------

_HELD = {"synapse_holds": "Still holds", "changed_since": "Changed since",
         "unchecked_record": "Can't be checked here", "cannot_tell": "Can't tell"}


def who(answer) -> View:
    """``synapse.touched.read``'s answer: its first sentence, a row for each setting, then what isn't known."""
    first, stop, rest = answer.says.partition(". ")
    rows = tuple(Row(r.path, name(r.path), r.label, _HELD.get(r.verdict, ""), r.old, r.new, cap(r.when) + "." if r.when else "",
                     hollow=r.verdict in ("unchecked_record", "cannot_tell")) for r in answer.rows)
    rows, _stop, gone = _fold(rows)
    own = [Section("Feeding this", (Item(answer.upstream),) if answer.upstream else ()), _left_out(gone, "More settings")]
    unknown = Section("Not known", tuple(Item(text) for text in answer.unknown))
    return View("who", answer.path, first + "." if stop else first, rest, None, rows, None, "",
                _sections([*own, unknown], (), ()), _foot(None), (answer.path,))


# -- what every answer ends with ---------------------------------------------------------

def _cut(section: Section) -> Section:
    more = len(section.items) - MOST_ITEMS
    if more <= 0:
        return section
    return replace(section, items=(*section.items[:MOST_ITEMS], Item("%s more are not listed here." % format(more, ","))),
                   total=len(section.items))


def _fold(rows, stop: Optional[int] = None):
    """``(rows, stop, left out)`` for a line too long to draw: its two ends, the step that is the
    answer and the one that stops it stay."""
    if len(rows) <= MOST_ROWS + 1:
        return tuple(rows), stop, ()
    keep = {*range(MOST_ROWS // 2), *range(len(rows) - MOST_ROWS // 2, len(rows))}
    keep |= {i for i, row in enumerate(rows) if row.origin} | ({stop, stop + 1} if stop is not None else set())
    out, gone, skipped = [], [], 0
    for i, row in enumerate(rows):
        if i not in keep:
            gone.append(row)
            skipped += 1
            continue
        if skipped:
            said = "%s not drawn here" % count(skipped, "node")
            row, skipped = replace(row, hop=" \u00b7 ".join(p for p in (said, row.hop) if p)), 0
        out.append(row)
        if i == stop:
            at = len(out) - 1
    return tuple(out), at if stop is not None else None, tuple(gone)


def _left_out(gone, title: str) -> Section:
    return Section(title, tuple(Item(". ".join(p for p in (r.path, r.did, r.proof.rstrip(".")) if p) + ".", r.path)
                                for r in gone), False)


def _sections(own, unread, notes) -> Tuple[Section, ...]:
    out = [s for s in own if s.items]
    if unread:
        out.append(Section("Not read", tuple(Item("%s: %s" % (shown(u.path), unspelled(u.why).rstrip(".")) + ".", u.path) for u in unread)))
    if notes:
        out.append(Section("Good to know", tuple(Item(short(n)) for n in notes)))
    return tuple(_cut(s) for s in out)


def _foot(frame, looked: int = 0) -> str:
    parts = ["Frame %g" % frame] if frame is not None else []
    if looked:
        parts.append("%s read" % count(looked, "node"))
    parts.append(UNTOUCHED)
    return " · ".join(parts)


_KINDS = {"trace": trace, "why": why}


def story(kind: str, answer: Any, stage: bool = False, setting_of: str = "") -> View:
    token = _LABELS.set(dict(getattr(answer, "labels", ())))
    try:
        return _story(kind, answer, stage, setting_of)
    finally:
        _LABELS.reset(token)


def _story(kind: str, answer: Any, stage: bool, setting_of: str) -> View:
    if kind == "model":
        from synapse.panel import dive_model_words
        return dive_model_words.story(answer)
    if kind == "who":
        return who(answer)
    return reach(answer, stage, setting_of) if kind == "reach" else _KINDS[kind](answer, stage)


# -- the same, written out ----------------------------------------------------------------

def _row_text(row: Row) -> str:
    head = row.path + (" (%s)" % row.kind if row.kind else "")
    bits = [row.did.lower() if row.did else "", _value_text(row), "inside a locked asset" if row.locked else "",
            ("setting %s (%s)" % (row.titled, row.setting) if row.titled else "setting %s" % row.setting) if row.setting else "", row.proof.rstrip(".")]
    said = "; ".join(b for b in bits if b)
    return "  " * row.level + "- " + head + (": " + said if said else "")


def _value_text(row: Row) -> str:
    if row.before and row.value and row.before != row.value:
        return "%s \u2192 %s" % (row.before, row.value)
    return row.value


def text(view: View) -> str:
    """The card as plain text, with every path whole."""
    out = [view.read_as, view.headline] if view.read_as else [view.headline]
    if view.more:
        out.append(view.more)
    if view.kind == "model":
        from synapse.panel import dive_model_words
        out += dive_model_words.table_text(view)
    if view.move:
        out.append("Next: %s%s" % (view.move.text, " (%s)" % view.move.path if view.move.path else ""))
    if view.rows:
        out.append("")
        for i, row in enumerate(view.rows):
            out.append(_row_text(row))
            if i == view.stop:
                out.append("  " * row.level + "  %s." % view.stop_says)
    for section in view.sections:
        out += ["", section.title + ":"]
        out += ["- " + item.text + (" (%s)" % item.path if item.path and item.path not in item.text else "") for item in section.items]
    return "\n".join([*out, "", view.foot])


def row_says(row: Row, stops: str = "") -> str:
    """One row for a screen reader."""
    bits = [row.name, row.kind, row.hop, row.did, ("from %s to %s" % (row.before, row.value) if row.before and row.before != row.value else row.value),
            "inside a locked asset" if row.locked else "", row.proof, stops]
    return ". ".join(b.rstrip(".") for b in bits if b) + "."
