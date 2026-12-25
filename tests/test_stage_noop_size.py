"""A layer too big to compare is found without writing it out as text (server/stage_noop.py)."""
from types import SimpleNamespace

import pytest

pytest.importorskip("pxr")
from pxr import Sdf, Usd, UsdGeom, Vt  # noqa: E402

from synapse.server import stage_noop  # noqa: E402


class Layer:
    """The real layer, counting what the check asks of it."""

    def __init__(self, layer):
        self._layer, self.exports = layer, 0

    def __getattr__(self, name):
        return getattr(self._layer, name)

    def ExportToString(self):
        self.exports += 1
        return self._layer.ExportToString()


def hashed(layer):
    seen = Layer(layer)
    return stage_noop._layer_hash(SimpleNamespace(activeLayer=lambda: seen)), seen.exports


def points(count, where="plain"):
    stage = Usd.Stage.CreateInMemory()
    shape = UsdGeom.Points.Define(stage, "/sand")
    many = Vt.Vec3fArray(count)
    if where == "variant":
        sets = shape.GetPrim().GetVariantSets().AddVariantSet("look")
        sets.AddVariant("a")
        sets.SetVariantSelection("a")
        with sets.GetVariantEditContext():
            shape.CreatePointsAttr(many)
    elif where == "samples":
        for frame in range(10):
            shape.CreatePointsAttr().Set(many[: count // 10], frame)
    else:
        shape.CreatePointsAttr(many)
    layer = Sdf.Layer.CreateAnonymous(".usda")      # the stage's own goes with the stage
    layer.TransferContent(stage.GetRootLayer())
    return layer


@pytest.mark.parametrize("where", ["plain", "variant", "samples"])
def test_a_big_layer_is_not_written_out_to_find_that_it_is_big(where):
    layer = points(300_000, where)
    assert len(layer.ExportToString()) > stage_noop.MAX_LAYER_CHARS
    assert hashed(layer) == (None, 0)


def test_a_layer_within_the_limit_is_still_compared():
    layer = points(180_000)
    assert len(layer.ExportToString()) <= stage_noop.MAX_LAYER_CHARS
    before, exports = hashed(layer)
    assert before and exports == 1
    layer.GetAttributeAtPath("/sand.points").default = Vt.Vec3fArray(180_001)
    assert hashed(layer)[0] not in (None, before)


@pytest.mark.parametrize("value", [
    "text", 3, 1.5, True, [], Vt.IntArray([1, 2, 3]), Vt.Vec3fArray(5), Vt.TokenArray(["a", "b"]),
    Vt.Matrix4dArray(2), Sdf.AssetPath("a.usd")])
def test_the_measure_never_counts_more_than_the_text(value):
    layer = Sdf.Layer.CreateAnonymous(".usda")
    prim = Sdf.CreatePrimInLayer(layer, "/a")
    kind = {"str": "string", "int": "int", "float": "double", "bool": "bool", "list": "int[]", "IntArray": "int[]", "Vec3fArray": "float3[]",
            "TokenArray": "token[]", "Matrix4dArray": "matrix4d[]", "AssetPath": "asset"}[type(value).__name__]
    Sdf.AttributeSpec(prim, "v", getattr(Sdf.ValueTypeNames, kind.replace("[]", "").capitalize() + ("Array" if "[]" in kind else ""))
                      if kind not in ("matrix4d[]",) else Sdf.ValueTypeNames.Matrix4dArray).default = value
    text = layer.ExportToString()
    assert stage_noop._least_chars(value) <= len(text[text.index(" v"):])
