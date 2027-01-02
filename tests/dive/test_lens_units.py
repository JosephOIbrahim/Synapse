"""A lens is said in millimetres, whatever a scene unit is. USD stores tenths of a unit."""
import pytest

pxr = pytest.importorskip("pxr")
from pxr import Usd, UsdGeom  # noqa: E402

from synapse.core import lens  # noqa: E402
from tracing import ask  # noqa: E402

from test_why_material import light, shown  # noqa: E402


def camera(per_unit, focal, back):
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageMetersPerUnit(stage, per_unit)
    cam = UsdGeom.Camera.Define(stage, "/cam")
    cam.CreateFocalLengthAttr(focal)
    cam.CreateHorizontalApertureAttr(back)
    return stage, cam.GetPrim()


@pytest.mark.parametrize("per_unit, focal, back", [(1.0, .85, .36), (.01, 85, 36), (.001, 850, 360),
                                                   (1.0, 85, 36), (.01, .85, .36)])      # the last two: the numbers of other units
def test_an_85_is_an_85(per_unit, focal, back):
    _, prim = camera(per_unit, focal, back)
    assert lens.millimetres(prim, "focalLength", prim.GetAttribute("focalLength").Get()) == pytest.approx(85, abs=1e-3)


def test_only_a_lens_is_converted():
    stage, prim = camera(1.0, .85, .36)
    assert lens.millimetres(prim, "fStop", 2.8) is None and lens.millimetres(prim, "focusDistance", 3.0) is None
    assert lens.millimetres(prim, "focalLength", None) is None
    assert lens.millimetres(stage.DefinePrim("/x", "Xform"), "focalLength", 1.0) is None


def test_where_a_lens_comes_from_is_told_in_mm_with_its_parameter(worlds):
    s = worlds
    cam = s.node("/stage", "camera", "cam", light(s, "key", exposure=3.0), primpath="/cam", focalLength=85.0)
    shown(s, cam)
    step = ask(s, cam, "/cam.focalLength").steps[0]
    assert step.value == "85 mm" and step.setting == "/stage/cam/focalLength"


def test_the_model_is_given_the_lens_in_mm(monkeypatch):
    from types import SimpleNamespace

    from synapse.server import main_thread
    from synapse.server.handlers import SynapseHandler
    stage, _ = camera(1.0, .85, .36)
    lop = SimpleNamespace(stage=lambda: stage, path=lambda: "/stage/cam")
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, *a, **k: fn())
    monkeypatch.setattr(SynapseHandler, "_resolve_lop_node", lambda self, path: lop, raising=False)
    read = lambda name: SynapseHandler()._handle_get_usd_attribute({"prim_path": "/cam", "usd_attribute": name})  # noqa: E731
    lens_ = read("focalLength")
    assert lens_["millimetres"] == pytest.approx(85, abs=1e-3) and "85 mm" in lens_["note"]
    assert "millimetres" not in read("fStop")


def _stronger(s, kind="camera", **given):
    """A camera, and a node after it that gives the same camera another lens."""
    cam = s.node("/stage", "camera", "cam", light(s, "key", exposure=3.0), primpath="/cam", focalLength=85.0)
    over = s.node("/stage", kind, "over", cam, primpath="/cam", **given)
    shown(s, over)
    return cam, over


def test_a_lens_that_is_hidden_further_down_is_named_in_mm(worlds):
    from synapse.dive.facts import Budget
    from synapse.dive.why import why
    cam, _ = _stronger(worlds, focalLength=50.0)
    with worlds.read_only():
        answer = why(cam.parm("focalLength"), budget=Budget(seconds=10.0), hou=worlds.hou)
    hit = [c for c in answer.checks if c.name == "opinion"]
    assert [c.state for c in hit] == ["found"], hit
    assert "85 mm" in hit[0].says and "50 mm" in hit[0].says and "0.85" not in hit[0].says


def test_a_lens_written_as_a_usd_value_says_what_it_is(monkeypatch):
    from unittest import mock

    from synapse.server import handlers_usd, main_thread
    from synapse.server.handlers import SynapseHandler
    stage, prim = camera(1.0, .85, .36)
    node, made = mock.MagicMock(), mock.MagicMock()
    node.parent.return_value.createNode.return_value = made
    made.stage.return_value, made.path.return_value = stage, "/stage/set"
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, *a, **k: fn())
    monkeypatch.setattr(handlers_usd, "hou", mock.MagicMock(OperationFailed=RuntimeError), raising=False)
    monkeypatch.setattr(handlers_usd, "place_node", lambda n: None)
    monkeypatch.setattr(handlers_usd, "_wire_display", lambda *a: {})
    monkeypatch.setattr(SynapseHandler, "_resolve_lop_node", lambda self, path: node, raising=False)
    write = lambda name, value: SynapseHandler()._handle_set_usd_attribute({"prim_path": "/cam", "usd_attribute": name, "value": value})  # noqa: E731
    got = write("focalLength", 50)
    assert got["millimetres"] == 5000 and "set 0.5" in got["note"]
    assert "note" not in write("fStop", 2.8)
