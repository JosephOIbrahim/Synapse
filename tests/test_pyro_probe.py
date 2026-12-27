"""scripts/pyro_probe.py against a stand-in: names from the 22.0.508 catalogue and a made-up smoke.

The smoke here is a column worked out from the solver's parameters, so that a sound setup passes and a
planted fault is reported. It finds typing mistakes. It proves nothing about Houdini or about Pyro.
"""
import importlib.util
import json
import math
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from synapse.sims import cache_control
from test_sims_h22 import FakeParm
from test_vellum_cloth_build import Box, Hou, Matrix, Node, box, sheet

_spec = importlib.util.spec_from_file_location("pyro_probe", Path(__file__).resolve().parents[1] / "scripts/pyro_probe.py")
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)


class Volume:
    order = "F"

    def __init__(self, name, a, at, step):
        self.name, self.a, self.at, self.step = name, np.asarray(a, dtype=np.float32), at, step

    def type(self):
        return SimpleNamespace(name=lambda: "Volume")

    def resolution(self):
        return self.a.shape

    def voxelSize(self):
        return (self.step,) * 3

    def voxel(self, spot):
        return float(self.a[spot])

    def indexToPos(self, spot):
        return tuple(a + self.step * i for a, i in zip(self.at, spot))

    def allVoxelsAsString(self):
        return self.a.tobytes(order=self.order)


class Vdb:
    """A VDB has no whole-array read of the kind a Volume has."""

    def __init__(self, volume):
        self.volume, self.resolution, self.voxelSize = volume, volume.resolution, volume.voxelSize
        self.volumeMin, self.volumeMax, self.volumeAverage = (lambda f=f: float(f(volume.a)) for f in (np.min, np.max, np.mean))

    def type(self):
        return SimpleNamespace(name=lambda: "VDB")

    def activeVoxelCount(self):
        return int((self.volume.a > 0).sum())


class Middle(Box):
    def center(self):
        return [(a + b) / 2 for a, b in zip(self.low, self.high)]


class Prims:
    def __init__(self, volumes, corners=((0, 0, 0),)):
        self.volumes, self.corners = volumes, corners

    def intrinsicValue(self, name):
        return len(self.volumes)

    def findPrimAttrib(self, name):
        return object()

    def pointAttribs(self):
        return []
    primAttribs = vertexAttribs = globalAttribs = pointGroups = pointAttribs

    def primStringAttribValues(self, name):
        return tuple(getattr(v, "name", None) or v.volume.name for v in self.volumes)

    def prim(self, n):
        return self.volumes[n]

    def prims(self):
        return tuple(self.volumes)

    def boundingBox(self):
        return Middle(self.corners)


class Points(Prims):
    def __init__(self, corners):
        super().__init__([], corners)

    def pointFloatAttribValues(self, name):
        return (0.6, 0.8, 1.0) if name in ("temperature", "burn") else (1.0, 1.0, 1.0)


def geometry(node, output=0):
    """What a node of the stand-in gives on this frame."""
    kind = node.type().name()
    if kind == "sphere":
        return box(1.0, (0., .5, 0.))
    if kind == "grid":
        return sheet(4, standing=True, y=0.0)
    burns = node.parent().userData("synapse_fire")
    about = json.loads(burns or node.parent().userData("synapse_smoke"))
    low, high = about["box"]
    size = about["size"]
    above = min(24 * size, max(6 * size, 8 * math.sqrt(size)))              # as pyro._limit has it
    beside = max(1.5 * size, 0.2 * above)
    a = [low[0] + beside, low[1] + (0.5 * size if low[1] else 0.0), low[2] + beside]
    b = [high[0] - beside, high[1] - above, high[2] - beside]
    if kind in ("pyrosource", "attribnoise::2.0"):
        return Points((a, b))
    solver = node.hou.node(node.parent().path() + "/" + about["solver"])
    get = lambda name: solver.parm(name).eval()
    if kind == "volumerasterizeattributes":
        volumes = [Vdb(Volume(n, np.full((3, 3, 3), v), a, 1.0)) for n, v in (("density", node.hou.source), ("burn" if burns else "temperature", 0.9))]
        return Prims(volumes, (a, b))
    fps, until = node.hou.fps(), 1e9
    for name in ("source_activate1", "source_vscale1"):
        says = getattr(solver.parm(name), "says", "")
        if says and node.hou.obeys in name:
            until = int(says.split("<")[1]) - 1
    left, top, speed = 0.0, b[1], 0.0
    for frame in range(1, int(node.hou.frame()) + 1):
        left *= (1 - get("dissipation") * node.hou.fades) ** (24 / fps) if get("enable_dissipation") else 1.0
        if frame <= until:
            left = get("soot_amount") if burns else node.hou.source
        heat = get("temperature_doadd") if burns else get("source_vscale2")
        speed = 5 * get("enable_buoyancy") * math.sqrt(get("buoyancylift") * size) * heat * node.hou.climbs
        speed *= math.exp(-get("tempcooling") * max(0, frame - until) / 8)
        top += speed / fps if frame > 1 else 0.0
    step = get("divsize")
    turn = get("enable_turbulence") * get("turbulence")
    noise = node.hou.node(node.parent().path() + ("/uneven_flame" if burns else "/uneven_heat")).parm("offset").eval()
    wide = size * (0.3 + 0.1 * turn + 1e-4 * noise)
    # Voxels only near the smoke, as the sparse solver keeps them, and never past the box.
    middle = [(p + q) / 2 for p, q in zip(a, b)]
    near = ((middle[0] - 2 * wide, middle[0] + 2 * wide), (low[1], top + 4 * step), (middle[2] - 2 * wide, middle[2] + 2 * wide))
    first = [max(0, math.floor((n[0] - l) / step)) for n, l in zip(near, low)]
    cells = [max(3, min(round((h - l) / step), math.ceil((n[1] - l) / step)) - f) for l, h, n, f in zip(low, high, near, first)]
    at = [l + step * (f + 0.5) for l, f in zip(low, first)]
    x, y, z = (at[k] + step * np.arange(cells[k]) for k in range(3))
    dx, dz = x[:, None, None] - (a[0] + b[0]) / 2, z[None, None, :] - (a[2] + b[2]) / 2
    density = left * np.exp(-(dx ** 2 + dz ** 2) / wide ** 2) * ((y >= a[1]) & (y <= top + 1e-6))[None, :, None]
    ones = np.ones(cells)
    fields = {"density": density, "temperature": density * (0.95 if burns else 0.5), "vel.x": -(turn + 1e-4 * noise) * dz * ones,
              "vel.y": speed * ones, "vel.z": (turn + 1e-4 * noise) * dx * ones}
    if burns:                                   # a flame as tall as it climbs in its life, torn into columns by shredding
        reach = 5 * math.sqrt(get("buoyancylift") * size) * get("flames_lifespan") * node.hou.climbs * (node.hou.now <= until)
        lit = (dx ** 2 + dz ** 2 < (0.4 * size) ** 2) & ((y >= a[1]) & (y <= b[1] + reach + 1e-6))[None, :, None]
        torn = get("enable_shredding") * get("shredding") * node.hou.tears
        fields["flame"] = np.where(lit & (np.sin(20 * x / size)[:, None, None] > torn - 1.2), 0.9, 0.0) if reach else 0 * density
    volumes = [Volume(n, f, at, step) for n, f in fields.items() if n not in node.hou.missing]
    return Prims([Vdb(v) for v in volumes] if get("conv_vdb") else volumes, (low, high))


@pytest.fixture
def houdini(monkeypatch, tmp_path):
    hou = Hou()
    hou.hip, hou.range, hou.rate = str(tmp_path / "scene"), [1, 240], 24.0
    hou.obeys, hou.fades, hou.climbs, hou.source, hou.missing, hou.never_clean = "source_activate", 1.0, 1.0, 1.0, (), False
    hou.tears = 1.0
    hou.hipFile = SimpleNamespace(isNewFile=lambda: True, save=lambda path=None: None)
    hou.playbar = SimpleNamespace(setFrameRange=lambda *r: hou.range.__setitem__(slice(None), r), setPlaybackRange=lambda *r: None)
    hou.text = SimpleNamespace(expandString=lambda v: str({"$FSTART": hou.range[0], "$FEND": hou.range[1]}[v]))
    hou.shelves = SimpleNamespace(tools=lambda: {"sop_billowysmoke": SimpleNamespace(script=lambda: "s.parm('dissipation').set(0.05)")})
    hou.exprLanguage = SimpleNamespace(Hscript="hscript")
    hou.fps, hou.setFps = lambda: hou.rate, lambda rate: setattr(hou, "rate", rate)
    hou.setFrame = lambda frame: setattr(hou, "now", float(frame))
    hou.applicationVersionString, hou.isUIAvailable = lambda: "22.0.508", lambda: False
    hou.putenv, hou.hscriptExpression = lambda name, text: None, lambda text: "2"
    hou.sopNodeTypeCategory = lambda: hou.cats["Sop"]
    hou.nodeType = lambda cat, name: SimpleNamespace(definition=lambda: None)
    find = hou.registry.get
    hou.node = lambda path: hou.obj if path == "/obj" else find(path)
    monkeypatch.setitem(sys.modules, "hou", hou)
    monkeypatch.setenv("HOUDINI_USER_PREF_DIR", str(tmp_path / "prefs"))
    for name, does in {
            "geometry": geometry, "geometryAtFrame": lambda self, frame: geometry(self), "errors": lambda self: (),
            "cookCount": lambda self: 0, "needsToCook": lambda self: hou.never_clean,
            "displayNode": lambda self: self.children()[-1] if self.children() else None,
            "worldTransformAtTime": lambda self, time: Matrix(self.parm("scale").eval(), [p.eval() for p in self.parmTuple("t")]),
            "node": lambda self, path: hou.node(path if path.startswith("/") else f"{self.path()}/{path}"),
            "evalParm": lambda self, name: self.parm(name).evalAsString() if name == "cachedir" else self.parm(name).eval(),
            "parmTuples": lambda self: list(self.tuples.values())}.items():
        monkeypatch.setattr(Node, name, does, raising=False)
    monkeypatch.setattr(FakeParm, "setExpression", lambda self, text, language: setattr(self, "says", text), raising=False)
    monkeypatch.setattr(FakeParm, "deleteAllKeyframes", lambda self: (setattr(self, "keyed", False), setattr(self, "says", "")))
    monkeypatch.setattr(FakeParm, "pressButton", lambda self: self.node.parm("tempcooling").set(0.7), raising=False)

    def start(path, confirmed=False):
        if not confirmed:
            return {"state": "needs_yes"}
        folder = hou.node(path).parm("cachedir").evalAsString()
        os.makedirs(folder)
        for frame in range(probe.P.CACHE_FRAMES):
            Path(folder, f"c.{frame}.bgeo.sc").write_text("x")
        return {"state": "complete"}
    monkeypatch.setattr(cache_control, "estimate", lambda path: {"says": "size not known"})
    monkeypatch.setattr(cache_control, "start", start)
    return hou


def run_probe(tmp_path, *more):
    out = tmp_path / "probe.json"
    code = probe.main(["--out", str(out), *more])
    return code, {s["step"]: s for s in json.loads(out.read_text())["steps"]} if out.exists() else None


def test_a_sound_smoke_passes_every_step(houdini, tmp_path):
    code, steps = run_probe(tmp_path)
    states = {k: v["status"] for k, v in steps.items()}
    # l: the planted tool script and the Quick Setup set another Fade and Cooling than ours.
    assert states == dict.fromkeys("abcdefghijkmnop", "ok") | {"l": "differ"}, json.dumps(
        {k: v.get("traceback") or v["seen"].get("problems") or v["seen"].get("differs") for k, v in steps.items()}, indent=1)
    assert code == 0 and "".join(steps) == "abcdefgnophijklm", "the steps that decide most come first"
    assert steps["l"]["seen"]["differs"] == ["Quick Setup, smoke: tempcooling is 0.7 there and 0.5 here",
                                             "tool sop_billowysmoke: dissipation is 0.05 there and 0.1 here"]
    assert steps["f"]["seen"]["half"] == {"0.1": pytest.approx(0.274, abs=2e-3), "0.02": pytest.approx(1.43, abs=0.01)}
    assert houdini.rate == 24.0 and [n.name() for n in houdini.obj.children()][:3] == ["crate", "kettle", "doorway"], "each ring is removed"
    assert not list(tmp_path.glob("pyro_probe_*")), "the temporary folder is gone"


@pytest.mark.parametrize("fault, letters, wrong", [
    (dict(source=0.0), "ab", "no smoke"), (dict(climbs=0.0), "aeikno", "climb"), (dict(missing=("vel.y",)), "a", "vel.y does not come out"),
    (dict(fades=2.0), "f", "every 1/24 second"),
    (dict(never_clean=True), "b", "the check reads nothing"), (dict(obeys="nothing"), "d", "neither stops the source")])
def test_a_fault_is_reported(houdini, tmp_path, fault, letters, wrong):
    vars(houdini).update(fault)
    code, steps = run_probe(tmp_path, "--only", ",".join(letters))
    assert code == 1 and {s["status"] for s in steps.values()} == {"failed"}
    assert wrong in json.dumps([s["seen"] for s in steps.values()])


def test_what_works_in_another_way_differs(houdini, tmp_path):
    houdini.obeys, houdini.source = "source_vscale", 3.0
    code, steps = run_probe(tmp_path, "--only", "c,d")
    assert code == 0 and [steps[k]["status"] for k in "cd"] == ["ok", "differ"], "dense where points overlap is how it works"
    assert "only Source Scale" in str(steps["d"]["seen"]) and steps["c"]["seen"]["density"]["most"] == 3.0


@pytest.mark.parametrize("order", ["F", "C"])
def test_the_arrays_order_is_settled_on_a_known_voxel(monkeypatch, order):
    a = np.zeros((3, 4, 5))
    a[1, 3, 2] = 7.0
    monkeypatch.setattr(Volume, "order", order)
    grid = probe.Grid(Volume("density", a, (0., 0., 0.), 0.1))
    assert grid.order == order and grid.a[1, 3, 2] == 7.0


def test_a_field_on_other_voxels_is_moved_onto_densitys():
    a = np.arange(1.0, 28.0).reshape(3, 3, 3)
    grid, other = probe.Grid(Volume("vel.x", a, (0., 0., 0.), 1.0)), probe.Grid(Volume("density", np.ones((2, 2, 4)), (1., 0., -1.), 1.0))
    moved = grid.onto(other)
    assert moved[0, 0, 1] == a[1, 0, 0] and moved[1, 1, 3] == a[2, 1, 2] and not moved[:, :, 0].any()


def test_the_probe_refuses_a_houdini_somebody_works_in(houdini, tmp_path):
    houdini.isUIAvailable = lambda: True
    assert run_probe(tmp_path) == (2, None)
