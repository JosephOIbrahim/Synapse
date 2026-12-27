"""Measure, in real Houdini 22.0.508, what the fire setup had to guess, and draw the previews an artist picks from.

    hython scripts/fire_probe.py --out fire_probe_1.json --only a,q,b,c,d,e,i,m
    hython scripts/fire_probe.py --out fire_probe_2.json --only f,g,h,j
    hython scripts/fire_probe.py --out fire_probe_3.json --only s,t
    hython scripts/fire_probe.py --out fire_probe_4.json --only u,x

It runs as scripts/pyro_probe.py does, whose readings, limits and rules it uses. Judge a run by its JSON:
it is complete when "ended" says "finished".

The first run showed a fire that stays low: 0.5 seconds after the start its heat was at 0.2 of 1, so little lifts it.
``u`` and ``x`` tried the same fire with its heat up at once and more Rise, and the setup took that over.

``s``, ``t`` and ``x`` draw the smoke's and the fire's previews: seen from the front without perspective, one light from the
left and above, no renderer. They leave ``<out>_pictures/*.npz`` beside the JSON, a few numbers a pixel and frame.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pyro_probe as Q  # noqa: E402 -- it also puts python/ on the path
from pyro_probe import P, R, trial  # noqa: E402

STEPS: list = []
FRAMES = 30                 # of a row's run; a flame of a second and a half is at its height by then


def step(letter, seconds, expected):
    def mark(function):
        STEPS.append((letter, seconds, expected, function))
        return function
    return mark


def steady(frames, what, last=8):
    """The mean over the last frames, while the source still burns."""
    some = [f.get(what) or 0.0 for f in frames[-last:]]
    return sum(some) / len(some)


def ladder(run, name, parm, values, what, last=FRAMES, **more):
    """value -> the steady mean of each of ``what``."""
    out = {}
    for value in values:
        frames = trial(run, f"{name} {value:g}", last=last, **{parm: value}, **more)
        out[value] = {k: round(steady(frames, k), 4) for k in what}
        run.seen["each"] = {f"{v:g}": row for v, row in out.items()}
    return out


def climbs(rows, what, by):
    """Whether each value has at least ``by`` times what the one before it has."""
    got = [row[what] for row in rows.values()]
    return got[0] > 0 and all(b >= by * a for a, b in zip(got, got[1:]))


@step("a", 60, "flame, heat and smoke appear from flame alone, and all come out as volumes")
def appears(run):
    seen, problems, differs = run.seen, [], []
    seen.update(problems=problems, differs=differs)
    made, home, nodes = run.make()
    facts = json.loads(home.userData(run.cloth.KEY))
    try:
        frames = seen["frames"] = Q.play(run, nodes, facts, 12)
        problems += P.troubles(nodes)
        for role in run.ROLES:
            seen[role] = Q.kinds(nodes[role])
        got = Q.grids(nodes["cache"])
        for want in ("density", "temperature", "flame", "vel.x", "vel.y", "vel.z"):
            if want not in got:
                problems.append(f"{want} does not come out as a volume")
        seen["highest values"] = {name: float(np.nanmax(g.a)) for name, g in got.items()}
        seen["lowest values"] = {name: float(np.nanmin(g.a)) for name, g in got.items()}
        if not frames[-1].get("flame"):
            problems.append("there is no flame on frame 12")
        for name, low, high in (("flame", 0.5, 1.05), ("temperature", 0.1, 1.05), ("density", 0.1, 1.05)):
            most = seen["highest values"].get(name, 0.0)
            if not low <= most <= high:
                differs.append(f"{name} goes up to {most:.3g}, not somewhere from {low} to {high}")
        if not (frames[-1].get("climb") or 0) > 0:
            problems.append("nothing moves up")
        if not (seen["look"] or {}).get("prims"):
            problems.append("the look node gives nothing")
    finally:
        home.destroy()
    return P.verdict(problems, differs), seen


@step("q", 30, "the solver's own fire and look set what ours sets (values only)")
def quick(run):
    hou, seen, differs = run.hou, run.seen, []
    seen["differs"] = differs
    _made, home, nodes = run.make()

    def values_of(node):
        return {p.name(): p.evalAsString() for parms in node.parmTuples() for p in parms}
    try:
        kind = nodes["solver"].type().name()
        for press in ("initfire", "initexplosion", "createpyrolook"):
            bare = home.createNode(kind, "bare_" + press)
            before, there = values_of(bare), {n.path() for n in home.children()}
            if press == "createpyrolook":
                bare.parm("quicksetup").set("initfire")
                bare.parm("quicksetup").pressButton()
            try:
                bare.parm("quicksetup").set(press)
                bare.parm("quicksetup").pressButton()
            except Exception as error:  # noqa: BLE001 -- noted, the others are still read
                run.note(f"Quick Setup's {press} raised {type(error).__name__}: {error}")
            theirs = seen[press] = {k: v for k, v in values_of(bare).items() if before.get(k) != v and k != "quicksetup"}
            for node in home.children():
                if node.path() not in there and node.type().name().split("::")[0] == "pyrobakevolume":
                    fresh = home.createNode(node.type().name(), "fresh")
                    plain = values_of(fresh)
                    fresh.destroy()
                    seen[press + ", its look"] = {k: v for k, v in values_of(node).items() if plain.get(k) != v}
            seen[press + ", new nodes"] = [n.type().name() for n in home.children() if n.path() not in there]
            if press == "initfire":
                for key, value in theirs.items():
                    mine = nodes["solver"].parm(key)
                    mine = mine.evalAsString() if mine is not None else None
                    if mine is not None and mine != value and P.as_number(mine) != P.as_number(value):
                        differs.append(f"{key} is {value} there and {mine} here")
        for name, text in P.tool_scripts(hou, "fire", "pyrosolver", "fire").items():
            seen["tool " + name] = {k: P.worked_out(text, v)[0] for k, v in P.settings_in(text).items()}
    finally:
        home.destroy()
    return P.verdict([], differs), seen


@step("b", 120, "the ring burns its 72 frames inside its box, and goes out after its fuel stops, flame first and smoke after")
def whole(run):
    seen, problems, differs = run.seen, [], []
    before = Q.memory()
    made, home, nodes = run.make()
    facts = json.loads(home.userData(run.cloth.KEY))
    seen.update(problems=problems, differs=differs, said=run.cloth.words(made).split("\n"))
    try:
        frames = seen["frames"] = Q.play(run, nodes, facts, run.cloth.FRAMES)
        problems += P.troubles(nodes)
        life = nodes["solver"].parm("flames_lifespan").eval()
    finally:
        home.destroy()
    seconds, until = [f["seconds"] for f in frames], made["source_until"]
    seen["seconds per frame"] = {"mean": round(sum(seconds) / len(seconds), 3), "worst": max(seconds), "all": round(sum(seconds), 1)}
    seen["memory in MB"] = {"before": before, "most": Q.memory()}
    hit = next((f["frame"] for f in frames if f.get("at the limit")), None)
    out = next((f["frame"] for f in frames[until:] if not f.get("flame height")), None)
    burns = [f["flame height"] for f in frames[23:until]]
    seen.update({"reaches the limit at frame": hit, "no flame from frame": out, "flame height while it burns": [min(burns), max(burns)]})
    if hit:
        differs.append(f"the fire reaches the limit box at frame {hit}")
    if any(f.get("broken") for f in frames):
        problems.append("broken numbers")
    if min(burns) <= 0:
        problems.append("the fire goes out while it has fuel")
    if out is None or out > until + 1.3 * life * run.hou.fps() + 2:
        problems.append(f"the flame isn't out {life:g} seconds after its fuel stopped")
    elif not frames[out - 1]["smoke"]:
        differs.append("no smoke is left when the flame goes out")
    return P.verdict(problems, differs), seen


@step("c", 20, "what each spot gives off lies between 0 and 1, and differs from spot to spot")
def source(run):
    _made, home, nodes = run.make()
    seen, problems = run.seen, []
    try:
        values = nodes["rasterize"].inputs()[0].geometry().pointFloatAttribValues("burn")
        seen["points' burn"] = [min(values), max(values), sum(values) / len(values), len(values)]
        geo = nodes["rasterize"].geometry()
        for n, name in enumerate(geo.primStringAttribValues("name")):
            prim = geo.prim(n)
            seen[name] = {"least": prim.volumeMin(), "most": prim.volumeMax(), "average": prim.volumeAverage()}
        problems += P.troubles(nodes)
    finally:
        home.destroy()
    if min(values) < 0 or max(values) > 1.001 or "burn" not in seen or seen["burn"]["most"] > 1.05:
        problems.append("the noise pushes the flame out of 0 to 1")
    elif max(values) - min(values) < 0.2:
        problems.append("the noise hardly changes the flame")
    return P.verdict(problems), dict(seen, problems=problems)


@step("d", 60, "Flames: a longer lifespan gives taller flames, by at least a quarter each time it doubles")
def flames(run):
    at = run.cloth.CONTROLS_AT_START["flames"]
    rows = ladder(run, "flames", "flames_lifespan", (0.5 * at, at, 2 * at), ("flame height", "flame", "top", "climb"))
    problems = [] if climbs(rows, "flame height", 1.25) else ["the height doesn't follow the lifespan"]
    return P.verdict(problems), dict(run.seen, problems=problems)


@step("e", 60, "Smoke: a larger amount gives thicker smoke and hardly changes the flame, and at 0 there is none")
def soot(run):
    rows = ladder(run, "smoke", "soot_amount", (0.0, 0.25, 1.0, 4.0), ("smoke", "densest", "flame height", "climb"))
    problems, some = [], {k: v for k, v in rows.items() if k}
    if rows[0.0]["smoke"] > 0.01 * rows[1.0]["smoke"]:
        problems.append("there is smoke at 0")
    if not climbs(some, "smoke", 1.5):
        problems.append("the smoke doesn't follow its amount")
    heights = [row["flame height"] for row in some.values()]
    differs = ["the flame's height changes with the smoke"] if max(heights) > 1.1 * min(heights) else []
    return P.verdict(problems, differs), dict(run.seen, problems=problems, differs=differs)


@step("i", 40, "heat comes from the flame alone and lifts it: without it nothing climbs")
def heat(run):
    runs = {name: trial(run, name, last=FRAMES, temperature_doadd=on) for name, on in (("with heat", 1), ("without", 0))}
    climb = run.seen["climb"] = {name: steady(frames, "climb") for name, frames in runs.items()}
    problems = [] if climb["with heat"] > 0 and climb["without"] < 0.1 * climb["with heat"] else ["the climb doesn't tell the two apart"]
    return P.verdict(problems), dict(run.seen, problems=problems)


@step("f", 60, "Rise: more of it climbs faster, and the flames grow with it")
def rise(run):
    at = run.cloth.CONTROLS_AT_START["rise"]
    rows = ladder(run, "rise", "buoyancylift", (0.5 * at, at, 2 * at), ("climb", "flame height"))
    problems = [] if climbs(rows, "climb", 1.1) else ["the climb doesn't follow Rise"]
    differs = [] if climbs(rows, "flame height", 1.05) else ["the flames don't grow with Rise"]
    return P.verdict(problems, differs), dict(run.seen, problems=problems, differs=differs)


SEEDS, TEARS = (0.0, 7.3, 19.1), (0.0, 0.25, 0.5, 1.0, 2.0)


@step("g", 150, "Tear: more shredding, a more torn flame: three noise seeds at each setting, and the lowest that stands clear of them")
def tear(run):
    table = {}
    for value in TEARS:
        frames = [trial(run, f"tear {value:g}, seed {seed:g}", last=FRAMES, offset=seed, enable_shredding=int(value > 0), shredding=value or 0.5, shredding_field="flame")
                  for seed in SEEDS]
        table[value] = {what: [round(steady(f, what), 4) for f in frames] for what in ("ragged", "swirl", "flame height")}
        run.seen["each setting, by seed"] = {f"{v:g}": row for v, row in table.items()}
    shows = {what: next((v for v in TEARS[1:] if min(table[v][what]) > max(table[0.0][what])), None) for what in ("ragged", "swirl")}
    run.seen["the lowest that shows"] = shows
    problems = [] if any(shows.values()) else ["no setting stands clear of the noise"]
    return P.verdict(problems), dict(run.seen, problems=problems)


@step("h", 90, "at three sizes the flame has the same height for its source, within a fifth, and stays in its box")
def sizes(run):
    seen, problems, differs, tall = run.seen, [], [], {}
    for name, scale, at in (("crate", 1.0, (6.0, 0.0, 6.0)), ("kettle", 0.25, (3.0, 0.9, -1.0)), ("doorway", 2.0, (-4.0, 0.0, 2.0))):
        obj, _node = P.mesh(run, name, "sphere", type="polymesh", rad=(0.5, 0.5, 0.5), t=(0.0, 0.5, 0.0))
        obj.parmTuple("t").set(at)
        obj.parm("scale").set(scale)
        frames = trial(run, name, source=f"/obj/{name}", last=48)
        tall[name] = steady(frames, "flame height", 16) / scale
        hit = next((f["frame"] for f in frames if f.get("at the limit")), None)
        seen[name + ", more"] = {"flame height, in its own sizes": tall[name], "hits the box at frame": hit,
                                 "seconds a frame": round(sum(f["seconds"] for f in frames) / len(frames), 3)}
        if tall[name] <= 0:
            problems.append(f"{name}: no flame above it")
        if hit:
            differs.append(f"{name}: reaches the limit box at frame {hit}")
    for name in ("kettle", "doorway"):
        even = tall[name] / tall["crate"] if tall["crate"] > 0 else 0.0
        seen[name + " against the crate"] = even
        if not 0.8 < even < 1.25:
            differs.append(f"{name}: for its size its flame is {even:.2g} times as tall as the crate's")
    return P.verdict(problems, differs), dict(seen, problems=problems, differs=differs)


@step("j", 60, "what half the voxel size costs, and whether it changes the flame's height (as measured)")
def cost(run):
    out = {}
    for name, coarse in (("large voxels", Q.COARSE), ("half that", Q.COARSE / 2)):
        frames = trial(run, name, last=24, coarse=coarse)
        out[name] = {"seconds": round(sum(f["seconds"] for f in frames), 2), "flame height": steady(frames, "flame height"),
                     "ragged": steady(frames, "ragged"), "voxels with smoke": frames[-1]["voxels"]}
    big, small = out.values()
    run.seen.update(out, times={k: round(small[k] / big[k], 2) if big[k] else None for k in big})
    return P.verdict([] if small["voxels with smoke"] else ["no smoke"]), run.seen


STEPS.append(("m", 100, "a File Cache through cache_control asks first, writes, and loads the same fire back", Q.cached))


# == the previews =================================================================================

FINE = 0.5                  # half the setup's voxel size, so 40 across the ring
THICK = 1.0                 # how much a density of 1 hides over one unit


def drawing(got, box):
    """One frame from the front, a row of pixels per layer of voxels: light on the smoke, light from all around, how much the
    smoke hides, and the flame that shows through it. The eye looks along z and the light comes from the left and above."""
    first = got["density"]
    low, high = (np.asarray(b) for b in box)
    wide, tall = (max(1, round(float(high[k] - low[k]) / first.step)) for k in (0, 1))
    out = np.zeros((4, tall, wide), dtype=np.float32)
    d = np.nan_to_num(first.a) * THICK * first.step
    flame = np.nan_to_num(got["flame"].onto(first)) * first.step if "flame" in got else np.zeros_like(d)
    left = np.exp(-np.cumsum(d, axis=0))
    above = np.exp(-np.cumsum(d[:, ::-1], axis=1)[:, ::-1])
    front = d[:, :, ::-1]                                   # the nearest layer first: the eye is on the +z side
    clear = np.exp(-(np.cumsum(front, axis=2) - front))     # how much of a layer is seen past the ones before it
    hides = (1 - np.exp(-front)) * clear
    layers = ((hides * (0.6 * left + 0.4 * above)[:, :, ::-1]).sum(2), hides.sum(2), (flame[:, :, ::-1] * clear).sum(2),
              (np.square(flame[:, :, ::-1] / first.step) * clear).sum(2) * first.step)
    x, y = (round(float(first.at[k] - low[k]) / first.step - 0.5) for k in (0, 1))
    for n, layer in enumerate(layers):
        a, b = layer.shape
        x0, x1, y0, y1 = max(0, x), min(wide, x + a), max(0, y), min(tall, y + b)
        if x1 > x0 and y1 > y0:
            out[n, y0:y1, x0:x1] = layer[x0 - x:x1 - x, y0 - y:y1 - y].T
    return out


def along(got):
    """How fast the smoke moves along each axis on average, and how far it reaches there: nothing may stand still along one."""
    density = got.get("density")
    if density is None or not all(f"vel.{c}" in got for c in "xyz"):
        return None
    d = np.nan_to_num(density.a)
    there = [np.flatnonzero((d > Q.SEEN).any(axis=tuple(k for k in range(3) if k != n))) for n in range(3)]
    return {c: {"speed": round(float((d * np.abs(np.nan_to_num(got[f"vel.{c}"].onto(density)))).sum() / max(d.sum(), 1e-9)), 4),
                "reaches": round(float(t[-1] - t[0] + 1) * density.step, 3) if t.size else 0.0} for c, t in zip("xyz", there)}


def draw(run, setup, clips):
    """Run each clip at the previews' voxel size and keep its drawings."""
    was, run.cloth = run.cloth, setup
    folder = run.out.with_name(run.out.stem + "_pictures")
    folder.mkdir(exist_ok=True)
    problems = []
    try:
        for name, values in clips.items():
            run.in_time()
            begun, frames = time.perf_counter(), []
            _made, home, nodes = run.make()
            try:
                facts = json.loads(home.userData(setup.KEY))
                for role, parm in (("points", "particlesep"), ("rasterize", "voxelsize"), ("solver", "divsize")):
                    R.set_parm(nodes[role], parm, facts["voxel"] * FINE)
                for parm, value in values.items():
                    R.set_parm(nodes["solver"], parm, value)
                for frame in range(1, setup.FRAMES + 1):
                    run.in_time()
                    run.hou.setFrame(frame)
                    got = Q.grids(nodes["cache"])
                    if frame == 24:
                        run.seen.setdefault("moves along", {})[name] = along(got)
                    if "density" in got:
                        frames.append(drawing(got, facts["box"]))
                    else:
                        frames.append(None)
                problems += [f"{name}: {t}" for t in P.troubles(nodes)]
            finally:
                home.destroy()
            some = next((f for f in frames if f is not None), None)
            if some is None:
                problems.append(f"{name}: there was nothing to draw")
                continue
            film = np.stack([np.zeros_like(some) if f is None else f for f in frames])
            np.savez_compressed(folder / f"{name}.npz", film=film.astype(np.float16), values=json.dumps(values), box=json.dumps(facts["box"]))
            run.seen[name] = {"values": values, "size": list(film.shape), "most": [float(m) for m in film.max(axis=(0, 2, 3))],
                              "seconds": round(time.perf_counter() - begun, 1)}
            run.write()
    finally:
        run.cloth = was
    return P.verdict(problems), dict(run.seen, problems=problems)


@step("s", 230, "drawings of the smoke for Rise, Churn and Fade, three values each")
def smoke_previews(run):
    from synapse.sims import pyro  # noqa: PLC0415 -- the other steps don't need it
    slow = {"dissipation": 0.02}
    clips = {f"smoke_rise_{v:g}": {"buoyancylift": v, "enable_turbulence": 0, **slow} for v in (0.1, 0.2, 0.4)}
    clips.update({f"smoke_churn_{v:g}": {"enable_turbulence": 1, "turbulence": v, **slow} for v in (0.25, 1.0)})
    clips.update({f"smoke_fade_{v:g}": {"dissipation": v, "enable_turbulence": 0} for v in (0.05, 0.1)})
    return draw(run, pyro, clips)


@step("t", 230, "drawings of the fire for Flames and Smoke")
def fire_previews(run):
    clips = {"fire_start": {}, "fire_flames_short": {"flames_lifespan": 0.3}, "fire_flames_long": {"flames_lifespan": 1.2},
             "fire_smoke_0.25": {"soot_amount": 0.25}, "fire_smoke_4": {"soot_amount": 4.0}}
    return draw(run, run.cloth, clips)


#: Strength is how fast the heat follows the flame. At 20 it is there within a few frames, at Houdini's 1 it takes seconds.
HOT = {"temperature_pullstrength": 20.0, "buoyancylift": 0.2, "enable_turbulence": 0}


@step("u", 220, "a fire that is hot at once: how tall it gets by heat, Rise and Flames, at three sizes, and whether shredding shows there")
def hot(run):
    seen, names, tall = run.seen, ("flame height", "climb", "ragged", "swirl"), {**HOT, "buoyancylift": 0.4}

    def row(name, last=48, scale=1.0, **values):
        frames = trial(run, name, last=last, **values)
        out = {k: round(steady(frames, k), 4) for k in names}
        out["flame height"] = round(out["flame height"] / scale, 4)
        out["reaches the limit at frame"] = next((f["frame"] for f in frames if f.get("at the limit")), None)
        seen.setdefault("steady", {})[name] = out
        return out
    for strength in (1.0, 5.0, 20.0):
        row(f"heat {strength:g}, rise 0.2", **{**HOT, "temperature_pullstrength": strength})
    for rise in (0.4, 0.8):
        row(f"heat 20, rise {rise:g}", **{**HOT, "buoyancylift": rise})
    for life in (0.3, 1.2):
        row(f"heat 20, rise 0.4, flames {life:g}", flames_lifespan=life, **tall)
    for name, scale, at in (("mug", 0.25, (3.0, 0.9, -1.0)), ("chest", 1.0, (6.0, 0.0, 6.0)), ("shed", 2.0, (-4.0, 0.0, 2.0))):
        obj, _node = P.mesh(run, name, "sphere", type="polymesh", rad=(0.5, 0.5, 0.5), t=(0.0, 0.5, 0.0))
        obj.parmTuple("t").set(at)
        obj.parm("scale").set(scale)
        row(f"{name}, {scale:g} across", scale=scale, source=f"/obj/{name}", **tall)
    for shred in (0.0, 2.0):
        for seed in SEEDS:
            row(f"heat 20, rise 0.4, shredding {shred:g}, seed {seed:g}", last=30, offset=seed, enable_shredding=int(shred > 0), shredding=shred or 0.5, **tall)
    problems = [f"{name}: no flame above the source" for name, out in seen["steady"].items() if not out["flame height"] > 0]
    return P.verdict(problems), dict(seen, problems=problems)


@step("x", 240, "drawings of a fire that is hot at once: more Rise, longer Flames, and three ways to break it up")
def hot_previews(run):
    tall = {**HOT, "buoyancylift": 0.4}
    swirl = {"enable_turbulence": 1, "turbulence": 0.5, "turbulence_swirlsize": 0.5}
    clips = {"hot_rise_0.2": HOT, "hot_rise_0.4": tall, "hot_rise_0.8": {**HOT, "buoyancylift": 0.8},
             "hot_long": {**tall, "flames_lifespan": 1.2}, "hot_churn": {**tall, **swirl},
             "hot_flicker": {**tall, "enable_disturbance": 1, "disturbance": 1.0},
             "hot_torn": {**tall, "enable_shredding": 1, "shredding": 2.0},
             "hot_wild": {**HOT, "buoyancylift": 0.8, "flames_lifespan": 1.0, **swirl, "enable_disturbance": 1, "disturbance": 1.0},
             "hot_little_smoke": {**tall, **swirl, "soot_amount": 0.25}}
    return draw(run, run.cloth, clips)


def main(argv=None) -> int:
    from synapse.sims import fire  # noqa: PLC0415
    return Q.main(argv, fire, STEPS, "fire_probe")


if __name__ == "__main__":
    sys.exit(main())
