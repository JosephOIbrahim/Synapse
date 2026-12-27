"""Give one object or SOP smoke, or make a small ring that smokes, as a first Pyro setup.

:func:`make` reads the source once, works out sizes in world units, and builds a new object
under ``/obj``: Object Merge, points on the surface, a little moving noise, volumes, Pyro
Solver, File Cache, Pyro Bake Volume. One undo step. The artist's nodes are left as they are,
and the source stays on show, since the smoke comes off it. Nothing is simulated or written
here; "cache the sim" goes through ``cache_control``.

Names, menus and defaults are from the 22.0.508 catalogue. What the values do is from
SideFX's pages, and scripts/pyro_probe.py measures it. ``hou`` is
passed in. Main thread only.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import h22_recipes as recipes
from .cloth import (READ_LIMIT, ClothRefusal, Vec, _about, _after, _box, _count, _find_sop, _frames, _geometry, _height,
                    _home_of, _matrix, _merge, _moves, _PACKED, _to_world, _VOLUMES)
from .cloth import find as _find
from .h22_recipes import set_menu, set_parm
from ..core import undo_record
from ..server.node_placement import arrange_children, place_node
from ..touched import capture

#: True puts the row in Commands. The network and the starting values ran in Houdini 22.0.508 on 2026-12-27, and an
#: artist picked those values from previews drawn side by side.
PROVEN_IN_HOUDINI = True
KEY = "synapse_smoke"                   # userData on the object :func:`make` builds
FRAMES = 72
SOURCE_FRAMES = 48                      # then it stops, so the smoke is also seen to fade
ACROSS = 20                             # voxels along the source's longest side
ENOUGH = 10                             # voxels across, below which a shape can't show
#: Seconds one frame of the test ring took on the processor of a 24-core workstation, without drawing it
#: (scripts/pyro_probe.py, 22.0.508). Sources of 0.25, 1 and 2 units took 0.035 to 0.052: each is ACROSS voxels long.
SECONDS_PER_FRAME = 0.045
#: The solver values set at build. An artist picked rise, fade and churn from previews drawn side by side. At Houdini's
#: own rise of 1.0 the ring's smoke raced to 30 units a second, left its box in 32 frames and drowned the lowest Churn
#: (22.0.508). SideFX's own billowy smoke uses 0.1. Cooling is Houdini's own. Churn 0 is off; detail is the voxel size
#: as voxels along the source's longest side.
CONTROLS_AT_START = {"rise": 0.2, "fade": 0.05, "churn": 0.25, "detail": ACROSS, "cooling": 0.5}


class SmokeRefusal(Exception):
    """This can't give off smoke, or burn, as it stands. The text is for the artist."""


@dataclass(frozen=True)
class Kind:
    """What is built on the shared chain: smoke, or fire (``sims/fire.py``)."""
    name: str                               # "smoke": in node names, notes and refusals
    key: str                                # userData on the object
    volumes: Callable[..., Any]
    solver: Callable[..., Any]
    look: Callable[..., Any]
    notes: Callable[..., List[str]]


# ------------------------------------------------------------------ reading the source


class Source:
    """What was measured on the source, in world units on the start frame."""

    def __init__(self, path: str, low: Vec, high: Vec, sides: Sequence[float], convert: bool, moves: bool) -> None:
        self.path, self.low, self.high, self.convert, self.moves = path, low, high, convert, moves
        _, second, self.size = sorted(sides)
        #: Voxels across the second longest side: a rod has few, and a doorway is flat but has enough.
        self.across = second * ACROSS / self.size if self.size else 0.0


def _read(sop, obj, hou, start: int, end: int, name: str) -> Source:
    where, needs = sop.path(), f"{name.capitalize()} needs a surface to come from"
    geo = _geometry(sop, start, f"source of the {name}")
    prims, points = geo.intrinsicValue("primitivecount"), geo.intrinsicValue("pointcount")
    if not points:
        raise SmokeRefusal(f"{where} is empty. {needs}.")
    if _count(geo, hou, _PACKED):
        raise SmokeRefusal(f"{where} holds packed geometry. Add an Unpack after it and name that node.")
    if _count(geo, hou, _VOLUMES):
        raise SmokeRefusal(f"{where} holds a volume. This setup starts from a surface, so add a Convert VDB set to "
                           f"Polygons and name that node.")
    if not prims:
        raise SmokeRefusal(f"{where} has points but no surface for the {name} to come from.")
    polygons = _count(geo, hou, ("Polygon",))
    some = range(0, prims, max(1, prims // 100))        # hou is slow per face, so a sample
    if _count(geo, hou, ("NURBSCurve", "BezierCurve")) == prims or \
            polygons == prims and not any(geo.prim(i).isClosed() for i in some):
        raise SmokeRefusal(f"{where} holds curves. {needs}, so add a Sweep and name that node.")
    if points > READ_LIMIT:
        raise SmokeRefusal(f"{where} has {points:,} points, which is too heavy to read as a source. Name a lighter "
                           f"mesh. The {name} can't show that much detail.")
    m, box = _matrix(obj, hou, start), geo.boundingBox()
    a, b = box.minvec(), box.maxvec()
    flat = geo.pointFloatAttribValues("P") if polygons == prims else \
        [c for x in (a[0], b[0]) for y in (a[1], b[1]) for z in (a[2], b[2]) for c in (x, y, z)]
    if not math.isfinite(sum(flat)):
        raise SmokeRefusal(f"{where} has a point without a valid position. Clean the mesh first.")
    low, high = _box(_to_world(flat, m))
    # Sides along the object's own axes: a turned crate is no longer than a straight one.
    sides = [(b[i] - a[i]) * math.hypot(*m[4 * i:4 * i + 3]) for i in range(3)]
    if max(sides) <= 0.0:
        raise SmokeRefusal(f"{where} has no size: all its points are on one spot.")
    return Source(where, low, high, sides, polygons < prims, _moves(sop, obj, hou, start, end))


def _shared_notes(source: Source, name: str) -> List[str]:
    says: List[str] = []
    if source.moves:
        says.append(f"The source moves. {name.capitalize()} comes from where it is on each frame, but the movement doesn't push the "
                    f"{name}. The limit box stays where the source starts, and outside it there is no {name}.")
    if source.convert:
        says.append(f"The source isn't all polygons, so the {name} comes from a polygon copy.")
    if source.across < ENOUGH:
        says.append(f"The source is thin, about {source.across:.0f} voxels across. Below {ENOUGH} its shape doesn't show in "
                    f"the {name}. Smaller voxels show it, and cost more time and memory.")
    return says


def _notes(source: Source) -> List[str]:
    says = _shared_notes(source, "smoke")
    # Gravity is the same at every size, so speed over size goes with the square root of Rise over size. With Rise
    # changed as the size is, smoke of any size moves alike.
    if source.size <= 0.5 or source.size >= 2.0:
        small = source.size <= 0.5
        says.append(f"The source is {source.size:.3g} m across at Houdini's scale of one unit per meter, and size changes the "
                    f"look. " + ("Small smoke is quick for its size, as a small flame flickers faster than a bonfire. " if small else
                                 "Large smoke is slow for its size, and that slowness is what makes it look large. ") +
                    f"For the pace of a source one meter across, set Rise to {CONTROLS_AT_START['rise'] * source.size:.2g}.")
    if source.size < 0.02 or source.size > 100.0:
        says.append("That is an unusual size for something that smokes, so check the scale first.")
    return says


def _limit(source: Source) -> Tuple[List[float], List[float], Optional[float]]:
    """(low corner, high corner, floor height or None), so that a test can't fill the memory. Smoke climbs with the
    square root of the source's size and fades at one rate, so a small source needs a column taller for its size.
    The solver keeps voxels only where there is smoke. A floor only when the source stands on or above 0."""
    s = source.size
    above = min(24.0 * s, max(6.0 * s, 8.0 * math.sqrt(s)))
    beside = max(1.5 * s, 0.2 * above)
    floor = 0.0 if source.low[1] >= -1e-3 * s else None
    low = [source.low[0] - beside, source.low[1] - 0.5 * s, source.low[2] - beside]
    high = [source.high[0] + beside, source.high[1] + above, source.high[2] + beside]
    if floor is not None:
        low[1] = max(floor, low[1])
    return low, high, floor


# ------------------------------------------------------------------ building


def _ring(home, rec, hou):
    """One unit across, lying on the floor."""
    ring = recipes.create(home, "torus", "ring", rec, "source", hou)
    set_menu(ring, "type", "poly", rec.parms)
    set_menu(ring, "orient", "y", rec.parms)
    set_parm(ring, "rad", [0.38, 0.12], rec.parms)
    set_parm(ring, "t", [0.0, 0.12, 0.0], rec.parms)
    set_parm(ring, "rows", 16, rec.parms)
    set_parm(ring, "cols", 48, rec.parms)
    return ring


def _volumes(node, size: float, voxel: float, rec, hou, name: str = "smoke", gives: str = "temperature", noisy: str = "uneven_heat",
             uneven: float = 0.4):
    """Points on the surface, a little moving noise on what they give off, and volumes named density and ``gives``."""
    points = _after(node, "pyrosource", name + "_points", "points", rec, hou)
    set_menu(points, "mode", "0", rec.parms)                    # scatter on the surface; a new node keeps the input's points
    set_parm(points, "particlesep", voxel, rec.parms)
    set_parm(points, "particlescale", 2.0, rec.parms)
    for own in ("pointattribs", "vertattribs", "primattribs"):      # the source's own would win over the values below
        set_parm(points, own, f"* ^pscale ^density ^{gives}", rec.parms)
    set_parm(points, "attributes", 2, rec.parms)                # a node made from Python makes none
    for n, one in enumerate(("density", gives), 1):
        set_menu(points, f"attribute{n}", one, rec.parms)
        set_parm(points, f"fval{n}", 1.0, rec.parms)
        set_parm(points, f"scale{n}", 1.0, rec.parms)

    noise = _after(points, "attribnoise", noisy, "noise", rec, hou)
    set_menu(noise, "attribtype", "float", rec.parms)
    set_parm(noise, "attribs", gives, rec.parms)
    set_menu(noise, "class", "point", rec.parms)
    set_menu(noise, "operation", "sub", rec.parms)              # taken away, so that it stays between 0 and 1
    set_menu(noise, "noiserange", "positive", rec.parms)
    set_parm(noise, "amplitude", uneven, rec.parms)
    set_parm(noise, "elementsize", 0.25 * size, rec.parms)
    set_parm(noise, "animated", 1, rec.parms)
    set_parm(noise, "pulseduration", 0.5, rec.parms)

    volumes = _after(noise, "volumerasterizeattributes", name + "_volumes", "rasterize", rec, hou)
    set_parm(volumes, "attributes", f"density {gives}", rec.parms)
    set_parm(volumes, "voxelsize", voxel, rec.parms)
    set_parm(volumes, "particlescale", 1.0, rec.parms)
    # Averages the heat where points overlap. Density still adds up there, to about 5.8 (22.0.508): this node takes it
    # as the points' coverage, which it always sums. That is how dense the smoke looks. It doesn't change how it moves.
    set_parm(volumes, "normalize", 1, rec.parms)
    return points, volumes


def stop_after(solver, frame: int, hou, parm: str = "source_activate") -> None:
    """Every source is on up to and including ``frame``."""
    for n in range(1, int(solver.parm("numsources").eval()) + 1):
        solver.parm(f"{parm}{n}").setExpression(f"$F < {frame + 1}", hou.exprLanguage.Hscript)


def _solver(volumes, size: float, voxel: float, box, floor: Optional[float], start: int, until: int, rec, hou,
            name: str = "smoke"):
    solver = _after(volumes, "pyrosolver", name + "_solver", "solver", rec, hou)
    at = CONTROLS_AT_START
    recipes.clear_keyframes(solver, "startframe")
    low, high = box
    set_menu(solver, "solver", "sparse", rec.parms)             # on the processor; it has no graphics card option
    values: Dict[str, Any] = {
        "startframe": start, "divsize": voxel, "timescale": 1.0,
        "clampsize": 1, "maxsize": [h - l for l, h in zip(low, high)], "t": [(l + h) / 2 for l, h in zip(low, high)],
        # Room kept around the smoke for the next frame. Gravity is the same at every size, so small smoke crosses more voxels.
        "resize_padding": max(0.3 * size, 0.6 * math.sqrt(size)),
        # Rise: heat of 1 is 3000 K and lifts, heat of 0 is the air's 300 K.
        "enable_buoyancy": 1, "buoyancylift": at["rise"], "temperature0": 300.0, "temperature1": 3000.0, "gravaccel": 9.8,
        "tempcooling": at["cooling"],
        # Fade. The clamp clears the thinnest smoke, which would keep the solved region large.
        "enable_dissipation": 1, "dissipation": at["fade"], "dissipation_doclamp": 1, "dissipation_clampbelow": 0.005,
        # Churn. It follows heat at first, and would stay near the source once the smoke cools.
        "enable_turbulence": int(at["churn"] > 0), "turbulence": at["churn"] or 0.25, "turbulence_swirlsize": 0.5 * size,
        "turbulence_influencefield": "density",
        "enable_disturbance": 0, "enable_shredding": 0, "enable_wind": 0, "enable_viscosity": 0,
        "numsources": 2, "numfields": 3}                        # all entries are set here, whatever a new node lists
    for parm, value in values.items():
        set_parm(solver, parm, value, rec.parms)
    set_menu(solver, "closeystatus", "open" if floor is None else "below", rec.parms)
    set_parm(solver, "closeyat", floor or 0.0, rec.parms)
    for n, field in enumerate(("density", "temperature"), 1):
        set_parm(solver, f"source_volume{n}", field, rec.parms)
        set_parm(solver, f"source_vfield{n}", field, rec.parms)
        set_menu(solver, f"source_rank{n}", "scalar", rec.parms)
        set_menu(solver, f"source_voperator{n}", "max", rec.parms)      # refills, and never piles up
        set_parm(solver, f"source_vscale{n}", 1.0, rec.parms)
        set_parm(solver, f"source_vnormalize{n}", 0, rec.parms)         # else max reaches another level at 30 fps
    stop_after(solver, until, hou)
    for n, (field, shows) in enumerate((("density", "smoke"), ("temperature", "invisible"), ("vel", "invisible")), 1):
        set_parm(solver, f"export_enable{n}", 1, rec.parms)
        set_parm(solver, f"export_fieldname{n}", field, rec.parms)
        set_menu(solver, f"export_visible{n}", shows, rec.parms)
    return solver


def _look(cache, rec, hou, name: str = "smoke"):
    look = _after(cache, "pyrobakevolume", name + "_look", "look", rec, hou)
    for parm, value in (("enablesmoke", 1), ("densityscale", 1.0), ("smoke_volumename", "density"), ("enablefire", 0),
                        ("enablescatter", 0), ("assignmaterial", 1)):
        set_parm(look, parm, value, rec.parms)
    look.setDisplayFlag(True)
    look.setRenderFlag(True)
    return look


def make(hou, source: str = "", kind: Optional[Kind] = None) -> Dict[str, Any]:
    """Build the smoke, or another ``kind``. ``source`` "" is the test ring. Raises :class:`SmokeRefusal` before anything is built.
    When a later step fails, what it made is removed and the error is raised."""
    kind = kind or SMOKE
    name = kind.name
    start, last = _frames(hou)
    end = start + FRAMES - 1
    if not source.strip():
        ring = Source("", (-0.5, 0.0, -0.5), (0.5, 0.24, 0.5), (1.0, 0.24, 1.0), False, False)
        return _build(hou, name + "_test", ring, lambda home, rec: _ring(home, rec, hou), start, end, [], kind)
    try:
        sop, obj = _find_sop(hou, source, f"source of the {name}")
        for key, what in KEYS.items():
            old = _home_of(sop, key)
            if old is not None:
                first = _about(old, key).get("source")
                raise SmokeRefusal(f"{old.path()} is already {what} that SYNAPSE made." +
                                   (f" To build another, name what it came from: {first}." if first else ""))
        read = _read(sop, obj, hou, start, end, name)
    except ClothRefusal as exc:                 # the shared readers' words fit smoke too
        raise SmokeRefusal(str(exc)) from exc
    notes = kind.notes(read)
    if start < last < end:
        notes.append(f"Your playback range ends at frame {last}. The {name} runs to frame {end}.")
    twin = next((n.path() for n in hou.node("/obj").children()
                 if _about(n, kind.key).get("source") == read.path and n.isDisplayFlagSet()), "")
    if twin:
        notes.append(f"{twin} is {name} from the same source and is still shown, so the two overlap. Hide one of them.")

    def nodes(home, rec):
        node = _merge(home, read.path, name + "_source", "source", rec, hou)
        if read.convert:
            node = _after(node, "convert", "source_polygons", "polygons", rec, hou)
            set_menu(node, "totype", "poly", rec.parms)
        return node
    return _build(hou, (obj if obj is not None else sop).name() + "_" + name, read, nodes, start, end, notes, kind)


def _build(hou, name: str, source: Source, nodes, start: int, end: int, notes: List[str], kind: Kind) -> Dict[str, Any]:
    voxel, until = source.size / CONTROLS_AT_START["detail"], start + SOURCE_FRAMES - 1
    low, high, floor = _limit(source)
    rec = recipes._Recorder("pyro_" + kind.name)
    with undo_record.build("SYNAPSE: " + kind.name, hou.undos) as step:
        home = hou.node("/obj").createNode("geo", name)
        try:
            home.setDisplayFlag(False)          # nothing cooks while it is half built
            points, volumes = kind.volumes(nodes(home, rec), source.size, voxel, rec, hou)
            solver = kind.solver(volumes, source.size, voxel, (low, high), floor, start, until, rec, hou)
            made = recipes.cache_sim_versioned(solver, name=home.name() + "_cache", frame_range=(start, end), hou_module=hou)
            cache = hou.node(made["cache_node"])
            look = kind.look(cache, rec, hou)
            built = {"points": points, "rasterize": volumes, "solver": solver, "cache": cache, "look": look}
            home.setUserData(kind.key, json.dumps({
                **{role: node.name() for role, node in built.items()}, "start": start, "until": until, "voxel": voxel,
                "size": source.size, "box": [low, high], "floor": floor, "source": source.path}))
            arrange_children(home)
            place_node(home)
            step.made = undo_record.ids(home)
            # On display past the start frame, Houdini would simulate up to the playhead to
            # draw it, before anyone pressed play.
            shows = hou.frame() <= start
            home.setDisplayFlag(shows)
        except Exception:
            home.destroy()
            raise
        capture.built(home, kind.name + "_make", hou)
        return {**{role: node.path() for role, node in built.items()}, "home": home.path(), "source": source.path,
                "frames": [start, end], "source_until": until, "voxel": voxel, "box": [low, high], "floor": floor,
                "notes": notes, "hidden": not shows, "hid_source": False, "check": "check the " + kind.name}


SMOKE = Kind("smoke", KEY, _volumes, _solver, _look, _notes)
#: The marks of what SYNAPSE built on this chain. Neither is a source for the other.
KEYS = {KEY: "smoke", "synapse_fire": "fire"}


# ------------------------------------------------------------------ the reply


def words(made: Dict[str, Any]) -> str:
    """What was built, how long to wait, and what the artist should know about it."""
    first = (f"Smoke: {made['source']} now gives off smoke in {made['home']}, as one undo step." if made["source"] else
             f"Smoke test: a small ring on the floor gives off smoke in {made['home']}, as one undo step.")
    first += f" The source stops after frame {made['source_until']}, and what is left fades until frame {made['frames'][1]}."
    return _reply(made, first, "smoke", SECONDS_PER_FRAME)


def _reply(made: Dict[str, Any], first: str, name: str, pace: Optional[float]) -> str:
    (a, b), (low, high) = made["frames"], made["box"]
    sides = " by ".join(f"{h - l:.3g}" for l, h in zip(low, high))
    limit = f"The {name} stops at a limit box of {sides} units, so that it can't fill the memory. " + (
        "There is no floor." if made["floor"] is None else f"The floor is at a height of {_height(made['floor'])}.")
    wait = "How long it takes to simulate isn't measured yet." if pace is None else (
        f"On the 24-core workstation it was measured on, the test ring took about {_duration(pace * (b - a + 1))} to "
        f"simulate, and sources of other sizes about as long. Drawing it takes extra time.")
    play = (f"{wait} Go to frame {a}" + (f", turn on the display flag of {made['home']}" if made["hidden"] else "") +
            " and press play. Nothing was simulated or written yet.")
    parts = [first, limit, play]
    if made["notes"]:
        parts.append("\n".join("- " + n for n in made["notes"]))
    parts.append(f"To see how it behaves, say \"{made['check']}\". To write frames {a} to {b} to disk, say "
                 f"\"cache the sim\". SYNAPSE asks before it writes.")
    return "\n\n".join(parts)


def _duration(seconds: float) -> str:
    return f"{max(1, round(seconds))} seconds" if seconds < 90 else f"{round(seconds / 60)} minutes"


def find(hou, path: str = "") -> Any:
    """The smoke object at or above ``path``, else the only one in /obj, else None."""
    return _find(hou, path, KEY)
