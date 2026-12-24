"""Is every value the artist typed in the scene now?

"Create a sphere called ball: type polymesh, rows 96" made the ball, left its type alone
and said "Done" (sand scene, 2026-12-24). No sentence in that reply named the type, so
nothing that checks the reply could catch it. This starts from the request instead: it
finds each "parameter value" pair and each "into the diffuseColor input", then reads the
node.

A false line costs the artist's trust in the true ones, so a pair counts only when

- the words say which node it belongs to, and that node exists,
- the node really has a parameter with that exact name, and
- the value can be compared: numbers, a path, quoted text, or an entry of the menu.

Everything else is passed over without a word. Animated parameters are too.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

MOST_NODES, MOST_LINES = 40, 4

_PATH = r"/(?:obj|stage|mat|out|tasks|img|shop|ch)(?:/[\w.-]*\w)+"
_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?(?![\w%./-]*[A-Za-z%/])"
_NUMBERS = r"[(\[{]?\s*%s(?:(?:\s*,\s*|\s+)%s)*\s*[)\]}]?" % (_NUM, _NUM)
_VALUE = r"""(?P<quoted>"[^"\n]*"|'[^'\n]*')|(?P<numbers>%s)|(?P<path>/[\w./$*-]*\w)|(?P<word>[A-Za-z_]\w*)""" % _NUMBERS
# Looked ahead, not taken: in "use rows 40", "use rows" must not hide "rows 40".
_PAIR = re.compile(r"(?<![\w/.@$-])(?=(?P<name>[A-Za-z_]\w*)(?:\s+to\s+|\s*[=:]\s*|\s+)(?:%s))" % _VALUE)
#: "Set timescale on /obj/a/solver to 0.5", "Set the Exposure of /stage/key to 4.5"
_PLACED = re.compile(
    r"\b(?:the\s+|its\s+|and\s+|set\s+|change\s+)(?P<name>[A-Za-z_]\w*)\s+(?:param(?:eter)?\s+|parm\s+|value\s+)?(?:on|of|for)\s+(?:the\s+)?"
    r"(?P<node>%s|[A-Za-z_]\w*)\s+to\s+(?:%s)" % (_PATH, _VALUE), re.I)
#: Code in the request: "r = 0.5" there is a line of VEX.
_CODE = re.compile(r"[@{};]|==|\w\(|\bsnippet\b", re.I)
#: A sentence that measures from somewhere else, gives a choice or says what not to do.
_NOT_EXACT = re.compile(
    r"\b(?:not|no|never|without|if|unless|maybe|perhaps|about|around|roughly|approximately|between|at (?:least|most)|"
    r"up to|more|less|times|percent|half|double|twice|instead|rather|or|by|except|was|were|currently|default)\b|n't\b|\?", re.I)
_ORDER = re.compile(r"^\W*(?:(?:please|then|and|now|also|next|finally|can you|could you)[\s,]+)*(?:set|change|use|make|put|give|turn)\b", re.I)
_CALLED = re.compile(r"\b(?:called|named)\s+[\"']?([A-Za-z_]\w*)")
_ORDINAL = {"first": 0, "second": 1, "third": 2, "fourth": 3}
_INTO = re.compile(
    r"\bconnect\s+(?:the\s+)?(?:(?P<out>\w+)\s+output\s+of\s+)?(?P<source>%s|[A-Za-z_]\w*)\s+(?:in)?to\s+"
    r"(?:(?:the\s+|its\s+)?(?P<name>[A-Za-z_]\w*)\s+input|(?:the\s+)?input\s+(?P<number>\d+))"
    r"(?:\s+of\s+(?P<target>%s|[A-Za-z_]\w*))" % (_PATH, _PATH), re.I)


_NEW = re.compile(r"\b(?:(?:create|add|make|build|place|drop|insert)\s+(?:a|an|another|one|two|three|four|the|some)\b"
                  r"|(?:a|an|another)\s+(?:\w+\s+){0,2}(?:node|light|camera|object|material)\b)", re.I)
_ON_WORD = re.compile(r"\b[Oo]n\s+(?:the\s+)?(?:node\s+)?([A-Za-z_]\w*)(?:\s+node)?(?:\s*,|\s+(?=(?:set|use|change|make)\b))")
_SAME_NODE = {"it", "that", "this", "them", "both", "each", "all", "there"}


def _sentences(text: str) -> List[str]:
    return [s for s in re.split(r"(?<=[.!?;])\s+|\n+", text or "") if s.strip()]


def _path_of(name: str, names: Dict[str, str]) -> Optional[tuple]:
    path = names.get(name) or (name if name.startswith("/") else "")
    return (path,) if path else None


def _owners(sentence: str, names: Dict[str, str]) -> List[Tuple[int, int, Optional[tuple]]]:
    """``[(start, end, paths)]``: where the words turn to a node, and which.
    ``None`` for the paths means they turn to a node that isn't known."""
    found: List[Tuple[int, int, Optional[tuple]]] = []
    known = "|".join(sorted(map(re.escape, names), key=len, reverse=True)) or r"(?!)"
    for m in _CALLED.finditer(sentence):
        found.append((m.start(), m.end(), _path_of(m.group(1), names)))
    one = r"(?:%s|(?:%s)(?![\w/]))" % (_PATH, known)
    several = re.compile(r"\b(?:on|for|of)\s+(?:the\s+|these\s+|both\s+|all\s+)?(?:(?:\w+\s+){0,3}?(?:nodes?|lights?|cameras?)\s*,?\s+)?"
                         r"(?P<all>%s(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+)%s)*)" % (one, one), re.I)
    for m in several.finditer(sentence):
        paths = [_path_of(p, names) for p in re.findall(one, m.group("all"))]
        found.append((m.start(), m.end(), None if None in paths else tuple(p[0] for p in paths)))
    # "sand (soppath /obj/a, pathprefix /fx/sand)", also when no node has that name
    for m in re.finditer(r"(?<![\w/])([A-Za-z_]\w*)\s*\(|(?<![\w/])(%s)\s*:" % known, sentence):
        found.append((m.start(), m.end(), _path_of(m.group(1) or m.group(2), names)))
    # A new node without a name, or a name no node has: what follows isn't about the node before.
    for m in _NEW.finditer(sentence):
        found.append((m.start(), m.end(), None))
    for m in _ON_WORD.finditer(sentence):
        if m.group(1) not in names and m.group(1).lower() not in _SAME_NODE:
            found.append((m.start(), m.end(), None))
    for m in re.finditer(r"\b(?:inside|in|under)\s+(?:%s|it\b)" % _PATH, sentence, re.I):
        found.append((m.start(), m.end(), None))
    return sorted(found, key=lambda f: f[:2])


def _kind(m) -> str:
    return next(k for k in ("quoted", "numbers", "path", "word") if m.group(k))


def pairs(text: str, names: Dict[str, str]) -> List[Dict[str, Any]]:
    """``[{"nodes": (path, ...), "name", "kind", "value"}]`` in the order typed.
    ``names`` is ``{"ball": "/obj/sand/ball"}`` for the nodes that may be meant."""
    out: List[Dict[str, Any]] = []
    owner: Optional[tuple] = None
    for sentence in _sentences(text):
        if _CODE.search(sentence):
            owner = None
            continue
        turns = _owners(sentence, names)
        exact = not _NOT_EXACT.search(sentence)
        # "Set rows 96 and cols 192 on ball": the node comes last.
        last = turns[-1] if turns else None
        after = last is not None and _ORDER.match(sentence) and not _PAIR_NEAR.search(sentence[last[1]:])
        if after and len(turns) == 1:
            owner = last[2]
        for m in _PLACED.finditer(sentence) if exact else ():
            node = names.get(m.group("node"), m.group("node"))
            if node.startswith("/"):
                kind = _kind(m)
                out.append({"nodes": (node,), "name": m.group("name"), "kind": kind, "value": m.group(kind), "placed": True})
        for m in _PAIR.finditer(sentence):
            passed = [t for t in turns if t[1] <= m.start()]
            now = passed[-1][2] if passed else owner
            if exact and now and not any(t[0] <= m.start() < t[1] for t in turns):
                kind = _kind(m)
                out.append({"nodes": now, "name": m.group("name"), "kind": kind, "value": m.group(kind)})
        if turns:
            owner = turns[-1][2]
    return out


#: Something that reads like another setting after the node's name.
_PAIR_NEAR = re.compile(r"[A-Za-z_]\w*\s+(?:to\s+)?[-+]?\d|\bto\s+\S")


def _plain(number: float) -> str:
    return "%g" % number


def _same(held: float, asked: float) -> bool:
    return abs(held - asked) <= max(1e-6, 1e-4 * abs(asked))


def _parms(node, name: str) -> list:
    tup = node.parmTuple(name)
    if tup is not None and len(tup):
        return list(tup)
    parm = node.parm(name)
    return [parm] if parm is not None else []


def _labelled(node, label: str) -> list:
    """The one parameter with this label ("Exposure"), or nothing."""
    found = [p for p in node.parms() if p.parmTemplate().label().casefold() == label.casefold()]
    return found if len(found) == 1 else []


def _miss(node, pair) -> Optional[str]:
    """One sentence when the node holds something else, else None."""
    parms = _parms(node, pair["name"]) or (_labelled(node, pair["name"]) if pair.get("placed") else [])
    if not parms or any(p.keyframes() for p in parms):
        return None
    where, value, kind = "%s on %s" % (pair["name"], node.path()), pair["value"], pair["kind"]
    from synapse.server.parm_write import _entry, _menu
    menu = _menu(parms[0]) if len(parms) == 1 else []
    if menu and kind == "numbers":
        return None             # a position or a token: either may be meant
    if menu and kind in ("word", "quoted", "path"):
        word = value.strip("\"'").lower()
        asked = [pair_ for pair_ in menu if word in (pair_[0].lower(), pair_[1].lower())]
        held = parms[0].evalAsString()
        is_menu = getattr(parms[0].parmTemplate().type(), "name", lambda: "")() == "Menu"
        if asked and held not in [a[0] for a in asked]:
            return "%s is %s. You asked for %s" % (where, _entry(*next((e for e in menu if e[0] == held), (held, ""))),
                                                   _entry(*asked[0]))
        if asked or is_menu:
            return None
    if kind == "numbers":
        asked_numbers = [float(n) for n in re.findall(_NUM, value)]
        held_values = [p.eval() for p in parms]
        if len(asked_numbers) != len(parms) or not all(isinstance(h, (int, float)) for h in held_values):
            return None
        if all(_same(float(h), a) for h, a in zip(held_values, asked_numbers)):
            return None
        return "%s is %s. You asked for %s" % (where, " ".join(map(_plain, held_values)), " ".join(map(_plain, asked_numbers)))
    if len(parms) != 1 or not isinstance(parms[0].eval(), str):
        return None
    if kind == "word" and not re.search(r"[A-Z\d_]", value):
        return None             # "name the ...": most likely plain English
    asked_text = value.strip("\"'") if kind == "quoted" else value
    held_text = parms[0].eval()
    if asked_text in (held_text, parms[0].unexpandedString()) or asked_text.rstrip("/") == held_text.rstrip("/"):
        return None
    shown = '"%s"' % held_text if held_text else "empty"
    return "%s is %s. You asked for %s" % (where, shown if len(shown) < 90 else shown[:86] + '..."', asked_text)


def _wire_miss(hou, m, names) -> Optional[str]:
    from synapse.server import wiring
    ends = [_path_of(m.group(k), names) for k in ("source", "target")]
    source, target = (hou.node(path[0]) if path else None for path in ends)
    if source is None or target is None:
        return None
    wanted = m.group("number") or m.group("name")
    try:
        index = _ORDINAL.get(wanted.lower())
        index = wiring.input_index(target, wanted) if index is None else index
    except ValueError:
        return None             # no such input: the tool said so already
    if wiring.source_at(target, index) == source.path():
        return None
    asked = wiring.input_facts(target, index).get("input") or str(index)
    now = [i for i, n in enumerate(target.inputs() or ()) if n is not None and n.path() == source.path()]
    if not now:
        return "%s isn't wired into %s. You asked for input %s" % (source.path(), target.path(), asked)
    return "%s goes into input %s of %s. You asked for input %s" % (
        source.path(), wiring.input_facts(target, now[0]).get("input") or now[0], target.path(), asked)


def missed(hou, request: str, touched: Iterable[str]) -> List[str]:
    """A sentence for each value or wire the request names that the scene doesn't have.
    Main thread, reads only. ``touched``: the nodes this request made or changed."""
    from synapse.server import multiparm
    paths = [p for p in dict.fromkeys([*touched, *re.findall(r"(?<![\w/])" + _PATH, request)])][:MOST_NODES]
    nodes = {p: n for p, n in ((p, hou.node(p)) for p in paths) if n is not None}
    names: Dict[str, str] = {}
    for path in nodes:
        base = path.rsplit("/", 1)[-1]
        names[base] = path if base not in names else ""     # two nodes with one name: neither
    asked: Dict[tuple, Dict[str, Any]] = {}
    for pair in pairs(request, names):
        for path in pair["nodes"]:
            asked[(path, pair["name"])] = pair              # said twice: the last one counts
    lines: List[str] = []
    absent: Dict[str, List[str]] = {}
    for (path, name), pair in asked.items():
        node = nodes.get(path)
        if node is None:
            continue
        if re.search(r"\d", name) and not _parms(node, name):
            absent.setdefault(path, []).append(name)
            continue
        lines.append(_miss(node, pair) or "")
    for path, listed in absent.items():
        # Only a number the node could have: "primpattern3" while it holds two.
        real = [n for n in listed if multiparm.hint(nodes[path], [n])]
        if real:
            lines.append("%s %s not on %s yet, so %s not set" % (
                ", ".join(real), "is" if len(real) == 1 else "are", path, "it was" if len(real) == 1 else "they were"))
    for sentence in _sentences(request):
        if not _NOT_EXACT.search(sentence):
            lines += [_wire_miss(hou, m, names) or "" for m in _INTO.finditer(sentence)]
    return list(dict.fromkeys(line for line in lines if line))


def note(request: str, touched: List[str]) -> str:
    """The lines to show under the reply, or "". Reads the scene on the main thread."""
    from synapse.panel.change_claims import request_kind
    if not request or not touched or request_kind(request) != "edit":
        return ""
    import hou
    from synapse.server.main_thread import run_on_main
    lines = run_on_main(lambda: missed(hou, request, touched), label="panel:asked_values")
    more = len(lines) - MOST_LINES
    return "".join("\n\nCheck: %s." % line for line in lines[:MOST_LINES]) + (
        "\n\nCheck: %d more of the values you asked for aren't in the scene." % more if more > 0 else "")
