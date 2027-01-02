"""
Synapse hwebserver apiFunction Adapter

Exposes all Synapse commands as hwebserver.apiFunction endpoints under
the "synapse" namespace.  C++ server handles JSON parse/serialize,
thread pooling, and connection management -- zero Python overhead.

Architecture:
    Claude  <-[stdio]->  MCP  <-[HTTP POST /api]->  hwebserver (C++)
                                                        |
                                                  @apiFunction("synapse")
                                                        |
                                                  SynapseHandler.handle()
                                                        |
                                                     hou module

Usage (inside Houdini Python Shell):
    from synapse.server.api_adapter import start_api_server
    start_api_server(port=8008)

Client call format:
    POST /api  body: json=["synapse.ping", [], {}]
    POST /api  body: json=["synapse.get_parm", [], {"node": "/obj/geo1", "parm": "tx"}]
"""

import json
import logging
import threading
import time
from typing import Optional, Dict, Any

logger = logging.getLogger("synapse.api")

try:
    import hwebserver
    HWEBSERVER_AVAILABLE = True
except ImportError:
    HWEBSERVER_AVAILABLE = False

try:
    import hou
    HOU_AVAILABLE = True
except ImportError:
    HOU_AVAILABLE = False
    hou = None

try:
    import hdefereval
    HDEFEREVAL_AVAILABLE = True
except ImportError:
    HDEFEREVAL_AVAILABLE = False
    hdefereval = None

from ..core.protocol import PROTOCOL_VERSION
from ..core.aliases import resolve_param, resolve_param_with_default
from ..session.tracker import get_bridge
from .node_placement import place_node
from ..core import undo_record
from ..touched import capture, ledger


# =============================================================================
# MODULE STATE
# =============================================================================

_session_id: Optional[str] = None
_bridge = None
_running = False


def _get_bridge():
    """Lazy-load the session bridge."""
    global _bridge
    if _bridge is None:
        _bridge = get_bridge()
    return _bridge


def _ensure_session():
    """Create session on first real command (lazy)."""
    global _session_id
    if _session_id is None:
        bridge = _get_bridge()
        _session_id = bridge.start_session("api_client")


def _log_action(cmd_type: str):
    """Fire-and-forget action logging for write commands."""
    bridge = _get_bridge()
    if bridge and _session_id:
        threading.Thread(
            target=bridge.log_action,
            args=(f"Executed: {cmd_type}",),
            kwargs={"session_id": _session_id},
            daemon=True,
        ).start()


# Marshal budget for the apiFunction node create/delete paths.
#
# Deliberately the same 10 s as ``main_thread._DEFAULT_TIMEOUT`` (and therefore
# as the four ``run_on_main`` sites in ``handlers_node.py``, which marshal the
# EXACT same operations: createNode / destroy / setInput / parm set). These are
# bounded scene mutations, not renders or flipbooks, so the generous-budget
# carve-out the lint warns about does not apply here. Stated as a local literal
# rather than importing the private ``_DEFAULT_TIMEOUT`` so the choice is a
# reviewed decision at this call site instead of an inherited accident; if the
# handler budget ever moves, this one should be re-argued, not silently dragged.
_MAIN_THREAD_TIMEOUT = 10.0


def _writing(what):
    """This API doesn't pass the command handler, so its edits are named as SYNAPSE's here: one undo step each."""
    return undo_record.writes(getattr(hou, "undos", None), "SYNAPSE: %s" % what)


def _on_main_thread(fn):
    """Run fn on Houdini's main thread and return result.

    Most hou.* calls work from worker threads, but node creation/deletion
    can stall. Use this for those operations.

    Routed through ``synapse.server.main_thread.run_on_main`` rather than
    ``hdefereval.executeInMainThreadWithResult``. The vendor blocking
    primitive (H22.0.368 ``hdefereval.py:43`` -> ``_queueDeferred(block=True)``
    -> ``_condition.wait()`` at ``:93``) has TWO defects this site was exposed
    to:

    1. **Unbounded park.** ``_condition.wait()`` takes no timeout. An
       hwebserver worker that marshalled here while the main thread was
       cooking had no way back — the request hung until Houdini went idle,
       with no error and no upper bound.
    2. **Module-global result race.** ``_queueDeferred`` reads its result out
       of ``_last_result`` / ``_last_exc_info``, which are MODULE GLOBALS.
       Any other blocking marshal in flight anywhere in the process could
       hand its result back to us — so ``create_node`` could report the wrong
       node path to the client. Silent wrong data, not a hang.

    ``run_on_main`` closes both by construction: a per-call result holder (no
    globals), the non-blocking ``executeDeferred`` plus its own Event and
    timeout, and the C4 abandoned-flag zombie-kill so a payload whose caller
    already timed out cannot mutate the scene late.

    NOT claimed here: a main-thread self-deadlock. These callers are
    hwebserver worker threads; the prior crucible could not confirm any
    main-thread entry to this function, and neither can this change. The two
    defects above are confirmed and are closed regardless of caller thread.
    ``run_on_main``'s fast path 2 also makes a main-thread caller safe if one
    ever appears, but that is insurance, not the justification.

    On timeout ``run_on_main`` raises ``RuntimeError``. It is deliberately
    allowed to propagate to hwebserver rather than being reshaped into an
    ``APIError``: an honest error is a strict improvement over the previous
    behaviour (an unbounded hang that returned nothing at all), and
    translating it here would risk masking a genuine failure.

    Standalone (no Houdini): ``hdefereval`` is absent, so ``run_on_main``'s
    off-main branch would fail on its lazy ``import hdefereval``. The
    ``HDEFEREVAL_AVAILABLE`` guard is retained so this module keeps working
    outside Houdini per CLAUDE.md section 12 dual-mode.
    """
    if HDEFEREVAL_AVAILABLE:
        from .main_thread import run_on_main
        return run_on_main(fn, timeout=_MAIN_THREAD_TIMEOUT, label="api:_on_main_thread")
    return fn()


# =============================================================================
# UTILITY
# =============================================================================

if HWEBSERVER_AVAILABLE:

    @hwebserver.apiFunction("synapse")
    def ping(request):
        """Health probe -- always succeeds, bypasses all checks."""
        return {
            "pong": True,
            "timestamp": time.time(),
            "protocol_version": PROTOCOL_VERSION,
        }

    @hwebserver.apiFunction("synapse")
    def get_health(request):
        """System health check.

        ``write_plane`` mirrors the WS handler's field (``server/write_plane.py``)
        so this transport cannot report a green light the other one withholds.
        Additive — the four pre-existing keys are unchanged.
        """
        from .write_plane import write_plane_state

        return {
            "healthy": True,
            "houdini_available": HOU_AVAILABLE,
            "protocol_version": PROTOCOL_VERSION,
            "transport": "apiFunction",
            "write_plane": write_plane_state(),
        }

    @hwebserver.apiFunction("synapse")
    def get_help(request):
        """List available commands."""
        return {
            "protocol_version": PROTOCOL_VERSION,
            "transport": "apiFunction",
            "commands": [
                "ping", "get_health", "get_help",
                "create_node", "delete_node", "connect_nodes",
                "get_parm", "set_parm",
                "get_scene_info", "get_selection",
                "execute_python",
                "get_stage_info",
                "context", "search", "add_memory", "decide", "recall",
            ],
        }

    # =========================================================================
    # NODE OPERATIONS
    # =========================================================================

    @hwebserver.apiFunction("synapse")
    def create_node(request, parent: str, type: str, name: str = None):
        """Create a node.  Dispatched to main thread via hdefereval."""
        _ensure_session()

        @_writing("create_node")
        def _create():
            parent_node = hou.node(parent)
            if parent_node is None:
                raise hwebserver.APIError(f"Parent node not found: {parent}")
            if name:
                new_node = parent_node.createNode(type, name)
            else:
                new_node = parent_node.createNode(type)
            place_node(new_node)
            return {
                "path": new_node.path(),
                "type": type,
                "name": new_node.name(),
            }

        result = _on_main_thread(_create)
        capture.step("create_node", [result["path"]], hou)
        _log_action("create_node")
        return result

    @hwebserver.apiFunction("synapse")
    def delete_node(request, node: str):
        """Delete a node.  Dispatched to main thread via hdefereval."""
        _ensure_session()

        @_writing("delete_node")
        def _delete():
            n = hou.node(node)
            if n is None:
                raise hwebserver.APIError(f"Node not found: {node}")
            node_name = n.name()
            n.destroy()
            return {"deleted": node, "name": node_name}

        result = _on_main_thread(_delete)
        capture.step("delete_node", [node], hou)
        _log_action("delete_node")
        return result

    @hwebserver.apiFunction("synapse")
    def connect_nodes(request, source: str, target: str,
                      source_output: int = 0, target_input: int = 0):
        """Connect two nodes."""
        _ensure_session()
        source_node = hou.node(source)
        target_node = hou.node(target)
        if source_node is None:
            raise hwebserver.APIError(f"Source node not found: {source}")
        if target_node is None:
            raise hwebserver.APIError(f"Target node not found: {target}")

        with _writing("connect_nodes"):
            target_node.setInput(int(target_input), source_node, int(source_output))
        capture.step("connect_nodes", [source, target], hou)
        _log_action("connect_nodes")
        return {
            "source": source,
            "target": target,
            "source_output": source_output,
            "target_input": target_input,
        }

    # =========================================================================
    # PARAMETERS
    # =========================================================================

    @hwebserver.apiFunction("synapse")
    def get_parm(request, node: str, parm: str):
        """Read a parameter value."""
        n = hou.node(node)
        if n is None:
            raise hwebserver.APIError(f"Node not found: {node}")

        from .parm_authored import authored_fields, authored_tuple_fields

        p = n.parm(parm)
        if p is not None:
            value = p.eval()
            return {"node": node, "parm": parm, "value": value, "is_tuple": False,
                    **authored_fields(p, value)}

        pt = n.parmTuple(parm)
        if pt is not None:
            values = [x.eval() for x in pt]
            return {
                "node": node, "parm": parm,
                "value": values,
                "is_tuple": True,
                **authored_tuple_fields(pt, values),
            }
        raise hwebserver.APIError(f"Parameter not found: {parm} on {node}")

    @hwebserver.apiFunction("synapse")
    def set_parm(request, node: str, parm: str, value=None):
        """Set a parameter value."""
        # Legacy /api setters do not cross the main command registry.
        from .expansion_guard import check_value
        try:
            check_value(value)
        except ValueError as exc:
            raise hwebserver.APIError(str(exc)) from exc
        _ensure_session()
        n = hou.node(node)
        if n is None:
            raise hwebserver.APIError(f"Node not found: {node}")

        p = n.parm(parm)
        if p is not None:
            with _writing("set_parm"):
                p.set(value)
            capture.step("set_parm", [node], hou)
            _log_action("set_parm")
            return {"node": node, "parm": parm, "value": value}

        pt = n.parmTuple(parm)
        if pt is not None:
            with _writing("set_parm"):
                if isinstance(value, (list, tuple)):
                    pt.set(value)
                else:
                    pt.set([value] * len(pt))
            capture.step("set_parm", [node], hou)
            _log_action("set_parm")
            return {"node": node, "parm": parm, "value": value}

        raise hwebserver.APIError(f"Parameter not found: {parm} on {node}")

    # =========================================================================
    # SCENE
    # =========================================================================

    @hwebserver.apiFunction("synapse")
    def get_scene_info(request):
        """Get current scene information."""
        return {
            "hip_file": hou.hipFile.name(),
            "frame": int(hou.frame()),
            "fps": hou.fps(),
            "frame_range": [
                int(hou.playbar.frameRange()[0]),
                int(hou.playbar.frameRange()[1]),
            ],
        }

    @hwebserver.apiFunction("synapse")
    def get_selection(request):
        """Get currently selected nodes."""
        selected = hou.selectedNodes()
        return {
            "count": len(selected),
            "nodes": [
                {"path": n.path(), "type": n.type().name(), "name": n.name()}
                for n in selected[:50]
            ],
        }

    # =========================================================================
    # EXECUTION
    # =========================================================================

    @hwebserver.apiFunction("synapse")
    def execute_python(request, code: str):
        """Execute Python code in Houdini's runtime environment.

        This is standard DCC scripting automation -- the code parameter
        is Python source to run inside Houdini's namespace with 'hou'
        available.  Set a 'result' variable to return data.
        """
        _ensure_session()
        if ledger.named_in(code):
            raise ValueError(ledger.READS_THE_LOG)
        exec_globals = {"hou": hou, "__builtins__": __builtins__}
        exec_locals = {}

        compiled = compile(code, "<synapse_api>", "exec")
        # Standard DCC automation pattern -- not shell execution
        try:
            with _writing("execute_python"):
                _run_in_namespace(compiled, exec_globals, exec_locals)
        finally:
            capture.step("execute_python", [], hou)     # a script that failed may have changed things

        result = exec_locals.get("result", "executed")
        _log_action("execute_python")
        return {
            "executed": True,
            # A falsy value the script set (0, False, []) is still its answer.
            "result": str(result) if "result" in exec_locals else "executed",
        }

    # =========================================================================
    # USD / SOLARIS
    # =========================================================================

    @hwebserver.apiFunction("synapse")
    def get_stage_info(request, node: str = None):
        """Get USD stage info from a LOP node."""
        if node:
            lop = hou.node(node)
        else:
            lop = None
            for n in hou.selectedNodes():
                if hasattr(n, 'stage'):
                    lop = n
                    break
        if lop is None or not hasattr(lop, 'stage'):
            raise hwebserver.APIError("No USD stage found")

        stage = lop.stage()
        if stage is None:
            raise hwebserver.APIError("Node has no active stage")

        prims = []
        for prim in stage.GetPseudoRoot().GetAllChildren():
            prims.append({
                "path": str(prim.GetPath()),
                "type": str(prim.GetTypeName()),
            })
            if len(prims) >= 100:
                break

        return {"node": lop.path(), "prim_count": len(prims), "prims": prims}

    # =========================================================================
    # MEMORY
    # =========================================================================

    @hwebserver.apiFunction("synapse")
    def context(request):
        """Get project context."""
        return _get_bridge().handle_memory_context({})

    @hwebserver.apiFunction("synapse")
    def search(request, query: str):
        """Search project memory."""
        return _get_bridge().handle_memory_search({"query": query})

    @hwebserver.apiFunction("synapse")
    def add_memory(request, content: str, memory_type: str = "note",
                   tags: str = None):
        """Add a memory entry."""
        _ensure_session()
        payload = {"content": content, "memory_type": memory_type}
        if tags:
            payload["tags"] = [t.strip() for t in tags.split(",")]
        result = _get_bridge().handle_memory_add(payload)
        _log_action("add_memory")
        return result

    @hwebserver.apiFunction("synapse")
    def decide(request, decision: str, reasoning: str = None,
               alternatives: str = None):
        """Record a decision."""
        _ensure_session()
        payload = {"decision": decision}
        if reasoning:
            payload["reasoning"] = reasoning
        if alternatives:
            payload["alternatives"] = alternatives
        result = _get_bridge().handle_memory_decide(payload)
        _log_action("decide")
        return result

    @hwebserver.apiFunction("synapse")
    def recall(request, query: str):
        """Recall relevant memories."""
        return _get_bridge().handle_memory_recall({"query": query})


# =============================================================================
# INTERNAL HELPERS
# =============================================================================

def _run_in_namespace(compiled_code, globals_dict, locals_dict):
    """Run compiled Python code in provided namespace.

    Separated into its own function for the DCC scripting pattern.
    This intentionally uses Python's exec() builtin for Houdini
    automation -- it is NOT shell command execution.
    """
    exec(compiled_code, globals_dict, locals_dict)  # noqa: S102


# =============================================================================
# PUBLIC API
# =============================================================================

def start_api_server(port: int = 8008):
    """Start hwebserver with apiFunction endpoints.

    In graphical Houdini, runs non-blocking alongside the UI.
    API available at: http://localhost:{port}/api

    Call pattern:
        POST /api  body: json=["synapse.ping", [], {}]
        POST /api  body: json=["synapse.get_parm", [], {"node":"/obj/geo1", "parm":"tx"}]
    """
    if not HWEBSERVER_AVAILABLE:
        raise ImportError("hwebserver not available -- must run inside Houdini")

    global _running
    if _running:
        logger.info("Already running")
        return

    hwebserver.run(port=port, debug=False)
    _running = True

    logger.info("Running on http://localhost:%s/api", port)
    logger.info("Namespace: synapse.*")
    logger.info("Example: POST /api  json=[\"synapse.ping\", [], {}]")


def stop_api_server():
    """Stop the API server."""
    global _running, _session_id, _bridge
    if not _running:
        return
    try:
        hwebserver.requestShutdown()
    except Exception:
        pass
    _running = False
    _session_id = None
    _bridge = None
    logger.info("Stopped")
