"""PARMREPAIR (12-08): the parm-name misses measured in the 2026-12-08 base runs."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from synapse.core import parm_repair as R  # noqa: E402

INT = "xn__inputsintensity_i0a"
ALIASES = {"intensity": INT, "light_intensity": INT, "focal_length": "focalLength"}
LIGHT2 = {"lighttype", INT, "tx", "ty", "tz", "spotlightenable"}
LIGHTTYPE = ["UsdLuxCylinderLight", "UsdLuxDistantLight", "UsdLuxDiskLight", "point",
             "UsdLuxRectLight", "UsdLuxSphereLight"]


def menus(p):
    return LIGHTTYPE if p == "lighttype" else None


def res(name, parms, value=1.0, check=True):
    return R.resolve(name, lambda c: c in parms, ALIASES, menus, value, check)


@pytest.mark.parametrize("given,want", [
    ("lightlight_intensity", INT), ("lightintensity", INT), ("light intensity", INT),
    ("Light_Intensity", INT), ("lightlight_type", "lighttype"), ("lightlighttype", "lighttype"),
])
def test_measured_light_misses_resolve(given, want):
    assert res(given, LIGHT2, value="UsdLuxRectLight") == want


def test_focal_resolves_on_a_lop_camera():
    assert res("focal", {"focalLength"}, value=50) == "focalLength"


@pytest.mark.parametrize("given", ["light_enable", "lightname", "lightnoshadow", "lightpower",
                                   "primvarname", "lightengine"])
def test_no_safe_target_stays_an_error(given):
    assert res(given, LIGHT2 | {"primtype"}) is None


def test_a_menu_rewrite_needs_a_valid_value():
    assert res("lightlight_type", LIGHT2, value="cone") is None
    assert res("lightlight_type", LIGHT2, value=1) == "lighttype"
    assert res("lightlight_type", LIGHT2, value=True) is None
    assert res("lightlight_type", LIGHT2, value="cone", check=False) == "lighttype"  # a read


def test_never_renames_to_a_parm_the_node_lacks():
    assert res("focal", {"fstop"}) is None
    assert res("lightintensity", {"intensity"}) == "intensity"  # v1 light: plain name


def test_a_raising_predicate_never_invents_a_parm():
    def boom(c):
        raise RuntimeError("no node")
    assert R.resolve("focal", boom, ALIASES) is None


def test_unreadable_menu_refuses_the_write():
    def broken(p):
        raise RuntimeError("menu")
    assert R.resolve("lightlighttype", lambda c: c in LIGHT2, ALIASES, broken, 1, True) is None


def test_empty_and_note():
    assert R.resolve("", lambda c: True) is None
    assert "used 'focalLength'" in R.resolution_note("focal", "focalLength")


# -- the handlers: a fake hou, the receipt test's parm stand-in -----------------

from contextlib import contextmanager  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from test_parm_write_receipt import _Parm  # noqa: E402


@contextmanager
def _group(_name):
    yield


class _MenuTemplate:
    def __init__(self, tokens):
        self._tokens = tokens

    def menuItems(self):
        return tuple(self._tokens)


class _TParm(_Parm):
    def __init__(self, value=0.0, name="tx", tokens=None):
        super().__init__(value, name=name)
        self._tokens = tokens

    def parmTemplate(self):
        return _MenuTemplate(self._tokens) if self._tokens else SimpleNamespace()


def _install(monkeypatch, parms):
    from synapse.server import handlers
    node = SimpleNamespace(parm=lambda name: parms.get(name), parmTuple=lambda name: None,
                           type=lambda: SimpleNamespace(name=lambda: "light::2.0"))
    fake = SimpleNamespace(node=lambda path: node, undos=SimpleNamespace(group=_group),
                           frame=lambda: 1.0)
    monkeypatch.setattr(handlers, "HOU_AVAILABLE", True, raising=False)
    monkeypatch.setattr(handlers, "hou", fake, raising=False)
    return handlers


def _light():
    return {INT: _TParm(1.0, name=INT), "lighttype": _TParm(3, name="lighttype", tokens=LIGHTTYPE)}


def test_set_writes_the_real_parm_and_says_so(monkeypatch):
    parms = _light()
    handlers = _install(monkeypatch, parms)
    out = handlers.SynapseHandler._handle_set_parm(
        None, {"node": "/stage/light1", "parm": "lightlight_intensity", "value": 0.5})
    assert out["parm"] == INT and out["parm_requested"] == "lightlight_intensity"
    assert "used '%s'" % INT in out["note"]
    assert out["receipt"]["request"]["parm"] == INT
    assert parms[INT].writes, "the repaired parm was written"


def test_set_refuses_a_menu_rewrite_with_a_bad_value(monkeypatch):
    from synapse.core.errors import ParameterError
    parms = _light()
    handlers = _install(monkeypatch, parms)
    with pytest.raises(ParameterError):
        handlers.SynapseHandler._handle_set_parm(
            None, {"node": "/stage/light1", "parm": "lightlighttype", "value": "cone"})
    assert parms["lighttype"].writes == []


def test_set_with_a_real_name_is_unchanged(monkeypatch):
    parms = _light()
    handlers = _install(monkeypatch, parms)
    out = handlers.SynapseHandler._handle_set_parm(
        None, {"node": "/stage/light1", "parm": INT, "value": 0.5})
    assert out["parm"] == INT and "parm_requested" not in out and "note" not in out


def test_no_safe_target_keeps_the_not_found_error(monkeypatch):
    from synapse.core.errors import ParameterError
    handlers = _install(monkeypatch, _light())
    with pytest.raises(ParameterError):
        handlers.SynapseHandler._handle_set_parm(
            None, {"node": "/stage/light1", "parm": "light_enable", "value": 1})


def test_get_reads_the_real_parm_and_says_so(monkeypatch):
    handlers = _install(monkeypatch, {"focalLength": _TParm(50.0, name="focalLength")})
    out = handlers.SynapseHandler._handle_get_parm(None, {"node": "/stage/camera1", "parm": "focal"})
    assert out["parm"] == "focalLength" and out["value"] == 50.0
    assert out["parm_requested"] == "focal"
