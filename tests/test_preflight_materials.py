"""The older render check says what it did not read, and never passes on what it didn't look at."""
from types import SimpleNamespace

import pytest

pytest.importorskip("pxr")
from pxr import Usd, UsdGeom, UsdShade  # noqa: E402

from synapse.panel import render_preflight as P  # noqa: E402


@pytest.fixture
def check(monkeypatch):
    monkeypatch.setattr(P, "_is_lop_node", lambda node: node.lop)

    def run(stage=None, lop=True):
        return P.check_materials(SimpleNamespace(lop=lop, stage=lambda: stage))
    return run


def stage_of(count, bound=True):
    stage = Usd.Stage.CreateInMemory()
    look = UsdShade.Material.Define(stage, "/mtl/grey")
    for i in range(count):
        prim = UsdGeom.Mesh.Define(stage, "/geo/m%d" % i).GetPrim()
        if bound:
            UsdShade.MaterialBindingAPI.Apply(prim).Bind(look)
    return stage


def test_outside_solaris_is_not_a_pass(check):
    got = check(lop=False)
    assert got.status == "warn" and "not checked" in got.message.lower()


def test_a_bare_shape_past_the_first_hundred_is_found(check):
    stage = stage_of(150)
    UsdGeom.Mesh.Define(stage, "/geo/z_bare")
    got = check(stage)
    assert got.status == "warn" and got.message.startswith("1 geometry prim") and "/geo/z_bare" in got.detail


def test_all_read_is_counted(check):
    got = check(stage_of(150))
    assert got.status == "pass" and "150 checked" in got.message


def test_a_read_that_ran_out_of_time_says_so(check, monkeypatch):
    monkeypatch.setattr(P, "_MATERIALS_SECONDS", -1.0)
    got = check(stage_of(3))
    assert got.status == "warn" and "wasn't read" in got.message and "All " not in got.message


def test_an_unloaded_payload_is_said_and_not_called_missing(check, tmp_path):
    inner = stage_of(1, bound=False)
    inner.SetDefaultPrim(inner.GetPrimAtPath("/geo"))
    file = str(tmp_path / "inner.usda")
    inner.GetRootLayer().Export(file)
    stage = stage_of(2)
    stage.DefinePrim("/asset").GetPayloads().AddPayload(file)
    stage.Unload("/asset")
    got = check(stage)
    assert got.status == "warn" and "1 unloaded payload(s) weren't read" in got.message
    assert "missing" not in got.message


def test_instanced_shapes_are_read(check, tmp_path):
    inner = stage_of(1, bound=False)
    inner.SetDefaultPrim(inner.GetPrimAtPath("/geo"))
    file = str(tmp_path / "inner.usda")
    inner.GetRootLayer().Export(file)
    stage = Usd.Stage.CreateInMemory()
    prim = stage.DefinePrim("/asset")
    prim.GetReferences().AddReference(file)
    prim.SetInstanceable(True)
    got = check(stage)
    assert got.status == "warn" and "/asset/m0" in got.detail
