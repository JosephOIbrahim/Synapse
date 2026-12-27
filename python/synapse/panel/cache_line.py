"""For a question about caching that reaches the model in a scene without a File Cache: say so.

The local model told an artist to press "Save Fluid to Disk", which does not exist. ``line`` goes on
the scene block of its prompt. When the artist plainly asks for a cache, SYNAPSE answers itself
(``prompts/first_cache``) and no model is asked.
"""
from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

_ABOUT = re.compile(r"\bcach(?:e|es|ed|ing)\b|\b(?:sims?|simulations?|smoke|fluids?|cloth|fire)\b.*\bdis[kc]\b", re.I)
SAYS = ("This scene has no File Cache node, so nothing can be cached yet. No other button writes a simulation to disk. "
        "When the artist types \"cache the sim\", SYNAPSE offers to add one and asks before it writes")


def line(request):
    if not _ABOUT.search(request or ""):
        return ""
    from synapse.panel.named_node import _look
    from synapse.panel.prompt_world import _nodes

    def look(hou):
        nodes, whole, unlisted = _nodes(hou)
        kinds = {n.type().name().split("::")[0] for n in nodes}
        return whole and not unlisted and not kinds & {"filecache", "vellumio", "rop_geometry"}
    try:
        return SAYS if _look(look, 2.0, "panel:cache_line") else ""
    except (RuntimeError, AttributeError, ImportError, OSError, ValueError, TypeError):
        logger.debug("the scene was not read for a File Cache", exc_info=True)
        return ""
