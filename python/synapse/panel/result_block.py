"""What stands under a reply: the nodes it changed, and how many of its lines need a look. Pure: no Qt, no hou."""
from __future__ import annotations

import html
from typing import Iterable, List, Sequence

from synapse.panel.designsystem import tokens as t

MOST_NODES = 6
CHECKS = "checks:"                      # the link that shows the first "Check:" line of the reply
UNDO = "undo:"                          # the link that takes the request back
_BEGINS = "Check: "


def nodes(record, readback=None) -> List[str]:
    """The nodes a turn made or changed and that are still there, the new ones first."""
    gone = set((readback or {}).get("missing") or ())
    seen = [p for key in ("made", "changed") for p in (record or {}).get(key) or () if isinstance(p, str) and p]
    return [p for p in dict.fromkeys(seen) if p not in gone]


def _names(paths: Sequence[str]) -> List[str]:
    """The last part of each path, with its parent where two would read the same."""
    short = [p.rstrip("/").rpartition("/")[2] or p for p in paths]
    return ["/".join(p.split("/")[-2:]) if short.count(s) > 1 else s for p, s in zip(paths, short)]


def nodes_html(paths: Sequence[str]) -> str:
    """Their names as links that select the node in the network editor. "" for none."""
    shown = list(zip(paths, _names(paths)))[:MOST_NODES]
    links = ['<a href="node:%s" style="color:%s; text-decoration:none;">%s</a>' % (
        html.escape(path, quote=True), t.SIGNAL, html.escape(name).replace(" ", "&#160;")) for path, name in shown]
    more = len(paths) - len(shown)
    return " &#160; ".join(links + (["and %d more" % more] if more > 0 else []))


def checks(messages) -> int:
    """How many lines SYNAPSE put under the newest reply that say to look at something.
    The model's own words don't count, whatever they begin with."""
    from synapse.panel.history_view import lines_of
    said = "\n".join(line["text"] for line in lines_of(messages[-1])) if messages else ""
    return sum(part.lstrip().startswith(_BEGINS) for part in said.split("\n"))


def checks_html(count: int) -> str:
    if not count:
        return ""
    return '<a href="%s" style="color:%s; text-decoration:none;">%s</a>' % (
        CHECKS, t.WARN, "1 thing to check in the reply" if count == 1 else "%d things to check in the reply" % count)


def undo_html() -> str:
    return '<a href="%s" style="color:%s; text-decoration:none;">Undo&#160;that</a>' % (UNDO, t.SIGNAL)


def has_change_list(text: str) -> bool:
    """Whether the scene's own list of changes ends the reply (scene_recipes/receipt.py)."""
    return "\n### Changes this turn in " in text


def without(text: str, lines: Iterable[str]) -> str:
    """``text`` without paragraphs that are said again right under it."""
    drop = {line.strip() for line in lines}
    return "\n\n".join(p for p in text.split("\n\n") if p.strip() not in drop)
