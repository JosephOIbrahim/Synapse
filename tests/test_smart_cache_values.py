"""Values Houdini's parm.eval() returns that JSON can't take (found on 22.0.508, Dec 25).

The first real run crashed in fingerprint() on a hou.Ramp. These stand-ins return what
22.0.508 returns: a ramp parm's eval() gives a hou.Ramp (basis() of hou.rampBasis enum
values, keys(), values(), isColor(), colorType()) and its unexpandedString() raises.
"""
import json

import pytest
from synapse.sims import cache_control as C
from synapse.sims import smart_cache as S

from tests.test_smart_cache import G, Node, Parm, fp  # noqa: F401  (stand-in scene)


class EnumValue:
    """hou.EnumValue: str() gives 'rampBasis.Linear'."""

    def __init__(self, text):
        self.t = text

    def name(self):
        return self.t.split(".")[-1]

    def __str__(self):
        return self.t

    __repr__ = __str__


class Ramp:
    def __init__(self, keys, values, basis="Linear", color=False):
        self.k, self.v, self.b, self.c = keys, values, basis, color

    def basis(self):
        return tuple(EnumValue(f"rampBasis.{self.b}") for _ in self.k)

    def keys(self):
        return tuple(self.k)

    def values(self):
        return tuple(self.v)

    def isColor(self):
        return self.c

    def colorType(self):
        if not self.c:
            raise RuntimeError("not a colour ramp")
        return EnumValue("colorType.RGB")


class OperationFailed(Exception):
    pass


class ObjParm(Parm):
    """A parm whose eval() returns an object, like a ramp or data parm in Houdini."""

    def unexpandedString(self):
        raise OperationFailed("The parameter is not a string")

    def eval(self):
        if isinstance(self.value, Exception):
            raise self.value
        return self.value


class Geometry:
    def __init__(self, blob):
        self.blob = blob

    def points(self):
        return ()

    def data(self):
        return self.blob


class Opaque:
    """Something Houdini may return that SYNAPSE doesn't understand (an image layer, say)."""


@pytest.fixture()
def g(tmp_path):
    return G(tmp_path.as_posix())


def _ramp(g, ramp):
    g.solver.ps["friction_ramp"] = ObjParm("friction_ramp", ramp)


def test_a_ramp_is_read_by_its_content_and_the_record_is_json(g):
    _ramp(g, Ramp([0.0, 1.0], [0.2, 0.8]))
    out = fp(g)
    json.dumps(out)                              # the crash on the PC
    assert not out["blind"]
    ramp = [e for e in out["nodes"].values() if e["path"].endswith("solver")][0]["parms"]
    assert ramp["friction_ramp"]["ramp"]["keys"] == [0.0, 1.0]
    assert ramp["friction_ramp"]["ramp"]["basis"] == ["rampBasis.Linear"] * 2


@pytest.mark.parametrize("edit", ["value", "key", "basis", "added key"])
def test_any_ramp_edit_makes_it_out_of_date(g, edit):
    _ramp(g, Ramp([0.0, 1.0], [0.2, 0.8]))
    before = fp(g)
    new = {"value": Ramp([0.0, 1.0], [0.2, 0.9]), "key": Ramp([0.0, 0.7], [0.2, 0.8]),
           "basis": Ramp([0.0, 1.0], [0.2, 0.8], basis="BSpline"),
           "added key": Ramp([0.0, 0.5, 1.0], [0.2, 0.5, 0.8])}[edit]
    _ramp(g, new)
    diff = S.compare(before, fp(g))
    assert diff["changed"] and any("friction_ramp" in r for r in diff["reasons"])


def test_the_same_ramp_read_twice_is_unchanged(g):
    _ramp(g, Ramp([0.0, 1.0], [(1, 0, 0), (0, 0, 1)], color=True))
    assert not S.compare(fp(g), fp(g))["changed"]


def test_a_data_parm_dict_and_geometry_are_read_by_content(g):
    g.solver.ps["meta"] = ObjParm("meta", {"b": (1, 2), "a": EnumValue("geometryType.Points")})
    g.solver.ps["shape"] = ObjParm("shape", Geometry(b"abc"))
    before = fp(g)
    json.dumps(before)
    assert not before["blind"]
    g.solver.ps["shape"] = ObjParm("shape", Geometry(b"abd"))
    assert S.compare(before, fp(g))["changed"]


@pytest.mark.parametrize("value", [Opaque(), OperationFailed("cannot evaluate")])
def test_a_value_it_cannot_read_is_never_nothing_changed(g, tmp_path, value):
    g.solver.ps["layer"] = ObjParm("layer", value)
    now = fp(g)
    json.dumps(now)
    assert any("layer" in b["why"] for b in now["blind"])
    folder = str(tmp_path / "v1")
    frames = list(range(1, 25))
    import os
    os.makedirs(folder)
    for f in frames:
        open(os.path.join(folder, f"cache.{f:04d}.bgeo.sc"), "wb").write(b"x")
    rec = S.new_record("cache", g.cache.path(), 1, folder, frames, now)
    rec["ended"] = "complete"
    S.write_record(g.cache, rec)
    out = S.state(g.cache, g, folder_files=lambda v: C._frames_on_disk(folder),
                  current_version=1, frames=frames)
    assert out["state"] == "cant_tell" and "layer" in out["says"]


def test_a_record_made_without_reading_upstream_is_cant_tell(g, tmp_path):
    folder = str(tmp_path / "v1")
    frames = list(range(1, 4))
    import os
    os.makedirs(folder)
    for f in frames:
        open(os.path.join(folder, f"cache.{f:04d}.bgeo.sc"), "wb").write(b"x")
    bad = {"nodes": {}, "blind": [{"path": g.cache.path(), "why": "upstream could not be read"}],
           "own": {}, "houdini": "", "cut_off": False, "unread": "TypeError: boom"}
    rec = S.new_record("cache", g.cache.path(), 1, folder, frames, bad)
    rec["ended"] = "complete"
    S.write_record(g.cache, rec)
    out = S.state(g.cache, g, folder_files=lambda v: C._frames_on_disk(folder),
                  current_version=1, frames=frames)
    assert out["state"] == "cant_tell" and "could not read" in out["says"]


def test_state_never_crashes_or_says_up_to_date_when_reading_fails(g, tmp_path, monkeypatch):
    folder = str(tmp_path / "v1")
    frames = list(range(1, 4))
    import os
    os.makedirs(folder)
    for f in frames:
        open(os.path.join(folder, f"cache.{f:04d}.bgeo.sc"), "wb").write(b"x")
    rec = S.new_record("cache", g.cache.path(), 1, folder, frames, fp(g))
    rec["ended"] = "complete"
    S.write_record(g.cache, rec)

    def boom(*a, **k):
        raise TypeError("Object of type Ramp is not JSON serializable")
    monkeypatch.setattr(S, "fingerprint", boom)
    out = S.state(g.cache, g, folder_files=lambda v: C._frames_on_disk(folder),
                  current_version=1, frames=frames)
    assert out["state"] == "cant_tell" and "TypeError" in out["says"]


def test_a_slow_second_frame_is_warm_up_and_keeps_the_low_end_a_lower_bound():
    """22.0.508 CPU OpenCL, ~1k grains, one live process: 1.24, 12.9, then 0.0296 to 0.0468 s.
    Over 240 frames at the cheapest later rate the low end must hold. (The pre-cook's own
    shape, 4.2, 1.1, 0.1 s, is followed by a new process, so the PC's item j checks it.)"""
    measured = [1.24, 12.9, 0.04]
    frames = list(range(1, 241))
    m = [{"frame": i + 1, "seconds": s, "bytes": 36000} for i, s in enumerate(measured)]
    fc = S.forecast(m, frames)
    truth = sum(measured) + 0.0296 * (len(frames) - len(measured))
    assert fc["time_low"] <= truth
