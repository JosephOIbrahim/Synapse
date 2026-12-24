"""Material tools must not report a material path that is not in the scene.

5.105.7 rc1 seat run, 2026-12-09:
  * create_material(category="product") returned material_usd_path
    /materials/matte_grey; the prim was /materials/product/matte_grey. The
    walk read only /materials' children, and ``UsdShade.Material(p).GetPrim()
    .IsValid()`` is true for any valid prim, so a Scope passed as a material.
  * assign_material bound /materials/matte_grey (absent); the node cooked with
    "Unable to find primitive" and the result looked like a success.

Hou-free. The stage is a real in-memory USD stage where pxr is installed, and
a small fake where it is not, so CI without usd-core still runs the check.
"""
import contextlib
import sys
import types
from types import SimpleNamespace

import pytest

from synapse.core.tool_results import result_misses
from synapse.server import handlers_material as hm
from synapse.server import main_thread


def _real_pxr():
    """The installed pxr, or None. A MagicMock another test planted is not it."""
    try:
        from pxr import Usd, UsdShade  # noqa: F401
    except ImportError:
        return None
    mod = sys.modules.get("pxr")
    if not isinstance(mod, types.ModuleType) or not getattr(mod, "__file__", None):
        return None
    return mod


# ---------------------------------------------------------------------------
# Stages: real and fake, same layout
#   /World/geo                       Xform
#   /materials                       Scope
#   /materials/product               Scope
#   /materials/product/matte_grey    Material
#   /materials/product/glossy_red    Material
#   /materials/old_shader            Material   (H21 "<name>_shader" naming)
# ---------------------------------------------------------------------------

_LAYOUT = [("/World", "Xform"), ("/World/geo", "Xform"), ("/materials", "Scope"),
           ("/materials/product", "Scope"),
           ("/materials/product/matte_grey", "Material"),
           ("/materials/product/glossy_red", "Material"),
           ("/materials/old_shader", "Material")]


def _real_stage(layout=_LAYOUT):
    from pxr import Usd, UsdGeom, UsdShade
    stage = Usd.Stage.CreateInMemory()
    for path, kind in layout:
        if kind == "Material":
            UsdShade.Material.Define(stage, path)
        elif kind == "Scope":
            UsdGeom.Scope.Define(stage, path)
        else:
            UsdGeom.Xform.Define(stage, path)
    return stage


class _FakeMaterial:
    pass


class _FakePrim:
    def __init__(self, stage, path, kind):
        self._stage, self._path, self._kind = stage, path, kind

    def IsValid(self):
        return True

    def __bool__(self):
        return True

    def GetPath(self):
        return self._path

    def GetName(self):
        return self._path.rsplit("/", 1)[-1]

    def GetTypeName(self):
        return self._kind

    def IsA(self, schema):
        return schema is _FakeMaterial and self._kind == "Material"


class _FakeStage:
    def __init__(self, layout=_LAYOUT):
        self.prims = {p: _FakePrim(self, p, k) for p, k in layout}

    def GetPrimAtPath(self, path):
        prim = self.prims.get(path)
        return prim if prim is not None else SimpleNamespace(IsValid=lambda: False,
                                                             __bool__=lambda: False)

    def descendants(self, root):
        return [p for path, p in self.prims.items()
                if path == root or path.startswith(root + "/")]


@pytest.fixture(params=["real", "fake"])
def make_stage(request, monkeypatch):
    """A factory for a stage with a given layout, real or fake."""
    if request.param == "real":
        if _real_pxr() is None:
            pytest.skip("pxr not installed")
        return _real_stage
    holder = {}
    usd = SimpleNamespace(
        PrimRange=lambda root: holder["stage"].descendants(str(root.GetPath())))
    pxr = types.ModuleType("pxr")
    pxr.Usd = usd
    pxr.UsdShade = SimpleNamespace(Material=_FakeMaterial)
    monkeypatch.setitem(sys.modules, "pxr", pxr)

    def make(layout=_LAYOUT):
        holder["stage"] = _FakeStage(layout)
        return holder["stage"]
    return make


@pytest.fixture
def stage(make_stage):
    return make_stage()


class _Matlib:
    def __init__(self, stage):
        self._stage = stage

    def cook(self, force=False):
        pass

    def stage(self):
        return self._stage

    def path(self):
        return "/stage/matte_grey"


# ---------------------------------------------------------------------------
# Bug 1: create_material's path
# ---------------------------------------------------------------------------

def test_category_material_is_found_one_level_down(stage):
    got = hm._query_material_usd_path(_Matlib(stage), "matte_grey")
    assert got["material_usd_path"] == "/materials/product/matte_grey"
    assert got["material_usd_path_verified"] is True
    assert result_misses(got) == []


def test_expected_category_path_wins(stage):
    got = hm._query_material_usd_path(_Matlib(stage), "matte_grey",
                                      "/materials/product/matte_grey")
    assert got == {"material_usd_path": "/materials/product/matte_grey",
                   "material_usd_path_verified": True}


def test_a_scope_is_not_a_material(stage):
    """The old walk returned /materials/product for name 'product'."""
    got = hm._query_material_usd_path(_Matlib(stage), "product")
    assert got["material_usd_path_verified"] is False
    assert got["material_usd_path"] == "/materials/product"  # the guess, kept for compat
    assert "not verified" in got["material_error"]


def test_name_contains_match_still_finds_shader_suffix(stage):
    got = hm._query_material_usd_path(_Matlib(stage), "old")
    assert got["material_usd_path"] == "/materials/old_shader"
    assert got["material_usd_path_verified"] is True


def test_ambiguous_contains_is_not_a_guess(stage):
    """'o' is in glossy_red and old_shader (and product's matte_grey: no)."""
    got = hm._query_material_usd_path(_Matlib(stage), "o")
    assert got["material_usd_path_verified"] is False


def test_uncategorised_name_beside_a_category_copy_is_verified(make_stage):
    """No category: /materials/matte_grey is the expected path. A second
    matte_grey under /materials/product must not make it ambiguous."""
    st = make_stage(_LAYOUT + [("/materials/matte_grey", "Material")])
    got = hm._query_material_usd_path(_Matlib(st), "matte_grey")
    assert got == {"material_usd_path": "/materials/matte_grey",
                   "material_usd_path_verified": True}


def test_missing_material_is_a_reported_miss(stage):
    got = hm._query_material_usd_path(_Matlib(stage), "chrome")
    assert got["material_usd_path"] == "/materials/chrome"
    assert got["material_usd_path_verified"] is False
    assert "/materials/product/matte_grey" in got["materials_available"]
    misses = result_misses(got)
    assert misses and "/materials/chrome" in misses[0]


def test_no_stage_is_unverified_not_found():
    class _NoStage(_Matlib):
        def stage(self):
            return None
    got = hm._query_material_usd_path(_NoStage(None), "x")
    assert got["material_usd_path_verified"] is False
    assert result_misses(got)


# --- create_material end to end (fake hou) --------------------------------

class _Shader:
    def parm(self, name):
        return SimpleNamespace(set=lambda v: None)

    def path(self):
        return "/stage/matte_grey/matte_grey_shader"


class _CreateMatlib(_Matlib):
    def setInput(self, *a):
        pass

    def moveToGoodPosition(self):
        pass

    def parm(self, name):
        return SimpleNamespace(set=lambda v: None)

    def createNode(self, type_name, name):
        return _Shader()


def _hou(monkeypatch):
    monkeypatch.setattr(hm, "hou", SimpleNamespace(
        undos=SimpleNamespace(group=lambda label: contextlib.nullcontext())), raising=False)
    monkeypatch.setattr(hm, "HOU_AVAILABLE", True)
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, **kw: fn())
    monkeypatch.setattr(hm, "_wire_display", lambda *a: {})


def test_create_material_with_category_reports_the_real_prim(stage, monkeypatch):
    _hou(monkeypatch)
    matlib = _CreateMatlib(stage)
    node = SimpleNamespace(parent=lambda: SimpleNamespace(
        createNode=lambda t, n: matlib))

    class _H(hm.MaterialHandlerMixin):
        def _resolve_lop_node(self, path):
            return node

    result = _H()._handle_create_material({"name": "matte_grey", "category": "product"})
    assert result["material_usd_path"] == "/materials/product/matte_grey"
    assert result["material_usd_path_verified"] is True
    assert result_misses(result) == []


# ---------------------------------------------------------------------------
# Bug 2: assign_material checks the material exists
# ---------------------------------------------------------------------------

def _assign(stage, monkeypatch, material_path):
    _hou(monkeypatch)
    set_parms = {}
    assign = SimpleNamespace(
        setInput=lambda *a: None, moveToGoodPosition=lambda: None,
        path=lambda: "/stage/assign_matte_grey",
        parm=lambda name: SimpleNamespace(set=lambda v: set_parms.__setitem__(name, v)))
    node = SimpleNamespace(parent=lambda: SimpleNamespace(createNode=lambda t, n: assign),
                           stage=lambda: stage, path=lambda: "/stage/source")

    class _H(hm.MaterialHandlerMixin):
        def _resolve_lop_node(self, path):
            return node

    result = _H()._handle_assign_material({
        "prim_pattern": "/World/geo", "material_path": material_path})
    assert set_parms["matspecpath1"] == material_path
    return result


def test_assign_to_a_missing_material_is_a_miss(stage, monkeypatch):
    result = _assign(stage, monkeypatch, "/materials/matte_grey")
    assert result["material_path_verified"] is False
    assert "/materials/product/matte_grey" in result["materials_available"]
    assert len(result["materials_available"]) <= 8
    misses = result_misses(result)
    assert misses and "/materials/matte_grey" in misses[0]


def test_assign_to_a_real_material_is_clean(stage, monkeypatch):
    result = _assign(stage, monkeypatch, "/materials/product/matte_grey")
    assert result["material_path_verified"] is True
    assert result_misses(result) == []
    assert "material_error" not in result


def test_assign_to_a_scope_is_a_miss(stage, monkeypatch):
    result = _assign(stage, monkeypatch, "/materials/product")
    assert result["material_path_verified"] is False
    assert "not a Material" in result["material_error"]


def test_assign_without_a_stage_is_unknown_not_missing(monkeypatch):
    result = _assign(None, monkeypatch, "/materials/matte_grey")
    assert result["material_path_verified"] is None
    assert "material_error" not in result


def test_assign_expression_path_is_not_judged(stage, monkeypatch):
    result = _assign(stage, monkeypatch, "`chs('../mat')`")
    assert result["material_path_verified"] is None
    assert result_misses(result) == []


@pytest.mark.parametrize("material, prims, moves", [
    ("/materials/product/matte_grey", "/not/there", False), ("/materials/nothing", "/World/*", False),
    ("/materials/product/matte_grey", "/World/*", True), ("/materials/product/matte_grey", "/a.collection:lights", True),
    ("/materials/product/matte_grey", "/not/there,/World", True)])
def test_an_assignment_that_binds_nothing_leaves_the_view(stage, monkeypatch, material, prims, moves):
    _hou(monkeypatch)
    asked = []
    monkeypatch.setattr(hm, "_wire_display", lambda new, old, on: asked.append(on) or {"needs_rewire": "x"})
    assign = SimpleNamespace(setInput=lambda *a: None, moveToGoodPosition=lambda: None, path=lambda: "/stage/a",
                             parm=lambda name: SimpleNamespace(set=lambda v: None))
    node = SimpleNamespace(parent=lambda: SimpleNamespace(createNode=lambda t, n: assign), stage=lambda: stage,
                           path=lambda: "/stage/source")
    handler = type("H", (hm.MaterialHandlerMixin,), {"_resolve_lop_node": lambda self, path: node})()
    done = handler._handle_assign_material({"prim_pattern": prims, "material_path": material})
    if not moves:       # on a side branch the display flag belongs to the main chain
        monkeypatch.setattr(hm, "_wire_display", lambda *a: {"display_node": "/stage/render", "needs_rewire": "x"})
        side = handler._handle_assign_material({"prim_pattern": prims, "material_path": material})
        assert "set its display flag" not in side["next_step"]
        # 5.109: no advice to show a node that binds nothing; it says where the flag is.
        assert "needs_rewire" not in side and "the display flag is on /stage/render and stays" in side["next_step"]
    assert asked == [moves] and ("next_step" in done) is not moves
    assert ("needs_rewire" in done) is moves
    assert moves or "then set its display flag" in done["next_step"]
