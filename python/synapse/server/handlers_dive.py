"""houdini_dive -- where a value comes from, why a change did not show, what a node reaches,
whether a .onnx model fits the node that uses it, and whether SYNAPSE set a value.

Reads on Houdini's main thread through :mod:`synapse.server.dive_read`, the same reader the
panel's typed questions use. This tool never cooks: when an answer needs a cook, the reply names
the nodes that would cook and stops there, because only the artist can say yes to that.
"""
from __future__ import annotations

from typing import Dict

from ..core.aliases import resolve_param_with_default
from ..core.errors import HoudiniUnavailableError, SynapseUserError

try:
    import hou  # type: ignore

    HOU_AVAILABLE = True
except ImportError:  # pragma: no cover -- the no-hou test environment
    hou = None  # type: ignore
    HOU_AVAILABLE = False


#: Steps sent back as data. A node with thousands of readers would fill a client's context.
MOST_STEPS = 200
#: And the other lists beside them: places not read, checks, notes.
MOST_LISTED = 50
#: The longest ``what`` and ``node`` taken. Both are said back in the reply.
LONGEST_WHAT, LONGEST_NODE = 200, 1000


class DiveHandlerMixin:
    def _handle_dive(self, payload: Dict) -> Dict:
        from . import dive_read

        ask = str(resolve_param_with_default(payload, "ask", "") or "").strip().lower()
        node = str(resolve_param_with_default(payload, "node", "") or "").strip()
        what = str(payload.get("what") or "").strip()
        if len(what) > LONGEST_WHAT or len(node) > LONGEST_NODE:
            raise SynapseUserError(f"what can be {LONGEST_WHAT} characters and node {LONGEST_NODE}; "
                                   "name one value, setting or path")
        if ask not in dive_read.KINDS:
            raise SynapseUserError(f"ask must be one of {', '.join(dive_read.KINDS)}, not {ask[:40]!r}")
        if ask == "model" and not node:
            node, what = "/", what or "scene"
        if ask == "model" and what not in ("", "expects", "scene"):
            raise SynapseUserError("For a model, what is expects, scene, or left out to check whether it fits")
        if not node:
            raise SynapseUserError("node must be the path of a node, a setting or a primitive")
        if ask == "trace" and not what:
            raise SynapseUserError("A trace needs what: the value to follow, such as Cd or exposure")
        if not HOU_AVAILABLE:
            raise HoudiniUnavailableError()
        from .main_thread import _SLOW_TIMEOUT, quiet_history, run_on_main

        def read():
            with quiet_history(hou):
                return dive_read.read(hou, ask, node, what)

        return _plain(run_on_main(read, timeout=_SLOW_TIMEOUT, label=f"dive:{ask}"))


def _plain(reply) -> Dict:
    """``state`` first, so a client can tell an answer from a question without reading the text."""
    if reply.choose and reply.options:
        return {"ask": reply.kind, "state": "choose", "choose": reply.choose, "options": list(reply.options),
                "text": " ".join(p for p in (reply.says, "Several fit. Ask again with one of these.") if p)}
    if reply.answer is None:
        return {"ask": reply.kind, "state": "no_answer", "text": reply.says}
    from ..dive.facts import as_dict
    from ..panel import dive_words

    text = dive_words.text(dive_words.story(reply.kind, reply.answer, reply.stage, reply.setting_of))
    if reply.note:
        text = reply.note + "\n\n" + text
    out = {"ask": reply.kind, "state": reply.answer.state, "text": text, "answer": as_dict(reply.answer)}
    for key, value in list(out["answer"].items()):
        most = MOST_STEPS if key == "steps" else MOST_LISTED
        if isinstance(value, list) and len(value) > most:
            out["answer"][key], out[f"{key}_left_out"] = value[:most], len(value) - most
    if reply.would_cook:
        if reply.kind == "why":
            out["text"] += "\n\nThe artist can type \"/why %s\": SYNAPSE then asks before it cooks, and settles it." % reply.answer.source
        out["would_cook"] = list(reply.would_cook[:MOST_LISTED])
        if len(reply.would_cook) > MOST_LISTED:
            out["would_cook_left_out"] = len(reply.would_cook) - MOST_LISTED
    return out
