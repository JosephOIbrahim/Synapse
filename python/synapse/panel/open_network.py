"""Which network the artist has open, when more than one editor is.

``hou.ui.paneTabOfType`` returns the first network editor it meets, which can be
a hidden tab, or the pane beside the one the artist works in. The model was then
told the wrong network. This picks an editor that is on screen, one that shows a
selected node before one that does not, and names the others.

Takes the ``hou`` module as an argument; never raises.
"""
from __future__ import annotations

import logging
from typing import Any, List, Sequence, Tuple

logger = logging.getLogger(__name__)


def open_networks(hou_mod: Any, selection: Sequence[str] = ()) -> Tuple[str, List[str]]:
    """``(the network to start from, other networks on screen)``; ``("", [])``
    when no editor can be read. A hidden tab counts only when none is on screen."""
    try:
        editors = [tab for tab in hou_mod.ui.paneTabs()
                   if tab.type() == hou_mod.paneTabType.NetworkEditor]
        shown = [tab for tab in editors if tab.isCurrentTab()] or editors[:1]
        paths: List[str] = []
        for tab in shown:
            node = tab.pwd()
            path = node.path() if node is not None else ""
            if path and path not in paths:
                paths.append(path)
    except Exception as exc:  # noqa: BLE001 -- the caller has a default
        logger.debug("open_network: %s", exc)
        return "", []
    if not paths:
        return "", []
    holding = {str(path).rpartition("/")[0] or "/" for path in selection}
    first = next((path for path in paths if path in holding), paths[0])
    return first, [path for path in paths if path != first]
