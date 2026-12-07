"""Knowledge-cook builders: one network builder per h22_card topic.

What this is
    BUILDERS maps topic_id -> builder(ctx) -> dict for the 48 topics that carry
    an ``h22_card`` block in rag/documentation/_metadata/semantic_index.json.
    Each builder follows that card's ``cook_check`` plan: it builds the card's
    network with plain hou API calls (createNode / setInput / parm set / cook /
    geometry reads / stage() / PDG work items), cooks it, reads results back and
    returns ``{"pass": bool, "metrics": {...}, "notes": str}``. ``pass`` is
    computed from what was read back, never hard-coded.

Who runs it
    harness/knowledge_cook/run_cook.py (to be written) imports this module in
    headless hython 22.0.400 / 22.0.429 and calls each builder with a ``ctx``
    object that has: ``obj`` (hou.node('/obj')), ``stage`` (hou.node('/stage')),
    ``tmpdir`` (scratch directory string) and ``fresh(kind)`` returning a NEW
    empty container for kind in {'sop','lop','top','cop','dop'}.
    Builders do not catch exceptions: the runner records them per builder.

What it is not
    Builders PROVE cards (the card's nodes, wiring and parm names cook and give
    the stated result on a real build). They do not train anything and they do
    not write knowledge back to the cards.

Conventions
    * ``_set(node, name, value)`` raises KeyError on an unknown parm, so a wrong
      parm name fails loudly instead of silently.
    * Sims are cooked frame by frame from the start frame (hou.setFrame, then
      cook) and kept tiny (particlesep >= 0.1, grids <= 30 rows).
    * Node type strings are the exact catalogue keys for h22.0.400 (versioned
      names such as ``rbdmaterialfracture::4.0`` where the card's parms live on
      that version).
"""

import glob
import os

import hou


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------

def _set(node, name, value):
    """Set parm (or parm tuple) ``name`` on ``node``; raise KeyError if absent."""
    pt = node.parmTuple(name)
    if pt is None:
        raise KeyError(f"{node.type().name()} has no parm {name}")
    if isinstance(value, (list, tuple)):
        pt.set(tuple(value))
    else:
        if len(pt) != 1:
            raise ValueError(f"{node.type().name()}.{name} has {len(pt)} components; pass a tuple")
        pt[0].set(value)


def _expr(node, name, expression):
    """Set an hscript expression on a scalar parm."""
    p = node.parm(name)
    if p is None:
        raise KeyError(f"{node.type().name()} has no parm {name}")
    p.setExpression(expression)


def _press(node, name):
    p = node.parm(name)
    if p is None:
        raise KeyError(f"{node.type().name()} has no button {name}")
    p.pressButton()


def _mk(parent, ntype, name=None):
    """createNode with a loud failure if the type does not exist here."""
    if name:
        return parent.createNode(ntype, name)
    return parent.createNode(ntype)


def _wire(dst, src, dst_idx=0, src_idx=0):
    dst.setInput(dst_idx, src, src_idx)


def _wire_streams(dst, src, count=3):
    """out0..out{count-1} of src -> in0..in{count-1} of dst."""
    for i in range(count):
        dst.setInput(i, src, i)


def _tap(node, out=0):
    """A null wired to output ``out`` of ``node`` (created once, then reused)."""
    name = f"tap_{node.name()}_{out}"
    t = node.parent().node(name)
    if t is None:
        t = node.parent().createNode("null", name)
        t.setInput(0, node, out)
    return t


def _geo(node, out=0):
    """Cooked geometry of output ``out`` of a SOP node at the current frame."""
    if out == 0:
        return node.geometry()
    return _tap(node, out).geometry()


def _run(node, frames):
    """Cook ``node`` frame by frame, in order (sims need sequential frames)."""
    for f in frames:
        hou.setFrame(f)
        node.cook()


def _errs(*nodes):
    out = []
    for n in nodes:
        for e in n.errors():
            out.append(f"{n.name()}: {e}")
    return "; ".join(out)


def _res(ok, metrics, notes=""):
    return {"pass": bool(ok), "metrics": metrics, "notes": notes}


def _pc(geo):
    return int(geo.intrinsicValue("pointcount"))


def _prc(geo):
    return int(geo.intrinsicValue("primitivecount"))


def _pattrs(geo):
    return [a.name() for a in geo.pointAttribs()]


def _gattrs(geo):
    return [a.name() for a in geo.globalAttribs()]


def _pvals(geo, axis):
    """All point P components along ``axis`` (0,1,2) as a list of floats."""
    vals = geo.pointFloatAttribValues("P")
    return list(vals[axis::3])


def _ymean(geo):
    ys = _pvals(geo, 1)
    return sum(ys) / len(ys) if ys else 0.0


def _ymin(geo):
    ys = _pvals(geo, 1)
    return min(ys) if ys else 0.0


def _bbox(geo):
    bb = geo.boundingBox()
    mn, mx = bb.minvec(), bb.maxvec()
    return [round(mn[0], 4), round(mn[1], 4), round(mn[2], 4),
            round(mx[0], 4), round(mx[1], 4), round(mx[2], 4)]


def _prim_names(geo):
    if geo.findPrimAttrib("name") is None:
        return []
    return list(geo.primStringAttribValues("name"))


def _vol_stats(prim, want_max=False):
    """(active voxel count, scalar max or None, bbox size) of a Volume/VDB prim."""
    if isinstance(prim, hou.VDB):
        cnt = prim.activeVoxelCount()
    else:
        r = prim.resolution()
        cnt = int(r[0] * r[1] * r[2])
    mx = prim.volumeMax() if want_max else None
    sz = prim.boundingBox().sizevec()
    return cnt, mx, (round(sz[0], 3), round(sz[1], 3), round(sz[2], 3))


def _vols(geo, scalar_max=("density", "temperature", "flame", "burn", "fuel")):
    """name -> dict(count, max, size) for every volume/VDB prim of ``geo``."""
    names = _prim_names(geo)
    out = {}
    for i, pr in enumerate(geo.prims()):
        if not isinstance(pr, (hou.VDB, hou.Volume)):
            continue
        nm = names[i] if i < len(names) else f"prim{i}"
        cnt, mx, sz = _vol_stats(pr, want_max=nm in scalar_max)
        out[nm] = {"count": cnt, "max": mx, "size": sz}
    return out


def _num(x):
    """A float from a scalar or a sequence (max over components)."""
    if isinstance(x, (int, float)):
        return float(x)
    return max(float(v) for v in x)


def _newest_files(root, pattern="*"):
    hits = []
    for dp, _dn, fn in os.walk(root):
        hits.extend(glob.glob(os.path.join(dp, pattern)))
    return hits


def _fwd(path):
    return str(path).replace("\\", "/")



# ---------------------------------------------------------------------------
# FLIP
# ---------------------------------------------------------------------------

def build_flip_simulation(ctx):
    geo = ctx.fresh("sop")
    cont = _mk(geo, "flipcontainer")
    _set(cont, "size", (4, 4, 4))
    _set(cont, "particlesep", 0.2)
    sol = _mk(geo, "flipsolver")
    _wire_streams(sol, cont, 3)
    _set(sol, "dowaterline", 1)
    _set(sol, "waterline", -1)
    surf = _mk(geo, "particlefluidsurface")
    _wire(surf, sol, 0, 0)
    _set(surf, "voxelsize", 0.75)
    counts = {}
    for f in range(1, 5):
        hou.setFrame(f)
        sol.cook()
        counts[f] = _pc(sol.geometry())
    surf.cook()
    surf_prims = _prc(surf.geometry())
    attrs = _pattrs(sol.geometry())
    ok = counts[4] > 0 and surf_prims > 0
    return _res(ok, {"flip_points_by_frame": counts, "surface_prims_f4": surf_prims,
                     "has_pscale": "pscale" in attrs}, _errs(cont, sol, surf))


def build_flip_tank_collider(ctx):
    geo = ctx.fresh("sop")
    cont = _mk(geo, "flipcontainer")
    _set(cont, "size", (4, 3, 4))
    _set(cont, "particlesep", 0.2)
    sph = _mk(geo, "sphere")
    _set(sph, "type", "polymesh")
    _set(sph, "rad", (0.5, 0.5, 0.5))
    _set(sph, "t", (0, -1, 0))
    col = _mk(geo, "flipcollide")
    _wire_streams(col, cont, 3)
    _wire(col, sph, 3, 0)
    _set(col, "dovolume", 1)
    sol = _mk(geo, "flipsolver")
    _wire_streams(sol, col, 3)
    _set(sol, "dowaterline", 1)
    _set(sol, "waterline", 0)
    _set(sol, "collision", "movetoiso")
    surf = _mk(geo, "particlefluidsurface")
    _wire(surf, sol, 0, 0)
    _set(surf, "voxelsize", 0.75)
    counts = {}
    for f in range(1, 9):
        hou.setFrame(f)
        sol.cook()
        counts[f] = _pc(sol.geometry())
    g = sol.geometry()
    xs, ys, zs = _pvals(g, 0), _pvals(g, 1), _pvals(g, 2)
    inside = sum(1 for x, y, z in zip(xs, ys, zs)
                 if (x * x + (y + 1.0) ** 2 + z * z) < 0.45 ** 2)
    surf.cook()
    surf_prims = _prc(surf.geometry())
    ok = counts[8] > 0
    return _res(ok, {"flip_points_by_frame": counts, "points_inside_collider_f8": inside,
                     "surface_prims_f8": surf_prims}, _errs(cont, col, sol, surf))


# ---------------------------------------------------------------------------
# Ocean
# ---------------------------------------------------------------------------

def build_ocean_fx(ctx):
    geo = ctx.fresh("sop")
    grid = _mk(geo, "grid")
    _set(grid, "size", (10, 10))
    _set(grid, "rows", 100)
    _set(grid, "cols", 100)
    spec = _mk(geo, "oceanspectrum")
    _set(spec, "res", 8)
    ev = _mk(geo, "oceanevaluate")
    _wire(ev, grid, 0, 0)
    _wire(ev, spec, 1, 0)
    _expr(ev, "time", "$T")
    _set(ev, "cusp", 1)
    hou.setFrame(1)
    ev.cook()
    g1 = ev.geometry()
    n1, y1 = _pc(g1), max(_pvals(g1, 1))
    has_cusp = "cusp" in _pattrs(g1)
    grid_pts = _pc(grid.geometry())
    hou.setFrame(12)
    ev.cook()
    g12 = ev.geometry()
    y12 = max(_pvals(g12, 1))
    ok = n1 == grid_pts and n1 > 0 and abs(y12 - y1) > 1e-6 and has_cusp
    return _res(ok, {"points": n1, "grid_points": grid_pts, "max_y_f1": y1, "max_y_f12": y12,
                     "cusp_attr": has_cusp}, _errs(grid, spec, ev))


def build_ocean_whitewater(ctx):
    geo = ctx.fresh("sop")
    grid = _mk(geo, "grid")
    _set(grid, "size", (10, 10))
    _set(grid, "rows", 50)
    _set(grid, "cols", 50)
    spec = _mk(geo, "oceanspectrum")
    _set(spec, "res", 8)
    _set(spec, "gridsize", 35)
    _set(spec, "windspeed", 8)
    ev = _mk(geo, "oceanevaluate")
    _wire(ev, grid, 0, 0)
    _wire(ev, spec, 1, 0)
    _set(ev, "surface", 1)
    _set(ev, "vel", 1)
    _set(ev, "size", (10, 6, 10))
    _set(ev, "uniformsamples", "size")
    _set(ev, "divsize", 0.2)
    _expr(ev, "time", "$T")
    cont = _mk(geo, "flipcontainer")
    _set(cont, "size", (6, 4, 6))
    _set(cont, "particlesep", 0.3)
    sol = _mk(geo, "flipsolver")
    _wire_streams(sol, cont, 3)
    _wire(sol, ev, 3, 0)
    _set(sol, "dowaterline", 0)
    _set(sol, "boundarytype", "velocity")
    wsrc = _mk(geo, "whitewatersource::3.0")
    _wire_streams(wsrc, sol, 3)
    _set(wsrc, "enablecurvature", 1)
    _set(wsrc, "enableacceleration", 1)
    _set(wsrc, "enablevorticity", 1)
    _set(wsrc, "emissionamount", 1)
    wsol = _mk(geo, "whitewatersolver")
    _wire_streams(wsol, wsrc, 3)
    _set(wsol, "scale", 0.1)
    _set(wsol, "lifespan", 5)
    wpost = _mk(geo, "whitewaterpostprocess")
    _wire_streams(wpost, wsol, 3)
    _set(wpost, "output", 0)
    flip_counts, ww_counts = {}, {}
    for f in range(1, 7):
        hou.setFrame(f)
        wsol.cook()
        flip_counts[f] = _pc(sol.geometry())
        ww_counts[f] = _pc(wsol.geometry())
    ocean_vols = _vols(ev.geometry())
    has_surface = "surface" in ocean_vols
    ok = flip_counts[6] > 0 and has_surface
    return _res(ok, {"flip_points_by_frame": flip_counts, "whitewater_points_by_frame": ww_counts,
                     "ocean_volumes": sorted(ocean_vols)},
                _errs(ev, sol, wsrc, wsol, wpost))


# ---------------------------------------------------------------------------
# Pyro
# ---------------------------------------------------------------------------

_PYRO_FIELD = {"density": "density", "temperature": "temperature",
               "burn": "flame", "fuel": "flame", "flame": "flame"}


def _pyro_solver_from_source(geo, source, wanted, divsize):
    """rasterize + pyrosolver after ``source``; rows follow the attrs it made."""
    hou.setFrame(1)
    present = [a for a in wanted if source.geometry().findPointAttrib(a) is not None]
    ras = _mk(geo, "volumerasterizeattributes")
    _wire(ras, source, 0, 0)
    _set(ras, "attributes", " ".join(present))
    _set(ras, "voxelsize", divsize)
    sol = _mk(geo, "pyrosolver")
    _wire(sol, ras, 0, 0)
    _set(sol, "divsize", divsize)
    _set(sol, "numsources", len(present))
    for i, a in enumerate(present, 1):
        _set(sol, f"source_volume{i}", a)
        _set(sol, f"source_vfield{i}", _PYRO_FIELD[a])
        if _PYRO_FIELD[a] == "flame":
            _set(sol, f"source_voperator{i}", "max")
    return ras, sol, present


def build_pyro_simulation(ctx):
    geo = ctx.fresh("sop")
    grid = _mk(geo, "grid")
    _set(grid, "size", (1, 1))
    _set(grid, "rows", 6)
    _set(grid, "cols", 6)
    src = _mk(geo, "pyrosource")
    _wire(src, grid, 0, 0)
    _set(src, "mode", 0)
    _set(src, "initialize", "source")
    _set(src, "particlesep", 0.15)
    ras, sol, present = _pyro_solver_from_source(geo, src, ("density", "temperature"), 0.15)
    _run(sol, range(1, 6))
    vols = _vols(sol.geometry())
    dens = vols.get("density", {"count": 0})
    ok = len(present) > 0 and dens["count"] > 0
    return _res(ok, {"source_attrs_used": present, "volumes_f5": vols},
                _errs(src, ras, sol))


def build_pyro_fire_from_object(ctx):
    geo = ctx.fresh("sop")
    sph = _mk(geo, "sphere")
    _set(sph, "type", "polymesh")
    _set(sph, "rad", (0.4, 0.4, 0.4))
    _set(sph, "t", (0, 0.5, 0))
    src = _mk(geo, "pyrosource")
    _wire(src, sph, 0, 0)
    _set(src, "mode", 0)
    _set(src, "initialize", "sourcefuel")
    _set(src, "particlesep", 0.15)
    ras, sol, present = _pyro_solver_from_source(
        geo, src, ("temperature", "density", "burn", "fuel"), 0.15)
    _set(sol, "soot_doemit", 1)
    _set(sol, "temperature_doadd", 1)
    _set(sol, "div_doadd", 1)
    _set(sol, "flames_lifespan", 2)
    _set(sol, "enable_shredding", 1)
    _set(sol, "enable_disturbance", 1)
    _set(sol, "tempcooling", 0.5)
    flame_max = {}
    last = {}
    for f in range(1, 7):
        _run(sol, [f])
        last = _vols(sol.geometry())
        flame_max[f] = (last.get("flame") or {}).get("max")
    fm4 = flame_max.get(4)
    ok = fm4 is not None and fm4 > 0 and "temperature" in last and "density" in last
    return _res(ok, {"source_attrs_used": present, "flame_max_by_frame": flame_max,
                     "volume_names_f6": sorted(last)}, _errs(src, ras, sol))


def build_pyro_explosion_burst(ctx):
    geo = ctx.fresh("sop")
    burst = _mk(geo, "pyroburstsource")
    _set(burst, "shapetype", "explosion")
    _set(burst, "size", 1)
    _set(burst, "startframe", 1)
    _set(burst, "expdur", 5)
    hou.setFrame(1)
    battrs = _pattrs(burst.geometry())
    ras = _mk(geo, "volumerasterizeattributes")
    _wire(ras, burst, 0, 0)
    _set(ras, "attributes", "burn temperature v")
    _set(ras, "filterbysrcattrib", 1)
    _set(ras, "voxelsize", 0.15)
    sol = _mk(geo, "pyrosolver")
    _wire(sol, ras, 0, 0)
    _set(sol, "divsize", 0.15)
    _set(sol, "numsources", 3)
    _set(sol, "source_volume1", "burn")
    _set(sol, "source_vfield1", "flame")
    _set(sol, "source_voperator1", "max")
    _set(sol, "source_volume2", "temperature")
    _set(sol, "source_vfield2", "temperature")
    _set(sol, "source_volume3", "v")
    _set(sol, "source_vfield3", "vel")
    _set(sol, "source_rank3", "vector")
    _set(sol, "div_doadd", 1)
    _set(sol, "div_amount", 0.7)
    _set(sol, "temperature_doadd", 1)
    _set(sol, "soot_doemit", 1)
    _set(sol, "enable_shredding", 1)
    _set(sol, "adv_vel_reflect", "disabled")
    flame_counts, flame_size = {}, {}
    for f in range(1, 7):
        _run(sol, [f])
        fl = _vols(sol.geometry()).get("flame")
        flame_counts[f] = fl["count"] if fl else 0
        flame_size[f] = fl["size"] if fl else (0, 0, 0)
    first = next((f for f in range(1, 7) if flame_counts[f] > 0), None)

    def _vol(s):
        return s[0] * s[1] * s[2]

    grows = first is not None and first < 6 and (
        flame_counts[6] >= flame_counts[first] and _vol(flame_size[6]) >= _vol(flame_size[first]))
    has_attrs = all(a in battrs for a in ("burn", "temperature", "v", "source_name"))
    ok = flame_counts[6] > 0 and grows and has_attrs
    return _res(ok, {"burst_point_attrs_f1": battrs, "flame_voxels_by_frame": flame_counts,
                     "flame_bbox_by_frame": {k: list(v) for k, v in flame_size.items()}},
                _errs(burst, ras, sol))


# ---------------------------------------------------------------------------
# Vellum
# ---------------------------------------------------------------------------

def build_vellum_simulation(ctx):
    geo = ctx.fresh("sop")
    grid = _mk(geo, "grid")
    _set(grid, "size", (2, 2))
    _set(grid, "rows", 20)
    _set(grid, "cols", 20)
    _set(grid, "t", (0, 1, 0))
    con = _mk(geo, "vellumconstraints")
    _wire(con, grid, 0, 0)
    _set(con, "constrainttype", "cloth")
    sph = _mk(geo, "sphere")
    _set(sph, "type", "polymesh")
    _set(sph, "rad", (0.5, 0.5, 0.5))
    sol = _mk(geo, "vellumsolver")
    _wire(sol, con, 0, 0)
    _wire(sol, con, 1, 1)
    _wire(sol, sph, 2, 0)
    _set(sol, "substeps", 5)
    hou.setFrame(1)
    in_pts = _pc(grid.geometry())
    y1 = _ymean(sol.geometry())
    _run(sol, range(1, 6))
    out_pts = _pc(sol.geometry())
    c_prims = _prc(_geo(sol, 1))
    y5 = _ymean(sol.geometry())
    ok = out_pts == in_pts and c_prims > 0 and y5 < y1
    return _res(ok, {"input_points": in_pts, "out0_points_f5": out_pts,
                     "constraint_prims_f5": c_prims, "mean_y_f1": y1, "mean_y_f5": y5},
                _errs(con, sol))


def build_vellum_cloth_drape_pin(ctx):
    geo = ctx.fresh("sop")
    grid = _mk(geo, "grid")
    _set(grid, "size", (2, 2))
    _set(grid, "rows", 30)
    _set(grid, "cols", 30)
    _set(grid, "t", (0, 1, 0))
    grp = _mk(geo, "groupcreate")
    _wire(grp, grid, 0, 0)
    _set(grp, "groupname", "pinned")
    _set(grp, "grouptype", "point")
    _set(grp, "groupbounding", 1)
    _set(grp, "boundtype", "usebbox")
    _set(grp, "size", (2.4, 0.4, 0.2))
    _set(grp, "t", (0, 1, -1))
    cloth = _mk(geo, "vellumconstraints")
    _wire(cloth, grp, 0, 0)
    _set(cloth, "constrainttype", "cloth")
    _set(cloth, "density", 0.1)
    _set(cloth, "dothickness", "on")
    _set(cloth, "thickness", 0.01)
    pin = _mk(geo, "vellumconstraints")
    _wire(pin, cloth, 0, 0)
    _wire(pin, cloth, 1, 1)
    _set(pin, "constrainttype", "pin")
    _set(pin, "pingroup", "pinned")
    _set(pin, "pintype", "hard")
    sph = _mk(geo, "sphere")
    _set(sph, "type", "polymesh")
    _set(sph, "rad", (0.5, 0.5, 0.5))
    sol = _mk(geo, "vellumsolver")
    _wire(sol, pin, 0, 0)
    _wire(sol, pin, 1, 1)
    _wire(sol, sph, 2, 0)
    _set(sol, "substeps", 5)
    _set(sol, "niter", 100)
    _set(sol, "collisionsiter", 10)
    _set(sol, "doselfcollisions", 1)
    hou.setFrame(1)
    g1 = sol.geometry()
    pg = g1.findPointGroup("pinned")
    if pg is None:
        raise RuntimeError("point group 'pinned' missing on solver output")
    pinned = [p.number() for p in pg.points()]
    p1 = g1.pointFloatAttribValues("P")
    rest = [(p1[3 * i], p1[3 * i + 1], p1[3 * i + 2]) for i in pinned]
    _run(sol, range(1, 25))
    g24 = sol.geometry()
    p24 = g24.pointFloatAttribValues("P")
    drift = max((abs(p24[3 * i + k] - rest[j][k]) for j, i in enumerate(pinned) for k in range(3)),
                default=0.0)
    min_y = _ymin(g24)
    c_prims = _prc(_geo(sol, 1))
    ok = len(pinned) > 0 and drift < 1e-3 and c_prims > 0 and _ymean(g24) < _ymean(g1)
    return _res(ok, {"pinned_points": len(pinned), "pinned_max_drift": drift, "min_y_f24": min_y,
                     "collider_top_y": 0.5, "constraint_prims_f24": c_prims,
                     "mean_y_f1": _ymean(g1), "mean_y_f24": _ymean(g24)}, _errs(grp, cloth, pin, sol))


def build_vellum_hair(ctx):
    geo = ctx.fresh("sop")
    line = _mk(geo, "line")
    _set(line, "points", 12)
    _set(line, "dist", 1)
    grid = _mk(geo, "grid")
    _set(grid, "size", (1, 1))
    _set(grid, "rows", 4)
    _set(grid, "cols", 4)
    scat = _mk(geo, "scatter")
    _wire(scat, grid, 0, 0)
    _set(scat, "npts", 20)
    cp = _mk(geo, "copytopoints")
    _wire(cp, line, 0, 0)
    _wire(cp, scat, 1, 0)
    roots = _mk(geo, "groupexpression")
    _wire(roots, cp, 0, 0)
    _set(roots, "grouptype", "point")
    _set(roots, "groupname1", "roots")
    _set(roots, "snippet1", "@ptnum % 12 == 0")
    hair = _mk(geo, "vellumconstraints")
    _wire(hair, roots, 0, 0)
    _set(hair, "constrainttype", "hair")
    _set(hair, "density", 0.001)
    _set(hair, "computeorient", 1)
    pin = _mk(geo, "vellumconstraints")
    _wire(pin, hair, 0, 0)
    _wire(pin, hair, 1, 1)
    _set(pin, "constrainttype", "pin")
    _set(pin, "pingroup", "roots")
    _set(pin, "pintype", "hard")
    _set(pin, "pinrotation", 1)
    sol = _mk(geo, "vellumsolver")
    _wire(sol, pin, 0, 0)
    _wire(sol, pin, 1, 1)
    _set(sol, "substeps", 5)
    _set(sol, "niter", 100)
    hou.setFrame(1)
    g1 = sol.geometry()
    n = _pc(g1)
    p1 = g1.pointFloatAttribValues("P")
    root_ids = [i for i in range(n) if i % 12 == 0]
    tip_ids = [i for i in range(n) if i % 12 == 11]
    _run(sol, range(1, 13))
    g12 = sol.geometry()
    p12 = g12.pointFloatAttribValues("P")
    drift = max(abs(p12[3 * i + k] - p1[3 * i + k]) for i in root_ids for k in range(3))
    tip1 = sum(p1[3 * i + 1] for i in tip_ids) / len(tip_ids)
    tip12 = sum(p12[3 * i + 1] for i in tip_ids) / len(tip_ids)
    c_prims = _prc(_geo(sol, 1))
    ok = _pc(g12) == n and n > 0 and drift < 1e-3 and tip12 < tip1 and c_prims > 0
    return _res(ok, {"points": n, "strands": len(root_ids), "root_max_drift": drift,
                     "tip_mean_y_f1": tip1, "tip_mean_y_f12": tip12, "constraint_prims": c_prims},
                _errs(roots, hair, pin, sol))


def build_vellum_grains(ctx):
    geo = ctx.fresh("sop")
    box = _mk(geo, "box")
    _set(box, "size", (0.6, 0.6, 0.6))
    _set(box, "t", (0, 1.2, 0))
    gr = _mk(geo, "vellumconstraints_grain")
    _wire(gr, box, 0, 0)
    _set(gr, "createpoints", 1)
    _set(gr, "type", "grain")
    _set(gr, "method", "grid")
    _set(gr, "grainsize", 0.1)
    sol = _mk(geo, "vellumsolver")
    _wire(sol, gr, 0, 0)
    _wire(sol, gr, 1, 1)
    _set(sol, "substeps", 5)
    _set(sol, "useground", 1)
    hou.setFrame(1)
    g1 = sol.geometry()
    n1 = _pc(g1)
    has_pscale = "pscale" in _pattrs(g1)
    y1 = _ymin(g1)
    _run(sol, range(1, 13))
    g12 = sol.geometry()
    ys = _pvals(g12, 1)
    finite = all(abs(v) < 1e6 for v in ys)
    y12 = min(ys) if ys else 0.0
    ok = n1 > 0 and has_pscale and finite and y12 < y1
    return _res(ok, {"points_f1": n1, "points_f12": _pc(g12), "pscale_attr": has_pscale,
                     "min_y_f1": y1, "min_y_f12": y12}, _errs(gr, sol))



# ---------------------------------------------------------------------------
# RBD
# ---------------------------------------------------------------------------

def _packed_y(geo):
    """Mean world Y of the packed prims of ``geo`` (from their full transforms)."""
    ys = [p.fullTransform().extractTranslates()[1]
          for p in geo.prims() if isinstance(p, hou.PackedPrim)]
    return (sum(ys) / len(ys)) if ys else 0.0


def _rbd_chain(geo, material="concrete", box_y=2.0):
    box = _mk(geo, "box")
    _set(box, "t", (0, box_y, 0))
    frac = _mk(geo, "rbdmaterialfracture::4.0")
    _wire(frac, box, 0, 0)
    _set(frac, "materialtype", material)
    conf = _mk(geo, "rbdconfigure")
    _wire_streams(conf, frac, 3)
    sol = _mk(geo, "rbdbulletsolver")
    _wire_streams(sol, conf, 3)
    _set(sol, "useground", 1)
    return box, frac, conf, sol


def _rbd_run(sol, last=24):
    hou.setFrame(1)
    g1 = sol.geometry()
    pieces, y1 = _prc(g1), _packed_y(g1)
    _run(sol, range(1, last + 1))
    gl = sol.geometry()
    return pieces, y1, _prc(gl), _packed_y(gl)


def build_rbd_simulation(ctx):
    geo = ctx.fresh("sop")
    box, frac, conf, sol = _rbd_chain(geo)
    pieces, y1, pieces24, y24 = _rbd_run(sol)
    ok = pieces > 1 and pieces24 == pieces and y24 < y1 - 1e-3
    return _res(ok, {"packed_prims_f1": pieces, "packed_prims_f24": pieces24,
                     "mean_y_f1": y1, "mean_y_f24": y24}, _errs(frac, conf, sol))


def build_rbd_h22_sop_pipeline(ctx):
    geo = ctx.fresh("sop")
    box, frac, conf, sol = _rbd_chain(geo)
    _set(sol, "substeps", 10)
    _set(sol, "numiteration", 10)
    _set(sol, "startframe", 1)
    rio = _mk(geo, "rbdio::2.0")
    _wire_streams(rio, sol, 3)
    _set(rio, "storage", "packed")
    pieces, y1, pieces24, y24 = _rbd_run(sol)
    c24 = _prc(_geo(sol, 1))
    rio.cook()
    rio_prims = _prc(rio.geometry())
    ok = pieces > 1 and pieces24 == pieces and y24 < y1 - 1e-3 and c24 > 0 and rio_prims == pieces24
    return _res(ok, {"packed_prims_f1": pieces, "packed_prims_f24": pieces24, "mean_y_f1": y1,
                     "mean_y_f24": y24, "constraint_prims_f24": c24, "rbdio_prims_f24": rio_prims},
                _errs(frac, conf, sol, rio))


def build_rbd_materials_concrete_glass_wood(ctx):
    geo = ctx.fresh("sop")
    box = _mk(geo, "box")
    out = {}
    ok = True
    for mat in ("concrete", "glass", "wood"):
        frac = _mk(geo, "rbdmaterialfracture::4.0", f"frac_{mat}")
        _wire(frac, box, 0, 0)
        _set(frac, "materialtype", mat)
        frac.cook(force=True)
        g0 = _geo(frac, 0)
        pieces = len(set(_prim_names(g0))) or _prc(g0)
        cons = _prc(_geo(frac, 1))
        out[mat] = {"pieces": pieces, "constraint_prims": cons, "errors": _errs(frac)}
        ok = ok and pieces > 1 and cons > 0
    return _res(ok, out)


def build_rbd_constraints(ctx):
    geo = ctx.fresh("sop")
    box = _mk(geo, "box")
    _set(box, "t", (0, 3, 0))
    frac = _mk(geo, "rbdmaterialfracture::4.0")
    _wire(frac, box, 0, 0)
    props = _mk(geo, "rbdconstraintproperties::2.0")
    _wire_streams(props, frac, 3)
    _set(props, "constrainttype", "glue")
    _set(props, "doglue_strength", 1)
    _set(props, "glue_strength", 10000)
    conf = _mk(geo, "rbdconfigure")
    _wire_streams(conf, props, 3)
    sol = _mk(geo, "rbdbulletsolver")
    _wire_streams(sol, conf, 3)
    _set(sol, "useground", 1)
    _set(sol, "enable_constraintbreaks", 1)
    _set(sol, "constraint_names1", "Glue")
    _set(sol, "constraint_mode1", 0)
    _set(sol, "constraint_usedistance1", 1)
    _set(sol, "constraint_distancethreshold1", 0.05)
    hou.setFrame(1)
    sol.cook()
    c1 = _prc(_geo(sol, 1))
    _run(sol, range(1, 25))
    c24 = _prc(_geo(sol, 1))
    ok = c1 > 0 and c24 <= c1
    return _res(ok, {"constraint_prims_f1": c1, "constraint_prims_f24": c24, "dropped": c24 < c1},
                _errs(frac, props, conf, sol))


def build_rbd_solaris_render(ctx):
    geo = ctx.fresh("sop")
    box = _mk(geo, "box")
    keep = _mk(geo, "null", "OUT_mesh")
    _wire(keep, box, 0, 0)
    lop = ctx.fresh("lop")
    imp = _mk(lop, "sopimport")
    _set(imp, "soppath", keep.path())
    rbd = _mk(lop, "rbddestruction")
    _wire(rbd, imp, 0, 0)
    _set(rbd, "outputtype", 5)
    hou.setFrame(1)
    imp.cook(force=True)
    base_paths = {p.GetPath().pathString for p in imp.stage().Traverse()}
    mesh_prims = [p for p in imp.stage().Traverse() if p.GetTypeName() == "Mesh"]
    rbd.cook(force=True)
    stage = rbd.stage()
    all_prims = list(stage.Traverse())
    new = [p for p in all_prims if p.GetPath().pathString not in base_paths]
    ok = len(mesh_prims) > 0 and len(new) > 0
    return _res(ok, {"input_mesh_prims": len(mesh_prims), "prims_after": len(all_prims),
                     "new_prim_paths": [p.GetPath().pathString for p in new][:12],
                     "new_prim_types": sorted({p.GetTypeName() for p in new})},
                _errs(imp, rbd))


# ---------------------------------------------------------------------------
# DOP RBD (hand-wired)
# ---------------------------------------------------------------------------

def build_rag_dop_rbd_setup(ctx):
    geo = ctx.fresh("sop")
    box = _mk(geo, "box")
    _set(box, "t", (0, 2, 0))
    frac = _mk(geo, "rbdmaterialfracture::4.0")
    _wire(frac, box, 0, 0)
    conf = _mk(geo, "rbdconfigure")
    _wire_streams(conf, frac, 3)
    hou.setFrame(1)
    pieces = _prc(_geo(conf, 0))
    dop = ctx.fresh("dop")
    po = _mk(dop, "rbdpackedobject")
    _set(po, "geosource", "sop")
    _set(po, "soppath", conf.path())
    _set(po, "overwritefromsop", 1)
    gp = _mk(dop, "groundplane")
    _set(gp, "friction", 1)
    _set(gp, "bounce", 0.5)
    gv = _mk(dop, "gravity")
    _set(gv, "force", (0, -9.81, 0))
    mg = _mk(dop, "merge")
    _wire(mg, po, 0, 0)
    _wire(mg, gp, 1, 0)
    _wire(mg, gv, 2, 0)
    sv = _mk(dop, "bulletrbdsolver")
    _wire(sv, mg, 0, 0)
    _set(sv, "substeps", 2)
    _set(sv, "timescale", 1)
    _set(sv, "numiteration", 10)
    sv.setDisplayFlag(True)
    hou.setFrame(1)
    sv.cook(force=True)
    sim = sv.simulation()
    names1 = [o.name() for o in sim.objects()]
    pos1 = {o.name(): tuple(o.transform().extractTranslates()) for o in sim.objects()}
    n_objects = len(names1)
    for f in range(2, 13):
        hou.setFrame(f)
        sv.cook()
    sim = sv.simulation()
    pos12 = {o.name(): tuple(o.transform().extractTranslates()) for o in sim.objects()}
    moved = max((abs(pos12[k][1] - pos1[k][1]) for k in pos1 if k in pos12), default=0.0)
    ok = pieces > 1 and n_objects >= pieces and moved > 1e-3
    return _res(ok, {"sop_pieces": pieces, "dop_objects_f1": n_objects, "max_y_move_f12": moved,
                     "object_names_sample": names1[:6]}, _errs(po, sv))


# ---------------------------------------------------------------------------
# MPM
# ---------------------------------------------------------------------------

def _mpm_net(geo, sep=0.1, material="chunky"):
    """sphere -> mpmsource, box -> mpmcollider, mpmcontainer -> all -> mpmsolver."""
    cont = _mk(geo, "mpmcontainer")
    _set(cont, "particlesep", sep)
    _set(cont, "gridscale", 2)
    _set(cont, "startframe", 1)
    sph = _mk(geo, "sphere")
    _set(sph, "type", "polymesh")
    _set(sph, "rad", (0.4, 0.4, 0.4))
    _set(sph, "t", (0, 1.2, 0))
    src = _mk(geo, "mpmsource")
    _wire(src, sph, 0, 0)
    _wire(src, cont, 1, 0)
    _set(src, "materialtype", material)
    _set(src, "emissiontype", "once")
    bx = _mk(geo, "box")
    _set(bx, "size", (2, 0.2, 2))
    _set(bx, "t", (0, 0.3, 0))
    col = _mk(geo, "mpmcollider")
    _wire(col, bx, 0, 0)
    _wire(col, cont, 1, 0)
    _set(col, "type", 0)
    sol = _mk(geo, "mpmsolver")
    _wire(sol, src, 0, 0)
    _wire(sol, col, 1, 0)
    _wire(sol, cont, 2, 0)
    return {"container": cont, "source": src, "collider": col, "solver": sol}


def _mpm_cook(sol, last):
    """Cook frames 1..last; return per-frame point counts, detail attrs of the last."""
    counts = {}
    for f in range(1, last + 1):
        hou.setFrame(f)
        sol.cook()
        counts[f] = _pc(sol.geometry())
    g = sol.geometry()
    return counts, g


def _detail(geo, name):
    if geo.findGlobalAttrib(name) is None:
        return None
    return geo.attribValue(name)


def build_mpm_h22_network(ctx):
    geo = ctx.fresh("sop")
    net = _mpm_net(geo, 0.1)
    sol = net["solver"]
    counts, g = _mpm_cook(sol, 10)
    sub = _detail(g, "substepcount")
    dx = _detail(g, "dx")
    sep = _detail(g, "particlesep")
    ok = counts[5] > 0 and sub is not None
    return _res(ok, {"points_by_frame": counts, "substepcount": sub, "dx": dx, "particlesep": sep},
                _errs(*net.values()))


def build_mpm_solver(ctx):
    geo = ctx.fresh("sop")
    net = _mpm_net(geo, 0.1)
    sol = net["solver"]
    _set(sol, "groundactive", 1)
    hou.setFrame(1)
    sol.cook()
    y1 = _ymean(sol.geometry())
    counts, g = _mpm_cook(sol, 5)
    y5 = _ymean(g)
    sub = _detail(g, "substepcount")
    dx = _detail(g, "dx")
    attrs = _pattrs(g)
    ok = sub is not None and dx is not None and counts[5] > 0 and y5 < y1
    return _res(ok, {"points_by_frame": counts, "substepcount": sub, "dx": dx,
                     "mean_y_f1": y1, "mean_y_f5": y5, "point_attrs": attrs},
                _errs(*net.values()))


def build_mpm_production_workflows(ctx):
    geo = ctx.fresh("sop")
    net = _mpm_net(geo, 0.1)
    sol = net["solver"]
    counts, g = _mpm_cook(sol, 10)
    cache = _mk(geo, "filecache")
    _wire(cache, sol, 0, 0)
    surf = _mk(geo, "mpmsurface")
    _wire(surf, cache, 0, 0)
    _set(surf, "outputtype", "polygonmesh")
    _set(surf, "surfacingmethod", "vdbfromparticles")
    hou.setFrame(5)
    surf.cook()
    surf_prims = _prc(surf.geometry())
    ok = counts[10] > 0 and all(v > 0 for v in counts.values()) and surf_prims > 0
    return _res(ok, {"solver_points_by_frame": counts, "surface_prims_f5": surf_prims},
                _errs(*net.values(), surf))


def build_mpm_surface_render(ctx):
    geo = ctx.fresh("sop")
    net = _mpm_net(geo, 0.1)
    sol = net["solver"]
    surf = _mk(geo, "mpmsurface")
    _wire(surf, sol, 0, 0)
    _set(surf, "outputtype", "polygonmesh")
    _set(surf, "surfacingmethod", "vdbfromparticles")
    _set(surf, "enabletransferfrommpm", 1)
    _set(surf, "adaptivity", 0)
    for f in range(1, 6):
        hou.setFrame(f)
        surf.cook()
    g = surf.geometry()
    prims = _prc(g)
    ok = prims > 0
    return _res(ok, {"surface_prims_f5": prims, "surface_points_f5": _pc(g),
                     "cd_on_surface": "Cd" in _pattrs(g)}, _errs(*net.values(), surf))


def build_mpm_material_presets(ctx):
    results = {}
    ok = True
    for mat in ("elastic", "chunky", "liquid", "viscous", "sandy"):
        geo = ctx.fresh("sop")
        net = _mpm_net(geo, 0.1, material=mat)
        src, sol = net["source"], net["solver"]
        hou.setFrame(1)
        sattrs = _pattrs(src.geometry())
        counts, g = _mpm_cook(sol, 5)
        sub = _detail(g, "substepcount")
        results[mat] = {"source_has_E": "E" in sattrs, "source_has_density": "density" in sattrs,
                        "solver_points_f5": counts[5], "substepcount": sub}
        ok = ok and "E" in sattrs and "density" in sattrs and counts[5] > 0 and sub is not None
    return _res(ok, results)


def build_mpm_troubleshoot(ctx):
    geo = ctx.fresh("sop")
    net = _mpm_net(geo, 0.1)
    sol = net["solver"]

    def _max_substeps():
        best = None
        for f in range(1, 11):
            hou.setFrame(f)
            sol.cook()
            v = _detail(sol.geometry(), "substepcount")
            if v is not None and (best is None or v > best):
                best = v
        return best

    sub_default = _max_substeps()
    _set(sol, "materialcondition", 0.5)
    sub_strict = _max_substeps()
    ok = sub_default is not None and sub_strict is not None and sub_strict > sub_default
    return _res(ok, {"max_substepcount_default": sub_default,
                     "max_substepcount_materialcondition_0.5": sub_strict},
                _errs(*net.values()))


# ---------------------------------------------------------------------------
# Sim cache
# ---------------------------------------------------------------------------

def build_sim_cache(ctx):
    geo = ctx.fresh("sop")
    grid = _mk(geo, "grid")
    _set(grid, "size", (2, 2))
    _set(grid, "rows", 10)
    _set(grid, "cols", 10)
    _set(grid, "t", (0, 1, 0))
    con = _mk(geo, "vellumconstraints")
    _wire(con, grid, 0, 0)
    _set(con, "constrainttype", "cloth")
    sol = _mk(geo, "vellumsolver")
    _wire(sol, con, 0, 0)
    _wire(sol, con, 1, 1)
    _set(sol, "substeps", 3)
    fc = _mk(geo, "filecache::2.0")
    _wire(fc, sol, 0, 0)
    basedir = _fwd(os.path.join(ctx.tmpdir, "simcache"))
    _set(fc, "basedir", basedir)
    _set(fc, "basename", "sim")
    _set(fc, "trange", "normal")
    _set(fc, "f", (1, 6, 1))
    _set(fc, "cachesim", 1)
    _set(fc, "timedependent", 1)
    _set(fc, "savebackground", 0)
    hou.setFrame(1)
    _press(fc, "execute")
    files = _newest_files(basedir, "*.bgeo.sc")
    _set(fc, "loadfromdisk", 1)
    hou.setFrame(6)
    sol.cook()
    live_y = _ymean(sol.geometry())
    sol.bypass(True)
    fc.cook(force=True)
    gc = fc.geometry()
    cached_pts = _pc(gc)
    cached_y = _ymean(gc)
    ok = len(files) >= 1 and cached_pts > 0 and abs(cached_y - live_y) < 1e-3
    return _res(ok, {"cache_files": len(files), "cached_points_f6": cached_pts,
                     "live_mean_y_f6": live_y, "cached_mean_y_f6": cached_y}, _errs(sol, fc))


# ---------------------------------------------------------------------------
# KineFX
# ---------------------------------------------------------------------------

def build_kinefx_rigging(ctx):
    geo = ctx.fresh("sop")
    el = _mk(geo, "testgeometry_electra")
    _set(el, "output", "skin")
    skel = _mk(geo, "kinefx::skeleton")
    _wire(skel, el, 0, 1)
    pose = _mk(geo, "kinefx::rigpose")
    _wire(pose, skel, 0, 0)
    out = _mk(geo, "null", "OUT_rig")
    _wire(out, pose, 0, 0)
    hou.setFrame(1)
    out.cook(force=True)
    g = out.geometry()
    attrs = _pattrs(g)
    skin_attrs = _pattrs(_geo(el, 0))
    ok = _pc(g) > 0 and "name" in attrs
    return _res(ok, {"skeleton_points": _pc(g), "point_attrs": attrs,
                     "skin_has_boneCapture": "boneCapture" in skin_attrs},
                "skeleton sourced from the Electra skeleton output (a bare kinefx::skeleton "
                "node is empty until joints are drawn in the viewer); " + _errs(skel, pose))



# ---------------------------------------------------------------------------
# TOPs
# ---------------------------------------------------------------------------

def _top_items(node):
    pn = node.getPDGNode()
    return list(pn.workItems) if pn is not None else []


def _top_cook(node):
    node.cookWorkItems(block=True)
    return _top_items(node)


def _make_png(path, shade):
    """Write a tiny valid 8x8 grey PNG using only the standard library."""
    import struct
    import zlib

    w = h = 8
    raw = b"".join(b"\x00" + bytes([shade]) * w for _ in range(h))

    def chunk(tag, data):
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    with open(path, "wb") as fh:
        fh.write(png)


def build_tops_wedging(ctx):
    top = ctx.fresh("top")
    wedge = _mk(top, "wedge")
    _set(wedge, "wedgecount", 4)
    _set(wedge, "wedgeattributes", 1)
    _set(wedge, "name1", "rough")
    _set(wedge, "wedgetype1", 0)
    _set(wedge, "floatrange1", (0.1, 0.9))
    fetch = _mk(top, "ropfetch")
    _wire(fetch, wedge)
    wait = _mk(top, "waitforall")
    _wire(wait, fetch)
    items = _top_cook(wedge)
    vals = sorted(float(w.attribValue("rough")) for w in items)
    nums = sorted(int(w.attribValue("wedgenum")) for w in items)
    ok = (len(items) == 4 and nums == [0, 1, 2, 3] and abs(vals[0] - 0.1) < 1e-4
          and abs(vals[-1] - 0.9) < 1e-4 and len(set(vals)) == 4)
    return _res(ok, {"items": len(items), "rough": vals, "wedgenum": nums},
                "only the wedge node was cooked (ropfetch has no ROP path); " + _errs(wedge))


def build_tops_advanced(ctx):
    top = ctx.fresh("top")
    gen = _mk(top, "rangegenerate")
    _set(gen, "range", (0, 9, 1))
    mk = _mk(top, "attributecreate")
    _wire(mk, gen)
    _set(mk, "intattribs", 1)
    _set(mk, "intname1", "grp")
    _set(mk, "intsize1", 1)
    _set(mk, "intvalue1", (3, 0, 0, 0))
    part = _mk(top, "partitionbyattribute")
    _wire(part, mk)
    _set(part, "attributes", 1)
    _set(part, "name1", "grp")
    _set(part, "type1", 0)
    wait = _mk(top, "waitforall")
    _wire(wait, part)
    wait.cookWorkItems(block=True)
    counts = {n.name(): len(_top_items(n)) for n in (gen, mk, part, wait)}
    ok = (counts[gen.name()] == 10 and counts[mk.name()] == 10
          and 1 <= counts[part.name()] < 10 and counts[wait.name()] == 1)
    return _res(ok, {"items_per_node": counts},
                "partition attribute is a constant int, so one partition forms; " + _errs(gen, mk, part, wait))


def build_tops_filecache(ctx):
    geo = ctx.fresh("sop")
    box = _mk(geo, "box")
    out = _mk(geo, "null", "OUT_cache")
    _wire(out, box)
    top = ctx.fresh("top")
    fc = _mk(top, "labs::topfilecache::2.0")
    root = _fwd(os.path.join(ctx.tmpdir, "topfc"))
    _set(fc, "soppath", out.path())
    _set(fc, "basedir", root)
    _set(fc, "basename", "boxcache")
    _set(fc, "trange", "range")
    _set(fc, "f", (1, 3, 1))
    hou.hipFile.save(_fwd(os.path.join(ctx.tmpdir, "topfc.hip")))
    items1 = _top_cook(fc)
    files1 = {p: os.path.getmtime(p) for p in _newest_files(root, "*.bgeo.sc")}
    items2 = _top_cook(fc)
    files2 = {p: os.path.getmtime(p) for p in _newest_files(root, "*.bgeo.sc")}
    ok = len(files1) == 3 and files1 == files2 and len(items2) >= 3
    return _res(ok, {"items_cook1": len(items1), "items_cook2": len(items2),
                     "files_after_cook1": len(files1), "files_after_cook2": len(files2),
                     "mtimes_unchanged": files1 == files2},
                "second cook counted as cached when no file was rewritten; hip saved first because "
                "items cook out of process; " + _errs(fc))


def build_tops_filepattern_ffmpeg(ctx):
    frames = os.path.join(ctx.tmpdir, "frames")
    os.makedirs(frames, exist_ok=True)
    for i in range(1, 6):
        _make_png(os.path.join(frames, f"frame.{i:04d}.png"), 40 * i)
    top = ctx.fresh("top")
    fp = _mk(top, "filepattern")
    _set(fp, "pattern", _fwd(os.path.join(frames, "frame.*.png")))
    _set(fp, "split", 1)
    _set(fp, "overrideresultdatatag", 1)
    _set(fp, "resultdatatag", "file/image")
    _set(fp, "nomatchbehavior", "error")
    wait = _mk(top, "waitforall")
    _wire(wait, fp)
    _set(wait, "pdg_partitionmergeoutputs", 4)
    enc = _mk(top, "ffmpegencodevideo")
    _wire(enc, wait)
    mp4 = _fwd(os.path.join(ctx.tmpdir, "out.mp4"))
    _set(enc, "inputsource", 0)
    _set(enc, "inputfiletag", "file/image")
    _set(enc, "outputfilepath", mp4)
    _set(enc, "fps", 24)
    _set(enc, "videocodec", "libx264")
    _set(enc, "pixelformat", "yuv420p")
    enc_items = _top_cook(enc)
    n_fp, n_wait = len(_top_items(fp)), len(_top_items(wait))
    outs = []
    for w in enc_items:
        outs.extend(getattr(f, "path", str(f)) for f in w.outputFiles)
    size = os.path.getsize(mp4) if os.path.exists(mp4) else 0
    ok = n_fp == 5 and n_wait == 1 and len(enc_items) == 1 and size > 0
    return _res(ok, {"filepattern_items": n_fp, "waitforall_items": n_wait,
                     "encode_items": len(enc_items), "encode_outputs": outs, "mp4_bytes": size},
                "PNG frames written with stdlib zlib/struct; ffmpeg must be on PATH; " + _errs(enc))


def build_tops_scheduler_choice(ctx):
    top = ctx.fresh("top")
    sched = _mk(top, "localscheduler")
    _set(sched, "maxprocsmenu", "1")
    _set(sched, "maxprocs", 2)
    _set(top, "topscheduler", sched.path())
    wedge = _mk(top, "wedge")
    _set(wedge, "wedgecount", 4)
    scr = _mk(top, "pythonscript")
    _wire(scr, wedge)
    _set(scr, "pdg_cooktype", 2)
    slots = _fwd(os.path.join(ctx.tmpdir, "slots"))
    os.makedirs(slots, exist_ok=True)
    _set(scr, "script",
         "import time\n"
         "t0 = time.time()\n"
         "time.sleep(0.8)\n"
         "t1 = time.time()\n"
         f"open(r'{slots}/slot_%d.txt' % work_item.index, 'w').write('%f %f' % (t0, t1))\n")
    hou.hipFile.save(_fwd(os.path.join(ctx.tmpdir, "sched.hip")))
    items = _top_cook(scr)
    spans = []
    for p in glob.glob(slots + "/slot_*.txt"):
        with open(p) as fh:
            a, b = fh.read().split()
        spans.append((float(a), float(b)))
    peak = 0
    for a, _b in spans:
        peak = max(peak, sum(1 for s, e in spans if s <= a < e))
    ok = (len(items) == 4 and len(spans) == 4 and 1 <= peak <= 2
          and int(sched.parm("maxprocs").eval()) == 2)
    return _res(ok, {"items": len(items), "slot_files": len(spans), "peak_concurrent": peak,
                     "maxprocs": int(sched.parm("maxprocs").eval())},
                "concurrency measured from per-item start/end timestamps written by the script; " + _errs(scr))


def build_tops_render_frames(ctx):
    geo = ctx.fresh("sop")
    box = _mk(geo, "box")
    rop = _mk(geo, "rop_geometry")
    _wire(rop, box)
    _set(rop, "soppath", box.path())
    outdir = _fwd(os.path.join(ctx.tmpdir, "render"))
    os.makedirs(outdir, exist_ok=True)
    _set(rop, "sopoutput", outdir + "/cube.$F4.bgeo.sc")
    top = ctx.fresh("top")
    fetch = _mk(top, "ropfetch")
    _set(fetch, "roppath", rop.path())
    _set(fetch, "framegeneration", 1)
    _set(fetch, "range", (1, 3, 1))
    hou.hipFile.save(_fwd(os.path.join(ctx.tmpdir, "render.hip")))
    items = _top_cook(fetch)
    files = sorted(glob.glob(outdir + "/cube.*.bgeo.sc"))
    ok = len(items) == 3 and len(files) == 3
    return _res(ok, {"items": len(items), "output_files": [os.path.basename(f) for f in files]},
                "cheap geometry ROP (rop_geometry in the SOP network) stands in for a render ROP; "
                "hip saved first because items cook out of process; " + _errs(fetch))



# ---------------------------------------------------------------------------
# APEX
# ---------------------------------------------------------------------------

def _is_graph(geo):
    return geo is not None and geo.findPointAttrib("callback") is not None


def _apex_walk(geo, prefix="", depth=0, found=None):
    """[(folder label, graph geometry), ...] for ``geo`` and every packed folder in it."""
    if found is None:
        found = []
    if geo is None or depth > 4 or len(found) > 200:
        return found
    if _is_graph(geo):
        found.append((prefix or "/", geo))
    if _prc(geo) <= 5000:
        names = _prim_names(geo)
        for i, pr in enumerate(geo.prims()):
            if isinstance(pr, hou.PackedPrim):
                lab = names[i] if i < len(names) and names[i] else f"prim_{i}"
                _apex_walk(pr.getEmbeddedGeometry(), prefix + lab + "/", depth + 1, found)
    return found


def _apex_stats(geo):
    """node_count / wire_count / control_count of every APEX graph held in ``geo``."""
    graphs = _apex_walk(geo)
    nodes = wires = controls = 0
    for _lab, g in graphs:
        nodes += _pc(g)
        wires += _prc(g)
        if g.findPointAttrib("tags") is not None:
            for pt in g.points():
                if "control" in pt.attribValue("tags"):
                    controls += 1
    return {"graphs": len(graphs), "node_count": nodes, "wire_count": wires,
            "control_count": controls, "labels": [lab for lab, _g in graphs][:12]}


def _electra_pack(geo, addbaserig=True):
    el = _mk(geo, "testgeometry_electra")
    _set(el, "output", "skin")
    pk = _mk(geo, "apex::packcharacter")
    _wire(pk, el, 1, 0)
    _wire(pk, el, 2, 1)
    _set(pk, "addbaserig", 1 if addbaserig else 0)
    return el, pk


def build_apex_autorig_biped(ctx):
    geo = ctx.fresh("sop")
    el, pk = _electra_pack(geo)
    out = _mk(geo, "null", "OUT_char")
    _wire(out, pk)
    hou.setFrame(1)
    out.cook(force=True)
    st = _apex_stats(out.geometry())
    ok = st["node_count"] > 0 and any("Base.rig" in lab for lab in st["labels"])
    return _res(ok, st, _errs(el, pk, out))


def build_apex_rig_components(ctx):
    geo = ctx.fresh("sop")
    el, pk = _electra_pack(geo)
    hou.setFrame(1)
    pk.cook(force=True)
    before = _apex_stats(pk.geometry())
    comp = _mk(geo, "apex::autorigcomponent::3.0")
    _wire(comp, pk, 0, 0)
    _set(comp, "componentsource", "root")
    _set(comp, "inputrigname", "Base.rig")
    _set(comp, "rigsource", 0)
    comp.cook(force=True)
    after = _apex_stats(_geo(comp, 0))
    ok = after["control_count"] > before["control_count"]
    return _res(ok, {"controls_before": before["control_count"], "controls_after": after["control_count"],
                     "nodes_before": before["node_count"], "nodes_after": after["node_count"]},
                _errs(el, pk, comp))


def _electra_scene(geo, charname="electra"):
    el = _mk(geo, "testgeometry_electra")
    _set(el, "output", "character")
    add = _mk(geo, "apex::sceneaddcharacter")
    _wire(add, el, 1, 0)
    _set(add, "charactername", charname)
    anim = _mk(geo, "apex::sceneanimate")
    _wire(anim, add, 0, 0)
    return el, add, anim


def build_apex_animate(ctx):
    geo = ctx.fresh("sop")
    el, add, anim = _electra_scene(geo)
    _set(anim, "enableanimation", 1)
    hou.setFrame(1)
    anim.cook(force=True)
    scene_prims = _prc(_geo(anim, 0))
    evaluated_pts = _pc(_geo(anim, 1))
    # LOP side: electra(character) -> null in a SOP network, then Solaris import + animate.
    src = ctx.fresh("sop")
    el2 = _mk(src, "testgeometry_electra")
    _set(el2, "output", "character")
    nul = _mk(src, "null", "OUT_char")
    _wire(nul, el2, 0, 0)
    lop = ctx.fresh("lop")
    imp = _mk(lop, "sopimportapexscene")
    _set(imp, "importmode", "char")
    _set(imp, "soppath", nul.path())
    _set(imp, "pathprefix", "/electra")
    _set(imp, "scenesavepath", _fwd(os.path.join(ctx.tmpdir, "scene.bgeo.sc")))
    _set(imp, "rigsavepath", _fwd(os.path.join(ctx.tmpdir, "rig.bgeo.sc")))
    ana = _mk(lop, "apexanimate")
    _wire(ana, imp, 0, 0)
    _set(ana, "sceneprim", "/scene")
    _set(ana, "animsavepath", _fwd(os.path.join(ctx.tmpdir, "anim.bgeo.sc")))
    ana.cook(force=True)
    stage = ana.stage()
    api = [p.GetPath().pathString for p in stage.Traverse()
           if any("HoudiniApexCharacterAPI" in s for s in p.GetAppliedSchemas())]
    ok = scene_prims > 0 and evaluated_pts > 0 and len(api) > 0
    return _res(ok, {"sop_scene_prims": scene_prims, "sop_evaluated_points": evaluated_pts,
                     "lop_prims_with_character_api": len(api), "lop_api_paths": api[:6]},
                "LOP source SOPs live in an /obj geo (not inside a sopcreate); " + _errs(anim, imp, ana))


def build_apex_inspect_rig(ctx):
    geo = ctx.fresh("sop")
    el, pk = _electra_pack(geo)
    hou.setFrame(1)
    pk.cook(force=True)
    st = _apex_stats(pk.geometry())
    ok = st["node_count"] > 0 and st["wire_count"] > 0 and st["control_count"] >= 1
    return _res(ok, st, "graph read with the same folder walk as python/synapse/server/apex_graph.py; "
                + _errs(el, pk))


def build_apex_procedural_motion_layer(ctx):
    geo = ctx.fresh("sop")
    el, add, anim = _electra_scene(geo)
    unp = _mk(geo, "apex::unpackcharacter")
    _wire(unp, anim, 0, 0)
    _set(unp, "charname", "electra")
    pose = _tap(unp, 3)
    wob = _mk(geo, "attribwrangle")
    _wire(wob, pose, 0, 0)
    _set(wob, "class", 2)
    _set(wob, "snippet", "v@P += set(0.0, 0.05 * sin(@Time * 6.0 + @ptnum), 0.0);")
    afs = _mk(geo, "apex::animationfromskeleton")
    _wire(afs, unp, 0, 0)
    _wire(afs, wob, 1, 0)
    _set(afs, "rigpath", "/electra.char/Base.rig")
    _set(afs, "skeletonpath", "/electra.char/Base.skel")
    _set(afs, "framerangemode", "range")
    _set(afs, "framerange", (1, 12))
    _set(afs, "createnewlayer", 1)
    _set(afs, "newlayer", "wobble")
    _set(afs, "mapusing", "mappingproperty")
    _set(afs, "replaceexistinganim", 0)
    anim2 = _mk(geo, "apex::sceneanimate")
    _wire(anim2, afs, 0, 0)
    hou.setFrame(6)
    anim.cook(force=True)
    base = list(_geo(anim, 1).pointFloatAttribValues("P"))
    anim2.cook(force=True)
    layered = list(_geo(anim2, 1).pointFloatAttribValues("P"))
    if len(base) == len(layered) and base:
        diff = max(abs(a - b) for a, b in zip(base, layered))
    else:
        diff = float("inf") if base != layered else 0.0
    ok = diff > 1e-6
    return _res(ok, {"base_values": len(base), "layered_values": len(layered), "max_abs_diff_f6": diff},
                "VOP noise replaced by an attribwrangle (sin of @Time) moving P; " + _errs(anim, unp, wob, afs, anim2))



# ---------------------------------------------------------------------------
# COPs (Copernicus)
# ---------------------------------------------------------------------------

def _cop_net(ctx, res=256):
    net = ctx.fresh("cop")
    _set(net, "setres", 1)
    _set(net, "res", (res, res))
    return net


def _layer_arr(node, name=None):
    """(float array, channel count, (xres, yres)) of ``node``'s layer, cooked fresh."""
    from array import array

    node.cook(force=True)
    lay = node.layer(name) if name else node.layer()
    ch = lay.channelCount()
    raw = lay.allBufferElements(hou.imageLayerStorageType.Float32, ch)
    arr = array("f")
    arr.frombytes(bytes(raw))
    res = lay.bufferResolution()
    return arr, ch, (int(res[0]), int(res[1]))


def _arr_stats(arr, ch):
    """min / max / mean per channel of an interleaved float array."""
    out = []
    for c in range(max(ch, 1)):
        col = arr[c::max(ch, 1)]
        out.append({"min": round(min(col), 5), "max": round(max(col), 5),
                    "mean": round(sum(col) / len(col), 5)})
    return out


def _mad(a, b):
    """Mean absolute difference of two float arrays (inf when sizes differ)."""
    if len(a) != len(b) or not len(a):
        return float("inf")
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def build_cop_reaction_diffusion_native(ctx):
    net = _cop_net(ctx)
    src = _mk(net, "fractalnoise")
    rd0 = _mk(net, "reactiondiffusion_block_begin")
    _wire(rd0, src, 0, 0)
    rd1 = _mk(net, "reactiondiffusion_block_end")
    _wire(rd1, rd0, 0, 0)
    _set(rd0, "blockpath", rd1.path())
    _set(rd0, "continuousactivation", 1)
    _set(rd1, "model", 0)
    _set(rd1, "presetsgs", "spots")
    _set(rd1, "simulate", 1)
    _set(rd1, "startframe", 1)
    _set(rd1, "substeps", 1)
    out = _mk(net, "null", "OUT_product")
    _wire(out, rd1, 0, 0)
    hou.setFrame(1)
    a1, ch, res = _layer_arr(out)
    s1 = _arr_stats(a1, ch)
    for f in range(2, 13):
        hou.setFrame(f)
        out.cook()
    a12, ch12, _res12 = _layer_arr(out)
    s12 = _arr_stats(a12, ch12)
    spread = max(c["max"] - c["min"] for c in s12)
    diff = _mad(a1, a12)
    ok = spread > 0.2 and diff > 1e-4
    return _res(ok, {"resolution": res, "channels": ch, "stats_f1": s1, "stats_f12": s12,
                     "spread_f12": spread, "mean_abs_diff_f1_f12": diff},
                _errs(src, rd0, rd1, out))


def build_cop_flow_uv_advection(ctx):
    net = _cop_net(ctx)
    uvm = _mk(net, "uvmap")
    _set(uvm, "uvspace", "image")
    u2c = _mk(net, "uvtorgb")
    _wire(u2c, uvm, 0, 0)
    noise = _mk(net, "fractalnoise", "vel_noise")
    slope = _mk(net, "slopedir")
    _wire(slope, noise, 0, 0)
    fb = _mk(net, "flow_block_begin")
    fe = _mk(net, "flow_block_end")
    _wire(fb, u2c, 0, 0)
    _wire(fb, slope, 1, 0)
    _wire_streams(fe, fb, 3)
    _set(fb, "blockpath", fe.path())
    _set(fb, "advectlist", "*")
    _set(fe, "simulate", 1)
    _set(fe, "startframe", 1)
    _set(fe, "timescale", 1.0)
    _set(fe, "substeps", 1)
    _set(fe, "pressure_iterations", 4)
    r2uv = _mk(net, "rgbatouv")
    _wire(r2uv, fe, 0, 0)
    texsrc = _mk(net, "fractalnoise", "source_image")
    smp = _mk(net, "sample")
    _wire(smp, r2uv, 0, 0)
    _wire(smp, texsrc, 2, 0)
    _set(smp, "uvspace", "image")
    rg = _tap(r2uv, 0)
    ident = _tap(uvm, 0)
    hou.setFrame(1)
    s1, ch, res = _layer_arr(smp)
    src1, _c, _r = _layer_arr(texsrc)
    d_src_f1 = _mad(s1, src1)
    for f in range(2, 13):
        hou.setFrame(f)
        smp.cook()
    s12, _c12, _r12 = _layer_arr(smp)
    rg12, _cr, _rr = _layer_arr(rg)
    id12, _ci, _ri = _layer_arr(ident)
    d_f12 = _mad(s12, s1)
    d_rg = _mad(rg12, id12)
    ok = d_src_f1 < 0.02 and d_f12 > 1e-4 and d_rg > 1e-5
    return _res(ok, {"resolution": res, "sample_vs_source_f1": d_src_f1,
                     "sample_f12_vs_f1": d_f12, "rg_vs_identity_uv_f12": d_rg},
                "cache node after the block omitted (does not change the readback); "
                + _errs(uvm, u2c, fb, fe, r2uv, smp))


def build_cop_seamless_uv_attributes(ctx):
    net = _cop_net(ctx)
    pig = _mk(net, "testgeometry_pighead")
    adj = _mk(net, "geotoadjacency")
    _wire(adj, pig, 1, 0)
    _set(adj, "uvattrib", "uv")
    smp = _mk(net, "adjacency_attribsample")
    _wire(smp, adj, 0, 0)
    _set(smp, "attribute", "P")
    _set(smp, "class", "point")
    out = _mk(net, "null", "OUT_attr")
    _wire(out, smp, 0, 0)
    hou.setFrame(1)
    arr, ch, res = _layer_arr(out)
    st = _arr_stats(arr, ch)
    ok = len(arr) > 0 and any(c["max"] - c["min"] > 1e-4 for c in st)
    return _res(ok, {"resolution": res, "channels": ch, "per_channel": st},
                "non-constant layer checked; seam-match across UV islands was not measured; "
                + _errs(pig, adj, smp, out))


def build_cop_sop_round_trip(ctx):
    src = ctx.fresh("sop")
    ln = _mk(src, "line")
    sop_out = _mk(src, "null", "OUT_curve")
    _wire(sop_out, ln, 0, 0)
    net = _cop_net(ctx)
    imp = _mk(net, "sopimport")
    _set(imp, "usesoppath", 1)
    _set(imp, "soppath", sop_out.path())
    setup = _mk(net, "rasterizesetup")
    _wire(setup, imp, 0, 0)
    _set(setup, "fit", "bbox")
    rast = _mk(net, "rasterizecurves")
    _wire(rast, setup, 0, 0)
    _wire(rast, imp, 1, 0)
    _set(rast, "quicksetup", "alpha")
    _set(rast, "units", "pixels")
    _set(rast, "width_pixel", 4.0)
    hou.setFrame(1)
    arr, ch, res = _layer_arr(rast, "alpha")
    amax = max(arr) if len(arr) else 0.0
    back = ctx.fresh("sop")
    cn = _mk(back, "copnet")
    _set(cn, "usecoppath", 1)
    _set(cn, "coppath", rast.path())
    _set(cn, "singleoutput", 1)
    _set(cn, "output", 0)
    cn.cook(force=True)
    vols = sum(1 for p in cn.geometry().prims() if isinstance(p, hou.Volume))
    ok = amax > 0 and vols >= 1
    return _res(ok, {"resolution": res, "alpha_max": amax, "sop_volume_prims": vols},
                "trace / attribfrommap half of the card not exercised; " + _errs(imp, setup, rast, cn))



# ---------------------------------------------------------------------------
# Solaris (LOPs)
# ---------------------------------------------------------------------------

def _lop_prims(node):
    node.cook(force=True)
    return list(node.stage().Traverse())


def _instancer_counts(node):
    """Position counts of every PointInstancer on the stage of ``node``."""
    from pxr import UsdGeom

    return [len(UsdGeom.PointInstancer(p).GetPositionsAttr().Get() or [])
            for p in _lop_prims(node) if p.GetTypeName() == "PointInstancer"]


def _lop_ground(ctx, lop):
    """A SOP grid imported as a Mesh prim at /ground."""
    src = ctx.fresh("sop")
    gr = _mk(src, "grid")
    _set(gr, "size", (10, 10))
    out = _mk(src, "null", "OUT_ground")
    _wire(out, gr)
    imp = _mk(lop, "sopimport")
    _set(imp, "soppath", out.path())
    _set(imp, "pathprefix", "/ground")
    return imp


def build_solaris_scatter_instances(ctx):
    lop = ctx.fresh("lop")
    ground = _lop_ground(ctx, lop)
    proto = _mk(lop, "sphere")
    _set(proto, "radius", 0.1)
    sc = _mk(lop, "scatterinstances")
    _wire(sc, ground, 0, 0)
    _wire(sc, proto, 1, 0)
    _set(sc, "primpath", "/scatter")
    _set(sc, "scattertargetgeometry", "%type(Mesh)")
    _set(sc, "scattermethod", 0)
    _set(sc, "scattercount", 200)
    _set(sc, "executionmode", 1)
    _set(sc, "addprototypesfromsecondinput", 1)
    _set(sc, "protopattern", "/sphere*")
    base = _instancer_counts(sc)
    _set(sc, "enabledirection", 1)
    _set(sc, "maxangle", 45.0)
    masked = _instancer_counts(sc)
    n0 = sum(base)
    n1 = sum(masked)
    ok = len(base) > 0 and 0 < n0 <= 200 and n1 <= n0
    return _res(ok, {"instancers": len(base), "positions": n0, "positions_with_direction_mask": n1},
                "scatter target pattern %type(Mesh); prototype is a sphere LOP on input 2; " + _errs(ground, proto, sc))


def build_solaris_component_builder_h22(ctx):
    src = ctx.fresh("sop")
    bx = _mk(src, "box")
    sop_out = _mk(src, "null", "OUT_geo")
    _wire(sop_out, bx)
    lop = ctx.fresh("lop")
    cg = _mk(lop, "componentgeometry")
    _set(cg, "sourceinput", 2)
    _set(cg, "sourcesop", sop_out.path())
    ml = _mk(lop, "materiallibrary")
    cm = _mk(lop, "componentmaterial")
    _wire(cm, cg, 0, 0)
    _wire(cm, ml, 1, 0)
    co = _mk(lop, "componentoutput")
    _wire(co, cm, 0, 0)
    _set(co, "rootprim", "/testasset")
    _set(co, "kind", "component")
    co.cook(force=True)
    stage = co.stage()
    root = stage.GetPrimAtPath("/testasset")
    kids = [c.GetName() for c in root.GetChildren()] if root and root.IsValid() else []
    top = [c.GetName() for c in stage.GetPseudoRoot().GetChildren()]
    thumb = int(co.parm("thumbnailmode").eval())
    ok = bool(root) and root.IsValid() and "geo" in kids and "mtl" in kids and thumb == 3
    return _res(ok, {"top_level_prims": top, "testasset_children": kids, "thumbnailmode": thumb},
                "geometry taken from an external SOP network (sourceinput 2) instead of the internal one; "
                + _errs(cg, cm, co))


def build_solaris_render_passes(ctx):
    lop = ctx.fresh("lop")
    sph = _mk(lop, "sphere")
    krs = _mk(lop, "karmarendersettings")
    _wire(krs, sph, 0, 0)
    rp = _mk(lop, "renderpass")
    _wire(rp, krs, 0, 0)
    _set(rp, "primpath", "/Render/Passes/beauty")
    _set(rp, "renderSource", "/Render/" + krs.name())
    _set(rp, "xn__collectionmatte_m0a", "/" + sph.name())
    prims = _lop_prims(rp)
    rp_prim = next((p for p in prims if p.GetPath().pathString == "/Render/Passes/beauty"), None)
    matte_hits = []
    if rp_prim is not None:
        for rel in rp_prim.GetRelationships():
            if "matte" in rel.GetName():
                matte_hits.extend(t.pathString for t in rel.GetTargets())
        for at in rp_prim.GetAttributes():
            if "matte" in at.GetName():
                matte_hits.append(str(at.Get()))
    ok = (rp_prim is not None and "RenderPass" in rp_prim.GetTypeName()
          and any(sph.name() in h for h in matte_hits))
    return _res(ok, {"renderpass_type": rp_prim.GetTypeName() if rp_prim is not None else None,
                     "matte_entries": matte_hits[:6]}, _errs(sph, krs, rp))


def build_solaris_image_filters(ctx):
    lop = ctx.fresh("lop")
    flt = _mk(lop, "imagefilter")
    flt_path = "/Render/ImageFilter/" + flt.name()
    krs = _mk(lop, "karmarendersettings")
    _wire(krs, flt, 0, 0)
    _set(krs, "cop_imagefilters", 1)
    _set(krs, "cop_filter_1", flt_path)
    _set(krs, "cop_filter_enable_1", 1)
    prims = _lop_prims(krs)
    lst = next((p for p in prims if p.GetPath().pathString == flt_path), None)
    kids = [c.GetName() for c in lst.GetChildren()] if lst is not None else []
    ok = (lst is not None and lst.GetTypeName() == "HoudiniImageFilterList"
          and krs.parm("cop_filter_1").eval() == flt_path)
    return _res(ok, {"filterlist_type": lst.GetTypeName() if lst is not None else None,
                     "filter_children": kids, "cop_filter_1": krs.parm("cop_filter_1").eval()},
                _errs(flt, krs))


def build_solaris_light_filters_blocker(ctx):
    lop = ctx.fresh("lop")
    blk = _mk(lop, "karmablockerlightfilter")
    _set(blk, "primpath", "/lightFilters/blocker1")
    _set(blk, "xn__inputsshape_zta", "box")
    lt = _mk(lop, "light::2.0")
    _set(lt, "primpath", "/lights/key")
    _set(lt, "xn__lightfilters_lva", "/lightFilters/blocker1")
    mg = _mk(lop, "merge")
    _wire(mg, lt, 0, 0)
    _wire(mg, blk, 1, 0)
    prims = _lop_prims(mg)
    bp = next((p for p in prims if p.GetPath().pathString == "/lightFilters/blocker1"), None)
    lp = next((p for p in prims if p.GetPath().pathString == "/lights/key"), None)
    rel = lp.GetRelationship("light:filters") if lp is not None else None
    targets = [t.pathString for t in rel.GetTargets()] if rel else []
    ok = (bp is not None and bp.GetTypeName() == "KarmaBlockerLightFilter"
          and "/lightFilters/blocker1" in targets)
    return _res(ok, {"blocker_type": bp.GetTypeName() if bp is not None else None,
                     "light_filters_targets": targets}, _errs(blk, lt, mg))


# ---------------------------------------------------------------------------
# SOP recipes
# ---------------------------------------------------------------------------

def build_sop_scatter_copy(ctx):
    geo = ctx.fresh("sop")
    gr = _mk(geo, "grid")
    _set(gr, "size", (10, 10))
    sc = _mk(geo, "scatter::2.0")
    _wire(sc, gr, 0, 0)
    _set(sc, "generateby", "bydensity")
    _set(sc, "forcetotal", 1)
    _set(sc, "npts", 100)
    _set(sc, "relaxpoints", 1)
    _set(sc, "relaxiterations", 10)
    sph = _mk(geo, "sphere")
    _set(sph, "type", "polymesh")
    _set(sph, "rad", (0.05, 0.05, 0.05))
    cp = _mk(geo, "copytopoints::2.0")
    _wire(cp, sph, 0, 0)
    _wire(cp, sc, 1, 0)
    _set(cp, "transform", 1)
    _set(cp, "pack", 0)
    hou.setFrame(1)
    cp.cook(force=True)
    sc_pts = _pc(sc.geometry())
    src_pts = _pc(sph.geometry())
    out_pts = _pc(cp.geometry())
    bb, gb = _bbox(cp.geometry()), _bbox(gr.geometry())
    near = all(abs(a - b) < 1.0 for a, b in zip((bb[0], bb[2], bb[3], bb[5]), (gb[0], gb[2], gb[3], gb[5])))
    ok = sc_pts == 100 and out_pts == 100 * src_pts and near
    return _res(ok, {"scatter_points": sc_pts, "source_points": src_pts, "copy_points": out_pts,
                     "result_bbox": bb, "grid_bbox": gb}, _errs(gr, sc, sph, cp))


def build_sop_point_deform_proxy(ctx):
    geo = ctx.fresh("sop")
    model = _mk(geo, "sphere")
    _set(model, "type", "polymesh")
    _set(model, "rows", 40)
    _set(model, "cols", 40)
    proxy = _mk(geo, "sphere")
    _set(proxy, "type", "polymesh")
    _set(proxy, "rows", 8)
    _set(proxy, "cols", 8)
    anim = _mk(geo, "xform")
    _wire(anim, proxy, 0, 0)
    _expr(anim, "tx", "($F-1)*0.2")
    rest = _mk(geo, "timeshift")
    _wire(rest, anim, 0, 0)
    _set(rest, "method", "byframe")
    _set(rest, "frame", 1)
    _set(rest, "integerframe", 1)
    pd = _mk(geo, "pointdeform")
    _wire(pd, model, 0, 0)
    _wire(pd, rest, 1, 0)
    _wire(pd, anim, 2, 0)
    _set(pd, "mode", "capturedeform")
    _set(pd, "radius", 0.8)
    _set(pd, "minpt", 1)
    _set(pd, "maxpt", 100)
    _set(pd, "rigidprojection", 1)
    hou.setFrame(1)
    pd.cook(force=True)
    n_model = _pc(model.geometry())
    n_f1 = _pc(pd.geometry())
    bb1, bm = _bbox(pd.geometry()), _bbox(model.geometry())
    hou.setFrame(12)
    pd.cook(force=True)
    bb12, bp12 = _bbox(pd.geometry()), _bbox(anim.geometry())
    cx12 = (bb12[0] + bb12[3]) / 2.0
    cxp12 = (bp12[0] + bp12[3]) / 2.0
    same_f1 = all(abs(a - b) < 1e-3 for a, b in zip(bb1, bm))
    ok = n_f1 == n_model and same_f1 and abs(cx12 - cxp12) < 0.15 and cx12 > 1.0
    return _res(ok, {"model_points": n_model, "output_points_f1": n_f1, "bbox_f1": bb1,
                     "bbox_f12": bb12, "proxy_bbox_f12": bp12},
                "proxy is a translated low-res sphere (xform tx expression); " + _errs(model, rest, pd))


def build_sop_knit_fabric(ctx):
    geo = ctx.fresh("sop")
    ln = _mk(geo, "line")
    _set(ln, "points", 200)
    _set(ln, "dist", 10.0)
    _set(ln, "dir", (1, 0, 0))
    wr = _mk(geo, "attribwrangle")
    _wire(wr, ln, 0, 0)
    _set(wr, "class", 2)
    _set(wr, "snippet",
         "float freq = 8.0;\n"
         "float amp = 0.1;\n"
         "float bulge = 0.05;\n"
         "float phase = (@P.x / 10.0) * freq * 6.2831853;\n"
         "@P.z += amp * sin(phase);\n"
         "@P.y += amp * cos(phase);\n"
         "@P.x += bulge * sin(phase);\n")
    rows = 10
    step = 0.2
    cx = _mk(geo, "copyxform")
    _wire(cx, wr, 0, 0)
    _set(cx, "ncy", rows)
    _set(cx, "t", (0, step, 0))
    sw = _mk(geo, "sweep::2.0")
    _wire(sw, cx, 0, 0)
    _set(sw, "surfaceshape", "tube")
    _set(sw, "surfacetype", "cols")
    _set(sw, "cols", 6)
    _set(sw, "radius", 0.02)
    hou.setFrame(1)
    sw.cook(force=True)
    g = sw.geometry()
    pts = _pc(g)
    bb = _bbox(g)
    height = bb[4] - bb[1]
    width = bb[3] - bb[0]
    ok = (pts > 200 * rows and 9.5 < width < 10.5
          and (rows - 1) * step < height < rows * step + 0.4)
    return _res(ok, {"points": pts, "yarn_points_x_rows": 200 * rows, "bbox": bb,
                     "width": width, "height": height}, _errs(wr, cx, sw))



BUILDERS: dict = {
    "flip_simulation": build_flip_simulation,
    "kinefx_rigging": build_kinefx_rigging,
    "ocean_fx": build_ocean_fx,
    "pyro_simulation": build_pyro_simulation,
    "rbd_simulation": build_rbd_simulation,
    "tops_wedging": build_tops_wedging,
    "vellum_simulation": build_vellum_simulation,
    "rag_dop_rbd_setup": build_rag_dop_rbd_setup,
    "mpm_production_workflows": build_mpm_production_workflows,
    "mpm_solver": build_mpm_solver,
    "tops_advanced": build_tops_advanced,
    "mpm_h22_network": build_mpm_h22_network,
    "mpm_material_presets": build_mpm_material_presets,
    "mpm_troubleshoot": build_mpm_troubleshoot,
    "mpm_surface_render": build_mpm_surface_render,
    "rbd_h22_sop_pipeline": build_rbd_h22_sop_pipeline,
    "rbd_materials_concrete_glass_wood": build_rbd_materials_concrete_glass_wood,
    "rbd_constraints": build_rbd_constraints,
    "rbd_solaris_render": build_rbd_solaris_render,
    "pyro_fire_from_object": build_pyro_fire_from_object,
    "pyro_explosion_burst": build_pyro_explosion_burst,
    "flip_tank_collider": build_flip_tank_collider,
    "ocean_whitewater": build_ocean_whitewater,
    "vellum_cloth_drape_pin": build_vellum_cloth_drape_pin,
    "vellum_hair": build_vellum_hair,
    "vellum_grains": build_vellum_grains,
    "sim_cache": build_sim_cache,
    "tops_filecache": build_tops_filecache,
    "tops_filepattern_ffmpeg": build_tops_filepattern_ffmpeg,
    "tops_scheduler_choice": build_tops_scheduler_choice,
    "tops_render_frames": build_tops_render_frames,
    "apex_autorig_biped": build_apex_autorig_biped,
    "apex_rig_components": build_apex_rig_components,
    "apex_animate": build_apex_animate,
    "apex_inspect_rig": build_apex_inspect_rig,
    "apex_procedural_motion_layer": build_apex_procedural_motion_layer,
    "cop_reaction_diffusion_native": build_cop_reaction_diffusion_native,
    "cop_flow_uv_advection": build_cop_flow_uv_advection,
    "cop_seamless_uv_attributes": build_cop_seamless_uv_attributes,
    "cop_sop_round_trip": build_cop_sop_round_trip,
    "solaris_scatter_instances": build_solaris_scatter_instances,
    "solaris_component_builder_h22": build_solaris_component_builder_h22,
    "solaris_render_passes": build_solaris_render_passes,
    "solaris_image_filters": build_solaris_image_filters,
    "solaris_light_filters_blocker": build_solaris_light_filters_blocker,
    "sop_scatter_copy": build_sop_scatter_copy,
    "sop_point_deform_proxy": build_sop_point_deform_proxy,
    "sop_knit_fabric": build_sop_knit_fabric,
}
