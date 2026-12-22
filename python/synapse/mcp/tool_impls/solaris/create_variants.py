"""
synapse_solaris_create_variants — RELAY-SOLARIS Phase 3

Creates material and/or geometry variants on a Component Builder.
Material: duplicate Component Material nodes with different KMBs.
Geometry: duplicate Component Geometry + Component Geometry Variants node.

Source pattern: SOLARIS_P5_VARIANTS
Group edits for manual Undo. On failure remove only newly created handles
that remain local to the operation. Other changes can require inspection.
Idempotent: existing variant names are verified against the full expected
chain before answering already_exists; a half-built set reports "incomplete".
"""

import logging
from typing import Any, Dict, List, Optional

try:
    import hou
    HOU_AVAILABLE = True
except ImportError:
    hou = None
    HOU_AVAILABLE = False

try:
    from synapse.core.errors import NodeNotFoundError, HoudiniUnavailableError, ValidationError
except ImportError:
    class ValidationError(ValueError): pass
    class NodeNotFoundError(ValueError):
        def __init__(self, path, suggestion=""): super().__init__(f"Node not found: {path}")
    class HoudiniUnavailableError(RuntimeError):
        def __init__(self): super().__init__("Houdini unavailable")

try:
    from synapse.core.parm_report import note_missing
except ImportError:  # standalone/test mode
    def note_missing(missed, node, *names):
        missed.append("|".join(names))

from synapse.core.created_nodes import CreatedNodes, warn_partial

try:
    from synapse.server.node_placement import place_node, place_nodes
except ImportError:  # standalone/test mode: nodes stay where Houdini put them
    def _stay_put(*_args, **_kwargs):
        return False
    place_node = place_nodes = _stay_put


_SOURCE_PATTERN = "SOLARIS_P5_VARIANTS"
_TOOL_NAME = "synapse_solaris_create_variants"


def _stamp_provenance(node, info: Dict[str, Any]) -> None:
    try:
        node.setUserData("synapse:tool", info.get("tool", _TOOL_NAME))
        node.setUserData("synapse:source_pattern", info.get("source_pattern", _SOURCE_PATTERN))
        node.setUserData("synapse:reasoning", info.get("reasoning", ""))
    except Exception:
        pass


def _child_category_name(node) -> str:
    """Name of the node category this node's children live in ('Lop', 'Sop'...)."""
    try:
        cat = node.childTypeCategory()
    except Exception:
        return "unknown"
    try:
        return cat.name() if cat is not None else "none"
    except Exception:
        return "unknown"


def _is_lop_container(node) -> bool:
    """True when ``node`` can hold LOP children (a LOP subnet / lopnet)."""
    return _child_category_name(node) == "Lop"


def _expected_variant_nodes(component, variant_type: str, variant_names, add_explore: bool):
    """Nodes a complete variant run leaves behind.

    Variant nodes live inside ``component``; the explore node lives in its
    parent. Both are part of the receipt the tool promises.
    """
    if variant_type == "material":
        expected = [f"mat_{name}" for name in variant_names]
    else:
        expected = [f"geo_{name}" for name in variant_names] + ["geo_variants"]
    if add_explore:
        expected.append(f"explore_{component.name()}")
    return expected


def validate(params: Dict) -> None:
    """Validate parameters."""
    component_path = params.get("component_path")
    if not component_path:
        raise ValidationError("component_path is required")
    variant_type = params.get("variant_type")
    if variant_type not in ("material", "geometry"):
        raise ValidationError(f"variant_type must be 'material' or 'geometry', got '{variant_type}'")
    variants = params.get("variants", [])
    if len(variants) < 2:
        raise ValidationError("At least 2 variants are required to create a variant set")
    for v in variants:
        if not v.get("name"):
            raise ValidationError("Each variant must have a 'name' field")


def plan(params: Dict) -> List[Dict[str, Any]]:
    """Return planned operations."""
    component_path = params.get("component_path", "/stage/component")
    variant_type = params.get("variant_type", "material")
    variants = params.get("variants", [])
    add_explore = params.get("add_explore_node", True)

    ops = []

    if variant_type == "material":
        # Duplicate Component Material for each variant
        for v in variants:
            ops.append({
                "op": "duplicate_component_material",
                "name": v["name"],
                "material_params": v.get("material", {}),
            })
        ops.append({
            "op": "note",
            "message": "Component Builder auto-creates material variant set from duplicates",
        })
    else:
        # Duplicate Component Geometry + merge with Component Geometry Variants
        for v in variants:
            ops.append({
                "op": "duplicate_component_geometry",
                "name": v["name"],
                "geometry_source": v.get("geometry_source"),
            })
        ops.append({
            "op": "create_node",
            "node_type": "componentgeometryvariants",
            "note": "Merges geometry variants into a variant set",
        })

    if add_explore:
        ops.append({
            "op": "create_node",
            "node_type": "explorevariants",
            "note": "Interactive variant preview (non-committing)",
        })

    ops.append({
        "op": "stamp_provenance",
        "tool": _TOOL_NAME,
        "source_pattern": _SOURCE_PATTERN,
    })

    return ops


def execute(params: Dict) -> Dict:
    """Execute variant creation."""
    if not HOU_AVAILABLE:
        raise HoudiniUnavailableError()

    validate(params)

    component_path = params["component_path"]
    variant_type = params["variant_type"]
    variants = params["variants"]
    add_explore = params.get("add_explore_node", True)

    comp = hou.node(component_path)
    if comp is None:
        raise NodeNotFoundError(component_path, suggestion="Check component builder path")

    # SR1 seam MINOR-3: a non-LOP component_path (e.g. an /obj SOP network) is a
    # reachable, plausible mistake. Unguarded it surfaced as a bare
    # `OperationFailed: ... Invalid node type name` from the first createNode --
    # honest, but it names neither the offending path nor the real requirement.
    if not _is_lop_container(comp):
        raise ValidationError(
            f"component_path {component_path!r} is not a LOP network: it is a "
            f"{comp.type().name()!r} whose children are "
            f"{_child_category_name(comp)!r} nodes, not Lop nodes. "
            "Pass a Component Builder subnet inside a /stage lopnet."
        )

    # Find the parent LOP network for the explore node
    parent = comp.parent()

    # -- Idempotency guard --
    # Existing names are not proof that the variant SET is whole: a failed
    # earlier run (or an undo that could not run) can leave some variants
    # built and the rest missing. Verify every node this call would create
    # before answering already_exists.
    variant_names = [v["name"] for v in variants]
    expected = _expected_variant_nodes(comp, variant_type, variant_names, add_explore)
    explore_name = f"explore_{comp.name()}"
    existing_names = {c.name() for c in comp.children()}
    child_expected = [name for name in expected if name != explore_name]
    missing = [name for name in child_expected if name not in existing_names]
    explore_present = parent is not None and parent.node(explore_name) is not None
    if add_explore and not explore_present:
        missing.append(explore_name)
    if not missing and variant_type == "geometry":
        # A failed rewire can leave every requested name in place. Do not
        # give that graph credit on retry without seeing its live connections.
        try:
            merge = comp.node("geo_variants")
            inputs = [node for node in merge.inputs() if node is not None]
            sources = {node.name() for node in inputs}
            verified = (merge.type().name() == "componentgeometryvariants"
                        and all(f"geo_{name}" in sources for name in variant_names)
                        and bool(merge.outputs())
                        and all(out.path() == merge.path()
                                for node in inputs for out in node.outputs()))
        except Exception as exc:
            logging.getLogger(__name__).warning("Cannot verify geometry variant wiring: %s", exc)
            verified = False
        if not verified:
            return {"status": "incomplete", "missing_nodes": [],
                    "variant_set_name": f"{variant_type}_variants",
                    "warning": "Inspect existing geometry variants. Their wiring is unconfirmed."}
    if not missing:
        return {
            "status": "already_exists",
            "variant_set_name": f"{variant_type}_variants",
            "variants_created": variant_names,
        }
    if set(child_expected) & existing_names or (add_explore and explore_present):
        return {
            "status": "incomplete",
            "variant_set_name": f"{variant_type}_variants",
            "missing_nodes": missing,
        }

    try:
        with hou.undos.group(f"SYNAPSE: Create {variant_type} variants"), CreatedNodes() as own:
            created = []
            parms_missed: List[str] = []  # B1

            if variant_type == "material":
                # Find existing componentmaterial to duplicate
                base_mat = None
                for child in comp.children():
                    if child.type().name().lower() == "componentmaterial":
                        base_mat = child
                        break

                # F4 REFUTED-LIVE (22.0.368, SR1 crucible): the premise
                # "hou.copyNodesTo does not carry connections originating
                # outside the copied set" is FALSE on this build. Direct probe:
                #     hou.copyNodesTo([mat], comp)[0].inputs()
                #     -> ['/stage/f4probe/c/geo_base']
                # The copy arrives already wired to the outside source. The
                # explicit re-`setInput` loop that used to sit here was a no-op
                # -- deleting it in-tree left the live tier at 22 passed / 0
                # failed, i.e. its oracle could not fail. Per Law 6 the test was
                # re-aimed at the ACTUAL host contract
                # (`test_copy_nodes_to_carries_outside_inputs_live`) before this
                # dead code was removed. F4 is a non-defect, not a fix.
                for v in variants:
                    vname = v["name"]
                    # Duplicate componentmaterial
                    if base_mat:
                        new_mat = own(hou.copyNodesTo([base_mat], comp)[0])
                        new_mat.setName(f"mat_{vname}", unique_name=True)
                    else:
                        new_mat = comp.createNode("componentmaterial", f"mat_{vname}")
                        own(new_mat)

                    # Apply material params if provided
                    mat_params = v.get("material", {})
                    for pname, pval in mat_params.items():
                        p = new_mat.parm(pname)
                        if p:
                            p.set(pval)
                        else:
                            note_missing(parms_missed, new_mat, pname)

                    created.append(new_mat)

            else:  # geometry
                base_geo = None
                for child in comp.children():
                    if child.type().name().lower() == "componentgeometry":
                        base_geo = child
                        break

                for v in variants:
                    vname = v["name"]
                    if base_geo:
                        new_geo = own(hou.copyNodesTo([base_geo], comp)[0])
                        new_geo.setName(f"geo_{vname}", unique_name=True)
                    else:
                        new_geo = comp.createNode("componentgeometry", f"geo_{vname}")
                        own(new_geo)
                    created.append(new_geo)

                # Create Component Geometry Variants node to merge.
                # F6: no bare `except: pass` here. If this cannot be built the
                # call raises — a status of "created" must never describe a
                # component whose variant merge silently never happened.
                geo_variants = comp.createNode("componentgeometryvariants", "geo_variants")
                own(geo_variants)

                # Wire the base geometry plus every variant copy into it.
                merge_sources = ([base_geo] if base_geo is not None else []) + created
                for i, geo_node in enumerate(merge_sources):
                    geo_variants.setInput(i, geo_node)

                # F5: the merge node must reach the terminal. Whatever used to
                # consume the base geometry (componentmaterial, typically) now
                # consumes the variant set instead, so the component presents
                # ONE terminal LOP rather than two.
                if base_geo is not None:
                    gv_path = geo_variants.path()
                    for consumer in base_geo.outputs():
                        if consumer.path() == gv_path:
                            continue
                        for idx, src in enumerate(consumer.inputs()):
                            if src is not None and src.path() == base_geo.path():
                                # Existing consumers will rely on the new graph.
                                # Leave it in place for inspection if rewiring fails.
                                own.release()
                                consumer.setInput(idx, geo_variants)

                created.append(geo_variants)

            # Add Explore Variants node (outside the component, in the parent)
            # F6: failures propagate rather than being swallowed into a
            # "created" status with an unbuilt node.
            explore_path = None
            if add_explore:
                explore = parent.createNode("explorevariants", f"explore_{comp.name()}")
                own(explore)
                explore.setInput(0, comp)
                explore_path = explore.path()

            # The component may be the artist's: place only what was added.
            place_nodes(created)
            if explore_path is not None:
                place_node(explore)

            # Provenance
            for node in created:
                _stamp_provenance(node, {
                    "tool": _TOOL_NAME,
                    "source_pattern": _SOURCE_PATTERN,
                    "reasoning": f"Created {variant_type} variant '{node.name()}'",
                })

            return {
                "status": "created",
                "variant_set_name": f"{variant_type}_variants",
                "variants_created": variant_names,
                "explore_node": explore_path,
                "parms_missed": parms_missed,
            }

    except Exception as exc:
        warn_partial(exc)
        raise
