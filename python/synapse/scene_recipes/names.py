"""Turn what an artist calls a thing into the thing. No hou, no pxr, no Qt.

``known``     prims and nodes as one list to look in
``find``      one phrase ("the lamp base", "both cameras", "this node") -> ``Match``
``mentions``  every known thing named in a sentence, with where it is named

Nothing here guesses. Better readings are tried before looser ones, and the first
reading that fits anything decides. If it fits two things, the answer is both.
"""
from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass
from functools import cached_property, lru_cache
from typing import Callable, Iterable, Sequence

PRIM, NODE = "prim", "node"
ONE, MANY, NONE = "one", "many", "none"


@dataclass(frozen=True)
class Known:
    path: str
    type: str
    kind: str            # "prim" | "node"


@dataclass(frozen=True)
class Match:
    """``path`` is set only for "one". ``options`` holds every candidate, also the one."""
    status: str          # one | many | none
    path: str | None
    options: tuple[str, ...]
    why: str


#: Prims that only hold others, so a group stands for the typed prims inside it.
_GROUPS = frozenset(("", "Xform", "Scope", "SkelRoot"))
_THE = frozenset("the this that these those my our a an of".split())
_COUNTS = frozenset("both all every each two".split())
_PICKED = frozenset("selected selection picked highlighted".split())
_THIS = frozenset("this these".split())
#: Words around "selected" or "this" that name nothing.
_FILLER = _THE | _COUNTS | _PICKED | frozenset(
    "i ve have got has is are what which thing things one ones object objects node nodes prim prims"
    " current currently just now in".split())
_KIND_WORDS = {"node": NODE, "nodes": NODE, "prim": PRIM, "prims": PRIM}
#: Words that turn up in a prompt without meaning the prim or node of that name.
_EVERYDAY = frozenset("""
    a above add all an and animation area asset at back background base below big blue body box camera cam
    center change character color control copy cube cut default delete detail display edge edit end
    environment fill final floor focus for frame front geo geometry glass grid ground group hero hide
    high home image in input inside it key layer layout left level light line link load look low main make
    mask master material merge mesh model motion move name network new node noise normal null object off on
    open out output outside paint part path place plane point position preview prim project prop property
    ref reference render rest right rig rim root rotate scale scatter scene set setting shade shadow shape
    shot show side size sky small space sphere split stage start surface switch test text texture time to
    top transform tube up use variant view volume wall water white wind work world xform
    """.split())

_RUN = re.compile(r"\d+|[^\W\d_]+")
_WORD = re.compile(r"[^\W_]+")
_UNIT = re.compile(r"(?<!\w['\u2019])(?<!\w)[^\W_]+(?:[_-]+[^\W_]+)*(?!\w)")
_GAP = re.compile(r"(?:['\u2019]s)?\s+|/")          # what may sit between the words of one name
_PATH = re.compile(r"(?<![\w/.])/\w[\w.-]*(?:/[\w.-]+)*")
_OWNS = re.compile(r"['\u2019]s\b", re.I)
_DIGITS = "0123456789_"
_SHORTEST_TYPO = 5
_LONGEST_MENTION = 6     # words with spaces between them; "a_b_c" is one


def known(prims=(), nodes=()) -> tuple[Known, ...]:
    """Rows from ``PrimFact`` and ``NodeFact``. None (not readable) adds nothing."""
    return (tuple(Known(p.path, p.type, PRIM) for p in prims or ())
            + tuple(Known(n.path, n.type, NODE) for n in nodes or ()))


# -- spelling ----------------------------------------------------------------

def _key(text: str) -> str:
    """One spelling for lamp_base, lampBase, Lamp-Base; and for chair1, chair_01."""
    text = text.lower()
    if text.isalpha():
        return text
    out = ""
    for part in _RUN.findall(text):
        if part.isdigit():
            part = part.lstrip("0") or "0"
            if out[-1:].isdigit():                 # chair_1_2 is not chair_12
                out += "_"
        out += part
    return out


def _singulars(word: str) -> tuple[str, ...]:
    if len(word) < 3 or not word.endswith("s") or word.endswith("ss"):
        return ()
    out = [word[:-1]]
    if word.endswith(("ses", "xes", "zes", "ches", "shes")):
        out.append(word[:-2])
    if word.endswith("ies"):
        out.append(word[:-3] + "y")
    if word.endswith("ves"):
        out += [word[:-3] + "f", word[:-3] + "fe"]
    return tuple(out)


def _plurals(word: str) -> tuple[str, ...]:
    out = [word + "s", word + "es"]
    if word.endswith("y"):
        out.append(word[:-1] + "ies")
    if word.endswith(("f", "fe")):
        out.append(word.rstrip("e")[:-1] + "ves")
    return tuple(out)


def _one_edit(a: str, b: str) -> bool:
    """One letter added, dropped or changed, or two neighbors swapped."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    if len(a) == len(b):
        return a[i + 1:] == b[i + 1:] or (a[i:i + 2] == b[i:i + 2][::-1] and a[i + 2:] == b[i + 2:])
    return a[i + 1:] == b[i:] if len(a) > len(b) else a[i:] == b[i + 1:]


@lru_cache(maxsize=512)
def _plain_type(name: str) -> str:
    """"light::2.0" and "DomeLight_1" without their versions."""
    return re.sub(r"::\d[\d.]*$|_\d+$", "", name)


# -- the index ---------------------------------------------------------------

class _Index:
    """Things by name. ``loose`` drops the digits a name ends in."""

    def __init__(self, things: tuple[Known, ...]):
        self.things = things
        self.names: dict[str, list[int]] = {}
        self.loose: dict[str, list[int]] = {}
        for i, thing in enumerate(things):
            key = _key(thing.path.rsplit("/", 1)[-1])
            self.names.setdefault(key, []).append(i)
            self.loose.setdefault(key.rstrip(_DIGITS), []).append(i)
        self.loose.pop("", None)

    @cached_property
    def types(self) -> dict[str, list[int]]:
        return self._by(lambda thing: thing.type)

    @cached_property
    def paths(self) -> dict[str, list[int]]:
        return self._by(lambda thing: thing.path.lower())

    @cached_property
    def prims(self) -> list[tuple[str, int]]:
        return sorted((t.path, i) for i, t in enumerate(self.things) if t.kind == PRIM)

    @cached_property
    def parents(self) -> set[str]:
        """Every name something sits under, with and without its digits."""
        above = {thing.path.rpartition("/")[0] for thing in self.things}
        keys = {_key(part) for part in {p for path in above for p in path.split("/")}}
        return keys | {key.rstrip(_DIGITS) for key in keys}

    def _by(self, trait) -> dict[str, list[int]]:
        table: dict[str, list[int]] = {}
        for i, thing in enumerate(self.things):
            table.setdefault(trait(thing), []).append(i)
        return table

    def inside(self, path: str) -> Iterable[int]:
        """Prims under ``path``."""
        at = bisect_left(self.prims, (path + "/",))
        while at < len(self.prims) and self.prims[at][0].startswith(path + "/"):
            yield self.prims[at][1]
            at += 1

    def of_type(self, word: str) -> list[int]:
        """What a type word means: "camera", "lights", "mesh". Prims first: a node only makes them."""
        words = {word, *_singulars(word)}
        found = []
        for name, ids in self.types.items():
            plain = _plain_type(name).lower()
            if plain in words or ("light" in words and plain.endswith("light")) or (
                    "camera" in words and plain == "cam"):
                found += ids
        return sorted(found)


@lru_cache(maxsize=4)
def _index(things: tuple[Known, ...]) -> _Index:
    return _Index(things)


# -- which things may answer -------------------------------------------------

def _stands_alone(type_name: str) -> bool:
    """A camera or a light is used by itself; the group around it will not do."""
    return type_name == "Camera" or _plain_type(type_name).endswith("Light")


def _fitting(index: _Index, kinds, types) -> Callable[[Iterable[int]], list[int]]:
    """A filter for ids. Asking for ``types`` asks for prims, unless ``kinds`` adds nodes."""
    kinds = {kinds} if isinstance(kinds, str) else kinds
    types = {types} if isinstance(types, str) else types
    if kinds is None:
        kinds = {PRIM, NODE} if types is None else {PRIM}
    wanted = None if types is None else {_plain_type(t) for t in types}
    alone = bool(wanted) and all(map(_stands_alone, wanted))

    def is_wanted(i):
        return _plain_type(index.things[i].type) in wanted

    def fit(ids):
        out: dict[int, None] = {}
        for i in ids:
            thing = index.things[i]
            if thing.kind not in kinds:
                continue
            if wanted is None or thing.kind == NODE or is_wanted(i):
                out[i] = None
            elif thing.type in _GROUPS:
                held = (j for j in index.inside(thing.path) if is_wanted(j))
                if alone:
                    out.update(dict.fromkeys(held))
                elif next(held, None) is not None:
                    out[i] = None
        return list(out)
    return fit


def _highest(index: _Index, ids: Sequence[int]) -> list[int]:
    """Without anything that sits under another candidate."""
    if len(ids) < 2:
        return list(ids)
    held = {(index.things[i].kind, index.things[i].path) for i in ids}

    def is_under(thing):
        path = thing.path.rpartition("/")[0]
        while path:
            if (thing.kind, path) in held:
                return True
            path = path.rpartition("/")[0]
        return False
    return [i for i in ids if not is_under(index.things[i])]


# -- reading a name ----------------------------------------------------------

def _under(words: Sequence[str], parents: Sequence[str]) -> bool:
    """The parents, nearest last, include these words in this order."""
    for at in range(len(parents) - 1, -1, -1):
        key = _key(parents[at])
        for k in range(len(words)):
            said = _key(" ".join(words[k:]))
            if said in (key, key.rstrip(_DIGITS)) and (k == 0 or _under(words[:k], parents[:at])):
                return True
    return False


def _splits(index: _Index, words: Sequence[str]) -> list[int]:
    """Where a name may start: at the first word, or after words that end in a parent's name."""
    return [k for k in range(len(words))
            if not k or any(_key(" ".join(words[j:k])) in index.parents for j in range(k))]


def _hits(index: _Index, table: dict, words: Sequence[str], forms=lambda word: (word,), splits=None) -> list[int]:
    """Things named by all the words, or by the last ones under a parent named by the first."""
    found = []
    for k in _splits(index, words) if splits is None else splits:
        for last in forms(words[-1]):
            for i in table.get(_key(" ".join((*words[k:-1], last))), ()):
                if k == 0 or _under(words[:k], index.things[i].path.split("/")[1:-1]):
                    found.append(i)
    return found


def _named(index: _Index, words: Sequence[str], fit, typed: str = "") -> list[int]:
    """The best reading of a name. ``typed`` is the name as spelled, when it was one word."""
    splits = _splits(index, words)
    ids = fit(_hits(index, index.names, words, splits=splits))
    if ids:
        if re.search(r"[_\d-]", typed):          # a deliberate spelling beats a similar one
            ids = [i for i in ids if index.things[i].path.endswith("/" + typed)] or ids
        return _highest(index, ids)
    if words[-1][-1].isdigit():                    # "chair 3" is never chair, nor chair1
        return []
    for forms in (lambda word: (word,), _singulars, _plurals):
        ids = fit(_hits(index, index.loose, words, forms, splits))
        if ids:
            return _highest(index, ids)
    return []


def _typed(index: _Index, words: Sequence[str], fit) -> list[int]:
    """"cameras", or a name and its type: "key light" for a light called key."""
    ids = index.of_type(words[-1])
    if len(words) > 1 and ids:
        same = set(ids)
        ids = _named(index, words[:-1], lambda found: [i for i in fit(found) if i in same])
    ids = fit(ids)
    return [i for i in ids if index.things[i].kind == PRIM] or ids


def _read(index: _Index, words: Sequence[str], fit, typed: str, counted: bool) -> list[int]:
    is_type = len(words) == 1 and bool(fit(index.of_type(words[0])))
    if counted:                                    # "all chairs" means each, not the group
        each = _typed(index, words, fit) if is_type else _highest(
            index, fit(_hits(index, index.loose, words, _singulars)))
        if len(each) > 1:
            return each
    if is_type:                                    # camera1 is no more "the camera" than cam_main
        exact = _highest(index, fit(_hits(index, index.names, words)))
        return exact or _typed(index, words, fit)
    return _named(index, words, fit, typed) or _typed(index, words, fit)


def _typo(index: _Index, words: Sequence[str], fit) -> tuple[str, list[int]]:
    """The only name one edit away, and what carries it."""
    said = _key(" ".join(words))
    if said in _EVERYDAY or any(s in _EVERYDAY for s in _singulars(said)):
        return "", []
    table = index.names if said[-1:].isdigit() else index.loose
    digits = re.findall(r"\d+", said)
    near = {}
    for form in (said, *_singulars(said)):
        for name, ids in table.items():
            if (abs(len(name) - len(form)) < 2 and _one_edit(form, name)
                    and sum(c.isalpha() for c in name) >= _SHORTEST_TYPO
                    and re.findall(r"\d+", name) == digits and fit(ids)):
                near[name] = ids
    if len(near) != 1:
        return "", []
    (name, ids), = near.items()
    return name, _highest(index, fit(ids))


# -- the two questions -------------------------------------------------------

def _match(paths: Iterable[str], why: str) -> Match:
    paths = tuple(dict.fromkeys(paths))
    if len(paths) == 1:
        return Match(ONE, paths[0], paths, why)
    return Match(MANY if paths else NONE, None, paths, why)


def _at_path(index: _Index, path: str, fit) -> list[int]:
    """A full path, exactly; else the same path in another case."""
    ids = fit(index.paths.get(path.lower(), ()))
    return [i for i in ids if index.things[i].path == path] or ids


def find(phrase: str, things, *, kinds=None, types=None, selection=()) -> Match:
    """What ``phrase`` names among ``things``.

    ``kinds`` keeps "prim" or "node". ``types`` keeps prims of those types and the
    groups that hold one; for cameras and lights the answer is the prim in the group.
    ``selection`` is node paths, for "this" and "the selected node".
    """
    index = _index(tuple(things))
    fit = _fitting(index, kinds, types)
    text = _OWNS.sub("", phrase or "").strip()
    paths = _PATH.findall(text)
    if paths:
        path = paths[0].rstrip(".-")
        if len(paths) > 1:
            return _match((), "more than one path was given")
        ids = _at_path(index, path, fit)
        return _match((index.things[i].path for i in ids),
                      "the full path" if ids else "nothing that fits is at %s" % path)

    units = text.split()
    words = [w.lower() for w in _WORD.findall(text)]
    if not words:
        return _match((), "no name was given")
    typed = units[-1].strip(".,;:!?\"'")
    whole = len(_WORD.findall(typed)) > 1           # lamp_base, all_lights: one name as typed
    if whole and len(units) == 1:
        ids = _named(index, words, fit, typed)
        if ids:
            return _answer(index, ids, typed, words)

    picked = bool(_PICKED & set(words))
    if picked or _THIS & set(words):
        core = [w for w in words if w not in _FILLER]
        if not core:
            return _selected(index, selection, kinds)
        if picked:
            held = set(selection)
            ids = [i for i in _read(index, core, fit, "", False) if index.things[i].path in held]
            return _answer(index, ids, " ".join(core), words) if ids else _match(
                (), "nothing selected is called %s" % " ".join(core))

    start = 0
    while start < len(words) - 1 and words[start] in _THE | _COUNTS:
        start += 1
    said, name = words[:start], words[start:]
    readings = [(name, fit)]
    if "of" in name[1:-1]:                         # "the base of the lamp"
        at = name.index("of", 1)
        owner = [w for w in name[at + 1:] if w not in _THE]
        if owner:
            readings.append((owner + name[:at], fit))
    if len(name) > 1 and name[-1] in _KIND_WORDS:   # "the chair node"
        kind = _KIND_WORDS[name[-1]]
        readings.append((name[:-1], lambda ids: [i for i in fit(ids) if index.things[i].kind == kind]))
    counted = bool(_COUNTS & set(said))
    for name_, fit_ in readings:
        ids = _read(index, name_, fit_, typed, counted)
        if ids:
            if "this" in said:                     # "this chair" with one of the chairs selected
                held = set(selection)
                ids = [i for i in ids if index.things[i].path in held] or ids
            return _answer(index, ids, " ".join(name_), said)

    shown = " ".join(name)
    for name_, _fit in readings:                   # spelled right, but not what was asked for
        ids = _read(index, name_, list, typed, counted)
        if ids:
            thing = index.things[ids[0]]
            return _match((), "%s is a %s, which does not fit here" % (thing.path, thing.type or thing.kind))
    for name_, fit_ in reversed(readings):
        meant, ids = _typo(index, name_, fit_)
        if ids:
            return _match((index.things[i].path for i in ids),
                          'read "%s" as a typo for "%s"' % (" ".join(name_), meant))
    return _match((), 'nothing here is called "%s"' % shown)


def _answer(index: _Index, ids, name: str, said) -> Match:
    paths = list(dict.fromkeys(index.things[i].path for i in ids))
    why = 'called "%s"' % name
    if len(paths) > 1:
        why = '%d things fit "%s"' % (len(paths), name)
    if {"both", "two"} & set(said) and len(paths) != 2:
        why += ", not two"
    return _match(paths, why)


def _selected(index: _Index, selection, kinds) -> Match:
    kinds = {kinds} if isinstance(kinds, str) else kinds
    if kinds is not None and NODE not in kinds:
        return _match((), "the selection holds nodes, and a prim is needed")
    paths = tuple(dict.fromkeys(selection or ()))
    if not paths:
        return _match((), "nothing is selected")
    return _match(paths, "selected" if len(paths) == 1 else "%d nodes are selected" % len(paths))


def mentions(text: str, things, *, types=None) -> tuple[tuple[int, int, str], ...]:
    """Every (start, end, path) where ``text`` names one known thing, in reading order.

    A name that fits several things is left out, and so are the shorter names in it:
    ask ``find`` about those. Typos and type words ("the camera") are for ``find`` too.
    """
    index = _index(tuple(things))
    fit = _fitting(index, None, types)
    found, taken = [], []
    for path in _PATH.finditer(text):              # an unknown path hides the names inside it
        taken.append(path.span())
        for said in dict.fromkeys((path.group().rstrip(".-"), path.group().partition(".")[0])):
            ids = _at_path(index, said, fit)
            if ids:
                if len({index.things[i].path for i in ids}) == 1:
                    found.append((path.start(), path.start() + len(said), index.things[ids[0]].path))
                break

    units = [u for u in _UNIT.finditer(text) if not any(a < u.end() and u.start() < b for a, b in taken)]
    split = [[w.lower() for w in _WORD.findall(u.group())] for u in units]
    joined = [bool(_GAP.fullmatch(text, a.end(), b.start())) for a, b in zip(units, units[1:])]
    used = [False] * len(units)
    for size in range(min(_LONGEST_MENTION, len(units)), 0, -1):
        for at in range(len(units) - size + 1):
            if any(used[at:at + size]) or not all(joined[at:at + size - 1]):
                continue
            words = [w for part in split[at:at + size] for w in part]
            typed = units[at].group() if size == 1 else ""
            start, end = units[at].start(), units[at + size - 1].end()
            if not re.search(r"[_/]", text[start:end]) and all(map(_is_everyday, words)) and not (
                    at and joined[at - 1] and split[at - 1] in (["the"], ["this"])):
                continue
            ids = _named(index, words, fit, typed)
            if ids:
                used[at:at + size] = [True] * size
                paths = {index.things[i].path for i in ids}
                if len(paths) == 1:
                    found.append((start, end, paths.pop()))
    return tuple(sorted(found))


def _is_everyday(word: str) -> bool:
    word = word.rstrip(_DIGITS)
    return len(word) < 3 or word in _EVERYDAY or any(s in _EVERYDAY for s in _singulars(word))
