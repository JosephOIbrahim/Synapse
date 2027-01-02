"""
Bridge Adapter -- Wrap handler.handle() in LosslessExecutionBridge.

Provides undo groups, thread safety, consent gates, and integrity
verification around existing tool dispatch without modifying handlers.py.

Phase 3 of the MOE wiring plan.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import sys
from typing import Any
from synapse.core.farm_contract import FARM_READ_TOOLS, is_farm_control

logger = logging.getLogger(__name__)

# ── sys.path bridging ────────────────────────────────────────────
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.normpath(os.path.join(_THIS_DIR, "..", "..", ".."))  # panel->synapse->python->repo root (was 4x '..' = one level too high)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

# ── Import bridge (graceful fallback) ────────────────────────────
_BRIDGE_AVAILABLE = False
try:
    from shared.bridge import (
        LosslessExecutionBridge,
        Operation,
        IntegrityBlock,
        GateLevel,
        OPERATION_GATES,
        get_process_bridge,
    )
    from shared.types import AgentID
    _BRIDGE_AVAILABLE = True
except ImportError:
    LosslessExecutionBridge = None  # type: ignore[assignment,misc]
    Operation = None  # type: ignore[assignment,misc]
    IntegrityBlock = None  # type: ignore[assignment,misc]
    GateLevel = None  # type: ignore[assignment,misc]
    OPERATION_GATES = {}  # type: ignore[assignment]
    get_process_bridge = None  # type: ignore[assignment]
    AgentID = None  # type: ignore[assignment,misc]


# ── Read-only tools (skip bridge entirely for speed) ─────────────
_READ_ONLY_TOOLS = frozenset({
    "synapse_ping", "synapse_health", "synapse_context",
    "houdini_scene_info", "houdini_get_selection", "houdini_get_parm",
    "houdini_stage_info", "houdini_get_usd_attribute",
    "houdini_capture_viewport", "houdini_network_explain", "houdini_dive",
    "houdini_query_prims", "houdini_read_material",
    "houdini_hda_list",
    "synapse_inspect_node", "synapse_inspect_selection",
    "synapse_inspect_scene", "synapse_knowledge_lookup",
    # Mile 4 (R-CACHE-1) -- read-only, feature-flagged cache advisor. No forced cook,
    # no disk write, no node creation anywhere in its call graph.
    "synapse_assess_cache",
    # Read-only compose-tier assessment (PRD 7.3); handler does no mutation.
    "synapse_assess_render_ready",
    # D6 -- the camera path read: parm evaluation and a stage read, nothing authored.
    "synapse_spatial_path",
    "synapse_search", "synapse_recall", "synapse_memory_query",
    "synapse_memory_status", "synapse_metrics", "synapse_router_stats",
    "synapse_list_recipes", "synapse_render_farm_status",
    "synapse_validate_ordering", "synapse_live_metrics",
    "cops_read_layer_info", "cops_analyze_render",
    "tops_get_work_items", "tops_get_dependency_graph",
    "tops_get_cook_stats", "tops_pipeline_status",
    "tops_query_items", "tops_diagnose",
})

# ── MCP tool name → bridge operation type mapping ────────────────
_TOOL_TO_OPERATION: dict[str, str] = {
    "synapse_farm_prepare": "export_file",
    "synapse_farm_submit": "submit_render",
    "synapse_farm_cancel": "submit_render",
    # Node operations
    "houdini_create_node": "create_node",
    "houdini_delete_node": "delete_node",
    "houdini_connect_nodes": "connect_nodes",
    "houdini_set_parm": "set_parameter",
    "houdini_set_keyframe": "set_parameter",
    "houdini_layout_network": "set_parameter",
    # Execution
    "houdini_execute_python": "execute_python",
    "houdini_execute_vex": "execute_vex",
    # USD
    "houdini_set_usd_attribute": "set_parameter",
    "houdini_create_usd_prim": "create_node",
    "houdini_modify_usd_prim": "set_parameter",
    "houdini_reference_usd": "set_parameter",
    "houdini_manage_variant_set": "set_parameter",
    "houdini_manage_collection": "set_parameter",
    "houdini_configure_light_linking": "set_parameter",
    # Materials
    "houdini_create_textured_material": "create_material",
    "houdini_create_material": "create_material",
    "houdini_assign_material": "set_parameter",
    # Render
    "houdini_render": "submit_render",
    "houdini_render_settings": "set_parameter",
    "houdini_wedge": "set_parameter",
    "synapse_render_sequence": "submit_render",
    "synapse_autonomous_render": "submit_render",
    "synapse_safe_render": "submit_render",
    "synapse_render_progressively": "submit_render",
    "synapse_configure_render_passes": "set_parameter",
    "synapse_validate_frame": "set_parameter",
    # PDG
    "tops_cook_node": "set_parameter",
    "tops_generate_items": "set_parameter",
    "tops_configure_scheduler": "set_parameter",
    "tops_cancel_cook": "set_parameter",
    "tops_dirty_node": "set_parameter",
    "tops_setup_wedge": "set_parameter",
    "tops_batch_cook": "cook_pdg_chain",
    "tops_cook_and_validate": "cook_pdg_chain",
    "tops_render_sequence": "submit_render",
    "tops_multi_shot": "cook_pdg_chain",
    # COPs
    "cops_create_network": "create_node",
    "cops_create_node": "create_node",
    "cops_connect": "connect_nodes",
    "cops_set_opencl": "set_parameter",
    "cops_to_materialx": "set_parameter",
    "cops_composite_aovs": "set_parameter",
    "cops_slap_comp": "set_parameter",
    "cops_create_solver": "create_node",
    "cops_procedural_texture": "create_node",
    "cops_growth_propagation": "create_node",
    "cops_reaction_diffusion": "create_node",
    "cops_pixel_sort": "create_node",
    "cops_stylize": "set_parameter",
    "cops_wetmap": "create_node",
    "cops_bake_textures": "export_file",
    "cops_temporal_analysis": "set_parameter",
    "cops_stamp_scatter": "create_node",
    "cops_batch_cook": "cook_pdg_chain",
    # HDA
    "houdini_hda_create": "create_node",
    "houdini_hda_promote_parm": "set_parameter",
    "houdini_hda_set_help": "set_parameter",
    "houdini_hda_package": "export_file",
    # Memory
    "synapse_decide": "set_parameter",
    "synapse_add_memory": "set_parameter",
    "synapse_memory_write": "set_parameter",
    "synapse_sleep_pass": "sleep_pass",
    "synapse_project_setup": "set_parameter",
    # R-CACHE-1 insert slice -- undoable graph mutation. Maps to the "insert_cache" op which is
    # intentionally NOT in shared OPERATION_GATES, so Operation.gate_level resolves to the
    # REVIEW default (shared/bridge.py Operation.gate_level). NOT read-only, NOT disk-writing (the File Cache is
    # never cooked/saved here). Pinned by tests/test_cache_insert_gates.py.
    "synapse_insert_cache": "insert_cache",
    # Undo/redo
    "houdini_undo": "history_undo",
    "houdini_redo": "history_redo",
    # Validated graph application is reviewed by the host, not the worker.
    "synapse_instantiate_graph": "build_from_manifest",
    # Batch
    "synapse_batch": "build_from_manifest",
    "synapse_solaris_assemble_chain": "build_from_manifest",
    "synapse_solaris_build_graph": "build_from_manifest",
    # Compose trio (PRD 7) — promoted into TOOL_DEFS 2026-08-14 (parity-audit
    # F1/F2): real WS handlers (server/handlers.py:741-743), now registry-live
    # under these exact names. Shotsetup writes dept layer files → touches_disk
    # elevation below (pinned by
    # tests/test_compose_offmain_wp3.py::test_bridge_adapter_marks_touches_disk).
    "synapse_solaris_shotsetup_karma_xpu": "build_from_manifest",
    "synapse_matlib_bind": "build_from_manifest",
    "synapse_assess_render_ready": "inspect_geometry",
    # D6 -- the camera path's trail. It builds through solaris_build_graph, so
    # it carries build_graph's own tier (review); the panel worker may still
    # call it because it sits on worker_policy._WORKER_BUILDER_ALLOWLIST beside
    # build_graph. Not execute_python (critical): the HOST generates the node's
    # code from measured numbers, and the model passes no code and no
    # coordinates. Pinned by tests/test_spatial_tools.py.
    "synapse_spatial_trail": "build_from_manifest",
    # The explode control: one undo-grouped build that adds one control to an
    # existing APEX rig, carried by one Python SOP whose code the handler
    # generates. "build_rig_logic" is the REVIEW-gated op shared/constants.py
    # has always held for rig work. NOT read-only, NOT disk-writing.
    # Pinned by tests/test_apex_explode_tool.py.
    "synapse_add_explode_control": "build_rig_logic",
    # Lights by role: one undo-grouped build of light LOPs, one Python
    # Script LOP whose code the handler generates, boxes and a sticky.
    # The REVIEW-gated build op, like the other generated builds.
    "synapse_light_by_role": "build_from_manifest",
    "synapse_place_camera": "build_from_manifest",
    "synapse_place_light": "build_from_manifest",
    # Sim caches: run may start a background File Cache write (on a node the
    # artist set to automatic), so it is the disk-write op. The panel worker
    # may still call it: worker_policy._WORKER_ARTIST_GATED_TOOLS.
    "synapse_sim_cache": "export_file",
    "tops_pause_cook": "set_parameter",
    "tops_resume_cook": "set_parameter",
}

# ── Tools that write files to disk ───────────────────────────────
# R4 (shared/bridge.py Operation.gate_level): touches_disk elevates the
# gate to APPROVE. These writes happen outside the undo system.
_DISK_WRITING_TOOLS = frozenset({
    "synapse_farm_prepare", "synapse_farm_submit", "synapse_farm_cancel",
    "synapse_solaris_shotsetup_karma_xpu",  # department .usd layer files
    "synapse_sim_cache",  # an automatic run writes cache frames
})

# Tools that may leave files behind, for the sentence that "undo that" can't take those back.
# Wider than the set above, which also decides about asking first.
_MAY_WRITE_FILES = _DISK_WRITING_TOOLS | {"tops_cook_node", "houdini_hda_create", "synapse_batch"} | {
    tool for tool, kind in _TOOL_TO_OPERATION.items()
    if kind in ("export_file", "submit_render", "cook_pdg_chain", "execute_python")}

# Actions of a disk-writing tool that write nothing. Stopping a sim cache keeps the
# frames already written, so it must act at once: asking first lets the job keep writing
# while the question waits (measured on the sand scene, Dec 24 2026).
_NO_WRITE_ACTIONS: dict[str, frozenset] = {
    "synapse_sim_cache": frozenset({"stop", "status", "estimate"}),
}

# ── Tools that always build inside a named LOP stage ─────────────
# R-025: the compose-tier handlers resolve their stage from payload["stage"]
# with a "/stage" default (handlers_solaris_compose). That key is not one of
# R7's node/parent/path/source keys, so the Operation used to reach the
# bridge with touches_stage=False: no composition validation, and the R1
# scene hash measured /obj instead of the stage. Declaring the stage here —
# the same default the handler resolves — anchors blast radius, the
# composition anchor and the stage hash on the real stage in every mode,
# including tests with no hou.
_DECLARED_STAGE_TOOLS: dict[str, tuple[str, str]] = {
    "synapse_solaris_shotsetup_karma_xpu": ("stage", "/stage"),
    "synapse_matlib_bind": ("stage", "/stage"),
    "synapse_light_by_role": ("parent", "/stage"),
    "synapse_place_camera": ("parent", "/stage"),
    "synapse_place_light": ("parent", "/stage"),
}

# ── Tool name → inferred AgentID ─────────────────────────────────
_TOOL_AGENT_MAP: dict[str, str] = {
    "houdini_execute_python": "BRAINSTEM",
    "houdini_execute_vex": "BRAINSTEM",
    "houdini_undo": "BRAINSTEM",
    "houdini_redo": "BRAINSTEM",
}


# ── Singleton bridge ─────────────────────────────────────────────
_bridge: Any = None

_READ_ONLY_TOOLS = _READ_ONLY_TOOLS | FARM_READ_TOOLS


def execute_farm_control(tool_name, handler, command):
    """Keep job I/O off Houdini's main thread without bypassing consent.

    No generic scene/undo bridge is applicable. FloorGate and the farm journal
    retain provenance; no scene-integrity success is fabricated for file work.
    """
    from synapse.core.protocol import SynapseResponse
    if not is_farm_control(tool_name):
        raise ValueError("This dispatch path only accepts detached farm controls.")
    bridge = get_bridge()
    authorize = getattr(bridge, "authorize_external_operation", None)
    if not callable(authorize):
        return SynapseResponse(id=command.id, success=False,
                               error="Render admission is unavailable. No job command was sent.")
    operation = Operation(
        agent_id=AgentID.HANDS,
        operation_type=_TOOL_TO_OPERATION[tool_name],
        summary="{}: {}".format(tool_name, command.payload.get("request_id", "")),
        fn=lambda: None, kwargs={"touches_disk": True},
    )
    if not authorize(operation):
        return SynapseResponse(id=command.id, success=False,
                               error="Render permission was denied. No job command was sent.")
    from synapse.core import undo_record
    with undo_record.step(tool_name, _undos()) as step:     # leaves no undo step, and "undo that" says so
        response = handler.handle(command)
        step.ran, step.files = True, True
        step.refused = not getattr(response, "success", False)
    if isinstance(getattr(response, "data", None), dict):
        response.data["_execution"] = {
            "path": "detached_farm_control", "consent_verified": True,
            "scene_undo_applicable": False, "scene_integrity_applicable": False,
        }
    return response


def _panel_consent(operation) -> bool:
    """Consent for ARTIST-INITIATED panel operations — allow, non-blocking.

    The artist typed the request into the panel and is watching it run, so their
    request IS the consent. Critically, this must NOT route through HumanGate's
    blocking poll (``_wait_for_decision``): that poll ``time.sleep``s on whatever
    thread calls it, which in the panel is the GUI/main thread — and the approval
    card it waits for can only be drawn BY that same thread. Result: deadlock,
    Houdini "(Not Responding)". Confirmed live: "make a box" -> execute_python
    (CRITICAL) froze the GUI exactly here.

    Every op is still undo-wrapped + integrity-verified by the bridge (fully
    reversible), and HumanGate still governs AUTONOMOUS / MCP operations, which
    use their own bridge instances — not this panel singleton.
    """
    return True


def get_bridge():
    """Get or create the panel's singleton LosslessExecutionBridge.

    Sourced from the PROCESS-WIDE accessor (shared.bridge.get_process_bridge)
    so the panel, the in-process /mcp adapter, and the live /synapse envelope
    all write ONE operation trail — a second in-process instance would make
    the §16 gc-scan read (agent_health._find_bridge_instance) nondeterministic.
    Order-independent: get_process_bridge() always constructs gate-less with
    an auto-approve callback, so whichever caller creates it first, panel ops
    never reach the GUI-freezing HumanGate poll.

    Consent is resolved by the non-blocking ``_panel_consent`` (artist-initiated
    = pre-consented), never the GUI-freezing HumanGate poll.
    """
    global _bridge
    if not _BRIDGE_AVAILABLE:
        return None
    if _bridge is None:
        _bridge = get_process_bridge()
        # Panel posture on the shared instance: non-blocking artist consent +
        # HumanGate off (the bridge otherwise prefers _gate over the callback).
        _bridge._consent_callback = _panel_consent
        _bridge._gate = None
    return _bridge


def is_read_only(tool_name: str) -> bool:
    """Check if a tool is read-only (should skip bridge)."""
    return tool_name in _READ_ONLY_TOOLS


# ── Inline-cost pre-flight (panel main-thread heads-up) ──────────
# A tool dispatched inline by the panel runs on Houdini's MAIN thread — the same
# thread that pumps the Qt event loop. We cannot move hou.* off it, so a heavy op
# (a big execute_python, a render/cook) freezes the GUI for its whole duration.
# Confirmed live (2026-06-27): a 127KB-dump execute_python ran inline >5000ms →
# heartbeat 10.19s, freeze_count=1, with no warning because hou NEEDS the main
# thread. Runtime is not cheaply predictable, but the *shapes* that froze us are:
# a long inline-code field, an oversized payload, or a known-slow cook/render
# tool. Flagging those up front makes the freeze attributable, not silent.
#
# This is a heads-up ONLY. estimate_inline_cost never blocks, never mutates the
# tool input, and callers must NOT alter the result on its strength.

# Inherently long main-thread tools (cook/render/batch) — flagged regardless of
# payload size.
_KNOWN_SLOW_TOOLS = frozenset({
    "houdini_render",
    "synapse_render_sequence", "synapse_autonomous_render",
    "synapse_safe_render", "synapse_render_progressively",
    # CONDUCTOR-1: tops_cook_node is non-blocking by default (returns a task
    # id), but every call still touches the PDG graph context on the main
    # thread — a 5-15s cold start on first access — and blocking=True
    # deliberately waits. Advisory only: it never changes the call's result.
    "tops_cook_node",
    "tops_batch_cook", "tops_cook_and_validate", "tops_multi_shot",
    "tops_render_sequence", "cops_batch_cook",
    "synapse_batch", "synapse_sleep_pass",
    # F6 (2026-08-14) -- viewport capture is a main-thread GL flipbook grab
    # (sv.flipbook); already budgeted 30s in core/timeouts ("capture_viewport"),
    # and its main-thread hold deserves the same up-front heads-up.
    "houdini_capture_viewport",
})

# Payload fields that carry inline source / arbitrary code (execute_python builds
# {"content": code}; execute_vex carries "vex"). Their length is the cheapest
# proxy for "this might run long on the main thread".
_CODE_FIELDS = ("code", "content", "vex", "snippet", "script")

# Length thresholds (chars). Tuned above a trivial "make a box" script (~100
# chars → no advisory) and well below the 127KB dump that stalled the loop.
PREFLIGHT_HEAVY_CODE_CHARS = 2000
PREFLIGHT_HEAVY_PAYLOAD_CHARS = 10000


def estimate_inline_cost(tool_name: str, tool_input: Any) -> tuple[bool, str]:
    """Cheap pre-flight estimate of whether an inline (main-thread) tool call is
    heavy enough to briefly freeze the Qt GUI.

    Pure string arithmetic — no I/O, no extra round-trip. Returns
    ``(is_heavy, advisory_message)``; ``is_heavy`` False ⇒ empty message.

    Advisory ONLY: hou.* has to run on the main thread regardless, so callers
    must not block or change the result based on this verdict.
    """
    payload = tool_input if isinstance(tool_input, dict) else {}

    # 1. Longest inline-code field (the execute_python/vex freeze contributor).
    code_len = 0
    for field_name in _CODE_FIELDS:
        val = payload.get(field_name)
        if isinstance(val, str) and len(val) > code_len:
            code_len = len(val)
    if code_len >= PREFLIGHT_HEAVY_CODE_CHARS:
        return True, (
            "{}: ~{} chars of inline code will run on Houdini's main thread and "
            "may briefly freeze the UI while it executes.".format(tool_name, code_len)
        )

    # 2. Oversized overall payload (large data blobs marshalled inline).
    try:
        payload_len = len(json.dumps(payload, default=str)) if payload else 0
    except Exception:
        payload_len = 0
    if payload_len >= PREFLIGHT_HEAVY_PAYLOAD_CHARS:
        return True, (
            "{}: large payload (~{} chars) runs inline on the main thread and "
            "may briefly freeze the UI.".format(tool_name, payload_len)
        )

    # 3. Known inherently-slow cook/render tools.
    if tool_name in _KNOWN_SLOW_TOOLS:
        return True, (
            "{} runs on the main thread and may briefly freeze the UI while it "
            "cooks/renders.".format(tool_name)
        )

    return False, ""


def _bridge_routed_cm():
    """Context manager marking the nested handler.handle() as bridge-routed
    (live-envelope suppression). nullcontext when the envelope module is
    unavailable — dispatch behavior is then exactly as before."""
    try:
        from synapse.server.integrity_envelope import bridge_routed
        return bridge_routed()
    except ImportError:
        return contextlib.nullcontext()



def _capture_history_baseline(handler) -> None:
    """Capture the handler's undo baseline on the main thread, outside any group."""
    scope = getattr(handler, "_undo_scope", None)
    if scope is None or not scope.needs_baseline:
        return
    try:
        from synapse.server import handlers as _handlers
        hou_mod = getattr(_handlers, "hou", None)
        if hou_mod is None or not getattr(_handlers, "HOU_AVAILABLE", False):
            return
        from synapse.server.main_thread import run_on_main
        run_on_main(lambda: scope.note_session_start(hou_mod.undos), timeout=2.0,
                    record_stall=False, record_wait=False, label="history:baseline")
    except Exception as exc:  # noqa: BLE001 -- handle() retries on the next command
        logger.debug("bridge undo baseline capture deferred: %s", exc)


def _undos():
    """Houdini's undo module as the bridge has it, or None outside Houdini."""
    import shared.bridge as bridge_module
    return getattr(getattr(bridge_module, "hou", None), "undos", None)


def _session_id(path):
    """Tells the node from a later one of the same name. None when it can't be read."""
    import shared.bridge as bridge_module
    try:
        return bridge_module.hou.node(path).sessionId()
    except Exception as exc:  # noqa: BLE001 -- gone again, or no Houdini
        logger.debug("%s has no id to note: %s", path, exc)
        return None


def _note_step(step, tool_name, payload, responses, op_kwargs) -> None:
    """What the call did, for the reply to "undo that". Never costs the call its result."""
    try:
        from synapse.core.request_scope import created_paths_from_result
        data = getattr(responses[-1], "data", None) if responses else None
        step.refused = bool(responses) and not getattr(responses[-1], "success", False)
        step.files = step.ran and tool_name in _MAY_WRITE_FILES and (
            tool_name not in _DISK_WRITING_TOOLS or "touches_disk" in op_kwargs)
        made = created_paths_from_result(tool_name, data) if isinstance(data, dict) else []
        step.made = [(path, _session_id(path)) for path in made]
        step.sets = str((payload or {}).get("node") or "") if tool_name == "houdini_set_parm" else ""
        step.words = _step_words(tool_name, payload if isinstance(payload, dict) else {})
    except Exception as exc:  # noqa: BLE001
        logger.debug("undo step not described: %s", exc)


def _step_words(tool_name, payload) -> str:
    """One undo step in words: "roughness on /mat/red". Of a step that made nodes, the reply names those."""
    node = payload.get("node") or payload.get("path") or payload.get("parent") or ""
    if tool_name == "houdini_set_parm":
        parms = payload.get("parms")
        named = payload.get("parm") or (", ".join(map(str, list(parms)[:3])) if isinstance(parms, dict) else "")
        return "%s on %s" % (named or "a value", node)
    if tool_name == "houdini_connect_nodes":
        return "the wire from %s to %s" % (payload.get("source"), payload.get("target"))
    if tool_name == "houdini_delete_node":
        return "deleting %s" % node
    if tool_name == "houdini_execute_python":
        return "what a Python script did"
    words = tool_name.split("_", 1)[-1].replace("_", " ")
    return "%s on %s" % (words, node) if isinstance(node, str) and node else words


def execute_through_bridge(
    tool_name: str,
    handler,
    command,
    routing_agent: str | None = None,
) -> Any:
    """Execute a tool call through the LosslessExecutionBridge.

    Args:
        tool_name: MCP tool name.
        handler: SynapseHandler instance.
        command: SynapseCommand to dispatch.
        routing_agent: Optional agent ID from MOE routing.

    Returns:
        SynapseResponse from handler.handle(), with IntegrityBlock
        attached to the response data if bridge is available.

    Raises:
        Same exceptions as handler.handle().
    """
    from synapse.core.manual_history import STOP, includes_history
    payload = getattr(command, "payload", {})
    if (includes_history(tool_name, payload)
            or includes_history(getattr(command, "type", ""), payload)):
        from synapse.core.outcomes import info
        from synapse.core.protocol import SynapseResponse
        return SynapseResponse(id=command.id, success=False, error=STOP,
                               data={"outcome": info("policy.safety_guard", STOP).to_dict()})
    bridge = get_bridge()
    if bridge is None:
        # Bridge unavailable -- direct dispatch
        return handler.handle(command)

    # Record the session baseline outside the bridge's own group.
    _capture_history_baseline(handler)

    # Determine operation type and agent
    op_type = _TOOL_TO_OPERATION.get(tool_name, "set_parameter")
    cmd_payload = getattr(command, "payload", None)
    no_write = (tool_name in _NO_WRITE_ACTIONS and isinstance(cmd_payload, dict)
                and cmd_payload.get("action") in _NO_WRITE_ACTIONS[tool_name])
    if no_write:
        op_type = "set_parameter"
    agent_str = routing_agent or _TOOL_AGENT_MAP.get(tool_name, "HANDS")

    try:
        agent_id = AgentID(agent_str)
    except (ValueError, KeyError):
        agent_id = AgentID.HANDS

    # Extract node_path from command payload for blast radius inference
    payload = command.payload if hasattr(command, "payload") else {}
    node_path = ""
    if isinstance(payload, dict):
        node_path = (
            payload.get("node", "")
            or payload.get("parent", "")
            or payload.get("path", "")
            or payload.get("source", "")
        )

    # R-025: a stage-keyed tool declares its LOP stage in the payload key its
    # handler reads (defaulting exactly as the handler does). Carry that
    # declaration onto the Operation so the bridge anchors composition
    # validation and the stage hash on the stage the tool actually builds in,
    # instead of inferring from a node path the payload never names.
    touches_stage = False
    stage_path = None
    declared_stage = _DECLARED_STAGE_TOOLS.get(tool_name)
    if declared_stage is not None:
        stage_key, stage_default = declared_stage
        declared_value = payload.get(stage_key) if isinstance(payload, dict) else None
        stage_path = (
            declared_value if isinstance(declared_value, str) and declared_value
            else stage_default
        )
        touches_stage = True

    # Wrap handler.handle so the bridge can pass kwargs without
    # breaking the handler signature. kwargs carry bridge metadata
    # (node_path for blast radius inference), not handler params.
    # The handler's own response, kept here because the bridge's failure arm
    # (_fail_with_integrity) returns a fresh ExecutionResult and drops it.
    handler_response: list = []

    def _dispatch(*_args, **_kwargs):
        # Suppress the live-path envelope for this NESTED handle() call: the
        # bridge's _finalize records this op, so a live block on top would
        # double-count in the shared process trail.
        step.ran = not no_write                  # a look at a cache leaves nothing that could be undone
        with _bridge_routed_cm():
            response = handler.handle(command)
        handler_response.append(response)
        return response

    op_kwargs = {"node_path": node_path} if node_path else {}
    # R4: disk-writing tools carry touches_disk so the gate elevates to APPROVE.
    if tool_name in _DISK_WRITING_TOOLS and not no_write:
        op_kwargs["touches_disk"] = True

    # The summary names the undo step: the bridge opens its group as
    # "SYNAPSE: <summary>", and that outer group's name is the one Houdini's
    # Edit menu and status bar show. It is also the text of a consent card.
    summary = "{}: {}".format(tool_name, str(payload)[:80])
    if tool_name == "houdini_layout_network":
        from synapse.server.network_layout import layout_summary
        summary = layout_summary(payload)
    elif tool_name == "synapse_spatial_trail":
        # UNDOLABEL (2026-10-02): the step read "SYNAPSE: synapse_spatial_trail: {}"
        # in the Edit menu while the tool's own result called it something else.
        # One step, one name, in words: the handler's label, minus the prefix
        # the bridge adds back.
        from synapse.server.handlers_spatial import TRAIL_UNDO
        summary = TRAIL_UNDO.split(": ", 1)[-1]
    elif tool_name == "synapse_add_explode_control":
        # The same rule: the Edit menu names the step in the words the tool's
        # own result uses, not as a tool name and a payload.
        from synapse.server.apex_explode import UNDO_LABEL as _EXPLODE_UNDO
        summary = _EXPLODE_UNDO.split(": ", 1)[-1]
    elif tool_name == "synapse_light_by_role":
        from synapse.server.handlers_light_role import UNDO_LABEL as _LIGHT_UNDO
        summary = _LIGHT_UNDO.split(": ", 1)[-1]
    elif tool_name == "synapse_place_camera":
        summary = "Turn %s to its subject" % str(payload["camera"]).rsplit("/", 1)[-1][:40] if payload.get("camera") else "Place a camera"
    elif tool_name == "synapse_place_light":
        summary = "Place a light"
    elif tool_name == "synapse_solaris_build_graph" and "recipe_ticket" in payload:
        # The artist's pick from the panel's list: the step is named after it.
        from synapse.scene_recipes.library import get as _recipe
        found = _recipe(payload.get("recipe"))
        summary = found.title if found else "Solaris setup"
    # In a request of the panel the step also gets a mark of its own, so that "undo that" can
    # tell it from every other edit (core/undo_record.py). The words after the label are the mark.
    from synapse.core import undo_record
    with undo_record.step(summary, _undos()) as step:
        result = bridge.execute(Operation(
            agent_id=agent_id,
            operation_type=op_type,
            summary=step.label,
            fn=_dispatch,
            args=(),
            kwargs=op_kwargs,
            touches_stage=touches_stage,
            stage_path=stage_path,
        ))
        _note_step(step, tool_name, payload, handler_response, op_kwargs)

    # The bridge wraps the handler response in ExecutionResult.
    # Extract the original SynapseResponse if it succeeded.
    if result.success and result.result is not None:
        response = result.result
        # Attach integrity info to the response data
        if hasattr(response, "data") and result.integrity is not None:
            if isinstance(response.data, dict):
                response.data["_integrity"] = result.integrity.to_dict()
            elif response.data is None:
                response.data = {"_integrity": result.integrity.to_dict()}
        return response

    # Bridge execution failed -- construct a failure response
    # Import SynapseResponse lazily to avoid circular imports
    try:
        from synapse.core.protocol import SynapseResponse
        integrity_dict = result.integrity.to_dict() if result.integrity else {}
        data = {"_integrity": integrity_dict}
        # A handler that refused or failed may carry a structured write
        # receipt (handlers._failure_receipt_data). The bridge's failure arm
        # drops the handler's response, so the receipt is carried from the
        # response the handler actually returned. Only a real dict receipt is
        # carried, and only when the handler ran: a failure the bridge raised
        # before dispatch has no handler response and gets no receipt.
        # One successful answer is kept: a recipe's, whose build ends the turn.
        # Without its receipt the model could build the same thing again. It
        # rides inside "receipt", the one part every route keeps beside an
        # error. Every other successful handler's receipt is omitted here.
        # The bridge never undoes a write. A write can land and the stage
        # check after it can still fail. The write stays in the scene.
        if handler_response and getattr(handler_response[-1], "success", None) is False:
            handler_data = getattr(handler_response[-1], "data", None)
            receipt = handler_data.get("receipt") if isinstance(handler_data, dict) else None
            if isinstance(receipt, dict):
                data["receipt"] = receipt
        elif handler_response and tool_name == "synapse_solaris_build_graph":
            built = getattr(handler_response[-1], "data", None)
            if (isinstance(built, dict) and built.get("ends_turn") is True
                    and isinstance(built.get("receipt"), dict)
                    and isinstance(built.get("receipt_text"), str)):
                data.update(receipt_text=built["receipt_text"], ends_turn=True,
                            receipt=dict(built["receipt"], receipt_text=built["receipt_text"],
                                         ends_turn=True))
        return SynapseResponse(
            id=command.id,
            success=False,
            error="Bridge: {}".format(result.error or "Unknown error"),
            data=data,
        )
    except ImportError:
        # Can't construct SynapseResponse -- re-raise as RuntimeError
        raise RuntimeError(
            "Bridge execution failed: {}".format(result.error)
        )


def get_session_report() -> dict | None:
    """Get the bridge session report, or None if bridge unavailable."""
    bridge = get_bridge()
    if bridge is None:
        return None
    return bridge.session_report()
