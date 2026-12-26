"""Which node put a prim on the stage, for the click on a line. Only from nodes that are cooked, and "" when in doubt.

Asking a node for its stage moves the stage of the nodes below it, so nothing else may hold one meanwhile.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, Dict, Iterable

from ..dive import walk

logger = logging.getLogger(__name__)
SECONDS, NODES = 2.0, 300


def nodes(hou: Any, start: str, output: int, paths: Iterable[str], stopped: Callable = None) -> Dict[str, str]:
    """``{prim path: node path}`` for the prims whose maker was found. Going up from ``start``, a prim's maker is the
    last node that has it: what feeds that node doesn't. Below a closed file or a payload, the nearest prim counts."""
    first = walk.ask(hou, "node", None, start)
    until, seen, found, stands_for = time.perf_counter() + SECONDS, {}, {}, {}

    def has(node, out, wanted, below_clean):
        """The ones of ``wanted`` that are on the node's stage, or None when it would have to cook."""
        if not (walk.cooked(node) or walk.type_name(node) in walk.ALWAYS_DIRTY and (below_clean or walk.held_below(node))):
            return None
        key = (node.path(), out)
        if key not in seen:
            stage = node.stage(output_index=out) if out else node.stage()
            if not stage:
                return None
            seen[key] = {p for p in stands_for.values() or wanted if stage.GetPrimAtPath(p)}
        return seen[key] & set(wanted)

    try:
        if first is None or not walk.cooked(first) and not walk.held_below(first):
            return {}
        stage = first.stage(output_index=output) if output else first.stage()
        for path in dict.fromkeys(p for p in paths if p.startswith("/")):
            at = path
            while at and not stage.GetPrimAtPath(at):
                at = at.rpartition("/")[0]
            if at:
                stands_for[path] = at
        del stage
        todo, met = [(first, output, frozenset(stands_for.values()))], 0
        while todo and time.perf_counter() < until and met < NODES and not (stopped and stopped()):
            node, out, wanted = todo.pop()
            met += 1
            above, unknown = {}, False
            for feed in walk.inputs(node):
                if feed.node is None or not wanted:
                    continue
                there = has(feed.node, feed.output, wanted, True)
                unknown = unknown or there is None
                for path in there or ():
                    above.setdefault(path, feed)
            for path in wanted - set(above):
                if not unknown:
                    found[path] = node.path()
            by_feed = {}
            for path, feed in above.items():
                by_feed.setdefault((feed.node.path(), feed.output), (feed, set()))[1].add(path)
            todo += [(feed.node, feed.output, frozenset(some)) for feed, some in by_feed.values()]
    except Exception:  # noqa: BLE001 -- a line without its node is still true
        logger.debug("shot: the makers were not found", exc_info=True)
    return {path: found[at] for path, at in stands_for.items() if at in found}
