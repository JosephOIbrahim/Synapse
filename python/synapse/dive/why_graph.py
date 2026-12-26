"""Reads the network above the output into ``Ways``: which hops exist and what stands on them.

It starts at the output and goes up through every wire, named node, parameter reference and
subnet. A hop is BLOCKED only for something read from the scene that Houdini always honours: a
bypass flag, locked geometry, a switch's number, a load-from-disk toggle. Anything less certain is
UNSURE. Code and paths worked out at run time make a place blind, and a blind place can never
support "this doesn't feed the output".
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Set, Tuple

from . import code_refs, walk
from .facts import FOUND, NOT_CHECKED, Check
from .measured import MEANS, READ
from .walk import ask
from .why_checks import found, lead, not_checked
from .why_data import compare, held_geometry
from .why_ways import BLOCKED, OPEN, UNSURE, Ways

_PY_NODE = re.compile(r"\.node\s*\(\s*([\"'])([^\"']*)\1\s*\)")
_PY_HARMLESS = re.compile(r"\bhou\.(?:pwd\s*\(\s*\)|frame\s*\(\s*\)|time\s*\(\s*\)|fps\s*\(\s*\)|intFrame\s*\(\s*\)|"
                          r"Vector[234]|Matrix[34]|Quaternion|Color|attribType[.\w]*|attribData[.\w]*|primType[.\w]*)")
_PY_READS = re.compile(r"\bhou\.|\.(?:nodes?|parent|glob|recursiveGlob|children|item|items)\s*\(|"
                       r"\bimport\s+hou\w+|\bexec\s*\(|\beval\s*\(")
# A quoted piece joined to another in an expression that calls something: maybe half a path.
_PIECED = re.compile(r"\w\s*\(.*(?:[\"']\s*\+|\+\s*[\"'])", re.S)
#: opinputpath("..", 1): what is wired into the subnet, read without a wire. The node's own inputs (".") are followed as wires.
_BY_INPUT = re.compile(r"\bopinputpath\s*\((?!\s*[\"']\.[\"'])")
_ROPS = ("usdrender_rop", "usdrender", "karma", "rop_geometry", "geometry", "usd_rop", "usd", "fetch")


def shipped(node: Any) -> bool:
    """A locked asset that came with Houdini: taken whole. Its wires and settings count as read."""
    from ..sims import smart_cache  # noqa: PLC0415

    definition = ask(ask(node, "type"), "definition")
    if definition is None or not ask(node, "isLockedHDA", False):
        return False
    return smart_cache._under_hfs(str(ask(definition, "libraryFilePath", "") or ""))


def flag(node: Any, method: str) -> Optional[bool]:
    """A node's flag. False when this kind of node has none, None when Houdini wouldn't say."""
    if not callable(getattr(node, method, None)):
        return False
    value = ask(node, method)
    return None if value is None else bool(value)


def standing_on(node: Any) -> Tuple[str, Optional[Check]]:
    """What the node itself does to everything it makes: ("", None), ("frozen", check),
    ("bypass", check), or ("maybe", check) when a flag could not be read."""
    path = node.path()
    frozen, bypassed = flag(node, "isHardLocked"), flag(node, "isBypassed")
    for name, value, what in (("frozen", frozen, "locked geometry"), ("bypass", bypassed, "bypass")):
        if value is None:
            why = f"The {what} flag of {path} could not be read."
            return "maybe", Check(name, NOT_CHECKED, why, path, why)
    if frozen:
        return "frozen", found(
            "frozen", f"The geometry of {path} is locked, so it keeps showing what it held when it was locked.",
            path, f"The lock flag is on at {path}.", f"Unlock {path} to let new results through.", ground="W02")
    if bypassed:
        return "bypass", found(
            "bypass", f"{path} is bypassed, so it does nothing.", path, f"The bypass flag is on at {path}.",
            f"Turn the bypass flag off on {path}.", ground="W01")
    return "", None


class Reader:
    """Builds the ways above one output. ``focus`` is the path of the changed node, so the inside
    of an asset is read when the change is in there."""

    def __init__(self, hou: Any, meter: walk.Meter, focus: str):
        self.hou, self.meter, self.focus = hou, meter, focus
        self.ways = Ways()
        self.nodes: Dict[str, Any] = {}             # visited, by path
        self.entered: Set[str] = set()              # containers read from inside
        self.space: Dict[str, Set[str]] = {}        # object -> nodes that take its transform along
        self._outputs: Set[Tuple[str, int]] = set()
        self._used: Set[str] = set()                # subnet input items something inside reads
        self._wired: List[Tuple[str, str, str, int]] = []   # source, container, input item, index
        self._parms: Set[str] = set()

    # -- the walk ---------------------------------------------------------------------------------

    def read(self, output: Any) -> None:
        """Every hop above ``output``. Over the limits, ``ways.cut_short`` says which one."""
        todo = [(output, 0)]
        try:
            while todo:
                node, out = todo.pop()
                if (node.path(), out) in self._outputs:
                    continue
                self._outputs.add((node.path(), out))
                if node.path() not in self.nodes:
                    self.meter.look(node)
                    self.nodes[node.path()] = node
                    todo += self._around(node)
                todo += self._inside(node, out)
            self._unused_inputs()
        except walk.OverBudget as limit:
            self.ways.cut_short = str(limit)

    def _blind(self, node: Any, why: str) -> None:
        self.ways.blind.setdefault(node.path(), why)
        self.meter.skip(node.path(), why)

    def _around(self, node: Any) -> list:
        """Wires and names of one node."""
        path, more = node.path(), []
        state, stop = self._own(node)
        feeds = [f for f in walk.inputs(node) if f.node is not None]
        for feed in walk.inputs(node):
            self._used.update(feed.through)
        inner = self._goes_inside(node) and state != "bypass"
        first = min((f.index for f in feeds), default=0)
        for feed in self.meter.each(feeds, 20):
            up = feed.node.path()
            more.append((feed.node, feed.output))
            if inner:
                item = self._input_item(node, feed.index)
                self._wired.append((up, path, item, feed.index))
                continue
            self.ways.add(up, path, *self._wire(node, feed.index, first, state, stop))
        gate = self._gate(state, stop)
        more += self._names(node, gate)
        more += self._settings(node, gate if not inner else (OPEN, None))
        return more

    def _wire(self, node, index, first, state, stop) -> Tuple[str, Optional[Check]]:
        path = node.path()
        if state == "frozen":
            return BLOCKED, stop
        if state == "bypass":
            if index == 0:
                return OPEN, None
            if first != 0:
                return UNSURE, None
            return BLOCKED, found(
                "bypass", f"{path} is bypassed and passes on its first input only. This comes in on its "
                f"{walk.nth(index)} input.", path, f"The bypass flag is on at {path}.", f"Turn the bypass flag off on {path}.",
                ground="W01")
        if state == "maybe":
            return UNSURE, stop
        if walk.type_name(node) == "stash" and walk.category(node) == "Sop":
            if ask(node.parm("useinputwhenempty"), "eval", 1) == 0:
                return BLOCKED, found("frozen", f"{path} is a Stash. It gives out its stored copy and not what comes in.",
                                      path, f"{path} only takes what comes in when you press Stash Input.",
                                      f"Press Stash Input on {path} to store the new result, or bypass it.",
                                      ground="T20")
            why = f"{path} is a Stash. It holds a stored copy, and whether that or its input comes out can't be told."
            return UNSURE, Check("frozen", NOT_CHECKED, why, path, why, f"Stash again at {path}, or bypass it.")
        disk = walk.disk(node)
        if disk.on:
            return BLOCKED, self._from_disk(node, disk)
        if disk.on is None:
            why = f"Whether {path} plays files or the live network could not be read."
            return UNSURE, Check("disk", NOT_CHECKED, why, path, why)
        choice = walk.chosen_input(node)
        if choice is not None:
            return self._switch(node, index, choice)
        if walk.type_name(node) == "null" and node.parm("copyinput") is not None and not ask(node.parm("copyinput"), "eval"):
            return UNSURE, None
        return OPEN, None

    def _switch(self, node, index, choice) -> Tuple[str, Optional[Check]]:
        path = node.path()
        wired = {f.index for f in walk.inputs(node)}
        if choice.index is None or choice.index not in wired:
            why = choice.why or "its number points at an input with nothing wired in"
            seen = self._shown_by(node, index)
            if seen is not None:
                return BLOCKED, found(
                    "switch", f"{path} shows its {walk.nth(seen)} input{self._when(True)}. This comes in on its "
                    f"{walk.nth(index)} input.", path, f"What comes out is what comes in on the {walk.nth(seen)} input, "
                    "and not what comes in here.", f"{path} decides which input is used. Change its settings to see "
                    "this branch.", ground=READ)
            return UNSURE, Check("switch", NOT_CHECKED, f"{path} chooses between inputs, but {why}.", path, why)
        if choice.index == index:
            return OPEN, None
        held = walk.holder(node.parm("input"))
        return BLOCKED, found(
            "switch", f"{path} shows its {walk.nth(choice.index)} input{self._when(held.driven)}. This comes in on its "
            f"{walk.nth(index)} input.", path, f"{choice.parm} is {choice.index}, and 0 is the first input.",
            f"Set {walk.titled(held.parm)} on {held.parm.node().path()} to {index} to see this branch. "
            f"{index} picks the {walk.nth(index)} input."
            if not held.driven else self._decides(held), ground=MEANS)

    @staticmethod
    def _decides(held: walk.Held) -> str:
        """What to change when the number of a switch isn't typed."""
        path = held.parm.path()
        keys = ask(held.parm, "keyframes", ()) or ()
        text = str(ask(keys[0], "expression", "") or "") if len(keys) == 1 else ""
        said = f"{path} decides, by {held.driven}" + (f": {text[:80]}." if text and held.driven == "an expression" else ".")
        return f"{said} Change what it follows, or type a number there."

    def _when(self, driven: Any) -> str:
        return f" on frame {self._frame()}" if driven else ""

    def _shown_by(self, node: Any, index: int) -> Optional[int]:
        """The other input a SOP switch gives out, told from the held geometry alone: the output is equal
        to that one and differs from this one. None when that can't be told."""
        out = held_geometry(node) if walk.category(node) == "Sop" else None
        feeds = {f.index: f for f in walk.inputs(node) if f.node is not None and not f.output}
        mine = held_geometry(feeds[index].node) if index in feeds else None
        if out is None or mine is None:
            return None
        differs = compare(mine, out, self.meter)
        if not (differs.changed or differs.shape):
            return None
        for other, feed in sorted(feeds.items()):
            held = held_geometry(feed.node) if other != index else None
            if held is not None and compare(held, out, self.meter).none:
                return other
        return None

    @staticmethod
    def _from_disk(node, disk: walk.Disk) -> Check:
        path = node.path()
        return found(
            "disk", f"{path} plays files from disk, so nothing changed above it comes through.", path,
            f"{disk.parm} is set to read from disk" + (f", from {disk.file}." if disk.file else "."),
            f"Cache again at {path}, or turn off reading from disk to see the live network.", ground="T23")

    def _gate(self, state, stop) -> Tuple[str, Optional[Check]]:
        if state in ("frozen", "bypass"):
            return BLOCKED, stop
        return (UNSURE, stop) if state == "maybe" else (OPEN, None)

    def _frame(self) -> str:
        value = ask(self.hou, "frame", 0)
        return f"{value:g}"

    # -- insides ----------------------------------------------------------------------------------

    def _goes_inside(self, node: Any) -> bool:
        if not walk.is_container(node, self.hou):
            return False
        return not shipped(node) or self.focus.startswith(node.path() + "/")

    def _input_item(self, node: Any, index: int) -> str:
        items = ask(node, "indirectInputs", ()) or ()
        return items[index].path() if index < len(items) else ""

    def _inside(self, node: Any, output: int) -> list:
        path = node.path()
        if not self._goes_inside(node):
            if self.focus.startswith(path + "/"):       # in a simulation, a shader, a solver
                self.ways.add(self.focus, path, UNSURE)
            return []
        self.entered.add(path)
        gate = self._gate(*self._own(node))
        made = walk.result(node, output, self.hou)
        if made.node is None:
            self._blind(node, made.why)
            return []
        more = []
        for inner in (made.node, *made.others):
            self.ways.add(inner.path(), path, *(gate if not made.others or gate[0] == BLOCKED else (UNSURE, None)))
            more.append((inner, made.output))
        return more

    def _own(self, node):
        state, stop = standing_on(node)
        if state == "bypass" and walk.category(node) in ("Vop", "Dop", "Object"):
            return "maybe", None                # what a bypass passes on differs there
        return state, stop

    def _unused_inputs(self) -> None:
        for up, box, item, index in self.meter.each(self._wired):
            if item and item in self._used:
                continue                                # the inner node's own hop leads on
            blind = any(p == box or p.startswith(box + "/") for p in self.ways.blind)
            if not item or blind:
                self.ways.add(up, box, UNSURE)
                continue
            self.ways.add(up, box, BLOCKED, found(
                "unused_input", f"It is wired into the {walk.nth(index)} input of {box}, but nothing inside that makes "
                "the result uses that input.", box, f"No node on the way to the result of {box} is wired to its "
                f"{walk.nth(index)} input.", f"Wire the {walk.nth(index)} input into the branch that makes the result, "
                f"inside {box}.", ground=READ))

    # -- nodes named by parameters ------------------------------------------------------------------

    def _names(self, node: Any, gate) -> list:
        """Data that comes in by name: Object Merge, SOP Import, Fetch and the like."""
        path, more = node.path(), []
        named, missing = walk.imports(node)
        for text in missing:
            if any(c in text for c in "*?[@^`$"):
                self._blind(node, f"it names nodes by the pattern {text}")
        rows = [(link.node, OPEN, None) for link in named]
        if walk.type_name(node) == "object_merge" and walk.category(node) == "Sop":
            rows += self._off_rows(node)
        if walk.type_name(node) in _ROPS:
            for name in ("loppath", "soppath", "source"):
                parm = node.parm(name)
                if parm is not None and not walk.readable(parm):
                    self._blind(node, f"an expression names its {name}, and working it out could cook")
                target = self._node_at(node, ask(parm, "evalAsString", ""))
                if target is not None:
                    rows.append((target, OPEN, None))
        for target, state, check in self.meter.each(rows):
            self.ways.add(target.path(), path, *(gate if gate[0] != OPEN else (state, check)))
            more.append((target, 0))
            if walk.category(target) == "Sop" and self._moves(node):
                home = self._object(target)
                if home is not None:
                    self.space.setdefault(home.path(), set()).add(path)
        return more

    def _off_rows(self, node: Any) -> list:
        rows = []
        for i in range(1, int(ask(node.parm("numobj"), "eval", 0) or 0) + 1):
            on, target = node.parm(f"enable{i}"), node.parm(f"objpath{i}")
            if on is None or target is None or ask(on, "eval", 1):
                continue
            for text in str(ask(target, "evalAsString", "") or "").split():
                named = self._node_at(node, text)
                if named is not None:
                    rows.append((named, BLOCKED, found(
                        "merge_off", f"{node.path()} has the entry for {named.path()} turned off.", node.path(),
                        f"{on.path()} is off.", f"Turn on {on.path()}.", ground="R05")))
        return rows

    def _moves(self, node: Any) -> bool:
        if walk.type_name(node) == "object_merge":
            return str(ask(node.parm("xformtype"), "evalAsString", "")) != "none"
        return True

    @staticmethod
    def _object(node: Any) -> Any:
        while node is not None and walk.category(node) != "Object":
            node = ask(node, "parent")
        return node

    @staticmethod
    def _node_at(node: Any, text: Any) -> Any:
        text = str(text or "").strip()
        text = text[3:] if text.startswith("op:") else text
        return ask(node, "node", None, text) if text else None

    # -- parameters that read something ---------------------------------------------------------------

    def _settings(self, node: Any, gate) -> list:
        more = []
        for parm in self.meter.each(ask(node, "parms", ()) or ()):
            more += self._setting(node, parm, gate)
        return more

    def _setting(self, node: Any, parm: Any, gate, wanted: bool = False) -> list:
        """The hops into and out of one parameter. Only parameters that read something, or that
        something reads, get hops."""
        from ..sims import smart_cache as S  # noqa: PLC0415

        if S._skip_parm(parm):
            return []
        parms, nodes = self._reads(node, parm)
        if not (parms or nodes or wanted) or parm.path() in self._parms:
            return []
        self._parms.add(parm.path())
        if node.path() not in self.entered and not self._goes_inside(node) or \
                walk.category(node) == "Object" and not walk.is_added(parm):     # an added slider: see its readers
            self.ways.add(parm.path(), node.path(), *self.setting_gate(node, parm, gate))
        more = []
        for other in parms:
            off = cancelled(parm, other)
            self.ways.add(other.path(), parm.path(), OPEN if off is None else BLOCKED, off)
            home = other.node()
            more += self._setting(home, other, self._gate(*self._own(home)), wanted=True)
        for other in nodes:
            self.ways.add(other.path(), parm.path(), UNSURE)
            more.append((other, 0))
        return more

    def setting_gate(self, node: Any, parm: Any, gate=None) -> Tuple[str, Optional[Check]]:
        """Whether a parameter's value gets into its own node."""
        gate = gate if gate is not None else self._gate(*self._own(node))
        if gate[0] != OPEN:
            return gate
        off = greyed_out(node, parm, self.meter)
        if off is not None:
            return BLOCKED if off.state == FOUND else UNSURE, off
        toggle = walk.entry_off(parm)
        if toggle is None:
            return OPEN, None
        says = f"{parm.path()} belongs to an entry that {toggle.path()} turns off"
        if walk.type_name(node) == "object_merge":
            return BLOCKED, found("merge_off", says + ".", node.path(), f"{toggle.path()} is off.", f"Turn on {toggle.path()}.",
                                  ground="R05")
        return UNSURE, lead("disabled", says + ", so it may not be used.", toggle.path(), f"{toggle.path()} is off.",
                            f"Turn on {toggle.path()}.")

    def _reads(self, node: Any, parm: Any) -> Tuple[list, list]:
        """(parameters, nodes) that one parameter reads. What can't be followed makes the node blind."""
        from ..sims import smart_cache as S  # noqa: PLC0415

        parms: list = []
        nodes: list = []

        def parm_at(ref: str) -> None:
            several = walk.parms_at(node, ref)
            home = self._node_at(node, ref.rpartition("/")[0] or "/") if "/" in ref else None
            if not several and home is not None and home.path() != node.path():
                self._blind(node, f"its {parm.name()} reads {ref}, and no setting of that name was found")
            parms.extend(several)

        def node_at(ref: str) -> None:
            target = self._node_at(node, ref)
            if target is not None and target.path() != node.path():
                nodes.append(target)

        def expression(text: str, python: bool) -> None:
            text = code_refs.read(text, code_refs.PYTHON if python else code_refs.HSCRIPT).plain    # no comments
            finder = S._PY_PARM if python else S._CH_LITERAL
            for m in finder.finditer(text):
                parm_at(m.group(2))
            rest = finder.sub(" ", text)
            named, dynamic = S._expression_links(rest, python)
            for ref in named:
                node_at(ref)
            if (dynamic or (not python and _PIECED.search(text)) or (python and _PY_READS.search(_PY_HARMLESS.sub(" ", _PY_NODE.sub(" ", rest))))) \
                    and not self._as_shipped(node, parm):
                self._blind(node, f"its {parm.name()} reads something worked out when it runs")
            elif not python and _BY_INPUT.search(text):
                self._blind(node, f"its {parm.name()} looks up what is wired into another node")

        keys = ask(parm, "keyframes")
        if keys is None:
            self._blind(node, f"its {parm.name()} has several keys, one of them an expression, and reading them could cook")
            return parms, nodes
        for key in keys:
            if ask(key, "isExpressionSet", False):
                language = str(ask(key, "expressionLanguage", "") or ask(parm, "expressionLanguage", ""))
                expression(str(ask(key, "expression", "") or ""), "python" in language.lower())
        text = ask(parm, "unexpandedString") if not keys else None
        if not isinstance(text, str) or not text.strip():
            return parms, nodes
        if parm.name().lower() in code_refs.CODE:
            for whole in code_refs.written(parm):
                self._code(node, parm, whole, parm_at, node_at)
            return parms, nodes
        for piece in re.findall(r"`([^`]*)`", text):
            expression(piece, False)
        kind = S._string_type(parm, self.hou)
        if "`" not in text and (kind in ("NodeReference", "NodeReferenceList") or text.startswith("op:")
                                or S._PLAIN_NODE_PATH.fullmatch(text.strip())):
            for ref in text.split() if kind == "NodeReferenceList" else [text]:
                target = self._node_at(node, ref)
                if target is not None and not node.path().startswith(target.path().rstrip("/") + "/") \
                        and not self._imported(node, parm):
                    node_at(ref)
            if kind and any(c in text for c in "*?[@^"):
                self._blind(node, f"its {parm.name()} names nodes by a pattern")
        return parms, nodes

    @staticmethod
    def _as_shipped(node: Any, parm: Any) -> bool:
        """An expression Houdini itself puts there. It can't name anything of the artist's, except
        through the node's other settings, and those are read too."""
        ours = ask(ask(node, "type"), "definition") is not None and not shipped(node)
        return walk.untouched(parm) and not ours

    def _imported(self, node: Any, parm: Any) -> bool:
        """Whether ``_names`` already made the hop this parameter stands for."""
        name = parm.name()
        for pattern, _gate, _via in walk._NAMED.get((walk.category(node), walk.type_name(node)), ()):
            if re.fullmatch(pattern.replace("#", r"\d+"), name):
                return True
        return walk.type_name(node) in _ROPS and name in ("loppath", "soppath", "source")

    def _code(self, node, parm, text: code_refs.Text, parm_at, node_at) -> None:
        """A reading that may not run is a way all the same: that the change gets nowhere by it
        isn't shown."""
        from ..sims import smart_cache as S  # noqa: PLC0415

        code = code_refs.read(text.text, text.language)
        for ref in code.refs:
            (node_at if ref.node else parm_at)(ref.path)
        blind = code.worked_out or (
            bool(_PY_READS.search(_PY_HARMLESS.sub(" ", code.rest))) if text.language == code_refs.PYTHON
            else S._reads_outside(code.rest, parm.name(), True))
        if blind:
            self._blind(node, f"its {parm.name()} code reads data from outside its inputs")


# ------------------------------------------------------------------ a setting that isn't used


def _condition(parm: Any) -> str:
    """Houdini's own rule for greying the parameter out, as "{ enable == 0 }", or ""."""
    for kind, text in (ask(ask(parm, "parmTemplate"), "conditionals", {}) or {}).items():
        if "DisableWhen" in str(kind):
            return str(text)
    return ""


def _blamed(node: Any, rule: str) -> list:
    """The settings a grey-out rule names, that exist on the node."""
    names = dict.fromkeys(re.findall(r"([A-Za-z_]\w*)\s*(?:==|!=|<|>|=~|!~)", rule))
    return [p for p in (node.parm(n) for n in names) if p is not None]


def _control(node: Any, parm: Any) -> Any:
    """Solaris nodes put "Set or Create / Do Nothing" in a parameter beside the value:
    xn__inputsexposure_vya has xn__inputsexposure_control_wcb."""
    stem = re.match(r"(xn__\w+)_[a-z0-9]+$", ask(ask(parm, "parmTemplate"), "name", "") or parm.name())
    if stem is None:
        return None
    rule = re.compile(re.escape(stem.group(1)) + r"_control_[a-z0-9]+$")
    return next((p for p in ask(node, "parms", ()) or () if rule.match(p.name())), None)


_FACTOR = re.compile(r"""ch[fi]?\(\s*(["'])([^"'`$]+)\1\s*\)""")
_CHOICE = re.compile(r"""if\(\s*(ch[fi]?\(\s*(["'])([^"'`$]+)\2\s*\))\s*(?:(==|!=|>)\s*(\d+(?:\.\d+)?)\s*)?,(.*)\)""", re.S)


def _split(text: str, mark: str) -> Optional[List[str]]:
    """The pieces between ``mark`` outside of brackets and quotes. None when another operator is there."""
    out, depth, quote, start = [], 0, "", 0
    for i, c in enumerate(text):
        if quote:
            quote = "" if c == quote else quote
        elif c in "\"'":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif not depth and c == mark:
            out.append(text[start:i].strip())
            start = i + 1
        elif not depth and mark == "*" and c in "+-/%^<>=!&|?:,;":
            return None
        if depth < 0:
            return None
    return [*out, text[start:].strip()] if not depth and not quote else None


def cancelled(parm: Any, other: Any) -> Optional[Check]:
    """The Check when the whole expression on ``parm`` leaves ``other`` without a say now: it multiplies it by
    a setting that is 0, or a setting picks the side of an if() where ``other`` isn't."""
    keys = ask(parm, "keyframes", ()) or ()
    if len(keys) != 1 or not ask(keys[0], "isExpressionSet", False) or \
            "python" in str(ask(keys[0], "expressionLanguage", "")).lower():
        return None
    node, text = parm.node(), str(ask(keys[0], "expression", "") or "").strip()

    def said(path: str) -> Any:
        """The one setting a channel path names, when it can be worked out without cooking and isn't ``other``."""
        named = walk.parms_at(node, path)
        return named[0] if len(named) == 1 and named[0].path() != other.path() and walk.works_alone(named[0]) else None

    parts = _split(text, "*")
    if parts and len(parts) > 1:
        for part in parts:
            plain = _FACTOR.fullmatch(part)
            by = said(plain.group(2)) if plain else None
            if by is not None and ask(by, "eval") == 0:
                return found("cancelled", f"{parm.path()} multiplies {other.path()} by {by.path()}, and that is 0, so the "
                             "result stays 0.", by.path(), f"The expression is {text[:120]}",
                             f"Set {by.path()} to something other than 0.", ground=MEANS)
    choice = _CHOICE.fullmatch(text)
    sides = _split(choice.group(6), ",") if choice else None
    by = said(choice.group(3)) if sides and len(sides) == 2 else None
    value = ask(by, "eval") if by is not None else None
    if not isinstance(value, (int, float)):
        return None
    sign, against = choice.group(4), float(choice.group(5) or 0)
    first = value == against if sign == "==" else value > against if sign == ">" else value != against
    if not all(_plain_reads(node, side) for side in sides):
        return None
    if other.path() in _plain_reads(node, sides[0 if first else 1]):
        return None
    return found("cancelled", f"{parm.path()} uses {other.path()} only for another value of {by.path()}, and that is "
                 f"{value:g} now.", by.path(), f"The expression is {text[:120]}", f"Change {by.path()}.", ground=MEANS)


def _plain_reads(node: Any, text: str) -> Optional[Set[str]]:
    """Every setting a piece of an expression reads, with "" always among them. None when it reads anything
    else than settings and numbers."""
    rest, names = _FACTOR.sub(" ", text), [m.group(2) for m in _FACTOR.finditer(text)]
    if not re.fullmatch(r"[\s\d.+\-*/()]*", rest):
        return None
    return {"", *(p.path() for name in names for p in walk.parms_at(node, name))}


# Greyed out, and it still changes the result (measured, 22.0.508: the only one among 101 settings).
_USED_ALL_THE_SAME = {("subdivide", "outputcrease")}


def _unused(node: Any, parm: Any) -> str:
    """The rule by which a greyed out setting does nothing. It was measured on the SOPs that come with
    Houdini; what an artist's own asset or an added slider does is up to who made it."""
    from ..sims import smart_cache  # noqa: PLC0415

    definition = ask(ask(node, "type"), "definition")
    theirs = definition is not None and not smart_cache._under_hfs(str(ask(definition, "libraryFilePath", "") or ""))
    if walk.category(node) != "Sop" or theirs or ask(parm, "isSpare", False) or \
            (walk.type_name(node), parm.name()) in _USED_ALL_THE_SAME:
        return "W32"
    return "W03"


def greyed_out(node: Any, parm: Any, meter: walk.Meter) -> Optional[Check]:
    """The Check when ``parm`` isn't used by its node because another setting turns it off, or when that
    can't be told without cooking."""
    path = parm.path()
    control = _control(node, parm)
    choice = ask(control, "evalAsString") if control is not None else ""
    if choice is None and walk.works_alone(control):
        return not_checked("disabled", f"What {control.path()}, the menu beside {path}, is set to can't be told before "
                           f"{node.path()} has cooked. {path} may not be used.", control.path(), "Cook the node, then ask again.")
    if choice is None:
        return not_checked("disabled", f"An expression sets {control.path()}, the menu beside {path}, and it was not "
                           f"worked out because that could cook. {path} may not be used.", control.path())
    if choice in ("none", "block"):
        does = "leaves the value alone" if choice == "none" else "blocks the value"
        rows = dict(zip(walk.menu(control), walk.menu(control, "menuLabels")))
        return found("disabled", f"{path} isn't written: the menu beside it {does}.", control.path(),
                     f"That menu is at {rows.get(choice, choice)}.",
                     f"In the menu beside {walk.titled(parm)} on {node.name()}, pick {rows.get('set', 'Set or Create')}.", ground="W05")
    off = walk.greyed(parm, meter.refreshed)
    if off is None:
        return not_checked("disabled", f"Whether {path} is greyed out can't be told before {node.path()} has cooked.",
                           path, "Cook the node, then ask again.") if _condition(parm) else None
    if not off:
        return None
    blamed = _blamed(node, _condition(parm))
    by = " and ".join(f"{p.path()} ({ask(p, 'evalAsString', '?')})" for p in blamed)
    return found("disabled", f"{path} is greyed out" + (f" by {by}." if by else " by another setting on its node."),
                 blamed[0].path() if blamed else node.path(),
                 "Houdini reports the setting as disabled" + (f"; it depends on {by}." if by else "."),
                 f"Change {blamed[0].path()} to bring it back." if blamed else
                 "Look for a toggle or menu above it that turns it on.", ground=_unused(node, parm))
