"""The second Houdini that does the measuring.

It opens a copy of the scene, moves the sliders there, cooks, and writes one file per
setting into the job folder. The artist's session and file are never touched. A stopped
or crashed job starts again from the files it already has.

Read from the job folder: ``job.json``. Written there: ``progress.json``, ``samples/``,
``result.json`` and, for a model, ``model.npz`` with the files the preview reads.
A file named ``stop`` asks it to finish up.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from typing import List, Sequence

import numpy as np

from . import fit, sampling, store, xray
from .store import Sample

MAX_SECONDS = 1800.0            # longer than this needs the artist's yes first
TOPOLOGY_PRIMS = 20_000         # primitives whose wiring is compared, spread across the mesh
REPEAT_TOLERANCE = 1e-6         # of the model's size: two cooks of one setting must agree
MIN_SPEEDUP = 2.0


class Refuse(Exception):
    """The measurement cannot be trusted or the branch doesn't suit. The text is for the artist."""


class Stopped(Exception):
    pass


class NeedsYes(Exception):
    pass


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_points(geo) -> np.ndarray:
    raw = geo.pointFloatAttribValuesAsString("P")
    return np.frombuffer(bytes(raw), np.float32).reshape(-1, 3).copy()


def topology(geo) -> str:
    """Counts, plus which points make up an even spread of the primitives."""
    counts = [int(geo.intrinsicValue(n))
              for n in ("pointcount", "vertexcount", "primitivecount")]
    wiring = []
    for i in range(0, counts[2], max(1, counts[2] // TOPOLOGY_PRIMS)):
        wiring.append([v.point().number() for v in geo.prim(i).vertices()])
    return _hash(json.dumps([counts, wiring]).encode("ascii"))


def other_data(geo) -> dict:
    """A hash of every attribute but P, so a slider that repaints or re-UVs is noticed."""
    out = {}
    for owner, listing in (("point", "pointAttribs"), ("vertex", "vertexAttribs"),
                           ("prim", "primAttribs")):
        for attrib in getattr(geo, listing)():
            name = attrib.name()
            if owner == "point" and name == "P":
                continue
            kind = attrib.dataType().name().lower()
            array = getattr(attrib, "isArrayType", None)
            if kind not in ("float", "int", "string") or (array is not None and array()):
                out[name] = "unread"
                continue
            if kind == "string":
                data = json.dumps(list(getattr(geo, f"{owner}StringAttribValues")(name))).encode()
            else:
                data = bytes(getattr(geo, f"{owner}{kind.title()}AttribValuesAsString")(name))
            out[name] = _hash(data)
    return out


def writes_files(node) -> str:
    """The first File SOP feeding ``node`` that would write when cooked, or "". Cooking it at
    test slider values would put those shapes into the artist's file."""
    todo, seen = [node], set()
    while todo:
        here = todo.pop()
        if here is None or here.path() in seen:
            continue
        seen.add(here.path())
        inputs = list(here.inputs())
        todo += inputs + list(here.children())
        if here.type().name() == "file":
            mode = here.parm("filemode").evalAsString()
            if mode == "write" or (mode == "auto" and any(inputs)):
                return here.path()
    return ""


def _unsupported(geo, hou) -> str:
    contains, types = getattr(geo, "containsPrimType", None), getattr(hou, "primType", None)
    if contains is None or types is None:
        return ""
    for name, words in (("Volume", "volumes"), ("VDB", "VDB volumes"),
                        ("PackedPrim", "packed geometry"), ("PackedGeometry", "packed geometry"),
                        ("PackedFragment", "packed pieces"), ("AlembicRef", "Alembic geometry")):
        kind = getattr(types, name, None)
        if kind is not None and contains(kind):
            return words
    return ""


def sample_path(folder: str, values: Sequence[float]) -> str:
    key = _hash(json.dumps([round(float(v), 10) for v in values]).encode())[:20]
    return os.path.join(folder, "samples", f"{key}.npz")


def sampling_for(job: dict):
    """``(plan, added)`` for a job: which settings to measure, and, for a second try, the
    extra ones around where the earlier preview was off (unit cube)."""
    lo = np.array([s["lo"] for s in job["sliders"]], float)
    hi = np.array([s["hi"] for s in job["sliders"]], float)
    off = job.get("added") or []
    added = sampling.around((np.array(off, float) - lo) / (hi - lo)) if off else None
    return sampling.make_plan(len(lo), round=int(job.get("round", 0)), added=added), added


class Cooker:
    """Sets sliders on the copy, cooks the chosen node, keeps one file per setting."""

    def __init__(self, hou, job: dict, folder: str, clock=time.perf_counter):
        self.hou, self.job, self.folder, self.clock = hou, job, folder, clock
        self.samples = os.path.join(folder, "samples")
        os.makedirs(self.samples, exist_ok=True)
        self.node = hou.node(job["node"])
        if self.node is None:
            raise Refuse(f"{job['node']} is not in the scene copy.")
        writer = writes_files(self.node)
        if writer:
            raise Refuse(f"{writer} writes a file when it cooks, so measuring would write over "
                         f"it. Set its File Mode to Read Files first.")
        self.parms = []
        self.held = []
        for s in job["sliders"]:
            parm = hou.parm(s["parm"])
            if parm is None:
                raise Refuse(f"The slider {s['parm']} is not in the scene copy.")
            if parm.isLocked():
                raise Refuse(f"The slider {s['parm']} is locked.")
            if parm.keyframes():            # only in the copy, so a tested value holds
                parm.deleteAllKeyframes()
                self.held.append(s["name"])
            self.parms.append(parm)
        self.seconds: List[float] = []
        self.done = 0
        self.total = 0

    def path(self, values: Sequence[float]) -> str:
        return sample_path(self.folder, values)

    def measure(self, values: Sequence[float]) -> Sample:
        """One cook of the chosen node at these slider values."""
        values = [float(v) for v in values]
        for parm, value in zip(self.parms, values):
            parm.set(value)
        start = self.clock()
        try:
            self.node.cook()
            geo = self.node.geometry()
            if geo is None:
                raise self.hou.OperationFailed("no geometry")
        except self.hou.OperationFailed as exc:
            said = "; ".join(self.node.errors()) or str(exc)
            return Sample(values, None, seconds=self.clock() - start, error=said[:300])
        took = self.clock() - start
        words = _unsupported(geo, self.hou)
        if words:
            raise Refuse(f"{self.node.path()} gives {words}. I can only follow moving points.")
        return Sample(values, read_points(geo), topology(geo), took, attributes=other_data(geo))

    def sample(self, values: Sequence[float]) -> Sample:
        """From the file when this setting was already measured, else cooked and written."""
        path = self.path(values)
        got = store.read_sample(path, values)
        if got is None:
            self.check_stop()
            got = self.measure(values)
            store.write_sample(path, got)
            self.seconds.append(got.seconds)
        return got

    def run(self, settings) -> List[str]:
        """Measure every setting. Returns the file paths, in order."""
        paths = []
        self.total += len(settings)
        for values in settings:
            self.sample(values)
            paths.append(self.path(values))
            self.done += 1
            self.progress()
            self.check_time()
        return paths

    def check_stop(self) -> None:
        if os.path.exists(os.path.join(self.folder, "stop")):
            raise Stopped()

    def per_cook(self) -> float:
        return float(np.median(self.seconds)) if self.seconds else 0.0

    def check_time(self) -> None:
        budget = float(self.job.get("max_seconds", MAX_SECONDS))
        needed = self.per_cook() * self.job.get("settings_expected", self.total)
        if needed > budget and len(self.seconds) >= 1:
            raise NeedsYes(f"Each cook takes about {self.per_cook():.1f} s, so the whole "
                           f"measurement needs about {needed / 60:.0f} minutes. That is over the "
                           f"{budget / 60:.0f} minutes allowed. Say yes to run it anyway.")

    def progress(self) -> None:
        store.write_json(os.path.join(self.folder, "progress.json"),
                         {"state": "running", "done": self.done, "total": self.total,
                          "seconds_per_cook": self.per_cook()})


def baseline(cooker: Cooker) -> Sample:
    """The scene as it stands, checked: it cooks, repeats itself, and is what the artist sees."""
    values = [s["value"] for s in cooker.job["sliders"]]
    first = cooker.measure(values)
    if first.points is None:
        raise Refuse(f"The scene as it stands does not cook: {first.error}")
    if len(first.points) == 0:
        raise Refuse(f"{cooker.node.path()} has no points.")
    nudge = [s["lo"] if s["value"] != s["lo"] else s["hi"] for s in cooker.job["sliders"]]
    cooker.measure(nudge)
    again = cooker.measure(values)
    size = float(np.linalg.norm(first.points.max(0) - first.points.min(0)))
    if (again.points is None or again.points.shape != first.points.shape
            or np.abs(again.points - first.points).max() > REPEAT_TOLERANCE * max(size, 1.0)):
        raise Refuse("The same slider values gave two different shapes, so something here "
                     "depends on more than the sliders (a random seed, a cache or a simulation).")
    expected = cooker.job.get("expect") or {}
    if expected.get("sha") and _hash(first.points.tobytes()) != expected["sha"]:
        raise Refuse("The copy of the scene does not give the same shape as your scene. "
                     "Something it reads differs in the second Houdini.")
    store.write_sample(cooker.path(values), again)
    cooker.seconds.append(again.seconds)
    return again


def moves_with_time(cooker: Cooker, base: Sample) -> bool:
    if cooker.node.isTimeDependent():
        return True
    frame = float(cooker.job["frame"])
    cooker.hou.setFrame(frame + 7)
    try:
        later = cooker.measure(base.values)
    finally:
        cooker.hou.setFrame(frame)
    return (later.points is None or later.points.shape != base.points.shape
            or bool((later.points != base.points).any()))


def run_xray(cooker: Cooker, base: Sample) -> dict:
    sliders = [xray.Slider(s["name"], s["value"], s["lo"], s["hi"]) for s in cooker.job["sliders"]]
    settings = xray.sweep_settings(sliders, int(cooker.job.get("steps", xray.STEPS)))
    cooker.job["settings_expected"] = len(settings)
    paths = cooker.run(settings)
    report = xray.analyse(sliders, settings, lambda i: store.read_sample(paths[i], settings[i]))
    if moves_with_time(cooker, base):
        report.notes.append(f"The shape also changes with the frame. This sweep was at frame "
                            f"{cooker.job['frame']:g}.")
    return {"state": "done", "report": report.as_dict()}


def _at(names, values) -> str:
    return ", ".join(f"{n}={v:.4g}" for n, v in zip(names, values))


class Rows:
    """Turns measured settings into the tables ``fit.learn`` asks for, kept on disk."""

    def __init__(self, cooker: Cooker, base: Sample, names):
        self.cooker, self.base, self.names = cooker, base, names

    def __call__(self, which: str, settings: np.ndarray) -> np.ndarray:
        n_points = len(self.base.points)
        path = os.path.join(self.cooker.folder, f"rows_{which}.f32")
        table = np.memmap(path, np.float32, "w+", shape=(len(settings), n_points * 3))
        self.cooker.total += len(settings)
        for i, values in enumerate(settings):
            got = self.cooker.sample(values)
            at = _at(self.names, values)
            if got.points is None:
                raise Refuse(f"At {at} the branch fails to cook ({got.error}).")
            if len(got.points) != n_points or got.topology != self.base.topology:
                raise Refuse(f"At {at} points appear, disappear or are rewired. A preview "
                             f"can only follow points that stay.")
            changed = sorted(a for a in set(got.attributes) | set(self.base.attributes)
                             if a != "N" and got.attributes.get(a) != self.base.attributes.get(a))
            if changed:
                raise Refuse(f"The sliders also change {', '.join(changed)}, which the "
                             f"preview would not follow.")
            table[i] = (got.points - self.base.points).ravel()
            self.cooker.done += 1
            self.cooker.progress()
            self.cooker.check_time()
        table.flush()
        return table


def run_learn(cooker: Cooker, base: Sample, build=None) -> dict:
    """``build(cooker, model, verdict)`` makes the preview in the worker's own scene and
    measures it; see ``network.prove``."""
    sliders = cooker.job["sliders"]
    names = [s["name"] for s in sliders]
    if moves_with_time(cooker, base):
        raise Refuse("The shape changes with the frame. A preview only knows the sliders.")
    plan, added = sampling_for(cooker.job)
    cooker.job["settings_expected"] = plan.total + (0 if added is None else len(added))
    verdict, model = fit.learn(names, [s["lo"] for s in sliders], [s["hi"] for s in sliders],
                               Rows(cooker, base, names), base.points,
                               float(cooker.job.get("limit_share", fit.DEFAULT_LIMIT)), plan,
                               added=added)
    result = {"state": "done" if model is not None else "refused", "verdict": verdict.as_dict(),
              "cook_seconds": cooker.per_cook(), "claim": verdict.claim()}
    if model is None:
        result["message"] = verdict.claim()
        return result
    model.save(os.path.join(cooker.folder, "model.npz"))
    there = []
    for values in cooker.job.get("added") or []:        # how far off it is now where it was off
        got = cooker.sample(values)
        miss = np.linalg.norm(got.points - base.points - model.predict(values), axis=1).max()
        there.append({"values": dict(zip(names, values)), "now": float(miss)})
    if there:
        result["there"] = there
    if build is not None:
        result.update(build(cooker, model, verdict))
    return result


def run_job(folder: str, hou, build=None, clock=time.perf_counter) -> dict:
    """The whole job, with the scene copy already open. Always writes ``result.json``."""
    job = store.read_json(os.path.join(folder, "job.json"))
    # What the artist reads if something nobody foresaw happens; the trace is in worker.log.
    result = {"state": "failed", "message": "The measurement stopped on an error. "
                                            "See worker.log in the job folder."}
    try:
        hou.setFrame(float(job["frame"]))
        cooker = Cooker(hou, job, folder, clock)
        base = baseline(cooker)
        if job["mode"] == "xray":
            result = run_xray(cooker, base)
        else:
            result = run_learn(cooker, base, build)
        if cooker.held:
            result.setdefault("notes", []).append(
                f"Animated sliders were held at the tested values: {', '.join(cooker.held)}.")
    except Refuse as exc:
        result = {"state": "refused", "message": str(exc)}
    except NeedsYes as exc:
        result = {"state": "needs_yes", "message": str(exc)}
    except OSError as exc:
        result = {"state": "failed", "message": f"Could not read or write a file: {exc}"}
    except Stopped:
        result = {"state": "stopped", "message": "Stopped. Measured settings are kept."}
    finally:
        store.write_json(os.path.join(folder, "result.json"), result)
    return result


def main(folder: str) -> None:
    """Entry point inside hython."""
    import hou  # noqa: PLC0415 -- only the second Houdini runs this

    from . import network  # noqa: PLC0415

    store.write_json(os.path.join(folder, "started.json"), {"pid": os.getpid()})
    job = store.read_json(os.path.join(folder, "job.json"))
    try:
        hou.hipFile.load(job["hip"], suppress_save_prompt=True, ignore_load_warnings=True)
    except hou.OperationFailed as exc:
        store.write_json(os.path.join(folder, "result.json"),
                         {"state": "failed", "message": f"The scene copy did not open: {exc}"})
        return
    finally:
        if os.path.abspath(job["hip"]) != os.path.abspath(job["original"]):
            try:
                os.remove(job["hip"])
            except OSError:
                pass
    run_job(folder, hou, build=network.prove)
