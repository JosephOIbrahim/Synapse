"""Houdini 22 simulation recipes: small MPM networks, a versioned File Cache, a TOPs wedge.

Every builder takes a parent ``hou`` node plus options, builds a network, and returns a
dict::

    {"recipe": str,
     "nodes":  {role: node_path},
     "types":  {role: resolved_type_name},
     "parms":  [{"node": path, "parm": name, "value": value}, ...],   # every set, in order
     "notes":  [str, ...],
     ...recipe-specific keys (qc limits, version, wedge values)}

Rules the code enforces:

* Node types are resolved at runtime with ``resolve_type`` (highest installed version of a
  base name, deprecated versions last). No ``::N.0`` is hard-coded, because builds differ.
* Every parm write goes through ``set_parm`` / ``set_menu``. A parm that does not exist
  raises ``ParmMissingError``; a menu token that is not on the menu raises
  ``MenuTokenError``. Nothing is skipped silently.
* Menu parms are set by token string (``parm.set("token")``), never by index: on
  22.0.508 an int is read as the token where the tokens are numbers.
* Builders never cook and never write to disk. A cache write goes only through
  ``synapse.sims.cache_control`` (which plans the version folder and runs one background
  job); this module builds the File Cache and leaves the version to that plan.

Evidence for names and tokens: ``rag/catalog/h22.0.508/{Sop,Top,Object}.json`` (live dump
of 22.0.508). Anything that dump could not settle is listed in ``PROBE_TARGETS`` for
``tests/assay_h22_sims_probe.py`` to observe on a real build. Starting values (sizes,
densities, stiffness) are small CPU-test guesses, not production settings.

H22-only. ``hou`` is imported lazily, or passed in as ``hou_module`` (tests use a fake).
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from . import cache_job as _cache_job

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- errors


class RecipeError(RuntimeError):
    """A recipe could not build what it was asked to build."""


class TypeNotInstalledError(RecipeError):
    """No installed node type matches the requested base name."""


class ParmMissingError(RecipeError):
    """The node has no parm (or parm tuple) of that name, or the component count differs."""


class MenuTokenError(RecipeError):
    """The menu parm exists but the requested token is not one of its items."""


# --------------------------------------------------------------------------- probe targets

# Everything earlier notes marked UNVERIFIED (or that the 22.0.508 catalogue could not
# settle) that these recipes touch. ``tests/assay_h22_sims_probe.py`` observes each "probe"
# kind on a live build; "cook" kinds are observed by ``tests/assay_h22_sims_cook.py``.
PROBE_TARGETS: Dict[str, Dict[str, Any]] = {
    "mpmsource.materialpreset.tokens": {
        "kind": "menu", "category": "Sop", "type": "mpmsource", "parm": "materialpreset",
        "question": "Menu tokens and labels of Material Preset (the catalogue dump has none: "
                    "the menu is generated).",
        "recipe_use": "not set; recipes set materialtype and material parms directly",
    },
    "mpmsource.materialpreset.applies_on_set": {
        "kind": "preset_apply", "category": "Sop", "type": "mpmsource", "parm": "materialpreset",
        "watch": ["materialtype", "density", "e", "eexp"],
        "question": "Does parm.set() on Material Preset rewrite the material parms, or does "
                    "only the UI callback do that?",
        "recipe_use": "decides whether a recipe may set the preset instead of materialtype",
    },
    "mpmsource.eexp.backing": {
        "kind": "menu", "category": "Sop", "type": "mpmsource", "parm": "eexp",
        "question": "Stiffness exponent menu: tokens and template type (int index vs string).",
        "recipe_use": "mpm_jello_drop sets eexp by token",
    },
    "ropfetch.pdg_cachemode.tokens": {
        "kind": "menu", "category": "Top", "type": "ropfetch", "parm": "pdg_cachemode",
        "question": "Cache Mode tokens/labels (Automatic / Read Files / Write Files ...).",
        "recipe_use": "wedge_sim_cache leaves the default unless cache_mode_label is given",
    },
    "ropfetch.pdg_workitemgeneration.tokens": {
        "kind": "menu", "category": "Top", "type": "ropfetch", "parm": "pdg_workitemgeneration",
        "question": "Generate When tokens/labels.",
        "recipe_use": "not set",
    },
    "filecache.bare_name": {
        "kind": "bare_name", "category": "Sop", "type": "filecache",
        "question": "Does createNode('filecache') resolve to filecache::2.0 on this build?",
        "recipe_use": "recipes use resolve_type instead, so this is informational",
    },
    "filecache.constructed_layout": {
        "kind": "filecache_layout", "category": "Sop", "type": "filecache",
        "question": "Constructed path with versioning on: basedir/basename/v<N>/"
                    "basename_v<N>.<F4>.bgeo.sc?",
        "recipe_use": "cache_control's plan reads the v<N> folders under basedir/basename",
    },
    "filecache.wedgeindex_outside_cook": {
        "kind": "wedgeindex_eval", "category": "Sop", "type": "filecache",
        "question": "What does a basename holding `@wedgeindex` evaluate to outside a cook?",
        "recipe_use": "the assay never evaluates it outside a cook; it reads folders on disk",
    },
    "topnet.default_children": {
        "kind": "topnet_children", "category": "Object", "type": "topnet",
        "question": "Does createNode('topnet') from HOM add a localscheduler child?",
        "recipe_use": "wedge_sim_cache reuses one if present, else creates one",
    },
    "opencl.device": {
        "kind": "ocl_device",
        "question": "Which OpenCL device does this session use? HOUDINI_OCL_DEVICETYPE=CPU "
                    "(set by the runner) is not in the local H22 help: UNVERIFIED that it "
                    "forces the CPU.",
        "recipe_use": "the cook assay records the observed device before and after the "
                      "cooks; a non-CPU device fails the MPM cook items unless "
                      "--allow-non-cpu",
    },
    "mpmcontainer.no_input_uses_size_center": {
        "kind": "cook",
        "question": "With no input, does the Axis-Aligned BBox container use size/center?",
        "recipe_use": "both MPM recipes leave the container input empty",
    },
    "mpmsolver.written_attributes": {
        "kind": "cook",
        "question": "Point/detail attributes actually written (Jp vs jp, substepcount, ...).",
        "recipe_use": "QC requires P, v, id; the rest is recorded",
    },
    "wedge.value_list_count": {
        "kind": "cook",
        "question": "With a Value List wedge, does the item count follow wedgecount?",
        "recipe_use": "wedge_sim_cache sets wedgecount = len(values)",
    },
    "filecache.hardenbasename_under_ropfetch": {
        "kind": "cook",
        "question": "Does the Save callback harden a wedge basename inside a ROP Fetch job?",
        "recipe_use": "wedge caches set hardenbasename=0; the cook assay checks one folder "
                      "per wedge",
    },
}

# --------------------------------------------------------------------------- type resolution

# One parser for type names, shared with the cache job.
split_type_name = _cache_job.split_type_name


def pick_highest_type(names: Iterable[str], base: str,
                      deprecated: Iterable[str] = ()) -> Optional[str]:
    """Pick the best installed type for ``base`` from ``names``.

    Only un-namespaced names whose base matches count (``labs::filecache`` never wins).
    Non-deprecated beats deprecated; then the highest version (an unversioned name counts
    as version 1); on a tie an explicit version wins.
    """
    dep = set(deprecated)
    best = None
    best_key = None
    for n in names:
        ns, b, ver = split_type_name(n)
        if ns or b != base:
            continue
        key = (n not in dep, ver or (1,), bool(ver))
        if best_key is None or key > best_key:
            best, best_key = n, key
    return best


def _import_hou(hou_module=None):
    if hou_module is not None:
        return hou_module
    import hou  # noqa: WPS433 -- lazy: only inside a Houdini session
    return hou


def _category(hou, category):
    if isinstance(category, str):
        cats = hou.nodeTypeCategories()
        if category not in cats:
            raise TypeNotInstalledError(f"no node type category {category!r} on this build")
        return cats[category]
    return category


def _is_deprecated(node_type) -> bool:
    fn = getattr(node_type, "deprecated", None)
    try:
        return bool(fn()) if callable(fn) else False
    except Exception as exc:  # noqa: BLE001 -- a type that cannot answer is treated as current
        logger.debug("not known whether %r is deprecated: %s", node_type, exc)
        return False


def installed_versions(category, base: str, hou_module=None) -> List[str]:
    """Every installed un-namespaced type name for ``base`` in ``category``, sorted."""
    hou = _import_hou(hou_module)
    cat = _category(hou, category)
    out = []
    for n in cat.nodeTypes().keys():
        ns, b, _v = split_type_name(n)
        if not ns and b == base:
            out.append(n)
    return sorted(out)


def resolve_type(category, base: str, hou_module=None) -> str:
    """Return the highest installed version of ``base`` in ``category``.

    ``category`` is a ``hou.NodeTypeCategory`` or its name ("Sop", "Top", "Object").
    Raises ``TypeNotInstalledError`` when nothing matches, or when ``hou.nodeType`` cannot
    find the picked name again.
    """
    hou = _import_hou(hou_module)
    cat = _category(hou, category)
    types = cat.nodeTypes()
    deprecated = [n for n, t in types.items() if _is_deprecated(t)]
    pick = pick_highest_type(types.keys(), base, deprecated)
    if pick is None:
        raise TypeNotInstalledError(
            f"no installed {getattr(cat, 'name', lambda: category)()} type named {base!r}")
    if hou.nodeType(cat, pick) is None:
        raise TypeNotInstalledError(f"hou.nodeType could not find {pick!r}")
    return pick


# --------------------------------------------------------------------------- parm helpers


def _enum_name(value) -> str:
    fn = getattr(value, "name", None)
    if callable(fn):
        try:
            return str(fn())
        except Exception as exc:  # noqa: BLE001 -- the text of the value is used instead
            logger.debug("%r has no name: %s", value, exc)
    return str(value).rsplit(".", 1)[-1]


def _jsonable(value):
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


class _Recorder:
    def __init__(self, recipe: str):
        self.result: Dict[str, Any] = {"recipe": recipe, "nodes": {}, "types": {},
                                       "parms": [], "notes": []}

    def node(self, role: str, node) -> None:
        self.result["nodes"][role] = node.path()
        self.result["types"][role] = node.type().name()

    @property
    def parms(self) -> List[Dict[str, Any]]:
        return self.result["parms"]

    def note(self, text: str) -> None:
        self.result["notes"].append(text)


def set_parm(node, name: str, value, record: Optional[List[Dict[str, Any]]] = None):
    """Set a parm, or a parm tuple when ``value`` is a list/tuple. Raise if it is absent.

    The write is appended to ``record`` (when given) as {"node", "parm", "value"}.
    """
    if isinstance(value, (list, tuple)):
        pt = node.parmTuple(name)
        if pt is None:
            raise ParmMissingError(f"{node.path()} has no parm tuple {name!r}")
        if len(pt) != len(value):
            raise ParmMissingError(f"{node.path()}/{name} has {len(pt)} components, "
                                   f"got {len(value)} values")
        pt.set(tuple(value))
    else:
        p = node.parm(name)
        if p is None:
            hint = " (it is a tuple; pass a list)" if node.parmTuple(name) is not None else ""
            raise ParmMissingError(f"{node.path()} has no parm {name!r}{hint}")
        p.set(value)
    if record is not None:
        record.append({"node": node.path(), "parm": name, "value": _jsonable(value)})
    return node


def set_menu(node, name: str, token: str, record: Optional[List[Dict[str, Any]]] = None):
    """Set a menu parm by its token string. Raise if the parm or the token is absent.

    Always ``parm.set(token)`` (measured on 22.0.508: by position is wrong where the tokens
    are numbers). The value is read back and must match the token.
    """
    p = node.parm(name)
    if p is None:
        raise ParmMissingError(f"{node.path()} has no parm {name!r}")
    items = list(p.menuItems())
    if token not in items:
        raise MenuTokenError(f"{node.path()}/{name}: token {token!r} not in menu {items!r}")
    p.set(token)
    if p.evalAsString() != token:
        raise MenuTokenError(f"{node.path()}/{name}: set {token!r} but read back "
                             f"{p.evalAsString()!r}")
    if record is not None:
        record.append({"node": node.path(), "parm": name, "value": token})
    return node


def clear_keyframes(node, name: str) -> None:
    """Delete the keyframes on every component of a parm tuple, so ``set`` takes.

    A new ROP Fetch's ``range`` holds $FSTART/$FEND keyframes that ``set()`` does not
    replace (measured on 22.0.508)."""
    pt = node.parmTuple(name)
    if pt is None:
        raise ParmMissingError(f"{node.path()} has no parm tuple {name!r}")
    for part in pt:
        part.deleteAllKeyframes()


def create(parent, base: str, name: str, rec: _Recorder, role: str, hou_module=None):
    """Create the highest installed version of ``base`` inside ``parent``; record it."""
    tname = resolve_type(parent.childTypeCategory(), base, hou_module)
    node = parent.createNode(tname, name)
    if node.type().name() != tname:
        raise RecipeError(f"asked for {tname!r}, got {node.type().name()!r}")
    rec.node(role, node)
    return node


def _require_sop_parent(parent) -> None:
    cat = _enum_name(parent.childTypeCategory())
    if cat != "Sop":
        raise RecipeError(f"{parent.path()} holds {cat} nodes; MPM recipes need a SOP network")


def _flag_output(node) -> None:
    for fn in ("setDisplayFlag", "setRenderFlag"):
        f = getattr(node, fn, None)
        if callable(f):
            f(True)


# --------------------------------------------------------------------------- MPM recipes

# The parm names each recipe writes, by base type. The probe asserts they exist live.
EXPECTED_PARMS: Dict[str, Tuple[str, ...]] = {
    "box": ("size", "t"),
    "mpmcontainer": ("particlesep", "gridscale", "startframe", "size", "center"),
    "mpmsource": ("emissiontype", "geotype", "materialtype", "density", "sandfrictionangle",
                  "e", "eexp", "initialvelocity"),
    "mpmcollider": ("type", "response", "voxelsizeoverride", "voxelsize", "friction"),
    "mpmsolver": ("groundactive", "groundpos", "substeprange", "exportv", "exportid",
                  "exportpscale", "exportjp", "exportsubstepcount", "deterministic",
                  "kerneloptions"),
    "filecache": ("filemethod", "basedir", "basename", "enableversion", "version",
                  "timedependent", "trange", "cachesim", "initsim", "f", "filetype",
                  "missingframe", "mkpath", "loadfromdisk", "hardenbasename",
                  "cachedir", "sopoutput"),
    "vellumio": ("filemethod", "basedir", "basename", "enableversion", "version",
                 "timedependent", "trange", "cachesim", "initsim", "f", "filetype",
                 "missingframe", "mkpath", "loadfromdisk", "hardenbasename",
                 "cachedir", "sopoutput", "storage"),
    "topnet": ("topscheduler",),
    "localscheduler": ("maxprocsmenu", "maxprocs"),
    "wedge": ("wedgecount", "wedgeattributes", "name1", "type1", "wedgetype1",
              "exportchannel1", "channel1", "valuetype1", "values1", "floatvalue1_1"),
    "ropfetch": ("roppath", "framegeneration", "range", "batchall", "useoppath", "oppath"),
    "waitforall": (),
    "null": (),
}

# Kernel Options for every MPM solver a recipe makes: a single space, so no option at all. Its
# default on the processor, -cl-opt-disable, leaves all grains standing still along Z
# (22.0.508). Without options processor and graphics card agree. An empty text does the same.
MPM_KERNEL_OPTIONS = " "

# Point attributes the QC requires on every MPM recipe (solver Output toggles we set on).
MPM_REQUIRED_POINT_ATTRIBS = ("P", "v", "id")


def _mpm_core(parent, rec: _Recorder, *, name: str, particlesep: float,
              container_size: Sequence[float], container_center: Sequence[float],
              start_frame: int, substep_max: int, hou_module=None):
    container = create(parent, "mpmcontainer", f"{name}_container", rec, "container",
                       hou_module)
    set_parm(container, "particlesep", float(particlesep), rec.parms)
    set_parm(container, "gridscale", 2.0, rec.parms)
    set_parm(container, "startframe", int(start_frame), rec.parms)
    set_parm(container, "size", [float(x) for x in container_size], rec.parms)
    set_parm(container, "center", [float(x) for x in container_center], rec.parms)
    rec.note("container has no input: size/center define the domain (PROBE_TARGETS "
             "mpmcontainer.no_input_uses_size_center)")
    solver = create(parent, "mpmsolver", f"{name}_solver", rec, "solver", hou_module)
    set_parm(solver, "substeprange", [1, int(substep_max)], rec.parms)
    set_parm(solver, "kerneloptions", MPM_KERNEL_OPTIONS, rec.parms)
    for toggle in ("exportv", "exportid", "exportpscale", "exportjp", "exportsubstepcount",
                   "deterministic"):
        set_parm(solver, toggle, 1, rec.parms)
    return container, solver


def _box(parent, rec, role, name, size, center, hou_module=None):
    box = create(parent, "box", name, rec, role, hou_module)
    set_parm(box, "size", [float(x) for x in size], rec.parms)
    set_parm(box, "t", [float(x) for x in center], rec.parms)
    return box


def _mpm_qc(rec, *, container_size, container_center, floor_y, particlesep,
            max_speed, start_frame):
    half = [float(s) / 2.0 for s in container_size]
    margin = 2.0 * float(particlesep)
    rec.result["qc"] = {
        "box_min": [float(c) - h - margin for c, h in zip(container_center, half)],
        "box_max": [float(c) + h + margin for c, h in zip(container_center, half)],
        "floor_y": float(floor_y) - margin,
        "max_speed": float(max_speed),
        "required_point_attribs": list(MPM_REQUIRED_POINT_ATTRIBS),
        "stuck_eps": 1e-6,
        "start_frame": int(start_frame),
    }


def mpm_sand_pile(parent, *, name: str = "sand_pile", particlesep: float = 0.04,
                  source_size: float = 0.4, source_center=(0.0, 0.5, 0.0),
                  ground_y: float = 0.0, friction_angle: float = 30.0,
                  density: float = 1600.0, start_frame: int = 1, substep_max: int = 200,
                  container_size=(3.0, 3.0, 3.0), container_center=(0.0, 1.5, 0.0),
                  hou_module=None) -> Dict[str, Any]:
    """Sand block dropped on a static box collider: mpmsource/mpmcontainer/mpmcollider/mpmsolver.

    About (source_size / particlesep)^3 = 1000 points at the defaults: CPU-test sized.
    The solver's own ground plane is switched off so the collider is what holds the sand.
    """
    _require_sop_parent(parent)
    rec = _Recorder("mpm_sand_pile")
    container, solver = _mpm_core(parent, rec, name=name, particlesep=particlesep,
                                  container_size=container_size,
                                  container_center=container_center,
                                  start_frame=start_frame, substep_max=substep_max,
                                  hou_module=hou_module)
    src_geo = _box(parent, rec, "source_geo", f"{name}_source_geo",
                   (source_size,) * 3, source_center, hou_module)
    source = create(parent, "mpmsource", f"{name}_source", rec, "source", hou_module)
    source.setInput(0, src_geo)
    source.setInput(1, container)
    set_menu(source, "emissiontype", "once", rec.parms)
    set_menu(source, "geotype", "0", rec.parms)             # Volume
    set_menu(source, "materialtype", "sandy", rec.parms)
    set_parm(source, "density", float(density), rec.parms)
    set_parm(source, "sandfrictionangle", float(friction_angle), rec.parms)
    rec.note("materialpreset is not set: its tokens are UNVERIFIED (PROBE_TARGETS)")

    gsize = (container_size[0] * 0.8, 0.2, container_size[2] * 0.8)
    ground_geo = _box(parent, rec, "ground_geo", f"{name}_ground_geo", gsize,
                      (container_center[0], float(ground_y) - 0.1, container_center[2]),
                      hou_module)
    ground = create(parent, "mpmcollider", f"{name}_ground", rec, "collider", hou_module)
    ground.setInput(0, ground_geo)
    ground.setInput(1, container)
    set_menu(ground, "type", "0", rec.parms)                 # Static
    set_menu(ground, "response", "bounce", rec.parms)
    set_parm(ground, "voxelsizeoverride", 1, rec.parms)
    set_parm(ground, "voxelsize", float(particlesep), rec.parms)
    set_parm(ground, "friction", 1.0, rec.parms)

    solver.setInput(0, source)
    solver.setInput(1, ground)
    solver.setInput(2, container)
    set_parm(solver, "groundactive", 0, rec.parms)

    out = create(parent, "null", f"OUT_{name}", rec, "output", hou_module)
    out.setInput(0, solver)
    _flag_output(out)
    rec.result["sim_node"] = out.path()
    _mpm_qc(rec, container_size=container_size, container_center=container_center,
            floor_y=ground_y, particlesep=particlesep, max_speed=20.0,
            start_frame=start_frame)
    return rec.result


def mpm_jello_drop(parent, *, name: str = "jello_drop", particlesep: float = 0.03,
                   source_size: float = 0.3, source_center=(0.0, 0.8, 0.0),
                   density: float = 1000.0, stiffness: float = 2.0,
                   stiffness_exp_token: str = "4", start_frame: int = 1,
                   substep_max: int = 200, container_size=(2.0, 2.0, 2.0),
                   container_center=(0.0, 1.0, 0.0), hou_module=None) -> Dict[str, Any]:
    """Soft elastic block dropped on the solver's ground plane (no collider node).

    Picked over a water drop as the cheaper second recipe: an elastic material with a
    low Young's modulus (2 x 10^4 Pa here) needs fewer substeps than a nearly
    incompressible liquid, and it needs no cup collider. About 1000 points at defaults.
    """
    _require_sop_parent(parent)
    rec = _Recorder("mpm_jello_drop")
    container, solver = _mpm_core(parent, rec, name=name, particlesep=particlesep,
                                  container_size=container_size,
                                  container_center=container_center,
                                  start_frame=start_frame, substep_max=substep_max,
                                  hou_module=hou_module)
    src_geo = _box(parent, rec, "source_geo", f"{name}_source_geo",
                   (source_size,) * 3, source_center, hou_module)
    source = create(parent, "mpmsource", f"{name}_source", rec, "source", hou_module)
    source.setInput(0, src_geo)
    source.setInput(1, container)
    set_menu(source, "emissiontype", "once", rec.parms)
    set_menu(source, "geotype", "0", rec.parms)             # Volume
    set_menu(source, "materialtype", "elastic", rec.parms)
    set_parm(source, "density", float(density), rec.parms)
    set_parm(source, "e", float(stiffness), rec.parms)
    set_menu(source, "eexp", stiffness_exp_token, rec.parms)
    set_parm(source, "initialvelocity", [0.0, 0.0, 0.0], rec.parms)

    solver.setInput(0, source)
    solver.setInput(2, container)
    set_parm(solver, "groundactive", 1, rec.parms)
    set_parm(solver, "groundpos", [0.0, 0.0, 0.0], rec.parms)

    out = create(parent, "null", f"OUT_{name}", rec, "output", hou_module)
    out.setInput(0, solver)
    _flag_output(out)
    rec.result["sim_node"] = out.path()
    _mpm_qc(rec, container_size=container_size, container_center=container_center,
            floor_y=0.0, particlesep=particlesep, max_speed=20.0, start_frame=start_frame)
    return rec.result


# --------------------------------------------------------------------------- caching

_VERSION_DIR = re.compile(r"^v(\d+)$")


def next_free_version(names: Iterable[str]) -> int:
    """One more than the highest ``v<N>`` folder name in ``names`` (1 when there is none).

    Monotonic on purpose: an empty ``v3`` is still skipped, so a version number is never
    reused once it has been handed out.
    """
    found = [int(m.group(1)) for n in names for m in [_VERSION_DIR.match(n)] if m]
    return max(found, default=0) + 1


def next_free_version_multi(listing: Mapping[str, Iterable[str]]) -> int:
    """``next_free_version`` across several base folders (one per wedge)."""
    names: List[str] = []
    for entries in listing.values():
        names.extend(entries)
    return next_free_version(names)


def safe_node_name(text: str) -> str:
    out = re.sub(r"[^A-Za-z0-9_]", "_", text).strip("_") or "node"
    return out if not out[0].isdigit() else f"n_{out}"


def _listdir_or_empty(listdir: Callable[[str], List[str]], path: str) -> List[str]:
    try:
        return list(listdir(path))
    except (FileNotFoundError, NotADirectoryError):
        return []


def cache_sim_versioned(sim_node, *, name: Optional[str] = None, frame_range=(1, 24),
                        basedir: str = "$HIP/geo", basename: str = "$HIPNAME.$OS",
                        rewire_outputs: bool = True, cache_type: str = "filecache",
                        streams: int = 1, hou_module=None) -> Dict[str, Any]:
    """Put a File Cache (2.0 or later) after ``sim_node``: constructed path, versioning on.

    ``cache_type`` is "filecache" or "vellumio" (Vellum I/O, which has the File Cache's path
    parameters and holds geometry and constraints in one file per frame). ``streams`` is how
    many of the simulation's outputs run through it: output N goes to input N.

    Convention: ``filemethod=constructed``, ``basedir=$HIP/geo``,
    ``basename=$HIPNAME.$OS`` (the node name is the semantic part), versioning on,
    ``cachesim=1`` and ``initsim=1`` for a sim, Frame Range, missing frames are an error.
    The version number is not picked here: ``cache_control.start`` / ``estimate`` plan it
    (always a version folder that holds no files). Never cooks, saves or writes.
    """
    parent = sim_node.parent()
    rec = _Recorder("cache_sim_versioned")
    node_name = safe_node_name(name or f"{sim_node.name()}_cache")
    downstream = []
    if rewire_outputs:
        for conn in sim_node.outputConnections():
            # Which of the simulation's outputs the wire leaves only matters with several.
            stream = conn.outputIndex() if streams > 1 else 0
            if stream < streams:
                downstream.append((conn.outputNode(), conn.inputIndex(), stream))
    cache = create(parent, cache_type, node_name, rec, "cache", hou_module)
    if not _cache_job.is_file_cache(cache):
        raise RecipeError(f"{cache.path()} is {cache.type().name()!r}: cache_control needs "
                          f"File Cache or Vellum I/O 2.0 or later")
    cache.setInput(0, sim_node)
    for stream in range(1, streams):
        cache.setInput(stream, sim_node, stream)
    for node, index, stream in downstream:
        if stream:
            node.setInput(index, cache, stream)
        else:
            node.setInput(index, cache)
    rec.result["rewired"] = [n.path() for n, _i, _s in downstream]

    start, end = int(frame_range[0]), int(frame_range[1])
    set_menu(cache, "filemethod", "constructed", rec.parms)
    set_parm(cache, "basedir", basedir, rec.parms)
    set_parm(cache, "basename", basename, rec.parms)
    set_parm(cache, "hardenbasename", 1, rec.parms)
    set_parm(cache, "enableversion", 1, rec.parms)
    set_parm(cache, "timedependent", 1, rec.parms)
    set_menu(cache, "trange", "normal", rec.parms)
    clear_keyframes(cache, "f")          # $FSTART/$FEND expressions would keep the old range
    set_parm(cache, "f", [float(start), float(end), 1.0], rec.parms)
    set_parm(cache, "cachesim", 1, rec.parms)
    set_parm(cache, "initsim", 1, rec.parms)
    set_menu(cache, "filetype", ".bgeo.sc", rec.parms)
    set_menu(cache, "missingframe", "error", rec.parms)
    set_parm(cache, "mkpath", 1, rec.parms)
    set_parm(cache, "loadfromdisk", 0, rec.parms)
    if cache_type == "vellumio":
        set_menu(cache, "storage", "packed", rec.parms)      # geometry and constraints
    rec.note("version is planned by cache_control at write time (a folder with no files)")
    rec.result["frame_range"] = [start, end]
    rec.result["cache_node"] = cache.path()
    return rec.result


# --------------------------------------------------------------------------- TOPs wedge


def wedge_attribute_name(parm_path: str) -> str:
    """A wedge attribute name from a parm path: ``/obj/a/src/sandfrictionangle`` ->
    ``sandfrictionangle``."""
    return safe_node_name(parm_path.rstrip("/").rsplit("/", 1)[-1]).lower()


def wedge_basename(base: str = "$HIPNAME.$OS") -> str:
    """The cache basename with the wedge index in it, so wedges never share a folder."""
    return f"{base}.w`@wedgeindex`"


def wedge_sim_cache(parent, cache_node, *, sim_parm: str, values: Sequence[float],
                    frame_range=(1, 24), name: str = "wedge_sim", max_parallel: int = 1,
                    cache_mode_label: Optional[str] = None,
                    listdir: Callable[[str], List[str]] = os.listdir,
                    hou_module=None) -> Dict[str, Any]:
    """topnet: wedge (Value List, push mode into ``sim_parm``) -> ropfetch -> waitforall.

    The ROP Fetch points at ``cache_node`` with ``batchall=1``, so each wedge is one work
    item that simulates the whole frame range in order. The cache basename gets
    ``.w`@wedgeindex``` (and ``hardenbasename=0``) so every wedge writes its own folder; the
    version is set once, past every existing wedge folder's versions. Never cooks.

    Build only: SYNAPSE does not cook this network. Its writes would bypass
    ``cache_control`` (one File Cache, one job, the artist's yes), so cooking it stays the
    artist's own act in the TOP network.
    """
    hou = _import_hou(hou_module)
    if not values:
        raise RecipeError("values is empty: pass at least one value to wedge over")
    if hou.parm(sim_parm) is None:
        raise ParmMissingError(f"sim parm {sim_parm!r} does not exist")
    ctype = cache_node.type().name()
    if not _cache_job.is_file_cache(cache_node):
        raise RecipeError(f"{cache_node.path()} is {ctype!r}, not a File Cache or Vellum I/O "
                          f"(2.0 or later)")
    cachesim = cache_node.parm("cachesim")
    if cachesim is None or int(cachesim.eval()) != 1:
        raise RecipeError(f"{cache_node.path()} is not in Simulation mode (cachesim)")

    rec = _Recorder("wedge_sim_cache")
    rec.node("cache", cache_node)

    # cache: per-wedge folder, version past every existing wedge folder
    prefix = cache_node.parm("basename").evalAsString()          # e.g. scene.sand_cache
    base_raw = cache_node.parm("basename").unexpandedString()
    if "@wedgeindex" in base_raw:
        raise RecipeError(f"{cache_node.path()} basename already holds @wedgeindex")
    basedir = cache_node.parm("basedir").evalAsString()
    listing = {}
    for entry in _listdir_or_empty(listdir, basedir):
        if entry.startswith(prefix + ".w"):
            listing[entry] = _listdir_or_empty(listdir, basedir.rstrip("/\\") + "/" + entry)
    version = next_free_version_multi(listing)
    set_parm(cache_node, "basename", wedge_basename(base_raw), rec.parms)
    set_parm(cache_node, "hardenbasename", 0, rec.parms)
    set_parm(cache_node, "version", int(version), rec.parms)
    rec.result["version"] = version
    rec.result["wedge_folder_prefix"] = prefix + ".w"

    topnet = create(parent, "topnet", safe_node_name(name), rec, "topnet", hou_module)
    scheduler = None
    for child in topnet.children():
        if split_type_name(child.type().name())[1] == "localscheduler":
            scheduler = child
            rec.note("reused the localscheduler the topnet was created with")
            break
    if scheduler is None:
        scheduler = create(topnet, "localscheduler", "localscheduler", rec, "scheduler",
                           hou_module)
    else:
        rec.node("scheduler", scheduler)
    set_parm(topnet, "topscheduler", scheduler.path(), rec.parms)
    set_menu(scheduler, "maxprocsmenu", "1", rec.parms)       # Custom Slot Count
    set_parm(scheduler, "maxprocs", max(1, int(max_parallel)), rec.parms)

    attr = wedge_attribute_name(sim_parm)
    wedge = create(topnet, "wedge", f"wedge_{attr}", rec, "wedge", hou_module)
    set_parm(wedge, "wedgecount", len(values), rec.parms)
    set_parm(wedge, "wedgeattributes", 1, rec.parms)
    set_parm(wedge, "name1", attr, rec.parms)
    set_menu(wedge, "type1", "0", rec.parms)                  # Float
    set_menu(wedge, "wedgetype1", "2", rec.parms)             # Value List
    set_menu(wedge, "valuetype1", "1", rec.parms)             # Parameter Value (push)
    set_parm(wedge, "exportchannel1", 1, rec.parms)
    set_parm(wedge, "channel1", sim_parm, rec.parms)
    set_parm(wedge, "values1", len(values), rec.parms)
    for j, v in enumerate(values, start=1):
        set_parm(wedge, f"floatvalue1_{j}", float(v), rec.parms)

    start, end = int(frame_range[0]), int(frame_range[1])
    fetch = create(topnet, "ropfetch", f"cache_{safe_node_name(cache_node.name())}", rec,
                   "ropfetch", hou_module)
    fetch.setInput(0, wedge)
    set_parm(fetch, "roppath", cache_node.path(), rec.parms)
    set_menu(fetch, "framegeneration", "1", rec.parms)        # Frame Range
    clear_keyframes(fetch, "range")
    set_parm(fetch, "range", [float(start), float(end), 1.0], rec.parms)
    set_parm(fetch, "batchall", 1, rec.parms)
    sim_inputs = cache_node.inputs()
    if sim_inputs:
        set_parm(fetch, "useoppath", 1, rec.parms)
        set_parm(fetch, "oppath", sim_inputs[0].path(), rec.parms)
    if cache_mode_label is not None:
        p = fetch.parm("pdg_cachemode")
        if p is None:
            raise ParmMissingError(f"{fetch.path()} has no parm 'pdg_cachemode'")
        labels = list(p.menuLabels())
        if cache_mode_label not in labels:
            raise MenuTokenError(f"cache mode label {cache_mode_label!r} not in {labels!r}")
        set_menu(fetch, "pdg_cachemode", list(p.menuItems())[labels.index(cache_mode_label)],
                 rec.parms)                               # generated menu: pick by label

    wait = create(topnet, "waitforall", "all_wedges_cached", rec, "waitforall", hou_module)
    wait.setInput(0, fetch)
    _flag_output(wait)

    rec.result.update({
        "wedge_attribute": attr,
        "wedge_values": [float(v) for v in values],
        "sim_parm": sim_parm,
        "frame_range": [start, end],
        "cook_node": wait.path(),
    })
    return rec.result


# The types each recipe creates, by (category, base). The probe dumps every one of them.
RECIPE_TYPES: Tuple[Tuple[str, str], ...] = (
    ("Sop", "box"), ("Sop", "null"), ("Sop", "mpmcontainer"), ("Sop", "mpmsource"),
    ("Sop", "mpmcollider"), ("Sop", "mpmsolver"), ("Sop", "filecache"),
    ("Sop", "vellumio"), ("Sop", "topnet"), ("Object", "topnet"),
    ("Top", "localscheduler"), ("Top", "wedge"), ("Top", "ropfetch"), ("Top", "waitforall"),
)
