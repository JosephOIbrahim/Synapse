"""The node type an artist asks for by the name in the Tab menu.

Asked to add a mountain node, the local model answered that Houdini has none. ``line`` looks the
word up in the open Houdini, in the network the request is about, and says which type it is.
Exact names and labels only: a near miss here would send the model to the wrong node.
"""
from __future__ import annotations

import logging
import re

from synapse.core import type_suggest

logger = logging.getLogger(__name__)

_SECONDS = 2.0
_MOST = 3
#: "add a mountain node", "put an attribute noise sop after ...": the word node (or its kind) must be there.
_ASKED = re.compile(r"\b(?:add|make|create|put|insert|drop|place|use|try|need|want)\b(?: (?:me|in|down))? (?:a|an|the|another|one)(?: new)? "
                    r"(?P<what>[a-z][a-z0-9 _-]{1,40}?) (?:node|sop|lop)\b", re.I)
#: "a node", "another light": what stands between is no type.
_NO_TYPE = frozenset("new null same other different second next last first single simple".split())


def _plain(text):
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def _base(name):
    parts = name.split("::")
    if len(parts) > 1 and re.fullmatch(r"[0-9.]+", parts[-1]):
        parts = parts[:-1]
    return parts[-1]


def asked(request):
    """The words that name a type to add, without doubles."""
    said = (m.group("what").strip() for m in _ASKED.finditer(request or ""))
    return [w for w in dict.fromkeys(said) if w.lower() not in _NO_TYPE and len(w.split()) <= 4][:_MOST]


def known(words, catalog):
    """``[(words, type name, label)]`` for each that is exactly one type's name or label. ``catalog`` is name -> label."""
    out = []
    for word in words:
        hits = {n: label for n, label in catalog.items() if _plain(_base(n)) == _plain(word)} or \
               {n: label for n, label in catalog.items() if _plain(label) == _plain(word)}
        bases = {_base(n) for n in hits}
        if len(bases) == 1:             # versions of one type; two types with one label settle nothing
            out.append((word, bases.pop(), next(iter(hits.values()))))
    return out


def line(request, network, found=()):
    """"Node types asked for, in this Houdini: mountain (Mountain)", or ""."""
    words = asked(request)
    if not words:
        return ""
    where = [path.rpartition("/")[0] for path, _type in found] or [network]

    def look(hou):
        node = hou.node(where[0] or "/")
        kinds = node.childTypeCategory() if node is not None else None
        return known(words, type_suggest.live_catalog(kinds)) if kinds is not None else []
    from synapse.panel.named_node import _look
    try:
        hits = _look(look, _SECONDS, "panel:type_words")
    except (RuntimeError, AttributeError, ImportError, OSError, ValueError, TypeError):
        logger.debug("the node types the request names were not looked up", exc_info=True)
        return ""
    return "Node types asked for, in this Houdini: " + ", ".join("%s (%s)" % (n, label) for _w, n, label in hits) if hits else ""
