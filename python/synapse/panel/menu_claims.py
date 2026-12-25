"""Does a reply name a menu entry that the node isn't on?

"The cap and collar are polygon type" while both tubes were still primitives,
"an XY plane" while the grid lay in YZ: no number is wrong, so the checks in
``claim_check`` had nothing to compare. This reads the menus of the nodes this
request made or changed, and compares the entry the reply names with the one
the node holds.

A false note costs the artist's trust in the true ones, so an entry counts as
named only with the menu's own words beside it ("polygon type", "orientation
is YZ") or when it has a name of two words that means nothing else ("XY
plane"), and only in a sentence that states how things are.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional

#: Nodes read after one turn, and notes shown.
MOST_NODES, MOST_NOTES = 40, 4
#: A longer menu is a list of names (materials, files), not a setting.
_LONGEST_MENU = 12
_NOT_STATED = re.compile(r"\b(?:not|no|never|if|would|could|should|can|may|might|instead|from|was|were|"
                         r"want|options?|choices?|or|unless|rather|will|need|needs|you|your|try|switch|use|using|next|choose|pick|"
                         r"best|looks? (?:down|up|at)|to get|for a)\b|n't\b|'(?:ll|d)\b|^\W*(?:to|set|change|make|put)\b", re.I)


def read(hou: Any, paths: Iterable[str]) -> List[Dict[str, Any]]:
    """The menus of these nodes: ``{node, label, entries, held}``. Main thread."""
    from synapse.server.parm_write import _menu
    out = []
    for path in list(paths)[:MOST_NODES]:
        node = hou.node(path)
        for parm in node.parms() if node is not None else ():
            template = parm.parmTemplate()
            if getattr(template.type(), "name", lambda: "")() != "Menu" or not template.menuItems():
                continue
            entries = _menu(parm)
            if 2 <= len(entries) <= _LONGEST_MENU:
                out.append({"node": path, "label": template.label(), "entries": entries,
                            "held": parm.evalAsString()})
    return out


def _words(text: str) -> str:
    return " ".join(re.sub(r"[_\W]+", " ", text).lower().split())


def _patterns(menu, entry) -> tuple:
    """How a sentence names this entry about this menu: "orientation is YZ",
    then "polygon type" and "XY plane". Empty when it can't."""
    token, label = (_words(part) for part in entry)
    about = _words(menu["label"])
    if not label or not about:
        return ()
    word = "(?:%s)" % "|".join(sorted({re.escape(w) for w in (label, token) if w}, key=len, reverse=True))
    before = [word + r" (?:%s|%s)" % (re.escape(about), re.escape(about.split()[-1]))]
    parts = label.split()
    if len(parts) > 1 and min(map(len, parts)) > 1:
        before.append(re.escape(label))
    return (r"\b%s (?:(?:is|are|now|set|to|as|of) )*%s\b" % (re.escape(about), word),
            r"\b(?:%s)\b" % "|".join(before))


def _claimed(sentence: str, menu) -> List[tuple]:
    """The entries of ``menu`` the sentence names, longest first: "polygon soup"
    is not "polygon". In "Primitive Type is Polygon" the menu's own name holds
    an entry's word, so the plain form is read first and settles it."""
    patterns = [(entry, _patterns(menu, entry)) for entry in menu["entries"]]
    for form in (0, 1):
        found = []
        for entry, ways in patterns:
            hit = re.search(ways[form], sentence) if ways else None
            if hit:
                found.append((hit.end() - hit.start(), entry))
        if found:
            return [entry for _length, entry in sorted(found, key=lambda f: -f[0])]
    return []


def _names(path: str) -> List[str]:
    name = path.rsplit("/", 1)[-1]
    return [n for n in {name, name.rstrip("0123456789_")} if n]


def wrong(text: str, menus: List[Dict[str, Any]], told=()) -> List[str]:
    """One sentence for each menu entry the reply names and the node isn't on. A menu in
    ``told`` has a line already (asked_values.note)."""
    from synapse.panel.asked_values import covers
    from synapse.panel.change_claims import _plain
    out: List[str] = []
    for raw in re.split(r"(?<=[.!?;])\s+|\n+", _plain(text or "")):
        if raw.rstrip().endswith("?") or _NOT_STATED.search(raw):
            continue
        sentence = _words(raw)
        # "the sphere" is how a reply says sphere1.
        named = [m for m in menus if any(re.search(r"\b%s\b" % re.escape(_words(n)), sentence) for n in _names(m["node"]))]
        if not named and re.search(r"(?<![\w/])/(?:obj|stage|mat|out)/\w", raw):
            continue        # about a node this request didn't touch
        for menu in named or menus:
            # Without a name the sentence has to fit one node only.
            if not named and sum(m["entries"] == menu["entries"] for m in menus) > 1:
                continue
            said = _claimed(sentence, menu)
            held = next((e for e in menu["entries"] if e[0] == menu["held"]), None)
            if not said or held is None or held in said:
                continue
            by_name = re.search(r"\b%s\b" % re.escape(_words(menu["node"].rsplit("/", 1)[-1])), sentence)
            if not by_name and any(_claimed(sentence, m) and m["held"] in [e[0] for e in _claimed(sentence, m)]
                                 for m in (named or menus) if m is not menu):
                continue        # true of another node this request touched
            line = "%s on %s is %s, not %s" % (menu["label"], menu["node"], held[1] or held[0], said[0][1] or said[0][0])
            if line not in out and not covers(told, menu["node"], [menu["label"]]):
                out.append(line)
    return out[:MOST_NOTES]


def note(text: str, paths: List[str], told=()) -> str:
    """The lines to show under the reply, or "". Reads the scene on the main thread."""
    if not text or not paths:
        return ""
    import hou
    from synapse.server.main_thread import run_on_main
    lines = wrong(text, run_on_main(lambda: read(hou, paths), label="panel:menu_claims"), told)
    return "".join("\n\nCheck: %s." % line for line in lines)
