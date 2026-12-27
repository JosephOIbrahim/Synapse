"""What an artist reads when they ask for a check of a smoke, on smokes with a planted fault.

No Houdini here. ``Volume`` keeps its voxels x first, then y, then z, which is what the check
assumes and tests. Whether Houdini does is for scripts/pyro_probe.py.
"""
from __future__ import annotations

import json
import os
from types import SimpleNamespace

import numpy as np
import pytest

from synapse.sims import pyro_check as C

VOXEL = 0.05


class Volume:
    def __init__(self, values, corner=(-0.5, 0.0, -0.5), voxel=VOXEL, order="zyx"):
        self.values, self.corner, self.size, self.order = np.asarray(values, np.float32), corner, voxel, order

    def resolution(self):
        return self.values.shape[::-1]

    def voxelSize(self):
        return (self.size,) * 3

    def allVoxelsAsString(self):
        return (self.values if self.order == "zyx" else self.values.transpose(2, 1, 0)).tobytes()

    def voxel(self, index):
        assert all(type(i) is int for i in index), "hou takes no numpy numbers"
        x, y, z = index
        return float(self.values[z, y, x])

    def indexToPos(self, index):
        return tuple(c + (i + 0.5) * self.size for c, i in zip(self.corner, index))

    def volumeMax(self):
        return float(self.values.max())


class Geo:
    def __init__(self, volumes):
        self.volumes = volumes

    def findPrimAttrib(self, name):
        return name if name == "name" and self.volumes else None

    def primStringAttribValues(self, name):
        return tuple(self.volumes)

    def prims(self):
        return tuple(self.volumes.values())


def column(low=0, high=30, res=(20, 40, 24), density=0.8, up=1.5):
    """A smoke column between two heights in voxels, with uneven density."""
    x, y, z = res
    values = np.zeros((z, y, x), np.float32)
    values[6:18, low:high, 5:15] = density * (0.5 + 0.5 * np.random.default_rng(1).random((12, high - low, 10)))
    speed = {"vel.x": np.zeros_like(values), "vel.y": np.where(values > 0, up, -1.0), "vel.z": np.zeros_like(values)}
    return {"density": Volume(values), **{name: Volume(v) for name, v in speed.items()}}


class Parm:
    def __init__(self, value, node=None):
        self.value = value

    def eval(self):
        return self.value

    evalAsString = eval

    def evalAsStringAtFrame(self, frame):
        return self.value % int(frame)


class Node:
    def __init__(self, name, geo=None, cooked=True, errors=(), **parms):
        self._name, self.geo, self.cooked, self._errors, self.parms = name, geo, cooked, errors, parms

    def name(self):
        return self._name

    def parm(self, name):
        return Parm(self.parms[name]) if name in self.parms else None

    def parmTuple(self, name):
        return [Parm(v) for v in self.parms[name]]

    def needsToCook(self):
        return not self.cooked

    def errors(self):
        return self._errors

    def geometry(self):
        return Geo(self.geo) if self.geo is not None else None


@pytest.fixture
def scene():
    nodes = {
        "vols": Node("vols", {"density": Volume(np.full((4, 4, 4), 1.1)), "temperature": Volume(np.full((4, 4, 4), 0.9))}),
        "solver": Node("solver", divsize=VOXEL, enable_buoyancy=1, buoyancylift=1.0, closeystatus="below", closeyat=0.0, clampsize=1,
                       t=(0.0, 2.0, 0.0), maxsize=(4.0, 4.0, 4.0)),
        "cache": Node("cache", column(), loadfromdisk=0, sopoutput="")}
    facts = {"solver": "solver", "cache": "cache", "rasterize": "vols", "start": 1, "until": 48, "size": 1.0}
    home = SimpleNamespace(path=lambda: "/obj/kettle_smoke", userData=lambda key: json.dumps(facts) if key == "synapse_smoke" else None,
                           isDisplayFlagSet=lambda: True, node=nodes.get)
    out = SimpleNamespace(home=home, nodes=nodes, facts=facts, now=20.0)
    out.hou = SimpleNamespace(frame=lambda: out.now, updateModeSetting=lambda: "updateMode.AutoUpdate")

    def rows():
        return {r["name"]: r for r in C.check(home, out.hou)["rows"]}
    out.rows, out.says = rows, lambda: C.check(home, out.hou)["says"]
    return out


def state(scene):
    return {name: row["state"] for name, row in scene.rows().items()}


def test_a_sound_smoke_passes_what_one_frame_can_show(scene):
    assert state(scene) == {
        "source": "passed", "smoke": "passed", "growing": "not checked", "numbers": "passed", "moving up": "passed", "limit box": "passed",
        "floor": "passed", "frames in order": "not checked", "detail": "passed"}
    rows, says = scene.rows(), scene.says()
    assert "up at 1.5 units a second" in rows["moving up"]["says"], "only the smoke counts, not the still air around it"
    assert "highest point is at 1.48" in rows["limit box"]["says"] and "20 voxels long" in rows["detail"]["says"]
    assert says.startswith("Frame 20: 7 checks passed, none failed, 2 not checked.")
    assert "good" not in says and "\u2014" not in says


def test_an_empty_source_is_found(scene):
    scene.nodes["vols"].geo = {"density": Volume(np.zeros((4, 4, 4)))}
    scene.nodes["cache"].geo["density"] = Volume(np.zeros((24, 40, 20)))
    rows = scene.rows()
    assert rows["source"]["state"] == "failed" and "no density and no temperature above 0" in rows["source"]["says"]
    assert rows["smoke"]["state"] == "failed" and rows["moving up"]["state"] == "not checked"


def test_a_source_that_is_not_cooked_is_not_blamed(scene):
    scene.nodes["vols"].cooked = False
    assert state(scene)["source"] == "not checked"


@pytest.mark.parametrize("frame, expected", [(1.0, "not checked"), (2.0, "failed"), (60.0, "unsure")])
def test_no_smoke_is_graded_by_when_it_is_missing(scene, frame, expected):
    scene.nodes["cache"].geo, scene.now = {}, frame
    assert state(scene)["smoke"] == expected


def test_smoke_that_sinks_fails_only_while_something_should_lift_it(scene):
    scene.nodes["cache"].geo = column(up=-0.4)
    assert state(scene)["moving up"] == "failed" and "down at 0.4" in scene.rows()["moving up"]["says"]
    scene.now = 60.0
    assert state(scene)["moving up"] == "unsure"
    scene.now, scene.nodes["solver"].parms["buoyancylift"] = 20.0, 0.0
    assert state(scene)["moving up"] == "not checked"


@pytest.mark.parametrize("field", ["density", "vel.x"])
def test_broken_numbers_fail_and_nothing_is_measured_from_them(scene, field):
    scene.nodes["cache"].geo[field].values[3, 3, 3] = np.nan
    rows = scene.rows()
    assert rows["numbers"]["state"] == "failed" and rows["numbers"]["says"].startswith("1 values")
    assert {rows[n]["state"] for n in ("moving up", "limit box", "floor")} == {"not checked"}


def test_the_limit_box_is_met_at_the_top_and_not_at_the_floor(scene):
    scene.nodes["solver"].parms.update(t=(0.0, 0.75, 0.0), maxsize=(4.0, 1.5, 4.0))
    rows = scene.rows()
    assert rows["limit box"]["state"] == "failed" and "At frame 20 the smoke is at the top of its limit box" in rows["limit box"]["says"]
    scene.nodes["solver"].parms.update(closeystatus="open", t=(0.0, 2.0, 0.0), maxsize=(4.0, 4.0, 4.0))
    assert "at the bottom" in scene.rows()["limit box"]["says"], "without a floor, the bottom of the box cuts smoke off too"
    scene.nodes["solver"].parms["clampsize"] = 0
    assert state(scene)["limit box"] == "not checked"


def test_smoke_under_the_floor_fails(scene):
    scene.nodes["solver"].parms["closeyat"] = 0.5
    assert state(scene)["floor"] == "failed" and "up to 0.475" in scene.rows()["floor"]["says"]
    scene.nodes["solver"].parms["closeystatus"] = "open"
    assert state(scene)["floor"] == "not checked"


def test_too_few_voxels_fail_with_the_way_out(scene):
    scene.facts["size"] = 0.3
    assert state(scene)["detail"] == "failed" and "make the smoke finer" in scene.rows()["detail"]["says"]


def test_another_voxel_order_is_noticed_instead_of_misread(scene):
    density = scene.nodes["cache"].geo["density"]
    density.order = "xyz"
    rows = scene.rows()
    assert rows["limit box"]["state"] == rows["floor"]["state"] == rows["moving up"]["state"] == "not checked"
    assert "order I don't know" in rows["floor"]["says"] and rows["smoke"]["state"] == "passed"


def test_missing_velocity_and_vdbs_are_said(scene):
    kept = scene.nodes["cache"].geo
    scene.nodes["cache"].geo = {"density": kept["density"]}
    assert state(scene)["numbers"] == state(scene)["moving up"] == "not checked" and state(scene)["limit box"] == "passed"
    kept["vel.y"] = Volume(np.ones((2, 2, 2)))
    scene.nodes["cache"].geo = kept
    assert "another resolution" in scene.rows()["moving up"]["says"] and state(scene)["numbers"] == "passed"
    scene.nodes["cache"].geo = {"density": SimpleNamespace()}
    assert "stored as VDBs" in scene.rows()["smoke"]["says"]


def test_nothing_is_read_from_a_frame_that_would_have_to_cook(scene):
    scene.nodes["solver"].cooked = False
    assert scene.says().startswith("The smoke isn't simulated at frame 20 yet.") and not scene.rows()
    scene.hou.updateModeSetting = lambda: "updateMode.Manual"
    assert "Manual update" in scene.says()
    scene.nodes["solver"]._errors = ("Out of memory",)
    assert "solver has an error" in scene.says() and "Out of memory" in scene.says()
    scene.home.isDisplayFlagSet = lambda: False
    assert "is hidden" in scene.says()


def test_a_reading_that_fails_hides_no_other(scene):
    scene.nodes["vols"].geometry = lambda: 1 / 0
    rows = scene.rows()
    assert "could not be read (ZeroDivisionError)" in rows["source"]["says"] and rows["smoke"]["state"] == "passed"


# -- a finished cache --------------------------------------------------------------------------

@pytest.fixture
def cached(scene, tmp_path):
    """Files for 20 frames, written one after the other, with more smoke on each."""
    for frame in range(1, 21):
        path = tmp_path / f"smoke.{frame}.bgeo.sc"
        path.write_text(str(frame))
        os.utime(path, (1000 + 10 * frame,) * 2)

    class Loaded(Geo):
        def __init__(self):
            super().__init__({})

        def loadFromFile(self, path):
            with open(path) as file:
                frame = int(file.read())
            self.volumes = column(high=frame)
    scene.hou.Geometry = Loaded
    scene.nodes["cache"].parms.update(loadfromdisk=1, sopoutput=str(tmp_path / "smoke.%d.bgeo.sc"))
    scene.nodes["solver"].cooked = scene.nodes["vols"].cooked = False
    scene.folder = tmp_path
    return scene


def test_files_show_growth_and_order_without_cooking(cached):
    rows = cached.rows()
    assert rows["growing"]["state"] == "passed" and "at frame 2 to" in rows["growing"]["says"] and "at frame 10." in rows["growing"]["says"]
    assert rows["frames in order"]["says"].startswith("All 20 files") and rows["source"]["state"] == "not checked"


def test_a_gap_and_a_file_from_another_run_are_found(cached):
    os.utime(cached.folder / "smoke.7.bgeo.sc", (500, 500))
    row = cached.rows()["frames in order"]
    assert row["state"] == "unsure" and "frame 7 is older" in row["says"]
    (cached.folder / "smoke.5.bgeo.sc").unlink()
    row = cached.rows()["frames in order"]
    assert row["state"] == "failed" and "1 of 20 files" in row["says"] and "frame 5" in row["says"]


def test_smoke_that_does_not_grow_fails_and_a_missing_frame_is_said(cached):
    (cached.folder / "smoke.10.bgeo.sc").write_text("1")
    assert cached.rows()["growing"]["state"] == "failed"
    cached.now = 30.0
    assert cached.says() == "The File Cache plays files from disk, and there is none for frame 30."
