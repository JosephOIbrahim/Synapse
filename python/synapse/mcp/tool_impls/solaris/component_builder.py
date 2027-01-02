"""
synapse_solaris_component_builder — RELAY-SOLARIS Phase 3

Creates a complete Component Builder for a USD asset.
Dual-path: uses native componentbuilder if available, otherwise
wires componentgeometry + componentmaterial + componentoutput in a subnet.

Source pattern: SOLARIS_P2_COMPONENT_BUILDER
Group edits for manual Undo. On failure remove only newly created handles
that remain local to the operation. Other changes can require inspection.
Idempotent: an existing component is verified against its expected child
chain before answering already_exists; a half-built one reports "incomplete".
"""

import os
import re
from typing import Any, Dict, List, Optional

try:
    import hou
    HOU_AVAILABLE = True
except ImportError:
    hou = None
    HOU_AVAILABLE = False

try:
    from synapse.core.parm_report import note_missing
except ImportError:  # standalone/test mode
    def note_missing(missed, node, *names):
        missed.append("|".join(names))

try:
    from synapse.core.aliases import resolve_param, resolve_param_with_default
    from synapse.core.errors import NodeNotFoundError, HoudiniUnavailableError, ValidationError
except ImportError:
    # Standalone/test mode — define minimal stubs
    def resolve_param(d, k, required=False):
        return d.get(k)
    def resolve_param_with_default(d, k, default):
        return d.get(k, default)
    class ValidationError(ValueError): pass
    class NodeNotFoundError(ValueError):
        def __init__(self, path, suggestion=""): super().__init__(f"Node not found: {path}")
    class HoudiniUnavailableError(RuntimeError):
        def __init__(self): super().__init__("Houdini unavailable")

from synapse.core.created_nodes import CreatedNodes, warn_partial

try:
    from synapse.server.node_placement import arrange_children, place_node
except ImportError:  # standalone/test mode: nodes stay where Houdini put them
    def _stay_put(*_args, **_kwargs):
        return False
    arrange_children = place_node = _stay_put

from .builder_guards import missing_child_names


# -- Provenance --
#: A path in one of the scene's own networks, not a file.
_NODE_PATH = re.compile(r"/(?:obj|stage|mat|out|img|shop|tasks|ch)/")
_SOURCE_PATTERN = "SOLARIS_P2_COMPONENT_BUILDER"
_TOOL_NAME = "synapse_solaris_component_builder"


def _stamp_provenance(node, info: Dict[str, Any]) -> None:
    """Stamp provenance as user data on a Houdini node."""
    try:
        node.setUserData("synapse:tool", info.get("tool", _TOOL_NAME))
        node.setUserData("synapse:source_pattern", info.get("source_pattern", _SOURCE_PATTERN))
        node.setUserData("synapse:reasoning", info.get("reasoning", ""))
    except Exception:
        pass  # Provenance is best-effort, never blocks execution


def _has_native_componentbuilder() -> bool:
    """Check if 'componentbuilder' exists as a native LOP node type in this Houdini.

    F10. REFUTED-LIVE on 22.0.368: `componentbuilder` is NOT among the 218 live
    LOP types. "Component Builder" is a shelf tool that drops a subnet built
    from four real types — componentgeometry, componentgeometryvariants,
    componentmaterial, componentoutput — not a node type of its own. So this
    probe returns False on every current build and Path A below is dead code
    today. The subnet fallback (Path B) is the ONLY working strategy and is
    deliberately retained; the probe stays so a future SideFX build that does
    ship the type is picked up rather than assumed.

    `tests/solaris/test_live_wiring.py::test_f10_componentbuilder_type_is_absent_on_this_build`
    pins the absence and turns red the day it changes.
    """
    # hou.nodeType(category, name) returns None if type doesn't exist
    try:
        cat = hou.lopNodeTypeCategory()
        return hou.nodeType(cat, "componentbuilder") is not None
    except Exception:
        return False


# F8/Ruling 15 (SR1 crucible S2): `parent_path` is the convergent key across
# the whole Solaris family; `parent` remains an accepted alias for the existing
# schema + callers. Ruling 15's stated premise ("two of three already use
# parent_path") was FALSE against the tree -- component_builder and
# import_megascans both read `parent` only, so a caller following the ruling
# silently built into /stage. The ruling's DECISION stands; the premise is
# recorded here as drift.
PARENT_KEYS = ("parent_path", "parent")

KNOWN_PARAMS = frozenset({
    "asset_name", "purposes", "proxy_reduction", "materials",
    "geometry_source", "export_path", "generate_thumbnail",
} | set(PARENT_KEYS))


def _resolve_parent_path(params: Dict) -> str:
    for key in PARENT_KEYS:
        val = params.get(key)
        if val:
            return val
    return "/stage"


def _expected_child_names(asset_name: str) -> List[str]:
    """Children a complete subnet component built by this tool presents."""
    return [f"geo_{asset_name}", f"mat_{asset_name}", f"output_{asset_name}"]


def validate(params: Dict) -> None:
    """Validate parameters before any mutations."""
    unknown = sorted(set(params) - KNOWN_PARAMS)
    if unknown:
        raise ValidationError(
            f"unknown parameter(s): {', '.join(unknown)} -- "
            f"accepted: {', '.join(sorted(KNOWN_PARAMS))}"
        )
    asset_name = params.get("asset_name")
    if not asset_name:
        raise ValidationError("asset_name is required")
    if not isinstance(asset_name, str):
        raise ValidationError("asset_name must be a string")
    # Sanitize: no slashes, spaces, or special chars in asset name
    import re
    if not re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', asset_name):
        raise ValidationError(
            f"asset_name '{asset_name}' contains invalid characters -- "
            "use only letters, digits, and underscores"
        )
    proxy_reduction = params.get("proxy_reduction", 0.05)
    if not (0.0 <= proxy_reduction <= 1.0):
        raise ValidationError(
            f"proxy_reduction must be between 0.0 and 1.0, got {proxy_reduction}"
        )
    purposes = params.get("purposes", ["render", "proxy"])
    valid_purposes = {"render", "proxy", "simproxy"}
    for p in purposes:
        if p not in valid_purposes:
            raise ValidationError(
                f"Unknown purpose '{p}' -- use: {', '.join(sorted(valid_purposes))}"
            )


def plan(params: Dict) -> List[Dict[str, Any]]:
    """Return the planned operations without executing.

    Useful for testing and dry-run validation.
    """
    asset_name = params.get("asset_name", "asset")
    purposes = params.get("purposes", ["render", "proxy"])
    proxy_reduction = params.get("proxy_reduction", 0.05)
    materials = params.get("materials", [])
    geometry_source = params.get("geometry_source")
    export_path = params.get("export_path")
    generate_thumbnail = params.get("generate_thumbnail", True)

    ops = []

    # Step 1: Create component container (native or subnet)
    ops.append({
        "op": "create_component",
        "node_type": "componentbuilder",  # may fall back to subnet
        "name": f"component_{asset_name}",
    })

    # Step 2: Component Geometry (inside component)
    ops.append({
        "op": "create_node",
        "node_type": "componentgeometry",
        "name": f"geo_{asset_name}",
        "parent": f"component_{asset_name}",
    })

    # Step 2a: If geometry_source provided, wire import inside
    if geometry_source:
        ops.append({
            "op": "set_geometry_source",
            "source": geometry_source,
        })

    # Step 2b: Proxy geometry
    if "proxy" in purposes or "simproxy" in purposes:
        ops.append({
            "op": "create_proxy",
            "reduction": proxy_reduction,
            "purposes": [p for p in purposes if p != "render"],
        })

    # Step 3: Material Library + Component Material
    for mat in materials:
        ops.append({
            "op": "create_material",
            "name": mat.get("name", "material"),
            "type": mat.get("type", "karma_material_builder"),
            "params": mat.get("params", {}),
        })

    ops.append({
        "op": "create_node",
        "node_type": "componentmaterial",
        "name": f"mat_{asset_name}",
        "parent": f"component_{asset_name}",
    })

    # Step 4: Component Output
    ops.append({
        "op": "create_node",
        "node_type": "componentoutput",
        "name": f"output_{asset_name}",
        "parent": f"component_{asset_name}",
    })

    if export_path:
        ops.append({
            "op": "set_export",
            "path": export_path,
            "name": asset_name,
            "thumbnail": generate_thumbnail,
        })

    # Step 5: Wire chain
    ops.append({
        "op": "wire_chain",
        "sequence": ["componentgeometry", "componentmaterial", "componentoutput"],
    })

    # Step 6: Provenance
    ops.append({
        "op": "stamp_provenance",
        "tool": _TOOL_NAME,
        "source_pattern": _SOURCE_PATTERN,
        "reasoning": f"Created '{asset_name}' component per NodeFlow Pattern 2",
    })

    return ops


def execute(params: Dict) -> Dict:
    """Execute the component builder creation.

    Group changes and clean up only the newly returned component on failure.
    Idempotent: an existing component is verified against its child chain; a
    half-built one reports "incomplete" with the missing nodes.

    Must be called via run_on_main() from the handler.
    """
    if not HOU_AVAILABLE:
        raise HoudiniUnavailableError()

    validate(params)

    asset_name = params.get("asset_name")
    parent_path = _resolve_parent_path(params)
    purposes = params.get("purposes", ["render", "proxy"])
    proxy_reduction = params.get("proxy_reduction", 0.05)
    materials = params.get("materials", [])
    geometry_source = params.get("geometry_source")
    export_path = params.get("export_path")
    generate_thumbnail = params.get("generate_thumbnail", True)

    parent = hou.node(parent_path)
    if parent is None:
        raise NodeNotFoundError(parent_path, suggestion="Check that /stage exists")
    if geometry_source and _NODE_PATH.match(geometry_source) and hou.node(geometry_source) is None \
            and not os.path.exists(geometry_source):
        raise NodeNotFoundError(geometry_source, suggestion="Nothing was built. Give the path of a SOP, or of a file on disk")

    # -- Idempotency guard --
    # A name alone is not proof of a whole component: a failed earlier run
    # (or an undo that could not run) can leave the container half-built.
    # Verify the child chain this tool builds before answering already_exists.
    component_name = f"component_{asset_name}"
    existing = parent.node(component_name)
    if existing is not None:
        if existing.type().name().lower() == "componentbuilder":
            # Path A's native container owns its internal structure and names
            # it itself (the shelf-tool layout); there is no subnet chain to
            # verify. Unreachable on current builds -- _has_native_componentbuilder()
            # is False on 22.0.400 -- but kept for the build that ships the type.
            return {
                "status": "already_exists",
                "component_path": existing.path(),
            }
        missing = missing_child_names(existing, _expected_child_names(asset_name))
        if missing == []:
            return {
                "status": "already_exists",
                "component_path": existing.path(),
            }
        return {
            "status": "incomplete",
            "component_path": existing.path(),
            "missing_nodes": missing,
        }

    created_nodes = []
    try:
        with hou.undos.group(f"SYNAPSE: Create component {asset_name}"), CreatedNodes() as own:
            # Detect strategy
            use_native = _has_native_componentbuilder()

            if use_native:
                # Path A: native componentbuilder node
                comp = parent.createNode("componentbuilder", component_name)
                own(comp)
                created_nodes.append(comp)
                # Native componentbuilder should already contain internal structure
                # Find the internal nodes
                geo_node = None
                mat_node = None
                out_node = None
                for child in comp.children():
                    tname = child.type().name().lower()
                    if "componentgeometry" in tname and geo_node is None:
                        geo_node = child
                    elif "componentmaterial" in tname and mat_node is None:
                        mat_node = child
                    elif "componentoutput" in tname and out_node is None:
                        out_node = child
            else:
                # Path B: manual subnet assembly
                comp = parent.createNode("subnet", component_name)
                own(comp)
                created_nodes.append(comp)

                # Create internal nodes
                geo_node = comp.createNode("componentgeometry", f"geo_{asset_name}")
                created_nodes.append(geo_node)

                mat_node = comp.createNode("componentmaterial", f"mat_{asset_name}")
                created_nodes.append(mat_node)

                out_node = comp.createNode("componentoutput", f"output_{asset_name}")
                created_nodes.append(out_node)

                # Wire: geo → mat → output
                mat_node.setInput(0, geo_node)
                out_node.setInput(0, mat_node)

            parms_missed = []  # B1: guarded writes that did not land

            # -- Configure Component Geometry --
            if geo_node and geometry_source:
                # Source: 2 reads another SOP, 1 a file on disk. Each has its own setting.
                source = hou.node(geometry_source)
                if source is not None and source.type().category().name() == "Object":
                    source = source.displayNode() or source  # /obj/geo1 stands for what it shows
                picks = [("sourceinput", 1), ("source", geometry_source)]
                if source is not None:
                    picks = [("sourceinput", 2), ("sourcesop", source.path())]
                for name, value in picks:
                    source_parm = geo_node.parm(name)
                    if source_parm:
                        source_parm.set(value)
                    else:
                        note_missing(parms_missed, geo_node, name)

            # -- Configure Component Output --
            if out_node:
                name_parm = out_node.parm("name")
                if name_parm:
                    name_parm.set(asset_name)
                else:
                    note_missing(parms_missed, out_node, "name")
                if export_path:
                    file_parm = out_node.parm("lopoutput")
                    if file_parm:
                        file_parm.set(export_path)
                    else:
                        note_missing(parms_missed, out_node, "lopoutput")

            # -- Layout --
            arrange_children(comp)
            place_node(comp)

            # -- Provenance --
            _stamp_provenance(comp, {
                "tool": _TOOL_NAME,
                "source_pattern": _SOURCE_PATTERN,
                "reasoning": f"Created '{asset_name}' component per NodeFlow Pattern 2",
            })

            internal = {}
            if geo_node:
                internal["componentgeometry"] = geo_node.path()
            if mat_node:
                internal["componentmaterial"] = mat_node.path()
            if out_node:
                internal["componentoutput"] = out_node.path()

            return {
                "status": "created",
                "component_path": comp.path(),
                "strategy": "native" if use_native else "subnet",
                "internal_nodes": internal,
                "export_path": export_path,
                "parms_missed": parms_missed,
            }

    except Exception as exc:
        warn_partial(exc)
        raise
