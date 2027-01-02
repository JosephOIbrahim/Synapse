"""
Synapse Role-Based Access Control (RBAC)

Per-user role enforcement for studio deployments.
Four roles (viewer/artist/lead/admin) with wildcard permission matching.

Local mode (default) skips RBAC entirely -- zero behavior change
for existing single-user setups.
"""

import fnmatch
import logging
import os
from datetime import datetime, timezone
from enum import Enum
from typing import FrozenSet, Optional, Set

logger = logging.getLogger(__name__)


class Role(Enum):
    """User roles in ascending privilege order."""
    VIEWER = "viewer"     # Read-only: inspect, capture, query
    ARTIST = "artist"     # Read + write: create, edit, execute, render
    LEAD = "lead"         # Artist + user management
    ADMIN = "admin"       # Full access including server config


# ---------------------------------------------------------------------------
# Permission matrix
# ---------------------------------------------------------------------------
# Each role has an ALLOW set (with fnmatch wildcards) and a DENY set.
# Deny overrides allow. Roles are NOT cumulative by default -- each role
# defines its own full allow set for clarity and auditability.
# ---------------------------------------------------------------------------

_KILL_SWITCHES: FrozenSet[str] = frozenset({"render_stop", "emergency_halt"})

# Reads and emergency stops available to all roles including VIEWER
_VIEWER_COMMANDS: FrozenSet[str] = _KILL_SWITCHES | frozenset({
    "farm_inspect", "farm_capabilities", "farm_jobs", "farm_job",
    "ping", "get_health", "get_help", "heartbeat",
    "get_parm", "get_scene_info", "get_selection",
    "get_stage_info", "get_usd_attribute",
    "context", "search", "recall",
    "capture_viewport",
    "knowledge_lookup",
    "inspect_selection", "inspect_scene", "inspect_node",
    "read_material",
    "validate_frame",
    # Mile 4 (R-CACHE-1) -- read-only, feature-flagged cache advisor.
    "assess_cache",
    "get_metrics", "router_stats", "list_recipes",
    "tops_get_work_items", "tops_get_dependency_graph", "tops_get_cook_stats",
    "tops_query_items",
    "tops_diagnose", "tops_pipeline_status",
    "memory_query", "memory_status",
})

# Write commands available to ARTIST and above
_ARTIST_COMMANDS: FrozenSet[str] = frozenset({
    "farm_prepare", "farm_submit", "farm_cancel",
    "create_node", "delete_node", "connect_nodes",
    "set_parm", "set_keyframe", "layout_network",
    # R-CACHE-1 insert slice -- an undoable graph mutation (creates + wires a File Cache SOP).
    # Mutation tier, NOT viewer (assess_cache stays viewer/read-only above).
    "insert_cache",
    # D6 -- the camera path's trail: creates and wires one Python Script LOP whose
    # code SYNAPSE generates. Mutation tier; its read (get_spatial_path) rides the
    # viewer get_* wildcard.
    "spatial_trail",
    # The explode control: creates and wires one Python SOP whose code SYNAPSE
    # generates, after the node that packs an APEX rig. Mutation tier.
    "add_explode_control",
    # Lights by role: creates light LOPs, one Python Script LOP whose code
    # SYNAPSE generates, boxes and a sticky. Mutation tier.
    "light_by_role",
    # One camera or one light LOP, or six numbers on a camera that is there. Mutation tier.
    "place_camera",
    "place_light",
    "execute_python", "execute_vex",
    "create_usd_prim", "modify_usd_prim", "set_usd_attribute",
    "reference_usd",
    "render", "render_settings", "wedge",
    "create_material", "assign_material",
    "add_memory", "decide",
    "batch_commands",
    "tops_cook_node", "tops_generate_items",
    "tops_configure_scheduler", "tops_cancel_cook", "tops_dirty_node",
    "tops_setup_wedge", "tops_batch_cook",
    "tops_cook_and_validate",
    "render_processes",
    "project_setup", "memory_write", "evolve_memory",
})


# Registered tools that had no tier, so only admin could run them under studio
# RBAC (found 2026-12-12 when /mcp gained its role check). Read-only tools
# (panel.bridge_adapter._READ_ONLY_TOOLS) are viewer tier; every other
# registered tool is artist tier. tests/test_rbac_tool_tiers.py fails when a
# newly registered tool has no tier.
_VIEWER_TOOL_COMMANDS: FrozenSet[str] = frozenset({
    "assess_render_ready", "cops_read_layer_info", "dive",
    "hda_list", "network_explain", "query_prims", "render_farm_status",
    "solaris_validate_ordering",
})
_ARTIST_TOOL_COMMANDS: FrozenSet[str] = frozenset({
    # Read-only in the panel's sense, but it force-cooks the COP node on the
    # main thread, so a roleless caller may not run it.
    "cops_analyze_render",
    "autonomous_render", "configure_light_linking", "configure_render_passes",
    "cops_bake_textures", "cops_batch_cook", "cops_composite_aovs", "cops_connect",
    "cops_create_copnet", "cops_create_network", "cops_create_node",
    "cops_create_solver", "cops_growth_propagation", "cops_pixel_sort",
    "cops_procedural_texture", "cops_reaction_diffusion", "cops_set_opencl",
    "cops_slap_comp", "cops_stamp_scatter", "cops_stylize",
    "cops_temporal_analysis", "cops_to_materialx", "cops_wetmap",
    "create_point_instancer", "create_textured_material", "doctor", "hda_create",
    "hda_package", "hda_promote_parm", "hda_set_help", "instantiate_graph",
    "manage_collection", "manage_variant_set", "matlib_bind", "propose_graph",
    "redo", "render_farm_cancel", "render_progressively", "render_sequence",
    "safe_render", "set_payload_loadstate", "set_usd_primvar", "shot_render_ready",
    "sleep_pass", "solaris_assemble_chain", "solaris_build_graph",
    "solaris_component_builder", "solaris_create_variants",
    "solaris_import_megascans", "solaris_scene_template", "solaris_set_purpose",
    "solaris_shotsetup_karma_xpu", "undo", "write_report",
    # query_prims with a name_pattern compiles the caller's regex and matches it
    # against every visited prim name on Houdini's main thread, so a hostile
    # pattern can pin the main thread. That form is artist tier; query_prims
    # without a pattern stays viewer tier (see effective_command).
    "query_prims_pattern",
    # synapse_sim_cache can start a background write (on a node set to
    # automatic) and stop one, so a viewer may not call it.
    "sim_cache",
})
QUERY_PRIMS_PATTERN = "query_prims_pattern"

# User management commands available to LEAD and above
_LEAD_COMMANDS: FrozenSet[str] = frozenset({
    "manage_users",
    "list_sessions",
    # CTO B6 -- recipe proposal (handlers_recipe.py). Lead and above; the
    # artist allow set + wildcards never match it, so artist is denied
    # without a ROLE_DENIALS row. Not yet a dispatched command: the verdict
    # is pinned ahead of wiring so it cannot default open later.
    "run_recipe",
})

# Server configuration commands available to ADMIN only
_ADMIN_COMMANDS: FrozenSet[str] = frozenset({
    "server_config",
    "reload_config",
})


# Per-role allow sets (with wildcard patterns)
ROLE_PERMISSIONS: dict[str, tuple[FrozenSet[str], list[str]]] = {
    # (exact commands, wildcard patterns)
    "viewer": (
        _VIEWER_COMMANDS | _VIEWER_TOOL_COMMANDS,
        ["inspect_*", "get_*", "tops_get_*", "tops_query_*"],
    ),
    "artist": (
        _VIEWER_COMMANDS | _VIEWER_TOOL_COMMANDS | _ARTIST_COMMANDS | _ARTIST_TOOL_COMMANDS,
        ["inspect_*", "get_*", "tops_*", "memory_*"],
    ),
    "lead": (
        _VIEWER_COMMANDS | _VIEWER_TOOL_COMMANDS | _ARTIST_COMMANDS | _ARTIST_TOOL_COMMANDS
        | _LEAD_COMMANDS,
        ["inspect_*", "get_*", "tops_*", "memory_*", "manage_*", "list_*"],
    ),
    "admin": (
        _VIEWER_COMMANDS | _ARTIST_COMMANDS | _LEAD_COMMANDS | _ADMIN_COMMANDS,
        ["*"],  # Admin gets everything
    ),
}

# Per-role deny sets (overrides allow)
ROLE_DENIALS: dict[str, FrozenSet[str]] = {
    "viewer": frozenset({
        "execute_python", "execute_vex", "delete_node",
        "server_config", "manage_users", "reload_config",
    }),
    "artist": frozenset({
        "server_config", "manage_users", "reload_config",
    }),
    "lead": frozenset({
        "server_config", "reload_config",
    }),
    "admin": frozenset(),  # No denials for admin
}


def check_permission(role: Role, command: str) -> bool:
    """
    Check if a role is allowed to execute a command.

    Uses exact match first, then fnmatch wildcards. Deny set overrides allow.

    Args:
        role: The user's role
        command: The command type string (e.g. 'create_node')

    Returns:
        True if the role is permitted to execute the command
    """
    role_key = role.value

    # Check deny set first -- deny always wins
    denials = ROLE_DENIALS.get(role_key, frozenset())
    if command in denials:
        return False

    # Check exact match in allow set
    exact_commands, wildcard_patterns = ROLE_PERMISSIONS.get(role_key, (frozenset(), []))
    if command in exact_commands:
        return True

    # Check wildcard patterns
    for pattern in wildcard_patterns:
        if fnmatch.fnmatch(command, pattern):
            # Double-check the wildcard match isn't in the deny set
            # (already checked above, but defensive)
            return True

    return False


def get_role_permissions(role: Role) -> Set[str]:
    """
    Return the expanded exact permission set for a role.

    Does NOT expand wildcards (those match dynamically). Returns the
    explicit command set for inspection/debugging.

    Args:
        role: The role to inspect

    Returns:
        Set of explicitly permitted command strings
    """
    exact_commands, _ = ROLE_PERMISSIONS.get(role.value, (frozenset(), []))
    denials = ROLE_DENIALS.get(role.value, frozenset())
    return set(exact_commands) - set(denials)


def get_role_wildcard_patterns(role: Role) -> list[str]:
    """Return the wildcard patterns for a role."""
    _, patterns = ROLE_PERMISSIONS.get(role.value, (frozenset(), []))
    return list(patterns)


def is_rbac_enabled() -> bool:
    """
    Check if RBAC is enabled.

    RBAC is enabled when deploy mode is not 'local'.
    Local mode (default) skips RBAC entirely for backward compatibility.

    Returns:
        True if RBAC checks should be enforced
    """
    mode = os.environ.get("SYNAPSE_DEPLOY_MODE", "local").strip().lower()
    return mode != "local"


def effective_command(command_type: str, payload: Optional[dict] = None) -> str:
    """The command the role check judges, when an argument changes the cost.

    ``query_prims`` with a ``name_pattern`` (or any alias the handler resolves
    to it) is judged as ``query_prims_pattern``, which is artist tier. Every
    other command is judged as itself.
    """
    if command_type == "query_prims" and isinstance(payload, dict) and payload:
        from ..core.aliases import resolve_param
        if resolve_param(payload, "name_pattern", required=False):
            return QUERY_PRIMS_PATTERN
    return command_type


def rbac_refusal(role: Optional[Role], command_type: str,
                 payload: Optional[dict] = None) -> Optional[str]:
    """Return a transport-safe refusal, or None when dispatch may proceed.

    ``payload`` is the command's arguments, for the commands whose tier depends
    on them (``effective_command``). Callers without it judge the bare command.
    """
    if not is_rbac_enabled():
        return None
    judged = effective_command(command_type, payload)
    if check_permission(role or Role.VIEWER, judged):
        return None
    what = command_type if judged == command_type else f"{command_type}' with a 'name_pattern"
    if role is None:
        return f"This client has no role and doesn't have permission for '{what}'"
    return f"Your role ({role.value}) doesn't have permission for '{what}'"


def is_kill_switch(command_type: str) -> bool:
    """True for the halt and stop commands every caller may send."""
    return command_type in _KILL_SWITCHES


def record_roleless_kill_switch(command_type: str, role: Optional[Role],
                                peer: Optional[str], transport: str) -> bool:
    """Log a halt or stop sent by a caller with no role: its peer and the UTC time.

    ``emergency_halt`` and ``render_stop`` stay open to a keyed caller with no
    role, by design, in every deploy mode. Each one is written to this module's
    log and to the audit log with the peer address (``"unknown"`` when the
    transport exposes none), the time and the transport. Returns True when it
    recorded the call. Never raises into the caller's dispatch.
    """
    if role is not None or not is_kill_switch(command_type):
        return False
    when = datetime.now(timezone.utc).isoformat(timespec="seconds")
    who = str(peer) if peer else "unknown"
    logger.warning("Roleless %s from peer %s at %s via %s", command_type, who, when, transport)
    try:
        from ..core.audit import AuditCategory, AuditLevel, audit_log
        audit_log().log(
            operation=command_type,
            message=f"Roleless {command_type} from peer {who} at {when} via {transport}",
            level=AuditLevel.WARNING,
            category=AuditCategory.GATE,
            input_data={"peer": who, "time_utc": when, "transport": transport, "role": None},
        )
    except (ImportError, OSError, ValueError, TypeError, RuntimeError) as exc:
        logger.warning("No audit entry for the roleless %s: %s", command_type, type(exc).__name__)
    return True


# Role hierarchy for comparison
_ROLE_HIERARCHY: dict[str, int] = {
    "viewer": 0,
    "artist": 1,
    "lead": 2,
    "admin": 3,
}


def role_at_least(role: Role, minimum: Role) -> bool:
    """
    Check if a role meets a minimum privilege level.

    Args:
        role: The user's current role
        minimum: The minimum required role

    Returns:
        True if role >= minimum in the hierarchy
    """
    return _ROLE_HIERARCHY.get(role.value, -1) >= _ROLE_HIERARCHY.get(minimum.value, 999)
