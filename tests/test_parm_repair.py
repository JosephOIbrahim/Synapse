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


# -- 12-08 follow-ups: USD attribute names, ranked not-found hints ------------

@pytest.mark.parametrize("given", ["inputs:intensity", "inputs:Intensity", "light:inputs:intensity"])
def test_a_usd_attribute_name_resolves_to_its_encoded_parm(given):
    assert res(given, LIGHT2) == INT


def test_a_namespaced_name_never_invents_a_parm():
    assert res("inputs:shaping:cone:angle", LIGHT2) is None
    assert res("inputs:", LIGHT2) is None


@pytest.mark.parametrize("given,first", [
    ("inputs:intensity", INT), ("light_intensity", INT), ("intensty", INT),
    ("lighttyp", "lighttype"), ("focal", "focalLength"),
])
def test_similar_ranks_the_real_parm_first(given, first):
    names = sorted(LIGHT2 | {"focalLength", "xn__inputsexposure_vya"})
    got = R.similar(given, names, ALIASES)
    assert got and got[0] == first


@pytest.mark.parametrize("given", ["inputs:intensity", "intensity_x", "lighttyp", "exposurex"])
def test_similar_never_offers_a_short_name_on_a_substring(given):
    assert not {"tx", "ty", "tz"} & set(R.similar(given, sorted(LIGHT2), ALIASES))


def test_similar_is_empty_for_nothing_alike():
    assert R.similar("zzzz", sorted(LIGHT2), ALIASES) == []
    assert R.similar("intensity", [], ALIASES) == []


class _LabelParm:
    def __init__(self, name, label):
        self._name, self._label = name, label

    def name(self):
        return self._name

    def parmTemplate(self):
        return SimpleNamespace(label=lambda: self._label)


def test_the_not_found_hint_names_the_encoded_parm_with_its_label():
    from synapse.server.handler_helpers import _suggest_parms
    parms = {n: _LabelParm(n, lbl) for n, lbl in
             [("tx", "Translate"), ("ty", "Translate"), (INT, "Intensity"), ("lighttype", "Light Type")]}
    node = SimpleNamespace(parms=lambda: list(parms.values()), parm=lambda n: parms.get(n))
    hint = _suggest_parms(node, "inputs:intensity")
    assert "%s (Intensity)" % INT in hint
    assert "ty" not in hint.replace(INT, "").replace("Intensity", "").split("Similar parameters:")[1].split(", ")


# -- 2026-12-08 batch A/B, task 7: light color channels and energy names --------
COL = "xn__inputscolor_zta"
SHADOW = "xn__inputsshadowcolor_r3ag"
CALIASES = dict(ALIASES, color=COL, light_color=COL)
LIGHT_RGB = LIGHT2 | {COL + c for c in "rgb"} | {SHADOW + c for c in "rgb"}
LIGHT_123 = LIGHT2 | {COL + c for c in "123"} | {SHADOW + c for c in "123"}


def cres(name, parms, value=0.5):
    return R.resolve(name, lambda c: c in parms, CALIASES, menus, value, True)


@pytest.mark.parametrize("given,channel", [
    ("lightcolorr", 0), ("light_colorr", 0), ("lightcolorg", 1), ("light_color_b", 2),
    ("colorr", 0), ("colour_green", 1), ("lightlight_colorb", 2), ("Light Color Red", 0),
])
def test_a_color_channel_guess_resolves_to_the_light_color(given, channel):
    assert cres(given, LIGHT_RGB) == COL + "rgb"[channel]
    assert cres(given, LIGHT_123) == COL + "123"[channel]


@pytest.mark.parametrize("given", ["lightcolorx", "lightcoloralpha", "shadowcolorr", "lightcolors"])
def test_other_color_like_names_do_not_resolve(given):
    assert cres(given, LIGHT_RGB) is None


def test_a_channel_guess_never_lands_on_shadow_color():
    only_shadow = LIGHT2 | {SHADOW + c for c in "rgb"}
    assert cres("lightcolorr", only_shadow) is None


@pytest.mark.parametrize("given", ["lightenergymultiplier", "light_energy_multiplier", "energy",
                                   "lightenergy", "energy_multiplier", "intensity_multiplier"])
def test_an_energy_name_resolves_to_intensity_never_exposure(given):
    with_exposure = LIGHT2 | {"xn__inputsexposure_vya"}
    assert cres(given, with_exposure) == INT


def test_an_energy_name_resolves_to_an_obj_light_intensity():
    assert cres("lightenergymultiplier", {"light_intensity", "light_exposure"}) == "light_intensity"


@pytest.mark.parametrize("given", ["lightcolorr", "light_colorr"])
def test_similar_offers_the_light_color_before_shadow_color(given):
    hint = R.similar(given, sorted(LIGHT_RGB), CALIASES)
    assert hint[0] == COL + "r"
    assert all(h.startswith(COL) for h in hint[:1])
    assert hint.index(COL + "r") < min((hint.index(s) for s in hint if s.startswith(SHADOW)),
                                       default=len(hint))


def test_similar_offers_intensity_for_an_energy_name():
    assert R.similar("lightenergymultiplier", sorted(LIGHT2), CALIASES)[0] == INT


# -- 2026-12-09 crux review: names the repair must not cut down --------------------
def test_a_nested_usd_name_never_lands_on_the_light_color():
    # inputs:shadow:color is the shadow color; cut to 'color' it would black out the light.
    assert cres("inputs:shadow:color", LIGHT_RGB | {COL, SHADOW}) is None
    assert cres("light:inputs:shadow:color", LIGHT_RGB | {COL, SHADOW}) is None


def test_another_namespace_keeps_its_meaning():
    assert cres("primvars:color", LIGHT_RGB | {COL}) is None
    assert cres("inputs:color", LIGHT_RGB | {COL}) == COL


@pytest.mark.parametrize("given", ["lights", "light_s", "lightr", "lightp", "lighttx", "light_t"])
def test_a_light_prefix_never_leaves_a_transform_name(given):
    obj = {"s", "r", "p", "t", "tx", "sx", "light_intensity"}
    assert cres(given, obj) is None


def test_energy_never_lands_on_exposure_with_the_real_alias_table():
    from synapse.core.aliases import USD_PARM_ALIASES
    have = {USD_PARM_ALIASES["intensity"], USD_PARM_ALIASES["exposure"]}
    for given in ("energy", "lightenergymultiplier", "intensity_multiplier"):
        got = R.resolve(given, lambda c: c in have, dict(USD_PARM_ALIASES))
        assert got == USD_PARM_ALIASES["intensity"], given


@pytest.mark.parametrize("given", ["inputs:s", "light:s", "inputs:tx", "light:tx", "light:t", "light:r"])
def test_a_namespace_never_leaves_a_transform_name(given):
    assert cres(given, {"s", "r", "t", "tx", "sx", "light_intensity"}) is None


@pytest.mark.parametrize("given", ["Inputs:Intensity", "LIGHT:INPUTS:intensity", "light:intensity"])
def test_the_light_namespaces_are_dropped_in_any_case(given):
    assert res(given, LIGHT2) == INT


def test_a_repaired_write_reads_a_menu_parm_but_not_a_plain_one(monkeypatch):
    # hou.Parm.menuItems raises on a parm with no menu; the menu check reads
    # only the template, so a repaired write onto a plain parm still lands.
    from synapse.server.handler_helpers import _menu_tokens

    class _Raising:
        def menuItems(self):
            raise RuntimeError("OperationFailed: parm has no menu")

        def parmTemplate(self):
            return SimpleNamespace()

    assert _menu_tokens(SimpleNamespace(parm=lambda n: _Raising()), "intensity") is None


@pytest.mark.parametrize("given", ["inputs:fov", "light:fov", "lightfov", "light_fov"])
def test_three_letters_left_is_enough(given):
    assert cres(given, {"fov"}) == "fov"


def test_a_numbered_color_tuple_is_named_from_one():
    # Houdini's Base1 naming: color1/color2/color3, never color0.
    assert cres("lightcolorg", LIGHT2 | {COL + c for c in "123"}) == COL + "2"
    assert cres("lightcolorr", LIGHT2 | {COL + c for c in "123"}) == COL + "1"
    assert cres("lightcolorb", LIGHT2 | {COL + c for c in "123"}) == COL + "3"


@pytest.mark.parametrize("given", ["lightscale", "light_scale", "inputs:scale", "light:scale",
                                   "lightshear", "inputs:twist", "lightdisplay", "light_pos",
                                   "light_lookat", "lightpivot", "lightpre_xform",
                                   "inputs:pre_xform"])
def test_a_prefix_never_leaves_a_transform_or_display_parm(given):
    obj = {"scale", "shear", "twist", "display", "pos", "lookat", "pivot", "pre_xform",
           "prexform", "light_intensity"}
    assert cres(given, obj) is None


def test_a_menu_index_past_the_last_entry_is_refused():
    assert res("lightlight_type", LIGHT2, value=len(LIGHTTYPE) - 1) == "lighttype"
    assert res("lightlight_type", LIGHT2, value=len(LIGHTTYPE)) is None
    assert res("lightlight_type", LIGHT2, value=-1) is None
