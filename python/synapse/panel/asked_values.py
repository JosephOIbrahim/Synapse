"""Is every value the artist typed in the scene now?

"Create a sphere called ball: type polymesh, rows 96" made the ball, left its type alone
and said "Done" (sand scene, 2026-12-24). No sentence in that reply named the type, so
nothing that checks the reply could catch it. This starts from the request instead: it
finds each "parameter value" pair and each "into the diffuseColor input", then reads the
node.

A false line costs the artist's trust in the true ones, so a pair counts only when

- the request is a plain order: once its settings, nodes and wires are taken out, only
  words from a short list are left (``_KNOWN``),
- the words say which node it belongs to, and that node exists,
- the node really has a parameter with that exact name, and
- the value can be compared: numbers, a path, quoted text, or an entry of the menu.

One word that isn't on the list keeps the whole request silent, since it may take a value
back. Animated parameters are passed over too.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

MOST_NODES, MOST_LINES = 40, 4

_PATH = r"/(?:obj|stage|mat|out|tasks|img|shop|ch)(?:/[\w.-]*\w)+"
_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?(?![\w%^*-]|\.\w)"
_NUMBERS = r"(?:[(\[{]\s*)?%s(?:(?:\s*,\s*|\s+)%s)*(?:\s*[)\]}])?" % (_NUM, _NUM)
_VALUE = r"""(?P<quoted>"[^"\n]*"|'[^'\n]*')|(?P<numbers>%s)|(?P<path>/[\w./$*-]*\w)|(?P<word>[A-Za-z_]\w*)""" % _NUMBERS
_NAME = r"(?P<name>[A-Za-z_]\w*)"
_PAIR = re.compile(r"%s(?:\s+to\s+|\s*[=:]\s*|\s+)(?:%s)" % (_NAME, _VALUE))
#: What may stand between two settings. Any other word ends the list: it may turn to another node.
_GLUE = re.compile(
    r"(?:[\s,:(]+|(?:and|also|with|use|using|set|change|make|its|the|these|this|values?|param(?:eter)?s?)\b"
    r"|wired\s+(?:in\s+)?(?:after|before|into)\s+[\w/.]*\w)*", re.I)
#: What may follow a value. "85 mm", "1 0 0 relative to it" and "10^2" are not the value as typed.
_ENDS = re.compile(r"\s*(?:$|[,.;:)!?]|and\b(?!\s*[-+.\d])|(?:on|for|of|in)\b|(?!(?:to|and|plus|minus|times|over|x|by)\s)(?=[A-Za-z_]\w*\s+(?:[-+.\d/\"']|to\s)))", re.I)
_LEAD = re.compile(r"\W*(?:(?:please|now|also|next|finally|then|and|(?:can|could|would|will)\s+you"
                   r"|in(?:side)?\s+/(?:obj|stage|mat|out)(?:/[\w.-]*\w)*)[\s,]+)*", re.I)
_ORDER = re.compile(r"(?:set|change|use|make|give\s+it|with)\b", re.I)
_POLITE = re.compile(r"^\W*(?:please\s+)?(?:can|could|would|will)\s+you\b[^?]*\?\W*$", re.I)
#: A line is given only when every word of the request is one of these, after its settings,
#: wires, nodes and new nodes are taken out. Lists of words that take a value back never
#: ended: "back to the old one", "take the rim down to 2", "with cols at 2 before you do".
_KNOWN = frozenset("""a an and also called change connect into in inside it its of on parameter parameters param params parm parms
    please set setting settings the then these this to use using value values with you your""".split())
_NODE_WORD = r"(?:nodes?|lights?|cameras?|materials?|objects?)"
_TAKEN_OUT = [re.compile(p, re.I) for p in (
    r"^\W*(?:please\s+)?(?:can|could|would|will)\s+you\b",
    r"\b(?:create|add|make|build)\s+(?:a|an)\s+(?:\w+\s+)?(?:light|camera|material)\s*:(?=\s*(?:a|an)\s)",
    r"\b(?:create|add|make|build)\s+(?:a|an|another)\s+(?:new\s+)?(?:\w+\s+){0,3}?(?:called|named)\s+[\"']?\w+[\"']?",
    r"\b(?:a|an)\s+(?:\w+\s+){1,2}?(?:called|named)\s+[\"']?\w+[\"']?",
    r"\b(?:put|set|turn\s+on)\s+(?:the|its)\s+(?:display|render)\s+flag(?:\s+on(?:\s+(?:it|\w+))?)?",
    r"\b(?:these|the|both|all)\s+(?:(?:two|three|four|five|six)\s+)?(?:area\s+)?%s" % _NODE_WORD,
    r"\bwired\s+after\b(?:\s+\w+)?",
    r"\b(?:connect|and)\s+[A-Za-z_]\w*\s+into\b",
    r"\b(?:first|second|third|fourth)\s+input\b|\binput\s+\d+\b")]
#: A whole sentence, or the end of one, that asks for something else and changes no value.
_CLOSING = re.compile(
    r"(?:^|[,;]|\b(?:and|then))\s*(?:(?:please|then|and)\s+)*(?:"
    r"(?:save|render|cook)(?:\s+(?:it|the\s+(?:hip|file|scene)|a\s+(?:quick\s+)?(?:test|frame)))?(?:\s+after(?:wards)?)?"
    r"|(?:take|grab)\s+a\s+(?:screenshot|snapshot)|show\s+me(?:\s+(?:it|the\s+result))?"
    r"|(?:let\s+me\s+know|tell\s+me)(?:\s+when\s+(?:it's|it\s+is|you're)\s+done)?|tell\s+me\s+what\s+you\s+(?:set|did|see)"
    r"|(?:do\s+not|don't)\s+(?:change|touch|move|edit|add)\s+anything\s+else"
    r"|check\s+(?:that\s+)?it(?:\s+looks\s+(?:right|good|fine))?|thanks|thank\s+you|thx|pls|please)\s*[.!]*\s*$", re.I)
#: "sphere gets sizex 3" turns to the sphere.
_VERBS = {"gets", "get", "has", "have", "is", "are", "needs", "takes", "wants", "goes"}
_CALLED = re.compile(r"\b(?:called|named)\s+[\"']?([A-Za-z_]\w*)[\"']?(?P<more>(?:\s*,\s*\w+)*,?\s+and\s+\w+\s*(?:[.,;]|$))?")
_NEW = re.compile(r"\b(?:(?:create|add|make|build|place|drop|insert)\s+(?:a|an|another|one|two|three|four|the|some)\b"
                  r"|(?:a|an|another)\s+(?:\w+\s+){0,2}(?:node|light|camera|object|material)\b)", re.I)
_ON_WORD = re.compile(r"\b(?:on|for)\s+(?:the\s+)?(?:node\s+)?([A-Za-z_]\w*)", re.I)
_WIRES = re.compile(r"\b(?:connect|wire|plug|feed)\b", re.I)
_NO_VALUE = {"on", "of", "for", "param", "parameter", "parm", "value"}
_OTHER_WIRES = re.compile(r"\b(?:wired|inputs?|into|connect)\b", re.I)
_ORDINAL = {"first": 0, "second": 1, "third": 2, "fourth": 3}
_INTO = re.compile(
    r"\bconnect\s+(?:the\s+)?(?:(?P<out>\w+)\s+output\s+of\s+)?(?P<source>%s|[A-Za-z_]\w*)\s+(?:in)?to\s+"
    r"(?:(?:the\s+|its\s+)?(?P<name>[A-Za-z_]\w*)\s+input|(?:the\s+)?input\s+(?P<number>\d+))"
    r"(?:\s+of\s+(?P<target>%s|[A-Za-z_]\w*))" % (_PATH, _PATH), re.I)


def _clauses(text: str) -> List[str]:
    sentences = re.split(r"(?<=[.!?])\s+|\n+", text or "")
    return [c for s in sentences for c in re.split(r"(?:\s*[,;]\s*|\s+)(?:and\s+)?then\b[\s,]*|;\s+", s) if c.strip()]


def _path_of(name: str, names: Dict[str, str]) -> Optional[tuple]:
    path = names.get(name) or (name if name.startswith("/") else "")
    return (path,) if path else None


def _several(names: Dict[str, str]) -> Tuple[str, str]:
    """Patterns for one node and for a list of them, by path or by a known name."""
    known = "|".join(sorted(map(re.escape, names), key=len, reverse=True)) or r"(?!)"
    one = r"(?:%s|(?<![\w/])(?:%s)(?![\w/]))" % (_PATH, known)
    kind = r"(?:(?:the|these|both|all|my)\s+)*(?:(?:\w+\s+){0,3}?(?:nodes?|lights?|cameras?|materials?)\s*,?\s+)?"
    return one, r"%s(?P<all>%s(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+)%s)*)(?:\s+(?:node|light|camera|material)\b)?" % (kind, one, one)


def _listed(found: str, one: str, names: Dict[str, str]) -> Optional[tuple]:
    paths = [_path_of(p, names) for p in re.findall(one, found)]
    return None if None in paths else tuple(p[0] for p in paths)


def _owners(clause: str, names: Dict[str, str]) -> List[Tuple[int, int, Optional[tuple], bool]]:
    """``[(start, end, paths, on)]``: where the words turn to a node, and which.
    ``None`` for the paths means a node that isn't known. ``on``: "on ball"."""
    found: List[Tuple[int, int, Optional[tuple], bool]] = []
    one, several = _several(names)
    for m in _CALLED.finditer(clause):
        found.append((m.start(), m.end(1), None if m.group("more") else _path_of(m.group(1), names), False))
    for m in re.finditer(r"\b(?:on|for|of)\s+" + several, clause, re.I):
        found.append((m.start(), m.end(), _listed(m.group("all"), one, names), True))
    # "sand (soppath /obj/a, pathprefix /fx/sand)", also when no node has that name
    for m in re.finditer(r"(?<![\w/])([A-Za-z_]\w*)\s*(?:\((?!\s*[-+.\d])|:)", clause):
        if clause[m.end() - 1] == "(" or m.group(1) in names:
            found.append((m.start(), m.end(), _path_of(m.group(1), names), False))
    # A new node without a name, or a name no node has: what follows isn't about the node before.
    found += [(m.start(), m.end(), None, False) for m in _NEW.finditer(clause)]
    taken = [f[0] for f in found]
    found += [(m.start(), m.end(), None, True) for m in _ON_WORD.finditer(clause) if m.start() not in taken]
    return sorted(found, key=lambda f: f[:2])


def _kind(m) -> str:
    return next(k for k in ("quoted", "numbers", "path", "word") if m.group(k))


def _run(clause: str, start: int, stop: int) -> Tuple[List[Dict[str, Any]], int]:
    """The settings listed from ``start``, up to the first word that is neither a
    setting nor glue, and where the list ended."""
    out: List[Dict[str, Any]] = []
    # "called knob: ..." is found twice and the two overlap, so the next turn can begin
    # before this one ends. From Python 3.14.11 on a match on such a range is None.
    while start <= stop:
        start = _GLUE.match(clause, start, stop).end()
        m = _PAIR.match(clause, start, stop)
        if not m or not _ENDS.match(clause, m.end()) or (m.group("word") or "").lower() in _VERBS:
            return out, start
        out.append({"name": m.group("name"), "kind": _kind(m), "value": m.group(_kind(m))})
        start = m.end()
    return out, start


def pairs(text: str, names: Dict[str, str]) -> List[Dict[str, Any]]:
    """``[{"nodes": (path, ...), "name", "kind", "value"}]`` in the order typed.
    ``names`` is ``{"ball": "/obj/sand/ball"}`` for the nodes that may be meant."""
    read = _read(text, names)
    return [pair for _clause, given in read for pair in given] if _plain_order(text, names, read) else []


def _elsewhere(read, names: Dict[str, str]) -> bool:
    """"base in /obj/other": a place that holds none of the nodes, or that nothing is known about."""
    places = {*names.values()}
    for clause, given in read:
        for m in re.finditer(r"\b(in|inside|into|under|within)\s+(?:the\s+)?(%s|/(?:obj|stage|mat|out))(?![\w/])" % _PATH, clause, re.I):
            inside = [path for pair in given for path in pair["nodes"]]
            if not all(path.startswith(m.group(2) + "/") for path in inside) or not (inside or any(
                    p.startswith(m.group(2)) for p in places)):
                return True
    return False


def _plain_order(text: str, names: Dict[str, str], read) -> bool:
    """Every word of the request is understood, so no other word can change a value; every
    setting in it has a node; and no setting is given two values."""
    found = [pair for _clause, given in read for pair in given]
    if _elsewhere(read, names):
        return False
    if "?" in text and not _POLITE.match(text):
        return False
    known = {*names, *(m.group(1) for m in _CALLED.finditer(text))}
    given = {pair["name"] for pair in found}
    if any("+" in re.sub(r"e\+", "e", pair["value"]) for pair in found if pair["kind"] == "numbers"):
        return False            # "to +1": one more, or 1
    # "Change that to 1": read as a setting called "that".
    if {g.lower() for g in given} & (_KNOWN | {"that", "them", "those", "both", "all"}):
        return False
    values: Dict[tuple, str] = {}
    if any(values.setdefault((path, pair["name"].lower()), pair["value"]) != pair["value"]
           for pair in found for path in pair["nodes"]):
        return False
    settings = re.compile(r"(?<![\w/.])(?:%s)(?:\s+to\s+|\s*[=:]\s*|\s+)(?:%s)" % (
        "|".join(sorted(map(re.escape, given), key=len, reverse=True)) or r"(?!)", _VALUE))
    ends = re.compile(r"(?:\bfrom\s+%s\s+)?\bto\s+(?:%s)(?=\s*(?:$|[,.;!?]|and\b))" % (_NUM, _VALUE))
    placed = {pair["value"] for pair in found if pair.get("placed")}
    # "the light rim", "rim node", "rim's expo". But "rim's material" and "rim input" are other nodes.
    one = r"(?:/(?:obj|stage|mat|out|tasks|img|shop|ch)(?:/[\w.-]*\w)*|%s)" % (
        "|".join(sorted(map(re.escape, known), key=len, reverse=True)) or r"(?!)")
    named = re.compile(r"(?:\b%s\s+)?(?<![\w/])%s(?![\w/])(?!'s)(?:\s+nodes?\b)?" % (_NODE_WORD, one))
    owned = re.compile(r"(?<![\w/])%s's\s+(?P<its>%s)(?!\w)" % (one, "|".join(map(re.escape, given)) or r"(?!)"))
    on_it = re.compile(r"\b(?:on|for|of)\s+(?:the\s+)?" + named.pattern)
    counted = 0
    for clause in _clauses(text):
        whole = clause = _CLOSING.sub("", clause)
        if (_NEW.search(clause) or _CALLED.search(clause)) and on_it.search(clause):
            return False        # "a node called crate on base with rows 40": whose rows?
        clause = owned.sub(r"\g<its>", _INTO.sub(" ", clause))
        # "rows on base to 40" isn't rows with the value "on", nor "the f parameter of" a value.
        taken = [m for m in settings.finditer(clause)
                 if _ENDS.match(clause, m.end()) and (m.group("word") or "").lower() not in _NO_VALUE]
        clause = _without(clause, taken)
        put = [m for m in ends.finditer(clause) if m.group(_kind(m)) in placed]
        clause = _without(clause, put)
        counted += len(taken) + len(put)
        for pattern in _TAKEN_OUT:
            clause = pattern.sub(" ", clause)
        words = re.findall(r"\w+|[^\w\s,.;:()!?]", named.sub(" ", clause))
        if not all(w.lower() in _KNOWN or w in given for w in words):
            return False
        if words and clause == whole:
            return False        # "Then change it.": an order, but not which
    return counted == len(found)


def _without(text: str, matches) -> str:
    for m in reversed(matches):
        text = text[:m.start()] + " " + text[m.end():]
    return text


def _read(text: str, names: Dict[str, str]) -> List[Tuple[str, List[Dict[str, Any]]]]:
    """Each clause with the settings it gives."""
    read: List[Tuple[str, List[Dict[str, Any]]]] = []
    one, several = _several(names)
    param = r"\s+(?:param(?:eter)?\s+|parm\s+|value\s+)?"
    # "Set timescale on /obj/a/solver to 0.5", "Set the Exposure of /stage/key to 4.5", "Set ball's rows to 40"
    placed = re.compile(r"(?:the\s+|its\s+)*(?:%s%s(?:on|of|for)\s+%s|(?P<whose>%s)'s\s+(?P<its>[A-Za-z_]\w*))"
                        r"\s+(?:from\s+%s\s+)?to\s+(?:%s)" % (_NAME, param, several, one, _NUM, _VALUE), re.I)
    owner: Optional[tuple] = None
    for clause in _clauses(text):
        before, owner = owner, None
        out: List[Dict[str, Any]] = []
        read.append((clause, out))
        start = _LEAD.match(clause).end()
        order = _ORDER.match(clause, start)
        turns = _owners(clause, names)
        if order:
            at, first = order.end(), True
            while True:
                m = placed.match(clause, re.compile(r"(?:[\s,]|(?:and|set|change)\b)*", re.I).match(clause, at).end())
                if not m or not _ENDS.match(clause, m.end()):
                    break
                first, at = False, m.end()
                owner = _listed(m.group("all") or m.group("whose"), one, names)
                if owner:
                    out.append({"nodes": owner, "name": m.group("name") or m.group("its"), "kind": _kind(m),
                                "value": m.group(_kind(m)), "placed": True})
            if not first:
                later = [t for t in turns if t[0] >= at]
                run, _end = _run(clause, at, later[0][0] if later else len(clause))
                if owner and not later:
                    out += [dict(p, nodes=owner) for p in run]
                elif later:
                    owner = None
                continue
        if not turns:
            # "... called ball. Set rows 96, cols 192.": still about the ball.
            if order and before:
                run, end = _run(clause, start, len(clause))
                if run and not clause[end:].strip(" .!)"):
                    owner = before
                    out += [dict(p, nodes=owner) for p in run]
            continue
        if order and turns[0][3]:
            # "Set rows 96 and cols 192 on ball, and rows 4 on cube": each node comes last.
            at = start
            for t in turns:
                run, end = _run(clause, at, t[0]) if t[3] else ([], -1)
                if t[2] and end == t[0]:
                    out += [dict(p, nodes=t[2]) for p in run]
                at = t[1]
            owner = turns[-1][2] if not clause[at:].strip(" .!)") else None
        else:
            for i, t in enumerate(turns):
                if t[2]:
                    run, _end = _run(clause, t[1], turns[i + 1][0] if i + 1 < len(turns) else len(clause))
                    out += [dict(p, nodes=t[2]) for p in run]
            owner = turns[-1][2]
        if _WIRES.search(clause):
            owner = None
    return read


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
    if value.strip("\"'").lower() in ("default", "defaults"):
        return None             # back to what it was
    if kind == "word" and not re.search(r"[A-Z\d_]", value):
        return None             # "name the ...": most likely plain English
    asked_text = value.strip("\"'") if kind == "quoted" else value
    held_text = parms[0].eval()
    if (asked_text in (held_text, parms[0].unexpandedString()) or asked_text.strip("/") == held_text.strip("/")
            or re.search(r"[$`]", asked_text)):
        return None
    shown = '"%s"' % held_text if held_text else "empty"
    return "%s is %s. You asked for %s" % (where, shown if len(shown) < 90 else shown[:86] + '..."', asked_text)


def _wire(nodes, m, names) -> Optional[tuple]:
    """``(source path, target path, input number, input as typed)``, or None when one isn't known."""
    from synapse.server import wiring
    source, target = (_path_of(m.group(k), names) for k in ("source", "target"))
    if not source or not target or source[0] not in nodes or target[0] not in nodes:
        return None
    wanted = m.group("number") or m.group("name")
    try:
        index = _ORDINAL.get(wanted.lower())
        index = wiring.input_index(nodes[target[0]], wanted) if index is None else index
    except ValueError:
        return None             # no such input: the tool said so already
    return source[0], target[0], index, wanted


def _wire_miss(source, target, index: int, counted: bool = False) -> Optional[str]:
    from synapse.server import wiring
    if wiring.source_at(target, index) == source.path():
        return None
    asked = wiring.input_facts(target, index).get("input") or str(index)
    now = [i for i, n in enumerate(target.inputs() or ()) if n is not None and n.path() == source.path()]
    if counted and index - 1 in now:
        return None             # "input 1" may be the first one
    if not now:
        return "%s isn't wired into %s. You asked for input %s" % (source.path(), target.path(), asked)
    return "%s goes into input %s of %s. You asked for input %s" % (
        source.path(), wiring.input_facts(target, now[0]).get("input") or now[0], target.path(), asked)


def _all_names(node, name: str) -> frozenset:
    """The ways another line or a call may name this setting: "t", "tx", "Translate"."""
    parms = _parms(node, name) or _labelled(node, name)
    return frozenset([name, *(p.name() for p in parms), *(p.parmTemplate().label() for p in parms)])


def covers(told, node, names) -> bool:
    """These settings of this node are all named in lines already shown (``told``)."""
    known = set().union(*(said for path, said in told or () if path == node))
    return bool(names) and all(isinstance(n, str) and n in known for n in names)


def covers_call(told, name, given) -> bool:
    """The same, for what a call was to set or wire. A keyframe or an expression on the
    same setting is another matter, and so is a wire into another input."""
    if not told or not isinstance(given, dict):
        return False
    if name == "houdini_connect_nodes":
        into = next((given[k] for k in ("target_input", "input_index") if given.get(k) is not None), 0)
        return covers(told, given.get("target"), [given.get("source"), "input %s" % into])
    if name != "houdini_set_parm":
        return False
    parms = given.get("parms")
    return covers(told, given.get("node") or given.get("node_path") or given.get("path"),
                  list(parms) if isinstance(parms, dict) else [given["parm"]] if given.get("parm") else [])


def missed(hou, request: str, touched: Iterable[str]) -> List[str]:
    """A sentence for each value or wire the request names that the scene doesn't have.
    Main thread, reads only. ``touched``: the nodes this request made or changed."""
    return list(dict.fromkeys(line for line, _path, _said in _misses(hou, request, touched)))


def _misses(hou, request: str, touched: Iterable[str]) -> List[Tuple[str, str, frozenset]]:
    """``missed``, each with the node and the names of the settings it is about."""
    from synapse.server import multiparm
    paths = [p for p in dict.fromkeys([*touched, *re.findall(r"(?<![\w/])" + _PATH, request)])][:MOST_NODES]
    nodes = {p: n for p, n in ((p, hou.node(p)) for p in paths) if n is not None}
    names: Dict[str, str] = {}
    for path in nodes:
        base = path.rsplit("/", 1)[-1]
        names[base] = path if base not in names else ""     # two nodes with one name: neither
    for m in _CALLED.finditer(request):
        # Asked for "rim", and Houdini made "rim1" beside an older rim: which one is meant isn't clear.
        if any(re.fullmatch(re.escape(m.group(1)) + r"\d+", base) for base in names):
            names[m.group(1)] = ""
    asked: Dict[tuple, Dict[str, Any]] = {}
    for pair in pairs(request, names):
        for path in pair["nodes"]:
            asked[(path, pair["name"])] = pair
    out: List[Tuple[Optional[str], str, frozenset]] = []
    absent: Dict[str, List[str]] = {}
    # "Set t to 0 4 0, then ty to 1", "Exposure to 3, then expo to 0": one parameter, two values.
    held = [(path, parm.name()) for path, name in asked if path in nodes for parm in _parms(nodes[path], name) or _labelled(nodes[path], name)]
    if len(set(held)) < len(held):
        return []
    for (path, name), pair in asked.items():
        node = nodes.get(path)
        if node is None:
            continue
        if re.search(r"\d", name) and not _parms(node, name):
            absent.setdefault(path, []).append(name)
            continue
        if not _parms(node, name) and not pair.get("placed"):
            return []           # "0 1 0 relative to base" isn't a setting called "relative"
        out.append((_miss(node, pair), path, _all_names(node, name)))
    for path, listed in absent.items():
        # Only a number the node could have: "primpattern3" while it holds two.
        real = [n for n in listed if multiparm.hint(nodes[path], [n])]
        if real:
            out.append(("%s %s not on %s yet, so %s not set" % (
                ", ".join(real), "is" if len(real) == 1 else "are", path, "it was" if len(real) == 1 else "they were"),
                path, frozenset(real)))
    # A node wired in after another may rightly take over a wire typed earlier, and any
    # other word about inputs may move one: "then use input 0".
    if _plain_order(request, names, _read(request, names)) and not _OTHER_WIRES.search(_INTO.sub(" ", request)):
        wires = [_wire(nodes, m, names) for clause in _clauses(request) for m in _INTO.finditer(clause)]
        # Two wires from one node, or into one input: the second may be a move.
        ends = [(w[1], end) for w in wires if w for end in (w[0], w[2])]
        if None not in wires and len(set(ends)) == len(ends):
            for source, target, index, wanted in wires:
                out.append((_wire_miss(nodes[source], nodes[target], index, wanted.isdigit()), target,
                            frozenset([source, "input %s" % wanted, "input %s" % index])))
    return [miss for miss in out if miss[0]]


def note(request: str, touched: List[str], told: Optional[list] = None) -> str:
    """The lines to show under the reply, or "". Reads the scene on the main thread.
    ``told`` receives what the lines are about, so no other line repeats it."""
    from synapse.panel.change_claims import _CONTEXT
    request = _CONTEXT.sub("", (request or "").replace("\u2019", "'")).strip()
    if not request or not touched or request.startswith("[SYNAPSE "):
        return ""
    import hou
    from synapse.server.main_thread import run_on_main
    misses = run_on_main(lambda: _misses(hou, request, touched), label="panel:asked_values")
    lines = list(dict.fromkeys(line for line, _path, _said in misses))
    if told is not None:
        told += [(path, said) for line, path, said in misses if line in lines[:MOST_LINES]]
    more = len(lines) - MOST_LINES
    return "".join("\n\nCheck: %s." % line for line in lines[:MOST_LINES]) + (
        "\n\nCheck: %d more of the values you asked for aren't in the scene." % more if more > 0 else "")
