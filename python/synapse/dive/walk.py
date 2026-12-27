"""How to get around a Houdini scene without changing it and without cooking it.

``trace``, ``reach`` and ``why`` ask everything about a node's surroundings here. No function
cooks: each one reads wires, parameters and flags. The one thing done to the scene is loading
the inside of a locked asset that Houdini hasn't loaded yet, with undo off.

``hou`` can be passed to every function that needs it; left out, it is imported.

Reading within limits
    Meter(budget)               clock and counters for one question. ``look(node)`` before reading a
                                node, ``values(n)`` before comparing n numbers, ``each(items)`` around a
                                long list. All raise OverBudget.
                                ``skip(path, why)`` writes down a place that was not read.

What was asked about
    find(thing, hou)            Asked: the node and the settings behind a node, a parameter, a
                                parameter tuple or the path of any of them

What feeds a node
    inputs(node)                [Feed] one per wire, the real source node and its output, seen
                                through network dots and through a subnet's own inputs
    links(node, hou)            [Link] nodes it names in its parameters (Object Merge, SOP Import,
                                Fetch, references), with the parameter that names each
    readers(node, output=None)  [Feed] the other way: the nodes this one is wired into

What is inside
    is_container(node)          a subnet or asset that makes its result with nodes inside it
    children(node, hou)         its nodes, the unloaded ones loaded first
    result(node, output, hou)   Result: the inner node that makes output N, or why that's unclear
    made_result(node, hou)      the way back out: the containers this node makes a result of
    locked(node)                inside a locked asset: can be seen, not edited

Places taken as one step
    span(end)                   Block that a Block End closes: its begin nodes and what is between
    block_around(node)          the innermost Block a node sits in, or None
    simulation(node)            "" or what kind of simulation boundary the node is

State
    cooked(node)                True when Houdini holds a result it would not have to work out again
    bypassed(node)              its bypass flag
    time_dependent(node)        changes over frames, or None before it has cooked
    chosen_input(node)          Choice: the input a switch's parameter picks. Confirm it with data
    is_added(parm)              a slider somebody added to the node
    entry_off(parm)             the toggle that turns this parameter's entry off, or None
    works_alone(parm)           its value needs nothing but the frame, so reading it cooks nothing
    readable(parm)              that, or its node is up to date. ``ask`` gives no value for any other
    greyed(parm, done)          greyed out now, with ``Meter.refreshed`` as ``done``; hidden() the same
    disk(node)                  Disk: whether it plays a file and leaves what is wired in alone
    parms_at(node, path)        the setting, or the parts of it, that a path names
    holder(parm)                Held: the parameter that really holds the value, through channel
                                references, and whether an expression, keys or a CHOP drive it
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import Any, List, Optional, Tuple

from .facts import IMPORT, MERGE_LINK, REFERENCE, Budget, Unread

_log = logging.getLogger(__name__)
_HOPS = 200                     # dots and nested subnet inputs followed for one wire


# ------------------------------------------------------------------ limits


class OverBudget(Exception):
    """The question reached its limit. What was found up to here still holds."""


class CookStopped(OverBudget):
    """A cook the artist said yes to didn't finish, and Houdini names no error: Esc ends one like that."""


class Meter:
    """One question's clock and counters, on top of a facts.Budget. ``refreshed``: the nodes whose greyed out
    settings were brought up to date, once for the whole question."""

    def __init__(self, budget: Optional[Budget] = None, clock=time.perf_counter):
        self.budget = budget if budget is not None else Budget()
        self._clock = clock
        self._start = clock()
        self.refreshed: set = set()

    @property
    def seconds(self) -> float:
        return self._clock() - self._start

    @property
    def late(self) -> bool:
        """Whether the time is up, or somebody ended the question. For loops that would rather stop than raise."""
        return self.seconds > self.budget.seconds

    def look(self, node: Any = None) -> None:
        self.budget.used_nodes += 1
        if self.budget.used_nodes > self.budget.nodes:
            raise OverBudget(f"more than {self.budget.nodes:,} nodes")
        self.tick()

    def values(self, count: int) -> None:
        """Asked before the numbers are read, so a huge attribute is never half compared."""
        if self.budget.used_values + count > self.budget.values:
            raise OverBudget(f"more than {self.budget.values:,} numbers to compare")
        self.budget.used_values += count
        self.tick()

    def tick(self) -> None:
        allowed = self.budget.seconds
        if self.seconds > allowed:          # below 0: somebody ended the question
            raise OverBudget("it was ended early" if allowed < 0 else f"longer than {allowed:g} seconds")

    def each(self, items: Any, every: int = 200) -> Any:
        """The same items, with a look at the clock before the first and then every so many. For anything a
        scene can hold a hundred thousand of."""
        for count, item in enumerate(items):
            if not count % every:
                self.tick()
            yield item

    def skip(self, path: str, why: str) -> None:
        entry = Unread(path, why)
        if entry not in self.budget.unread:
            self.budget.unread.append(entry)


# ------------------------------------------------------------------ small safe reads


def _hou(hou=None):
    if hou is not None:
        return hou
    import hou as real  # noqa: PLC0415 -- only inside Houdini
    return real


# needsToCook() is True on a cooked and displayed material library, and was False once a node below it had
# cooked (both measured, 22.0.508). So a clean node that reads it vouches for it.
ALWAYS_DIRTY = frozenset(("materiallibrary",))

#: What a LOP can only tell about its stage, or by running a menu's or a rule's script, which may ask for the stage.
_FROM_THE_STAGE = frozenset(("updateParmStates", "lastModifiedPrims", "menuItems", "menuLabels", "isTimeDependent", "errors",
                             "warnings"))


def _node_of(thing: Any) -> Any:
    return thing if hasattr(thing, "needsToCook") else ask(thing, "node")


def _composes(thing: Any) -> bool:
    """Whether asking this could make Houdini compose a stage it doesn't hold yet. That cooks the network and marks
    the scene as unsaved (seen in a window, 22.0.508). A network of LOPs stands for the one it displays."""
    node = _node_of(thing)
    if node is not None and category(node) != "Lop" and ask(ask(node, "childTypeCategory"), "name") == "Lop":
        node = ask(node, "displayNode")
    return node is not None and category(node) == "Lop" and not cooked(node) and not held_below(node)


def _runs_a_menu(thing: Any) -> bool:
    """Whether a script makes this setting's menu, as beside most values in Solaris. It may look at the stage."""
    return bool(str(ask(ask(thing, "parmTemplate"), "itemGeneratorScript", "") or "").strip())


def _typed_choice(parm: Any) -> Optional[str]:
    """What such a menu is set to, without running it. None when only the menu, or an expression, could say."""
    text = ask(parm, "rawValue") if works_alone(parm) else None
    return text if isinstance(text, str) and not text.isdigit() and not re.search(r"[$`(]", text) else None


def held_below(node: Any) -> bool:
    """A Material Library can say that it needs to cook when it doesn't (measured, 22.0.508). It gives what it holds
    when a node right below it is up to date."""
    return type_name(node) in ALWAYS_DIRTY and any(cooked(f.node) for f in readers(node))


# On Assign Material, eval() of these ended the Houdini process on a big scene (22.0.368, see
# server/handlers_node.py). No except clause catches that, so only their typed text is read.
_ENDS_HOUDINI = re.compile(r"(?:matspecpath|bindname)\d*")


def ask(thing: Any, method: str, default: Any = None, *args: Any) -> Any:
    """``thing.method(*args)``, or ``default`` when it has no such method or Houdini refuses. A setting's
    value is only asked for when working it out can't cook anything: see ``readable``. Where ``default``
    could be taken for a value, pass None and say it wasn't read."""
    fn = getattr(thing, method, None)
    if not callable(fn) or method.startswith("eval") and not readable(thing) or \
            method in _FROM_THE_STAGE and _composes(thing):
        return default
    if method.startswith("eval") and _ENDS_HOUDINI.fullmatch(str(ask(thing, "name", ""))):
        text = ask(thing, "unexpandedString")
        return text if isinstance(text, str) and method == "evalAsString" and not set("$`") & set(text) else default
    if method == "isTimeDependent" and not args and not cooked(_node_of(thing)):
        return default                  # it cooks a node that is out of date (SideFX's page on hou.OpNode)
    if method.startswith("eval") and _runs_a_menu(thing) and _composes(thing):
        text = _typed_choice(thing) if method == "evalAsString" else None
        return default if text is None else text
    if method == "keyframes" and not _keys_are_plain(thing):
        return _keys_as_text(thing, default)
    try:
        if method == "isExpressionSet" and _BY_HAND.fullmatch(str(thing.expression())):
            return False                    # Houdini holds a key set by hand as an expression too: "bezier()"
        return fn(*args)
    except Exception:  # noqa: BLE001 -- hou raises many kinds; the caller says "not read"
        _log.debug("walk: %s unread", method, exc_info=True)
        return default


class _KeyText:
    """The one expression a setting holds, read as text."""

    def __init__(self, text: str, language: Any):
        self._text, self._language = text, language

    def isExpressionSet(self) -> bool:  # noqa: N802 -- hou.BaseKeyframe's names
        return True

    def expression(self) -> str:
        return self._text

    def expressionLanguage(self) -> Any:  # noqa: N802
        return self._language


_BY_HAND = re.compile(r"\s*(?:bezier|linear|qlinear|cubic|constant|spline|ease|easein|easeout|easep|easeinp|easeoutp|quintic|vmatch\w*|match\w*)\(\)\s*")


def _keys_are_plain(parm: Any) -> bool:
    """Whether keyframes() has nothing to work out that could cook. It evaluates a setting's expression
    (docs/SCENE_RECIPES.md), and Solaris nodes come with expressions that ask the stage."""
    node = ask(parm, "node")
    if node is None or cooked(node) and not _composes(node):
        return True
    text = ask(parm, "expression")          # for one key alone: "Parameter must have exactly one keyframe"
    if isinstance(text, str):
        return _BY_HAND.fullmatch(text) is not None
    if isinstance(ask(parm, "unexpandedString"), str):
        return True                         # typed text
    # A number, a menu's word, a button's nothing. Of several keys rawValue() gives the text of one: "bezier()" is a
    # key set by hand. Another can still hold an expression that cooks, and nothing but keyframes() shows it.
    raw = str(ask(parm, "rawValue", "("))
    return re.fullmatch(r"[\w .+-]*", raw) is not None or _BY_HAND.fullmatch(raw) is not None


def _keys_as_text(parm: Any, default: Any) -> Any:
    text = ask(parm, "expression")
    return (_KeyText(text, ask(parm, "expressionLanguage", "")),) if isinstance(text, str) else default


@dataclass(frozen=True)
class Asked:
    name: str                           # the path, as given
    node: Any = None                    # None: nothing is there
    parms: Tuple[Any, ...] = ()         # the setting, one entry per component; () for a whole node


def find(thing: Any, hou: Any) -> Asked:
    """What a question is about. Every question of the dive takes a node, a parameter, a parameter
    tuple, or a path to one."""
    if isinstance(thing, str):
        name = thing.strip()
        name = name.rstrip("/") or name
        node = ask(hou, "node", None, name) if name else None
        if node is not None:
            return Asked(name, node)
        one = ask(hou, "parm", None, name) if name else None
        parms = (one,) if one is not None else tuple(ask(hou, "parmTuple", None, name) or ()) if name else ()
        return Asked(name, parms[0].node() if parms else None, parms)
    if callable(getattr(thing, "children", None)):
        return Asked(thing.path(), thing)
    if callable(getattr(thing, "evalAsString", None)):
        return Asked(thing.path(), thing.node(), (thing,))
    return Asked(f"{thing.node().path()}/{thing.name()}", thing.node(), tuple(thing))


def same(a: Any, b: Any) -> bool:
    """Whether two hou nodes are one node. hou hands out a new object for each call."""
    if a is None or b is None:
        return a is b
    return a.path() == b.path()


def type_name(node: Any) -> str:
    """The type without namespace version, as "attribcreate" for "attribcreate::2.0"."""
    name = node.type().name()
    parts = name.split("::")
    if len(parts) > 1 and parts[-1].replace(".", "").isdigit():
        parts = parts[:-1]
    return "::".join(parts)


def category(node: Any) -> str:
    """"Sop", "Lop", "Object", "Dop" ..."""
    return ask(ask(node, "type"), "category") and node.type().category().name() or ""


def label(node: Any) -> str:
    return ask(node.type(), "description") or type_name(node)


# ------------------------------------------------------------------ wires


@dataclass(frozen=True)
class Feed:
    """One wire. ``node`` is where the data really comes from (or, from ``readers``, the node
    that really receives it); None when the wire ends at a subnet input nothing is plugged into."""
    index: int                          # the input number on the receiving node
    node: Any
    output: int = 0                     # the source's output number
    through: Tuple[str, ...] = ()       # dots and subnets it passes on the way


@dataclass(frozen=True)
class Link:
    """A node named by a parameter."""
    node: Any
    parm: str                           # the parameter's name, "" when it isn't known which
    via: str = REFERENCE                # MERGE_LINK, IMPORT or REFERENCE


def _kind(item: Any) -> str:
    if item is None:
        return ""
    if callable(getattr(item, "type", None)) and callable(getattr(item, "inputConnections", None)):
        return "node"
    if callable(getattr(item, "isPinned", None)):
        return "dot"
    if callable(getattr(item, "number", None)):
        return "subnet input"
    return ""


def _wires(node: Any) -> list:
    return sorted(ask(node, "inputConnections", ()) or (), key=lambda c: c.inputIndex())


def _slot(indirect: Any) -> Optional[int]:
    """Which input of its subnet an indirect input stands for: its place in the subnet's list."""
    for i, item in enumerate(ask(indirect.parent(), "indirectInputs", ()) or ()):
        if item.path() == indirect.path():
            return i
    return ask(indirect, "number")


def _output_of(wire: Any) -> int:
    """The output number of whatever the wire leaves."""
    number = ask(wire, "inputItemOutputIndex")
    return int((ask(wire, "outputIndex", 0) if number is None else number) or 0)


def _source(wire: Any) -> Tuple[Any, int, Tuple[str, ...]]:
    """(real source node or None, its output, what the wire passes)."""
    item = ask(wire, "inputItem")
    output = _output_of(wire)
    if item is None:
        item = ask(wire, "inputNode") or ask(wire, "subnetIndirectInput")
    through: List[str] = []
    for _ in range(_HOPS):
        kind = _kind(item)
        if kind == "node":
            return item, output, tuple(through)
        if not kind:
            return None, 0, tuple(through)
        through.append(item.path())
        if kind == "dot":
            above = ask(item, "inputConnections", ()) or ()
            if above:
                item, output = above[0].inputItem(), _output_of(above[0])
            else:
                item, output = ask(item, "inputItem"), int(ask(item, "inputItemOutputIndex", 0) or 0)
            continue
        subnet, slot = item.parent(), _slot(item)
        outer = next((c for c in _wires(subnet) if c.inputIndex() == slot), None)
        if outer is None:
            return None, 0, tuple(through)
        item, output = outer.inputItem(), _output_of(outer)
    return None, 0, tuple(through)


def inputs(node: Any) -> List[Feed]:
    """What is wired into ``node``, in input order. An empty input has no entry; a wire from a
    subnet input with nothing plugged in has an entry with no node."""
    found = []
    for wire in _wires(node):
        source, output, through = _source(wire)
        found.append(Feed(wire.inputIndex(), source, output, through))
    return found


def readers(node: Any, output: Optional[int] = None) -> List[Feed]:
    """The nodes ``node`` is wired into, through dots, into subnets that use the wire inside,
    and out of the subnet it is the result of. A subnet that takes the wire is listed too."""
    found: List[Feed] = []
    seen = set()

    def follow(item: Any, out: Optional[int], through: Tuple[str, ...], hops: int) -> None:
        if hops > _HOPS:
            return
        for wire in ask(item, "outputConnections", ()) or ():
            if out is not None and _kind(item) == "node" and _output_of(wire) != out:
                continue
            target = wire.outputItem()
            kind = _kind(target)
            if kind == "dot":
                follow(target, None, through + (target.path(),), hops + 1)
                continue
            if kind != "node":
                continue
            key = (target.path(), wire.inputIndex())
            if key in seen:
                continue
            seen.add(key)
            found.append(Feed(wire.inputIndex(), target, _output_of(wire), through))
            slots = ask(target, "indirectInputs", ()) or ()
            if wire.inputIndex() < len(slots):
                follow(slots[wire.inputIndex()], None, through + (target.path(),), hops + 1)

    follow(node, output, (), 0)
    return found


# ------------------------------------------------------------------ nodes named by parameters


_NAMED = {                              # (kind of network, type): [(parameter pattern, on/off, via)]
    ("Sop", "object_merge"): (("objpath#", "enable#", MERGE_LINK),),
    ("Sop", "dopimport"): (("doppath", None, IMPORT),),
    ("Sop", "dopimportfield"): (("doppath", None, IMPORT),),
    ("Sop", "dopimportrecords"): (("doppath", None, IMPORT),),
    ("Sop", "dopio"): (("doppath", None, IMPORT),),
    ("Sop", "lopimport"): (("loppath", None, IMPORT),),
    ("Lop", "sopimport"): (("soppath", None, IMPORT),),
    ("Lop", "fetch"): (("loppath", None, IMPORT),),
}
_COUNT = {"objpath#": "numobj"}


def _numbered(node: Any, pattern: str) -> List[str]:
    if "#" not in pattern:
        return [""]
    return [str(i + 1) for i in range(int(ask(node.parm(_COUNT[pattern]), "eval") or 0))]


def _as_written(parm: Any) -> str:
    """The text of an expression that was not worked out, in the backquotes Houdini marks one with."""
    return "`%s`" % str(ask(parm, "expression", "") or ask(parm, "unexpandedString", "") or "an expression").replace("`", "").strip()


def named_by(node: Any, pattern: str, gate: Optional[str], via: str) -> Tuple[List[Link], List[str]]:
    """(the links a path parameter makes, the texts in it that lead to no node). The text is
    taken as Houdini works it out: relative paths and expressions are resolved from the node. An
    expression that could cook is not worked out, and counts as a text that leads to no node."""
    found, missing = [], []
    counter = node.parm(_COUNT[pattern]) if pattern in _COUNT else None
    if counter is not None and not readable(counter):
        missing.append(_as_written(counter))
    for n in _numbered(node, pattern):
        parm = node.parm(pattern.replace("#", n))
        if parm is None or (gate and not ask(node.parm(gate.replace("#", n)), "eval", 1)):
            continue
        if not readable(parm):
            missing.append(_as_written(parm))
            continue
        text = str(ask(parm, "evalAsString", "") or "").strip()
        for token in text.split():
            target = ask(node, "node", None, token[3:] if token.startswith("op:") else token)
            if target is None:
                missing.append(token)
            else:
                found.append(Link(target, parm.name(), via))
    return found, missing


def imports(node: Any) -> Tuple[List[Link], List[str]]:
    """The links that carry data into ``node`` when nothing is wired: Object Merge, SOP Import,
    LOP Import, Fetch, DOP Import. (links in order, paths that lead nowhere or are patterns)."""
    found: List[Link] = []
    missing: List[str] = []
    for pattern, gate, via in _NAMED.get((category(node), type_name(node)), ()):
        links_, gone = named_by(node, pattern, gate, via)
        found += links_
        missing += gone
    return found, missing


def links(node: Any, hou=None, blind: Optional[list] = None, skip: Tuple[str, ...] = ()) -> List[Link]:
    """Every node ``node`` names in a parameter or an expression, data links first. ``blind``
    collects {"path", "why"} for names that are only known when an expression runs. ``skip`` names
    settings that aren't looked at. Expressions are read as text where running them could cook."""
    from ..sims import smart_cache  # noqa: PLC0415 -- the product's best reader of links

    found, _missing = imports(node)
    seen = {link.node.path() for link in found}
    others, _gone = smart_cache._authored_links(node, _hou(hou), blind=blind, skip=skip,
                                                 keys_of=lambda parm: ask(parm, "keyframes"))
    for other in others:
        if other.path() not in seen:
            seen.add(other.path())
            found.append(Link(other, "", REFERENCE))
    return found


# ------------------------------------------------------------------ insides


@dataclass(frozen=True)
class Result:
    """The inner node that makes a container's output. ``node`` is None when it can't be told."""
    node: Any
    output: int = 0
    why: str = ""
    others: Tuple[Any, ...] = ()        # other nodes it could be, when the flags disagree


def _load(node: Any, hou: Any) -> None:
    """Load the inside of a locked asset Houdini has put off loading. Undo is off meanwhile."""
    if not ask(node, "isDelayedDefinition", False):
        return
    disabler = getattr(getattr(hou, "undos", None), "disabler", None)
    try:
        if callable(disabler):
            with disabler():
                node.syncDelayedDefinition()
        else:
            node.syncDelayedDefinition()
    except Exception:  # noqa: BLE001 -- children() still lists what it can
        _log.debug("walk: inside not loaded", exc_info=True)


def children(node: Any, hou=None) -> list:
    """The nodes one level inside ``node``, loaded first when it is a locked asset."""
    if ask(node, "isDelayedDefinition", False):
        _load(node, _hou(hou))
    return list(ask(node, "children", ()) or ())


def is_container(node: Any, hou=None) -> bool:
    """Whether ``node`` makes its result with nodes of its own kind inside it. An object holding
    SOPs is one too; a SOP-level DOP network is not, its result is a simulation."""
    if simulation(node):
        return False
    kids = children(node, hou)
    if not kids:
        return False
    mine = category(node)
    kinds = {category(k) for k in kids}
    return ("Sop" if mine == "Object" else mine) in kinds


def locked(node: Any) -> bool:
    """Whether ``node`` sits inside a locked asset and so can't be edited."""
    return bool(ask(node, "isInsideLockedHDA", False)) and \
        not ask(node, "isEditableInsideLockedHDA", False)


def placed(node: Any) -> str:
    """The node an artist put there, when ``node`` is a part inside a locked asset: a Color is one, and what makes
    the color sits in it. "" for a node that isn't inside one."""
    at = node
    while at is not None and locked(at):
        at = ask(at, "parent")
    return at.path() if at is not None and not same(at, node) else ""


def result(node: Any, output: int = 0, hou=None) -> Result:
    """The node inside ``node`` that makes output ``output``: the Output node with that number,
    or without Output nodes the one with the display flag. For an object, the display flag."""
    kids = children(node, hou)
    outs = [k for k in kids if type_name(k) == "output"]
    if category(node) == "Object" or not outs:
        if output:
            return Result(None, why=f"which inner node makes output {output + 1} could not be read")
        shown, rendered = ask(node, "displayNode"), ask(node, "renderNode")
        shown = shown or rendered
        if shown is None:
            return Result(None, why="no inner node has the display flag")
        if rendered is not None and not same(shown, rendered):
            return Result(shown, others=(rendered,),
                          why="the display flag and the render flag are on different nodes")
        return Result(shown)
    numbers = [0 if k.parm("outputidx") is None else ask(k.parm("outputidx"), "eval") for k in outs]
    if None in numbers:
        return Result(None, why=f"the number of {outs[numbers.index(None)].path()} could not be read")
    hits = [k for k, number in zip(outs, numbers) if int(number) == output]
    if len(hits) != 1:
        return Result(None, why=("no" if not hits else "more than one")
                      + f" Output node inside has number {output}")
    return Result(hits[0])


def made_result(node: Any, hou=None) -> List[Tuple[Any, int]]:
    """[(container, output)] when ``node`` is what a subnet, an asset or an object gives out: there its
    data goes on, though no wire says so."""
    home = ask(node, "parent")
    if home is None or category(home) not in ("Sop", "Lop", "Object") or \
            category(home) == "Object" and category(node) != "Sop":
        return []
    numbered = node.parm("outputidx") if type_name(node) == "output" else None
    output = 0 if numbered is None else ask(numbered, "eval")
    if output is None:                          # which output it is can't be told, so neither where it goes on
        return []
    output = int(output)
    made = result(home, output if category(home) != "Object" else 0, hou)
    return [(home, output)] if made.node is not None and any(same(n, node) for n in (made.node, *made.others)) else []


# ------------------------------------------------------------------ loops, compiled blocks, simulations


@dataclass(frozen=True)
class Block:
    """A for-each loop or a compiled block, taken as one step."""
    kind: str                           # "for-each loop" or "compiled block"
    end: Any
    begins: Tuple[Any, ...]
    inside: Tuple[str, ...]             # paths of the nodes between, ends included
    feeds: Tuple[Feed, ...]             # what comes into the block from outside
    whole: bool = True                  # False: too big, or a begin node that names no block


_ENDS = {"block_end": ("for-each loop", "block_begin"),
         "compile_end": ("compiled block", "compile_begin")}
_BEGINS = {"block_begin": "block_end", "compile_begin": "compile_end"}
_SIM_TYPES = {
    "dopnet": "a simulation", "dopimport": "a simulation", "dopimportfield": "a simulation",
    "dopimportrecords": "a simulation", "dopio": "a simulation", "solver": "a solver",
    "invoke": "a compiled block it calls by name",
}


def block_kind(node: Any) -> str:
    """"for-each loop", "compiled block" when ``node`` is the end of one, or ""."""
    if category(node) == "Sop" and type_name(node) in _ENDS:
        return _ENDS[type_name(node)][0]
    if (category(node), type_name(node)) in (("Sop", "foreach"), ("Lop", "foreach")):
        return "for-each loop"
    return ""


def _belongs(begin: Any, end: Any) -> Optional[bool]:
    """Whether a begin node names ``end`` as its block, None when it names nothing that exists."""
    text = str(ask(begin.parm("blockpath"), "evalAsString", "") or "").strip()
    target = ask(begin, "node", None, text) if text else None
    return None if target is None else same(target, end)


def span(end: Any, limit: int = 2000, meter: Optional[Meter] = None) -> Optional[Block]:
    """The block ``end`` closes, found by following the wires up to its begin nodes. A node wired
    into the block without a begin node, as a box merged in on every pass, is outside: it doesn't
    depend on the pass. Its wire counts as one more way in. Out of time, it isn't whole."""
    if category(end) != "Sop" or type_name(end) not in _ENDS:
        return None
    kind, begin_type = _ENDS[type_name(end)]
    begins: dict = {}
    above: dict = {}                    # path -> its feeds, for every node met on the way up
    nodes = {end.path(): end}
    whole, todo = True, [end]
    while todo:
        node = todo.pop()
        path = node.path()
        if path in above:
            continue
        if len(above) >= limit or meter is not None and meter.late:
            whole = False
            break
        above[path] = [f for f in inputs(node) if f.node is not None]
        nodes[path] = node
        if type_name(node) == begin_type:
            mine = _belongs(node, end)
            if mine is None:            # it names no block: count it as this one's and say so
                mine, whole = True, False
            if mine:
                begins[path] = node
                continue
        todo += [f.node for f in above[path]]
    # Inside: what depends on a begin node. Grown until nothing is added.
    inside = set(begins) | {end.path()}
    grew = True
    while grew:
        grew = False
        for path, feeds_ in above.items():
            if path not in inside and any(f.node.path() in inside for f in feeds_):
                inside.add(path)
                grew = True
    feeds = [f for path in begins for f in above[path]]
    feeds += [f for path in sorted(inside - set(begins)) for f in above.get(path, ())
              if f.node.path() not in inside]
    return Block(kind, end, tuple(begins[p] for p in sorted(begins)), tuple(sorted(inside)),
                 tuple(feeds), whole)


def block_around(node: Any, limit: int = 2000, meter: Optional[Meter] = None) -> Optional[Block]:
    """The innermost loop or compiled block ``node`` sits in, in its own network. The end node
    is outside: what it gives is the finished result. Raises OverBudget when ``meter`` runs out."""
    if category(node) != "Sop":
        return None
    home = ask(node, "parent")
    seen, best = {node.path()}, None
    todo = [f.node for f in readers(node)]
    if type_name(node) in _BEGINS:      # a begin node may have lost its wires but names its end
        text = str(ask(node.parm("blockpath"), "evalAsString", "") or "")
        named = ask(node, "node", None, text) if text else None
        if named is not None:
            todo.append(named)
    while todo and len(seen) < limit:
        down = todo.pop()
        if down is None or down.path() in seen or not same(ask(down, "parent"), home):
            continue
        seen.add(down.path())
        if meter is not None:
            meter.tick()
        if type_name(down) in _ENDS:
            block = span(down, limit, meter)
            if node.path() in block.inside and (best is None or len(block.inside) < len(best.inside)):
                best = block
        todo += [f.node for f in readers(down)]
    return best


def simulation(node: Any) -> str:
    """"" or what kind of boundary: past it, a value is the outcome of earlier frames and can't
    be followed node by node. An asset with a solver inside is not one itself: go down into it."""
    if category(node) == "Dop":
        return "a simulation"
    if category(node) in ("Sop", "Lop", "Object"):
        return _SIM_TYPES.get(type_name(node), "")
    return ""


# ------------------------------------------------------------------ state


def cooked(node: Any) -> bool:
    """Whether Houdini holds the node's result for this frame, so reading it works out nothing
    new. Unreadable counts as not cooked: asking first is the safe side."""
    return ask(node, "needsToCook", True) is False


def failure(node: Any) -> str:
    """Houdini's message from a cook that failed, or "". Asked only where that works out nothing: errors()
    runs an expression that has changed."""
    if not all(works_alone(p) for p in ask(node, "parms", ()) or ()):
        return ""
    return next((" ".join(str(e).split())[:240] for e in ask(node, "errors", ()) or () if str(e).strip()), "")


def work_out(node: Any, meter: Meter) -> str:
    """Cook a SOP or a LOP the artist said yes to. Why it gave nothing, or ""."""
    try:
        made, error = node.geometry() if category(node) == "Sop" else node.stage(), None
    except Exception as exc:  # noqa: BLE001 -- hou.OperationFailed and its kin: the reason is the answer
        _log.debug("dive: %s could not be cooked", node.path(), exc_info=True)
        made, error = None, exc
    return "" if made is not None else no_result(node, meter, error)


def no_result(node: Any, meter: Meter, error: Any = None) -> str:
    """Why a node that was read gave nothing. Raises CookStopped when Esc is what ended the cook."""
    said = failure(node)
    ended = type(error).__name__ == "OperationInterrupted" or re.search(r"\b(?:interrupted|cancell?ed)\b", f"{said} {error or ''}", re.I)
    if meter.budget.cook and (ended or not said and error is None):
        meter.budget.cook_stopped = node.path()
        raise CookStopped(f"the cook of {node.path()} was stopped before it finished")
    if said or error is not None:
        lines = said or next(iter(str(error).strip().splitlines()), "") or type(error).__name__
        return f"it has an error: {lines[:160]}"
    return "it gives nothing, and Houdini names no error on it. A cook that was stopped with Esc leaves a node like that"


def menu(parm: Any, what: str = "menuItems") -> Tuple[str, ...]:
    """The names in a menu, or with "menuLabels" the words shown for them. Taken from the setting's template where
    no script makes them, which works out nothing. () when they couldn't be read."""
    listed = () if _runs_a_menu(parm) else ask(ask(parm, "parmTemplate"), what, ())
    return tuple(listed or ask(parm, what, ()) or ())


def token(parm: Any) -> str:
    """A menu's choice by its name. Some menus are kept as whole numbers, as Class on a Color node, and
    those read as "2" (measured, 22.0.508); the menu itself says which name that is."""
    text = str(ask(parm, "evalAsString", "") or "") if parm is not None else ""
    if text.isdigit():
        names = menu(parm)
        if text not in names and int(text) < len(names):
            return str(names[int(text)])
    return text


def bypassed(node: Any) -> bool:
    return bool(ask(node, "isBypassed", False))


def time_dependent(node: Any) -> Optional[bool]:
    """Whether the result changes over frames. On a node that isn't up to date that is what its last cook showed;
    None when it never cooked, since finding out would cook it."""
    if not cooked(node):
        return ask(node, "isTimeDependent", None, True) if ask(node, "cookCount", 0) else None
    return ask(node, "isTimeDependent")


@dataclass(frozen=True)
class Choice:
    """The input a switch takes, as its parameter reads now. Never proof by itself."""
    index: Optional[int]                # None: it can't be told from the parameter
    parm: str = ""
    why: str = ""


_NTH = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")


def nth(index: int) -> str:
    """The input with this number in words. Houdini counts from 0 and people from 1, so a bare number misleads."""
    return _NTH[index] if 0 <= index < len(_NTH) else f"number {index + 1}, counted from 1,"


def titled(parm: Any) -> str:
    """The name a setting shows in the parameter pane."""
    return str(ask(ask(parm, "parmTemplate"), "label", "") or ask(parm, "name", ""))


_ENCODED = re.compile(r"/[\w./-]*/xn__\w+")


def labels(hou: Any, *said: Any) -> Tuple[Tuple[str, str], ...]:
    """(path, label) of every setting in an answer whose name is one Houdini encoded, as xn__inputsexposure_vya.
    ``said``: the answer's texts, steps, checks and the rest."""
    found = {}
    for thing in said:
        parts = [thing] if isinstance(thing, str) else [v for one in thing for v in ([one] if isinstance(one, str) else vars(one).values())]
        for path in dict.fromkeys(p for text in parts if isinstance(text, str) for p in _ENCODED.findall(text)):
            if path not in found:
                parm = ask(hou, "parm", None, path) or ask(hou, "parmTuple", None, path)
                label = titled(parm) if parm is not None else ""
                if label and not label.startswith("xn__"):
                    found[path] = label
    return tuple(found.items())


def is_added(parm: Any) -> bool:
    """A slider somebody added. Houdini made the node without it, so only what reads it can use it, or a
    renderer that knows its name."""
    return ask(parm, "isSpare", False) is True


def entry_off(parm: Any) -> Any:
    """The toggle "enable2" when it is off and ``parm`` belongs to the same entry, as objpath2. Else None."""
    number = re.search(r"\d+$", ask(parm, "name", "") or "")
    toggle = ask(ask(parm, "node"), "parm", None, f"enable{number.group()}") if number else None
    if toggle is None or toggle.path() == parm.path():
        return None
    value = ask(toggle, "eval")
    return toggle if value is not None and not value else None


_OWN_VARIABLE = re.compile(r"\$(?:F|FF|T|FPS|FSTART|FEND|RFSTART|RFEND|NFRAMES|PI|E)\b")
_OWN_TIME = re.compile(r"\bhou\.(?:frame|intFrame|time|fps)\(\s*\)")
_OWN_WORDS = {"abs", "ceil", "floor", "round", "rint", "trunc", "int", "float", "frac", "min", "max", "clamp", "fit", "fit01",
              "fit10", "fit11", "pow", "sqrt", "exp", "log", "sin", "cos", "tan", "sign", "rand", "if", "else", "and",
              "or", "not", "return",
              # how a value goes from one key to the next
              "bezier", "linear", "qlinear", "cubic", "constant", "spline", "ease", "easein", "easeout", "easep",
              "easeinp", "easeoutp", "quintic", "match", "matchin", "matchout", "vmatch", "vmatchin", "vmatchout"}
_ONE_READ = re.compile(r"""\bch[sif]?\(\s*(["'])([^"'`$]+)\1\s*\)""")


def untouched(parm: Any) -> bool:
    """Whether a setting is as its node came. Expressions are compared as text, so none is worked out."""
    return bool(ask(parm, "isAtDefault", False, True, True))


def works_alone(parm: Any, follow: bool = True, deep: int = 8) -> bool:
    """Whether the parameter's value is typed, keyed, or worked out from numbers and the frame alone.
    Reading it then cooks nothing, and nothing upstream can be behind it. ``follow``: it may read
    other parameters of that kind too."""
    if deep < 1 or ask(parm, "overrideTrack") is not None or ask(parm, "isOverrideTrackActive", False):
        return False
    keys = ask(parm, "keyframes")
    if keys is None:
        return False
    if not keys:
        text = ask(parm, "unexpandedString", "")
        return not (isinstance(text, str) and "`" in text)
    for key in keys:
        if not ask(key, "isExpressionSet", False):
            continue
        text = str(ask(key, "expression", "") or "")
        for _quote, path in _ONE_READ.findall(text):
            others = parms_at(ask(parm, "node"), path) if follow else []
            if not others or not all(works_alone(p, True, deep - 1) for p in others):
                return False
        if not _own_words_only(_ONE_READ.sub(" ", text), text):
            return False
    return True


def _own_words_only(text: str, whole: Optional[str] = None) -> bool:
    """Whether an expression is made of numbers, the frame and plain functions alone."""
    rest = _OWN_VARIABLE.sub(" ", _OWN_TIME.sub(" ", text))
    rest = re.sub(r"(?<![\w.])(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?(?!\w)", " ", rest)
    return bool((text if whole is None else whole).strip()) and set(re.findall(r"[A-Za-z_]\w*", rest)) <= _OWN_WORDS and \
        not re.search(r"[^\w\s+\-*/%^()<>=!&|,?:;{}]|\d", re.sub(r"[A-Za-z_]\w*", " ", rest))


def readable(setting: Any) -> bool:
    """Whether a parameter or a whole tuple can be worked out without cooking: nothing but the frame and
    typed numbers is behind it, or its node is up to date. An expression such as npoints("../x") or a piece
    of Python cooks what it asks, so on a node that has yet to cook it stays unread."""
    parts = list(setting) if hasattr(setting, "__len__") else [setting]
    node = ask(parts[0], "node") if parts else None
    return all(works_alone(p) for p in parts) or node is not None and cooked(node)


def refresh(node: Any, done: set) -> bool:
    """Bring up to date what a node greys out and hides: Houdini works that out when a pane shows the node or
    when it is asked to. Once for each node of a question; ``done`` remembers. False when that could cook,
    because a rule may look at a setting with an expression."""
    path = node.path()
    if path not in done:
        if not cooked(node) and (category(node) == "Lop" or
                                 not all(works_alone(p) for p in ask(node, "parms", ()) or ())):
            return False
        ask(node, "updateParmStates")
        done.add(path)
    return True


def greyed(parm: Any, done: set) -> Optional[bool]:
    """Whether the setting is greyed out now. None: that can't be told without cooking."""
    return bool(ask(parm, "isDisabled", False)) if refresh(parm.node(), done) else None


def hidden(parm: Any, done: set) -> Optional[bool]:
    """Whether the pane leaves the setting out now. None: that can't be told without cooking."""
    return bool(ask(parm, "isHidden", False)) if refresh(parm.node(), done) else None


def chosen_input(node: Any) -> Optional[Choice]:
    """For a switch, the input its parameter picks; None for any other node. A parameter driven
    by an expression is worked out only when the switch is already cooked or the expression needs
    nothing but the frame, because any other could cook nodes."""
    if type_name(node) == "switchif":
        return Choice(None, why="its tests decide, and they are not read here")
    if type_name(node) != "switch" or category(node) not in ("Sop", "Lop"):
        return None
    parm = node.parm("input")
    by_name = node.parm("chooseinputbyname")
    if parm is None or (by_name is not None and str(ask(by_name, "evalAsString")) not in ("off", "0")):
        return Choice(None, why="it picks its input by name" if parm is None or readable(by_name) else
                      "whether it picks its input by name could not be read")
    if holder(parm).driven and not cooked(node) and not works_alone(parm):
        return Choice(None, parm.path(), "an expression picks the input, and it has not cooked")
    index = ask(parm, "eval")
    if index is None:
        return Choice(None, parm.path(), "its input number could not be read")
    index = int(index)
    wired = [f.index for f in inputs(node)]
    if category(node) == "Sop" and wired:   # past the last one, a SOP switch takes the last
        index = min(max(index, 0), max(wired))
    return Choice(index, parm.path())


@dataclass(frozen=True)
class Disk:
    """Whether a node gives what is in a file. ``on`` True: what is wired into it is not looked at,
    so nothing above it is part of what comes out. None: that can't be told, and ``why`` says so."""
    on: Optional[bool] = False
    parm: str = ""                      # the setting that turns it on, as a path
    file: str = ""                      # the file, when the node names it
    held: str = ""                      # the setting that names the file
    why: str = ""

    @property
    def says(self) -> str:
        return f"It is read from the file {self.file}." if self.file else "It is read from a file on disk."

    def notes(self, node: Any, wired: Any) -> List[str]:
        """What to know when a value comes from here. ``wired`` is the node on its input, or None."""
        told = ["What made it before the file was saved is not in this scene."]
        if wired is not None:
            told.append(f"{wired.path()} is wired into {node.path()}, which doesn't look at it while it reads from disk. "
                        "The file may have been saved from there, and a change there won't show.")
        return told


# Caches whose "Load from Disk" replaces everything they give. Other nodes have the same toggle for
# a part of what they do, and for those it can't be told what still comes from the input.
_WHOLE_CACHES = {("Sop", n) for n in ("filecache", "dopio", "rbdio", "vellumio", "kinefx::characterio")} | {
    ("Lop", "filecache")}
_LOADS = ("loadfromdisk", "fascialoadfromdisk", "loadsampledfromdisk")


def _named_file(node: Any, constructed: bool) -> Tuple[str, str]:
    """(the file a cache plays, the setting that names it)."""
    names = ("sopoutput", "lopoutput", "basename", "file") if constructed else ("file", "sopoutput", "lopoutput")
    held = next((p for p in (node.parm(n) for n in (("basename", "file") if constructed else ("file",)))
                 if p is not None), None)
    for name in names:
        text = str(ask(node.parm(name), "evalAsString", "") or "").strip()
        if text and "`" not in text and "chs(" not in text:     # an expression nobody worked out is no file
            return text, held.path() if held is not None else ""
    return "", held.path() if held is not None else ""


def disk(node: Any) -> Disk:
    """Reads the node's own load-from-disk setting. A bypassed node plays nothing: ask that first."""
    kind = (category(node), type_name(node))
    if kind == ("Sop", "file"):
        mode, parm = str(ask(node.parm("filemode"), "evalAsString", "")), node.parm("file")
        named = (node.parm("filemode").path() if node.parm("filemode") is not None else "",
                 str(ask(parm, "evalAsString", "") or ""), parm.path() if parm is not None else "")
        if mode in ("read", "write", "none"):
            return Disk(mode == "read", *named)
        return Disk(None, *named, why=f"it is set to Automatic, so it can read {named[1] or 'a file'} in place of what "
                                      "comes in" if mode == "auto" else "its file mode could not be read")
    if kind[0] not in ("Sop", "Lop"):
        return Disk()
    gate = next((p for p in map(node.parm, _LOADS) if p is not None), None)
    if gate is None:
        return Disk()
    value = ask(gate, "eval")
    if value is not None and not value:
        return Disk(False, gate.path())
    method = node.parm("filemethod")
    file, held = _named_file(node, str(ask(method, "evalAsString", "")) in ("constructed", "0"))
    if method is not None and not readable(method):
        file = ""                               # it names one of two settings, and which one can't be told
    if value is None:
        return Disk(None, gate.path(), file, held, "whether it loads from disk could not be read")
    if kind in _WHOLE_CACHES:
        return Disk(True, gate.path(), file, held)
    return Disk(None, gate.path(), file, held, "it loads from disk, and whether all it gives is in the file can't be told")


@dataclass(frozen=True)
class Held:
    parm: Any                           # where the value is typed, or the last one that could be followed
    driven: str = ""                    # "" a typed value; else "an expression", "keyframes", "a CHOP"
    through: Tuple[str, ...] = ()       # parameters passed on the way, the asked one first


# A whole expression that is one channel read and nothing else, so the value is the other
# parameter's own: ch("../x"), chs("/obj/a/b"), hou.ch("..."). ch("../x")*2 is not one.
_PLAIN_CH = re.compile(r"""^\s*(?:hou\.)?ch[sif]?\(\s*(["'])([^"'`$]+)\1\s*\)\s*$""")


def parms_at(node: Any, path: str) -> List[Any]:
    """The setting at ``path`` as seen from ``node``, or all the parts of a whole one: "../tint/color"
    is colorr, colorg and colorb."""
    one = ask(node, "parm", None, path)
    if one is not None:
        return [one]
    where, _, name = path.rpartition("/")
    home = ask(node, "node", None, where or "/") if "/" in path else node
    return [p for p in ask(home, "parmTuple", None, name) or () if p is not None]


def _pointed_at(parm: Any, text: str) -> Any:
    hit = _PLAIN_CH.match(text or "")
    if not hit:
        return None
    node = ask(parm, "node")
    return ask(node, "parm", None, hit.group(2)) or None


def holder(parm: Any) -> Held:
    """The parameter that really holds ``parm``'s value. Plain channel references are followed to
    their end; any other expression stays where it is and is called what it is."""
    through: List[str] = []
    for _ in range(32):
        if ask(parm, "overrideTrack") is not None or ask(parm, "isOverrideTrackActive", False):
            return Held(parm, "a CHOP", tuple(through))
        keys = ask(parm, "keyframes")
        if keys is None:
            return Held(parm, "an expression", tuple(through))
        if len(keys) > 1 or (keys and not ask(keys[0], "isExpressionSet", False)):
            return Held(parm, "keyframes", tuple(through))
        if keys:
            driven, text = "an expression", str(ask(keys[0], "expression", "") or "")
        else:
            text = ask(parm, "unexpandedString", "")
            if not isinstance(text, str) or "`" not in text:
                return Held(parm, "", tuple(through))
            driven, text = "an expression", text.strip()
            text = text[1:-1] if text.count("`") == 2 and text[0] == text[-1] == "`" else ""
        target = _pointed_at(parm, text)
        if target is None or target.path() == parm.path() or target.path() in through:
            return Held(parm, driven, tuple(through))
        through.append(parm.path())
        parm = target
    return Held(parm, "an expression", tuple(through))
