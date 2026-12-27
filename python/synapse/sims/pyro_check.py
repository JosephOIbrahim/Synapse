"""Check a simulated smoke or fire on the frame that is already cooked. Nothing here cooks.

``sample`` reads whole volumes from Houdini, ``judge`` grades plain numbers without Houdini, and
``check`` puts the two together in words for the artist. No row says that it looks good.

The order of a volume's voxels is assumed, x first, then y, then z, and tested on each read against
single voxels. When they disagree, nothing that needs a position is graded. Two rows need earlier
frames. Those are read from files when the File Cache plays them, and are not checked otherwise.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import numpy as np

from .cloth_check import _n, _on, _row, summary, unready
from .pyro_guide import MARK, notes

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Kind:
    """What is checked. ``gives``: the source's volumes. ``body``: the field that has to be there and to grow."""
    name: str
    mark: str
    gives: tuple
    body: str


SMOKE = Kind("smoke", MARK, ("density", "temperature"), "density")
FIRE = Kind("fire", "synapse_fire", ("burn",), "flame")

THIN = 0.01                 # density below this doesn't count as smoke. The solver clears what is below 0.005
MOST_VOXELS = 8_000_000     # the setup's limit box holds about a million
ACROSS = 10                 # voxels along the source, below which its shape can't show
TENTH = 9                   # the tenth frame, counted from the first
CLOCK = 2.0                 # seconds a file may be older than the one before it


# ------------------------------------------------------------------ the grading, without Houdini

def judge(sample: Dict[str, Any], kind: Kind = SMOKE) -> List[Dict[str, str]]:
    """Grade what :func:`sample` read. Each row is passed, failed, unsure or not checked."""
    smoke = sample.get("smoke") or {}
    fire = kind.body == "flame"
    rows = [_burning(sample.get("source") or {}), _flames(sample, smoke), _soot(sample, smoke)] if fire else [
        _source(sample.get("source") or {}), _smoke(sample, smoke)]
    rows.append(_growing(sample.get("early") or {}, "flame" if fire else "smoke"))
    broken = smoke.get("broken", 0) + smoke.get("broken_speed", 0)
    if smoke.get("why"):
        rows.append(_row("numbers", "not checked", smoke["why"]))
    elif broken:
        rows.append(_row("numbers", "failed", f"{broken:,} values in density{', flame' if fire else ''} or velocity aren't valid numbers, so the solve broke "
                                              f"down. The position of the {kind.name} wasn't measured."))
    elif smoke.get("no_speed"):
        rows.append(_row("numbers", "not checked", f"Every density{' and flame' if fire else ''} value is a valid number. {smoke['no_speed']}"))
    else:
        rows.append(_row("numbers", "passed", f"Every density, {'flame ' if fire else ''}and velocity value is a valid number.".replace(", and", " and")))
    why = smoke.get("why") or (
        "Broken numbers get in the way." if broken else "" if smoke.get("low") or smoke.get("unplaced") else
        f"There is no {'fire or smoke' if fire else 'smoke'} at this frame.")
    if why or smoke.get("unplaced"):
        rows += [_row(name, "not checked", why or smoke["unplaced"]) for name in ("moving up", "limit box", "floor")]
    else:
        rows += [_rising(sample, smoke), _limit(sample, smoke, kind.name), _floor(sample, smoke, kind.name)]
    return rows + [_order(sample.get("files") or {}), _detail(sample, kind.name)]


def _into(sample) -> int:
    return int(sample["frame"]) - int(sample["start"])


def _source(read) -> Dict[str, str]:
    if read.get("why"):
        return _row("source", "not checked", read["why"])
    empty = [name for name in ("density", "temperature") if not read.get(name, 0.0) > 0.0]
    if empty:
        return _row("source", "failed", f"The source holds no {' and no '.join(empty)} above 0. That is the usual reason for "
                                        + ("no smoke." if "density" in empty else "smoke that doesn't rise."))
    return _row("source", "passed", f"The source holds density up to {_n(read['density'])} and "
                                    f"temperature up to {_n(read['temperature'])}.")


def _smoke(sample, read) -> Dict[str, str]:
    if read.get("why"):
        return _row("smoke", "not checked", read["why"])
    if read.get("count"):
        return _row("smoke", "passed", f"There is smoke in {read['count']:,} voxels. The thickest density is {_n(read['most'])}.")
    if _into(sample) <= 0:
        return _row("smoke", "not checked", "This is the first frame, so there may be no smoke yet.")
    if sample["frame"] > sample.get("until", sample["frame"]):
        return _row("smoke", "unsure", f"There is no smoke at this frame. The source stopped after frame {sample['until']}, so it may "
                                       "have faded.")
    return _row("smoke", "failed", f"There is no smoke at this frame, {_into(sample)} frames in.")


def _burning(read) -> Dict[str, str]:
    if read.get("why"):
        return _row("source", "not checked", read["why"])
    if not read.get("burn", 0.0) > 0.0:
        return _row("source", "failed", "The source gives off no flame. That is the usual reason for no fire.")
    return _row("source", "passed", f"The source gives off flame of up to {_n(read['burn'])}.")


def _flames(sample, read) -> Dict[str, str]:
    if read.get("no_flame") or read.get("why"):
        return _row("flames", "not checked", read.get("no_flame") or read["why"])
    if read.get("flames"):
        return _row("flames", "passed", f"There are flames in {read['flames']:,} voxels.")
    if _into(sample) <= 0:
        return _row("flames", "not checked", "This is the first frame, so there may be no flames yet.")
    if sample["frame"] > sample.get("until", sample["frame"]):
        return _row("flames", "passed", f"The flames are out. They got no more fuel after frame {sample['until']}.")
    return _row("flames", "failed", f"There are no flames at this frame, {_into(sample)} frames in, though the source is still on.")


def _soot(sample, read) -> Dict[str, str]:
    if read.get("why"):
        return _row("smoke", "not checked", read["why"])
    if read.get("count"):
        return _row("smoke", "passed", f"There is smoke in {read['count']:,} voxels. The thickest density is {_n(read['most'])}.")
    if sample.get("soot") == 0:
        return _row("smoke", "not checked", "Smoke is off or at 0 on the solver, so this fire makes none.")
    return _row("smoke", "unsure", "There is no smoke at this frame. It comes off the flames as they burn down, and fades after that.")


def _growing(read, what: str) -> Dict[str, str]:
    if read.get("why") or not read:
        return _row("growing", "not checked", read.get("why", "Earlier frames weren't read."))
    (a, less), (b, more) = read["amounts"]
    says = f"The amount of {what} went from {_n(less)} at frame {a} to {_n(more)} at frame {b}."
    return _row("growing", "passed" if more > less else "failed", says)


def _rising(sample, read) -> Dict[str, str]:
    if read.get("up") is None:
        return _row("moving up", "not checked", read.get("no_up") or read.get("no_speed") or "The velocity wasn't read.")
    if _into(sample) <= 0:
        return _row("moving up", "not checked", "This is the first frame, so nothing has moved yet.")
    up, size = read["up"], sample.get("size") or 1.0
    says = f"The {read.get('moving', 'smoke')} moves {'up' if up >= 0 else 'down'} at {_n(abs(up))} units a second on average."
    if up > 0.01 * size:
        return _row("moving up", "passed", says)
    if sample.get("rise") is not None and sample["rise"] <= 0:
        return _row("moving up", "not checked", f"{says} Rise is {_n(sample['rise'])}, so nothing lifts it.")
    if sample["frame"] > sample.get("until", sample["frame"]):
        return _row("moving up", "unsure", f"{says} The source has stopped, so what is left may have cooled.")
    return _row("moving up", "failed", f"{says} It should climb while the source is on.")


def _limit(sample, read, name: str = "smoke") -> Dict[str, str]:
    box, near = sample.get("box"), 1.5 * read["voxel"]
    if not box:
        return _row("limit box", "not checked", f"This {name} has no limit box, so it can keep growing.")
    floor = sample.get("floor")
    sides, reached = ("left", "bottom", "back", "right", "top", "front"), []
    for side, at in enumerate(sides):
        axis, high = side % 3, side >= 3
        edge = box[high][axis]
        if at == "bottom" and floor is not None and edge <= floor + near:
            continue                                    # smoke may lie on the floor
        if (edge - read["high"][axis] if high else read["low"][axis] - edge) <= near:
            reached.append(at)
    if reached:
        return _row("limit box", "failed", f"At frame {sample['frame']:g} the {name} is at the {' and '.join(reached)} of its limit box, "
                                           "where it is cut off. A larger Size on the solver's Bounds tab gives it room, "
                                           "and takes more memory.")
    return _row("limit box", "passed", f"The {name} is inside its limit box at frame {sample['frame']:g}. Its highest "
                                       f"point is at {_n(read['high'][1])}, and the box ends at {_n(box[1][1])}.")


def _floor(sample, read, name: str = "smoke") -> Dict[str, str]:
    floor = sample.get("floor")
    if floor is None:
        return _row("floor", "not checked", f"This {name} has no floor.")
    low = read["low"][1]                                # the middle of the lowest voxel
    if low < floor - read["voxel"]:
        return _row("floor", "failed", f"The {name} is below the floor, by up to {_n(floor - low)}.")
    return _row("floor", "passed", f"No {name} is below the floor by more than a voxel. The lowest is at {_n(low)}.")


def _order(read) -> Dict[str, str]:
    if read.get("why") or not read:
        return _row("frames in order", "not checked", read.get("why", "The earlier frames weren't looked at."))
    gone, late, total = read["missing"], read["late"], read["total"]
    if gone:
        return _row("frames in order", "failed", f"{len(gone)} of {total} files up to this frame are missing, "
                                                 f"the first at frame {gone[0]}.")
    if late:
        return _row("frames in order", "unsure", f"The file of frame {late[0]} is older than the one before it. The files may "
                                                 "come from two simulations, or were copied.")
    return _row("frames in order", "passed", f"All {total} files up to this frame are there, each written after the one before it.")


def _detail(sample, name: str = "smoke") -> Dict[str, str]:
    voxel, size = (sample.get("smoke") or {}).get("voxel") or sample.get("voxel"), sample.get("size")
    if not voxel or not size:
        return _row("detail", "not checked", "The voxel size or the size of the source isn't known.")
    across = size / voxel
    says = f"The source is about {across:.0f} voxels long."
    if across < ACROSS - 0.01:
        return _row("detail", "failed", f"{says} Below {ACROSS} its shape can't show. Say \u201cmake the {name} finer\u201d.")
    return _row("detail", "passed", says)


# ------------------------------------------------------------------ the reading, in Houdini

def sample(home, hou, kind: Kind = SMOKE) -> Dict[str, Any]:
    """Read it at this frame. ``{"needs_cook": True}`` when that would mean cooking."""
    facts = notes(home.userData(kind.mark))
    if not home.isDisplayFlagSet():
        return {"needs_cook": True, "hidden": True}
    solver, cache, source = (home.node(facts[role]) if facts.get(role) else None for role in ("solver", "cache", "rasterize"))
    last, loaded = cache or solver, _on(cache, "loadfromdisk")
    if last is None:
        return {"missing": f"I can't find the solver of this {kind.name}. It may have been renamed or deleted."}
    frame, start = hou.frame(), int(facts.get("start", 1))
    if loaded and not os.path.isfile(_file(cache, frame)):
        return {"missing": f"The File Cache plays files from disk, and there is none for frame {frame:g}."}
    waits = unready(last, solver, loaded, hou)
    if waits:
        return waits
    out: Dict[str, Any] = {"frame": frame, "start": start, "until": facts.get("until", frame), "size": facts.get("size")}
    if solver is not None:                              # as it is now: the artist may have changed it since
        out.update(voxel=_value(solver, "divsize"), rise=_value(solver, "buoyancylift") if _on(solver, "enable_buoyancy") else 0.0,
                   floor=_value(solver, "closeyat") if solver.parm("closeystatus").evalAsString() == "below" else None)
        if _on(solver, "clampsize"):
            middle, size = ([p.eval() for p in solver.parmTuple(name)] for name in ("t", "maxsize"))
            out["box"] = [[m + sign * s / 2 for m, s in zip(middle, size)] for sign in (-1, 1)]
        if kind.body == "flame":
            out["soot"] = _value(solver, "soot_amount") if _on(solver, "soot_doemit") else 0.0
    for key, read in (("source", lambda: _read_source(source, kind.gives)), ("smoke", lambda: _read_smoke(last.geometry(), kind.body == "flame")),
                      ("early", lambda: _read_early(cache, loaded, start, frame, hou, kind.body)),
                      ("files", lambda: _read_files(cache, loaded, start, frame))):
        try:
            out[key] = read()
        except Exception as error:  # noqa: BLE001 -- one reading that fails must not hide the others
            logger.warning("%s %s not read", kind.name, key, exc_info=True)
            out[key] = {"why": f"This could not be read ({type(error).__name__})."}
    return out


def _value(node, name: str) -> float:
    return float(node.parm(name).eval())


def _file(cache, frame: float) -> str:
    return cache.parm("sopoutput").evalAsStringAtFrame(frame)


def _volumes(geo) -> Dict[str, Any]:
    if geo is None or geo.findPrimAttrib("name") is None:
        return {}
    return dict(zip(geo.primStringAttribValues("name"), geo.prims()))


def _read_source(node, gives: tuple) -> Dict[str, Any]:
    if node is None:
        return {"why": "I can't find the node that makes the source volumes. It may have been renamed or deleted."}
    if node.needsToCook():
        return {"why": "The source isn't cooked at this frame."}
    found = _volumes(node.geometry())
    return {name: float(found[name].volumeMax()) for name in gives if name in found}


def _voxels(prim) -> Any:
    """The volume's values as ``[z, y, x]``, or the reason in words."""
    if not hasattr(prim, "allVoxelsAsString"):
        return ("The smoke is stored as VDBs, and only Houdini volumes are read here. "
                "Turn off Convert to VDB on the solver to have it checked.")
    x, y, z = prim.resolution()
    if x * y * z > MOST_VOXELS:
        return f"The smoke fills a box of {x * y * z:,} voxels, which is more than I read at once."
    values = np.frombuffer(prim.allVoxelsAsString(), dtype=np.float32)
    return values.reshape(z, y, x) if values.size == x * y * z else "The smoke isn't stored in a form that I can read."


def _placed(prim, values) -> bool:
    """Whether the assumed order holds, by up to 16 single voxels, most of them in the smoke."""
    flat = values.ravel()
    inside = np.flatnonzero(np.isfinite(flat) & (flat > THIN))
    pick = np.random.default_rng(0)
    some = [*pick.choice(inside, min(12, inside.size), replace=False), *pick.integers(0, flat.size, 4)]
    for z, y, x in zip(*np.unravel_index(some, values.shape)):
        own = float(values[z, y, x])
        if np.isfinite(own) and abs(prim.voxel((int(x), int(y), int(z))) - own) > 1e-3 * max(1.0, abs(own)):
            return False
    return True


def _where(prim, values, there) -> Any:
    """The lowest and the highest corner of what is there, or "" when the voxels can't be placed."""
    if not _placed(prim, values):
        return ""
    at = [np.flatnonzero(there.any(axis=axes)) for axes in ((0, 1), (0, 2), (1, 2))]                # x, y, z
    return [[float(c) for c in prim.indexToPos(tuple(int(a[end]) for a in at))] for end in (0, -1)]


def _read_smoke(geo, burns: bool) -> Dict[str, Any]:
    """The smoke's density and, for a fire, its flame: how much, where, and how fast the first of them moves up."""
    found = _volumes(geo)
    out: Dict[str, Any] = {"count": 0}
    corners, moving = [], None                          # what the velocity is averaged over
    for field in ("flame", "density") if burns else ("density",):
        prim = found.get(field)
        if prim is None:
            if field == "flame":
                out["no_flame"] = "The flames aren't among the volumes at this frame."
            continue
        values = _voxels(prim)
        if isinstance(values, str):
            return {"why": values}
        there = values > THIN                           # False for a broken number
        count = int(there.sum())
        out["broken"] = out.get("broken", 0) + int((~np.isfinite(values)).sum())
        out["voxel"] = float(prim.voxelSize()[0])
        out["flames" if field == "flame" else "count"] = count
        if not count:
            continue
        if field == "density":
            out["most"] = float(values[there].max())
        moving = moving or ("flame" if field == "flame" else "smoke", values, there)
        corner = _where(prim, values, there)
        if not corner:
            out["unplaced"] = "The voxels come in an order I don't know, so where the smoke is can't be told."
        corners.append(corner)
    if corners and "unplaced" not in out:
        out["low"], out["high"] = [min(c) for c in zip(*(c[0] for c in corners))], [max(c) for c in zip(*(c[1] for c in corners))]
    if "voxel" not in out:
        return out
    speed = [_voxels(found[name]) if name in found else None for name in ("vel.x", "vel.y", "vel.z")]
    if any(s is None or isinstance(s, str) for s in speed):
        out["no_speed"] = next((s for s in speed if isinstance(s, str)), "The velocity isn't among the volumes at this frame.")
        return out
    out["broken_speed"] = int(sum((~np.isfinite(s)).sum() for s in speed))
    if moving:
        out["moving"], values, there = moving
        if speed[1].shape != values.shape:
            out["no_up"] = "The velocity has another resolution than the density, so the two can't be compared."
        elif not out["broken_speed"]:
            out["up"] = float(np.average(speed[1][there], weights=values[there]))
    return out


def _read_early(cache, loaded: bool, start: int, frame: float, hou, body: str) -> Dict[str, Any]:
    """How much there is on the second and the tenth frame, from files."""
    if not loaded:
        return {"why": "This compares the second and the tenth frame. Without files from a finished cache, that would mean cooking."}
    amounts = []
    for early in (start + 1, start + TENTH):
        path = _file(cache, early)
        if not os.path.isfile(path):
            return {"why": f"There is no file for frame {early}."}
        geo = hou.Geometry()
        geo.loadFromFile(path)
        prim = _volumes(geo).get(body)
        values = _voxels(prim) if prim is not None else np.zeros(1)
        if isinstance(values, str):
            return {"why": values}
        amounts.append((early, float(np.nansum(values)) * float(prim.voxelSize()[0]) ** 3 if prim is not None else 0.0))
    return {"amounts": amounts}


def _read_files(cache, loaded: bool, start: int, frame: float) -> Dict[str, Any]:
    if not loaded:
        return {"why": "Smoke depends on the frame before, and Houdini doesn't say which frames it went through. "
                       "Files from a finished cache do."}
    frames = range(start, int(frame) + 1)
    paths = {f: _file(cache, f) for f in frames}
    written = {f: os.path.getmtime(p) for f, p in paths.items() if os.path.isfile(p)}
    return {"total": len(frames), "missing": [f for f in frames if f not in written],
            "late": [f for f in frames if f - 1 in written and f in written and written[f] < written[f - 1] - CLOCK]}


# ------------------------------------------------------------------ the words

def check(home, hou, kind: Kind = SMOKE) -> Dict[str, Any]:
    """The answer to "check the smoke" or "the fire": what was measured at this frame, in words and as rows."""
    read = sample(home, hou, kind)
    says: Optional[str] = read.get("missing")
    if read.get("hidden"):
        says = (f"{home.path()} is hidden, so its {kind.name} isn't being simulated. Go to the first frame, show it, play to the frame you "
                "want checked, and ask again.")
    elif read.get("manual"):
        says = ("Houdini is set to Manual update, so I can't tell whether this frame is simulated. Go to the first frame, set it to "
                "Auto Update, play to the frame you want checked, and ask again.")
    elif read.get("needs_cook"):
        says = (f"The {kind.name} isn't simulated at frame {hou.frame():g} yet. Play from the first frame to the one you want checked, "
                "let it finish, and ask again. I don't start the simulation myself.")
    return {"says": says, "rows": []} if says else summary(judge(read, kind), hou)
