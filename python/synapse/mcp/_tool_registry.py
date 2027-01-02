"""
Canonical Tool Registry -- Single Source of Truth

Every MCP tool definition lives here. Both transports import from this module:
- stdio bridge (mcp_server.py) generates Tool() objects from TOOL_DEFS
- Streamable HTTP (mcp/tools.py) builds JSON tool definitions from TOOL_DEFS

Adding a new tool:
1. Add handler in the appropriate handlers_*.py file
2. Add entry to TOOL_DEFS in this file
3. Both transports pick it up automatically

No hou dependency. No imports from synapse.server or synapse.mcp.tools.
Only json and orjson (optional).
"""

import json
from typing import Any

from ..core.withheld_tools import WITHHELD

def _json_default(obj):
    """Encode a host value that a tool returned as-is.

    orjson and json cannot encode Houdini objects. Before 2026-09-28 a single
    ramp parameter made houdini_network_explain and synapse_inspect_node fail
    with "Type is not JSON serializable: Ramp". A Ramp becomes its basis, keys
    and values; other iterables become lists; anything else becomes its string.
    """
    basis = getattr(obj, "basis", None)
    keys = getattr(obj, "keys", None)
    values = getattr(obj, "values", None)
    if callable(basis) and callable(keys) and callable(values):
        is_color = getattr(obj, "isColor", None)
        return {
            "type": "ramp",
            "basis": [str(b).rsplit(".", 1)[-1] for b in basis()],
            "keys": list(keys()),
            "values": [list(v) if isinstance(v, (tuple, list)) else v
                       for v in values()],
            "is_color": bool(is_color()) if callable(is_color) else False,
        }
    try:
        return list(obj)
    except TypeError:
        return str(obj)


try:
    import orjson

    def _dumps_str(obj) -> str:
        return orjson.dumps(obj, option=orjson.OPT_SORT_KEYS,
                            default=_json_default).decode()
except ImportError:

    def _dumps_str(obj) -> str:
        return json.dumps(obj, sort_keys=True, default=_json_default)


# =========================================================================
# Dispatch ID counter (He2025: sequential, not uuid4)
# =========================================================================

_call_counter = 0


def _next_call_id(tool_name: str) -> str:
    global _call_counter
    _call_counter += 1
    return f"mcp-{tool_name}-{_call_counter}"


# =========================================================================
# Payload builders (transform MCP arguments to handler payload)
# =========================================================================


def _passthrough(_args: dict) -> dict:
    return {}


def _identity(args: dict) -> dict:
    return dict(args)


def _execute_python_payload(args: dict) -> dict:
    p = {"content": args["code"]}
    if "dry_run" in args:
        p["dry_run"] = args["dry_run"]
    # R-012: `atomic` is deliberately NOT forwarded. The public schema no
    # longer advertises it, and a client that sends it anyway cannot turn
    # undo grouping off -- every registered transport builds its payload
    # through here, so execute_python always opens one undo group.
    return p


def _stage_info_payload(args: dict) -> dict:
    p = {}
    if "node" in args:
        p["node"] = args["node"]
    if "limit" in args:
        p["limit"] = args["limit"]
    return p


def _decide_payload(args: dict) -> dict:
    p = {"decision": args["decision"]}
    for key in ("scope", "tags", "targets"):     # targets: added by the panel, not in the schema
        if key in args:
            p[key] = args[key]
    if "reasoning" in args:
        p["reasoning"] = args["reasoning"]
    if "alternatives" in args:
        alt = args["alternatives"]
        p["alternatives"] = (
            [a.strip() for a in alt.split(",") if a.strip()]
            if isinstance(alt, str) else alt
        )
    return p


def _add_memory_payload(args: dict) -> dict:
    p = {"content": args["content"]}
    if "memory_type" in args:
        p["memory_type"] = args["memory_type"]
    if "tags" in args:
        p["tags"] = args["tags"]
    return p


def _filter_keys(keys):
    """Return a payload builder that passes through only the specified keys."""
    def _builder(args: dict) -> dict:
        return {k: args[k] for k in keys if k in args}
    return _builder


def _set_parm_payload(args: dict) -> dict:
    """The write, and the panel worker's request record (core/request_scope.py)."""
    from synapse.core.request_scope import SCOPE_ARG
    return _filter_keys(("node", "parm", "value", "parms", "mode", "frame", "queued", "expect", "request_id",
                         "flags", "repair", SCOPE_ARG))(args)


def _network_explain_payload(args: dict) -> dict:
    """Rename root_path -> node for the network_explain handler."""
    return {**{k: v for k, v in args.items() if k != "root_path"}, "node": args["root_path"]}


def _delete_node_payload(args: dict) -> dict:
    payload = {"node": args["node"]}
    # The panel worker's request record (core/request_scope.py): the handler
    # checks the node Houdini resolves against it.
    from synapse.core.request_scope import SCOPE_ARG
    if SCOPE_ARG in args:
        payload[SCOPE_ARG] = args[SCOPE_ARG]
    return payload


# =========================================================================
# Schema helpers
# =========================================================================

_EMPTY_SCHEMA: dict = {"type": "object", "properties": {}, "required": []}


# =========================================================================
# Tool definitions
# =========================================================================
# Each entry: (name, command_type, payload_builder, description,
#              inputSchema, read_only, destructive, idempotent)

TOOL_DEFS: list[tuple] = [
    # -- Utility --
    ("synapse_ping", "ping", _passthrough,
     "Check if Houdini/Synapse is connected and responding.",
     _EMPTY_SCHEMA, True, False, True),
    ("synapse_health", "get_health", _passthrough,
     "Get bridge health: liveness, hou availability, protocol version, plus "
     "write_plane (ok | degraded | unknown) — whether the memory/report write "
     "targets actually accept a write. Check write_plane before trusting a "
     "green light: 'healthy' is liveness only.",
     _EMPTY_SCHEMA, True, False, True),
    ("synapse_doctor", "doctor", _filter_keys(("bundle",)),
     "Run SYNAPSE install/ops diagnostics: log file, telemetry freshness, "
     "encryption-key fingerprint, symbol-table build stamp, bridge endpoint. "
     "bundle:true also writes a diagnostic zip to ~/.synapse/diagnostics "
     "(secrets are never collected). Reports only checks it actually ran. "
     "Distinct from the panel Scene Doctor.",
     {"type": "object", "properties": {"bundle": {"type": "boolean", "description": "Also write a diagnostic zip bundle (default: false)"}}, "required": []},
     False, False, False),

    # -- Scene --
    ("houdini_scene_info", "get_scene_info", _passthrough,
     "Get current Houdini scene info: HIP file path, current frame, FPS, and frame range.",
     _EMPTY_SCHEMA, True, False, True),
    ("houdini_get_selection", "get_selection", _passthrough,
     "Get the currently selected nodes in Houdini.",
     _EMPTY_SCHEMA, True, False, True),

    # -- Node operations --
    ("houdini_create_node", "create_node", _identity,
     "Create a new node in Houdini. Returns the path of the created node. "
     "A SOP Create (or other compound LOP) as parent builds in its editable "
     "network; the reply's parent_resolution says where. To put existing nodes in a "
     "subnet, use type 'subnet' with contents: the wires are read back afterwards, and "
     "it is one undo step.",
     {"type": "object", "properties": {
         "parent": {"type": "string", "description": "Parent node path (e.g. '/stage', '/obj')"},
         "type": {"type": "string", "description": "Node type for the parent's context (e.g. 'camera' in /stage, 'geo' in /obj)"},
         "name": {"type": "string", "description": "Optional node name"},
         "contents": {"type": "array", "items": {"type": "string"}, "description": "With type 'subnet': paths of existing nodes in one network to move into it, or ['selection'] for all selected nodes"},
     }, "required": ["parent", "type"]},
     False, True, False),

    ("houdini_delete_node", "delete_node", _delete_node_payload,
     "Delete a node in Houdini by its path. From the SYNAPSE panel, only a node created in the same request can be deleted; any other is refused, naming it for the artist to delete.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "Full path of the node to delete"},
     }, "required": ["node"]},
     False, True, False),

    ("houdini_connect_nodes", "connect_nodes", _identity,
     "Connect the output of one node to the input of another.",
     {"type": "object", "properties": {
         "source": {"type": "string", "description": "Source node path (output from)"},
         "target": {"type": "string", "description": "Target node path (input to)"},
         "source_output": {"type": ["integer", "string"], "description": "Source output: its number, or its name such as resultRGB (default: 0)"},
         "target_input": {"type": ["integer", "string"], "description": "Target input: its number, or its name such as diffuseColor (default: 0)"},
     }, "required": ["source", "target"]},
     False, True, False),

    # -- Parameters --
    ("houdini_get_parm", "get_parm",
     _filter_keys(("node", "parm")),
     "Read a parameter value from a Houdini node. A string written with "
     "variables such as $HIP also returns `raw`, the string as written, and "
     "a keyframed parameter returns its `expression`.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "Node path"},
         "parm": {"type": "string", "description": "Parameter name"},
     }, "required": ["node", "parm"]},
     True, False, True),

    ("houdini_set_parm", "set_parm",
     _set_parm_payload,
     "Set a parameter value on a Houdini node. "
     "To set several parameters on one node in one call, pass `parms` as "
     "{name: value, ...} instead of `parm` and `value`; nothing is written "
     "unless every one of them can be. "
     "For USD/Solaris nodes, parameter names are encoded "
     "(e.g. xn__inputsintensity_i0a not 'intensity'). "
     "Use synapse_inspect_node first to discover exact names. "
     "The reply carries `observed`, the value the parameter holds after the "
     "write, and `mismatch` when the parameter did not take it. An animated "
     "or channel-referenced parameter is refused unless `mode` says how to "
     "meet it, so no stray key is added and no other node is written by "
     "accident. To set node flags instead, pass `flags`, e.g. "
     "{\"display\": true, \"bypass\": false}.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "Node path"},
         "parm": {"type": "string", "description": "Parameter name"},
         "value": {"description": "Value to set"},
         "flags": {
             "type": "object",
             "description": "Node flags, not parameters: display, render, "
                            "bypass, template, each true or false. Use "
                            "without parm/parms.",
         },
         "repair": {
             "type": "boolean",
             "description": "true, with node alone: apply the one safe fix "
                            "for the shader fault a scene read reported on "
                            "this node, then check it again. Only when the "
                            "artist asks for the fix.",
         },
         "parms": {
             "type": "object",
             "description": "Several parameters on this node at once: "
                            "{name: value, ...}. Same names and rules as "
                            "`parm`; written together or not at all.",
         },
         "mode": {
             "type": "string",
             "enum": ["refuse", "replace", "key_at_frame", "write_source"],
             "description": "How to meet an animated or referenced parameter: "
                            "refuse (default, write nothing), replace (clear "
                            "the keys, then set), key_at_frame (add a key at "
                            "the declared frame, or at the current frame when "
                            "none is declared), write_source (write the "
                            "parameter this one is driven by)",
         },
         "frame": {
             "type": "number",
             "description": "Frame the write is declared to happen at. "
                            "key_at_frame keys this frame and reads it back "
                            "there. A queued key_at_frame write MUST declare "
                            "it: the playhead is not evidence of the frame the "
                            "write was planned at, so it is refused without "
                            "one (parm.frame_unknown).",
         },
         "queued": {
             "type": "boolean",
             "description": "The write was planned earlier and is being "
                            "replayed now. Requires `expect` (the authored "
                            "state it was planned against), revalidated on "
                            "Houdini's main thread before the first setter.",
         },
         "expect": {
             "type": "object",
             "description": "The authored state a queued write requires: "
                            "{\"value\": ...} and/or {\"raw_authored\": ...}. "
                            "A different state refuses the write; a key this "
                            "server does not evaluate refuses it too.",
             "properties": {
                 "value": {
                     "description": "The value the parameter must still hold "
                                    "(compared after eval()): a JSON scalar "
                                    "(string, number or boolean).",
                 },
                 "raw_authored": {
                     "type": "string",
                     "description": "The string the parameter must still hold "
                                    "as written (unexpandedString()). The "
                                    "parameter must be a string parameter that "
                                    "can report authored text, or the write is "
                                    "refused as unverifiable.",
                 },
             },
             "additionalProperties": False,
             "minProperties": 1,
         },
         "request_id": {
             "type": "string",
             "description": "Caller's request id, echoed in the write receipt "
                            "so a queued proposal and its replay can be "
                            "matched.",
         },
     }, "required": ["node"]},
     False, True, True),

    # -- Execution --
    ("houdini_execute_python", "execute_python", _execute_python_payload,
     "Execute Python code in Houdini's runtime environment. "
     "ONE mutation per call. Grouped for manual Undo. Inspect partial work after a failure.",
     {"type": "object", "properties": {
         "code": {"type": "string", "description": "Python code to execute"},
         "dry_run": {"type": "boolean", "description": "Syntax-check only (default: false)"},
     }, "required": ["code"]},
     False, True, False),

    ("houdini_execute_vex", "execute_vex", _identity,
     "Execute VEX code by creating an Attribute Wrangle node.",
     {"type": "object", "properties": {
         "snippet": {"type": "string", "description": "VEX code snippet"},
         "run_over": {"type": "string", "description": "Points, Primitives, Vertices, or Detail"},
         "input_node": {"type": "string", "description": "Optional input geometry node path"},
     }, "required": ["snippet"]},
     False, True, False),

    ("synapse_write_report", "write_report", _identity,
     "Write a UTF-8 report/file to the local reports directory ($SYNAPSE_REPORTS_DIR, "
     "else <repo>/docs). Pure file I/O on the handler thread -- never marshaled to "
     "Houdini's main thread, so it completes even while Houdini is mid-cook or showing "
     "a modal dialog (unlike execute_python). Path is confined under the base dir.",
     {"type": "object", "properties": {
         "relative_path": {"type": "string", "description": "Destination under the reports base dir (no '..', no absolute)."},
         "content": {"type": "string", "description": "UTF-8 text to write."},
         "overwrite": {"type": "boolean", "description": "Overwrite if exists (default: true)."},
     }, "required": ["relative_path", "content"]},
     False, False, True),

    # -- USD/Solaris --
    ("houdini_stage_info", "get_stage_info", _stage_info_payload,
     "Get USD stage information: prim list and types. Aggregates (cameras, lights, "
     "renderable_prims, unassigned materials, unresolved references) are counted over "
     "the WHOLE stage; only the returned lists are bounded by `limit` and each carries "
     "*_total / *_omitted / *_truncated counts, with inspected_prim_count naming the "
     "returned prefix length.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "Optional LOP node path"},
         "limit": {"type": "integer", "minimum": 1,
                   "description": "Max prims/cameras/lights returned per list (default: 500)"},
     }, "required": []},
     True, False, True),

    ("houdini_get_usd_attribute", "get_usd_attribute",
     _filter_keys(("node", "prim_path", "attribute_name")),
     "Read a USD attribute value from a prim on the stage.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "LOP node path (optional)"},
         "prim_path": {"type": "string", "description": "USD prim path"},
         "attribute_name": {"type": "string", "description": "USD attribute name"},
     }, "required": ["prim_path", "attribute_name"]},
     True, False, True),

    ("houdini_set_usd_attribute", "set_usd_attribute",
     _filter_keys(("node", "prim_path", "attribute_name", "value", "set_display")),
     "Set a USD attribute on a prim.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "LOP node to wire after (optional)"},
         "prim_path": {"type": "string", "description": "USD prim path"},
         "attribute_name": {"type": "string", "description": "USD attribute name"},
         "value": {"description": "Value to set"},
         "set_display": {"type": "boolean", "description": "Move the LOP display flag to the new node when it extends the display chain (default true); on a side-branch fork the result returns display:not_set + needs_rewire instead"},
     }, "required": ["prim_path", "attribute_name", "value"]},
     False, True, False),

    ("houdini_set_usd_primvar", "set_usd_primvar",
     _filter_keys(("node", "prim_path", "primvar_name", "type", "interpolation",
                   "value", "element_size", "indices", "set_display")),
     "Author a UsdGeom primvar on a prim via UsdGeomPrimvarsAPI -- carries an "
     "interpolation token (constant/uniform/vertex/varying/faceVarying) plus "
     "optional elementSize/indices that a raw set_usd_attribute write can't.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "LOP node to wire after (optional)"},
         "prim_path": {"type": "string", "description": "USD prim path"},
         "primvar_name": {"type": "string", "description": "Primvar name (no 'primvars:' prefix needed)"},
         "type": {"type": "string", "description": "Value type, e.g. float, float3, color3f, int, normal3f, texcoord2f; append '[]' for the array form (float3[])"},
         "interpolation": {"type": "string", "description": "constant (default), uniform, vertex, varying, or faceVarying"},
         "value": {"description": "Value to set (scalar for constant; array for per-element interpolation)"},
         "element_size": {"type": "integer", "description": "Optional elementSize for multi-component primvars"},
         "indices": {"type": "array", "items": {"type": "integer"}, "description": "Optional int indices for an indexed primvar"},
         "set_display": {"type": "boolean", "description": "Move the LOP display flag to the new node when it extends the display chain (default true); on a side-branch fork the result returns display:not_set + needs_rewire instead"},
     }, "required": ["prim_path", "primvar_name", "type", "value"]},
     False, True, False),

    ("houdini_create_usd_prim", "create_usd_prim",
     _filter_keys(("node", "prim_path", "prim_type", "set_display")),
     "Create a USD prim on the stage.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "LOP node to wire after (optional)"},
         "prim_path": {"type": "string", "description": "USD prim path to create"},
         "prim_type": {"type": "string", "description": "USD prim type (default: Xform)"},
         "set_display": {"type": "boolean", "description": "Move the LOP display flag to the new node when it extends the display chain (default true); on a side-branch fork the result returns display:not_set + needs_rewire instead"},
     }, "required": ["prim_path"]},
     False, True, False),

    ("houdini_modify_usd_prim", "modify_usd_prim",
     _filter_keys(("node", "prim_path", "kind", "purpose", "active", "instanceable", "set_display")),
     "Modify USD prim metadata: kind, purpose, active state, or instanceable flag.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "LOP node to wire after (optional)"},
         "prim_path": {"type": "string", "description": "USD prim path"},
         "kind": {"type": "string", "description": "Model kind"},
         "purpose": {"type": "string", "description": "Prim purpose"},
         "active": {"type": "boolean", "description": "Whether the prim is active"},
         "instanceable": {"type": "boolean", "description": "Set the prim's instanceable flag"},
     }, "required": ["prim_path"]},
     False, True, False),

    # -- Viewport / Render --
    ("houdini_capture_viewport", "capture_viewport", _identity,
     "Capture the Houdini viewport as an image. Returns the image plus what "
     "was captured (camera, frame, viewport) and a pixel_check verdict; a "
     "resolution above 8192 px per side is refused before the flipbook runs.",
     {"type": "object", "properties": {
         "width": {"type": "integer", "minimum": 1, "maximum": 8192,
                   "description": "Width in pixels (max 8192)"},
         "height": {"type": "integer", "minimum": 1, "maximum": 8192,
                    "description": "Height in pixels (max 8192)"},
         "format": {"type": "string", "enum": ["jpeg", "png"], "description": "Image format"},
     }, "required": []},
     True, False, True),

    ("houdini_render", "render", _identity,
     "Render a frame using Karma XPU, Karma CPU, Mantra, or any ROP node. "
     "An explicit frame renders AND polls at that frame, not the playhead.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "ROP node path (auto-discovers if omitted)"},
         "frame": {"type": "number", "description": "Frame to render"},
         "width": {"type": "integer", "description": "Override resolution width"},
         "height": {"type": "integer", "description": "Override resolution height"},
     }, "required": []},
     False, True, False),

    ("synapse_validate_frame", "validate_frame", _identity,
     "Validate a rendered frame for quality issues: black frames, NaN, clipping, fireflies.",
     {"type": "object", "properties": {
         "image_path": {"type": "string", "description": "Path to rendered image"},
         "checks": {"type": "array", "items": {"type": "string"}, "description": "Checks to run (default: all)"},
         "thresholds": {"type": "object", "description": "Threshold overrides"},
     }, "required": ["image_path"]},
     True, False, True),

    ("synapse_configure_render_passes", "configure_render_passes", _identity,
     "Configure render passes (AOVs) for Karma. Creates RenderVar prims for compositing. "
     "Presets: beauty, diffuse, specular, emission, normal, depth, position, albedo, "
     "crypto_material, crypto_object, motion, sss. Also accepts custom pass definitions.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "LOP node to wire after (optional)"},
         "passes": {"type": "array", "items": {"type": "string"},
                    "description": "List of pass names (e.g. ['beauty', 'diffuse', 'normal', 'crypto_object'])"},
         "clear_existing": {"type": "boolean", "description": "Clear existing render vars before adding new ones (default: false)"},
     }, "required": ["passes"]},
     False, True, False),

    # -- Keyframe / Render Settings --
    ("houdini_set_keyframe", "set_keyframe", _identity,
     "Set a keyframe on a node parameter at a specific frame.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "Node path"},
         "parm": {"type": "string", "description": "Parameter name"},
         "value": {"type": "number", "description": "Value to set"},
         "frame": {"type": "number", "description": "Frame number"},
     }, "required": ["node", "parm", "value"]},
     False, True, False),

    ("houdini_render_settings", "render_settings", _identity,
     "Read and optionally modify render settings on a ROP or Karma node.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "ROP or render settings node path"},
         "settings": {"type": "object", "description": "Optional overrides"},
     }, "required": ["node"]},
     False, True, True),

    # -- TOPs / PDG --
    ("houdini_wedge", "wedge", _identity,
     "Run a TOPs/PDG wedge to explore parameter variations.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "TOP network or wedge node path"},
         "parm": {"type": "string", "description": "Parameter to wedge"},
         "values": {"type": "array", "items": {"type": "number"}, "description": "Values to wedge over"},
     }, "required": ["node"]},
     False, True, False),

    # -- TOPS / PDG (Phase 1) --
    ("tops_get_work_items", "tops_get_work_items", _identity,
     "Get work items from a TOP node with optional state filtering.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "TOP node path"},
         "state_filter": {"type": "string", "description": "Filter by state: all, cooked, failed, cooking, scheduled, uncooked, cancelled (default: all)"},
         "include_attributes": {"type": "boolean", "description": "Include work item attributes (default: true)"},
         "limit": {"type": "integer", "description": "Max items to return (default: 100)"},
     }, "required": ["node"]},
     True, False, True),

    ("tops_get_dependency_graph", "tops_get_dependency_graph", _identity,
     "Get the dependency graph for a TOP network: nodes, types, work item counts, and edges.",
     {"type": "object", "properties": {
         "topnet_path": {"type": "string", "description": "TOP network path"},
         "depth": {"type": "integer", "description": "Traversal depth (-1 for full, default: -1)"},
     }, "required": ["topnet_path"]},
     True, False, True),

    ("tops_get_cook_stats", "tops_get_cook_stats", _identity,
     "Get cook statistics for a TOP node or network: work item counts by state and cook times.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "TOP node or network path"},
     }, "required": ["node"]},
     True, False, True),

    ("tops_cook_node", "tops_cook_node", _identity,
     "Cook a TOP node. Non-blocking by default: returns a task_id immediately "
     "while the cook runs in PDG, so Houdini stays responsive. Poll this tool "
     "with {task_id} for the final state (a completion event or a state "
     "readback resolves it), or use tops_cancel_cook to stop it. blocking=true "
     "waits off the main thread, bounded; expiry returns a still-cooking "
     "receipt, never a false failure.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "TOP node path (required unless task_id is given)"},
         "task_id": {"type": "string", "description": "Poll a cook task returned by an earlier tops_cook_node call"},
         "generate_only": {"type": "boolean", "description": "Generate work items only, don't cook (default: false)"},
         "blocking": {"type": "boolean", "description": "Wait for cook completion off the main thread (default: false)"},
         "blocking_timeout": {"type": "number", "description": "Max seconds to wait when blocking=true (default: 45); expiry is not a failure"},
         "top_down": {"type": "boolean", "description": "Cook upstream nodes first (default: true)"},
     }, "required": []},
     False, True, False),

    ("tops_generate_items", "tops_generate_items", _identity,
     "Generate work items for a TOP node without cooking. Preview what a node will produce.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "TOP node path"},
     }, "required": ["node"]},
     False, True, False),

    # -- TOPS / PDG (Phase 2: Scheduler & Control) --
    ("tops_configure_scheduler", "tops_configure_scheduler", _identity,
     "Configure the local scheduler for a TOP network: max concurrent, working directory. "
     "Localscheduler-only -- non-local scheduler_type values are rejected.",
     {"type": "object", "properties": {
         "topnet_path": {"type": "string", "description": "TOP network path"},
         "scheduler_type": {"type": "string", "description": "Scheduler type -- only 'local' is supported (Deadline/Tractor/HQueue are rejected)"},
         "max_concurrent": {"type": "integer", "description": "Max concurrent processes"},
         "working_dir": {"type": "string", "description": "PDG working directory"},
     }, "required": ["topnet_path"]},
     False, True, True),

    ("tops_cancel_cook", "tops_cancel_cook", _identity,
     "Cancel an active cook on a TOP node or network. A single TOP node is "
     "cancelled through the PDG cancel path, and 'cancelled' is reported only "
     "after work-item state is read back; the node is never dirtied. Pass a "
     "task_id to cancel a cook started by tops_cook_node.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "TOP node or network path"},
         "task_id": {"type": "string", "description": "Cook task returned by tops_cook_node"},
     }, "required": []},
     False, True, False),

    ("tops_dirty_node", "tops_dirty_node", _identity,
     "Dirty a TOP node to clear cached results. Optionally dirty upstream nodes too.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "TOP node path"},
         "dirty_upstream": {"type": "boolean", "description": "Also dirty upstream nodes (default: false)"},
     }, "required": ["node"]},
     False, True, True),

    # -- TOPS / PDG (Phase 3: Advanced) --
    ("tops_setup_wedge", "tops_setup_wedge", _identity,
     "Set up a Wedge TOP node for parameter variation exploration.",
     {"type": "object", "properties": {
         "topnet_path": {"type": "string", "description": "TOP network path"},
         "wedge_name": {"type": "string", "description": "Name for the wedge node (default: wedge1)"},
         "attributes": {"type": "array", "items": {"type": "object"}, "description": "List of {name, type, start, end, steps}"},
     }, "required": ["topnet_path", "attributes"]},
     False, True, False),

    ("tops_batch_cook", "tops_batch_cook", _identity,
     "Cook multiple TOP nodes in sequence, collecting per-node results and aggregate stats.",
     {"type": "object", "properties": {
         "node_paths": {"type": "array", "items": {"type": "string"}, "description": "List of TOP node paths to cook"},
         "blocking": {"type": "boolean", "description": "Wait for each cook (default: true)"},
         "stop_on_error": {"type": "boolean", "description": "Stop on first error (default: true)"},
     }, "required": ["node_paths"]},
     False, True, False),

    ("tops_query_items", "tops_query_items", _identity,
     "Query work items by attribute value with filter operators (eq, gt, lt, gte, lte, contains, regex).",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "TOP node path"},
         "query_attribute": {"type": "string", "description": "Attribute name to filter on"},
         "filter_op": {"type": "string", "enum": ["eq", "gt", "lt", "gte", "lte", "contains", "regex"], "description": "Filter operator (default: eq)"},
         "filter_value": {"description": "Value to match against"},
     }, "required": ["node", "query_attribute", "filter_value"]},
     True, False, True),

    # -- TOPS / PDG (Phase 4: Autonomous Operations) --
    ("tops_cook_and_validate", "tops_cook_and_validate", _identity,
     "Cook a TOP node with automatic retry on failure. Self-healing: cook -> validate -> dirty -> retry.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "TOP node path"},
         "max_retries": {"type": "integer", "description": "Max retry attempts on failure (default: 0)"},
         "validate_states": {"type": "boolean", "description": "Check work item states after cook (default: true)"},
     }, "required": ["node"]},
     False, True, False),

    ("tops_diagnose", "tops_diagnose", _identity,
     "Diagnose failures on a TOP node: inspect failed items, scheduler config, upstream deps, and suggestions.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "TOP node path"},
         "include_scheduler": {"type": "boolean", "description": "Include scheduler info (default: true)"},
         "include_dependencies": {"type": "boolean", "description": "Include upstream dependency check (default: true)"},
     }, "required": ["node"]},
     True, False, True),

    ("tops_pipeline_status", "tops_pipeline_status", _identity,
     "Full health check for a TOP network: per-node status, aggregate stats, issues, and suggestions.",
     {"type": "object", "properties": {
         "topnet_path": {"type": "string", "description": "TOP network path"},
         "include_items": {"type": "boolean", "description": "Include per-node work items (default: false)"},
     }, "required": ["topnet_path"]},
     True, False, True),

    # -- TOPS / PDG (Phase 5: Streaming & Render Integration) --
    ("tops_monitor_stream", "tops_monitor_stream", _identity,
     "Start, stop, or check status of event-driven TOPS cook monitoring. "
     "Push-based alternative to polling -- registers PDG event callbacks that "
     "track work_item_started/completed/failed, cook_progress, cook_complete events. "
     "Use action='start' to begin, 'status' to check, 'stop' to end.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "TOP node or network path to monitor"},
         "action": {"type": "string", "enum": ["start", "stop", "status"],
                    "description": "Action: start, stop, or status (default: start)"},
         "monitor_id": {"type": "string", "description": "Monitor ID (required for stop/status, returned by start)"},
     }, "required": ["node"]},
     False, False, False),

    # -- USD Scene Assembly --
    ("houdini_reference_usd", "reference_usd", _identity,
     "Import a USD file into the stage via reference, payload, or sublayer. "
     "Payload mode uses deferred loading for heavy assets. "
     "Resolver URIs like asset:/shot: pass through unverified. "
     "For Karma rendering, sublayer is the most reliable import mode.",
     {"type": "object", "properties": {
         "file": {"type": "string", "description": "Path to USD file"},
         "prim_path": {"type": "string", "description": "Target prim path (default: /)"},
         "mode": {"type": "string", "enum": ["reference", "payload", "sublayer"],
                  "description": "Import mode: reference (default), payload (deferred load), or sublayer (most Karma-compatible)"},
         "parent": {"type": "string", "description": "Parent LOP network path"},
         "karma_visible": {"type": "boolean", "description": "Author purpose/kind on the referenced prim for Karma visibility (default: true)"},
         "purpose": {"type": "string", "description": "USD purpose to author non-clobberingly (default: default)"},
         "kind": {"type": "string", "description": "USD model kind to author non-clobberingly (default: component)"},
     }, "required": ["file"]},
     False, True, False),

    ("houdini_set_payload_loadstate", "set_payload_loadstate", _identity,
     "Control USD payload load state and prim activation. Load/unload a payload by "
     "prim path and/or toggle the prim's active flag. Use to defer-load or release "
     "heavy referenced assets.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "LOP node to wire after (optional)"},
         "prim_path": {"type": "string", "description": "USD prim path carrying the payload"},
         "action": {"type": "string", "enum": ["load", "unload"],
                    "description": "Load or unload the payload (optional)"},
         "active": {"type": "boolean", "description": "Set prim active/inactive (optional)"},
     }, "required": ["prim_path"]},
     False, True, False),

    ("houdini_create_point_instancer", "create_point_instancer", _identity,
     "Author a UsdGeom.PointInstancer: scatter prototype prims across positions. "
     "Minimal valid setup -- defines the instancer, sets the prototypes relationship, "
     "protoIndices (defaults to zeros), and positions.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "LOP node to wire after (optional)"},
         "prim_path": {"type": "string", "description": "USD prim path for the PointInstancer"},
         "prototypes": {"type": "array", "items": {"type": "string"},
                        "description": "Prototype prim paths to instance"},
         "positions": {"type": "array", "items": {"type": "array", "items": {"type": "number"}},
                       "description": "Instance positions as [[x,y,z], ...]"},
     }, "required": ["prim_path"]},
     False, True, False),

    ("houdini_shot_render_ready", "shot_render_ready", _identity,
     "Composite orchestrator: get a shot render-ready in one call. Runs "
     "create_textured_material -> solaris_assemble_chain -> safe_render in sequence, "
     "threading outputs, and returns a per-step summary with any errors. Orchestrates "
     "existing primitives -- does not re-implement them.",
     {"type": "object", "properties": {
         "diffuse_map": {"type": "string", "description": "Diffuse/albedo texture for the material step (optional)"},
         "material_name": {"type": "string", "description": "Material name (optional)"},
         "geo_pattern": {"type": "string", "description": "Geometry prim pattern to assign the material to (optional)"},
         "parent": {"type": "string", "description": "LOP network path for assembly (default: /stage)"},
         "rop_path": {"type": "string", "description": "Render ROP path (auto-discovers if omitted)"},
         "width": {"type": "integer", "description": "Render width override"},
         "height": {"type": "integer", "description": "Render height override"},
         "skip_render": {"type": "boolean", "description": "Assemble only, skip the render step (default: false)"},
     }, "required": []},
     False, True, False),

    ("houdini_query_prims", "query_prims", _identity,
     "Query USD stage prims with filtering by type, purpose, and name pattern. "
     "Returns matching prims with their paths, types, and metadata.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "LOP node path. If omitted, uses current selection."},
         "root_path": {"type": "string", "description": "USD prim path to start walking from (default: /)"},
         "prim_type": {"type": "string", "description": "Filter by USD type name (e.g. 'Mesh', 'DomeLight', 'Material')"},
         "purpose": {"type": "string", "description": "Filter by purpose (e.g. 'default', 'render', 'proxy', 'guide')"},
         "name_pattern": {"type": "string", "description": "Regex or substring filter on prim name"},
         "max_depth": {"type": "integer", "description": "Max traversal depth (default: 10)"},
         "limit": {"type": "integer", "description": "Max prims to return (default: 100)"},
     }, "required": []},
     True, False, False),

    ("houdini_manage_variant_set", "manage_variant_set", _identity,
     "Manage USD variant sets on a prim: list, create, or select variants. "
     "Use 'list' to see existing variant sets, 'create' to add a new set "
     "with named variants, or 'select' to switch the active variant.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "LOP node path. If omitted, uses current selection."},
         "prim_path": {"type": "string", "description": "USD prim path to manage variants on"},
         "action": {"type": "string", "enum": ["list", "create", "select"],
                    "description": "Action to perform (default: list)"},
         "variant_set": {"type": "string", "description": "Variant set name (required for create/select)"},
         "variants": {"type": "array", "items": {"type": "string"},
                      "description": "Variant names to create (required for create action)"},
         "variant": {"type": "string", "description": "Variant to select (required for select action)"},
     }, "required": ["prim_path"]},
     False, True, True),

    ("houdini_manage_collection", "manage_collection", _identity,
     "Manage USD collections on a prim for light linking, material assignment, "
     "and grouping. Use 'list' to see existing collections, 'create' to make a "
     "new collection with include/exclude paths, 'add'/'remove' to modify paths.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "LOP node path. If omitted, uses current selection."},
         "prim_path": {"type": "string", "description": "USD prim path to manage collections on"},
         "action": {"type": "string", "enum": ["list", "create", "add", "remove"],
                    "description": "Action to perform (default: list)"},
         "collection_name": {"type": "string", "description": "Collection name (required for create/add/remove)"},
         "paths": {"type": "array", "items": {"type": "string"},
                   "description": "Prim paths to include (required for create/add/remove)"},
         "exclude_paths": {"type": "array", "items": {"type": "string"},
                           "description": "Prim paths to exclude (optional, create only)"},
         "expansion_rule": {"type": "string", "enum": ["expandPrims", "expandPrimsAndProperties", "explicitOnly"],
                            "description": "Collection expansion rule (default: expandPrims)"},
     }, "required": ["prim_path"]},
     False, True, True),

    ("synapse_validate_ordering", "solaris_validate_ordering", _identity,
     "Walk a LOP network backwards from the render node, detecting ambiguous "
     "merge points where input order affects USD opinion strength. Flags "
     "merge and sublayer LOPs with 2+ inputs as potential ordering issues.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "Starting node path (render ROP or Karma LOP). Auto-discovers if omitted."},
         "max_depth": {"type": "integer", "description": "Maximum traversal depth (default: 50)"},
     }, "required": []},
     True, False, True),

    ("synapse_solaris_assemble_chain", "solaris_assemble_chain", _identity,
     "Auto-wire unwired LOP nodes in /stage into the canonical Solaris chain. "
     "Three modes: 'all' scans for unwired nodes and wires them in canonical "
     "order (SOPCreate -> MaterialLibrary -> AssignMaterial -> Camera -> Lights "
     "-> RenderProperties -> OUTPUT null). 'nodes' wires specific node paths. "
     "'after' appends nodes after a given chain tail. Supports dry_run to "
     "preview wiring without mutating the scene.",
     {"type": "object", "properties": {
         "mode": {"type": "string", "enum": ["all", "nodes", "after"],
                  "description": "Assembly mode: 'all' (scan unwired), 'nodes' (specific paths), 'after' (append). Default: 'all'."},
         "parent": {"type": "string", "description": "LOP network path (default: /stage)"},
         "nodes": {"type": "array", "items": {"type": "string"},
                   "description": "Node paths to wire (required for 'nodes' and 'after' modes)"},
         "after": {"type": "string", "description": "Node path to append after (required for 'after' mode)"},
         "sort": {"type": "boolean", "description": "Sort nodes by canonical Solaris order (default: true)"},
         "layout": {"type": "string", "enum": ["vertical", "horizontal"],
                    "description": "Layout for nodes this assembly wires. Default vertical. A no-op does not rearrange an already wired network."},
         "dry_run": {"type": "boolean", "description": "Preview wiring plan without mutating (default: false)"},
         "aov_passes": {"type": "array", "items": {"type": "string"},
                        "description": "Auto-configure render passes after wiring (e.g. ['beauty', 'diffuse', 'normal', 'depth'])"},
     }, "required": []},
     False, False, True),

    ("synapse_solaris_build_graph", "solaris_build_graph", _identity,
     "Build a Solaris LOP network with arbitrary topology: merge nodes, "
     "sublayer stacks, parallel streams. Specify nodes and connections as "
     "a directed acyclic graph. Supports pre-built templates for common "
     "patterns (multi_asset_merge, sublayer_stack, render_pass_split, "
     "lighting_rig). "
     "For Scatter rocks/instances use recipe='scatter_instances': dry_run=true resolves live bindings "
     "read-only in one call; omit dry_run to re-resolve and build the canonical recipe. UNKNOWN means "
     "no build. Pass no nodes/connections or parameter overrides with recipe. A scatterinstances "
     "node that authors /World/scatter_rocks is held to the recipe's fixed parameters (including "
     "maxangle=20) and corrections are reported; any other scatterinstances node is built as sent. "
     "copernicus_lookdev creates a fixed modern Copernicus lookdev fixture on Houdini 22.0.508 "
     "in a new owned subnet, preserving existing display. An empty network displays the new fixture. "
     "It verifies configuration/USD, not rendered appearance. Use assemble_chain for simple linear wiring. "
     "To insert nodes between existing A->B in ONE call: reference A and B with existing:true, wire "
     "A->new...->B, and mark the last wire insert:true. No template. Do not pass display_node.",
     {"type": "object", "properties": {
         "recipe": {"type": "string", "enum": ["scatter_instances"],
                    "description": "Resolve/build the fixed Scatter recipe from live evidence. dry_run=true returns bindings without building; otherwise resolve again and build only when known. No model overrides."},
         "parent": {"type": "string", "description": "LOP network path (default: /stage). A SOP Create or other compound LOP builds in its editable network."},
         "nodes": {"type": "array", "items": {"type": "object", "properties": {
             "id": {"type": "string", "description": "Local graph ID for connections"},
             "type": {"type": "string", "description": "LOP node type (e.g. merge, sopcreate)"},
             "name": {"type": "string", "description": "Houdini node name (defaults to id)"},
             "parms": {"type": "object", "description": "Parameter values to set"},
             "existing": {"type": "boolean", "description": "Reference an artist-owned node for wiring only; leave its parameters, position and display flag intact."},
             "path": {"type": "string", "description": "Existing node path, absolute or relative to parent. Use path or name when existing is true."},
         }, "required": ["id"]}, "description": "Nodes to create or reuse by name and type (type required), or existing:true references identified by name/path."},
         "connections": {"type": "array", "items": {"type": "object", "properties": {
             "from": {"type": "string", "description": "Source node id"},
             "to": {"type": "string", "description": "Target node id"},
             "input": {"type": "integer", "minimum": 0, "description": "Target input index. Default 0 for built nodes; omitted on existing:true targets appends to a free input. Order matters for merge/sublayer."},
             "output": {"type": "integer", "minimum": 0, "description": "Source output index (default: 0)"},
             "insert": {"type": "boolean", "description": "Splice: replace this occupied input. Allowed only when the node it displaces is also in this graph and feeds the new chain (insert between two existing nodes)."},
             "replace": {"type": "boolean", "description": "Rewire this occupied input to the new source even if the old upstream then feeds nothing (e.g. turn a fan-out into a chain). The reply names any orphaned upstream."},
         }, "required": ["from", "to"]}, "description": "Connection wiring"},
         "display_node": {"type": "string", "description": "Node id to set display flag (auto-detects if omitted)"},
         "template": {"type": "string", "enum": ["multi_asset_merge", "sublayer_stack", "render_pass_split", "lighting_rig", "hdri_lighting", "instanceable_assets", "variant_selector", "copernicus_lookdev"],
                      "description": "Pre-built topology template (optional). A template alone is a COMPLETE call — pass it WITHOUT nodes/connections and the topology is built in one call; rendered appearance requires separate verification (use this for 'create a solaris scene/network' requests instead of creating LOP nodes one at a time)."},
         "template_params": {"type": "object", "description": "Template parameters. copernicus_lookdev accepts only name, base_color (scene-linear RGB in 0..1), noise_type, frequency and octaves; 256x256 fixed textures. No node/connection or display overrides. Existing names are refused."},
         "layout": {"type": "string", "enum": ["vertical", "horizontal"], "description": "New graph layout. Default vertical; horizontal flows left to right."},
         "relayout": {"type": "boolean", "description": "Explicitly reorganize reused nodes named in this graph. Default false preserves their positions; existing:true references always stay fixed."},
         "dry_run": {"type": "boolean", "description": "Preview graph without creating (default: false)"},
         "badge_check": {"type": "boolean", "description": "Check for error badges on new nodes (default true). Errors fail the build. Inspect any partial edits."},
         "frame": {"type": "boolean", "description": "Select the new nodes and frame them with their immediate upstream/downstream neighbours in the Network Editor (default: true). Done only when the artist has not changed the selection, the current node or the view since SYNAPSE last looked (a SYNAPSE panel send, or its own last framing); otherwise the build leaves all three alone and reports why in frame_skipped. Before any panel turn in this Houdini session there is no record, so nothing is framed. Cosmetic; never fails a build."},
         "splice_layout": {"type": "string", "enum": ["inline", "side"], "description": "Placement for insert:true splices. inline (default): new nodes go directly below the upstream node in its column and only the downstream chain in that column shifts down (reported in layout.shifted). side: a separate column beside it; no existing node moves."},
     }, "required": []},
     False, False, True),

    # ---------------------------------------------------------------------
    # Solaris NodeFlow tool family (RELAY-SOLARIS Phase 3; registered SR1 M1)
    # Implementations: python/synapse/mcp/tool_impls/solaris/
    # Handlers:        python/synapse/server/handlers_solaris_tools.py
    # Schemas below are derived from each tool's schema_<name>.py TOOL_SCHEMA
    # reconciled with its validate()/execute() parameter reads.
    #
    # SR1 M5 — `synapse_solaris_import_megascans` is now REGISTERED. The
    # Ruling 13 gate (F9 locked-asset target + F3 orphaned material reference
    # LOP) is discharged: both repairs are proven by live 22.0.368 oracles in
    # tests/solaris/ (mutation-checked -- reinstating the `filepath` phantom
    # reddens the real-geometry ingest test; dropping `setInput(1, ref_lop)`
    # reddens F3). PENDING_TOOL_DEFS is now empty by design.
    # ---------------------------------------------------------------------

    ("synapse_solaris_component_builder", "solaris_component_builder", _identity,
     "Create a complete USD Component Builder for a production asset. "
     "Sets up Component Geometry with render/proxy/simproxy purpose outputs, "
     "Material Library with Karma Material Builders, Component Material for "
     "auto-assignment, and Component Output for export. Supports the full "
     "export -> reference round-trip workflow.",
     {"type": "object", "properties": {
         "asset_name": {"type": "string",
                        "description": "Name for the asset (e.g. 'hero_chair'). Letters, digits and underscores only; must not start with a digit."},
         "geometry_source": {"type": "string",
                             "description": "SOP path (e.g. '/obj/geo1') or file path for the geometry source."},
         "proxy_reduction": {"type": "number", "minimum": 0.0, "maximum": 1.0,
                             "description": "PolyReduce percentage for proxy geometry (0.0-1.0, default: 0.05)"},
         "materials": {"type": "array", "items": {"type": "object", "properties": {
             "name": {"type": "string", "description": "Material name (e.g. 'wood', 'red')"},
             "type": {"type": "string",
                      "enum": ["principled", "standard_surface", "karma_material_builder"],
                      "description": "Material shader type (default: karma_material_builder)"},
             "params": {"type": "object", "description": "Shader parameter overrides"},
         }, "required": ["name"]},
             "description": "Materials to create inside the Material Library."},
         "export_path": {"type": "string",
                         "description": "File path for the exported .usd asset. If omitted, sets up the node but doesn't export."},
         "generate_thumbnail": {"type": "boolean",
                                "description": "Generate a thumbnail image for the asset (default: true)"},
         "purposes": {"type": "array",
                      "items": {"type": "string", "enum": ["render", "proxy", "simproxy"]},
                      "description": "Which purpose outputs to create (default: ['render', 'proxy'])"},
         "parent_path": {"type": "string", "description": "LOP network path (default: /stage)"},
         "parent": {"type": "string", "description": "Alias for parent_path (accepted; parent_path wins)."},
     }, "required": ["asset_name"]},
     False, False, False),

    ("synapse_solaris_scene_template", "solaris_scene_template", _identity,
     "Create a full canonical Solaris scene skeleton with proper USD hierarchy. "
     "Builds the complete chain: Primitive (Xform/Group hierarchy) -> SOP imports "
     "(chained, never merged) -> Camera -> Material Library -> Karma Physical Sky "
     "-> Karma Render Settings -> USD Render ROP. Follows the NodeFlow canonical "
     "LOP chain pattern with /shot/{geo,LGT,MTL,cam}/$OS path conventions.",
     {"type": "object", "properties": {
         "scene_name": {"type": "string",
                        "description": "Root primitive name (default: 'shot'). Becomes /shot in the hierarchy."},
         # `hierarchy` was advertised here but scene_template.KNOWN_PARAMS never
         # accepted it -- validate() raised `unknown parameter(s): hierarchy` on
         # any caller who believed the schema. Removed rather than accepted:
         # the impl has no hierarchy code path to honour it.
         "sop_paths": {"type": "array", "items": {"type": "string"},
                       "description": "SOP geometry paths to import. Each creates a chained SOP Import node (sequential, never merged)."},
         "render_engine": {"type": "string", "enum": ["karma_xpu", "karma_cpu"],
                           "description": "Karma rendering engine (default: karma_xpu)"},
         "resolution": {"type": "array", "items": {"type": "integer"},
                        "minItems": 2, "maxItems": 2,
                        "description": "Render resolution [width, height] (default: [1920, 1080])"},
         "output_path": {"type": "string",
                         "description": "Render output path (default: '$HIP/render/$HIPNAME.png')"},
         "parent_path": {"type": "string", "description": "LOP network path (default: /stage)"},
         "parent": {"type": "string", "description": "Alias for parent_path (accepted; parent_path wins)."},
     }, "required": []},
     False, False, False),

    ("synapse_solaris_create_variants", "solaris_create_variants", _identity,
     "Create material and/or geometry variants on a USD Component Builder asset. "
     "Material variants duplicate Component Material nodes with different Karma "
     "Material Builders. Geometry variants duplicate Component Geometry and merge "
     "via Component Geometry Variants node. Use Explore Variants to preview.",
     {"type": "object", "properties": {
         "component_path": {"type": "string", "description": "Path to the Component Builder subnet."},
         "variant_type": {"type": "string", "enum": ["material", "geometry"],
                          "description": "Type of variant to create."},
         "variants": {"type": "array", "items": {"type": "object", "properties": {
             "name": {"type": "string", "description": "Variant name (e.g. 'red', 'blue')"},
             "material": {"type": "object",
                          "description": "Material parameters (variant_type='material' only)"},
             "geometry_source": {"type": "string",
                                 "description": "SOP path or file path (variant_type='geometry' only)"},
         }, "required": ["name"]},
             "description": "List of variants to create. At least 2 are required."},
         "add_explore_node": {"type": "boolean",
                              "description": "Add an Explore Variants node after the component (default: true)"},
     }, "required": ["component_path", "variant_type", "variants"]},
     False, False, False),

    ("synapse_solaris_set_purpose", "solaris_set_purpose", _identity,
     "Set the USD purpose on geometry within a Component Builder. "
     "Purpose controls visibility: 'render' for full-res at render time, "
     "'proxy' for low-poly in viewport, 'simproxy' for physics/collision.",
     {"type": "object", "properties": {
         "component_path": {"type": "string",
                            "description": "Path to the Component Builder subnet or Component Geometry node."},
         "geometry_name": {"type": "string",
                           "description": "Which geometry output to configure ('default', 'proxy', 'sim proxy'). Omit to use the first Component Geometry found."},
         "purpose": {"type": "string", "enum": ["render", "proxy", "simproxy"],
                     "description": "USD purpose to assign."},
     }, "required": ["component_path", "purpose"]},
     False, False, True),

    ("synapse_solaris_import_megascans", "solaris_import_megascans", _identity,
     "Import a Megascans/Fab .usdc asset into a Component Builder with proper "
     "unit scaling, grounding, proxy generation, and material extraction. "
     "Scale 0.01 converts Unreal centimeters to Houdini meters.",
     {"type": "object", "properties": {
         "usdc_path": {"type": "string", "description": "Path to the downloaded .usdc file from Fab/Megascans."},
         "asset_name": {"type": "string",
                        "description": "Name for the imported asset (e.g. 'book_01'). Letters, digits and underscores only."},
         "scale_factor": {"type": "number", "exclusiveMinimum": 0,
                          "description": "Uniform scale factor (default: 0.01 -- Unreal cm to Houdini m)"},
         "ground_asset": {"type": "boolean",
                          "description": "Apply Match Size with Justify Y: Minimum to ground the asset (default: true)"},
         "rotation_correction": {"type": "array", "items": {"type": "number"},
                                 "minItems": 3, "maxItems": 3,
                                 "description": "Optional rotation correction [rx, ry, rz] in degrees, applied after scale."},
         "proxy_reduction": {"type": "number", "minimum": 0.0, "maximum": 1.0,
                             "description": "PolyReduce percentage for proxy/simproxy (0.0-1.0, default: 0.05)"},
         "import_materials": {"type": "boolean",
                              "description": "Import the file's /materials with a Reference LOP (default: true)"},
         "export_path": {"type": "string",
                         "description": "File path for the exported .usd asset. If omitted, sets up but doesn't export."},
         "parent_path": {"type": "string", "description": "LOP network path (default: /stage)"},
         "parent": {"type": "string", "description": "Alias for parent_path (accepted; parent_path wins)."},
     }, "required": ["usdc_path", "asset_name"]},
     False, False, False),

    # -- Solaris Compose (PRD 7, promoted 2026-08-14: these were WS-only
    # handlers forward-staged in panel/bridge_adapter.py; now registry-live) --
    ("synapse_solaris_shotsetup_karma_xpu", "solaris_shotsetup_karma_xpu", _identity,
     "Scaffold a render-ready Karma shot (camera, lights, render settings, "
     ".usd layer files). Undo does not remove files on disk. ",
     {"type": "object", "properties": {
         "stage": {"type": "string", "description": "LOP network path (default: /stage)"},
         "shot": {"type": "string", "description": "Shot name (default: 'shot')"},
         "engine": {"type": "string", "description": "Karma engine (default: 'xpu')"},
         "resolution": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2,
                        "description": "Render resolution [width, height]. If omitted, show-config resolution.render is used."},
         "layer_dir": {"type": "string", "description": "Directory for department .usd layer files (writes disk; APPROVE gate)"},
         "verify": {"type": "boolean", "description": "Verify with a stage readback cook (default: true; false skips the cold-cook so the GUI can't freeze)"},
     }},
     False, False, False),

    ("synapse_matlib_bind", "matlib_bind", _identity,
     "Bind a USD material to prim targets in a LOP stage.",
     {"type": "object", "properties": {
         "material": {"type": "string", "description": "Material prim path (e.g. '/materials/red')"},
         "targets": {"oneOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}],
                     "description": "Prim target pattern (string) or list of prim paths"},
         "stage": {"type": "string", "description": "LOP network path (default: /stage)"},
         "input_node": {"type": "string", "description": "LOP node to wire after (optional)"},
         "strength": {"type": "string", "enum": ["fallback", "strong", "weak"],
                      "description": "Binding strength (assignmaterial bindstrength menu, optional)"},
     }, "required": ["material", "targets"]},
     False, False, True),

    ("synapse_assess_render_ready", "assess_render_ready", _identity,
     "Render-readiness report for a LOP stage (camera, products, settings). Read-only.",
     {"type": "object", "properties": {
         "stage": {"type": "string", "description": "LOP network path (default: /stage)"},
         "engine": {"type": "string", "description": "Renderer engine hint (optional, e.g. 'xpu')"},
     }},
     True, False, True),

    # -- Spatial lane (D6, R-5): the camera path read and its trail ----------
    # Handlers: python/synapse/server/handlers_spatial.py over the pure-numpy
    # core python/synapse/spatial/path.py. Exactly these two are registered;
    # describe/classify/frustum stay unregistered (rule D-1).
    ("synapse_spatial_path", "get_spatial_path",
     _filter_keys(("node", "camera", "frames", "against")),
     "Measure how a Solaris camera moves across the shot and how close it comes to the "
     "scene: travel, height, yaw sweep, a fitted arc radius and a move class, plus the "
     "nearest geometry with its frame and side of the lens, and whether its path is drawn "
     "on that stage now. Read-only: no playhead move, "
     "no forced cook, nothing authored; what it cannot read comes back UNKNOWN, never guessed.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "LOP node whose stage is read (default: /stage's display node)"},
         "camera": {"type": "string", "description": "Camera prim path, Camera LOP path or camera name (default: the render settings' camera)"},
         "frames": {"type": "string", "description": "Frames to sample: '1-120', '1-120x5' or '40' (default: the scene's frame range)"},
         "against": {"type": "string", "enum": ["auto", "splats", "mesh", "none"],
                     "description": "What clearance is measured against. auto (default): splat centres when the stage has splats, else mesh vertices."},
     }, "required": []},
     True, False, True),

    ("synapse_spatial_trail", "spatial_trail",
     _filter_keys(("node", "camera", "frames", "purpose")),
     "Draw a camera's measured path in the scene as one guide curve: SYNAPSE writes one "
     "Python Script LOP above the node (display flag untouched, one undo step) and returns "
     "the same measurements as synapse_spatial_path. Pass no code and no coordinates; it is "
     "a snapshot, so call it again after the move changes.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "LOP node the trail is spliced above (default: /stage's display node)"},
         "camera": {"type": "string", "description": "Camera prim path, Camera LOP path or camera name (default: the render settings' camera)"},
         "frames": {"type": "string", "description": "Frames to draw: '1-120', '1-120x5' (default: the scene's frame range)"},
         "purpose": {"type": "string", "enum": ["proxy", "guide", "default", "render"],
                     "description": "USD purpose of the curve (default: proxy, which Karma's default render settings leave out)"},
     }, "required": []},
     False, False, True),

    ("houdini_configure_light_linking", "configure_light_linking", _identity,
     "Configure light linking between lights and geometry via USD collections. "
     "Control which geometry a light illuminates or casts shadows on. "
     "Actions: 'include' (limit illumination), 'exclude' (block illumination), "
     "'shadow_include'/'shadow_exclude' (shadow control), 'reset' (illuminate everything).",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "LOP node path. If omitted, uses current selection."},
         "light_path": {"type": "string", "description": "USD prim path of the light"},
         "action": {"type": "string",
                    "enum": ["include", "exclude", "shadow_include", "shadow_exclude", "reset"],
                    "description": "Light linking action (default: include)"},
         "geo_paths": {"type": "array", "items": {"type": "string"},
                       "description": "Geometry prim paths to include/exclude (not needed for reset)"},
     }, "required": ["light_path"]},
     False, True, False),

    # -- Materials --
    ("houdini_create_textured_material", "create_textured_material", _identity,
     "Create a production MaterialX material with texture file inputs. "
     "Supports diffuse, roughness, metalness, normal, opacity, and displacement maps. "
     "Handles UDIM textures and UV coordinate wiring automatically. "
     "Use this for textured lookdev; use create_material for simple solid colors.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "LOP node to wire after (optional)"},
         "name": {"type": "string", "description": "Material name (default: textured_material)"},
         "diffuse_map": {"type": "string", "description": "Path to diffuse/albedo texture file"},
         "roughness_map": {"type": "string", "description": "Path to roughness texture file"},
         "metalness_map": {"type": "string", "description": "Path to metalness texture file"},
         "normal_map": {"type": "string", "description": "Path to normal map texture file"},
         "displacement_map": {"type": "string", "description": "Path to displacement map texture file"},
         "opacity_map": {"type": "string", "description": "Path to opacity/alpha texture file"},
         "roughness": {"type": "number", "description": "Scalar roughness fallback if no texture (0-1)"},
         "metalness": {"type": "number", "description": "Scalar metalness fallback if no texture (0-1)"},
         "geo_pattern": {"type": "string", "description": "Optional geometry prim pattern to auto-assign material"},
     }, "required": []},
     False, True, False),

    ("houdini_create_material", "create_material", _identity,
     "Create a material with a shader in the LOP network. Supports presets "
     "(glass, mirror, rough_metal, polished_metal, skin, cloth, plastic, ceramic, wax, rubber) "
     "and category-based organization. Explicit params override preset values.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "LOP node to wire after (optional)"},
         "name": {"type": "string", "description": "Material name"},
         "preset": {"type": "string", "description": "Material preset (glass, mirror, rough_metal, polished_metal, skin, cloth, plastic, ceramic, wax, rubber). Explicit params override preset values"},
         "category": {"type": "string", "description": "Material category for organization (e.g. 'metal', 'cloth'). Creates /materials/{category}/{name} hierarchy"},
         "shader_type": {"type": "string", "description": "Shader type (default: mtlxstandard_surface)"},
         "base_color": {"type": "array", "items": {"type": "number"}, "description": "[r, g, b] 0-1"},
         "metalness": {"type": "number", "description": "Metalness 0-1"},
         "roughness": {"type": "number", "description": "Roughness 0-1"},
         "opacity": {"type": "number", "description": "Opacity 0-1 (1=fully opaque)"},
         "emission": {"type": "number", "description": "Emission weight 0-1"},
         "emission_color": {"type": "array", "items": {"type": "number"}, "description": "Emission color [r, g, b] 0-1"},
         "subsurface": {"type": "number", "description": "Subsurface scattering weight 0-1"},
         "subsurface_color": {"type": "array", "items": {"type": "number"}, "description": "Subsurface color [r, g, b] 0-1"},
         "transmission": {"type": "number", "description": "Transmission weight 0-1 (glass, liquids)"},
         "coat": {"type": "number", "description": "Clearcoat weight 0-1 (car paint, varnish)"},
         "coat_roughness": {"type": "number", "description": "Clearcoat roughness 0-1"},
         "ior": {"type": "number", "description": "Index of refraction (glass=1.5, water=1.33, diamond=2.42)"},
     }, "required": []},
     False, True, False),

    ("houdini_assign_material", "assign_material", _identity,
     "Assign a material to geometry prims.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "LOP node to wire after (optional)"},
         "prim_pattern": {"type": "string", "description": "Geometry prim path or pattern"},
         "material_path": {"type": "string", "description": "USD material path"},
     }, "required": ["prim_pattern", "material_path"]},
     False, True, False),

    ("houdini_read_material", "read_material", _identity,
     "Read what material is assigned to a prim and its shader settings.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "LOP node (optional)"},
         "prim_path": {"type": "string", "description": "USD prim to inspect"},
     }, "required": ["prim_path"]},
     True, False, True),

    # -- Knowledge / RAG --
    ("synapse_knowledge_lookup", "knowledge_lookup",
     _filter_keys(("query", "context", "k", "parm", "compact")),
     "Look up Houdini knowledge: parameter names, node types, workflow guides. "
     "Pass context (cop/lop/...) to disambiguate a node type present in more than "
     "one context; a bare ambiguous type returns a disambiguation list. A node "
     "answer carries every parameter's internal name(s) and channel(s).",
     {"type": "object", "properties": {
         "query": {"type": "string", "description": "Natural language query, or a node type to look up"},
         "context": {"type": "string", "description": "Node context to disambiguate on: cop, lop, cop2, ... (optional)"},
         "k": {"type": "integer", "description": "Max candidates in a disambiguation list (default 6)", "minimum": 1, "maximum": 25},
     }, "required": ["query"]},
     True, False, True),

    # -- Introspection --
    ("synapse_inspect_selection", "inspect_selection", _identity,
     "Read-only selection topology: exact wire ports, boundary connections, limits and "
     "node identities. Defaults to a fast scan without geometry or parameter evaluation. "
     "Explicit pinned paths and expected identities refuse missing or replaced nodes; "
     "this inspection scope does not constrain other mutation tools.",
     {"type": "object", "properties": {
         "depth": {"type": "integer", "minimum": 0, "maximum": 5, "default": 0,
                   "description": "Optional upstream traversal depth; default 0 observes selected nodes and their boundary wires."},
         "max_nodes": {"type": "integer", "minimum": 1, "maximum": 500, "default": 200,
                       "description": "Total selected and upstream node observation budget."},
         "max_edges": {"type": "integer", "minimum": 1, "maximum": 5000, "default": 2000},
         "include_parameters": {"type": "boolean", "default": False,
                                "description": "Opt in to evaluating modified parameter values."},
         "include_geometry": {"type": "boolean", "default": False,
                              "description": "Opt in to geometry reads, which may cook nodes."},
         "node_paths": {"type": "array", "maxItems": 500, "uniqueItems": True,
                        "items": {"type": "string"},
                        "description": "Explicit absolute paths instead of current selection; an empty list remains empty."},
         "expected_identities": {"type": "array", "maxItems": 500,
                                 "items": {"type": "object", "properties": {
                                     "path": {"type": "string"}, "session_id": {"type": "integer", "minimum": 0}},
                                     "required": ["path", "session_id"]},
                                 "description": "Captured identities, matching node_paths exactly."},
         "expected_scene": {"type": "object", "properties": {
             "session_token": {"type": "string"}, "hip_path": {"type": "string"},
             "houdini_version": {"type": ["string", "null"]}},
             "required": ["session_token", "hip_path"],
             "description": "Captured scene/session evidence for pinned refresh."},
         "expected_topology_hash": {"type": "string", "pattern": "^[0-9a-f]{64}$",
                                    "description": "Optional wiring precondition; requires all pinned paths, identities and scene fields."},
     }, "required": []},
     True, False, True),

    ("synapse_inspect_scene", "inspect_scene", _identity,
     "Bird's-eye scene overview: node tree, context breakdown, warnings, sticky notes. "
     "Errors, warnings and missing texture files are read at every depth, inside "
     "subnets and materials too; search_note says what was not read.",
     {"type": "object", "properties": {
         "root": {"type": "string", "description": "Starting node path (default: '/')"},
         "max_depth": {"type": "integer", "description": "Levels of node tree to list (default: 3). Problems are read below it too."},
         "context_filter": {"type": "string", "description": "Filter by category (e.g. 'Sop')"},
         "find": {"type": "string", "description": "Find nodes by name or type at any depth (e.g. 'mtlximage'); returns their paths instead of the tree"},
     }, "required": []},
     True, False, True),

    ("synapse_inspect_node", "inspect_node", _identity,
     "Deep-dive into a single node: all parameters, expressions, code, geometry, HDA info.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "Full node path"},
         "include_code": {"type": "boolean", "description": "Include VEX/Python code (default: true)"},
         "include_geometry": {"type": "boolean", "description": "Include geometry attributes -- point/prim counts, bounds, attrs (default: false; opt in when you need geo)"},
         "include_expressions": {"type": "boolean", "description": "Include expressions (default: true)"},
     }, "required": ["node"]},
     True, False, True),

    # -- Resource-aware cache advisor (Mile 4, Phase 1, R-CACHE-1) --
    # Read-only, feature-flagged off by default (SYNAPSE_CACHE_ADVISOR_ENABLED).
    # Passive observation only: no forced cook, no disk write, no node creation.
    ("synapse_assess_cache", "assess_cache", _identity,
     "Read-only resource-aware cache advisor (Phase 1). Passively observes a node "
     "(no forced cook, no disk write, no node creation) and returns a deterministic "
     "cache recommendation -- verdict, confidence, cost estimates -- or "
     "'measure_first'/'unsupported' when evidence is missing or the context has no "
     "validated strategy yet. On the live path today, evidence is limited to cook-time/ "
     "geometry-memory (no calibrated size/RAM/GPU/manifest data yet), so 'measure_first' "
     "and 'unsupported' dominate real results -- richer verdicts (cache_now, "
     "optimize_first, use_valid_cache, ...) are reachable once later phases add those "
     "evidence sources. An LLM's free text never alters the structured verdict, and this "
     "tool takes no policy/threshold input -- verdicts always use the one project-default "
     "safety policy. Feature-flagged off by default; set SYNAPSE_CACHE_ADVISOR_ENABLED=1 "
     "to enable.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "Full node path to assess (e.g. '/obj/geo1/vellumsolver1'). Optional if a node is currently selected in Houdini."},
         "frame_start": {"type": "integer", "description": "Optional target frame range start."},
         "frame_end": {"type": "integer", "description": "Optional target frame range end."},
         "expected_future_reads": {"type": "number", "description": "Optional: how many times this cache is expected to be read/replayed."},
         "is_solver_result": {"type": "boolean", "description": "Optional hint: is this node the boundary right after a solver/simulation result? Never guessed -- omit if unknown."},
         "is_independent_frames": {"type": "boolean", "description": "Optional hint: are frames independent/parallelizable rather than sequential/stateful? Never guessed -- omit if unknown."},
         "data_class": {"type": "string", "enum": ["geometry_mixed", "vdb_only", "unknown"], "description": "Optional hint: output data class, used for SOP strategy selection."},
     }, "required": []},
     True, False, True),

    # -- Existing-network visual organization --
    ("houdini_layout_network", "layout_network", _identity,
     "Organize explicitly named existing nodes without rebuilding, renaming, changing parameters, "
     "rewiring or changing output flags. One native Undo reverses the visual changes. "
     "Inspect first. Use plain for orientation, focus for readable sections and muted colors, "
     "or assets with explicit asset groups; unassigned nodes get a shared assembly/output section. "
     "Labels add readable comments while retaining artist comments. Existing unrelated boxes are "
     "retained; regrouping part of an artist box is rejected. replace_boxes explicitly replaces "
     "named boxes containing only selected nodes.",
     {"type": "object", "additionalProperties": False, "properties": {
         "parent": {"type": "string", "description": "Existing network path (default /stage)."},
         "nodes": {"type": "array", "minItems": 1, "maxItems": 256, "uniqueItems": True,
                   "items": {"type": "string"}, "description": "Absolute paths of existing direct children."},
         "orientation": {"type": "string", "enum": ["vertical", "horizontal"]},
         "style": {"type": "string", "enum": ["plain", "focus", "assets"]},
         "spacing": {"type": "number", "minimum": 1, "maximum": 4,
                     "description": "Spacing multiplier; focus/assets already use generous spacing."},
         "groups": {"type": "array", "maxItems": 32, "items": {
             "type": "object", "additionalProperties": False, "properties": {
                 "label": {"type": "string", "minLength": 1, "maxLength": 64},
                 "nodes": {"type": "array", "minItems": 1, "uniqueItems": True,
                           "items": {"type": "string"}},
             }, "required": ["label", "nodes"]},
             "description": "Explicit asset/section membership. Required for assets; each node in at most one group."},
         "labels": {"type": "object", "additionalProperties": {
             "type": "string", "minLength": 1, "maxLength": 120},
             "description": "Selected node path to readable explanation; preserves node names/references."},
         "replace_boxes": {"type": "array", "maxItems": 64, "uniqueItems": True,
                           "items": {"type": "string"},
                           "description": "Existing box names explicitly replaced; every item must be selected."},
         "dry_run": {"type": "boolean", "description": "Preview positions, sections and labels without changing the network."},
     }, "required": ["nodes"]},
     False, False, True),
    # -- Resource-aware cache INSERTION (R-CACHE-1 Phase 2, buildable half) --
    # Undoable GRAPH MUTATION: creates + wires a File Cache SOP between the assessed source
    # node and its downstream consumers, inside one hou.undos.group. Sets the output-path
    # PARAMETER; writes NO disk, never cooks/saves the File Cache. Feature-flagged off by
    # default (shares SYNAPSE_CACHE_ADVISOR_ENABLED). readOnlyHint=False (mutation),
    # destructiveHint=False (undoable, non-destructive), idempotentHint=False (each call
    # creates a new node).
    ("synapse_insert_cache", "insert_cache", _identity,
     "Insert and wire a File Cache SOP at the boundary recommended by synapse_assess_cache "
     "(Phase 2 insertion, undoable). Consumes the decision_id returned by synapse_assess_cache, "
     "re-resolves the strategy, and inserts the File Cache between the source node and its "
     "downstream consumers inside a single Houdini undo group. The "
     "File Cache's output-path parameter is SET but NOTHING is written to disk and the node is "
     "never cooked or saved (baking is a separate, out-of-scope action). The node type and "
     "parameters are derived solely from the registry-resolved strategy; a free-text "
     "explanation cannot alter them. Rejects unknown, expired, drifted, or unsupported "
     "decisions with a clean structured error and no mutation. Feature-flagged off by default; "
     "set SYNAPSE_CACHE_ADVISOR_ENABLED=1 to enable.",
     {"type": "object", "properties": {
         "decision_id": {"type": "string", "description": "The decision_id returned by synapse_assess_cache for the node to cache."},
         "explanation": {"type": "string", "description": "Optional free-text note recorded in the receipt/audit trail only. Does NOT affect the boundary plan -- parameters come solely from the registry-resolved strategy."},
     }, "required": ["decision_id"]},
     False, False, False),

    # -- APEX rig control (one build) --
    # The one tool that reaches into a rig, by the recorded exception to boundary
    # rule D-H22-3 (docs/SYNAPSE_H22_BOUNDARY.md section 6, 2026-11-27). It adds a
    # control to a rig that exists; it builds none. The host generates the node's
    # code, so the schema carries no code, no node names and no directions.
    # readOnlyHint=False (it builds), destructiveHint=False (one undo step, the
    # packed rig upstream untouched), idempotentHint=True (a second call finds
    # its own node and changes nothing).
    ("synapse_add_explode_control", "add_explode_control",
     _filter_keys(("node", "travel")),
     "Add an explode control to an APEX rig. SYNAPSE writes one Python SOP after the node "
     "that packs the character (one undo step): it hands on a copy of the rig with one new "
     "control, explode, and carries an explode slider (0 closed, 1 open). Pass the rig's node "
     "or any node below it; pass no code and no directions. The directions are the asset's "
     "own: each point of the rest shape needs a vector attribute explode_offset, its move at "
     "full explode, and the tool refuses an asset that has none. The rig must already be "
     "cooked; nothing is force-cooked. A second call reports the control is already there.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "The rig's node, or any node below it (Scene Animate, Rig Pose, Scene Invoke). The control goes in after the node that first packs the character."},
         "travel": {"type": "number", "description": "How far up the handle goes for a full explode, in scene units (default: a quarter of the asset's height)"},
     }, "required": ["node"]},
     False, False, True),

    # -- Lights by role (one build from one line) --
    # The artist names the subject and states the rule. The host builds the
    # lights, writes the links (read back by computed membership), boxes the
    # roles, notes on a sticky what the links do and stores the rule as the
    # reason (never in the scene: it can name a client). The schema carries
    # no code, no node names and no positions. readOnlyHint=False,
    # destructiveHint=False (one undo step), idempotentHint=True (a second call
    # finds its boxes and changes nothing).
    ("synapse_light_by_role", "light_by_role",
     _filter_keys(("subject", "rule", "parent", "node")),
     "Light a subject by role in one step. Builds set lights that skip the subject, hero "
     "lights that light only the subject, a fill dome, the light links (checked on the "
     "cooked stage) and a Karma render tail, boxes them SCENE / SET LIGHTS / HERO LIGHTS / "
     "FILL + LINKS / RENDER, notes on a sticky what the links do, and stores a rule the artist stated as the reason "
     "for later recall. One undo step. Use it when the artist asks to light something by "
     "role or says which lights skip or light only a subject.",
     {"type": "object", "properties": {
         "subject": {"type": "string", "description": "The subject's prim name or path, e.g. TEAPOT"},
         "rule": {"type": "string", "description": "The artist's own sentence, copied word for word"},
         "parent": {"type": "string", "description": "LOP network (default /stage)"},
         "node": {"type": "string", "description": "Node to build after (default: the display node)"},
     }, "required": ["subject", "rule"]},
     False, False, True),

    # -- One camera, one light (scene_recipes/placing.py) --
    # The model says what was meant, SYNAPSE works out where that is and reads the
    # result off the stage. One undo step each; no code in the schema.
    ("synapse_place_camera", "place_camera",
     _filter_keys(["subject", "camera", "name", "side", "height", "framing", "distance", "focal_length", "after", "parent"]),
     "Frame a shot: a new camera on its subject, or an existing one turned to it. Don't work out positions "
     "or angles yourself: say what was asked and SYNAPSE places it on the stage, wires it in and returns what the camera "
     "really sees. Use it for every request for a camera, a view or a framing, unless the artist gave the numbers.",
     {"type": "object", "properties": {
         "subject": {"type": "array", "items": {"type": "string"}, "description": "Names or prim paths to have in the picture; leave out for everything"},
         "camera": {"type": "string", "description": "An existing camera to turn; leave out for a new one"},
         "name": {"type": "string", "description": "Name for a new camera"},
         "side": {"type": "string", "enum": ["front", "back", "left", "right", "front_left", "front_right", "back_left", "back_right"]},
         "height": {"type": "string", "enum": ["low", "eye", "high", "top"], "description": "low looks up, high looks down"},
         "framing": {"type": "string", "enum": ["whole", "close", "wide"], "description": "close cuts the subject off on purpose (default whole)"},
         "distance": {"type": "number", "description": "Only if the artist said how far, in scene units"},
         "focal_length": {"type": "number", "description": "mm, only if the artist said so"},
         "after": {"type": "string", "description": "Node it goes after, only if the artist named one"},
         "parent": {"type": "string", "description": "LOP network (default /stage)"},
     }},
     False, False, False),
    ("synapse_place_light", "place_light",
     _filter_keys(["kind", "name", "side", "height", "color", "exposure", "picture", "subject", "after", "parent"]),
     "Add one light: a sun (distant), a sky (dome), an area, disk or sphere light. SYNAPSE places it, wires it in "
     "and returns the light's real type. Use it for every light the artist asks for, one call each: "
     "\"late afternoon\" is a sun with height low and color warm, and a sky with color cool.",
     {"type": "object", "properties": {
         "kind": {"type": "string", "enum": ["sun", "sky", "area", "disk", "sphere"], "description": "distant light = sun, dome light = sky"},
         "name": {"type": "string"},
         "side": {"type": "string", "enum": ["front", "back", "left", "right", "front_left", "front_right", "back_left", "back_right"],
                  "description": "Where it comes from, as the camera sees it"},
         "height": {"type": "string", "enum": ["low", "eye", "high", "top"]},
         "color": {"type": ["string", "array"], "items": {"type": "number"}, "description": "warm, neutral, cool or [r, g, b]"},
         "exposure": {"type": "number", "description": "Only if the artist said a value"},
         "picture": {"type": "string", "description": "An HDRI file for a sky"},
         "subject": {"type": "array", "items": {"type": "string"}, "description": "What it lights; leave out for everything"},
         "after": {"type": "string", "description": "Node it goes after, only if the artist named one"},
         "parent": {"type": "string", "description": "LOP network (default /stage)"},
     }, "required": ["kind"]},
     False, False, False),

    # -- Sim caches (sims/cache_control.py) --
    # Not read-only: run may start a background write, and only on a node the
    # artist set to automatic. There is no argument for a yes or for the mode.
    ("synapse_sim_cache", "sim_cache", _filter_keys(("node", "action")),
     "Cache one File Cache SOP. estimate: frames, size if known, folder; writes "
     "nothing. run: starts only if the artist set this node to automatic, else "
     "returns the question to ask. status, stop: its job.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "File Cache SOP path"},
         "action": {"type": "string", "enum": ["estimate", "run", "status", "stop"]},
     }, "required": ["node", "action"]},
     False, False, False),

    # -- Network Explain --
    ("houdini_network_explain", "network_explain", _network_explain_payload,
     "Walk a Houdini node network and produce a structured explanation: data flow order, "
     "detected workflow patterns (scatter, terrain, simulation, VDB, etc.), non-default "
     "parameter values, and suggested parameters to promote for HDA interfaces.",
     {"type": "object", "properties": {
         "root_path": {"type": "string", "description": "Path to network root (e.g. '/obj/geo1')"},
         "depth": {"type": "integer", "description": "How deep to traverse subnets (default: 2, max: 5)"},
         "detail_level": {"type": "string", "enum": ["summary", "standard", "detailed"],
                          "description": "Level of detail (default: standard)"},
         "include_parameters": {"type": "boolean", "description": "Include key non-default parameter values (default: true)"},
         "include_expressions": {"type": "boolean", "description": "Include channel expressions (default: false)"},
         "format": {"type": "string", "enum": ["prose", "structured", "help_card"],
                    "description": "Output format (default: structured)"},
     }, "required": ["root_path"]},
     True, False, True),

    ("houdini_dive", "dive", _filter_keys(("ask", "node", "what")),
     "Follow one value or one node through the scene, with proof for each step. "
     "trace: which node set a value, such as Cd on a SOP or exposure on a light, inside nested networks. "
     "why: what keeps a node or setting from showing in the result. "
     "reach: what a node or setting affects. Steps marked off are linked and not used now. "
     "model: whether a .onnx file fits the node that uses it and the data that arrives, tensor by tensor. "
     "who: whether SYNAPSE set a value, and when. "
     "Changes nothing and starts no cook: a value that only a cook could give is reported as not read, and a node "
     "that Houdini works out again by itself while a trace reads it is named. "
     "State needs_cook lists what would have to cook, state choose lists the names that fit, "
     "state partly means unread says what is missing.",
     {"type": "object", "properties": {
         "ask": {"type": "string", "enum": ["trace", "why", "reach", "model", "who"]},
         "node": {"type": "string", "description": "Path of a node, a setting (why, reach) or a USD primitive (trace). Leave out with ask model to list every model in the scene"},
         "what": {"type": "string", "description": "The value to follow (required for trace), or a setting on the node. With ask model: expects, scene, or nothing to check the fit"},
     }, "required": ["ask"]},
     True, False, True),

    # -- Memory --
    ("synapse_context", "context", _passthrough,
     "Get project context from Synapse memory.",
     _EMPTY_SCHEMA, True, False, True),

    ("synapse_search", "search",
     _filter_keys(("query", "scope")),
     "Search project memory for relevant entries.",
     {"type": "object", "properties": {
         "query": {"type": "string", "description": "Search query"},
         "scope": {"type": "string", "enum": ["all", "scene", "project"], "description": "Filter canonical memory tiers; default all in the current project store."},
     }, "required": ["query"]},
     True, False, True),

    ("synapse_recall", "recall",
     _filter_keys(("query", "scope")),
     "Look up the stored reason for a past decision. Call it first when the artist "
     "asks why something was added, changed or chosen.",
     {"type": "object", "properties": {
         "query": {"type": "string", "description": "The subject in plain words, e.g. 'explode control'. Not a node path or node name."},
         "scope": {"type": "string", "enum": ["all", "scene", "project"], "description": "Leave unset to search every decision. Set scene or project only when the artist names one."},
     }, "required": ["query"]},
     True, False, True),

    ("synapse_decide", "decide", _decide_payload,
     "Record a decision with reasoning. Use scope=project for a shared project decision; "
     "scope=scene (default) records a shot-tier decision. Reports actual scope and storage.",
     {"type": "object", "properties": {
         "decision": {"type": "string", "description": "The decision made"},
         "reasoning": {"type": "string", "description": "Why this decision was made"},
         "alternatives": {"type": "string", "description": "Alternatives considered"},
         "scope": {"type": "string", "enum": ["scene", "project"], "description": "Requested scope. Default scene; select project explicitly for project-wide decisions."},
         "tags": {"type": "array", "items": {"type": "string"}, "description": "Optional descriptive tags."},
     }, "required": ["decision"]},
     False, False, False),

    ("synapse_add_memory", "add_memory", _add_memory_payload,
     "Add a memory entry to the project.",
     {"type": "object", "properties": {
         "content": {"type": "string", "description": "Memory content to store"},
         "memory_type": {"type": "string", "description": "Type (note, context, reference, task)"},
         "tags": {"type": "array", "items": {"type": "string"}, "description": "Tags"},
     }, "required": ["content"]},
     False, False, True),

    # -- Scene Memory (Living Memory) --
    ("synapse_project_setup", "project_setup", _identity,
     "Call this FIRST in every session. Returns project memory, scene memory, "
     "agent state, and evolution stage. Without this, you have no context.",
     {"type": "object", "properties": {
         "force_refresh": {"type": "boolean", "description": "Force re-read (default: false)"},
     }, "required": []},
     False, False, True),

    ("synapse_memory_write", "memory_write", _identity,
     "Write a memory entry to scene or project memory.",
     {"type": "object", "properties": {
         "entry_type": {"type": "string", "description": "Type of memory entry"},
         "content": {"type": "object", "description": "Entry content"},
         "scope": {"type": "string", "enum": ["scene", "project", "both"], "description": "Where to write"},
     }, "required": ["entry_type", "content"]},
     False, False, False),

    ("synapse_memory_query", "memory_query", _identity,
     "Query scene or project memory.",
     {"type": "object", "properties": {
         "query": {"type": "string", "description": "Search query"},
         "scope": {"type": "string", "enum": ["scene", "project", "all"]},
         "type_filter": {"type": "string"},
     }, "required": ["query"]},
     True, False, True),

    ("synapse_memory_status", "memory_status", _passthrough,
     "Get memory system status: evolution stage, file sizes, session count.",
     _EMPTY_SCHEMA, True, False, True),

    ("synapse_sleep_pass", "sleep_pass", _passthrough,
     "Run Moneta consolidation/decay (the Moneta memory backend). DESTRUCTIVE: "
     "permanently prunes unprotected memories; gated APPROVE. Returns a prune "
     "audit (pruned ids + before/after counts). No-op under the default jsonl backend.",
     {"type": "object", "properties": {}, "required": []},
     False, True, False),

    # -- HDA (Houdini Digital Asset) --
    ("houdini_hda_create", "hda_create", _identity,
     "Convert a subnet into a Houdini Digital Asset (HDA). "
     "Sets metadata (author, version), installs the .hda file. "
     "The subnet must already exist -- use create_node to build it first.",
     {"type": "object", "properties": {
         "subnet_path": {"type": "string", "description": "Path to subnet node to convert"},
         "operator_name": {"type": "string", "description": "Internal operator type name"},
         "operator_label": {"type": "string", "description": "Human-readable label"},
         "category": {"type": "string", "enum": ["Sop", "Object", "Driver", "Lop", "Top"],
                      "description": "Node category for the HDA"},
         "version": {"type": "string", "description": "SemVer version (default: 1.0.0)"},
         "save_path": {"type": "string", "description": "File path to save the .hda file"},
         "min_inputs": {"type": "integer", "description": "Minimum inputs (default: 0)"},
         "max_inputs": {"type": "integer", "description": "Maximum inputs (default: 1)"},
         "icon": {"type": "string", "description": "Optional icon name"},
     }, "required": ["subnet_path", "operator_name", "operator_label", "category", "save_path"]},
     False, True, False),

    ("houdini_hda_promote_parm", "hda_promote_parm", _identity,
     "Promote an internal node parameter to the HDA's top-level interface. "
     "Idempotent -- re-promoting updates rather than duplicates.",
     {"type": "object", "properties": {
         "hda_path": {"type": "string", "description": "Path to the HDA instance node"},
         "internal_node": {"type": "string", "description": "Relative path to internal node"},
         "parm_name": {"type": "string", "description": "Parameter name on the internal node"},
         "label": {"type": "string", "description": "Optional label override"},
         "folder": {"type": "string", "description": "Optional folder/tab name"},
         "callback": {"type": "string", "description": "Optional function name in the HDA's Python module, e.g. on_change"},
         "conditions": {"type": "object", "description": "Optional visibility conditions"},
     }, "required": ["hda_path", "internal_node", "parm_name"]},
     False, True, True),

    ("houdini_hda_set_help", "hda_set_help", _identity,
     "Set help documentation on an HDA. Generates Houdini wiki markup "
     "from structured inputs: summary, description, per-parameter help, and tips.",
     {"type": "object", "properties": {
         "hda_path": {"type": "string", "description": "Path to the HDA instance node"},
         "summary": {"type": "string", "description": "Short summary"},
         "description": {"type": "string", "description": "Full description (wiki markup)"},
         "parameters_help": {"type": "object", "description": "{parm_name: help_text}"},
         "tips": {"type": "array", "items": {"type": "string"}, "description": "List of tips"},
         "author": {"type": "string", "description": "Author name"},
     }, "required": ["hda_path"]},
     False, True, True),

    ("houdini_hda_package", "hda_package", _identity,
     "High-level HDA orchestrator: create subnet, convert to HDA, promote parameters, "
     "set help in one call. On failure inspect the scene, file and installed definition.",
     {"type": "object", "properties": {
         "description": {"type": "string", "description": "What the HDA should do"},
         "name": {"type": "string", "description": "Operator name"},
         "category": {"type": "string", "enum": ["Sop", "Object", "Driver", "Lop", "Top"],
                      "description": "Node category"},
         "save_path": {"type": "string", "description": "File path to save .hda"},
         "inputs": {"type": "array", "items": {"type": "string"}, "description": "Input descriptions"},
         "promoted_parms": {"type": "array", "items": {"type": "object"},
                           "description": "List of {node, parm, label} dicts"},
         "nodes": {"type": "array", "items": {"type": "object", "properties": {
             "type": {"type": "string", "description": "Node type to create"},
             "name": {"type": "string", "description": "Node name"},
             "parms": {"type": "object", "description": "Parameter values to set"},
         }, "required": ["type"]}, "description": "Internal nodes to create before HDA conversion"},
         "connections": {"type": "array", "items": {"type": "array", "items": {"type": "string"}},
             "description": "Connection triples: [src_name, dst_name, dst_input_idx]. Use __input0 for subnet input"},
     }, "required": ["description", "name", "category", "save_path"]},
     False, True, False),

    ("houdini_hda_list", "hda_list", _passthrough,
     "List all Synapse-authored HDAs currently loaded in Houdini. "
     "Scans loaded HDA files for definitions with author=synapse metadata.",
     {"type": "object", "properties": {}, "required": []},
     True, False, False),

    # -- Undo / Redo --
    ("houdini_undo", "undo", _passthrough,
     "Unavailable. This tool always refuses. Use Houdini's own Undo after checking the next history step.",
     _EMPTY_SCHEMA, False, True, False),

    ("houdini_redo", "redo", _passthrough,
     "Unavailable. This tool always refuses. Use Houdini's own Redo after checking the next history step.",
     _EMPTY_SCHEMA, False, True, False),

    # -- Batch --
    ("synapse_batch", "batch_commands", _identity,
     "Execute multiple Synapse commands in a single round-trip.",
     {"type": "object", "properties": {
         "commands": {"type": "array", "items": {"type": "object"}, "description": "Commands to execute"},
         "batch_id": {"type": "string", "description": "Stable id for this batch. Choose a new one for a new batch; retain it after a timeout or lost reply and pass it again so a retry skips steps that already ran."},
         "atomic": {"type": "boolean", "description": "Wrap in undo group (default: true)"},
         "stop_on_error": {"type": "boolean", "description": "Stop on first error (default: false)"},
     }, "required": ["commands"]},
     False, True, False),

    # -- Metrics / Stats --
    ("synapse_metrics", "get_metrics", _passthrough,
     "Get Synapse metrics in Prometheus text format.",
     _EMPTY_SCHEMA, True, False, True),

    ("synapse_router_stats", "router_stats", _passthrough,
     "Get tier cascade routing statistics.",
     _EMPTY_SCHEMA, True, False, True),

    ("synapse_list_recipes", "list_recipes", _passthrough,
     "List all available recipes with names, descriptions, and trigger patterns.",
     _EMPTY_SCHEMA, True, False, True),

    # -- Durable artist render workspace --
    ("synapse_farm_inspect", "farm_inspect", _identity,
     "Read the saved HIP, selected/displayed Solaris output and frame range without cooking. "
     "Unsaved changes require the artist to save before preparation.",
     _EMPTY_SCHEMA, True, False, True),
    ("synapse_farm_capabilities", "farm_capabilities", _identity,
     "Read render profiles and measured availability. This does not install or configure a farm.",
     _EMPTY_SCHEMA, True, False, True),
    ("synapse_farm_prepare", "farm_prepare", _identity,
     "Prepare an immutable saved-scene package in a detached Houdini process. Does not render. "
     "Choose a new request_id for a new intent; retain the ID after a lost reply and query its status. "
     "Wait for prepared, then explicitly submit the returned digest.",
     {"type": "object", "properties": {
         "request_id": {"type": "string", "description": "Stable unique ID for this render intent"},
         "source_hip": {"type": "string", "description": "Absolute path to a saved HIP"},
         "source_node": {"type": "string", "description": "Absolute Solaris output node path"},
         "frames": {"oneOf": [{"type": "string"}, {"type": "array", "items": {"type": "integer"}}],
                    "description": "Exact frame list, for example 1001-1012x2,1040"},
         "output_root": {"type": "string", "description": "Absolute parent directory for a new job package"},
         "profile_id": {"type": "string", "default": "local"},
         "width": {"type": "integer", "description": "Pixels. A final needs width, height and samples: the scene's own, from synapse_farm_inspect, or the artist's. A preview without them is 256 by 256 with 8"},
         "height": {"type": "integer"},
         "samples": {"type": "integer"},
         "purpose": {"type": "string", "enum": ["final", "preview"], "default": "final",
                     "description": "A final is refused, by object name, if the scene holds stand-ins. A preview may hold them and is labelled PREVIEW"},
         "time_limit_minutes": {"type": "integer", "default": 480, "description": "The render stops here and keeps its finished frames"},
         "disk_limit_gb": {"type": "integer", "default": 50, "description": "The most this render's folder may hold"},
     }, "required": ["request_id", "source_hip", "source_node", "frames", "output_root"], "additionalProperties": False},
     False, False, True),
    ("synapse_farm_submit", "farm_submit", _identity,
     "Submit exactly one prepared revision for detached TOPs rendering. Requires the digest returned "
     "by preparation. A repeated ID cannot create another job. Query status after a lost reply; "
     "submission_uncertain requires reconciliation, never a blind retry with a new ID. One render runs at a time. "
     "An incomplete render kept its finished frames: pass attempt, one higher than its last, to render only the missing ones.",
     {"type": "object", "properties": {"request_id": {"type": "string"}, "digest": {"type": "string"},
                                       "attempt": {"type": "integer", "default": 1}},
      "required": ["request_id", "digest"], "additionalProperties": False},
     False, False, True),
    ("synapse_farm_jobs", "farm_jobs", _identity,
     "List durable local render history. Opening history never submits or resumes work.",
     {"type": "object", "properties": {"limit": {"type": "integer", "default": 20}}}, True, False, True),
    ("synapse_farm_job", "farm_job", _identity,
     "Refresh one render job from execution evidence. Complete requires every expected image to be "
     "decoded and verified. This observation never submits or retries work.",
     {"type": "object", "properties": {"request_id": {"type": "string"}}, "required": ["request_id"]},
     True, False, True),
    ("synapse_farm_cancel", "farm_cancel", _identity,
     "Request cancellation of one identified detached render job. cancel_requested is not confirmed "
     "stoppage; poll that same request until cancelled or another evidenced terminal state.",
     {"type": "object", "properties": {"request_id": {"type": "string"}}, "required": ["request_id"]},
     False, True, True),

    # -- Legacy in-session Render Farm (kept for compatibility) --
    ("synapse_render_sequence", "render_sequence", _identity,
     "Render frames with per-frame validation, automatic issue diagnosis, "
     "and self-improving fixes. Pass either start_frame + end_frame or an "
     "explicit frames list; a named list renders exactly those frames.",
     {"type": "object", "properties": {
         "rop": {"type": "string", "description": "ROP node path (auto-discovers if omitted)"},
         "start_frame": {"type": "integer", "description": "First frame to render (with end_frame)"},
         "end_frame": {"type": "integer", "description": "Last frame to render, inclusive (with start_frame)"},
         "step": {"type": "integer", "description": "Frame step (default: 1; ignored when frames is given)"},
         "frames": {"type": "array", "items": {"type": "integer"},
                    "description": "Explicit frame list. When present it is authoritative: exactly these frames render (deduped and sorted); start_frame/end_frame/step are ignored"},
         "auto_fix": {"type": "boolean", "description": "Auto-diagnose and fix issues (default: true)"},
         "max_retries": {"type": "integer", "description": "Max retries per frame (default: 3)"},
     }, "required": [],
      "anyOf": [
          {"required": ["frames"]},
          {"required": ["start_frame", "end_frame"]},
      ]},
     False, True, False),

    ("synapse_render_farm_status", "render_farm_status", _passthrough,
     "Check progress of a running render farm job: running state, scene tags, current frame.",
     _EMPTY_SCHEMA, True, False, True),
    ("synapse_render_farm_cancel", "render_farm_cancel", _passthrough,
     "Request cancellation of the running render-farm sequence and/or autonomous render loop. "
     "Signal semantics: the in-flight frame finishes before the loop stops -- poll "
     "synapse_render_farm_status to confirm. Does not undo scene changes or delete partial frames.",
     _EMPTY_SCHEMA, False, True, True),

    # -- H3b: background-render stop (rps/rkill, R73) --
    ("synapse_render_processes", "render_processes", _passthrough,
     "List background render processes (hscript rps), with Karma/husk rows resolved back to "
     "the usdrender_rop that spawned them. Rows with pid -1 are completed renders retained by "
     "Houdini's render manager and are not killable. mantra rows carry NO node identity and "
     "cannot be attributed to a ROP. Call this before synapse_render_stop.",
     _EMPTY_SCHEMA, True, False, True),
    ("synapse_render_stop", "render_stop", _identity,
     "Stop ONE in-flight BACKGROUND render (hscript rkill). Identify it by 'node' (a ROP path -- "
     "works for usdrender_rop/Karma only) or by explicit 'pid' from synapse_render_processes. "
     "Never kills by wildcard, and refuses rather than guessing when the target is ambiguous or "
     "unattributable. The kill is verified by re-reading rps because rkill reports nothing. "
     "IMPORTANT -- partial output: stopping a KARMA render is safe (husk writes the declared "
     "output only on completion, so it simply never appears). Stopping a MANTRA render leaves a "
     "structurally valid but PIXEL-EMPTY .exr at the real output path plus an orphaned "
     ".mantra_checkpoint; a file-exists check will pass it. The returned partial_output block "
     "states the residue and how to detect it. Does NOT stop foreground/in-process renders -- "
     "those never appear in rps.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "ROP path whose render should be stopped (usdrender_rop/Karma only -- mantra cannot be mapped)"},
         "pid": {"type": "integer", "description": "Explicit process id from synapse_render_processes; use when 'node' cannot resolve"},
     }, "required": []},
     False, True, True),
    ("synapse_emergency_halt", "emergency_halt", _identity,
     "Emergency halt: cancel PDG graph contexts under /obj and capture a session report. This is "
     "a DISTINCT control from the panel's Stop (which aborts the agent loop cooperatively). "
     "Scope is stated honestly -- it does NOT stop background renders and does not reach TOP "
     "networks outside /obj; the result lists any renders still running so they can be stopped "
     "explicitly with synapse_render_stop.",
     {"type": "object", "properties": {
         "reason": {"type": "string", "description": "Why the halt was triggered (recorded in the session report and audit log)"},
     }, "required": []},
     False, True, True),

    # -- Autonomous Render --
    ("synapse_autonomous_render", "autonomous_render", _identity,
     "Start an autonomous render loop: plan the render from intent, validate the scene, "
     "execute via TOPS, evaluate quality, and re-render if needed. Non-blocking by "
     "default: returns a task_id immediately while the loop runs on a worker thread, so "
     "the call cannot outlive its client budget. Poll this tool with {task_id} for the "
     "terminal receipt (success, stop_reason, and the full plan/evaluation under "
     "'result'). A second start for the same intent and plan is JOINED to the in-flight "
     "task (reused=true, same task_id) instead of starting a duplicate run.",
     {"type": "object", "properties": {
         "intent": {"type": "string", "description": "What to render (required unless task_id is given); e.g. 'render frames 1-48', 'render turntable with ARRI Alexa 35 at 50mm'"},
         "task_id": {"type": "string", "description": "Poll an autonomous render started by an earlier call; returns the terminal report once finished"},
         "max_iterations": {"type": "integer", "default": 3, "description": "Max re-render attempts if quality check fails (server-clamped to 10)"},
         "max_wall_clock_seconds": {"type": "number", "default": 600, "description": "Per-run wall-clock bound in seconds; past it the loop stops at the next STEP boundary and reports stop_reason='wall_clock_exceeded'"},
         "quality_threshold": {"type": "number", "default": 0.85, "description": "Minimum quality score (0.0-1.0) for frames to pass"},
     }, "required": []},
     False, True, False),

    # -- Safe / Progressive Render --
    ("synapse_safe_render", "safe_render", _identity,
     "Render with pre-flight validation. Checks camera, materials, and output path "
     "before rendering. Auto-forces background mode for high-resolution renders to prevent Houdini lockup.",
     {"type": "object", "properties": {
         "rop_path": {"type": "string", "description": "Path to the usdrender ROP node (auto-discovered if omitted)"},
         "soho_foreground": {"type": "integer", "enum": [0, 1], "description": "Force foreground (1) or background (0) rendering. If omitted, auto-decides based on resolution."},
     }, "required": []},
     False, True, False),

    ("synapse_render_progressively", "render_progressively", _identity,
     "Progressive multi-pass render, validating each pass before proceeding. "
     "Default ladder: test (256x256, 4 samples) -> preview (720p, 16 samples) -> "
     "production (user settings). Pass 'preset' or 'stages' to use the named "
     "Karma progressive presets instead (layout 320x240/4 -> lighting 960x540/16-32 "
     "-> quality 1080p/64 -> final 128-512); quality+ presets render in background "
     "so the render doesn't fight the panel. XPU has a ~10-15s post-render flush "
     "(not a hang).",
     {"type": "object", "properties": {
         "rop_path": {"type": "string", "description": "Path to the usdrender ROP node (auto-discovered if omitted)"},
         "resolution": {"type": "array", "items": {"type": "integer"}, "description": "Production resolution [width, height]. Default: [1920, 1080]"},
         "samples": {"type": "integer", "description": "Production pixel samples. Default: 64"},
         "preset": {"type": "string", "enum": ["layout", "lighting", "quality", "final"], "description": "W1-KPRE: run a single named Karma progressive preset. Opt-in -- replaces the default ladder."},
         "stages": {"type": "array", "items": {"type": "string", "enum": ["layout", "lighting", "quality", "final"]}, "description": "W1-KPRE: explicit list of named presets, run in canonical low->high order. Overrides 'preset'. Omit both for the default test/preview/production ladder."},
     }, "required": []},
     False, True, False),

    # -- Live Metrics (Sprint E) --
    ("synapse_live_metrics", "get_live_metrics", _identity,
     "Get live metrics snapshot: scene health, routing, resilience, sessions. "
     "Pass history_count > 0 for historical snapshots.",
     {"type": "object", "properties": {
         "history_count": {"type": "integer", "description": "Historical snapshots to return (0 = latest)"},
     }, "required": []},
     True, False, True),

    # -- Graph synthesis --
    ("synapse_propose_graph", "propose_graph", _identity,
     "Validate a declarative graph proposal against the LIVE Houdini runtime and "
     "park it (if VALID) for later instantiation by synapse_instantiate_graph. "
     "Mutates nothing -- grounds every node type/parameter against the live H21 "
     "runtime (no phantom APIs), then returns status + errors + advisories. Runs "
     "IN the Houdini process (its validator is a live hou oracle), so propose and "
     "instantiate share that process's ONE proposal store.",
     {"type": "object", "properties": {
         "proposal": {"type": "object", "description": "The declarative GraphProposal to validate (proposal_id, network_type, parent_path, nodes, edges)"},
     }, "required": ["proposal"]},
     True, False, True),

    ("synapse_instantiate_graph", "instantiate_graph", _identity,
     "Instantiate a VALIDATED graph proposal (parked by synapse_propose_graph) "
     "into the live scene. Re-validates against the current scene (TOCTOU guard), "
     "then builds NEW nodes in one undo group. Partial changes may remain on failure. "
     "Returns the observed build result (created paths, parms, wiring).",
     {"type": "object", "properties": {
         "proposal_id": {"type": "string", "description": "The proposal id returned by synapse_propose_graph"},
     }, "required": ["proposal_id"]},
     False, True, False),

    # -- Copernicus (COPs) -- Foundation --
    ("cops_create_network", "cops_create_network", _identity,
     "Create a legacy COP2 network ('cop2net', the old compositing context). "
     "This is not Copernicus: use cops_create_copnet for a Copernicus network.",
     {"type": "object", "properties": {
         "parent": {"type": "string", "description": "Parent node path (default: /obj)"},
         "name": {"type": "string", "description": "Network name (default: cop2net)"},
         "initial_nodes": {"type": "array", "items": {"type": "string"},
                           "description": "COP node types to create inside"},
     }, "required": []},
     False, True, False),

    ("cops_create_copnet", "cops_create_copnet", _identity,
     "Create a modern Copernicus 'copnet' network (H21 Copernicus, distinct from legacy cop2net).",
     {"type": "object", "properties": {
         "parent": {"type": "string", "description": "Parent node path (default: /obj)"},
         "name": {"type": "string", "description": "Network name (default: copnet)"},
         "starter": {"type": "string", "description": "Optional COP node type to create inside the new copnet"},
     }, "required": []},
     False, True, False),

    ("cops_create_node", "cops_create_node", _identity,
     "Create a COP node inside a COP network.",
     {"type": "object", "properties": {
         "parent": {"type": "string", "description": "COP network path"},
         "type": {"type": "string", "description": "COP node type"},
         "name": {"type": "string", "description": "Optional node name"},
     }, "required": ["parent", "type"]},
     False, True, False),

    ("cops_connect", "cops_connect", _identity,
     "Connect two COP nodes together.",
     {"type": "object", "properties": {
         "source": {"type": "string", "description": "Source COP node path"},
         "target": {"type": "string", "description": "Target COP node path"},
         "source_output": {"type": "integer", "description": "Source output index (default: 0)"},
         "target_input": {"type": "integer", "description": "Target input index (default: 0)"},
     }, "required": ["source", "target"]},
     False, True, False),

    ("cops_set_opencl", "cops_set_opencl", _identity,
     "Set OpenCL kernel code on a COP node for GPU-accelerated processing.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "COP node path"},
         "kernel_code": {"type": "string", "description": "OpenCL kernel source"},
         "kernel_name": {"type": "string", "description": "Kernel entry point function name"},
     }, "required": ["node", "kernel_code"]},
     False, True, False),

    ("cops_read_layer_info", "cops_read_layer_info",
     _filter_keys(("node",)),
     "Read layer info from a COP node: resolution, data type, channels, cook status.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "COP node path"},
     }, "required": ["node"]},
     True, False, True),

    # -- Copernicus (COPs) -- Pipeline Integration --
    ("cops_to_materialx", "cops_to_materialx", _identity,
     "Connect COP output to MaterialX shader via op: path for live procedural textures.",
     {"type": "object", "properties": {
         "cop_path": {"type": "string", "description": "COP node path (texture source)"},
         "material_node": {"type": "string", "description": "MaterialX shader node path"},
         "input_name": {"type": "string", "description": "Shader texture input (default: base_color_texture)"},
         "plane": {"type": "string", "description": "COP plane (default: C)"},
     }, "required": ["cop_path", "material_node"]},
     False, True, False),

    ("cops_composite_aovs", "cops_composite_aovs", _identity,
     "Build a COP network to composite Karma AOV layers from EXR renders.",
     {"type": "object", "properties": {
         "parent": {"type": "string", "description": "Parent node path (default: /obj)"},
         "exr_path": {"type": "string", "description": "Path to multi-layer EXR file"},
         "aov_list": {"type": "array", "items": {"type": "string"},
                      "description": "AOV layer names"},
         "name": {"type": "string", "description": "Network name (default: aov_comp)"},
     }, "required": ["exr_path"]},
     False, True, False),

    ("cops_analyze_render", "cops_analyze_render", _identity,
     "Report a COP node's resolution, planes and cook errors. It does not read pixels: "
     "the checks asked for come back as checks_requested, checks_performed lists what ran, "
     "and overall_quality is not_analyzed unless a cook error or API drift is found.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "COP node with image"},
         "checks": {"type": "array", "items": {"type": "string"},
                    "description": "Checks to run (default: all)"},
     }, "required": ["node"]},
     True, False, True),

    ("cops_slap_comp", "cops_slap_comp", _identity,
     "Configure live viewport compositing overlay using COP output.",
     {"type": "object", "properties": {
         "cop_path": {"type": "string", "description": "COP node for overlay"},
         "blend_mode": {"type": "string", "description": "over, add, multiply (default: over)"},
         "opacity": {"type": "number", "description": "Overlay opacity 0-1 (default: 1.0)"},
     }, "required": ["cop_path"]},
     False, True, False),

    # -- Copernicus (COPs) -- Procedural & Motion Design --
    ("cops_create_solver", "cops_create_solver", _identity,
     "Create Block Begin/End solver pair for iterative COP processing.",
     {"type": "object", "properties": {
         "parent": {"type": "string", "description": "COP network path"},
         "name": {"type": "string", "description": "Solver name (default: solver)"},
         "iterations": {"type": "integer", "description": "Iterations (default: 10)"},
         "method": {"type": "string", "description": "singlepass or simulate (default: singlepass)"},
     }, "required": ["parent"]},
     False, True, False),

    ("cops_procedural_texture", "cops_procedural_texture", _identity,
     "Configure a modern Houdini 22 Copernicus mono texture: private resolution Layer -> Fractal Noise. "
     "Use CopNet (new), not COP2. Worley means F1; simplex uses a planar slice of 3D Fractal Noise. "
     "Returns verified configuration and output path; does not cook or export an image.",
     {"type": "object", "properties": {
         "parent": {"type": "string", "description": "Existing editable modern Copernicus network path (child category Cop)"},
         "noise_type": {"type": "string", "enum": ["perlin", "worley", "simplex", "alligator"], "description": "Noise basis (default: perlin); worley = F1, simplex = 3D XY slice"},
         "frequency": {"type": "number", "exclusiveMinimum": 0, "description": "Inverse element size in canonical image/world units; higher is finer (default: 1.0). No tiling."},
         "octaves": {"type": "integer", "minimum": 1, "maximum": 16, "description": "Maximum fractal octaves (default: 4)"},
         "resolution": {"type": "array", "minItems": 2, "maxItems": 2, "items": {"type": "integer", "minimum": 1, "maximum": 8192}, "description": "[width, height], square pixels at full pixel scale (default: [1024, 1024]); leaves parent resolution unchanged"},
         "name": {"type": "string", "pattern": "^[A-Za-z0-9_]{1,128}$", "description": "Noise node name; creates a companion <name>_resolution Layer. Houdini resolves name collisions."},
     }, "required": ["parent"]},
     False, True, False),

    ("cops_growth_propagation", "cops_growth_propagation", _identity,
     "DLA-style growth solver: iterative dilate/blur/threshold from seed mask.",
     {"type": "object", "properties": {
         "parent": {"type": "string", "description": "COP network path"},
         "seed_mask": {"type": "string", "description": "Seed mask COP node path"},
         "iterations": {"type": "integer", "description": "Growth iterations (default: 20)"},
         "growth_rate": {"type": "number", "description": "Growth rate 0-1 (default: 0.5)"},
         "blur_amount": {"type": "number", "description": "Blur between iterations (default: 1.0)"},
         "threshold": {"type": "number", "description": "Threshold cutoff (default: 0.5)"},
         "name": {"type": "string", "description": "Solver name"},
     }, "required": ["parent"]},
     False, True, False),

    ("cops_reaction_diffusion", "cops_reaction_diffusion", _identity,
     "Gray-Scott reaction-diffusion solver SCAFFOLD (placeholder #define-only kernel; node not cooked).",
     {"type": "object", "properties": {
         "parent": {"type": "string", "description": "COP network path"},
         "feed_rate": {"type": "number", "description": "Feed rate F (default: 0.055)"},
         "kill_rate": {"type": "number", "description": "Kill rate k (default: 0.062)"},
         "diffusion_a": {"type": "number", "description": "Diffusion A (default: 1.0)"},
         "diffusion_b": {"type": "number", "description": "Diffusion B (default: 0.5)"},
         "iterations": {"type": "integer", "description": "Iterations (default: 100)"},
         "resolution": {"type": "array", "items": {"type": "integer"}, "description": "[w, h]"},
         "name": {"type": "string", "description": "Solver name"},
     }, "required": ["parent"]},
     False, True, False),

    ("cops_pixel_sort", "cops_pixel_sort", _identity,
     "Pixel-sort scaffold by luminance/hue (placeholder kernel; node not cooked).",
     {"type": "object", "properties": {
         "parent": {"type": "string", "description": "COP network path"},
         "input_node": {"type": "string", "description": "Input COP node"},
         "sort_by": {"type": "string", "description": "luminance, hue, saturation, value"},
         "direction": {"type": "string", "description": "horizontal, vertical, diagonal"},
         "threshold_low": {"type": "number", "description": "Low threshold 0-1 (default: 0.2)"},
         "threshold_high": {"type": "number", "description": "High threshold 0-1 (default: 0.8)"},
         "name": {"type": "string", "description": "Node name"},
     }, "required": ["parent"]},
     False, True, False),

    ("cops_stylize", "cops_stylize", _identity,
     "NPR stylization: toon, risograph, posterize, edge detect.",
     {"type": "object", "properties": {
         "parent": {"type": "string", "description": "COP network path"},
         "input_node": {"type": "string", "description": "Input COP node"},
         "style_type": {"type": "string", "description": "toon, risograph, posterize, edge_detect"},
         "levels": {"type": "integer", "description": "Quantization levels (default: 6)"},
         "edge_width": {"type": "number", "description": "Edge width (default: 1.0)"},
         "name": {"type": "string", "description": "Node name"},
     }, "required": ["parent"]},
     False, True, False),

    # -- Copernicus (COPs) -- Advanced --
    ("cops_wetmap", "cops_wetmap", _identity,
     "Wetmap effect: temporal decay from SOP velocity/collision in UV space.",
     {"type": "object", "properties": {
         "parent": {"type": "string", "description": "COP network path"},
         "sop_path": {"type": "string", "description": "SOP velocity/collision source"},
         "decay": {"type": "number", "description": "Decay rate 0-1 (default: 0.95)"},
         "blur": {"type": "number", "description": "Spread blur (default: 2.0)"},
         "resolution": {"type": "array", "items": {"type": "integer"}, "description": "UV res"},
         "name": {"type": "string", "description": "Node name"},
     }, "required": ["parent"]},
     False, True, False),

    ("cops_bake_textures", "cops_bake_textures", _identity,
     "UV texture baking SCAFFOLD: creates placeholder map nodes; does NOT bake or write files.",
     {"type": "object", "properties": {
         "parent": {"type": "string", "description": "COP network path"},
         "high_res": {"type": "string", "description": "High-res SOP path"},
         "low_res": {"type": "string", "description": "Low-res SOP path"},
         "map_types": {"type": "array", "items": {"type": "string"}, "description": "Maps to bake"},
         "resolution": {"type": "array", "items": {"type": "integer"}, "description": "Output res"},
         "name": {"type": "string", "description": "Setup name"},
     }, "required": ["parent"]},
     False, True, False),

    ("cops_temporal_analysis", "cops_temporal_analysis", _identity,
     "Cook a COP node across a frame range and report cook errors. It does not read "
     "pixels: the metrics asked for come back as metrics_requested, metrics_performed "
     "lists what ran, and overall is not_analyzed when nothing was found.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "COP node path"},
         "frame_range": {"type": "array", "items": {"type": "integer"}, "description": "[start, end]"},
         "metrics": {"type": "array", "items": {"type": "string"}, "description": "Metrics to compute"},
     }, "required": ["node"]},
     False, False, True),

    ("cops_stamp_scatter", "cops_stamp_scatter", _identity,
     "Stamp image scattering with randomized transform per instance.",
     {"type": "object", "properties": {
         "parent": {"type": "string", "description": "COP network path"},
         "stamp_source": {"type": "string", "description": "Stamp COP node"},
         "count": {"type": "integer", "description": "Instance count (default: 50)"},
         "scale_range": {"type": "array", "items": {"type": "number"}, "description": "[min, max] scale"},
         "rotation_range": {"type": "array", "items": {"type": "number"}, "description": "[min, max] degrees"},
         "seed": {"type": "integer", "description": "Random seed (default: 42)"},
         "name": {"type": "string", "description": "Node name"},
     }, "required": ["parent"]},
     False, True, False),

    ("cops_batch_cook", "cops_batch_cook", _identity,
     "Batch-cook multiple COP nodes sequentially.",
     {"type": "object", "properties": {
         "nodes": {"type": "array", "items": {"type": "string"}, "description": "COP node paths"},
         "parallel": {"type": "boolean", "description": "Use TOPS (default: false)"},
         "frame_range": {"type": "array", "items": {"type": "integer"}, "description": "[start, end]"},
         "name": {"type": "string", "description": "Batch name"},
     }, "required": ["nodes"]},
     False, True, False),
]


# =========================================================================
# GATED tool definitions -- defined, deliberately NOT dispatchable
# =========================================================================
#
# Same 8-tuple shape as TOOL_DEFS. Entries here are excluded from
# TOOL_DISPATCH, TOOL_JSON, TOOLS_LIST_CACHE and TOOL_NAMES, so no transport
# can advertise or invoke them. A later mile promotes an entry by MOVING the
# tuple into TOOL_DEFS -- not by copying it, and not by relaxing the gate.
#
# Held back in 5.111: TOP pause, resume, frame sequence and multi-shot. What Houdini showed is in
# core/withheld_tools.py, which also holds the line an artist or a client gets when one is
# asked for anyway.

PENDING_TOOL_DEFS: list[tuple] = [
    ("tops_pause_cook", "tops_pause_cook", _identity,
     "Pause an active cook on a TOP network (in-flight items finish; no new "
     "items start). Use tops_resume_cook to continue.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "TOP network path (TopNet, not a single TOP node)"},
     }, "required": ["node"]},
     False, False, True),

    ("tops_resume_cook", "tops_resume_cook", _identity,
     "Resume a paused cook on a TOP network.",
     {"type": "object", "properties": {
         "node": {"type": "string", "description": "TOP network path (TopNet, not a single TOP node)"},
     }, "required": ["node"]},
     False, False, True),

    ("tops_render_sequence", "tops_render_sequence", _identity,
     "Render a frame sequence via TOPS/PDG. Single-call interface for 'render frames 1-48'. "
     "Validates stage, creates/reuses TOPS network, sets frame range, generates work items, "
     "starts cook. Idempotent -- reuses existing network if one matches.",
     {"type": "object", "properties": {
         "start_frame": {"type": "integer", "description": "First frame to render"},
         "end_frame": {"type": "integer", "description": "Last frame to render (inclusive)"},
         "step": {"type": "integer", "description": "Frame step (default: 1)"},
         "camera": {"type": "string", "description": "Camera USD prim path"},
         "output_dir": {"type": "string", "description": "Output directory for rendered frames"},
         "output_prefix": {"type": "string", "description": "Filename prefix (default: render)"},
         "rop_node": {"type": "string", "description": "ROP node path (auto-discovers if omitted)"},
         "topnet_path": {"type": "string", "description": "Existing TOP network to reuse"},
         "pixel_samples": {"type": "integer", "description": "Override pixel samples"},
         "resolution": {"type": "array", "items": {"type": "integer"},
                        "description": "Override resolution [width, height]"},
         "blocking": {"type": "boolean", "description": "Wait for cook to complete (default: false)"},
     }, "required": ["start_frame", "end_frame"]},
     False, True, False),

    ("tops_multi_shot", "tops_multi_shot", _identity,
     "Create a TOPS network for multi-shot rendering. Accepts a list of shot definitions "
     "(name, frame range, camera, overrides), creates per-shot work items in a genericgenerator, "
     "feeds into ropfetch for rendering, partitions results by shot name. "
     "Returns a job_id for monitoring.",
     {"type": "object", "properties": {
         "shots": {"type": "array", "items": {"type": "object", "properties": {
             "name": {"type": "string", "description": "Shot name (e.g. sq010_sh010)"},
             "frame_start": {"type": "integer", "description": "First frame (default: 1001)"},
             "frame_end": {"type": "integer", "description": "Last frame (default: 1048)"},
             "camera": {"type": "string", "description": "Camera USD prim path"},
             "overrides": {"type": "object", "description": "Shot-specific parameter overrides"},
         }, "required": ["name"]}, "description": "List of shot definitions"},
         "topnet_path": {"type": "string", "description": "Existing TOP network to reuse"},
         "renderer": {"type": "string", "description": "Renderer (default: karma_xpu)"},
         "output_dir": {"type": "string", "description": "Base output directory (default: $HIP/render)"},
         "camera_pattern": {"type": "string", "description": "Camera path template (default: /cameras/{shot}_cam)"},
         "rop_node": {"type": "string", "description": "ROP node path (auto-discovers if omitted)"},
         "blocking": {"type": "boolean", "description": "Wait for cook to complete (default: false)"},
         "encode_movie": {"type": "boolean", "description": "Add ffmpeg encode per shot (default: false)"},
     }, "required": ["shots"]},
     False, True, False),
]

# tool_name -> why it is held back, in the words the caller reads.
PENDING_TOOL_REASONS: dict[str, str] = {d[0]: WITHHELD[d[1]] for d in PENDING_TOOL_DEFS}

PENDING_TOOL_NAMES: list[str] = sorted(d[0] for d in PENDING_TOOL_DEFS)


# =========================================================================
# Indexed lookup tables (built once at import time)
# =========================================================================

# tool_name -> (command_type, payload_builder)
TOOL_DISPATCH: dict[str, tuple[str, Any]] = {}

# tool_name -> full MCP tool definition dict
TOOL_JSON: dict[str, dict] = {}

for _def in TOOL_DEFS:
    _name, _cmd, _builder, _desc, _schema, _ro, _destr, _idemp = _def
    TOOL_DISPATCH[_name] = (_cmd, _builder)
    TOOL_JSON[_name] = {
        "name": _name,
        "description": _desc,
        "inputSchema": _schema,
        "annotations": {
            "title": _name.replace("_", " ").replace("houdini ", "").replace("synapse ", "").title(),
            "readOnlyHint": _ro,
            "destructiveHint": _destr,
            "idempotentHint": _idemp,
            "openWorldHint": False,
        },
    }

# Pre-sorted tool list (built once at import, never changes)
TOOLS_LIST_CACHE: list[dict] = sorted(TOOL_JSON.values(), key=lambda t: t["name"])

# Sorted tool names for quick lookup
TOOL_NAMES: list[str] = sorted(TOOL_DISPATCH.keys())


# =========================================================================
# Public payload builder aliases (for import by other modules)
# =========================================================================

passthrough = _passthrough
identity = _identity
execute_python_payload = _execute_python_payload
stage_info_payload = _stage_info_payload
decide_payload = _decide_payload
add_memory_payload = _add_memory_payload
filter_keys = _filter_keys
network_explain_payload = _network_explain_payload
next_call_id = _next_call_id
dumps_str = _dumps_str
