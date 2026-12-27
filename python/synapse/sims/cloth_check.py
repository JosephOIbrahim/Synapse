"""Check a simulated cloth on the frame that is already cooked. Nothing here cooks.

``sample`` reads plain lists from Houdini, ``judge`` grades them without Houdini, and ``check``
puts the two together in words for the artist.

Stretch comes from the solver's own constraints (its second output): each prim whose ``type`` is
"distance" runs between two points, and its ``restlength`` is the length it wants to keep. When that
stream has as many points as the cloth, point n is taken to be the cloth's point n. When it has
another count, its own positions are used, and only if they lie on the cloth's. Otherwise stretch is
not checked: a wrong pairing would invent a torn cloth.
"""
from __future__ import annotations

import json
import logging
import math
import random
import statistics
import time
from typing import Any, Dict, List, Optional

from . import qc

logger = logging.getLogger(__name__)

USER_DATA = "synapse_cloth"
MOST_EDGES = 20000          # HOM hands out a prim's points one prim at a time, so more are sampled
MOST_POINTS = 2000          # cloth points tested against the collider
SECONDS = 1.0               # for the whole collider test
EARLY = 12                  # frames in which a cloth that doesn't move is a fault; later it may have settled
# Rays that run along no axis, so that they seldom meet an edge of a modeled object.
RAYS = ((0.5377, 0.7913, 0.2911), (-0.6131, 0.3517, 0.7074), (0.2239, -0.8651, 0.4488))


# ------------------------------------------------------------------ the grading, without Houdini

def _row(name: str, state: str, says: str) -> Dict[str, str]:
    return {"name": name, "state": state, "says": says}


def _n(value: float) -> str:
    return f"{value:.3g}"


def judge(sample: Dict[str, Any]) -> List[Dict[str, str]]:
    """Grade what :func:`sample` read. Each row is passed, failed, unsure or not checked."""
    flat = sample.get("P") or []
    points = qc.vectors_from_flat(flat)
    if not points:
        return [_row("positions", "failed", "There are no cloth points at this frame.")]
    broken = sum(1 for p in points if qc.non_finite_count(p))
    if broken:
        return [_row("positions", "failed", f"{broken} of {len(points)} points have no valid position, so the "
                                            "solve broke down. Nothing else was measured.")]
    rows = [_row("positions", "passed", f"All {len(points)} points have a valid position.")]
    rest = sample.get("rest_points")
    if rest is not None:
        same = rest == len(points)
        rows.append(_row("points", "passed" if same else "failed",
                         f"The cloth has {len(points)} points" +
                         (", as before the simulation." if same else f". It had {rest} before the simulation.")))
    if sample.get("pins"):
        rows.append(_pins(sample["pins"]))
    stretch = _stretch(sample.get("stretch") or {}, points)
    size, before = sample.get("size") or 0.0, sample.get("rest_size")
    if stretch["state"] == "not checked" and before and size > 10 * before:
        # Nothing else would notice a cloth that blew up.
        rows.append(_row("size", "unsure", f"The cloth spans {_n(size)}, and {_n(before)} before the simulation. "
                                           "It may have blown apart."))
    rows += [stretch, _ground(sample, points)]
    rows += _collider(sample, points)
    rows.append(_moving(sample))
    return rows


def _pins(read: Dict[str, Any]) -> Dict[str, str]:
    if read.get("why"):
        return _row("pins", "not checked", read["why"])
    held, points = read["held"], read["points"]
    says = f"{held:,} of {points:,} points are pinned"
    if not held:
        return _row("pins", "failed", "No point is pinned, so nothing holds the cloth up.")
    if held > read["most"]:
        return _row("pins", "failed", f"{says}, and about {read['wanted']:,} were chosen. The pins have spread, so too much "
                                      "of the cloth is held still.")
    return _row("pins", "passed", f"{says}, no more than were chosen.")


def _stretch(read: Dict[str, Any], points) -> Dict[str, str]:
    if read.get("why"):
        return _row("stretch", "not checked", read["why"])
    places = read.get("places") or points
    pulled = sorted(math.dist(places[a], places[b]) / rest - 1.0
                    for (a, b), rest in zip(read.get("pairs") or (), read.get("rest") or ()) if rest > 1e-9)
    if not pulled:
        return _row("stretch", "not checked", "There are no stretch constraints to measure.")
    most, worst = max(0.0, pulled[int(0.95 * (len(pulled) - 1))]), max(0.0, pulled[-1])
    squashed = -pulled[int(0.05 * (len(pulled) - 1))]
    state = "failed" if most > 0.10 or worst > 0.30 else "unsure" if most > 0.05 or squashed > 0.20 else "passed"
    total = read.get("total") or len(pulled)
    of = f"{len(pulled)} edges" if total <= len(pulled) else f"{len(pulled)} sampled edges of {total}"
    says = f"95 % of {of} are stretched by {most * 100:.1f} % or less, and the worst by {worst * 100:.1f} %."
    if squashed > 0.20:
        says += f" 5 % of them are squashed by {squashed * 100:.0f} % or more, so the cloth may be crumpled up."
    if state != "passed":
        says += " More constraint iterations on the solver usually bring this down."
    return _row("stretch", state, says)


def _ground(sample, points) -> Dict[str, str]:
    ground = sample.get("ground")
    if ground is None:
        return _row("ground", "not checked", "This cloth has no ground plane.")
    lowest = min(p[1] for p in points)
    depth, thickness = ground - lowest, sample.get("thickness") or 0.0
    if depth > thickness:
        below = sum(1 for p in points if ground - p[1] > thickness)
        return _row("ground", "failed", f"{below} of {len(points)} points are below the ground, the lowest by {_n(depth)}.")
    return _row("ground", "passed", f"No point is below the ground by more than the thickness. The lowest is at {_n(lowest)}.")


def _collider(sample, points) -> List[Dict[str, str]]:
    read = sample.get("collider")
    if read is None:
        return [_row("collider", "not checked", "This cloth has no collider object.")]
    rows = []
    if read.get("why"):
        rows.append(_row("collider", "not checked", read["why"]))
    else:
        depths, thickness = read["depths"], sample.get("thickness") or 0.0
        inside = [d for d in depths if d > thickness]
        share = len(inside) / len(depths)
        says = (f"{share * 100:.1f} % of the tested points are inside the collider by more than the thickness. "
                f"{len(depths)} of {len(points)} points were tested.")
        if inside:
            says += f" The deepest is {_n(max(inside))} inside."
        rows.append(_row("collider", "failed" if share > 0.01 else "passed", says))
    if read.get("box"):
        center, highest = sum(p[1] for p in points) / len(points), max(p[1] for p in points)
        bottom, top = read["box"][0][1], read["box"][1][1]
        began = sample.get("rest_high")
        if highest >= top:                      # a cloth over a thin table top hangs far below it
            rows.append(_row("fell past", "passed", "Part of the cloth is as high as the collider's top."))
        elif center < bottom:
            rows.append(_row("fell past", "unsure", f"The cloth's center is at {_n(center)}, below the collider's lowest "
                                                    f"point at {_n(bottom)}. It may have fallen past."))
        elif began is not None and began > top:     # also when the collider stands on the ground
            rows.append(_row("fell past", "unsure", f"The cloth started above the collider, and now its highest point is at "
                                                    f"{_n(highest)}, below the collider's top at {_n(top)}. It may have "
                                                    "slid off or fallen past."))
        else:
            rows.append(_row("fell past", "passed", "The cloth's center is not below the collider."))
    return rows


def _moving(sample) -> Dict[str, str]:
    into = int(sample.get("frame", 0)) - int(sample.get("start", 0))
    if into <= 0:
        return _row("moving", "not checked", "This is the first frame, so nothing has moved yet.")
    if into > EARLY:
        return _row("moving", "not checked", f"This is only measured in the first {EARLY} frames. A cloth may lie still later.")
    size = sample.get("size") or 1.0
    if sample.get("moved") is not None:
        moved = sample["moved"]
        if moved > 1e-5 * size:
            return _row("moving", "passed", f"The cloth has moved by up to {_n(moved)} since the first frame.")
    elif sample.get("speed") is not None:
        if sample["speed"] > 1e-4 * size:
            return _row("moving", "passed", f"The fastest point moves at {_n(sample['speed'])} units a second.")
    else:
        return _row("moving", "not checked", "The mesh from before the simulation isn't cooked, so there is nothing to compare with.")
    return _row("moving", "failed", f"The cloth hasn't moved in {into} frame{'s' if into > 1 else ''}. "
                                    "The simulation may not be running, or every point may be pinned.")


# ------------------------------------------------------------------ the reading, in Houdini

def sample(home, hou) -> Dict[str, Any]:
    """Read the cloth at this frame. ``{"needs_cook": True}`` when that would mean cooking."""
    facts = json.loads(home.userData(USER_DATA) or "{}")
    if not home.isDisplayFlagSet():
        return {"needs_cook": True, "hidden": True}

    def node(role):
        path = facts.get(role)
        return home.node(path) if path else None

    cache, solver = node("cache"), node("solver")
    loaded = _on(cache, "loadfromdisk")         # files on disk: the solver has nothing to do then
    last = cache or solver
    if last is None:
        return {"missing": "I can't find the solver of this cloth. It may have been renamed or deleted."}
    waits = unready(last, solver, loaded, hou)
    if waits:
        return waits
    geo = last.geometry()
    if geo is None:
        said = " ".join(last.errors())[:300]
        return {"missing": f"{last.name()} gives no geometry at this frame. {said}".strip()}
    flat = list(geo.pointFloatAttribValues("P"))
    points = qc.vectors_from_flat(flat)
    out: Dict[str, Any] = {"frame": hou.frame(), "start": facts.get("start", 1), "P": flat,
                           "ground": _ground_now(solver, facts), "thickness": _thickness_now(geo, facts)}
    if not points or qc.non_finite_count(flat):
        return out                              # judge() says so, and nothing else can be measured
    lo, hi = qc.bbox(points)
    size = out["size"] = math.dist(lo, hi) or 1.0

    before, start = node("constraints"), None
    if before is not None and not before.needsToCook():
        rest = before.geometry()
        if rest is not None:
            start = qc.vectors_from_flat(rest.pointFloatAttribValues("P"))
            out["rest_points"] = len(start)
            box = qc.bbox(start)
            if box is not None:
                out["rest_size"], out["rest_high"] = math.dist(*box), box[1][1]
            # A source that moves is read at this frame, so it doesn't say where the cloth began.
            if len(start) == len(points) and not before.isTimeDependent():
                out["moved"] = qc.max_displacement(start, points)
    if facts.get("pins"):
        out["pins"] = _read_pins(facts["pins"], before, home.node("cloth_source"))
    if out.get("moved") is None and geo.findPointAttrib("v") is not None:
        out["speed"] = qc.max_magnitude(qc.vectors_from_flat(geo.pointFloatAttribValues("v")))

    try:
        out["stretch"] = _read_stretch((last if loaded else solver or last).geometry(1), points, start, size)
    except Exception as error:  # noqa: BLE001 -- one reading that fails must not hide the others
        logger.warning("cloth stretch not read", exc_info=True)
        out["stretch"] = {"why": f"The constraints could not be read ({type(error).__name__})."}
    if facts.get("collider"):
        try:
            out["collider"] = _read_collider(node("collider"), points, size, hou)
        except Exception as error:  # noqa: BLE001
            logger.warning("cloth collider not read", exc_info=True)
            out["collider"] = {"why": f"The collider could not be measured ({type(error).__name__})."}
    return out


def unready(last, solver, loaded: bool, hou) -> Optional[Dict[str, Any]]:
    """Why this frame can't be read without cooking, or None when it is there."""
    if not last.needsToCook() and (loaded or solver is None or not solver.needsToCook()):
        return None
    for broken in (last, solver):               # a node that failed goes on saying that it needs to cook
        said = " ".join(getattr(broken, "errors", tuple)()) if broken is not None and not (loaded and broken is solver) else ""
        if said:
            return {"missing": f"{broken.name()} has an error, so there is nothing to check: {said[:300]}"}
    return {"needs_cook": True, "manual": _manual(hou)}


def _manual(hou) -> bool:
    """In Manual update mode every node says that it needs to cook, also right after a cook."""
    mode = getattr(hou, "updateModeSetting", None)
    return mode is not None and str(mode()).endswith("Manual")


def _ground_now(solver, facts) -> Optional[float]:
    """The height on the solver: the artist may have moved the ground since the cloth was built."""
    parts = solver.parmTuple("groundpos") if solver is not None else None
    if parts is None or solver.parm("useground") is None:
        return facts.get("ground")
    return float([p.eval() for p in parts][1]) if _on(solver, "useground") else None


def _thickness_now(geo, facts) -> float:
    if geo.findPointAttrib("pscale") is not None:
        most = max(geo.pointFloatAttribValues("pscale"), default=0.0)
        if most > 0.0 and math.isfinite(most):
            return most
    return facts.get("thickness") or 0.01


def _read_pins(built: Dict[str, Any], before, source) -> Dict[str, Any]:
    """How many points the constraints hold, against how many they should. Compared only while the
    artist's group and the constraints still are what the cloth was built with."""
    if before is None or before.needsToCook():
        return {"why": "The mesh from before the simulation isn't cooked, so the pins can't be counted."}
    group, parm = built["group"], before.parm("pingroup")
    if parm is not None and parm.eval() != group:
        return {"why": f"The constraints use another pin group than {group}, which the cloth was built with."}
    if built.get("chosen") is not None and source is not None and not source.needsToCook():
        now = _members(source.geometry(), group)
        if now != built["chosen"]:
            return {"why": f"The group {group} held {built['chosen']:,} points of the source when the cloth was built, and "
                           f"{now:,} now. Build the cloth again to have the pins checked."}
    geo = before.geometry()
    return {"held": _members(geo, group), "points": geo.intrinsicValue("pointcount"), "wanted": built["held"],
            "most": built["most"]}


def _members(geo, name: str) -> int:
    group = geo.findPointGroup(name) if geo is not None else None
    return len(group.points()) if group is not None else 0


def _on(node, name: str) -> bool:
    parm = node.parm(name) if node is not None else None
    return bool(parm.eval()) if parm is not None else False


def _read_stretch(lines, points, start, size) -> Dict[str, Any]:
    """The distance constraints as point pairs and rest lengths, or why they can't be used."""
    if lines is None or not lines.intrinsicValue("primitivecount"):
        return {"why": "There are no constraints at this frame. A cache saved without them can't be measured for stretch."}
    if lines.findPrimAttrib("type") is None or lines.findPrimAttrib("restlength") is None:
        return {"why": "The constraints don't carry a type and a rest length."}
    kinds, lengths = lines.primStringAttribValues("type"), lines.primFloatAttribValues("restlength")
    wanted = [i for i, kind in enumerate(kinds) if kind == "distance"]
    total = len(wanted)
    if total > MOST_EDGES:                      # evenly spread over the whole cloth
        wanted = [wanted[i * total // MOST_EDGES] for i in range(MOST_EDGES)]
    pairs, rest = [], []
    for index in wanted:
        ends = [p.number() for p in lines.prim(index).points()]
        if len(ends) == 2:
            pairs.append(ends)
            rest.append(lengths[index])
    own = qc.vectors_from_flat(lines.pointFloatAttribValues("P"))
    shared = min(len(own), len(points))
    on_cloth = all(math.dist(own[i], points[i]) <= 1e-3 * size for i in range(shared))
    unlike = {"why": "The constraints' points don't line up with the cloth's, so stretch can't be measured."}
    out = {"pairs": pairs, "rest": rest, "total": total}
    if len(own) != len(points):
        return dict(out, places=own) if on_cloth else unlike
    if not on_cloth and pairs:
        # Same count but older positions, or another order? In another order most edges come out wild. The mesh
        # from before the simulation tells best: a cloth that blew up has wild edges now, but had none then.
        known = start if start and len(start) == len(points) else points
        ratios = [math.dist(known[a], known[b]) / r for (a, b), r in zip(pairs, rest) if r > 1e-9]
        if ratios and not 0.5 < statistics.median(ratios) < 2.0:
            return unlike
    return out


def _read_collider(node, points, size, hou) -> Dict[str, Any]:
    """How deep sampled cloth points are inside a closed mesh, 0 for the ones outside."""
    if node is None:
        return {"why": "I can't find the collider's node. It may have been renamed or deleted."}
    if node.needsToCook():
        return {"why": "The collider isn't cooked at this frame."}
    geo = node.geometry()
    if geo is None or not geo.intrinsicValue("primitivecount"):
        return {"why": "The collider has no faces at this frame."}
    box = geo.boundingBox()
    lo, hi = list(box.minvec()), list(box.maxvec())
    out: Dict[str, Any] = {"box": [lo, hi]}
    end = time.perf_counter() + SECONDS
    why = _not_closed(geo, hou, end)
    if why:
        return dict(out, why=why)
    order = list(range(len(points)))
    random.Random(0).shuffle(order)             # so that a test cut short still covers the whole cloth
    reach = math.dist(lo, hi) or 1.0
    depths: List[float] = []
    for index in order[:MOST_POINTS]:
        if time.perf_counter() > end:
            break
        p = points[index]
        inside = all(a < c < b for a, c, b in zip(lo, p, hi)) and _inside(geo, p, reach, hou)
        depths.append(geo.nearestPrim(hou.Vector3(p))[3] if inside else 0.0)
    if len(depths) < min(100, len(points)):
        return dict(out, why=f"The collider is too heavy to test in {SECONDS:g} second.")
    return dict(out, depths=depths)


def _not_closed(geo, hou, end) -> Optional[str]:
    """Why points can't be said to be inside this mesh, or None when it is closed."""
    seen: Dict[tuple, int] = {}
    count = geo.intrinsicValue("primitivecount")
    for index in range(count):
        if time.perf_counter() > end:
            return f"The collider has {count} faces, too many to test in {SECONDS:g} second."
        prim = geo.prim(index)
        if prim.type() != hou.primType.Polygon:
            return "The collider isn't a polygon mesh, so inside and outside can't be told apart."
        ring = [p.number() for p in prim.points()]
        for a, b in zip(ring, ring[1:] + ring[:1]):
            key = (a, b) if a < b else (b, a)
            seen[key] = seen.get(key, 0) + 1
    if any(times != 2 for times in seen.values()):
        return "The collider is open, so inside and outside can't be told apart."
    return None


def _inside(geo, point, reach, hou) -> bool:
    """A ray from inside a closed mesh crosses it an odd number of times. Two rays must agree; a third settles it."""
    first, second = (_crossings(geo, point, ray, reach, hou) % 2 == 1 for ray in RAYS[:2])
    return first if first == second else _crossings(geo, point, RAYS[2], reach, hou) % 2 == 1


def _crossings(geo, point, ray, reach, hou) -> int:
    origin, direction = hou.Vector3(point), hou.Vector3(ray)
    where, normal, uvw = hou.Vector3(), hou.Vector3(), hou.Vector3()
    step = 1e-5 * reach                         # Houdini's own 0.01 is too coarse for a small prop
    hits, past = 0, 0.0
    while hits < 100:
        if geo.intersect(origin, direction, where, normal, uvw, min_hit=past + step, tolerance=step) < 0:
            break
        hits, past = hits + 1, math.dist(tuple(where), tuple(point))
    return hits


# ------------------------------------------------------------------ the words

def check(home, hou) -> Dict[str, Any]:
    """The answer to "check the cloth": what was measured at this frame, in words and as rows."""
    read = sample(home, hou)
    if read.get("hidden"):
        return {"says": f"{home.path()} is hidden, so its cloth isn't being simulated. Show it, go to the frame you "
                        "want checked, and ask again.", "rows": []}
    if read.get("manual"):
        return {"says": "Houdini is set to Manual update, so I can't tell whether this frame is simulated. Set it to Auto "
                        "Update, go to the frame you want checked, and ask again.", "rows": []}
    if read.get("needs_cook"):
        return {"says": f"The cloth isn't simulated at frame {hou.frame():g} yet. Go to the frame you want checked, let "
                        "it finish, and ask again. I don't start the simulation myself.", "rows": []}
    if read.get("missing"):
        return {"says": read["missing"], "rows": []}
    return summary(judge(read), hou)


def summary(rows: List[Dict[str, str]], hou) -> Dict[str, Any]:
    """The rows with the frame and the counts above them."""
    count = {s: sum(r["state"] == s for r in rows) for s in ("passed", "failed", "unsure", "not checked")}
    first = f"{count['passed']} check{'' if count['passed'] == 1 else 's'} passed, {count['failed'] or 'none'} failed"
    first += "".join(f", {count[s]} {s}" for s in ("unsure", "not checked") if count[s])
    lines = [f"Frame {hou.frame():g}: {first}."]
    lines += [f"{r['name'].capitalize()}, {r['state']}: {r['says']}" for r in rows]
    return {"says": "\n".join(lines), "rows": rows}
