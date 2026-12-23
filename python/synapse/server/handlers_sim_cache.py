"""synapse_sim_cache -- estimate, run, check or stop one File Cache SOP's cache.

Checks the payload and calls :func:`synapse.sims.cache_control.for_tool` on Houdini's
main thread. ``run`` starts a write only on a node the artist set to automatic; on any
other node it returns the question for the artist and writes nothing.
"""
from __future__ import annotations

from typing import Dict

from ..core.aliases import resolve_param
from ..core.errors import HoudiniUnavailableError, SynapseUserError

try:
    import hou  # type: ignore

    HOU_AVAILABLE = True
except ImportError:  # pragma: no cover -- the no-hou test environment
    hou = None  # type: ignore
    HOU_AVAILABLE = False


class SimCacheHandlerMixin:
    def _handle_sim_cache(self, payload: Dict) -> Dict:
        from ..sims.cache_control import TOOL_ACTIONS, for_tool

        node = resolve_param(payload, "node")
        action = resolve_param(payload, "action")
        if action not in TOOL_ACTIONS:
            raise SynapseUserError(
                f"action must be one of {', '.join(TOOL_ACTIONS)}, not {action!r}")
        if not HOU_AVAILABLE:
            raise HoudiniUnavailableError()
        from .main_thread import run_on_main, _SLOW_TIMEOUT

        out = run_on_main(lambda: for_tool(node, action, hou_module=hou),
                          timeout=_SLOW_TIMEOUT, label=f"sim_cache:{action}")
        if out["state"] == "refused":
            raise SynapseUserError(out["says"])
        return out
