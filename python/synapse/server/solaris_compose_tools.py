"""
SYNAPSE Solaris Compose Tools (PRD sections 7.1 / 7.2 / 7.3).

Tool LOGIC built on the ``solaris_compose`` primitive. Each function takes the
``/stage`` LOP network node + params and returns a result dict. The thin
handler wrappers (handlers_solaris_compose.py) parse the command payload,
marshal to Houdini's main thread, and own the undo group; the panel bridge
adds audit (integrity) on top.

Recipe verified live on Houdini 21.0.671 (Mile 2 mechanism probe, 2026-05-30):
  - ``karmarendersettings`` is self-contained: engine (cpu->xpu), camera,
    resolutionx/y, primpath, picture (output image; its productName parm is
    the Checkpoint File) -- one node IS the Karma XPU
    render config. (Generic ``rendersettings`` carries a locked resolution2 +
    VRay/PRMan cruft; avoided.)
  - ``subLayerPaths`` is STRONGEST-FIRST; appended in dept order -> render at
    index 0 (strongest). Authored in a pythonscript LOP (persistent via the
    node; editableStage() is valid in-cook).
"""

from typing import List, Optional, Tuple
import logging

try:
    import hou
    HOU_AVAILABLE = True
except ImportError:
    hou = None
    HOU_AVAILABLE = False

from synapse.server import solaris_compose as sc
from synapse.core.mtlx_types import MTLX_STANDARD_SURFACE
from synapse.core.parm_report import note_missing
from synapse.core.parm_code import parm_code
from synapse.server.handler_helpers import _is_resolver_uri, _path_warnings
from synapse.server.node_placement import arrange_children, place_node, place_nodes

_log = logging.getLogger(__name__)

# Department layers, STRONGEST-FIRST (subLayerPaths index 0 = strongest).
# render overrides fx overrides lighting overrides animation overrides layout.
DEPARTMENT_LAYERS_STRONGEST_FIRST = ["render", "fx", "lighting", "animation", "layout"]

# Embedded provenance LOP-cook script. FLAT top-level only (the LOP cook, like
# the bridge, can split globals/locals -- no nested functions referencing module
# names). DefinePrim/CreateAttribute via editableStage() composes downstream (the
# established handlers_usd.py pattern); a subLayerPaths edit does NOT, so the
# department stack uses a `sublayer` LOP + real files (see build_karma_xpu_shot).
# Values arrive as ARGS through parm_code: Houdini expands the parm before
# Python runs it, so they are never written into the code text.
_PROVENANCE_CODE = '''
from pxr import Sdf
_node = hou.pwd()
_stage = _node.editableStage()
_p = _stage.DefinePrim("/SYNAPSE/shotsetup", "Scope")
_p.CreateAttribute("synapse:delegate", Sdf.ValueTypeNames.String).Set(ARGS["delegate"])
_p.CreateAttribute("synapse:reason", Sdf.ValueTypeNames.String).Set(ARGS["reason"])
_p.CreateAttribute("synapse:layer_order", Sdf.ValueTypeNames.StringArray).Set(list(ARGS["order"]))
'''

# karmarendersettings creates a RenderProduct, but its productName PARM is the
# Checkpoint File, not the output image (that is 'picture'), and it does NOT
# author the prim's productName attr (verified live) -> shots would silently have
# no output path (BL-007). Author it directly via the schema (guaranteed).
# M2-D: the literal carries $HIP/$F4 tokens and is expanded AT COOK TIME via
# hou.text.expandString -- the ROP sets the frame before each LOP cook, so every
# rendered frame's stage carries that frame's filename (a pre-expanded literal
# sent every farm frame to ONE file). FLAT statements only (split-globals).
# The literal travels as ARGS["exr"] (parm_code), so the parm text holds no $.
# hython 22.0.400: expandString of $F4 in the cook alone keeps the node time
# dependent; hou.frame() is read as well so that does not rest on it.
_PRODUCT_NAME_CODE = '''
from pxr import UsdRender
_node = hou.pwd()
_stage = _node.editableStage()
_rps = [p for p in _stage.Traverse() if p.GetTypeName() == "RenderProduct"]
if not _rps:
    _rps = [_stage.DefinePrim("/Render/Products/renderproduct", "RenderProduct")]
# Author on the FIRST RenderProduct only -- do not clobber other products.
_frame = hou.frame()
_pn = hou.text.expandString(ARGS["exr"])
UsdRender.Product(_rps[0]).CreateProductNameAttr().Set(_pn)
'''


def _is_anchored(path: str) -> bool:
    """True when `path` is fully anchored -- it names one location regardless of
    the process CWD.

    Stricter than ``os.path.isabs`` on purpose, and version-independent: a
    drive-relative Windows path ('/x') and a path still carrying an unexpanded
    token ('$HIP/shot_layers', which is what expandString returns when the
    variable is undefined and the caller passed a literal) both resolve against
    the CWD, and both must be refused. Comparing the normalised input to its own
    ``abspath`` is exactly the "does the CWD change where this lands" question.
    """
    import os
    p = str(path or "")
    if not p:
        return False
    return os.path.normcase(os.path.normpath(p)) == os.path.normcase(os.path.abspath(p))


def _scene_is_unsaved():
    """Tri-state: True / False / None when the scene-state API is unavailable.

    VERIFIED-RUNTIME 22.0.368 (2026-08-08, foreign-CWD hython probe): on an
    UNSAVED scene ``hou.hipFile.isNewFile()`` is True and ``$HIP`` expands to the
    **process CWD** -- absolute, so an isabs-only guard does not see it. After
    ``hipFile.save()`` isNewFile() is False and $HIP is the saved project dir,
    decoupled from the CWD. That pair is what makes isNewFile the right oracle.
    """
    hf = getattr(hou, "hipFile", None)
    fn = getattr(hf, "isNewFile", None)
    if not callable(fn):
        return None
    try:
        return bool(fn())
    except Exception as e:                      # pragma: no cover -- host quirk
        _log.debug("hipFile.isNewFile() unavailable: %s", e)
        return None


def _resolve_layer_base(shot: str, layer_dir: Optional[str]) -> Tuple[str, str]:
    """Resolve the department-layer output dir to an (raw, absolute) pair, or raise.

    The compose tier creates REAL files on disk (`Sdf.Layer.CreateNew` +
    `os.makedirs`), so the destination must be a sanctioned absolute location
    BEFORE anything is written. Unsanctioned resolves raise `ComposeError` to the
    caller -- never a silent redirect to some other directory, which would put
    the artist's layers somewhere they were never told about.

    Sanctioned means:

    * not a resolver URI -- there is no filesystem dirname to makedirs into;
    * fully anchored after expansion (see `_is_anchored`);
    * and, for the DEFAULT `$HIP/<shot>_layers` path only, a scene that has been
      saved. On an unsaved scene $HIP IS the launch directory, so the default
      path silently writes department layers wherever the process happened to
      start. That is the observed defect: hython suite runs from the repo root
      left `shot_layers/{animation,fx,...}.usd` in the working tree (RES-F11,
      VERIFIED-RUNTIME; TIDY-20). An explicitly passed `layer_dir` IS the
      caller's sanction and is not subject to this clause.

    When the scene-state API is unavailable (`_scene_is_unsaved()` is None) the
    default path falls back to refusing a base that lands inside the process
    CWD -- the litter signature itself.
    """
    import os
    from .expansion_guard import check_shot
    try:
        check_shot(shot, layer_dir)
    except ValueError as exc:
        raise sc.ComposeError(str(exc)) from exc
    if layer_dir and _is_resolver_uri(layer_dir):
        raise sc.ComposeError(
            "layer_dir can't be a resolver URI -- the compose tier creates "
            "real layer files on disk; pass a filesystem path or a $-token path"
        )
    base_raw = layer_dir or ("$HIP/" + shot + "_layers")
    base = hou.expandString(base_raw)  # disk ops keep the expanded form

    if not _is_anchored(base):
        raise sc.ComposeError(
            "layer_dir %r resolves to %r, which is not an absolute path -- the "
            "compose tier creates real layer files on disk and would write them "
            "relative to the process CWD (%s); pass an absolute layer_dir"
            % (base_raw, base, os.getcwd())
        )

    if layer_dir is None:
        unsaved = _scene_is_unsaved()
        if unsaved is None:
            # No scene-state oracle: refuse only the litter signature itself.
            cwd = os.path.abspath(os.getcwd())
            inside_cwd = os.path.normcase(os.path.abspath(base)).startswith(
                os.path.normcase(cwd) + os.sep
            )
            unsaved = inside_cwd
        if unsaved:
            raise sc.ComposeError(
                "layer_dir unset and the scene is unsaved -- $HIP resolves to the "
                "launch directory, so the department layers would be written to "
                "%s, wherever this process happened to start; save the .hip or "
                "pass an explicit layer_dir" % base
            )

    return base_raw, base


def _set(node, parm_name: str, value, missed: Optional[List[str]] = None) -> bool:
    """Set a parm if present and unlocked. Returns True on success (used to
    detect missing/locked parms so the caller can report or fall back).

    A failed write is also recorded in ``missed`` (``<node type>.<parm>``, the
    core/parm_report.py convention) when a list is given: a caller that discards
    the False return otherwise reports 'created' for a parm that never landed."""
    p = node.parm(parm_name)
    if p is None:
        _log.debug("parm %r absent on %s", parm_name, node.path())
        if missed is not None:
            note_missing(missed, node, parm_name)
        return False
    if p.isLocked():
        _log.debug("parm %r locked on %s", parm_name, node.path())
        if missed is not None:
            note_missing(missed, node, parm_name)
        return False
    try:
        p.set(value)
        return True
    except Exception as e:
        _log.warning("parm %r set failed on %s: %s", parm_name, node.path(), e)
        if missed is not None:
            note_missing(missed, node, parm_name)
        return False


def build_karma_xpu_shot(
    stage_node,
    shot: str = "shot",
    resolution: Tuple[int, int] = (1920, 1080),
    engine: str = "xpu",
    layer_dir: Optional[str] = None,
    verify: bool = True,
) -> dict:
    """Scaffold a render-ready Karma XPU shot (PRD 7.1 / GAP-1).

    Builds: a render-strongest department sublayer stack
    [render, fx, lighting, animation, layout]; a camera wired as the render
    camera; a Karma ``karmarendersettings`` (engine=xpu) with camera + resolution
    + productName; synapse:* provenance; a display OUTPUT. Returns a result dict.

    All node ops go through the solaris_compose primitive (phantom-guarded). The
    handler owns the undo group + main-thread marshal. Department .usd files
    created on disk are reported in ``disk_writes`` and are NOT undoable --
    rollback never deletes artist files.

    Every guarded parm write that does not land is named in ``parms_missed``
    (empty list = every write landed). ``status`` is 'created' only when the
    write-critical parms landed: ``num_files`` and every ``filepathN`` (without
    them the composed layer stack is not the one this receipt claims) and
    ``engine`` (without it the render delegate is not the requested one).
    """
    if not HOU_AVAILABLE:
        raise sc.ComposeError("hou unavailable -- build_karma_xpu_shot needs the live bridge")

    import os
    from pxr import Sdf
    depts = list(DEPARTMENT_LAYERS_STRONGEST_FIRST)   # render..layout (conceptual strongest-first)
    created = []
    parms_missed: List[str] = []      # guarded writes that did not land (B1)
    critical_missed: List[str] = []   # subset that makes 'created' a lie

    # 1. Department sublayer stack via a `sublayer` LOP.
    # VERIFIED on 21.0.671: the sublayer LOP composes filepathN as STRONGEST
    # (last wins) -- the OPPOSITE of raw USD subLayerPaths. So fill the filepaths
    # WEAKEST-FIRST: filepath1=layout ... filepath5=render (render strongest).
    # M2-D: the compose tier creates real files on disk -- a resolver URI has
    # no filesystem dirname to makedirs into. Fail loud, never half-build.
    # GUARD: resolve to a sanctioned ABSOLUTE base before the first write; an
    # unsanctioned resolve raises to the caller rather than silently landing in
    # the process CWD (RES-F11 / TIDY-20). Runs before any node is created, so a
    # refusal leaves the scene and the filesystem untouched.
    base_raw, base = _resolve_layer_base(shot, layer_dir)
    if not os.path.isdir(base):
        os.makedirs(base)
    weakest_first = list(reversed(depts))             # [layout, animation, lighting, fx, render]
    dept_files = []
    dept_files_raw = []
    disk_writes = []  # files THIS call created (outside the undo system)
    for d in weakest_first:
        fp = base + "/" + d + ".usd"
        if not os.path.exists(fp):
            Sdf.Layer.CreateNew(fp).Save()
            disk_writes.append(fp)
        dept_files.append(fp)
        dept_files_raw.append(base_raw + "/" + d + ".usd")
    dept = sc.create_lop(stage_node, "sublayer", shot + "_dept_stack")
    created.append(dept)
    # R-027: num_files + every filepathN are write-critical -- if the count does
    # not land the sublayer LOP keeps its default (the strongest layer may be
    # absent), and if a filepath does not land the stack is silently wrong.
    if not _set(dept, "num_files", len(dept_files), parms_missed):
        critical_missed.append("num_files")
    # M2-D: PARMS keep the unexpanded tokens (the sublayer LOP expands $HIP
    # natively at cook) -- a pre-expanded absolute broke on any $HIP move.
    for i, fp_raw in enumerate(dept_files_raw, start=1):
        if not _set(dept, "filepath%d" % i, fp_raw, parms_missed):
            critical_missed.append("filepath%d" % i)

    # 2. Camera (render camera).
    cam = sc.create_lop(stage_node, "camera", shot + "_cam")
    created.append(cam)
    sc.wire(cam, dept)
    cam_prim = "/cameras/" + shot + "_cam"
    _set(cam, "primpath", cam_prim, parms_missed)
    _set(cam, "tz", 6.0, parms_missed)
    _set(cam, "ty", 1.0, parms_missed)
    _set(cam, "focalLength", 50.0, parms_missed)
    if _set(cam, "lookatenable", True, parms_missed):
        _set(cam, "lookatpositiony", 1.0, parms_missed)

    # 3. Karma XPU render settings (self-contained: engine/camera/resolution/product).
    krs = sc.create_lop(stage_node, "karmarendersettings", shot + "_karma_xpu")
    created.append(krs)
    sc.wire(krs, cam)
    rs_prim = "/Render/rendersettings"
    _set(krs, "primpath", rs_prim, parms_missed)
    # R-027: engine is write-critical -- a missed engine write leaves the
    # default delegate in place while the receipt claims the requested one.
    engine_set = _set(krs, "engine", engine, parms_missed)
    if not engine_set:
        critical_missed.append("engine")
    _set(krs, "camera", cam_prim, parms_missed)
    # A new node computes the height from the camera and keeps it locked until
    # the resolution menu's own callback has run (22.0.508).
    if _set(krs, "res_mode", "manual", parms_missed):
        krs.parm("res_mode").pressButton()
    _set(krs, "resolutionx", int(resolution[0]), parms_missed)
    _set(krs, "resolutiony", int(resolution[1]), parms_missed)
    # M2-D: keep $HIP unexpanded + add $F4 -- a pre-expanded token-free
    # productName wrote EVERY sequence frame to one file, overwriting itself.
    exr_raw = "$HIP/render/" + shot + ".$F4.exr"
    # S1207: the output image parm is 'picture' (label "Output Picture").
    # 'productName' on karmarendersettings is the Checkpoint File parm -- the
    # old write retargeted the checkpoint to an .exr path.
    _set(krs, "picture", exr_raw, parms_missed)
    # Author productName onto the RenderProduct prim too (BL-007), so the
    # product path holds even where the picture parm cannot be written.
    prodname = sc.make_pythonscript_lop(stage_node, shot + "_productname",
                                        parm_code(_PRODUCT_NAME_CODE, {"exr": exr_raw}))
    created.append(prodname)
    sc.wire(prodname, krs)
    product_via = "pythonscript:RenderProduct.productName"

    # 4. Provenance (synapse:* on a persistent node).
    prov_code = parm_code(_PROVENANCE_CODE, {
        "delegate": engine,
        # Fixed text: a caller's reason was the artist's request, and this goes into the USD.
        "reason": ("Karma %s default scaffold; CPU fallback for OSL/nested-dielectric/SSS/deep-volume" % engine),
        "order": list(depts),
    })
    prov = sc.make_pythonscript_lop(stage_node, shot + "_provenance", prov_code)
    created.append(prov)
    sc.wire(prov, prodname)

    # 5. OUTPUT null (display flag = terminal of the chain).
    out = sc.create_lop(stage_node, "null", "OUTPUT")
    created.append(out)
    sc.wire(out, prov)
    try:
        out.setGenericFlag(hou.nodeFlag.Display, True)
    except Exception:
        pass

    place_nodes(created)

    # Read back the composed stage (the [REAL] verifier reads through this) --
    # but read_stage(out) COOKS the LOP chain, and a cold-XPU first cook is heavy
    # enough to FREEZE the GUI (L8 §4; this crashed Houdini 2026-06-26). When the
    # caller only wants the scaffold built (verify=False), skip the synchronous
    # readback: the Display flag (set above) still drives a LAZY cook on the next
    # viewport redraw, during idle, off the build's critical path.
    if verify:
        rstage = sc.read_stage(out)
        errs = sc.composition_errors(rstage)
    else:
        errs = None

    result = {
        "status": "partial" if critical_missed else "created",
        "parms_missed": parms_missed,
        "critical_parms_missed": critical_missed,
        "nodes": [n.path() for n in created],
        "output": out.path(),
        "engine": engine,
        "engine_set": engine_set,
        "camera_prim": cam_prim,
        "rendersettings_prim": rs_prim,
        "product_path": exr_raw,
        "product_name_resolution": "cook-time (per-frame via hou.text.expandString)",
        "product_via": product_via,
        "layer_order_strongest_first": depts,
        "department_files_weakest_first": dept_files,
        "department_parm_paths": dept_files_raw,
        "disk_writes": disk_writes,
        "disk_writes_undoable": False,
        "composition_errors": errs,
    }
    pw = _path_warnings(layer_dir or "", context="layer_dir")
    if pw:
        result["path_warnings"] = pw
    return result


# ---------------------------------------------------------------------------
# Mile 3 -- matlib_bind (PRD 7.2 / GAP-2 / BL-008)
# ---------------------------------------------------------------------------

def ensure_mtlx_material(stage_node, name, prefix="/materials/", color=None,
                         input_node=None, shader_type=MTLX_STANDARD_SURFACE):
    """Create a materiallibrary + a MaterialX standard-surface material.

    Returns (material_prim_path, matlib_node). Recipe verified on 21.0.671:
    matpathprefix -> material prim path = prefix + name; shader via
    matlib.createNode(shader_type, name).
    """
    if not HOU_AVAILABLE:
        raise sc.ComposeError("hou unavailable -- ensure_mtlx_material needs the live bridge")
    matlib = sc.create_lop(stage_node, "materiallibrary", name + "_matlib")
    if input_node is not None:
        sc.wire(matlib, input_node)
    if not prefix.endswith("/"):
        prefix += "/"
    _set(matlib, "matpathprefix", prefix)
    sh = matlib.createNode(shader_type, name)
    if color is not None:
        for pn in ("base_color", "basecolor"):
            pt = sh.parmTuple(pn)
            if pt is not None:
                try:
                    pt.set(color)
                    break
                except Exception:
                    pass
    arrange_children(matlib)
    place_node(matlib)
    return prefix + name, matlib


def _expand_targets(stage, pattern: str, limit: int = 100000) -> List[str]:
    """Resolve a primpattern to concrete composed prim paths. Supports an exact
    path, a glob ('/geo/*'), or a USD-style type expression ('//Mesh').
    Traversal is bounded by `limit` (TERMINATION)."""
    import fnmatch
    import itertools
    if pattern.startswith("//"):
        type_name = pattern[2:]
        return [str(p.GetPath()) for p in itertools.islice(stage.Traverse(), limit)
                if p.GetTypeName() == type_name]
    if "*" in pattern or "?" in pattern:
        return [str(p.GetPath()) for p in itertools.islice(stage.Traverse(), limit)
                if fnmatch.fnmatch(str(p.GetPath()), pattern)]
    prim = stage.GetPrimAtPath(pattern)
    return [pattern] if (prim and prim.IsValid()) else []


# assignmaterial 'bindstrength#' menu tokens (22.0.400 + 22.0.429 catalogues).
_BIND_STRENGTH_TOKENS = ("fallback", "strong", "weak")


def bind_material(stage_node, material_path: str, targets, input_node=None,
                  strength: Optional[str] = None) -> dict:
    """Bind one material to a target prim set via an assignmaterial LOP (GAP-2).

    targets: a primpattern or list of them -- exact path, glob ('/geo/*'), or
    type expression ('//Mesh'). Binds on the COMPOSED prim path; the assignmaterial
    LOP is downstream so it wins by LIVRPS over a referenced asset's own binding.

    Verifies via ComputeBoundMaterial that EVERY resolved prim computes
    `material_path`, and reports patterns that matched nothing and prims that
    resolved to a different/no material (OBSERVABILITY -- never bind silently).
    """
    if not HOU_AVAILABLE:
        raise sc.ComposeError("hou unavailable -- bind_material needs the live bridge")
    from pxr import UsdShade
    if isinstance(targets, str):
        targets = [targets]
    if input_node is None:
        kids = stage_node.children()
        input_node = stage_node.displayNode() or (kids[-1] if kids else None)

    # The assignmaterial LOP groks exact paths + globs, but NOT '//Type'
    # expressions (verified live), so expand those to concrete prim paths on the
    # input (composed) stage before binding; pass globs/exact through unchanged.
    in_stage = sc.read_stage(input_node) if input_node is not None else None
    assign_pats, unmatched = [], []
    for pat in targets:
        if pat.startswith("//"):
            exp = _expand_targets(in_stage, pat) if in_stage is not None else []
            if not exp:
                unmatched.append(pat)
            assign_pats.extend(exp)
        else:
            assign_pats.append(pat)
    assign_pats = list(dict.fromkeys(assign_pats))  # dedup, preserve order

    # S1207: binding strength is the 'bindstrength#' menu (fallback | strong
    # | weak) on 22.0.400 and 22.0.429; there is no 'strength#' parm. A value
    # outside the menu is reported, never written and never dropped.
    strength_token = None
    strength_rejected = None
    if strength is not None and strength != "":
        token = str(strength).strip().lower()
        if token in _BIND_STRENGTH_TOKENS:
            strength_token = token
        else:
            strength_rejected = (
                "strength %r is not one of %s" % (strength, list(_BIND_STRENGTH_TOKENS))
            )

    parms_missed: List[str] = []
    if strength_rejected:
        # The requested strength never lands -- name it with the other misses.
        parms_missed.append("assignmaterial.bindstrength")
    assign = sc.create_lop(stage_node, "assignmaterial", "synapse_bind")
    if input_node is not None:
        sc.wire(assign, input_node)
    place_node(assign)
    _set(assign, "nummaterials", len(assign_pats), parms_missed)
    for i, pp in enumerate(assign_pats, start=1):
        _set(assign, "primpattern%d" % i, pp, parms_missed)
        _set(assign, "matspecmethod%d" % i, "path", parms_missed)
        _set(assign, "matspecpath%d" % i, material_path, parms_missed)
        _set(assign, "bindmethod%d" % i, "direct", parms_missed)
        if strength_token:
            _set(assign, "bindstrength%d" % i, strength_token, parms_missed)

    # Verify: expand the ORIGINAL targets on the RESULT stage + check binding.
    rstage = sc.read_stage(assign)
    verified = []
    all_bound = (len(unmatched) == 0)
    seen = set()
    for pat in targets:
        prims = _expand_targets(rstage, pat)
        if not prims and not pat.startswith("//"):
            unmatched.append(pat)
            all_bound = False
            continue
        for pp in prims:
            if pp in seen:
                continue
            seen.add(pp)
            res = UsdShade.MaterialBindingAPI(rstage.GetPrimAtPath(pp)).ComputeBoundMaterial()
            bm = res[0]
            bound = str(bm.GetPath()) if (bm and bm.GetPrim().IsValid()) else None
            ok = (bound == material_path)
            all_bound = all_bound and ok
            verified.append({"prim": pp, "bound": bound, "ok": ok})

    result = {
        "status": "bound" if all_bound else "partial",
        "assign_node": assign.path(),
        "material": material_path,
        "targets": targets,
        "all_bound": all_bound,
        "verified": verified,
        "unmatched_patterns": unmatched,
        "unbound": [v["prim"] for v in verified if not v["ok"]],
        "parms_missed": parms_missed,
    }
    if strength_rejected:
        result["strength_rejected"] = strength_rejected
    return result


# ---------------------------------------------------------------------------
# Mile 4 -- shot_render_ready (PRD 7.3 / GAP-3): the OBSERVABILITY tool
# ---------------------------------------------------------------------------

_GPRIM_TYPES = {
    "Mesh", "Sphere", "Cube", "Cylinder", "Capsule", "Cone", "Points",
    "BasisCurves", "NurbsCurves", "Volume", "PointInstancer",
}


def _product_name(attr):
    """The output path of a render product. Karma writes a picture path with a frame number in it as one
    value a frame, and a plain ``Get()`` then finds nothing."""
    from pxr import Usd
    if not (attr and attr.IsValid()):
        return ""
    if attr.Get():
        return str(attr.Get())
    now = None
    try:
        now = attr.Get(Usd.TimeCode(hou.frame())) if HOU_AVAILABLE else None
    except Exception:  # noqa: BLE001 -- then the first frame that has one
        logging.getLogger(__name__).debug("the frame was not read", exc_info=True)
    return str(now or attr.Get(Usd.TimeCode.EarliestTime()) or "")


def _assess_stage(stage, engine_hint=None, max_prims=5000,
                  render_settings_path=None, render_input_branch=None) -> dict:
    """Pure-pxr readiness assessment over E3. Returns {ready, engine, clauses,
    details}. Separated from assess_render_ready so it is testable on an
    in-memory Usd.Stage (no Houdini)."""
    from pxr import UsdShade, UsdRender, UsdGeom, UsdLux
    import os
    import itertools
    strict = render_settings_path is not None
    prims = (list(itertools.islice(stage.Traverse(), max_prims + 1))
             if strict else list(stage.Traverse()))
    clauses, details = {}, {}

    def setc(name, passed, info=None):
        clauses[name] = "pass" if passed else "fail"
        if info is not None:
            details[name] = info

    # Explicit-path mode is the recipe contract. Legacy callers retain their
    # older scope; they do not thereby satisfy the recipe P3 predicate.
    if strict:
        requested = stage.GetPrimAtPath(render_settings_path) if render_settings_path else None
        rs_prims = ([requested] if requested and requested.IsValid()
                    and requested.IsActive() and requested.IsDefined()
                    and requested.GetTypeName() == "RenderSettings" else [])
        details["render_settings_path"] = render_settings_path
        setc("traversal_complete", len(prims) <= max_prims,
             {"limit": max_prims, "observed": len(prims)})
    else:
        rs_prims = [p for p in prims if p.GetTypeName() == "RenderSettings"]
    if not rs_prims:
        setc("rendersettings", False, "no RenderSettings prim")
        setc("camera", False, "no RenderSettings -> no render camera")
    else:
        setc("rendersettings", True)
        crel = UsdRender.Settings(rs_prims[0]).GetCameraRel()
        tgts = list(crel.GetTargets()) if crel else []
        cam_ok = False
        if tgts:
            cp = stage.GetPrimAtPath(tgts[0])
            if strict:
                cam_ok = bool(len(tgts) == 1 and cp and cp.IsValid()
                              and cp.IsActive() and cp.IsDefined() and UsdGeom.Camera(cp))
            else:
                cam_ok = bool(cp and cp.IsValid() and cp.GetTypeName() == "Camera")
        details["camera_targets"] = [str(x) for x in tgts]
        setc("camera", cam_ok, None if cam_ok else "render camera unresolved (targets=%s)" % [str(x) for x in tgts])

    # 2. No composition errors.
    errs = [str(e) for e in stage.GetCompositionErrors()]
    setc("composition_errors", not errs, errs[:5] if errs else None)

    # 3. Every LOADED render-purpose gprim resolves a material (payload-aware:
    #    a prim behind an unloaded payload is flagged unloaded, not missing).
    unbound, unloaded, checked = [], [], 0
    for p in prims:
        if checked >= max_prims:
            break
        if p.GetTypeName() in _GPRIM_TYPES:
            checked += 1
            if not p.IsLoaded():
                unloaded.append(str(p.GetPath()))
                continue
            res = UsdShade.MaterialBindingAPI(p).ComputeBoundMaterial()
            bm = res[0]
            if not (bm and bm.GetPrim().IsValid()):
                unbound.append(str(p.GetPath()))
    setc("materials_bound", not unbound, {"unbound": unbound[:25]} if unbound else None)
    if unloaded:
        details["unloaded_payloads"] = unloaded[:25]

    # 4. productName parent dir writable (RenderProduct prims and/or the
    #    self-contained karmarendersettings RenderSettings.productName attr).
    names = []
    product_prims = [p for p in prims if p.GetTypeName() == "RenderProduct"]
    linked_vars = []
    if strict:
        products_rel = UsdRender.Settings(rs_prims[0]).GetProductsRel() if rs_prims else None
        product_targets = list(products_rel.GetTargets()) if products_rel else []
        product_prims = []
        product_errors = []
        for target in product_targets:
            product = stage.GetPrimAtPath(target)
            if not (product and product.IsActive() and product.IsDefined()
                    and product.GetTypeName() == "RenderProduct"):
                product_errors.append(str(target) + ": invalid RenderProduct")
                continue
            product_prims.append(product)
            product_schema = UsdRender.Product(product)
            output_attr = product_schema.GetProductNameAttr()
            if not (output_attr and output_attr.HasAuthoredValueOpinion() and _product_name(output_attr)):
                product_errors.append(str(target) + ": output not authored")
            vars_rel = product_schema.GetOrderedVarsRel()
            var_targets = list(vars_rel.GetTargets()) if vars_rel else []
            if not var_targets:
                product_errors.append(str(target) + ": no orderedVars")
            for var_target in var_targets:
                var = stage.GetPrimAtPath(var_target)
                if not (var and var.IsActive() and var.IsDefined()
                        and var.GetTypeName() == "RenderVar"):
                    product_errors.append(str(var_target) + ": invalid RenderVar")
                    continue
                schema = UsdRender.Var(var)
                attrs = (schema.GetSourceNameAttr(), schema.GetDataTypeAttr())
                if not all(a and a.HasAuthoredValueOpinion() and a.Get() for a in attrs):
                    product_errors.append(str(var_target) + ": sourceName/dataType not authored")
                linked_vars.append(str(var_target))
        setc("products_authored", bool(product_targets) and not product_errors,
             {"targets": [str(x) for x in product_targets], "errors": product_errors})
    for p in product_prims:
        if p.GetTypeName() == "RenderProduct":
            names.append(_product_name(UsdRender.Product(p).GetProductNameAttr()))
    for rsp in ([] if strict else rs_prims):
        names.append(_product_name(rsp.GetAttribute("productName")))
    names = [name for name in dict.fromkeys(names) if name]
    if not names:
        setc("output_path", False, "no productName (no RenderProduct / RenderSettings.productName)")
    else:
        bad = []
        for pn in names:
            ex = hou.text.expandString(pn) if (HOU_AVAILABLE and hasattr(hou, "text")) else pn
            d = os.path.dirname(ex) or "."
            if os.path.isdir(d):
                if not os.access(d, os.W_OK):
                    bad.append("%s (dir not writable)" % ex)
            else:
                par = os.path.dirname(d) or "."
                if not (os.path.isdir(par) and os.access(par, os.W_OK)):
                    bad.append("%s (parent dir missing/not writable)" % ex)
        setc("output_path", not bad, bad if bad else None)
        details["product_paths"] = names

    # 5. AOVs present as RenderVar prims.
    rv = linked_vars if strict else [str(p.GetPath()) for p in prims if p.GetTypeName() == "RenderVar"]
    setc("aovs", bool(rv), {"rendervars": rv} if rv else "no RenderVar prims (no AOVs configured)")

    if strict:
        lights = [str(p.GetPath()) for p in prims
                  if p.IsActive() and p.IsDefined() and p.HasAPI(UsdLux.LightAPI)]
        setc("two_authored_lights", len(lights) >= 2,
             {"count": len(lights), "paths": lights, "minimum": 2})
        branch = render_input_branch or {}
        expected = branch.get("expected", [])
        observed = branch.get("observed", [])
        edge_keys = ("src_id", "src_output", "dst_id", "dst_input")
        def edge_key(edge):
            return tuple(edge[k] for k in edge_keys)
        try:
            missing = [e for e in expected if edge_key(e) not in {edge_key(o) for o in observed}]
            branch_ok = bool(expected) and not missing and branch.get("complete") is True
        except (KeyError, TypeError):
            missing, branch_ok = list(expected), False
        setc("render_input_branch", branch_ok,
             {"expected": expected, "observed": observed, "missing": missing,
              "complete": branch.get("complete", False)})

    # 6. No XPU-incompatible content under an XPU delegate. v1 detects the
    #    tractable subset (OSL shaders + Volume prims); nested-dielectric/SSS
    #    are NOT auto-detected (would need shader-graph analysis).
    engine = engine_hint
    if engine is None:
        for rsp in rs_prims:
            for an in ("karma:engine", "engine"):
                a = rsp.GetAttribute(an)
                if a and a.IsValid() and a.Get():
                    engine = str(a.Get())
                    break
            if engine:
                break
    if engine and "xpu" in str(engine).lower():
        issues = []
        for p in prims[:max_prims]:
            if p.GetTypeName() == "Volume":
                issues.append("%s (Volume -- deep volumes weak on XPU)" % p.GetPath())
            sh = UsdShade.Shader(p)
            if sh.GetPrim().IsValid():
                ida = sh.GetIdAttr()
                sid = str(ida.Get()) if (ida and ida.Get()) else ""
                if "osl" in sid.lower():
                    issues.append("%s (OSL shader '%s' -- unsupported on XPU)" % (p.GetPath(), sid))
        setc("xpu_compatible", not issues, issues[:25] if issues else None)
        details["xpu_detection_scope"] = "v1: OSL shaders + Volume prims; nested-dielectric/SSS not auto-detected"
    else:
        clauses["xpu_compatible"] = "n/a"

    ready = all(v == "pass" for v in clauses.values() if v in ("pass", "fail"))
    return {"ready": ready, "engine": engine, "clauses": clauses, "details": details}


def _resolve_read_stage(node):
    """Resolve a /stage LopNetwork (-> display node) or a LOP node to its
    composed read-only Usd.Stage."""
    if isinstance(node, hou.LopNetwork):
        dn = node.displayNode()
        if dn is None:
            kids = node.children()
            dn = kids[-1] if kids else None
        if dn is None:
            raise sc.StageUnavailableError("%s is empty" % node.path())
        return sc.read_stage(dn)
    return sc.read_stage(node)


def assess_render_ready(stage_node, engine_hint=None, max_prims=5000,
                        render_settings_path=None, render_input_branch=None) -> dict:
    """Render-readiness report over E3 (PRD 7.3 / GAP-3). Read-only -- composes
    nothing. Returns {ready, engine, clauses, details}; each false clause names
    the offending prim/path. Turns BL-007/008 from silent into a pre-flight report.
    """
    if not HOU_AVAILABLE:
        raise sc.ComposeError("hou unavailable -- assess_render_ready needs the live bridge")
    return _assess_stage(_resolve_read_stage(stage_node), engine_hint=engine_hint,
                         max_prims=max_prims, render_settings_path=render_settings_path,
                         render_input_branch=render_input_branch)
