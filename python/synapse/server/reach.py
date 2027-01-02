"""Can this command do its work on the node it names? Asked before it starts.

A command that builds, wires or sets looked up its node its own way, and most
met a locked asset only halfway through, with a bare "Hit a snag" or "changes
may remain". :func:`check` asks first, so the answer names the node, says what
is in the way and what to do next, and the scene is as it was.

Every command has one row in ``REACH``, or a line in ``NO_NODE`` that says why
there is nothing to ask. tests/test_refusals.py fails for a command with neither.

Commands that only read are asked after they failed (:func:`explain`): the
extra trip to Houdini's main thread is paid only for a better answer.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from ..core.aliases import resolve_param
from ..core.errors import SynapseError, SynapseUserError
from ..core.protocol import normalize_command_type
from . import deep_hands, locked_hda

_log = logging.getLogger(__name__)

#: Seconds to wait for a busy main thread. After that the command itself finds out.
_WAIT = 5.0


class Reach(NamedTuple):
    """Payload fields that name nodes (one path or a list), by what is done with the node."""
    reads: Tuple[str, ...] = ()     # it has to exist
    on: Tuple[str, ...] = ()        # it is changed itself
    beside: Tuple[str, ...] = ()    # nodes or wires are made next to it
    inside: Tuple[str, ...] = ()    # nodes are made in it
    sets: str = ""                  # the field with the settings it writes on ``on``; "=name" is always that one
    changes: Tuple[str, ...] = ()   # without one of these fields the command only reads
    own: bool = False               # it can go round a lock or do a part, and refuses by itself


_COP_BUILD = Reach(inside=("parent",))

REACH: Dict[str, Reach] = {
    # nodes
    "create_node": Reach(inside=("parent",), own=True),
    "delete_node": Reach(beside=("node",)),
    "connect_nodes": Reach(reads=("source",), beside=("target",), own=True),
    "set_parm": Reach(on=("node",), sets="parm", own=True),
    "set_keyframe": Reach(on=("node",), sets="parm"),
    "execute_vex": Reach(beside=("input_node",)),
    "layout_network": Reach(inside=("parent",), reads=("nodes",)),
    "add_explode_control": Reach(beside=("node",)),
    "sim_cache": Reach(reads=("node",)),
    # USD: each adds a node after the one it's given
    "set_usd_attribute": Reach(beside=("node",)),
    "set_usd_primvar": Reach(beside=("node",)),
    "create_usd_prim": Reach(beside=("node",)),
    "modify_usd_prim": Reach(beside=("node",)),
    "set_payload_loadstate": Reach(beside=("node",)),
    "create_point_instancer": Reach(beside=("node",)),
    "manage_variant_set": Reach(beside=("node",)),
    "manage_collection": Reach(beside=("node",)),
    "configure_light_linking": Reach(beside=("node",)),
    "configure_render_passes": Reach(beside=("node",)),
    "create_material": Reach(beside=("node",), own=True),
    "create_textured_material": Reach(beside=("node",)),
    "assign_material": Reach(beside=("node",), own=True),
    "matlib_bind": Reach(beside=("input_node",), inside=("stage",)),
    "spatial_trail": Reach(beside=("node",)),
    "reference_usd": Reach(inside=("parent",)),
    # Solaris setups
    "light_by_role": Reach(inside=("parent",), reads=("node",)),
    "place_camera": Reach(inside=("parent",)),      # it finds after and camera by name too, and refuses those itself
    "place_light": Reach(inside=("parent",)),
    "shot_render_ready": Reach(inside=("parent",), reads=("rop_path",)),
    "solaris_assemble_chain": Reach(inside=("parent",), reads=("after",)),   # it lists the nodes it skipped
    "solaris_build_graph": Reach(inside=("parent",), own=True),
    "solaris_component_builder": Reach(inside=("parent",)),
    "solaris_scene_template": Reach(inside=("parent",)),
    "solaris_import_megascans": Reach(inside=("parent",)),
    "solaris_create_variants": Reach(inside=("component_path",)),
    "solaris_set_purpose": Reach(inside=("component_path",)),
    "solaris_shotsetup_karma_xpu": Reach(inside=("stage",)),
    # renders
    "render": Reach(reads=("node",)),
    "render_settings": Reach(on=("node",), sets="settings", changes=("settings", "advanced_karma")),
    "render_sequence": Reach(reads=("rop",)),
    "safe_render": Reach(reads=("rop_path",)),
    "render_progressively": Reach(reads=("rop_path",)),
    # digital assets: the definition is changed, which a lock on the node doesn't hold back
    "hda_create": Reach(on=("subnet_path",)),
    "hda_promote_parm": Reach(reads=("hda_path",)),
    "hda_set_help": Reach(reads=("hda_path",)),
    # Copernicus
    "cops_create_network": _COP_BUILD,
    "cops_create_copnet": _COP_BUILD,
    "cops_create_node": _COP_BUILD,
    "cops_composite_aovs": _COP_BUILD,
    "cops_create_solver": _COP_BUILD,
    "cops_procedural_texture": _COP_BUILD,
    "cops_growth_propagation": _COP_BUILD,
    "cops_reaction_diffusion": _COP_BUILD,
    "cops_pixel_sort": _COP_BUILD,
    "cops_stylize": _COP_BUILD,
    "cops_wetmap": _COP_BUILD,
    "cops_bake_textures": _COP_BUILD,
    "cops_stamp_scatter": _COP_BUILD,
    "cops_connect": Reach(reads=("source",), beside=("target",)),
    "cops_set_opencl": Reach(on=("node",), sets="=kernelcode"),
    "cops_to_materialx": Reach(reads=("cop_path",), on=("material_node",), sets="input_name"),
    "cops_slap_comp": Reach(beside=("cop_path",)),
    "cops_temporal_analysis": Reach(reads=("node",)),
    "cops_batch_cook": Reach(reads=("nodes",), own=True),
    # reads only
    "network_explain": Reach(reads=("node",)),
    "dive": Reach(reads=("node",)),
    "get_parm": Reach(reads=("node",)),
    "inspect_node": Reach(reads=("node",)),
    "get_stage_info": Reach(reads=("node",)),
    "get_usd_attribute": Reach(reads=("node",)),
    "query_prims": Reach(reads=("node",)),
    "solaris_validate_ordering": Reach(reads=("node",)),
    "get_spatial_path": Reach(reads=("node",)),
    "read_material": Reach(reads=("node",)),
    "cops_read_layer_info": Reach(reads=("node",)),
    "cops_analyze_render": Reach(reads=("node",)),
}


NO_NODE: Dict[str, str] = {}
_NOTHING_NAMED = "names no node of the scene"
for _names, _why in (
    ("ping get_health doctor get_help get_metrics router_stats get_live_metrics list_recipes knowledge_lookup",
     "about SYNAPSE itself"),
    ("context search add_memory decide recall project_setup memory_write memory_query memory_status sleep_pass",
     "about SYNAPSE's memory"),
    ("get_scene_info get_selection inspect_selection inspect_scene capture_viewport assess_render_ready write_report "
     "validate_frame hda_list propose_graph", _NOTHING_NAMED),
    ("execute_python", "runs the caller's own code; Houdini's error comes back with it"),
    ("batch_commands", "each command in it is asked by itself"),
    ("undo redo", "steps through Houdini's history"),
    ("assess_cache insert_cache", "switched off unless SYNAPSE_CACHE_ADVISOR_ENABLED is set; works from a stored decision"),
    ("render_farm_status render_farm_cancel render_processes render_stop emergency_halt autonomous_render",
     "about running renders, also of a node that is gone"),
    ("hda_package instantiate_graph", "builds in a place of its own"),
):
    NO_NODE.update(dict.fromkeys(_names.split(), _why))

#: TOPs commands look their nodes up in server/handlers_tops, which this check leaves alone.
TOPS = ("tops_", "farm_", "wedge")


def _paths(payload: Dict[str, Any], field: str) -> List[str]:
    """The absolute node paths a field holds. Anything else is the command's to judge."""
    value = resolve_param(payload, field, required=False)
    if value is None and field == "parent":     # the Solaris tools read this one too
        value = payload.get("parent_path")
    values = value if isinstance(value, (list, tuple)) else [value]
    return [v for v in values if isinstance(v, str) and v.startswith("/") and len(v) > 1]


def _settings(row: Reach, payload: Dict[str, Any]) -> List[str]:
    if row.sets.startswith("="):
        return [row.sets[1:]]
    value = resolve_param(payload, row.sets, required=False) if row.sets else None
    if isinstance(value, dict):
        return [str(name) for name in value]
    return [value] if isinstance(value, str) else []


def _locked_setting(node: Any, name: str) -> Optional[SynapseUserError]:
    parm = node.parm(name)
    if parm is None or parm.isLocked() is not True:
        return None
    return SynapseUserError(
        "%s on %s is locked. Nothing was written." % (name, node.path()),
        suggestion="Another setting on the node may decide it: change that one, or ask the artist to unlock it.",
        nothing_written=True)


def _shut_in(node: Any) -> Any:
    """The locked asset that holds this node's network, or None."""
    network = node.parent()
    return None if network is None else locked_hda.locked_owner(network)


def in_the_way(command: str, payload: Any, hou: Any) -> Optional[SynapseError]:
    """What keeps ``command`` from its node, as the error to raise, or None. Changes nothing."""
    row = REACH.get(normalize_command_type(command))
    if row is None or not isinstance(payload, dict):
        return None
    found = {}
    for field in row.inside + row.beside + row.on + row.reads:
        for path in _paths(payload, field):
            node, why = deep_hands.lookup(hou, path)
            if node is None:
                return deep_hands.missing(path, why)
            found.setdefault(field, []).append(node)
    if row.changes and not any(resolve_param(payload, field, required=False) for field in row.changes):
        return None
    for field in row.inside:
        for node in found.get(field, ()):
            owner = locked_hda.locked_owner(node)
            if owner is not None:
                return locked_hda.refusal(owner)
    for field in row.beside:
        for node in found.get(field, ()):
            owner = _shut_in(node)
            if owner is not None:
                return locked_hda.refusal(owner)
    for field in row.on:
        for node in found.get(field, ()):
            text = deep_hands.refusal(node, [p for p in map(node.parm, _settings(row, payload)) if p is not None],
                                      "refuse", hou)
            if text:
                return SynapseUserError(text, nothing_written=True)
            for name in _settings(row, payload):
                error = _locked_setting(node, name)
                if error is not None:
                    return error
    return None


def _ask(command: str, payload: Any) -> Optional[SynapseError]:
    try:
        import hou
    except ImportError:
        return None
    from .main_thread import run_on_main
    try:
        return run_on_main(lambda: in_the_way(command, payload, hou), timeout=_WAIT, record_stall=False,
                           record_wait=False, label="reach:" + command)
    except Exception as exc:  # noqa: BLE001 -- not knowing is no reason to refuse
        _log.debug("reach: %s not asked first: %s", command, exc)
        return None


def check(command: str, payload: Any) -> None:
    """Before a command that changes the scene: raise what is in its way."""
    row = REACH.get(normalize_command_type(command))
    if row is None or row.own:
        return
    error = _ask(command, payload)
    if error is not None:
        raise error


def explain(command: str, payload: Any, error: BaseException) -> Optional[SynapseError]:
    """After a reading command failed: the better answer when its node is what's missing."""
    return _ask(command, payload) if isinstance(error, Exception) else None
