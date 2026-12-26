"""The code and the expressions of a whole scene, and which settings and nodes they read.

``reach`` asks here, because Houdini's own list of followers knows nothing of code: a wrangle in one
object that reads ``chf("/obj/knobs/height")`` is a user of that slider like any other.

    code = SceneCode(hou, meter)
    code.read_near(node)        all that lies in it, down into locked assets
    code.read_around(node)      the same, from the shipped asset it sits in if there is one
    code.read_all()             the rest of the scene, as far as the limits go
    code.missed                 "" when all of it was read, else what was not, in plain words
    code.of_setting(parm)       [(the setting that holds the code, how it reads this one, whether it always does)]
    code.of_node(node)          the same for a node, by any of its settings or by its name
    code.may_read(...)          code that puts a path together while it runs, so it can't be told

Every text is looked at and only those with a name that is asked for are taken apart, so thousands of
nodes stay cheap. A path is worked out from the node that holds the code, as Houdini does it. Inside a
locked asset that came with Houdini nothing is read: it can't name anything of the artist's.
"""
from __future__ import annotations

import posixpath
import re
from typing import Any, Dict, Iterable, List, Tuple

from . import code_refs, walk
from .walk import ask
from .why_graph import shipped

_SHARE = 0.75                           # of the question's time: what is found must still be followed
_TEXTS = 10                             # times the question's nodes: a text is read far quicker than a node is followed
# Settings that hold a program under other names than code_refs.CODE, as the node catalog has them.
_HOLDS_CODE = re.compile(r"(?i)snippet|code|script|expression|vexpr|python|kernel|^(?:husk_|dopio_)?(?:pre|post)(?:render|frame|write)$")
_CALLS = re.compile(r"\bch\w*\s*\(|[pP]arm\w*\s*\(|\bnode\s*\(|\bop:")
_READS_A_SETTING = re.compile(r"\bch\w*\s*\(\s*[\"']")
_WORD = re.compile(r"[A-Za-z_]\w*")
_USUAL = tuple(sorted(code_refs.CODE))

MAYBE = "puts a path together while it runs, so whether it reads this can't be told"


class _Enough(Exception):
    """The scene's share of the limits is used up."""


class _Held:
    """One text, the setting that holds it and what it turned out to read."""
    __slots__ = ("parm", "text", "sure", "home", "_code", "_refs")

    def __init__(self, parm: Any, text: code_refs.Text, sure: bool):
        self.parm, self.text, self.sure = parm, text, sure
        self.home = parm.node().path()
        self._code = self._refs = None

    def code(self, known: Dict[Tuple[str, str], code_refs.Code]) -> code_refs.Code:
        if self._code is None:
            key = (self.text.text, self.text.language)      # one asset used often holds one text often
            if key not in known:
                known[key] = code_refs.read(*key)
            self._code = known[key]
        return self._code

    def refs(self, known: dict) -> List[Tuple[str, code_refs.Ref]]:
        if self._refs is None:
            self._refs = [(absolute(self.home, r.path), r) for r in self.code(known).refs]
        return self._refs


def absolute(home: str, path: str) -> str:
    """Where a path written on the node ``home`` leads: "../x" from /a/b is /a/x."""
    return re.sub(r"^/+", "/", posixpath.normpath(path if path.startswith("/") else f"{home}/{path}"))


class SceneCode:
    def __init__(self, hou: Any, meter: walk.Meter):
        self.hou, self.meter, self.missed = hou, meter, ""
        self._words: Dict[str, List[_Held]] = {}        # a word -> the texts it is in
        self._dynamic: List[_Held] = []                 # texts with a call whose path isn't plain
        self._parsed: Dict[Tuple[str, str], code_refs.Code] = {}
        self._parms: set = set()                        # settings read, by path
        self._nodes: set = set()                        # nodes read in full, by path
        self._with_code = 0
        self._entered: set = set()                      # nodes read with all below them
        self._string: Dict[Tuple[str, str], bool] = {}  # (type, setting) -> it holds text

    # -- reading ----------------------------------------------------------------------------------

    def read_near(self, node: Any) -> None:
        """The node and all below it, a shipped asset's inside too: its own settings are read there."""
        todo = [node]
        try:
            while todo:
                one = todo.pop()
                if one.path() not in self._entered:
                    self._entered.add(one.path())
                    self._room()
                    self._settings(one)
                    todo += walk.children(one, self.hou)
        except (_Enough, walk.OverBudget) as limit:
            self.missed = f"stopped at the limit: {limit}. Code in {one.path()} and what comes after was not read"

    def read_around(self, node: Any) -> None:
        """What a node inside a shipped asset can be read by first: all of that asset."""
        whole, up = node, ask(node, "parent")
        while up is not None:
            whole, up = up if shipped(up) else whole, ask(up, "parent")
        self.read_near(whole)

    def read_all(self) -> None:
        """All but the insides of shipped assets. First the settings that usually hold code, on every node, then all the others. So when the
        limits are reached, the likely places have been read."""
        nodes: List[Any] = []
        try:
            todo = list(reversed(walk.children(ask(self.hou, "node", None, "/"), self.hou)))
            while todo:
                node = todo.pop()
                self._room()
                nodes.append(node)
                if node.path() not in self._nodes and self._usual(node):
                    self._with_code += 1
                if not shipped(node):
                    todo += reversed(walk.children(node, self.hou))
        except (_Enough, walk.OverBudget) as limit:
            self.missed = f"stopped at the limit: {limit}. Code in {self._next(todo, nodes)} and what comes after it was not read"
            return
        try:
            for i, node in enumerate(nodes):
                self._room()
                self._settings(node)
        except (_Enough, walk.OverBudget) as limit:
            self.missed = (f"stopped at the limit: {limit}. Wrangles and other code were read. Expressions on "
                           f"{len(nodes) - i:,} nodes were not")

    @staticmethod
    def _next(todo: list, seen: list) -> str:
        """The network where reading stopped."""
        at = todo[-1] if todo else seen[-1] if seen else None
        return ask(ask(at, "parent"), "path", "/")

    def _room(self) -> None:
        budget, meter = self.meter.budget, self.meter
        if meter.seconds > budget.seconds * (_SHARE if budget.seconds > 0 else 1):
            raise _Enough(f"longer than {budget.seconds * _SHARE:g} seconds" if budget.seconds > 0 else "stopped")
        if self._with_code >= budget.nodes * _TEXTS:
            raise _Enough(f"more than {budget.nodes * _TEXTS:,} nodes with code")

    def _usual(self, node: Any) -> bool:
        held = [p for p in (ask(node, "parm", None, name) for name in _USUAL) if p is not None]
        return any([self._setting(p, True) for p in held])

    def _settings(self, node: Any) -> None:
        path = node.path()
        if path in self._nodes:
            return
        self._nodes.add(path)
        kind = f"{walk.category(node)}/{node.type().name()}"
        added = {p.name() for p in ask(node, "spareParms", ()) or ()}
        for parm in ask(node, "parms", ()) or ():
            name = parm.name()
            key = (kind, name)
            text = self._string.get(key) if name not in added else None
            if text is None:
                text = str(ask(ask(parm, "parmTemplate"), "type", "")).rpartition(".")[2] == "String"
                if name not in added:
                    self._string[key] = text
            self._setting(parm, text)

    def _setting(self, parm: Any, may_be_text: bool) -> bool:
        """Notes what one setting holds. True when that is code or an expression worth reading."""
        path = parm.path()
        if path in self._parms:
            return False
        self._parms.add(path)
        keyed = ask(parm, "keyframes")
        if keyed is None:
            self.meter.skip(path, "its keys hold different expressions, and reading them all could cook")
            keyed = True
        if not keyed and not may_be_text:
            return False
        found = [(t, True) for t in code_refs.written(parm)]
        if not keyed and parm.name().lower() not in code_refs.CODE:
            found += self._unusual(parm, bool(found))
        kept = False
        for text, sure in found:
            if not _CALLS.search(text.text):
                continue
            kept, held = True, _Held(parm, text, sure)
            for word in set(_WORD.findall(text.text)):
                self._words.setdefault(word, []).append(held)
            if _puts_together(text):
                self._dynamic.append(held)
        return kept

    @staticmethod
    def _unusual(parm: Any, has_pieces: bool) -> List[Tuple[code_refs.Text, bool]]:
        """Code in a setting under another name, as "snippet2" or "prerender"."""
        text = ask(parm, "unexpandedString")
        if not isinstance(text, str) or has_pieces:
            return []
        python = bool(re.search(r"\bhou\.", text))
        if not python and not _READS_A_SETTING.search(text):
            return []
        return [(code_refs.Text(text, code_refs.PYTHON if python else code_refs.VEX, True),
                 bool(_HOLDS_CODE.search(parm.name())))]

    # -- who reads this ------------------------------------------------------------------------------

    def _reading(self, words: Iterable[str]) -> List[_Held]:
        found = {id(h): h for word in dict.fromkeys(words) for h in self._words.get(word, ())}
        return list(found.values())

    def of_setting(self, parm: Any) -> List[Tuple[Any, str, bool]]:
        """[(reader, proof, whether it reads it for sure and always)]"""
        home, own = parm.node().path(), parm.path()
        whole = ask(ask(parm, "tuple"), "name", "") or parm.name()
        paths = {own, f"{home}/{whole}"}
        return self._best(self._reading((parm.name(), whole)),
                          lambda at, ref: not ref.node and at in paths, own, lambda at: own)

    def of_node(self, node: Any) -> List[Tuple[Any, str, bool]]:
        own = node.path()

        def hit(at: str, ref: code_refs.Ref) -> bool:
            return at == own if ref.node else at.rpartition("/")[0] == own and bool(ask(node, "parm", None, at[len(own) + 1:])
                                                                    or ask(node, "parmTuple", None, at[len(own) + 1:]))
        readers = [h for h in self._reading((node.name(),)) if h.home != own and not h.home.startswith(own + "/")]
        return self._best(readers, hit, "", lambda at: at)

    def _best(self, held: List[_Held], hit, own: str, shown) -> List[Tuple[Any, str, bool]]:
        """One line for each reader: when it reads this twice, the reading that always runs."""
        found: Dict[str, Tuple[Any, str, bool]] = {}
        for h in self.meter.each(held, 20):
            path = h.parm.path()
            if path == own:
                continue
            for at, ref in h.refs(self._parsed):
                if not hit(at, ref):
                    continue
                proof = f"Its {'code' if h.text.code else 'expression'} reads {shown(at)}"
                if not h.sure:
                    proof += f", if {h.parm.name()} is a setting that runs"
                elif not ref.runs:
                    proof += f" {code_refs.MAY_NOT_RUN}"
                line = (h.parm, proof + ".", h.sure and ref.runs)
                if path not in found or line[2] and not found[path][2]:
                    found[path] = line
        return list(found.values())

    def may_read(self, names: Iterable[str], listed: Iterable[str], anything: bool) -> List[Tuple[str, str]]:
        """[(setting, why it can't be told)] for code that works a path out when it runs. With
        ``anything`` all of it counts, else only what has one of ``names`` in it. Raises OverBudget, as every
        question here does, when the time runs out."""
        names, listed = {n for n in names if n}, set(listed)
        out = []
        for h in self.meter.each(self._dynamic, 20):
            path = h.parm.path()
            if path in listed or not h.code(self._parsed).worked_out or self._as_shipped(h.parm):
                continue
            if anything or names & set(_WORD.findall(h.code(self._parsed).plain)):
                out.append((path, "it " + MAYBE))
        return out

    def takes(self, node: Any) -> List[str]:
        """The settings whose Python takes hold of ``node`` and names no setting of it: what it goes on
        to read can't be told from the text."""
        own, out = node.path(), []
        for h in self.meter.each(self._reading((node.name(),)), 20):
            refs = h.refs(self._parsed) if h.text.language == code_refs.PYTHON and h.home != own else []
            if any(ref.node and at == own for at, ref in refs) and \
                    not any(not ref.node and at.rpartition("/")[0] == own for at, ref in refs):
                out.append(h.parm.path())
        return out

    @staticmethod
    def _as_shipped(parm: Any) -> bool:
        """What Houdini itself puts there names nothing of the artist's."""
        definition = ask(ask(parm.node(), "type"), "definition")
        return walk.untouched(parm) and (definition is None or shipped(parm.node()))


def _puts_together(text: code_refs.Text) -> bool:
    """Quick look: a call that may take something else than a plain path. ``worked_out`` decides."""
    if text.language == code_refs.PYTHON:
        return True
    return bool(re.search(r"\bch\w*\s*\(\s*(?![\"'][^\"'`$]*[\"']\s*[,)]|\))|op:[^\"']*(?:[%`$]|[\"']\s*\+)|#\s*define", text.text))
