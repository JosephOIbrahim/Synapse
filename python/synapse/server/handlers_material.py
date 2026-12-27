"""
Synapse Material Handler Mixin

Extracted from handlers_render.py -- contains material creation, assignment,
and reading handlers for the SynapseHandler class.
"""

import logging
import re
from typing import Dict, List, Optional, Tuple

try:
    import hou
    HOU_AVAILABLE = True
except ImportError:
    HOU_AVAILABLE = False

from ..core.aliases import resolve_param, resolve_param_with_default
from ..core.errors import SynapseUserError
from ..core.mtlx_types import (
    MTLX_STANDARD_SURFACE,
    MTLX_IMAGE,
    MTLX_GEOMPROPVALUE,
    MTLX_NORMALMAP,
)
from .handlers_usd import _usd_to_json, _coerce_bool
from . import deep_hands
from .solaris_graph_plan import observed_inputs
from .node_placement import arrange_children, place_node
from .handler_helpers import (
    _HOUDINI_UNAVAILABLE,
    _safe_node_name,
    _suggest_prim_paths,
    _wire_display,
)

_log = logging.getLogger(__name__)


class _TextureNotApplied(RuntimeError):
    """A requested texture has no verified path to the surface shader."""


def _author_texture_text(node, name, value, *, raw=False):
    parm = node.parm(name)
    if parm is None:
        raise _TextureNotApplied("Missing %s parameter on %s" % (name, node.path()))
    parm.set(value)
    # File tokens such as $HIP and <UDIM> must survive the receipt unchanged.
    actual = parm.unexpandedString() if raw else parm.evalAsString()
    if actual != value:
        raise _TextureNotApplied("Parameter readback failed for %s on %s" % (name, node.path()))


def _connect_texture_input(target, name, source):
    names = tuple(target.inputNames())
    if name not in names:
        raise _TextureNotApplied("Missing %s input on %s" % (name, target.path()))
    target.setNamedInput(name, source, 0)
    if observed_inputs(target).get(names.index(name)) != (source.path(), 0):
        raise _TextureNotApplied("Connection readback failed for %s on %s" % (name, target.path()))

# Material presets — common physically-based starting points.
# Keys map to mtlxstandard_surface parm names.
#: Words sent for the shader's type that mean the standard one.
_STANDARD_SURFACE_WORDS = ("", "mtlx", "materialx", "standard_surface", "standardsurface", "mtlxsurface")

MATERIAL_PRESETS: Dict[str, Dict] = {
    "glass": {
        "base_color": (1.0, 1.0, 1.0), "specular_roughness": 0.0,
        "transmission": 1.0, "specular_IOR": 1.5, "metalness": 0.0,
    },
    "mirror": {
        "base_color": (1.0, 1.0, 1.0), "specular_roughness": 0.0,
        "metalness": 1.0,
    },
    "rough_metal": {
        "base_color": (0.7, 0.7, 0.7), "metalness": 1.0,
        "specular_roughness": 0.35,
    },
    "polished_metal": {
        "base_color": (0.8, 0.8, 0.8), "metalness": 1.0,
        "specular_roughness": 0.05,
    },
    "skin": {
        "base_color": (0.8, 0.55, 0.45), "subsurface": 0.5,
        "subsurface_color": (0.9, 0.4, 0.3), "specular_roughness": 0.4,
    },
    "cloth": {
        "base_color": (0.4, 0.4, 0.5), "specular_roughness": 0.8,
        "sheen": 0.3,
    },
    "plastic": {
        "base_color": (0.8, 0.1, 0.1), "specular_roughness": 0.3,
        "metalness": 0.0, "coat": 0.5, "coat_roughness": 0.1,
    },
    "ceramic": {
        "base_color": (0.9, 0.88, 0.85), "specular_roughness": 0.15,
        "coat": 1.0, "coat_roughness": 0.05,
    },
    "wax": {
        "base_color": (0.9, 0.8, 0.6), "subsurface": 0.8,
        "subsurface_color": (0.9, 0.6, 0.3), "specular_roughness": 0.4,
    },
    "rubber": {
        "base_color": (0.05, 0.05, 0.05), "specular_roughness": 0.7,
        "metalness": 0.0,
    },
}


#: Where materiallibrary LOPs author materials (matpathprefix default).
_MATERIALS_ROOT = "/materials"
#: How many existing Material prims a miss names, so the model can retry.
_MATERIALS_LISTED = 8


def _material_prims(stage, root: str = _MATERIALS_ROOT) -> List:
    """Every Material prim at or below *root*, in traversal order.

    A category puts materials one level down (/materials/product/<name>), so
    this walks descendants, not children, and keeps only prims that ARE
    Materials: ``UsdShade.Material(prim).GetPrim().IsValid()`` is true for any
    valid prim, a Scope included.
    """
    from pxr import Usd, UsdShade

    root_prim = stage.GetPrimAtPath(root)
    if not root_prim or not root_prim.IsValid():
        return []
    return [prim for prim in Usd.PrimRange(root_prim) if prim.IsA(UsdShade.Material)]


def _find_material_path(stage, desired_name: str,
                        expected_path: Optional[str] = None) -> Optional[str]:
    """The path of the Material prim for *desired_name*, or None.

    Order: the expected path itself; then the one Material whose name is
    exactly *desired_name*; then the one Material whose name contains it
    (H21 matlibs authored <name>_shader). Two or more candidates at a step is
    ambiguous and returns None: guessing one is the bug this replaces.
    """
    materials = _material_prims(stage)
    if expected_path:
        for prim in materials:
            if str(prim.GetPath()) == expected_path:
                return expected_path
    for matches in ([p for p in materials if p.GetName() == desired_name],
                    [p for p in materials if desired_name in p.GetName()]):
        if len(matches) == 1:
            return str(matches[0].GetPath())
        if matches:
            return None
    return None


def _listed_materials(stage) -> List[str]:
    """Up to _MATERIALS_LISTED Material paths under /materials, for a miss."""
    return [str(p.GetPath()) for p in _material_prims(stage)[:_MATERIALS_LISTED]]


def _query_material_usd_path(matlib_node, desired_name: str,
                             expected_path: Optional[str] = None) -> Dict:
    """Cook a materiallibrary node and find the actual USD material path.

    Returns ``{"material_usd_path", "material_usd_path_verified"}``. When no
    Material prim is found the path is the old ``/materials/<name>`` guess and
    ``verified`` is False, with a ``material_error`` the panel reports as a
    miss and ``materials_available`` naming what does exist. Never presents
    the guess as found.
    """
    fallback = expected_path or f"{_MATERIALS_ROOT}/{desired_name}"
    result: Dict = {"material_usd_path": fallback, "material_usd_path_verified": False}
    available: List[str] = []
    reason = "the stage could not be read"
    try:
        matlib_node.cook(force=True)
        stage = matlib_node.stage()
        if stage is None:
            reason = "the material library has no stage after cooking"
        else:
            found = _find_material_path(stage, desired_name, fallback)
            if found:
                result["material_usd_path"] = found
                result["material_usd_path_verified"] = True
                return result
            available = _listed_materials(stage)
            reason = "no single Material prim named '%s' is under %s" % (
                desired_name, _MATERIALS_ROOT)
    except Exception as exc:
        _log.warning("_query_material_usd_path: stage query failed on %s: %s",
                     matlib_node.path(), exc)
        reason = "the stage query failed: %s" % exc
    _log.warning(
        "_query_material_usd_path: %s on %s -- %s is unverified",
        reason, matlib_node.path(), fallback,
    )
    result["material_error"] = (
        "material path not verified: %s, so %s is a guess. Read the stage before "
        "assigning it." % (reason, fallback))
    result["materials_available"] = available
    return result


def _check_material_path(stage, material_path: str) -> Dict:
    """Does *material_path* name a Material prim on *stage*?

    Returns ``{"material_path_verified": True}`` when it does;
    ``False`` plus a ``material_error`` miss and ``materials_available`` when
    it does not; ``None`` (unknown, never "missing") when the stage can't be
    read or the path is an expression this check can't resolve.
    """
    if not isinstance(material_path, str) or not material_path.startswith("/") or any(
            c in material_path for c in "`$*?[{ "):
        return {"material_path_verified": None}
    if stage is None:
        return {"material_path_verified": None}
    try:
        from pxr import UsdShade

        prim = stage.GetPrimAtPath(material_path)
        if prim and prim.IsValid() and prim.IsA(UsdShade.Material):
            return {"material_path_verified": True}
        if prim and prim.IsValid():
            what = "the prim at %s is a %s, not a Material" % (
                material_path, prim.GetTypeName() or "typeless prim")
        else:
            what = "no prim at %s on the stage this node reads" % material_path
        available = _listed_materials(stage)
        hint = ("Use one of materials_available." if available
                else "No Material prims are under %s yet." % _MATERIALS_ROOT)
        return {
            "material_path_verified": False,
            "material_error": "material not found: %s, so the assignment binds "
                              "nothing. %s" % (what, hint),
            "materials_available": available,
        }
    except Exception as exc:
        _log.warning("_check_material_path: could not check %s: %s", material_path, exc)
        return {"material_path_verified": None}


def _validate_prim_pattern(stage, pattern: str) -> Tuple[bool, str]:
    """Check whether *pattern* resolves to any prims on *stage*.

    Returns ``(is_valid, message)`` where *message* contains suggestions
    when the pattern does not match.  Never silently swallows exceptions.
    """
    if stage is None:
        return False, "Stage is not available — cannot validate prim pattern"

    if pattern.startswith("/**"):
        return True, ""

    try:
        test_prim = stage.GetPrimAtPath(pattern)
        if test_prim and test_prim.IsValid():
            return True, ""

        suggestions = _suggest_prim_paths(stage, pattern)
        msg = f"Couldn't find a prim at '{pattern}'"
        if suggestions:
            msg += f" -- did you mean one of these?{suggestions}"
        else:
            msg += " -- double-check the path on the USD stage"
        return False, msg
    except Exception as exc:
        _log.warning(
            "_validate_prim_pattern: error validating '%s': %s", pattern, exc,
        )
        return False, f"Could not validate pattern '{pattern}': {exc}"


def _need_numbers(name: str, value) -> None:
    """Raise unless ``value`` is None, a number, or a color of three numbers."""
    if value is None:
        return
    is_color = isinstance(value, (list, tuple)) and len(value) >= 3
    try:
        for part in (value[:3] if is_color else [value]):
            float(part)
    except (TypeError, ValueError):
        raise SynapseUserError(
            "%s needs a number or a color of three numbers, not %r. Nothing was made."
            % (name, value)) from None


class MaterialHandlerMixin:
    """Mixin providing material creation, assignment, and reading handlers."""

    def _handle_create_material(self, payload: Dict) -> Dict:
        """Create a materiallibrary LOP with a MaterialX shader inside it.

        Uses native Houdini nodes (materiallibrary + shader child) so the
        material is visible and editable in the artist's network.
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        node_path_arg = resolve_param(payload, "node", required=False)
        name = resolve_param_with_default(payload, "name", "material")
        category = resolve_param(payload, "category", required=False)
        preset_name = resolve_param(payload, "preset", required=False)
        shader_type = resolve_param_with_default(
            payload, "shader_type", MTLX_STANDARD_SURFACE
        )
        if str(shader_type).strip().lower() in _STANDARD_SURFACE_WORDS:
            shader_type = MTLX_STANDARD_SURFACE
        set_display = _coerce_bool(
            resolve_param(payload, "set_display", required=False), default=True
        )

        # Resolve preset defaults — explicit params override preset values
        preset_vals = {}
        if preset_name:
            if preset_name not in MATERIAL_PRESETS:
                available = ", ".join(sorted(MATERIAL_PRESETS.keys()))
                raise ValueError(
                    f"Unknown preset '{preset_name}'. "
                    f"Available presets: {available}"
                )
            preset_vals = dict(MATERIAL_PRESETS[preset_name])

        # Explicit params from payload (override preset)
        base_color = resolve_param(payload, "base_color", required=False)
        metalness = resolve_param(payload, "metalness", required=False)
        roughness = resolve_param(payload, "roughness", required=False)
        opacity = resolve_param(payload, "opacity", required=False)
        emission = resolve_param(payload, "emission", required=False)
        emission_color = resolve_param(payload, "emission_color", required=False)
        subsurface = resolve_param(payload, "subsurface", required=False)
        subsurface_color = resolve_param(payload, "subsurface_color", required=False)
        transmission = resolve_param(payload, "transmission", required=False)
        coat = resolve_param(payload, "coat", required=False)
        coat_roughness = resolve_param(payload, "coat_roughness", required=False)
        ior = resolve_param(payload, "ior", required=False)
        # Read every value before anything is made: a library that was there before
        # must not be left holding half a material.
        for parm_name, value in (
                ("base_color", base_color), ("metalness", metalness), ("roughness", roughness),
                ("opacity", opacity), ("emission", emission), ("emission_color", emission_color),
                ("subsurface", subsurface), ("subsurface_color", subsurface_color),
                ("transmission", transmission), ("coat", coat),
                ("coat_roughness", coat_roughness), ("ior", ior)):
            _need_numbers(parm_name, value)

        from .main_thread import run_on_main

        parms_missed = []

        def _apply_shader_parm(shader, parm_name, value):
            """Set a scalar or color parm on a shader node."""
            if value is None:
                return
            if isinstance(value, (list, tuple)) and len(value) >= 3:
                landed = False
                for i, ch in enumerate(("r", "g", "b")):
                    p = shader.parm(f"{parm_name}{ch}")
                    if p:
                        p.set(float(value[i]))
                        landed = True
                if not landed:
                    parms_missed.append(parm_name)
            else:
                p = shader.parm(parm_name)
                if p:
                    p.set(float(value))
                    return
                # S1207: a scalar for a colour-tuple parm (mtlxstandard_surface
                # opacity is opacityr/g/b on 22.0.400 + 22.0.429) is broadcast
                # to every component instead of being dropped.
                landed = False
                for ch in ("r", "g", "b"):
                    p = shader.parm(f"{parm_name}{ch}")
                    if p:
                        p.set(float(value))
                        landed = True
                if not landed:
                    parms_missed.append(parm_name)

        def _on_main():
            nonlocal name
            # A library, or anything in one, means: build in that library.
            library = deep_hands.library_of(hou, node_path_arg)
            asked = name
            if library is not None:
                deep_hands.refuse_build(library)
                node, matlib = None, library
                name, prefix = deep_hands.free_name(library, name)
            else:
                node = self._resolve_lop_node(node_path_arg)  # type: ignore[attr-defined]
                deep_hands.refuse_build(node.parent())

            with hou.undos.group("SYNAPSE: create_material"):
                if library is None:
                    # Create materiallibrary node and wire it after the resolved LOP node
                    matlib = node.parent().createNode("materiallibrary", name)
                    matlib.setInput(0, node)
                    place_node(matlib)

                # Set material path prefix for category-based organization
                # e.g. category="metal" -> /materials/metal/{name}
                if category and library is None:
                    prefix_parm = matlib.parm("matpathprefix")
                    if prefix_parm:
                        prefix_parm.set(f"/materials/{category}")

                # Cook the matlib so its internal network is ready for child creation
                matlib.cook(force=True)

                # The library names the material after this node, so it carries the
                # name that was asked for, with nothing added.
                try:
                    shader = matlib.createNode(shader_type, name)
                    if shader is None:
                        raise RuntimeError(
                            f"Couldn't create a '{shader_type}' shader inside the material library "
                            "-- check that this shader type is available in your Houdini build"
                        )
                except Exception:
                    if library is None:
                        matlib.destroy()     # made just above, and empty
                    raise

                # Apply preset defaults first (if any), then explicit overrides
                for parm_name, val in preset_vals.items():
                    _apply_shader_parm(shader, parm_name, val)

                # Explicit params override preset values
                _apply_shader_parm(shader, "base_color", base_color)
                _apply_shader_parm(shader, "metalness", metalness)
                _apply_shader_parm(shader, "specular_roughness", roughness)
                _apply_shader_parm(shader, "opacity", opacity)
                _apply_shader_parm(shader, "emission", emission)
                _apply_shader_parm(shader, "emission_color", emission_color)
                _apply_shader_parm(shader, "subsurface", subsurface)
                _apply_shader_parm(shader, "subsurface_color", subsurface_color)
                _apply_shader_parm(shader, "transmission", transmission)
                _apply_shader_parm(shader, "coat", coat)
                _apply_shader_parm(shader, "coat_roughness", coat_roughness)
                _apply_shader_parm(shader, "specular_IOR", ior)

                expected = f"{_MATERIALS_ROOT}/{category}/{name}" if category else None
                if library is not None:
                    place_node(shader)
                    expected = f"{prefix}/{name}"
                material = _query_material_usd_path(matlib, name, expected)

                result = {
                    "matlib_path": matlib.path(),
                    "shader_path": shader.path(),
                    "shader_type": shader_type,
                    "name": name,
                }
                result.update(material)
                if library is None:
                    result.update(_wire_display(matlib, node, set_display))
                else:
                    result["note"] = deep_hands.library_note(library, asked, name, category)
                    result["made_library"] = False
                if category and library is None:
                    result["category"] = category
                if preset_name:
                    result["preset"] = preset_name
                result["parms_missed"] = parms_missed
                return result

        return run_on_main(_on_main, label="material:_handle_create_material")

    def _handle_assign_material(self, payload: Dict) -> Dict:
        """Create an assignmaterial LOP to bind a material to geometry prims."""
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        node_path_arg = resolve_param(payload, "node", required=False)
        prim_pattern = resolve_param(payload, "prim_pattern")
        material_path = resolve_param(payload, "material_path")
        set_display = _coerce_bool(
            resolve_param(payload, "set_display", required=False), default=True
        )

        from .main_thread import run_on_main

        def _on_main():
            node = self._resolve_lop_node(node_path_arg)  # type: ignore[attr-defined]

            parent = node.parent()
            deep_hands.refuse_build(parent)

            upstream_stage = node.stage()
            is_valid, message = _validate_prim_pattern(upstream_stage, prim_pattern)
            material = _check_material_path(upstream_stage, material_path)
            # A path that names nothing binds nothing: then the view stays where it is.
            # Only a plain prim path can say so; patterns, collections and lists are Houdini's to read.
            binds_nothing = material.get("material_path_verified") is False or (
                not is_valid and message.startswith("Couldn't find a prim")
                and re.fullmatch(r"(/[^\W\d]\w*)+", prim_pattern) is not None)

            with hou.undos.group("SYNAPSE: assign_material"):
                # Safe node name from the material path
                safe_name = _safe_node_name(material_path.rstrip("/").rsplit("/", 1)[-1], fallback="mat")
                assign_node = parent.createNode("assignmaterial", f"assign_{safe_name}")
                assign_node.setInput(0, node)
                place_node(assign_node)

                # Set the prim pattern and material spec path
                assign_node.parm("primpattern1").set(prim_pattern)
                assign_node.parm("matspecpath1").set(material_path)

                # Display mutation stays undo-wrapped.
                display_keys = _wire_display(assign_node, node, set_display and not binds_nothing)

            result = {
                "node_path": assign_node.path(),
                "prim_pattern": prim_pattern,
                "material_path": material_path,
            }
            result.update(display_keys)

            if not is_valid and message:
                result["warning"] = message
            if binds_nothing:
                # The new node goes on display only where the view already was. There the advice
                # to show it is wrong until it binds something. A side branch stays one.
                in_view = result.get("display_node") in (None, node.path())
                result.pop("needs_rewire", None)
                result["next_step"] = ("%s binds nothing as it is, so the view was left alone. Correct primpattern1 or "
                                       "matspecpath1 on it with houdini_set_parm%s, or delete it. Don't make another."
                                       % (assign_node.path(),
                                          ", then set its display flag" if set_display and in_view else ""))
                if not in_view:
                    result["next_step"] += (" It is on a side branch: the display flag is on %s and stays there."
                                            % result["display_node"])

            # Seat run 2026-12-09: two assigns bound /materials/matte_grey,
            # which did not exist; the node cooked with "Unable to find
            # primitive" and the reply said "assigned". The material must be
            # on the stage the node reads, or the result says it is not.
            result.update(material)

            return result

        return run_on_main(_on_main, label="material:_handle_assign_material")

    def _handle_read_material(self, payload: Dict) -> Dict:
        """Read material binding and shader parameters from a USD prim.

        Pure stage query -- no node creation. Uses UsdShade API to inspect
        material bindings and shader inputs.
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        node_path_arg = resolve_param(payload, "node", required=False)
        prim_path = resolve_param(payload, "prim_path")

        from .main_thread import run_on_main

        def _on_main():
            node = self._resolve_lop_node(node_path_arg)  # type: ignore[attr-defined]

            stage = node.stage()
            if stage is None:
                raise ValueError(
                    "That node doesn't have an active USD stage yet -- "
                    "it may need to cook first, or check the LOP network is set up"
                )

            prim = stage.GetPrimAtPath(prim_path)
            if not prim.IsValid():
                _, message = _validate_prim_pattern(stage, prim_path)
                raise ValueError(
                    message or f"Couldn't find a prim at '{prim_path}'"
                )

            from pxr import UsdShade

            # If the prim itself IS a Material, read it directly
            direct_mat = UsdShade.Material(prim)
            if direct_mat.GetPrim().IsValid() and direct_mat.GetSurfaceOutput():
                material = direct_mat
                mat_path_str = prim_path
            else:
                # Otherwise look for a material binding on the prim
                binding_api = UsdShade.MaterialBindingAPI(prim)
                bound = binding_api.GetDirectBinding()
                mat_path_str = str(bound.GetMaterialPath()) if bound.GetMaterial() else ""

                if not mat_path_str:
                    return {
                        "prim_path": prim_path,
                        "has_material": False,
                        "material_path": "",
                        "shader_type": "",
                        "shader_params": {},
                    }

                material = bound.GetMaterial()

            shader_type = ""
            shader_params = {}

            def _extract_shader_info(shader_prim):
                """Extract type and params from a UsdShade.Shader prim."""
                s_type = ""
                s_params = {}
                id_attr = shader_prim.GetIdAttr()
                if id_attr:
                    s_type = str(id_attr.Get() or "")
                for shader_input in shader_prim.GetInputs():
                    input_name = shader_input.GetBaseName()
                    val = shader_input.Get()
                    if val is not None:
                        s_params[input_name] = _usd_to_json(val)
                return s_type, s_params

            # Try multiple approaches to find the surface shader:
            # 1. Standard UsdShade surface output
            # 2. MaterialX outputs (surface, out)
            # 3. Walk child prims for any Shader prim
            surface_output = material.GetSurfaceOutput()
            shader_found = False

            if surface_output:
                source = surface_output.GetConnectedSources()
                if source and source[0]:
                    shader_prim = UsdShade.Shader(source[0][0].source.GetPrim())
                    if shader_prim.GetPrim().IsValid():
                        shader_type, shader_params = _extract_shader_info(shader_prim)
                        shader_found = True

            # Fallback: try MaterialX-style outputs
            if not shader_found:
                mat_prim = material.GetPrim()
                for output_name in ("surface", "out", "mtlx:surface"):
                    mtlx_out = material.GetOutput(output_name)
                    if mtlx_out:
                        source = mtlx_out.GetConnectedSources()
                        if source and source[0]:
                            shader_prim = UsdShade.Shader(source[0][0].source.GetPrim())
                            if shader_prim.GetPrim().IsValid():
                                shader_type, shader_params = _extract_shader_info(shader_prim)
                                shader_found = True
                                break

            # Final fallback: walk child prims for any Shader-typed prim
            if not shader_found:
                mat_prim = material.GetPrim()
                for child in mat_prim.GetChildren():
                    child_shader = UsdShade.Shader(child)
                    if child_shader.GetPrim().IsValid() and child_shader.GetIdAttr():
                        shader_type, shader_params = _extract_shader_info(child_shader)
                        shader_found = True
                        break

            return {
                "prim_path": prim_path,
                "has_material": True,
                "material_path": mat_path_str,
                "shader_type": shader_type,
                "shader_params": shader_params,
            }

        return run_on_main(_on_main, label="material:_handle_read_material")

    def _handle_create_textured_material(self, payload: Dict) -> Dict:
        """Create a MaterialX standard surface with texture file inputs.

        Creates a materiallibrary with an mtlxstandard_surface shader and
        wires supported mtlximage maps through a shared UV reader. Reports only
        observed parameter values and connections as connected; unsupported or
        incomplete maps are returned separately. Texture file contents and
        rendering are not checked by this graph-building operation.
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        node_path_arg = resolve_param(payload, "node", required=False)
        name = resolve_param_with_default(payload, "name", "textured_material")

        # Texture maps (all optional — at minimum provide diffuse_map)
        diffuse_map = resolve_param(payload, "diffuse_map", required=False)
        roughness_map = resolve_param(payload, "roughness_map", required=False)
        normal_map = resolve_param(payload, "normal_map", required=False)
        metalness_map = resolve_param(payload, "metalness_map", required=False)
        displacement_map = resolve_param(payload, "displacement_map", required=False)
        opacity_map = resolve_param(payload, "opacity_map", required=False)

        # Scalar fallback values (used when no texture map is provided)
        roughness_value = resolve_param(payload, "roughness", required=False)
        metalness_value = resolve_param(payload, "metalness", required=False)

        # Geo assignment pattern (optional — assign material to prims matching this)
        geo_pattern = resolve_param(payload, "geo_pattern", required=False)
        set_display = _coerce_bool(
            resolve_param(payload, "set_display", required=False), default=True
        )

        from .main_thread import run_on_main

        def _on_main():
            node = self._resolve_lop_node(node_path_arg)  # type: ignore[attr-defined]
            parent = node.parent()

            with hou.undos.group("SYNAPSE: create_textured_material"):
                # Create materiallibrary and cook before adding children
                matlib = parent.createNode("materiallibrary", name)
                matlib.setInput(0, node)
                place_node(matlib)
                matlib.cook(force=True)

                # Create the main shader
                shader = matlib.createNode(MTLX_STANDARD_SURFACE, name)
                if shader is None:
                    raise RuntimeError(
                        f"Couldn't create {MTLX_STANDARD_SURFACE} shader -- "
                        "check that MaterialX is available in your Houdini build"
                    )

                # Create UV coordinate node (shared by all texture readers)
                uv_node = matlib.createNode(MTLX_GEOMPROPVALUE, "uv_reader")
                uv_error = None
                try:
                    if uv_node is None:
                        raise _TextureNotApplied("Could not create the shared UV reader")
                    _author_texture_text(uv_node, "signature", "vector2")
                    _author_texture_text(uv_node, "geomprop", "st")
                except _TextureNotApplied as exc:
                    uv_error = str(exc)

                connected_maps = []
                unapplied_maps = []
                texture_checks = []

                def _create_texture(tex_path, tex_name, shader_input, signature="default", normal=False):
                    record = {
                        "map": tex_name,
                        "file": tex_path,
                        "shader_input": shader_input,
                        "node": None,
                        "udim": "<UDIM>" in tex_path or "<udim>" in tex_path,
                    }
                    try:
                        if uv_error:
                            raise _TextureNotApplied(uv_error)
                        img = matlib.createNode(MTLX_IMAGE, tex_name)
                        if img is None:
                            raise _TextureNotApplied("Could not create the texture reader")
                        record["node"] = img.path()
                        _author_texture_text(img, "file", tex_path, raw=True)
                        # MaterialX menus initialize lazily; final authored
                        # values and observed wires are the stable authority.
                        _author_texture_text(img, "signature", signature)
                        _connect_texture_input(img, "texcoord", uv_node)
                        links = [(img, "texcoord", uv_node)]
                        source = img
                        if normal:
                            source = matlib.createNode(MTLX_NORMALMAP, "normal_convert")
                            if source is None:
                                raise _TextureNotApplied("Could not create the normal-map converter")
                            _connect_texture_input(source, "in", img)
                            links.append((source, "in", img))
                        _connect_texture_input(shader, shader_input, source)
                        links.append((shader, shader_input, source))
                        # Recheck after the remaining maps and cook; host
                        # callbacks must not make an earlier receipt stale.
                        texture_checks.append((record, img, signature, links))
                    except (_TextureNotApplied, SynapseUserError) as exc:
                        record["reason"] = str(exc)
                        unapplied_maps.append(record)

                # Wire texture maps to shader inputs
                if diffuse_map:
                    _create_texture(diffuse_map, "diffuse_tex", "base_color", "color3")

                if roughness_map:
                    _create_texture(roughness_map, "roughness_tex", "specular_roughness")
                elif roughness_value is not None:
                    p = shader.parm("specular_roughness")
                    if p:
                        p.set(float(roughness_value))

                if metalness_map:
                    _create_texture(metalness_map, "metalness_tex", "metalness")
                elif metalness_value is not None:
                    p = shader.parm("metalness")
                    if p:
                        p.set(float(metalness_value))

                if normal_map:
                    _create_texture(normal_map, "normal_tex", "normal", "vector3", normal=True)

                if opacity_map:
                    _create_texture(opacity_map, "opacity_tex", "opacity", "color3")

                # Layout nodes cleanly
                arrange_children(matlib)
                _tip = matlib

                material = _query_material_usd_path(matlib, name)
                material_usd_path = material["material_usd_path"]

                result = {
                    "matlib_path": matlib.path(),
                    "shader_path": shader.path(),
                    "name": name,
                    "connected_maps": connected_maps,
                    "unapplied_maps": unapplied_maps,
                    "texture_files_checked": False,
                }
                result.update(material)

                # Optional: create inline material assignment
                if geo_pattern:
                    assign_node = parent.createNode(
                        "assignmaterial", f"assign_{name}"
                    )
                    assign_node.setInput(0, matlib)
                    place_node(assign_node)
                    assign_node.parm("primpattern1").set(geo_pattern)
                    assign_node.parm("matspecpath1").set(material_usd_path)
                    result["assign_node"] = assign_node.path()
                    result["geo_pattern"] = geo_pattern
                    _tip = assign_node

                    matlib_stage = matlib.stage()
                    is_valid, message = _validate_prim_pattern(matlib_stage, geo_pattern)
                    if not is_valid and message:
                        result["warning"] = message

                # Handle displacement separately (needs render settings context)
                if displacement_map:
                    unapplied_maps.append({
                        "map": "displacement_tex",
                        "file": displacement_map,
                        "shader_input": "displacement",
                        "node": None,
                        "udim": "<UDIM>" in displacement_map or "<udim>" in displacement_map,
                        "reason": "Displacement is not connected by this tool. "
                                  "It needs a displacement shader and geometry render settings.",
                    })

                result.update(_wire_display(_tip, node, set_display))
                for record, img, signature, links in texture_checks:
                    try:
                        for owner, parm_name, expected, raw in (
                            (img, "file", record["file"], True),
                            (img, "signature", signature, False),
                            (uv_node, "signature", "vector2", False),
                            (uv_node, "geomprop", "st", False),
                        ):
                            parm = owner.parm(parm_name)
                            actual = None if parm is None else (
                                parm.unexpandedString() if raw else parm.evalAsString())
                            if actual != expected:
                                raise _TextureNotApplied("Final parameter readback failed for %s on %s" %
                                                         (parm_name, owner.path()))
                        for target, input_name, source in links:
                            names = tuple(target.inputNames())
                            if (input_name not in names or
                                    observed_inputs(target).get(names.index(input_name)) != (source.path(), 0)):
                                raise _TextureNotApplied("Final connection readback failed for %s on %s" %
                                                         (input_name, target.path()))
                        record["verification"] = "parameters_and_connections"
                        connected_maps.append(record)
                    except (_TextureNotApplied, SynapseUserError) as exc:
                        record["reason"] = str(exc)
                        unapplied_maps.append(record)
                result["texture_status"] = "partial" if unapplied_maps else "complete"
                return result

        return run_on_main(_on_main, label="material:_handle_create_textured_material")
