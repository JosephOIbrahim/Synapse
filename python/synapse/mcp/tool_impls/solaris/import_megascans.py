"""
synapse_solaris_import_megascans — RELAY-SOLARIS Phase 3

Full Megascans/Fab .usdc import pipeline inside a Component Builder.
SOP pipeline: USD Import (unpack) → Transform (0.01) → Match Size → PolyReduce
Material trick: Reference LOP, the file's /materials to /ASSET/mtl.

Source pattern: SOLARIS_P6_MEGASCANS_IMPORT
Group edits for manual Undo. On failure remove only newly created handles
that remain local to the operation. Other changes can require inspection.
Idempotent: an existing component is verified against its expected child
chain before answering already_exists; a half-built one reports "incomplete".
"""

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
    from synapse.core.errors import NodeNotFoundError, HoudiniUnavailableError, ValidationError
except ImportError:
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


_SOURCE_PATTERN = "SOLARIS_P6_MEGASCANS_IMPORT"
_TOOL_NAME = "synapse_solaris_import_megascans"


def _stamp_provenance(node, info: Dict[str, Any]) -> None:
    """Stamp provenance as user data on a Houdini node."""
    try:
        node.setUserData("synapse:tool", info.get("tool", _TOOL_NAME))
        node.setUserData("synapse:source_pattern", info.get("source_pattern", _SOURCE_PATTERN))
        node.setUserData("synapse:reasoning", info.get("reasoning", ""))
    except Exception:
        pass


# F8/Ruling 15 (SR1 crucible S2): see component_builder.PARENT_KEYS for the
# full note. `parent_path` is convergent; `parent` is an accepted alias.
PARENT_KEYS = ("parent_path", "parent")

KNOWN_PARAMS = frozenset({
    "asset_name", "usdc_path", "scale_factor", "ground_asset",
    "rotation_correction", "proxy_reduction", "import_materials",
    "export_path",
} | set(PARENT_KEYS))


#: Where the file keeps its materials, and where a component looks for them.
MATERIALS_IN_FILE, MATERIALS_IN_COMPONENT = "/materials", "/ASSET/mtl"


def _resolve_parent_path(params: Dict) -> str:
    for key in PARENT_KEYS:
        val = params.get(key)
        if val:
            return val
    return "/stage"


def _expected_child_names(asset_name: str, import_materials: bool) -> List[str]:
    """Children a complete Megascans component built by this tool presents."""
    names = [f"geo_{asset_name}", f"mat_{asset_name}", f"output_{asset_name}"]
    if import_materials:
        names.append(f"mtl_ref_{asset_name}")
    return names


def _require_parm(node, names):
    """First existing parm among ``names``, or a loud error.

    Law 3: `if parm: parm.set(v)` turns a renamed parm into a silent no-op that
    still reports status="created". A parm this pipeline depends on is either
    there or the operation failed.
    """
    for name in names:
        parm = node.parm(name)
        if parm is not None:
            return parm
    raise ValidationError(
        f"{node.type().name()!r} exposes none of {list(names)} on this build "
        f"({hou.applicationVersionString()}) -- cannot configure {node.path()}"
    )


def validate(params: Dict) -> None:
    """Validate parameters before any mutations."""
    unknown = sorted(set(params) - KNOWN_PARAMS)
    if unknown:
        raise ValidationError(
            f"unknown parameter(s): {', '.join(unknown)} -- "
            f"accepted: {', '.join(sorted(KNOWN_PARAMS))}"
        )
    usdc_path = params.get("usdc_path")
    if not usdc_path:
        raise ValidationError("usdc_path is required")
    asset_name = params.get("asset_name")
    if not asset_name:
        raise ValidationError("asset_name is required")
    import re
    if not re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', asset_name):
        raise ValidationError(
            f"asset_name '{asset_name}' contains invalid characters -- "
            "use only letters, digits, and underscores"
        )
    scale = params.get("scale_factor", 0.01)
    if scale <= 0:
        raise ValidationError(f"scale_factor must be positive, got {scale}")
    proxy = params.get("proxy_reduction", 0.05)
    if not (0.0 <= proxy <= 1.0):
        raise ValidationError(f"proxy_reduction must be 0.0-1.0, got {proxy}")


def plan(params: Dict) -> List[Dict[str, Any]]:
    """Return planned operations for testing/dry-run."""
    asset_name = params.get("asset_name", "megascan_asset")
    usdc_path = params.get("usdc_path", "")
    scale_factor = params.get("scale_factor", 0.01)
    ground_asset = params.get("ground_asset", True)
    rotation_correction = params.get("rotation_correction")
    proxy_reduction = params.get("proxy_reduction", 0.05)
    import_materials = params.get("import_materials", True)
    export_path = params.get("export_path")

    ops = []

    # Component Builder container
    ops.append({
        "op": "create_component",
        "name": f"component_{asset_name}",
    })

    # SOP pipeline inside Component Geometry
    ops.append({"op": "create_node", "node_type": "componentgeometry", "name": f"geo_{asset_name}"})

    # Inside SOPs: import → scale → matchsize → polyreduce → output
    sop_chain = [
        {"op": "sop_create", "node_type": "usdimport", "params": {"filepath": usdc_path, "unpack_to_polygons": True}},
        {"op": "sop_create", "node_type": "xform", "params": {"uniform_scale": scale_factor}},
    ]
    if ground_asset:
        sop_chain.append({"op": "sop_create", "node_type": "matchsize", "params": {"justify_y": "min"}})
    if rotation_correction:
        sop_chain.append({"op": "sop_create", "node_type": "xform", "params": {"rotation": rotation_correction}})
    sop_chain.append({"op": "sop_create", "node_type": "polyreduce", "params": {"percentage": proxy_reduction}})
    sop_chain.append({"op": "sop_create", "node_type": "output", "params": {}})
    ops.extend(sop_chain)

    # Material import trick
    if import_materials:
        ops.append({
            "op": "create_reference_lop",
            "filepath": usdc_path,
            "from": MATERIALS_IN_FILE,
            "to": MATERIALS_IN_COMPONENT,
        })

    ops.append({"op": "create_node", "node_type": "componentmaterial"})
    ops.append({"op": "create_node", "node_type": "componentoutput", "params": {"name": asset_name}})

    ops.append({"op": "wire_chain", "sequence": [
        "usdimport", "xform", "matchsize", "polyreduce", "output",
    ]})

    ops.append({
        "op": "stamp_provenance",
        "tool": _TOOL_NAME,
        "source_pattern": _SOURCE_PATTERN,
    })

    return ops


def execute(params: Dict) -> Dict:
    """Execute the Megascans import pipeline.

    Creates a Component Builder with the SOP import chain and
    material Reference LOP inside.
    """
    if not HOU_AVAILABLE:
        raise HoudiniUnavailableError()

    validate(params)

    asset_name = params["asset_name"]
    usdc_path = params["usdc_path"]
    parent_path = _resolve_parent_path(params)
    scale_factor = params.get("scale_factor", 0.01)
    ground_asset = params.get("ground_asset", True)
    rotation_correction = params.get("rotation_correction")
    proxy_reduction = params.get("proxy_reduction", 0.05)
    import_materials = params.get("import_materials", True)
    export_path = params.get("export_path")

    parent = hou.node(parent_path)
    if parent is None:
        raise NodeNotFoundError(parent_path, suggestion="Check that /stage exists")

    # -- Idempotency guard --
    # A name alone is not proof of a whole component: a failed earlier run
    # (or an undo that could not run) can leave the container half-built.
    # Verify the child chain this tool builds before answering already_exists.
    component_name = f"component_{asset_name}"
    existing = parent.node(component_name)
    if existing is not None:
        missing = missing_child_names(
            existing, _expected_child_names(asset_name, import_materials))
        if missing == []:
            return {"status": "already_exists", "component_path": existing.path()}
        return {
            "status": "incomplete",
            "component_path": existing.path(),
            "missing_nodes": missing,
        }

    try:
        with hou.undos.group(f"SYNAPSE: Import Megascans {asset_name}"), CreatedNodes() as own:
            # Create Component Builder subnet
            comp = parent.createNode("subnet", component_name)
            own(comp)

            # Component Geometry
            geo_node = comp.createNode("componentgeometry", f"geo_{asset_name}")

            # F9: `componentgeometry` is a LOCKED HDA on 22.0.368
            # (isLockedHDA() is True) — createNode directly on it raises
            # hou.PermissionError. The only writable descendant is the
            # `sopnet/geo` subnet, which already carries the
            # default/proxy/simproxy/alternative output nodes. Build there.
            # Do NOT unlock the asset.
            sop_geo = geo_node.node("sopnet/geo")
            if sop_geo is None:
                raise NodeNotFoundError(
                    f"{geo_node.path()}/sopnet/geo",
                    suggestion="componentgeometry's writable SOP subnet is missing",
                )

            sop_nodes = []

            # USD Import.
            #
            # SR1 crucible F3/F9 proof-quality: this block was previously
            # proven only against a ZERO-BYTE .usdc, which hid that it imported
            # nothing at all. REFUTED-LIVE on 22.0.368 against a real file:
            #   * `filepath` is a PHANTOM parm on the usdimport SOP -- the real
            #     one is `filepath1`. Guarded by `if parm:`, the tool silently
            #     set no file.
            #   * `unpacktopolygons` is a PHANTOM parm -- the real one is
            #     `unpack_geomtype` (0=packedprims, 1=polygons).
            #   * `primpattern` -- CORRECTED (SR1 M5/C1). The earlier comment
            #     here claimed the default is EMPTY. That is FALSE on
            #     22.0.368: a live probe reads the default as `'/*'`, which
            #     already imports the asset. The sweep evidence behind the old
            #     claim was primpattern EXPLICITLY set to '' -> (0 points, 0
            #     prims); '/rock' or '*' -> (1, 1) under every importtraversal
            #     value. So the `.set("*")` below is INERT on this build --
            #     it is kept as an explicit-over-implicit pin against a
            #     default change, NOT as a repair, and it has no failing
            #     oracle. Dropping it leaves the live tier fully green.
            usd_imp = sop_geo.createNode("usdimport", "import_usdc")
            _require_parm(usd_imp, ("filepath1", "filepath")).set(usdc_path)
            _require_parm(usd_imp, ("primpattern",)).set("*")
            unpack_parm = usd_imp.parm("unpack_geomtype")
            if unpack_parm is not None:
                unpack_parm.set(1)  # polygons
            sop_nodes.append(usd_imp)

            # Transform (scale 0.01)
            xform_scale = sop_geo.createNode("xform", "scale_to_houdini")
            scale_parm = xform_scale.parm("scale")
            if scale_parm:
                scale_parm.set(scale_factor)
            else:
                # Try uniform scale
                for pname in ("uniform_scale", "uniformscale"):
                    p = xform_scale.parm(pname)
                    if p:
                        p.set(scale_factor)
                        break
            xform_scale.setInput(0, usd_imp)
            sop_nodes.append(xform_scale)

            prev = xform_scale

            # Match Size (ground asset)
            if ground_asset:
                matchsize = sop_geo.createNode("matchsize", "ground_asset")
                # Justify Y: Minimum — parm varies by H version
                for pname in ("justify_y", "justifyy"):
                    p = matchsize.parm(pname)
                    if p:
                        p.set(0)  # 0 = Min in most H versions
                        break
                matchsize.setInput(0, prev)
                sop_nodes.append(matchsize)
                prev = matchsize

            # Optional rotation correction
            if rotation_correction and len(rotation_correction) == 3:
                xform_rot = sop_geo.createNode("xform", "rotation_fix")
                for i, axis in enumerate(("rx", "ry", "rz")):
                    p = xform_rot.parm(axis)
                    if p:
                        p.set(float(rotation_correction[i]))
                xform_rot.setInput(0, prev)
                sop_nodes.append(xform_rot)
                prev = xform_rot

            # PolyReduce for proxy
            polyreduce = sop_geo.createNode("polyreduce", "proxy_reduce")
            pct_parm = polyreduce.parm("percentage")
            if pct_parm:
                pct_parm.set(proxy_reduction * 100)  # polyreduce uses 0-100
            polyreduce.setInput(0, prev)
            sop_nodes.append(polyreduce)

            # Wire to the componentgeometry purpose outputs that already live
            # inside sopnet/geo: full-res chain -> `default` (render purpose),
            # the reduced mesh -> `proxy` and `simproxy`.
            for out_name, src in (
                ("default", prev),
                ("proxy", polyreduce),
                ("simproxy", polyreduce),
            ):
                out_sop = sop_geo.node(out_name)
                if out_sop is not None:
                    out_sop.setInput(0, src)

            arrange_children(sop_geo)

            parms_missed = []  # B1: guarded writes that did not land

            # Material import via Reference LOP
            mat_ref_path = None
            ref_lop = None
            if import_materials:
                ref_lop = comp.createNode("reference", f"mtl_ref_{asset_name}")
                fp = ref_lop.parm("filepath1")
                if fp:
                    fp.set(usdc_path)
                else:
                    note_missing(parms_missed, ref_lop, "filepath1")
                # Left alone, it brings in the file's default primitive, under the file's name.
                for name, value in (("primpath1", MATERIALS_IN_COMPONENT), ("filerefprim1", ""),
                                    ("filerefprimpath1", MATERIALS_IN_FILE)):
                    parm = ref_lop.parm(name)
                    if parm:
                        parm.set(value)
                    else:
                        note_missing(parms_missed, ref_lop, name)
                mat_ref_path = ref_lop.path()

            # Component Material
            mat_node = comp.createNode("componentmaterial", f"mat_{asset_name}")
            mat_node.setInput(0, geo_node)
            # F3: componentmaterial input 1 is named `input2` and is the
            # material source. The reference LOP was created but never wired.
            if ref_lop is not None:
                mat_node.setInput(1, ref_lop)

            # Component Output
            out_node = comp.createNode("componentoutput", f"output_{asset_name}")
            out_node.setInput(0, mat_node)
            name_parm = out_node.parm("name")
            if name_parm:
                name_parm.set(asset_name)
            else:
                note_missing(parms_missed, out_node, "name")
            if export_path:
                fp = out_node.parm("lopoutput")
                if fp:
                    fp.set(export_path)
                else:
                    note_missing(parms_missed, out_node, "lopoutput")

            arrange_children(comp)
            place_node(comp)

            # Provenance
            _stamp_provenance(comp, {
                "tool": _TOOL_NAME,
                "source_pattern": _SOURCE_PATTERN,
                "reasoning": f"Imported Megascans asset '{asset_name}' from {usdc_path}",
            })

            geometry_nodes = [n.path() for n in sop_nodes]

            return {
                "status": "created",
                "component_path": comp.path(),
                "geometry_nodes": geometry_nodes,
                "material_reference": mat_ref_path,
                "export_path": export_path,
                "parms_missed": parms_missed,
            }

    except Exception as exc:
        warn_partial(exc)
        raise
