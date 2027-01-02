"""
Synapse USD Handler Mixin

Extracted from handlers.py -- contains USD/Solaris stage handlers and the
_usd_to_json utility for the SynapseHandler class.
"""

import logging
from ..core.errors import NodeNotFoundError
import time
from typing import Dict, List

try:
    import hou
    HOU_AVAILABLE = True
except ImportError:
    HOU_AVAILABLE = False

from ..core.aliases import resolve_param, resolve_param_with_default, USD_PARM_ALIASES
from ..core.parm_code import parm_code
from .node_placement import place_node
from . import deep_hands
from .handler_helpers import (
    _HOUDINI_UNAVAILABLE, _safe_node_name, _wire_display, _is_resolver_uri,
    _path_warnings,
)


_log = logging.getLogger(__name__)

_ARRAY_RETURN_LIMIT = 256
_ARRAY_SAMPLE = 16

# get_stage_info bounded-list caps (R-022). The aggregate counters and every
# *_total field are computed over the FULL stage traversal; only these returned
# lists are capped, and each carries its own omitted/truncated count.
_STAGE_UNASSIGNED_RETURN_CAP = 50
_STAGE_UNRESOLVED_RETURN_CAP = 20


def _bound_array(value):
    """Summarize a large array attribute instead of returning every element.

    9/30: 500,000 splat positions came back as 24 MB and pushed every later panel request past the model
    service's payload limit (HTTP 413). Small values return {} and pass through unchanged.
    """
    if not isinstance(value, list) or len(value) <= _ARRAY_RETURN_LIMIT:
        return {}
    out = {"value": value[:_ARRAY_SAMPLE], "length": len(value), "truncated": True,
           "note": ("Showing the first %d of %d elements. Ask for bounds, a count, or specific indices "
                    "instead of the full array." % (_ARRAY_SAMPLE, len(value)))}
    first = value[0]
    try:
        if isinstance(first, (int, float)) and not isinstance(first, bool):
            nums = [v for v in value if isinstance(v, (int, float)) and not isinstance(v, bool)]
            out["bounds"] = {"min": min(nums), "max": max(nums)}
        elif isinstance(first, list) and first and all(isinstance(c, (int, float)) for c in first):
            width = len(first)
            rows = [v for v in value if isinstance(v, list) and len(v) == width]
            out["bounds"] = {"min": [min(r[i] for r in rows) for i in range(width)],
                             "max": [max(r[i] for r in rows) for i in range(width)]}
    except (TypeError, ValueError):
        pass
    return out


def _usd_to_json(value):
    """Convert USD attribute values to JSON-safe types, preserving type info."""
    if value is None:
        return None
    # Scalars
    if isinstance(value, (bool, int, float, str)):
        return value

    # Type-aware conversion when pxr is available
    try:
        from pxr import Gf, Sdf, Vt

        # Integer vectors — preserve int type
        if isinstance(value, (Gf.Vec2i, Gf.Vec3i, Gf.Vec4i)):
            return [int(v) for v in value]

        # Float vectors
        if isinstance(value, (Gf.Vec2f, Gf.Vec3f, Gf.Vec4f,
                              Gf.Vec2d, Gf.Vec3d, Gf.Vec4d)):
            return [float(v) for v in value]

        # Quaternions — preserve named components
        if isinstance(value, (Gf.Quatf, Gf.Quatd, Gf.Quath)):
            img = value.GetImaginary()
            return {"r": float(value.GetReal()),
                    "i": float(img[0]), "j": float(img[1]), "k": float(img[2])}

        # Matrices
        if isinstance(value, (Gf.Matrix4d, Gf.Matrix4f)):
            return [[float(value[r][c]) for c in range(4)] for r in range(4)]

        if isinstance(value, (Gf.Matrix3d, Gf.Matrix3f)):
            return [[float(value[r][c]) for c in range(3)] for r in range(3)]

        # Asset paths — preserve URI semantics
        if isinstance(value, Sdf.AssetPath):
            return {"path": str(value.path), "resolved": str(value.resolvedPath)}

        # Vt arrays
        if isinstance(value, (Vt.StringArray, Vt.IntArray, Vt.FloatArray)):
            return list(value)

    except ImportError:
        pass

    # Fallback: matrix types via duck-typing (works without pxr)
    if hasattr(value, 'GetRow'):
        try:
            size = 4 if hasattr(value, 'IsIdentity') else 3
            return [[float(value[r][c]) for c in range(size)] for r in range(size)]
        except Exception:
            pass
    # Fallback: generic sequences (GfVec-like without pxr isinstance)
    if hasattr(value, '__len__') and hasattr(value, '__getitem__'):
        try:
            return [float(v) for v in value]
        except (TypeError, ValueError):
            return [_usd_to_json(v) for v in value]
    # Fallback: asset-path-like via duck-typing
    if hasattr(value, 'path'):
        return str(value.path)
    return str(value)


def _coerce_bool(value, default: bool = True) -> bool:
    """Coerce a value to bool, treating stringified false-tokens as False.

    Real booleans pass straight through. The strings 'false', '0', 'no',
    and 'off' (case-insensitive, whitespace-trimmed) -> False. Anything
    else falls back to Python truthiness. ``None`` returns ``default``.
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        if value.strip().lower() in ("false", "0", "no", "off", ""):
            return False
        return True
    return bool(value)


def _karma_visibility_pythonscript(
    prim_path: str,
    purpose: str = "default",
    kind: str = "component",
) -> str:
    """Return a pythonscript-LOP code string that authors purpose + kind.

    The emitted script runs inside Houdini (the ``pxr`` import lives inside
    the returned string, NOT at this call site, so this helper has no
    Houdini/pxr dependency and is unit-testable standalone).

    Behavior of the emitted script:
    - Resolves the target prim on the editable stage. When ``prim_path`` is
      "/" it falls back to ``stage.GetDefaultPrim()``.
    - Authors ``purpose`` ONLY if the purpose attribute has no authored value
      (non-clobbering — respects existing pipeline opinions).
    - Authors ``kind`` ONLY if the prim has no kind already set.

    Args:
        prim_path: USD prim path to author on ("/" -> default prim).
        purpose: USD purpose token (default "default").
        kind: USD model kind (default "component").

    Returns:
        Python source string suitable for a pythonscript LOP "python" parm.
    """
    return parm_code("\n".join([
        "from pxr import Usd, UsdGeom",
        "stage = hou.pwd().editableStage()",
        "_prim_path = ARGS['prim_path']",
        "if _prim_path == '/':",
        "    prim = stage.GetDefaultPrim()",
        "else:",
        "    prim = stage.GetPrimAtPath(_prim_path)",
        "if prim:",
        "    imageable = UsdGeom.Imageable(prim)",
        "    purpose_attr = imageable.GetPurposeAttr()",
        "    if not purpose_attr.HasAuthoredValue():",
        "        purpose_attr.Set(ARGS['purpose'])",
        "    model_api = Usd.ModelAPI(prim)",
        "    if not model_api.GetKind():",
        "        model_api.SetKind(ARGS['kind'])",
    ]), {"prim_path": prim_path, "purpose": purpose, "kind": kind})


# UsdGeomPrimvarsAPI authoring tables (set_usd_primvar).
# Friendly type token -> Sdf.ValueTypeNames attribute name. These are stable
# USD *schema* names (unlike the LOP-parm punycode encodings), so they are
# H22-safe. Array forms are derived by appending "Array".
_PRIMVAR_TYPE_MAP = {
    "float": "Float", "float2": "Float2", "float3": "Float3", "float4": "Float4",
    "double": "Double", "double2": "Double2", "double3": "Double3", "double4": "Double4",
    "half": "Half",
    "int": "Int", "int2": "Int2", "int3": "Int3", "int4": "Int4",
    "int64": "Int64", "uint": "UInt", "bool": "Bool",
    "string": "String", "token": "Token", "asset": "Asset",
    "color3f": "Color3f", "color4f": "Color4f",
    "color3h": "Color3h", "color4h": "Color4h",
    "color3d": "Color3d", "color4d": "Color4d",
    "normal3f": "Normal3f", "point3f": "Point3f", "vector3f": "Vector3f",
    "texcoord2f": "TexCoord2f", "texcoord3f": "TexCoord3f",
    "quatf": "Quatf", "matrix3d": "Matrix3d", "matrix4d": "Matrix4d",
    "frame4d": "Frame4d",
}

# UsdGeom interpolation tokens: lowercased input -> canonical token.
_PRIMVAR_INTERP = {
    "constant": "constant", "uniform": "uniform", "varying": "varying",
    "vertex": "vertex", "facevarying": "faceVarying",
}


def _resolve_primvar_type(type_token):
    """Map a friendly primvar type token to a Sdf.ValueTypeNames attribute name.

    Accepts an optional array suffix ("[]" or a trailing "array"/"Array") that
    selects the array-valued variant. Returns the Sdf.ValueTypeNames attribute
    name (e.g. "Color3f" or "Float3Array"), or None if the base type is unknown.
    Pure/host-side -- no pxr dependency; the emitted LOP code resolves the real
    Sdf.ValueTypeNames.<name> attribute at cook time.
    """
    if not type_token:
        return None
    t = str(type_token).strip()
    is_array = False
    if t.endswith("[]"):
        is_array = True
        t = t[:-2]
    elif t.lower().endswith("array"):
        is_array = True
        t = t[:-5]
    base = _PRIMVAR_TYPE_MAP.get(t.strip().lower())
    if base is None:
        return None
    return base + "Array" if is_array else base


class UsdHandlerMixin:
    """Mixin providing USD/Solaris stage handlers."""

    def _resolve_lop_node(self, node_path: str = None):
        """Resolve a LOP node from path or selection."""
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        if node_path:
            node, why = deep_hands.lookup(hou, node_path)
            if node is None:
                raise ValueError(why or (
                    f"Couldn't find a node at {node_path} -- "
                    "double-check the path exists"
                ))
            if not hasattr(node, 'stage'):
                raise ValueError(
                    f"The node at {node_path} isn't a LOP node -- "
                    "I need a Solaris/LOP node to access the USD stage"
                )
            return node

        # Search selection for a LOP node
        for n in hou.selectedNodes():
            if hasattr(n, 'stage'):
                return n

        raise ValueError(
            "Couldn't find a LOP node in your selection -- "
            "select one in the Solaris network or specify the node path"
        )

    def _handle_get_stage_info(self, payload: Dict) -> Dict:
        """Handle get_stage_info command.

        Aggregates are whole-stage facts (R-022): the traversal always visits
        every prim and counts there, so a light at prim 4,900 of 5,000 is found
        even when ``limit`` bounds the returned ``prims`` list to 10. Only the
        returned lists are bounded; each carries ``*_total`` / ``*_omitted`` /
        ``*_truncated`` fields, ``inspected_prim_count`` names the returned
        prefix length, and ``prim_count``/``prim_total`` are full-traversal
        totals -- never the prefix.
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        node_path = resolve_param(payload, "node", required=False)
        limit = int(resolve_param_with_default(payload, "limit", 500))

        from .main_thread import run_on_main

        def _on_main():
            if node_path:
                node = deep_hands.need(hou, node_path)
            else:
                # Try to find the current LOP network
                node = None
                for n in hou.selectedNodes():
                    if hasattr(n, 'stage'):
                        node = n
                        break
                if node is None:
                    # Nothing selected: the stage the artist is looking at.
                    shot = hou.node("/stage")
                    node = shot.displayNode() if hasattr(shot, "displayNode") else None

            if node is not None and not hasattr(node, "stage") and hasattr(node, "displayNode"):
                node = node.displayNode()    # a LOP network: what it shows
            if node is None or not hasattr(node, 'stage'):
                raise ValueError(
                    "No USD stage found -- select a LOP node or pass "
                    "a node path so I know which stage to look at"
                )

            stage = node.stage()
            if stage is None:
                raise ValueError(
                    "That node doesn't have an active USD stage yet -- "
                    "it may need to cook first, or check the LOP network is set up"
                )

            # Import USD types inside _on_main (only available in Houdini context)
            try:
                from pxr import UsdGeom, UsdLux, UsdShade
                _has_pxr = True
            except ImportError:
                _has_pxr = False

            cameras = []
            camera_total = 0
            lights = []
            light_total = 0
            renderable_prims = 0
            unassigned_material_prims = []
            unassigned_total = 0
            unresolved_references = []
            unresolved_total = 0
            prims = []
            prim_total = 0

            # Full traversal: aggregates are counted over the WHOLE stage, and
            # only the returned lists are bounded. The old code stopped at
            # `limit` prims, so every aggregate silently described the prefix
            # (a light at prim 4,900 of 5,000 was never seen).
            for prim in stage.Traverse():
                prim_total += 1
                path_str = str(prim.GetPath())
                type_name = str(prim.GetTypeName())
                if len(prims) < limit:
                    prims.append({"path": path_str, "type": type_name})

                if _has_pxr:
                    # Cameras
                    if prim.IsA(UsdGeom.Camera):
                        camera_total += 1
                        if len(cameras) < limit:
                            cameras.append(path_str)
                    # Lights -- check schema and fallback to type name
                    if prim.IsA(UsdLux.LightAPI) or "Light" in type_name:
                        light_total += 1
                        if len(lights) < limit:
                            lights.append(path_str)
                    # Renderable geometry
                    if prim.IsA(UsdGeom.Gprim):
                        renderable_prims += 1
                        # Check material binding
                        try:
                            binding_api = UsdShade.MaterialBindingAPI(prim)
                            mat, _ = binding_api.ComputeBoundMaterial()
                            if not mat:
                                unassigned_total += 1
                                if len(unassigned_material_prims) < _STAGE_UNASSIGNED_RETURN_CAP:
                                    unassigned_material_prims.append(path_str)
                        except Exception:
                            pass
                    # Unresolved references
                    try:
                        if prim.HasAuthoredReferences():
                            composer = prim.GetPrimStack()
                            for spec in composer:
                                for ref in spec.referenceList.prependedItems:
                                    if ref.assetPath:
                                        resolved = stage.ResolveIdentifierToEditTarget(
                                            ref.assetPath
                                        )
                                        if not resolved:
                                            unresolved_total += 1
                                            if len(unresolved_references) < _STAGE_UNRESOLVED_RETURN_CAP:
                                                unresolved_references.append({
                                                    "prim": path_str,
                                                    "asset": str(ref.assetPath),
                                                })
                    except Exception:
                        pass

            inspected = len(prims)
            unassigned_returned = len(unassigned_material_prims)
            unresolved_returned = len(unresolved_references)
            return {
                "node": node.path(),
                # Totals -- full traversal, never the inspected prefix.
                # `prim_count` keeps its old name for existing consumers; its
                # meaning is now the honest whole-stage total.
                "prim_count": prim_total,
                "prim_total": prim_total,
                "inspected_prim_count": inspected,
                "prims": prims,
                "limit": limit,
                "truncated": prim_total > inspected,
                "cameras": sorted(cameras),
                "cameras_total": camera_total,
                "cameras_omitted": camera_total - len(cameras),
                "cameras_truncated": camera_total > len(cameras),
                "lights": sorted(lights),
                "lights_total": light_total,
                "lights_omitted": light_total - len(lights),
                "lights_truncated": light_total > len(lights),
                "renderable_prims": renderable_prims,
                "unassigned_material_prims": sorted(unassigned_material_prims),
                "unassigned_material_prims_total": unassigned_total,
                "unassigned_material_prims_omitted": unassigned_total - unassigned_returned,
                "unassigned_material_prims_truncated": unassigned_total > unassigned_returned,
                "unresolved_references": unresolved_references,
                "unresolved_references_total": unresolved_total,
                "unresolved_references_omitted": unresolved_total - unresolved_returned,
                "unresolved_references_truncated": unresolved_total > unresolved_returned,
            }

        return run_on_main(_on_main, label="usd:_handle_get_stage_info")

    def _handle_get_usd_attribute(self, payload: Dict) -> Dict:
        """Handle get_usd_attribute command -- read a USD attribute from a prim."""
        node_path_arg = resolve_param(payload, "node", required=False)
        prim_path = resolve_param(payload, "prim_path")
        attr_name = resolve_param(payload, "usd_attribute")

        from .main_thread import run_on_main

        def _on_main():
            node = self._resolve_lop_node(node_path_arg)

            stage = node.stage()
            if stage is None:
                raise ValueError(
                    "That node doesn't have an active USD stage yet -- "
                    "it may need to cook first, or check the LOP network is set up"
                )

            prim = stage.GetPrimAtPath(prim_path)
            if not prim.IsValid():
                raise ValueError(
                    f"Couldn't find a prim at {prim_path} -- "
                    "double-check the path on the USD stage"
                )

            attr = prim.GetAttribute(attr_name)
            if attr.IsValid():
                # Read at the CURRENT FRAME, not USD's default time. LOPs often
                # author time samples (Configure Primitive writes visibility as a
                # sample at the current frame), and attr.Get() at default time then
                # returns the fallback: 10/1 bench, the collider read 'inherited'
                # at every node while it was invisible at frame 1, and the model
                # spent 145 s "fixing" a correct build. An unsampled attribute
                # reads the same either way.
                frame_fn = getattr(hou, "frame", None)
                frame = float(frame_fn()) if callable(frame_fn) else None
                raw = attr.Get(frame) if frame is not None else attr.Get()
                value = _usd_to_json(raw)
                result = {
                    "node": node.path(),
                    "prim_path": prim_path,
                    "attribute": attr_name,
                    "value": value,
                    "type_name": str(attr.GetTypeName()),
                    "property_kind": "attribute",
                }
                result.update(_bound_array(value))
                from ..core import lens
                mm = lens.millimetres(prim, attr_name, value, frame)
                if mm is not None and mm != value:
                    result["millimetres"] = mm
                    result["note"] = f"USD stores a lens in tenths of a scene unit. This is {mm:g} mm."
                return result

            # Not an attribute -- fall back to a USD relationship before we can
            # honestly say the property is missing. karma/husk (and stock
            # UsdRender/UsdLux) author several properties as relationships, not
            # attributes -- camera, products, orderedVars, husk:orderedImageFilters,
            # light:filters, the collection:* includes/excludes, proxyPrim.
            # GetAttribute returns an invalid handle for those (N-3 seam test:
            # GetAttribute('light:filters').IsValid() is False even with a
            # populated target). (N-3 / W.5-H22-karmarels)
            rel = prim.GetRelationship(attr_name)
            if rel.IsValid():
                targets = [str(t) for t in rel.GetTargets()]
                return {
                    "node": node.path(),
                    "prim_path": prim_path,
                    "attribute": attr_name,
                    "value": targets,
                    "type_name": "relationship",
                    "property_kind": "relationship",
                }

            # Neither an attribute nor a relationship -- list BOTH so the hint
            # can name the relationship the caller actually asked for. The old
            # attribute-only hint actively implied migrated relationships don't
            # exist (N-3 finding: the line-368 hint could never list them).
            attrs = [a.GetName() for a in prim.GetAttributes()][:30]
            rels = [r.GetName() for r in prim.GetRelationships()][:30]
            hint = f"Available attributes: {', '.join(attrs)}"
            if rels:
                hint += f". Available relationships: {', '.join(rels)}"
            raise ValueError(
                f"That property name didn't match ('{attr_name}') on {prim_path}. "
                f"{hint}"
            )

        return run_on_main(_on_main, label="usd:_handle_get_usd_attribute")

    def _handle_set_usd_attribute(self, payload: Dict) -> Dict:
        """Handle set_usd_attribute command -- set a USD attribute via Python LOP."""
        node_path_arg = resolve_param(payload, "node", required=False)
        prim_path = resolve_param(payload, "prim_path")
        attr_name = resolve_param(payload, "usd_attribute")
        value = resolve_param(payload, "value")
        set_display = _coerce_bool(
            resolve_param(payload, "set_display", required=False), default=True
        )

        from .main_thread import run_on_main

        def _on_main():
            node = self._resolve_lop_node(node_path_arg)

            with hou.undos.group("SYNAPSE: set_usd_attribute"):
                parent = node.parent()
                safe_name = f"set_{_safe_node_name(attr_name, fallback='attr')}"
                py_lop = parent.createNode("pythonscript", safe_name)
                py_lop.setInput(0, node)
                place_node(py_lop)

                code = parm_code(
                    "from pxr import Sdf\n"
                    "stage = hou.pwd().editableStage()\n"
                    "prim = stage.GetPrimAtPath(ARGS['prim_path'])\n"
                    "if not prim: raise ValueError('No prim at ' + ARGS['prim_path'])\n"
                    "if prim:\n"
                    "    attr = prim.GetAttribute(ARGS['attr_name'])\n"
                    "    if attr:\n"
                    "        attr.Set(ARGS['value'])\n"
                    # Relationship fallback (N-3 / W.5-H22-karmarels): karma/husk
                    # migrated several string properties to USD relationships,
                    # which GetAttribute cannot see, so `if attr:` above silently
                    # no-ops on them. Author via SetTargets when the relationship
                    # already exists (schema-defined or authored); only
                    # CreateRelationship when the value is unambiguously a list of
                    # prim paths, so a scalar set on an unknown name stays the
                    # same no-op it was before this change.
                    "    else:\n"
                    "        rel = prim.GetRelationship(ARGS['attr_name'])\n"
                    "        _v = ARGS['value']\n"
                    "        if rel:\n"
                    "            _t = _v if isinstance(_v, (list, tuple)) else [_v]\n"
                    "            rel.SetTargets([Sdf.Path(str(x)) for x in _t])\n"
                    "        elif isinstance(_v, (list, tuple)) and _v and all(\n"
                    "                isinstance(x, str) and x.startswith('/') for x in _v):\n"
                    "            rel = prim.CreateRelationship(ARGS['attr_name'])\n"
                    "            rel.SetTargets([Sdf.Path(str(x)) for x in _v])\n",
                    {"prim_path": prim_path, "attr_name": attr_name, "value": value},
                )
                py_lop.parm("python").set(code)

                # Cook and verify -- catch errors now instead of silent cook-time failure
                try:
                    py_lop.cook(force=True)
                except hou.OperationFailed as e:
                    error_msg = str(e)
                    return {
                        "created_node": py_lop.path(),
                        "prim_path": prim_path,
                        "cook_error": (
                            f"The node was created but hit a snag when cooking -- {error_msg}. "
                            "The pythonscript node is still in the network so you can inspect it. "
                            "Check that the prim path exists and the attribute types match."
                        ),
                    }

                result = {
                    "created_node": py_lop.path(),
                    "prim_path": prim_path,
                    "attribute": attr_name,
                    "value": value,
                }
                result.update(_wire_display(py_lop, node, set_display))
                from ..core import lens
                if attr_name in lens.NAMES:
                    made = py_lop.stage()
                    mm = lens.millimetres(made.GetPrimAtPath(prim_path), attr_name, value) if made is not None else None
                    if mm is not None and mm != value:
                        result["millimetres"] = mm
                        result["note"] = (f"USD stores a lens in tenths of a scene unit. {value:g} here is {mm:g} mm. "
                                          f"For {value:g} mm set {lens.stored(made.GetPrimAtPath(prim_path), value):g}, or the camera node's own setting, which is in mm.")
                if isinstance(value, (list, tuple)):
                    result["advisory"] = (
                        f"The value is a {type(value).__name__} with {len(value)} elements. "
                        "If the USD attribute expects a specific type (like GfVec3f), "
                        "you may need to use execute_python with explicit type construction."
                    )
                return result

        return run_on_main(_on_main, label="usd:_handle_set_usd_attribute")

    def _handle_set_usd_primvar(self, payload: Dict) -> Dict:
        """Handle set_usd_primvar -- author a UsdGeom primvar via a Python LOP.

        Mirrors set_usd_attribute (pythonscript LOP + editableStage) but uses
        ``UsdGeom.PrimvarsAPI(prim).CreatePrimvar(name, Sdf.ValueTypeNames.<T>,
        interpolation).Set(value)`` so it carries the interpolation token (and
        optional elementSize / indices) that a raw attribute write can't.
        ``UsdGeom.PrimvarsAPI.CreatePrimvar`` is verified live on H21.0.671.
        """
        node_path_arg = resolve_param(payload, "node", required=False)
        prim_path = resolve_param(payload, "prim_path")
        primvar_name = resolve_param(payload, "primvar_name")
        type_token = resolve_param(payload, "type")
        interp_arg = resolve_param_with_default(payload, "interpolation", "constant")
        value = resolve_param(payload, "value")
        element_size = resolve_param(payload, "element_size", required=False)
        indices = resolve_param(payload, "indices", required=False)
        set_display = _coerce_bool(
            resolve_param(payload, "set_display", required=False), default=True
        )

        # Validate type + interpolation host-side -- fail fast with a helpful
        # message instead of leaving a junk pythonscript node behind.
        type_name = _resolve_primvar_type(type_token)
        if type_name is None:
            return {
                "error": (
                    f"Unsupported primvar type {type_token!r}. Supported base types: "
                    + ", ".join(sorted(_PRIMVAR_TYPE_MAP))
                    + " -- append '[]' for the array form (e.g. 'float3[]')."
                ),
            }
        interpolation = _PRIMVAR_INTERP.get(str(interp_arg).strip().lower())
        if interpolation is None:
            return {
                "error": (
                    f"Unsupported interpolation {interp_arg!r}. Use one of: "
                    "constant, uniform, varying, vertex, faceVarying."
                ),
            }

        from .main_thread import run_on_main

        def _on_main():
            node = self._resolve_lop_node(node_path_arg)

            with hou.undos.group("SYNAPSE: set_usd_primvar"):
                parent = node.parent()
                safe_name = f"primvar_{_safe_node_name(primvar_name, fallback='pv')}"
                py_lop = parent.createNode("pythonscript", safe_name)
                py_lop.setInput(0, node)
                place_node(py_lop)

                # type_name is a value of _PRIMVAR_TYPE_MAP (a fixed table),
                # so it may name the Sdf attribute in the template itself.
                lines = [
                    "from pxr import Sdf, UsdGeom, Vt",
                    "stage = hou.pwd().editableStage()",
                    "prim = stage.GetPrimAtPath(ARGS['prim_path'])",
                    "if not prim: raise ValueError('No prim at ' + ARGS['prim_path'])",
                    "if prim:",
                    (
                        "    pv = UsdGeom.PrimvarsAPI(prim).CreatePrimvar("
                        f"ARGS['name'], Sdf.ValueTypeNames.{type_name}, "
                        "ARGS['interpolation'])"
                    ),
                    "    pv.Set(ARGS['value'])",
                ]
                if element_size is not None:
                    lines.append("    pv.SetElementSize(ARGS['element_size'])")
                if indices is not None:
                    lines.append("    pv.SetIndices(Vt.IntArray(ARGS['indices']))")
                py_lop.parm("python").set(parm_code("\n".join(lines), {
                    "prim_path": prim_path, "name": primvar_name,
                    "interpolation": interpolation, "value": value,
                    "element_size": None if element_size is None else int(element_size),
                    "indices": None if indices is None else [int(i) for i in indices],
                }))

                # Cook and verify -- catch errors now instead of silent cook-time failure
                try:
                    py_lop.cook(force=True)
                except hou.OperationFailed as e:
                    error_msg = str(e)
                    return {
                        "created_node": py_lop.path(),
                        "prim_path": prim_path,
                        "cook_error": (
                            f"The node was created but hit a snag when cooking -- {error_msg}. "
                            "The pythonscript node is still in the network so you can inspect it. "
                            "Check that the prim path exists and the primvar type/interpolation "
                            "match the value's shape."
                        ),
                    }

                result = {
                    "created_node": py_lop.path(),
                    "prim_path": prim_path,
                    "primvar_name": primvar_name,
                    "type": type_name,
                    "interpolation": interpolation,
                    "value": value,
                }
                if element_size is not None:
                    result["element_size"] = int(element_size)
                if indices is not None:
                    result["indices"] = [int(i) for i in indices]
                result.update(_wire_display(py_lop, node, set_display))
                if isinstance(value, (list, tuple)):
                    result["advisory"] = (
                        f"The value is a {type(value).__name__} with {len(value)} elements. "
                        "For non-constant interpolation the type should usually be an array form "
                        "(e.g. 'float3[]') with one value per element."
                    )
                return result

        return run_on_main(_on_main, label="usd:_handle_set_usd_primvar")

    def _handle_create_usd_prim(self, payload: Dict) -> Dict:
        """Handle create_usd_prim command -- define a USD prim via Python LOP."""
        node_path_arg = resolve_param(payload, "node", required=False)
        prim_path = resolve_param(payload, "prim_path")
        prim_type = resolve_param_with_default(payload, "prim_type", "Xform")
        set_display = _coerce_bool(
            resolve_param(payload, "set_display", required=False), default=True
        )

        from .main_thread import run_on_main

        def _on_main():
            node = self._resolve_lop_node(node_path_arg)

            with hou.undos.group("SYNAPSE: create_usd_prim"):
                parent = node.parent()
                safe_name = _safe_node_name(prim_path.rstrip("/").rsplit("/", 1)[-1], fallback="prim")
                py_lop = parent.createNode("pythonscript", f"create_{safe_name}")
                py_lop.setInput(0, node)
                place_node(py_lop)

                code = parm_code(
                    "stage = hou.pwd().editableStage()\n"
                    "stage.DefinePrim(ARGS['prim_path'], ARGS['prim_type'])\n",
                    {"prim_path": prim_path, "prim_type": prim_type},
                )
                py_lop.parm("python").set(code)

                # Cook and verify -- catch errors now instead of silent cook-time failure
                try:
                    py_lop.cook(force=True)
                except hou.OperationFailed as e:
                    error_msg = str(e)
                    return {
                        "created_node": py_lop.path(),
                        "prim_path": prim_path,
                        "cook_error": (
                            f"The node was created but hit a snag when cooking -- {error_msg}. "
                            "The pythonscript node is still in the network so you can inspect it. "
                            "Check that the prim path exists and the attribute types match."
                        ),
                    }

                return {
                    "created_node": py_lop.path(),
                    "prim_path": prim_path,
                    "prim_type": prim_type,
                    **_wire_display(py_lop, node, set_display),
                }

        return run_on_main(_on_main, label="usd:_handle_create_usd_prim")

    def _handle_modify_usd_prim(self, payload: Dict) -> Dict:
        """Handle modify_usd_prim command -- set metadata/properties on a prim."""
        node_path_arg = resolve_param(payload, "node", required=False)
        prim_path = resolve_param(payload, "prim_path")

        # Collect optional modifications
        kind = resolve_param(payload, "kind", required=False)
        purpose = resolve_param(payload, "purpose", required=False)
        active = resolve_param(payload, "active", required=False)
        instanceable = resolve_param(payload, "instanceable", required=False)
        set_display = _coerce_bool(
            resolve_param(payload, "set_display", required=False), default=True
        )

        # Validate before touching hou.*
        mods = {}
        if kind is not None:
            mods["kind"] = kind
        if purpose is not None:
            mods["purpose"] = purpose
        if active is not None:
            # A real bool before it reaches the generated Python below; the
            # string "false" reads as False, as for set_display.
            active = _coerce_bool(active)
            mods["active"] = active
        if instanceable is not None:
            mods["instanceable"] = bool(instanceable)

        if not mods:
            raise ValueError(
                "No changes specified -- pass at least one of: "
                "kind, purpose, active, or instanceable"
            )

        from .main_thread import run_on_main

        def _on_main():
            node = self._resolve_lop_node(node_path_arg)

            with hou.undos.group("SYNAPSE: modify_usd_prim"):
                parent = node.parent()
                safe_name = _safe_node_name(prim_path.rstrip("/").rsplit("/", 1)[-1], fallback="prim")
                py_lop = parent.createNode("pythonscript", f"modify_{safe_name}")
                py_lop.setInput(0, node)
                place_node(py_lop)

                lines = [
                    "from pxr import Usd, UsdGeom, Sdf, Kind",
                    "stage = hou.pwd().editableStage()",
                    "prim = stage.GetPrimAtPath(ARGS['prim_path'])",
                    "if not prim: raise ValueError('No prim at ' + ARGS['prim_path'])",
                    "if prim:",
                    "    if ARGS['kind'] is not None:",
                    "        Usd.ModelAPI(prim).SetKind(ARGS['kind'])",
                    "    if ARGS['purpose'] is not None:",
                    "        UsdGeom.Imageable(prim).GetPurposeAttr().Set(ARGS['purpose'])",
                    "    if ARGS['active'] is not None:",
                    "        prim.SetActive(ARGS['active'])",
                    "    if ARGS['instanceable'] is not None:",
                    "        prim.SetInstanceable(ARGS['instanceable'])",
                ]

                code = parm_code("\n".join(lines), {
                    "prim_path": prim_path, "kind": kind, "purpose": purpose,
                    "active": None if active is None else bool(active),
                    "instanceable": None if instanceable is None else bool(instanceable),
                })
                py_lop.parm("python").set(code)

                # Cook and verify -- catch errors now instead of silent cook-time failure
                try:
                    py_lop.cook(force=True)
                except hou.OperationFailed as e:
                    error_msg = str(e)
                    return {
                        "created_node": py_lop.path(),
                        "prim_path": prim_path,
                        "cook_error": (
                            f"The node was created but hit a snag when cooking -- {error_msg}. "
                            "The pythonscript node is still in the network so you can inspect it. "
                            "Check that the prim path and modifications are valid."
                        ),
                    }

                return {
                    "created_node": py_lop.path(),
                    "prim_path": prim_path,
                    "modifications": mods,
                    **_wire_display(py_lop, node, set_display),
                }

        return run_on_main(_on_main, label="usd:_handle_modify_usd_prim")

    def _handle_reference_usd(self, payload: Dict) -> Dict:
        """Import a USD file into the stage via reference, payload, or sublayer.

        Modes:
        - 'reference': Standard USD reference composition (default)
        - 'payload': Deferred-load reference — asset loads only when activated.
          Preferred for heavy assets in large scenes.
        - 'sublayer': Layer stacking — all prims merged into the stage.
          Most reliable for Karma rendering visibility.

        Note: For Karma render scenes, 'sublayer' is the most reliable import
        method. 'reference' and 'payload' may require explicit purpose/kind
        metadata on the imported prims for Karma visibility.
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        file_path = resolve_param(payload, "file")
        prim_path = resolve_param_with_default(payload, "prim_path", "/")
        mode = resolve_param_with_default(payload, "mode", "reference")
        parent = resolve_param_with_default(payload, "parent", "/stage")

        # Karma visibility metadata (BL-008): for reference/payload modes,
        # non-clobberingly author purpose + kind so the asset renders in Karma.
        karma_visible = _coerce_bool(
            resolve_param(payload, "karma_visible", required=False), default=True
        )
        purpose = resolve_param_with_default(payload, "purpose", "default")
        kind = resolve_param_with_default(payload, "kind", "component")
        set_display = _coerce_bool(
            resolve_param(payload, "set_display", required=False), default=True
        )

        # Validate mode before touching hou.*
        if mode not in ("sublayer", "reference", "payload"):
            raise ValueError(
                f"'{mode}' isn't a recognized import mode -- "
                "use 'reference', 'payload', or 'sublayer'"
            )

        from .main_thread import run_on_main

        def _on_main():
            parent_node = hou.node(parent)
            if parent_node is None:
                raise ValueError(
                    f"Couldn't find the parent node at {parent} -- "
                    "verify this path exists (default is /stage)"
                )

            # Validate file path exists (catch missing assets early). M2-D:
            # resolver URIs (asset:/shot:...) pass through -- os.path.isfile
            # can't see through ArResolver, so rejecting them walled out
            # resolver-based studios.
            import os as _os
            if (not file_path.startswith(("$", "op:"))
                    and not _is_resolver_uri(file_path)
                    and not _os.path.isfile(file_path)):
                raise ValueError(
                    f"Couldn't find the file at '{file_path}' -- "
                    "double-check the path exists. If you're using a Houdini "
                    "variable like $HIP or $HFS, make sure it's set correctly."
                )

            with hou.undos.group("SYNAPSE: reference_usd"):
                # Resolve the chain anchor BEFORE createNode so kids[-1] can
                # never be the new node itself (solaris_compose_tools idiom).
                _kids = parent_node.children()
                chain_anchor = (
                    parent_node.displayNode()
                    if hasattr(parent_node, "displayNode") else None
                )
                if chain_anchor is None and _kids:
                    chain_anchor = _kids[-1]

                if mode == "sublayer":
                    node = parent_node.createNode("sublayer", "sublayer_import")
                    node.parm("filepath1").set(file_path)
                else:
                    # Both 'reference' and 'payload' use the reference LOP node
                    node = parent_node.createNode("reference", "ref_import")
                    node.parm("filepath1").set(file_path)
                    if prim_path != "/":
                        node.parm("primpath").set(prim_path)

                    # Set reference type: payload uses deferred loading
                    if mode == "payload":
                        reftype_parm = node.parm("reftype")
                        if reftype_parm is not None:
                            reftype_parm.set("payload")

                # Join the existing chain -- an unwired import is an island
                # the viewport/Karma/export never see (M2-A).
                if chain_anchor is not None:
                    node.setInput(0, chain_anchor)
                    place_node(node)
                _tip = node

                # R-008 truth contract: an import that composes nothing at the
                # requested prim path must not report success. Cook the
                # reference, then read the REFERENCED FILE back -- the LOP
                # creates its destination prim when absent (createprims
                # defaults to Create), so a valid prim on the cooked stage is
                # not evidence. Sublayer mode merges a whole layer and has no
                # single source prim to verify; prim_path "/" verifies the
                # file's default prim.
                reference_verified = False
                if mode in ("reference", "payload"):
                    try:
                        node.cook(force=True)
                    except hou.OperationFailed as e:
                        return {
                            "node": node.path(),
                            "file": file_path,
                            "mode": mode,
                            "prim_path": prim_path,
                            "cook_error": (
                                "The reference node was created but hit a snag "
                                f"when cooking -- {e}. The node is still in the "
                                "network so you can inspect it. Check that the "
                                "file exists and the requested prim path is valid."
                            ),
                        }
                    verify_error = self._verify_reference_cooked(
                        node, prim_path, file_path
                    )
                    if verify_error:
                        return {
                            "node": node.path(),
                            "file": file_path,
                            "mode": mode,
                            "prim_path": prim_path,
                            "verify_error": (
                                "The node cooked but readback failed -- "
                                f"{verify_error}"
                            ),
                        }
                    reference_verified = True

                result = {
                    "node": node.path(),
                    "file": file_path,
                    "mode": mode,
                    "prim_path": prim_path,
                }
                # M2-D truth contract: a passthrough is never a claimed
                # verification -- say so when the existence gate was skipped.
                if _is_resolver_uri(file_path):
                    result["path_policy"] = (
                        "resolver URI passed through unverified -- existence "
                        "not checked (no ArResolver probe on this path)"
                    )
                pw = _path_warnings(file_path, context="reference/sublayer filepath1")
                if pw:
                    result["path_warnings"] = pw
                if reference_verified:
                    result["verified"] = True

                if mode in ("reference", "payload"):
                    if karma_visible:
                        # BL-008: author purpose/kind non-clobberingly downstream
                        # of the reference LOP so the asset renders in Karma.
                        # NOTE: created on parent_node (=/stage), wired off the
                        # just-created reference LOP -- NOT node.parent().
                        kv_lop = parent_node.createNode(
                            "pythonscript", "karma_visibility"
                        )
                        kv_lop.setInput(0, node)
                        place_node(kv_lop)
                        kv_lop.parm("python").set(
                            _karma_visibility_pythonscript(prim_path, purpose, kind)
                        )
                        try:
                            kv_lop.cook(force=True)
                            result["karma_visibility"] = {
                                "node": kv_lop.path(),
                                "purpose": purpose,
                                "kind": kind,
                                "policy": "non-clobbering",
                            }
                            _tip = kv_lop
                        except hou.OperationFailed as e:
                            # Soft failure -- the reference still imported.
                            result["karma_visibility_error"] = (
                                "The reference imported, but authoring Karma "
                                f"visibility metadata hit a snag -- {e}. The "
                                "pythonscript node is still in the network so you "
                                "can inspect it. The asset may need purpose/kind "
                                "set manually for Karma to render it."
                            )
                    else:
                        # karma_visible disabled -- keep the legacy advisory.
                        result["advisory"] = (
                            "For Karma rendering, 'sublayer' is the most reliable "
                            "import mode. If this asset isn't visible in renders, "
                            "try switching to mode='sublayer' or ensure the imported "
                            "prims have purpose='default' and kind='component' "
                            "metadata."
                        )

                result.update(_wire_display(_tip, chain_anchor, set_display))
                return result

        from ..core.timeouts import timeout_for
        # TIMEOUT OWNERSHIP (F6, crucible item-3 note): the 30s budget is
        # OWNED by core/timeouts.py SLOW_COMMANDS["reference_usd"] -- this
        # marshal reads it from that table, and the MCP transport budgets the
        # same value via timeout_for, so the two layers agree. The raise from
        # the 10s default to 30s therefore does NOT open a new "transport
        # reports failure while the op still runs" window (the F5 zombie
        # class): both layers fire at the same boundary, and on marshal
        # timeout run_on_main's C4 abandoned flag no-ops the payload when it
        # eventually wakes.
        return run_on_main(
            _on_main,
            timeout=timeout_for("reference_usd"),
            label="usd:_handle_reference_usd",
        )

    def _handle_query_prims(self, payload: Dict) -> Dict:
        """Query USD stage prims with filtering by type, purpose, name pattern.

        Walks the stage hierarchy from a root path and returns matching prims
        with their types, paths, and metadata. Useful for discovering what's on
        the stage before making changes.
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        node_path_arg = resolve_param(payload, "node", required=False)
        root_path = resolve_param_with_default(payload, "root_path", "/")
        prim_type = resolve_param(payload, "prim_type", required=False)
        purpose = resolve_param(payload, "purpose", required=False)
        name_pattern = resolve_param(payload, "name_pattern", required=False)
        max_depth = int(resolve_param_with_default(payload, "max_depth", 10))
        limit = int(resolve_param_with_default(payload, "limit", 100))

        from .main_thread import run_on_main

        def _on_main():
            node = self._resolve_lop_node(node_path_arg)  # type: ignore[attr-defined]

            stage = node.stage()
            if stage is None:
                raise ValueError(
                    "That node doesn't have an active USD stage yet -- "
                    "it may need to cook first, or check the LOP network is set up"
                )

            root_prim = stage.GetPrimAtPath(root_path)
            if not root_prim.IsValid():
                raise ValueError(
                    f"Couldn't find a prim at {root_path} -- "
                    "double-check the path on the USD stage"
                )

            from pxr import Usd, UsdGeom

            import re
            name_re = None
            if name_pattern:
                try:
                    name_re = re.compile(name_pattern, re.IGNORECASE)
                except re.error:
                    name_re = None  # fall back to substring match

            results = []
            # F6 (2026-08-14): bound the walk by VISITS, not only by results.
            # With filters rejecting almost every prim, a limit=10 query over a
            # 100k-prim stage visited all 100k prims on Houdini's MAIN thread --
            # the results cap never fired and the UI froze for the whole
            # traversal. Any cap is a trade-off: 25k visits is generous for a
            # discoverability query but bounded enough that a hostile stage
            # can't pin the main thread indefinitely. The "truncated" flag
            # below now covers both caps, so callers can tell the answer is
            # partial rather than empty.
            _MAX_WALK_VISITS = 25000
            visits = [0]

            def _walk(prim, depth):
                if (
                    depth > max_depth
                    or len(results) >= limit
                    or visits[0] >= _MAX_WALK_VISITS
                ):
                    return
                visits[0] += 1

                prim_type_name = prim.GetTypeName()

                # Apply type filter
                if prim_type:
                    if prim_type_name.lower() != prim_type.lower():
                        for child in prim.GetChildren():
                            _walk(child, depth + 1)
                        return

                # Apply purpose filter
                if purpose:
                    imageable = UsdGeom.Imageable(prim)
                    if imageable:
                        prim_purpose = imageable.ComputePurpose()
                        if prim_purpose != purpose:
                            for child in prim.GetChildren():
                                _walk(child, depth + 1)
                            return

                # Apply name filter
                if name_pattern:
                    prim_name = prim.GetName()
                    if name_re:
                        if not name_re.search(prim_name):
                            for child in prim.GetChildren():
                                _walk(child, depth + 1)
                            return
                    elif name_pattern.lower() not in prim_name.lower():
                        for child in prim.GetChildren():
                            _walk(child, depth + 1)
                        return

                # Prim passes all filters
                entry = {
                    "path": str(prim.GetPath()),
                    "type": prim_type_name,
                    "name": prim.GetName(),
                }

                kind = Usd.ModelAPI(prim).GetKind()
                if kind:
                    entry["kind"] = str(kind)

                imageable = UsdGeom.Imageable(prim)
                if imageable:
                    p = imageable.ComputePurpose()
                    if p:
                        entry["purpose"] = str(p)
                    vis = imageable.ComputeVisibility()
                    if vis:
                        entry["visibility"] = str(vis)

                entry["active"] = prim.IsActive()
                results.append(entry)

                for child in prim.GetChildren():
                    _walk(child, depth + 1)

            _walk(root_prim, 0)

            return {
                "root_path": root_path,
                "prim_count": len(results),
                "prims": results,
                # Either cap means the answer is partial: the results limit,
                # or the F6 visit bound (the filter-rejects-everything case).
                "truncated": len(results) >= limit or visits[0] >= _MAX_WALK_VISITS,
            }

        return run_on_main(_on_main, label="usd:_handle_query_prims")

    def _handle_manage_variant_set(self, payload: Dict) -> Dict:
        """Manage USD variant sets: create, list, or select variants.

        Actions:
        - 'list':   List variant sets and their variants on a prim.
        - 'create': Create a new variant set and/or add variants to it.
        - 'select': Set the active variant selection on an existing set.

        For 'create', pass variant_set and variants (list of names).
        For 'select', pass variant_set and variant (single name).
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        node_path_arg = resolve_param(payload, "node", required=False)
        prim_path = resolve_param(payload, "prim_path")
        action = resolve_param_with_default(payload, "action", "list")

        if action not in ("list", "create", "select"):
            raise ValueError(
                f"'{action}' isn't a recognized action -- "
                "use 'list', 'create', or 'select'"
            )

        variant_set_name = resolve_param(payload, "variant_set", required=(action != "list"))
        variants = resolve_param(payload, "variants", required=False)
        variant = resolve_param(payload, "variant", required=False)
        set_display = _coerce_bool(
            resolve_param(payload, "set_display", required=False), default=True
        )

        from .main_thread import run_on_main

        def _on_main():
            node = self._resolve_lop_node(node_path_arg)  # type: ignore[attr-defined]

            if action == "list":
                stage = node.stage()
                if stage is None:
                    raise ValueError(
                        "That node doesn't have an active USD stage yet -- "
                        "it may need to cook first"
                    )
                prim = stage.GetPrimAtPath(prim_path)
                if not prim.IsValid():
                    raise ValueError(
                        f"Couldn't find a prim at {prim_path} -- "
                        "double-check the path on the USD stage"
                    )
                vsets = prim.GetVariantSets()
                set_names = vsets.GetNames()
                result_sets = []
                for sn in set_names:
                    vs = vsets.GetVariantSet(sn)
                    result_sets.append({
                        "name": sn,
                        "variants": vs.GetVariantNames(),
                        "selection": vs.GetVariantSelection(),
                    })
                return {
                    "prim_path": prim_path,
                    "variant_sets": result_sets,
                    "count": len(result_sets),
                }

            elif action == "create":
                if not variants or not isinstance(variants, list):
                    raise ValueError(
                        "For 'create' action, pass 'variants' as a list of "
                        "variant names (e.g. ['red', 'blue', 'green'])"
                    )
                with hou.undos.group("SYNAPSE: manage_variant_set"):
                    parent = node.parent()
                    safe_name = _safe_node_name(variant_set_name, fallback="vset")
                    py_lop = parent.createNode("pythonscript", f"vset_{safe_name}")
                    py_lop.setInput(0, node)
                    place_node(py_lop)

                    lines = [
                        "from pxr import Usd, Sdf",
                        "stage = hou.pwd().editableStage()",
                        "prim = stage.GetPrimAtPath(ARGS['prim_path'])",
                        "if not prim: raise ValueError('No prim at ' + ARGS['prim_path'])",
                        "if prim:",
                        "    vset = prim.GetVariantSets().AddVariantSet(ARGS['variant_set'])",
                        "    for _name in ARGS['variants']:",
                        "        vset.AddVariant(_name)",
                        # Select the first variant by default
                        "    if ARGS['variants']:",
                        "        vset.SetVariantSelection(ARGS['variants'][0])",
                    ]

                    code = parm_code("\n".join(lines), {
                        "prim_path": prim_path, "variant_set": variant_set_name,
                        "variants": list(variants)})
                    py_lop.parm("python").set(code)

                    # Cook and verify -- catch errors now instead of silent cook-time failure
                    try:
                        py_lop.cook(force=True)
                    except hou.OperationFailed as e:
                        error_msg = str(e)
                        return {
                            "node": py_lop.path(),
                            "prim_path": prim_path,
                            "cook_error": (
                                f"The node was created but hit a snag when cooking -- {error_msg}. "
                                "The pythonscript node is still in the network so you can inspect it. "
                                "Check that the prim path exists and the variant set is valid."
                            ),
                        }

                    return {
                        "node": py_lop.path(),
                        "prim_path": prim_path,
                        "variant_set": variant_set_name,
                        "variants": variants,
                        "default_selection": variants[0] if variants else None,
                        **_wire_display(py_lop, node, set_display),
                    }

            else:  # select
                if not variant:
                    raise ValueError(
                        "For 'select' action, pass 'variant' with the name "
                        "to select (e.g. 'red')"
                    )
                # R-008: select was the only mutating branch in this handler
                # outside an undo group -- wrap it like the create branch so one
                # artist Ctrl+Z reverses the selection node.
                with hou.undos.group("SYNAPSE: manage_variant_set"):
                    parent = node.parent()
                    safe_name = _safe_node_name(variant_set_name, fallback="vset")
                    py_lop = parent.createNode("pythonscript", f"vsel_{safe_name}")
                    py_lop.setInput(0, node)
                    place_node(py_lop)

                    # The embedded script skips a missing prim/set/variant
                    # silently -- an unguarded GetVariantSet on a missing set is
                    # a cook-time exception, not a verified outcome. The
                    # readback below supplies the truth (R-008 truth contract).
                    code = parm_code("\n".join([
                        "from pxr import Usd",
                        "stage = hou.pwd().editableStage()",
                        "prim = stage.GetPrimAtPath(ARGS['prim_path'])",
                        "if prim:",
                        "    vsets = prim.GetVariantSets()",
                        "    if ARGS['variant_set'] in vsets.GetNames():",
                        "        vset = vsets.GetVariantSet(ARGS['variant_set'])",
                        "        if ARGS['variant'] in vset.GetVariantNames():",
                        "            vset.SetVariantSelection(ARGS['variant'])",
                    ]), {"prim_path": prim_path, "variant_set": variant_set_name,
                         "variant": variant})
                    py_lop.parm("python").set(code)

                    try:
                        py_lop.cook(force=True)
                    except hou.OperationFailed as e:
                        return {
                            "node": py_lop.path(),
                            "prim_path": prim_path,
                            "variant_set": variant_set_name,
                            "variant": variant,
                            "cook_error": (
                                "The node was created but hit a snag when "
                                f"cooking -- {e}. The pythonscript node is "
                                "still in the network so you can inspect it. "
                                "Check that the prim path and variant set exist."
                            ),
                        }

                    verify_error = self._verify_variant_selection_cooked(
                        py_lop, prim_path, variant_set_name, variant
                    )
                    if verify_error:
                        return {
                            "node": py_lop.path(),
                            "prim_path": prim_path,
                            "variant_set": variant_set_name,
                            "variant": variant,
                            "verify_error": (
                                "The node cooked but readback failed -- "
                                f"{verify_error}"
                            ),
                        }

                    return {
                        "node": py_lop.path(),
                        "prim_path": prim_path,
                        "variant_set": variant_set_name,
                        "variant": variant,
                        "verified": True,
                        **_wire_display(py_lop, node, set_display),
                    }

        return run_on_main(_on_main, label="usd:_handle_manage_variant_set")

    @staticmethod
    def _verify_collection_cooked(py_lop, prim_path, collection_name,
                                  rel="includes", expect_present=None,
                                  expect_absent=None):
        """Read the cooked stage back; return an error string, or None if verified.

        The result may not claim a collection the cook never authored (truth
        contract) -- the embedded pythonscript silently skips missing prims, so
        a clean cook alone proves nothing. Standalone mode (no pxr, testing
        only) skips gracefully per the import-guard posture.
        """
        try:
            from pxr import Usd
        except ImportError:
            return None  # standalone/test mode -- nothing to read back

        stage = py_lop.stage()
        if stage is None:
            return "the node cooked but exposes no stage to read back"
        prim = stage.GetPrimAtPath(prim_path)
        if not prim or not prim.IsValid():
            return (
                f"no prim exists at {prim_path} on the cooked stage -- "
                "the edit was silently skipped"
            )
        coll = Usd.CollectionAPI.Get(prim, collection_name)
        relationship = None
        if coll:
            relationship = (
                coll.GetIncludesRel() if rel == "includes" else coll.GetExcludesRel()
            )
        if not relationship:
            return f"collection '{collection_name}' wasn't found on {prim_path}"
        targets = {str(t) for t in relationship.GetTargets()}
        missing = [p for p in (expect_present or []) if p not in targets]
        if missing:
            return f"{rel} targets missing after cook: {missing}"
        lingering = [p for p in (expect_absent or []) if p in targets]
        if lingering:
            return f"{rel} targets still present after cook: {lingering}"
        return None

    @staticmethod
    def _verify_reference_cooked(ref_lop, prim_path, file_path=None):
        """Read the referenced file back; return an error string, or None.

        R-008 truth contract: reference_usd used to set filepath1/primpath and
        return success without cooking. Cooking alone is still not evidence --
        the Reference LOP creates its destination prim when absent
        (createprims defaults to Create), so a valid empty prim on the cooked
        stage says nothing about the source. The truth lives in the referenced
        file: open it read-only and check that the source layer actually
        provides the requested prim. ``prim_path`` "/" references the file's
        default prim, so a file without one is an explicit failure, never
        success.

        Standalone interpreters without pxr cannot supply that evidence: the
        readback returns an explicit unverified error, never success.
        """
        try:
            from pxr import Sdf
        except ImportError:
            return (
                "pxr isn't available in this environment, so the referenced "
                "file couldn't be read back -- the import is unverified"
            )

        # The node's filepath1 is Houdini-evaluated ($HIP, env vars); prefer
        # it over the raw payload string. Fakes return non-strs -- fall back.
        source_path = file_path
        try:
            filepath_parm = ref_lop.parm("filepath1")
            evaluated = (
                filepath_parm.evalAsString()
                if filepath_parm is not None else None
            )
            if isinstance(evaluated, str) and evaluated:
                source_path = evaluated
        except Exception as e:  # noqa: BLE001 -- any parm-probe failure falls back, never aborts
            # The evaluation is a convenience, not the evidence: a fake
            # without ``parm``, a null node and a Houdini eval error all mean
            # "use the payload path". Logged so the fallback is visible.
            _log.debug(
                "R-008 readback: could not evaluate filepath1; using the "
                "payload path %r instead: %s", file_path, e,
            )

        try:
            layer = Sdf.Layer.FindOrOpen(source_path)
        except Exception as e:  # noqa: BLE001 -- every open/parse failure is a verify_error
            # pxr surfaces an unparseable layer as Tf.ErrorException (a
            # RuntimeError subclass, probed on the H22 build) and a missing
            # file as None below; IO-level failures arrive as OSError. Any
            # other throwable is still "not verified" -- never a success.
            _log.warning(
                "R-008 readback: cannot open referenced file %r: %s",
                source_path, e,
            )
            return (
                f"the referenced file '{source_path}' couldn't be opened "
                f"or parsed -- {e}"
            )
        if layer is None:
            return (
                f"couldn't open the referenced file '{source_path}' -- "
                "the reference composes nothing from it"
            )

        if prim_path == "/":
            default_prim = getattr(layer, "defaultPrim", "") or ""
            if not default_prim:
                return (
                    "the referenced file has no default prim, and prim_path "
                    "'/' references the file's default prim -- nothing was "
                    "composed"
                )
            source_prim_path = "/" + str(default_prim).lstrip("/")
        else:
            source_prim_path = prim_path

        try:
            prim = layer.GetPrimAtPath(source_prim_path)
        except Exception as e:  # noqa: BLE001 -- an unreadable layer is a verify_error
            # An ill-formed path returns None on the H22 pxr build (probed);
            # a corrupt or expired layer surfaces as Tf.ErrorException
            # (RuntimeError). Either way the verdict is "not verified".
            _log.warning(
                "R-008 readback: cannot read layer %r at %r: %s",
                source_path, source_prim_path, e,
            )
            return (
                f"the referenced layer couldn't be read at "
                f"{source_prim_path} -- {e}"
            )
        if prim is None:
            return (
                f"the referenced file has no prim at {source_prim_path} -- "
                "the reference composed nothing there"
            )
        return None

    @staticmethod
    def _verify_variant_selection_cooked(py_lop, prim_path, variant_set_name,
                                         variant):
        """Read the cooked stage back; return an error string, or None if verified.

        R-008 truth contract: the select branch used to fire a pythonscript and
        return success without cooking, and its embedded script was gated
        ``if prim:`` -- a select on a missing prim or variant set read as
        success while nothing was authored. The readback decides, and it reads
        the composed selection (GetVariantSelection) -- a set that exists is
        not proof the select applied. Standalone mode (no pxr, testing only)
        cannot supply evidence: return an explicit unverified error, never
        success.
        """
        try:
            from pxr import Usd  # noqa: F401 -- presence probe; readback needs USD
        except ImportError:
            return (
                "pxr isn't available in this environment, so the variant "
                "selection couldn't be read back -- it is unverified"
            )

        stage = py_lop.stage()
        if stage is None:
            return "the node cooked but exposes no stage to read back"
        prim = stage.GetPrimAtPath(prim_path)
        if not prim or not prim.IsValid():
            return (
                f"no prim exists at {prim_path} on the cooked stage -- "
                "the selection was silently skipped"
            )
        variant_sets = prim.GetVariantSets()
        if variant_set_name not in variant_sets.GetNames():
            return (
                f"variant set '{variant_set_name}' wasn't found on {prim_path} "
                "-- the selection was silently skipped"
            )
        vset = variant_sets.GetVariantSet(variant_set_name)
        if variant not in vset.GetVariantNames():
            return (
                f"variant '{variant}' wasn't found in set "
                f"'{variant_set_name}' on {prim_path}"
            )
        # The tightened check: existence is not application. Read the composed
        # selection back; if the API isn't there, say so -- never assume.
        try:
            selection = vset.GetVariantSelection()
        except AttributeError:
            return (
                "GetVariantSelection() isn't available on this stage, so "
                "the variant selection couldn't be read back -- the select "
                "is unverified"
            )
        except Exception as e:  # noqa: BLE001 -- any readback failure is a verify_error
            # USD stage queries raise Tf.ErrorException (RuntimeError) on an
            # expired or invalid stage; any other throwable is equally "not
            # verified" -- record it, then say so explicitly.
            _log.warning(
                "R-008 readback: cannot read the variant selection on %r: %s",
                prim_path, e,
            )
            return (
                f"the variant selection couldn't be read back -- {e}"
            )
        if selection != variant:
            return (
                f"variant selection on '{variant_set_name}' is "
                f"{selection or '(none)'}, not '{variant}' -- the select "
                "didn't apply"
            )
        return None

    def _handle_manage_collection(self, payload: Dict) -> Dict:
        """Manage USD collections: create, list, or modify.

        Collections group prims for material assignment, light linking,
        and other operations. Each collection has include/exclude rules.

        Actions:
        - 'list':   List collections on a prim.
        - 'create': Create a new collection with include paths.
        - 'add':    Add paths to an existing collection's includes.
        - 'remove': Remove paths from a collection's includes.
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        node_path_arg = resolve_param(payload, "node", required=False)
        prim_path = resolve_param(payload, "prim_path")
        action = resolve_param_with_default(payload, "action", "list")

        if action not in ("list", "create", "add", "remove"):
            raise ValueError(
                f"'{action}' isn't a recognized action -- "
                "use 'list', 'create', 'add', or 'remove'"
            )

        collection_name = resolve_param(payload, "collection_name", required=(action != "list"))
        paths = resolve_param(payload, "paths", required=False)
        exclude_paths = resolve_param(payload, "exclude_paths", required=False)
        expansion_rule = resolve_param_with_default(payload, "expansion_rule", "expandPrims")
        set_display = _coerce_bool(
            resolve_param(payload, "set_display", required=False), default=True
        )

        from .main_thread import run_on_main

        def _on_main():
            node = self._resolve_lop_node(node_path_arg)  # type: ignore[attr-defined]

            if action == "list":
                stage = node.stage()
                if stage is None:
                    raise ValueError(
                        "That node doesn't have an active USD stage yet -- "
                        "it may need to cook first"
                    )
                prim = stage.GetPrimAtPath(prim_path)
                if not prim.IsValid():
                    raise ValueError(
                        f"Couldn't find a prim at {prim_path} -- "
                        "double-check the path on the USD stage"
                    )

                from pxr import Usd

                collections = Usd.CollectionAPI.GetAllCollections(prim)
                result_colls = []
                for coll in collections:
                    includes = coll.GetIncludesRel()
                    excludes = coll.GetExcludesRel()
                    result_colls.append({
                        "name": coll.GetName(),
                        "includes": [str(t) for t in includes.GetTargets()] if includes else [],
                        "excludes": [str(t) for t in excludes.GetTargets()] if excludes else [],
                        "expansion_rule": str(coll.GetExpansionRuleAttr().Get()) if coll.GetExpansionRuleAttr() else "expandPrims",
                    })
                return {
                    "prim_path": prim_path,
                    "collections": result_colls,
                    "count": len(result_colls),
                }

            elif action == "create":
                if not paths or not isinstance(paths, list):
                    raise ValueError(
                        "For 'create' action, pass 'paths' as a list of "
                        "prim paths to include (e.g. ['/World/geo/mesh1'])"
                    )
                with hou.undos.group("SYNAPSE: manage_collection"):
                    parent = node.parent()
                    safe_name = _safe_node_name(collection_name, fallback="coll")
                    py_lop = parent.createNode("pythonscript", f"coll_{safe_name}")
                    py_lop.setInput(0, node)
                    place_node(py_lop)

                    excludes = (list(exclude_paths)
                                if exclude_paths and isinstance(exclude_paths, list)
                                else [])
                    lines = [
                        "from pxr import Usd, Sdf",
                        "stage = hou.pwd().editableStage()",
                        "prim = stage.GetPrimAtPath(ARGS['prim_path'])",
                        "if prim:",
                        "    coll = Usd.CollectionAPI.Apply(prim, ARGS['collection'])",
                        "    coll.GetExpansionRuleAttr().Set(ARGS['expansion_rule'])",
                        "    includes = coll.GetIncludesRel()",
                        "    for p in ARGS['paths']:",
                        "        includes.AddTarget(Sdf.Path(p))",
                        "    if ARGS['excludes']:",
                        "        excludes = coll.GetExcludesRel()",
                        "        for p in ARGS['excludes']:",
                        "            excludes.AddTarget(Sdf.Path(p))",
                    ]

                    code = parm_code("\n".join(lines), {
                        "prim_path": prim_path, "collection": collection_name,
                        "expansion_rule": expansion_rule, "paths": list(paths),
                        "excludes": excludes})
                    py_lop.parm("python").set(code)

                    # Cook and verify -- catch errors now instead of silent
                    # cook-time failure (idiom: set_usd_attribute above)
                    try:
                        py_lop.cook(force=True)
                    except hou.OperationFailed as e:
                        return {
                            "node": py_lop.path(),
                            "prim_path": prim_path,
                            "collection_name": collection_name,
                            "cook_error": (
                                f"The node was created but hit a snag when cooking -- {e}. "
                                "The pythonscript node is still in the network so you can "
                                "inspect it. Check that the prim path exists on the stage."
                            ),
                        }
                    verify_error = self._verify_collection_cooked(
                        py_lop, prim_path, collection_name, expect_present=paths
                    )
                    if verify_error:
                        return {
                            "node": py_lop.path(),
                            "prim_path": prim_path,
                            "collection_name": collection_name,
                            "verify_error": (
                                f"The node cooked but readback failed -- {verify_error}"
                            ),
                        }

                    result = {
                        "node": py_lop.path(),
                        "prim_path": prim_path,
                        "collection_name": collection_name,
                        "includes": paths,
                        "expansion_rule": expansion_rule,
                        "verified": True,
                    }
                    result.update(_wire_display(py_lop, node, set_display))
                    if exclude_paths:
                        result["excludes"] = exclude_paths
                    return result

            else:  # add or remove
                if not paths or not isinstance(paths, list):
                    raise ValueError(
                        f"For '{action}' action, pass 'paths' as a list of "
                        "prim paths to add/remove"
                    )
                with hou.undos.group("SYNAPSE: manage_collection"):
                    parent = node.parent()
                    safe_name = _safe_node_name(collection_name, fallback="coll")
                    verb = "add" if action == "add" else "rm"
                    py_lop = parent.createNode("pythonscript", f"coll_{verb}_{safe_name}")
                    py_lop.setInput(0, node)
                    place_node(py_lop)

                    # op is one of two fixed method names, chosen here.
                    op = "AddTarget" if action == "add" else "RemoveTarget"
                    lines = [
                        "from pxr import Usd, Sdf",
                        "stage = hou.pwd().editableStage()",
                        "prim = stage.GetPrimAtPath(ARGS['prim_path'])",
                        "if prim:",
                        "    coll = Usd.CollectionAPI.Get(prim, ARGS['collection'])",
                        "    includes = coll.GetIncludesRel()",
                        "    for p in ARGS['paths']:",
                        f"        includes.{op}(Sdf.Path(p))",
                    ]

                    code = parm_code("\n".join(lines), {
                        "prim_path": prim_path, "collection": collection_name,
                        "paths": list(paths)})
                    py_lop.parm("python").set(code)

                    # Cook and verify (truth contract -- see create branch)
                    try:
                        py_lop.cook(force=True)
                    except hou.OperationFailed as e:
                        return {
                            "node": py_lop.path(),
                            "prim_path": prim_path,
                            "collection_name": collection_name,
                            "cook_error": (
                                f"The node was created but hit a snag when cooking -- {e}. "
                                "The pythonscript node is still in the network so you can "
                                "inspect it. Check that the collection exists on the prim."
                            ),
                        }
                    verify_error = self._verify_collection_cooked(
                        py_lop, prim_path, collection_name,
                        expect_present=paths if action == "add" else None,
                        expect_absent=paths if action == "remove" else None,
                    )
                    if verify_error:
                        return {
                            "node": py_lop.path(),
                            "prim_path": prim_path,
                            "collection_name": collection_name,
                            "verify_error": (
                                f"The node cooked but readback failed -- {verify_error}"
                            ),
                        }

                    return {
                        "node": py_lop.path(),
                        "prim_path": prim_path,
                        "collection_name": collection_name,
                        "action": action,
                        "paths": paths,
                        "verified": True,
                        **_wire_display(py_lop, node, set_display),
                    }

        return run_on_main(_on_main, label="usd:_handle_manage_collection")

    def _handle_configure_light_linking(self, payload: Dict) -> Dict:
        """Configure light linking between lights and geometry via USD collections.

        Light linking in USD works through collections on light prims:
        - 'lightLink' collection: geometry the light illuminates (default: everything)
        - 'shadowLink' collection: geometry that casts shadows from this light

        Actions:
        - 'include': Set the light to only illuminate specified geometry paths.
        - 'exclude': Exclude specific geometry from this light's illumination.
        - 'shadow_include': Set geometry that casts shadows from this light.
        - 'shadow_exclude': Exclude geometry from casting shadows.
        - 'reset': Remove light linking (light illuminates everything again).
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        node_path_arg = resolve_param(payload, "node", required=False)
        light_path = resolve_param(payload, "light_path")
        action = resolve_param_with_default(payload, "action", "include")
        geo_paths = resolve_param(payload, "geo_paths", required=False)
        set_display = _coerce_bool(
            resolve_param(payload, "set_display", required=False), default=True
        )

        valid_actions = ("include", "exclude", "shadow_include", "shadow_exclude", "reset")
        if action not in valid_actions:
            raise ValueError(
                f"'{action}' isn't a recognized light linking action -- "
                f"use one of: {', '.join(valid_actions)}"
            )

        if action != "reset" and (not geo_paths or not isinstance(geo_paths, list)):
            raise ValueError(
                f"For '{action}' action, pass 'geo_paths' as a list of "
                "geometry prim paths"
            )

        from .main_thread import run_on_main

        def _on_main():
            node = self._resolve_lop_node(node_path_arg)  # type: ignore[attr-defined]

            with hou.undos.group("SYNAPSE: configure_light_linking"):
                parent = node.parent()

                safe_light = _safe_node_name(light_path.rstrip("/").rsplit("/", 1)[-1], fallback="light")
                py_lop = parent.createNode("pythonscript", f"lightlink_{safe_light}")
                py_lop.setInput(0, node)
                place_node(py_lop)

                lines = [
                    "from pxr import Usd, UsdLux, Sdf",
                    "stage = hou.pwd().editableStage()",
                    "light = stage.GetPrimAtPath(ARGS['light_path'])",
                    "if light:",
                ]

                if action == "reset":
                    # Remove custom light linking -- restore default illumination
                    lines.extend([
                        "    ll = UsdLux.LightAPI(light)",
                        "    coll = ll.GetLightLinkCollectionAPI()",
                        "    includes = coll.GetIncludesRel()",
                        "    includes.ClearTargets(True)",
                        "    includes.AddTarget(Sdf.Path('/'))",
                    ])
                elif action in ("include", "exclude"):
                    coll_method = "GetLightLinkCollectionAPI"
                    if action == "include":
                        lines.extend([
                            "    ll = UsdLux.LightAPI(light)",
                            f"    coll = ll.{coll_method}()",
                            "    includes = coll.GetIncludesRel()",
                            "    includes.ClearTargets(True)",
                            "    for p in ARGS['geo_paths']:",
                            "        includes.AddTarget(Sdf.Path(p))",
                        ])
                    else:  # exclude
                        lines.extend([
                            "    ll = UsdLux.LightAPI(light)",
                            f"    coll = ll.{coll_method}()",
                            "    excludes = coll.GetExcludesRel()",
                            "    for p in ARGS['geo_paths']:",
                            "        excludes.AddTarget(Sdf.Path(p))",
                        ])
                else:  # shadow_include or shadow_exclude
                    coll_method = "GetShadowLinkCollectionAPI"
                    if action == "shadow_include":
                        lines.extend([
                            "    ll = UsdLux.LightAPI(light)",
                            f"    coll = ll.{coll_method}()",
                            "    includes = coll.GetIncludesRel()",
                            "    includes.ClearTargets(True)",
                            "    for p in ARGS['geo_paths']:",
                            "        includes.AddTarget(Sdf.Path(p))",
                        ])
                    else:  # shadow_exclude
                        lines.extend([
                            "    ll = UsdLux.LightAPI(light)",
                            f"    coll = ll.{coll_method}()",
                            "    excludes = coll.GetExcludesRel()",
                            "    for p in ARGS['geo_paths']:",
                            "        excludes.AddTarget(Sdf.Path(p))",
                        ])

                code = parm_code("\n".join(lines), {
                    "light_path": light_path,
                    "geo_paths": list(geo_paths or [])})
                py_lop.parm("python").set(code)

                # Cook and verify (truth contract -- see manage_collection)
                try:
                    py_lop.cook(force=True)
                except hou.OperationFailed as e:
                    return {
                        "node": py_lop.path(),
                        "light_path": light_path,
                        "action": action,
                        "cook_error": (
                            f"The node was created but hit a snag when cooking -- {e}. "
                            "The pythonscript node is still in the network so you can "
                            "inspect it. Check that the light path exists on the stage."
                        ),
                    }
                coll_name = "shadowLink" if action.startswith("shadow") else "lightLink"
                rel = "excludes" if action.endswith("exclude") else "includes"
                expect = ["/"] if action == "reset" else geo_paths
                verify_error = self._verify_collection_cooked(
                    py_lop, light_path, coll_name, rel=rel, expect_present=expect
                )
                if verify_error:
                    return {
                        "node": py_lop.path(),
                        "light_path": light_path,
                        "action": action,
                        "verify_error": (
                            f"The node cooked but readback failed -- {verify_error}"
                        ),
                    }

                result = {
                    "node": py_lop.path(),
                    "light_path": light_path,
                    "action": action,
                    "verified": True,
                }
                result.update(_wire_display(py_lop, node, set_display))
                if geo_paths:
                    result["geo_paths"] = geo_paths
                return result

        return run_on_main(_on_main, label="usd:_handle_configure_light_linking")

    # -- Solaris ordering validation ----------------------------------------

    # Node types where input order determines layer/opinion strength.
    # These are merge-like LOPs: sublayer stacks, merges, etc.
    _ORDER_DEPENDENT_TYPES = frozenset({
        "merge", "sublayer", "merge::2.0",
        "graft", "graft::2.0", "layerbreak",
    })

    # Node types where input selection is explicit (switch, blend) --
    # these are NOT ambiguous even with multiple inputs.
    _ORDER_INDEPENDENT_TYPES = frozenset({
        "switch", "switchif", "null", "output",
    })

    def _handle_solaris_validate_ordering(self, payload: Dict) -> Dict:
        """Walk LOP network from render ROP backwards, detect ambiguous merge points.

        Ambiguous merge = a LOP node with multiple inputs where evaluation order
        is not explicitly set and affects the output (e.g., merge LOPs, sublayer
        stacks where order determines opinion strength).

        Args:
            payload: Dict with optional keys:
                - node: Starting node path (render ROP or Karma LOP).
                  If omitted, auto-discovers the display node in /stage.
                - max_depth: Maximum traversal depth (default: 50).

        Returns:
            {
                "issues": [
                    {
                        "node": "/stage/merge1",
                        "type": "ambiguous_merge",
                        "input_count": 3,
                        "current_order": ["/stage/lighting", "/stage/materials", "/stage/geo"],
                        "suggested_fix": "Verify merge order matches intended layer strength"
                    }
                ],
                "nodes_visited": int,
                "clean": bool
            }
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        node_path = resolve_param(payload, "node", required=False)
        max_depth = int(resolve_param_with_default(payload, "max_depth", 50))

        from .main_thread import run_on_main

        def _on_main():
            # Resolve starting node
            start_node = None
            if node_path:
                start_node = hou.node(node_path)
                if start_node is None:
                    raise ValueError(
                        f"Couldn't find a node at {node_path} -- "
                        "double-check the path exists"
                    )
            else:
                # Auto-discover: try /stage display node, then /out render ROPs
                stage = hou.node("/stage")
                if stage is not None:
                    start_node = stage.displayNode()
                if start_node is None:
                    out = hou.node("/out")
                    if out is not None:
                        for child in out.children():
                            if child.type().name() in ("usdrender", "usdrender_rop"):
                                start_node = child
                                break
                if start_node is None:
                    raise ValueError(
                        "Couldn't find a render node to start from -- "
                        "pass a node path or make sure /stage has a display node"
                    )

            issues: List[Dict] = []
            visited: set = set()

            def _walk(node, depth: int):
                if depth > max_depth:
                    return
                path = node.path()
                if path in visited:
                    return
                visited.add(path)

                # For ROPs (e.g. usdrender in /out), follow loppath parm
                # to jump into the LOP network
                node_type = node.type().name()
                if node_type in ("usdrender", "usdrender_rop"):
                    lop_path_parm = node.parm("loppath")
                    if lop_path_parm:
                        lop_path = lop_path_parm.eval()
                        if lop_path:
                            lop_node = hou.node(lop_path)
                            if lop_node is not None:
                                _walk(lop_node, depth + 1)
                    return

                # Check inputs
                inputs = node.inputs()
                input_count = len(inputs)

                if input_count >= 2:
                    # Determine if this is an order-dependent node
                    base_type = node_type.split("::")[0].lower()

                    if base_type not in self._ORDER_INDEPENDENT_TYPES:
                        is_order_dependent = (
                            base_type in self._ORDER_DEPENDENT_TYPES
                            or base_type.startswith("merge")
                            or base_type.startswith("sublayer")
                        )

                        if is_order_dependent:
                            current_order = []
                            for inp in inputs:
                                if inp is not None:
                                    current_order.append(inp.path())
                                else:
                                    current_order.append(None)

                            # Determine suggested fix based on node type
                            if "sublayer" in base_type:
                                suggested_fix = (
                                    "Verify sublayer order matches intended opinion "
                                    "strength -- later inputs (higher index) have "
                                    "stronger opinions in USD composition"
                                )
                            else:
                                suggested_fix = (
                                    "Verify merge order matches intended layer "
                                    "strength -- check that geometry, materials, "
                                    "and lights are in the expected order"
                                )

                            issues.append({
                                "node": path,
                                "type": "ambiguous_merge",
                                "node_type": node_type,
                                "input_count": input_count,
                                "current_order": current_order,
                                "suggested_fix": suggested_fix,
                            })

                # Walk backwards through all inputs
                for inp in inputs:
                    if inp is not None:
                        _walk(inp, depth + 1)

            _walk(start_node, 0)

            return {
                "start_node": start_node.path(),
                "issues": issues,
                "nodes_visited": len(visited),
                "clean": len(issues) == 0,
            }

        return run_on_main(_on_main, label="usd:_handle_solaris_validate_ordering")

    def _handle_set_payload_loadstate(self, payload: Dict) -> Dict:
        """Control USD payload load state and/or prim activation (BL-008).

        Generates a pythonscript LOP that loads/unloads a payload by prim
        path and/or toggles the prim's active flag. Use to defer-load or
        release heavy referenced assets.

        Payload:
            prim_path (str, required): USD prim path carrying the payload.
            action ("load" | "unload", optional): Load or unload the payload.
            active (bool, optional): Set the prim active/inactive.
            node (str, optional): LOP node to wire after.
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        node_path_arg = resolve_param(payload, "node", required=False)
        prim_path = resolve_param(payload, "prim_path")
        action = resolve_param(payload, "action", required=False)
        active = resolve_param(payload, "active", required=False)
        if active is not None:
            # A real bool before it reaches the generated Python and the
            # result; the string "false" reads as False, as in modify_usd_prim.
            active = _coerce_bool(active)

        if action is not None and action not in ("load", "unload"):
            raise ValueError(
                f"'{action}' isn't a recognized action -- use 'load' or 'unload'"
            )
        if action is None and active is None:
            raise ValueError(
                "No change specified -- pass 'action' (load/unload) and/or 'active'"
            )
        set_display = _coerce_bool(
            resolve_param(payload, "set_display", required=False), default=True
        )

        from .main_thread import run_on_main

        def _on_main():
            node = self._resolve_lop_node(node_path_arg)

            with hou.undos.group("SYNAPSE: set_payload_loadstate"):
                parent = node.parent()
                safe_name = _safe_node_name(prim_path.rstrip("/").rsplit("/", 1)[-1], fallback="prim")
                py_lop = parent.createNode("pythonscript", f"loadstate_{safe_name}")
                py_lop.setInput(0, node)
                place_node(py_lop)

                lines = [
                    "from pxr import Sdf",
                    "stage = hou.pwd().editableStage()",
                    "_prim_path = Sdf.Path(ARGS['prim_path'])",
                    "if ARGS['action'] == 'load':",
                    "    stage.Load(_prim_path)",
                    "elif ARGS['action'] == 'unload':",
                    "    stage.Unload(_prim_path)",
                    "if ARGS['active'] is not None:",
                    "    prim = stage.GetPrimAtPath(_prim_path)",
                    "    if not prim: raise ValueError('No prim at ' + ARGS['prim_path'])",
                    "    if prim:",
                    "        prim.SetActive(ARGS['active'])",
                ]

                code = parm_code("\n".join(lines), {
                    "prim_path": prim_path, "action": action,
                    "active": None if active is None else bool(active)})
                py_lop.parm("python").set(code)

                try:
                    py_lop.cook(force=True)
                except hou.OperationFailed as e:
                    error_msg = str(e)
                    return {
                        "created_node": py_lop.path(),
                        "prim_path": prim_path,
                        "cook_error": (
                            f"The node was created but hit a snag when cooking -- {error_msg}. "
                            "The pythonscript node is still in the network so you can inspect it. "
                            "Check that the prim path exists and carries a payload."
                        ),
                    }

                result = {
                    "created_node": py_lop.path(),
                    "prim_path": prim_path,
                }
                if action is not None:
                    result["action"] = action
                if active is not None:
                    result["active"] = bool(active)
                result.update(_wire_display(py_lop, node, set_display))
                return result

        return run_on_main(_on_main, label="usd:_handle_set_payload_loadstate")

    def _handle_create_point_instancer(self, payload: Dict) -> Dict:
        """Author a minimal-but-valid UsdGeom.PointInstancer.

        Defines a PointInstancer at prim_path, sets its prototypes
        relationship, protoIndices (defaults to zeros, one per position),
        and positions. Correctness over completeness -- this is a minimal
        valid setup the artist can build on.

        Payload:
            prim_path (str, required): USD prim path for the PointInstancer.
            prototypes (list[str], optional): Prototype prim paths to instance.
            positions (list[[x,y,z]], optional): Instance positions.
            node (str, optional): LOP node to wire after.
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        node_path_arg = resolve_param(payload, "node", required=False)
        prim_path = resolve_param(payload, "prim_path")
        prototypes = resolve_param(payload, "prototypes", required=False) or []
        positions = resolve_param(payload, "positions", required=False) or []
        set_display = _coerce_bool(
            resolve_param(payload, "set_display", required=False), default=True
        )

        if not isinstance(prototypes, (list, tuple)):
            raise ValueError("'prototypes' must be a list of prim path strings")
        if not isinstance(positions, (list, tuple)):
            raise ValueError("'positions' must be a list of [x, y, z] triples")
        if positions and not prototypes:
            raise ValueError(
                "'positions' require at least one 'prototypes' entry -- "
                "protoIndices would otherwise reference a non-existent prototype"
            )

        from .main_thread import run_on_main

        def _on_main():
            node = self._resolve_lop_node(node_path_arg)

            with hou.undos.group("SYNAPSE: create_point_instancer"):
                parent = node.parent()
                safe_name = _safe_node_name(prim_path.rstrip("/").rsplit("/", 1)[-1], fallback="instancer")
                py_lop = parent.createNode("pythonscript", f"instancer_{safe_name}")
                py_lop.setInput(0, node)
                place_node(py_lop)

                proto_list = [str(p) for p in prototypes]
                pos_list = [[float(c) for c in pos] for pos in positions]
                # protoIndices: one per position, all referencing prototype 0.
                proto_indices = [0] * len(pos_list)

                lines = [
                    "from pxr import UsdGeom, Sdf, Vt, Gf",
                    "stage = hou.pwd().editableStage()",
                    "instancer = UsdGeom.PointInstancer.Define(stage, ARGS['prim_path'])",
                    "_protos = ARGS['protos']",
                    "_positions = ARGS['positions']",
                    # positions/protoIndices are only valid alongside prototypes;
                    # with none, author an empty-but-valid instancer (no dangling
                    # protoIndices pointing at a non-existent prototype 0).
                    "if _protos:",
                    "    instancer.CreatePrototypesRel().SetTargets("
                    "[Sdf.Path(p) for p in _protos])",
                    "    instancer.CreatePositionsAttr().Set("
                    "Vt.Vec3fArray([Gf.Vec3f(*p) for p in _positions]))",
                    "    instancer.CreateProtoIndicesAttr().Set(Vt.IntArray(ARGS['proto_indices']))",
                ]

                code = parm_code("\n".join(lines), {
                    "prim_path": prim_path, "protos": proto_list,
                    "positions": pos_list, "proto_indices": proto_indices})
                py_lop.parm("python").set(code)

                try:
                    py_lop.cook(force=True)
                except hou.OperationFailed as e:
                    error_msg = str(e)
                    return {
                        "created_node": py_lop.path(),
                        "prim_path": prim_path,
                        "cook_error": (
                            f"The node was created but hit a snag when cooking -- {error_msg}. "
                            "The pythonscript node is still in the network so you can inspect it. "
                            "Check that the prototype paths resolve on the stage."
                        ),
                    }

                return {
                    "created_node": py_lop.path(),
                    "prim_path": prim_path,
                    "prototypes": proto_list,
                    "instance_count": len(pos_list),
                    **_wire_display(py_lop, node, set_display),
                }

        return run_on_main(_on_main, label="usd:_handle_create_point_instancer")

    def _handle_shot_render_ready(self, payload: Dict) -> Dict:
        """Composite orchestrator: get a shot render-ready in one call.

        Runs the existing primitives in sequence -- create_textured_material
        -> solaris_assemble_chain -> safe_render -- threading outputs between
        them, and returns a per-step summary. Each step is individually
        try/excepted so a partial pipeline still returns a structured summary.

        This orchestrates existing handlers only; it does not re-implement
        their logic.

        Payload:
            diffuse_map (str, optional): Diffuse texture for the material step.
            material_name (str, optional): Material name.
            geo_pattern (str, optional): Geometry prim pattern to assign to.
            parent (str, optional): LOP network path for assembly (default /stage).
            rop_path (str, optional): Render ROP path (auto-discovers if omitted).
            width / height (int, optional): Render resolution overrides.
            skip_render (bool, optional): Assemble only, skip the render step.
        """
        steps: List[Dict] = []
        passed = True

        # --- Step 1: textured material -------------------------------------
        material_usd_path = None
        material_usd_path_verified = None
        material_error = None
        mat_payload = {
            "name": resolve_param_with_default(
                payload, "material_name", "shot_material"
            ),
        }
        diffuse_map = resolve_param(payload, "diffuse_map", required=False)
        if diffuse_map is not None:
            mat_payload["diffuse_map"] = diffuse_map
        for opt in ("roughness_map", "normal_map", "metalness_map",
                    "displacement_map", "opacity_map", "geo_pattern"):
            val = resolve_param(payload, opt, required=False)
            if val is not None:
                mat_payload[opt] = val
        try:
            mat_result = self._handle_create_textured_material(mat_payload)
            material_usd_path = (mat_result or {}).get("material_usd_path")
            material_usd_path_verified = (mat_result or {}).get("material_usd_path_verified")
            material_error = (mat_result or {}).get("material_error")
            steps.append({"step": "create_textured_material", "result": mat_result})
        except Exception as e:  # noqa: BLE001 -- record, don't abort
            passed = False
            steps.append({"step": "create_textured_material", "error": str(e)})

        # --- Step 2: assemble the chain, or BUILD from scratch on an empty stage.
        # assemble_chain only WIRES pre-existing unwired LOP nodes -- on an empty
        # stage it returns chain==[] (it wires nothing), which previously left this
        # tool rendering an EMPTY frame. When nothing was wired, build a render-ready
        # Karma-XPU shot from scratch via the verified builder (engine=xpu, camera,
        # resolution, productName on karmarendersettings -- parms verified live
        # 21.0.671). NB: build_karma_xpu_shot writes department .usd files to
        # $HIP/<shot>_layers/ (reported in disk_writes; not undoable).
        assemble_payload = {
            "parent": resolve_param_with_default(payload, "parent", "/stage"),
        }
        try:
            assemble_result = self._handle_solaris_assemble_chain(assemble_payload)
            if not assemble_result.get("chain"):
                build_payload = {"stage": assemble_payload["parent"]}
                for key in ("shot", "engine", "layer_dir"):
                    v = resolve_param(payload, key, required=False)
                    if v is not None:
                        build_payload[key] = v
                w = resolve_param(payload, "width", required=False)
                h = resolve_param(payload, "height", required=False)
                if w is not None and h is not None:
                    build_payload["resolution"] = [int(w), int(h)]
                build_payload["verify"] = False   # L8 §4: skip the cold-cook readback
                build_result = self._handle_solaris_shotsetup_karma_xpu(build_payload)
                steps.append({"step": "solaris_build_from_scratch", "result": build_result})
            else:
                steps.append({"step": "solaris_assemble_chain", "result": assemble_result})
        except Exception as e:  # noqa: BLE001
            passed = False
            steps.append({"step": "solaris_assemble_chain", "error": str(e)})

        # --- Step 3: safe render -------------------------------------------
        skip_render = _coerce_bool(
            resolve_param(payload, "skip_render", required=False), default=False
        )
        if skip_render:
            steps.append({"step": "safe_render", "result": {"skipped": True}})
        else:
            render_payload = {}
            for opt in ("rop_path", "width", "height", "soho_foreground"):
                val = resolve_param(payload, opt, required=False)
                if val is not None:
                    render_payload[opt] = val
            try:
                render_result = self._handle_safe_render(render_payload)
                steps.append({"step": "safe_render", "result": render_result})
                # safe_render returns {passed: bool, ...} -- thread it through.
                if isinstance(render_result, dict) and render_result.get("passed") is False:
                    passed = False
            except Exception as e:  # noqa: BLE001
                passed = False
                steps.append({"step": "safe_render", "error": str(e)})

        result = {
            "steps": steps,
            "passed": passed,
            "material_usd_path": material_usd_path,
            "material_usd_path_verified": material_usd_path_verified,
        }
        if material_error:
            # Top level, where result_misses reads it: steps[] is not scanned.
            result["material_error"] = material_error
        return result
