"""S1207 leg 2: Karma render settings SYNAPSE reports as applied really land.

Pins three things against the in-repo live catalogue
(rag/catalog/h22.0.400/{Driver,Lop}.json; the 22.0.429 catalogue was checked
by hand and lists the same names):

1. every parm the advanced-Karma map writes exists on all four Karma surfaces
   (karma ROP, karma LOP, karmarendersettings, karmarenderproperties);
2. every requested advanced setting is either applied or reported missed --
   none is dropped -- and the denoiser gets a menu token, not 1/0;
3. render_progressively no longer writes the Mantra-era pixelsamples /
   vm_samplesx, and an override the ROP lacks is named on the pass.

The fake nodes answer parm() ONLY for names the catalogue lists, so a phantom
parm name reads as absent exactly as it would on the live build.
"""

import json
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

if "hou" not in sys.modules:
    _hou = types.ModuleType("hou")
    _hou.node = MagicMock()
    _hou.frame = MagicMock(return_value=24.0)
    _hou.text = MagicMock()
    _hou.text.expandString = MagicMock(return_value="/tmp/houdini_temp")
    _hou.undos = MagicMock()
    sys.modules["hou"] = _hou
elif not hasattr(sys.modules["hou"], "undos"):
    sys.modules["hou"].undos = MagicMock()

if "hdefereval" not in sys.modules:
    sys.modules["hdefereval"] = types.ModuleType("hdefereval")
if not hasattr(sys.modules["hdefereval"], "executeDeferred"):
    sys.modules["hdefereval"].executeDeferred = lambda fn: fn()

import pkgbootstrap  # noqa: E402  (tests/ is on sys.path under pytest)

_REPO = Path(__file__).resolve().parent.parent
_ROOT = _REPO / "python" / "synapse"
for _name, _path in [
    ("synapse", _ROOT),
    ("synapse.core", _ROOT / "core"),
    ("synapse.server", _ROOT / "server"),
    ("synapse.session", _ROOT / "session"),
]:
    pkgbootstrap.ensure_package(_name, _path)
for _name, _path in [
    ("synapse.core.protocol", _ROOT / "core" / "protocol.py"),
    ("synapse.core.aliases", _ROOT / "core" / "aliases.py"),
    ("synapse.server.handlers", _ROOT / "server" / "handlers.py"),
]:
    pkgbootstrap.load_module(_name, _path)

handlers_mod = sys.modules["synapse.server.handlers"]
if not hasattr(handlers_mod.hou, "undos"):
    handlers_mod.hou.undos = MagicMock()

render_mod = sys.modules["synapse.server.handlers_render"]
RenderHandlerMixin = render_mod.RenderHandlerMixin

_CATALOG = _REPO / "rag" / "catalog" / "h22.0.400"
_KARMA_SURFACES = (
    ("Driver", "karma"),
    ("Lop", "karma"),
    ("Lop", "karmarendersettings"),
    ("Lop", "karmarenderproperties"),
)


def _catalog_parms(category, type_name):
    data = json.loads((_CATALOG / (category + ".json")).read_text(encoding="utf-8"))
    return {p["name"]: p for p in data["types"][type_name]["parms"]}


@pytest.fixture(scope="module")
def surfaces():
    return {key: _catalog_parms(*key) for key in _KARMA_SURFACES}


class _Parm:
    def __init__(self, name):
        self.name = name
        self.sets = []

    def set(self, value):
        self.sets.append(value)


class _CatalogNode:
    """parm(name) answers only for names the live catalogue lists."""

    def __init__(self, parm_names, path="/out/karma1"):
        self._known = set(parm_names)
        self._parms = {}
        self._path = path

    def parm(self, name):
        if name not in self._known:
            return None
        return self._parms.setdefault(name, _Parm(name))

    def path(self):
        return self._path

    def written(self):
        return {n: p.sets[-1] for n, p in self._parms.items() if p.sets}


# Every setting the advanced-Karma surface accepts, with a valid value.
_ALL_SETTINGS = {
    "path_samples": 12,
    "pixel_samples": 9,
    "roughness_clamp": 0.2,
    "enable_caustics": True,
    "volume_samples": 4,
    "sample_distribution": "uniform",
    "max_ray_depth": 8,
    "diffuse_limit": 3,
    "specular_limit": 5,
    "sss_limit": 2,
    "color_limit": 10.0,
    "indirect_clamp": 4.0,
    "enable_denoiser": True,
    "adaptive_threshold": 0.01,
    "min_samples": 2,
    "bucket_size": 16,
    "motion_blur": True,
    "shutter_open": -0.25,
    "shutter_close": 0.25,
    "xform_motionsamples": 3,
    "geo_motionsamples": 2,
    "light_culling_threshold": 0.1,
    "variance_threshold": 0.005,
}

# The six settings with no parm on any Karma render-settings surface.
_NOT_APPLICABLE = {
    "volume_samples", "sample_distribution", "max_ray_depth",
    "shutter_open", "shutter_close", "light_culling_threshold",
}


def test_every_mapped_parm_exists_on_every_karma_surface(surfaces):
    for setting, candidates in render_mod._KARMA_PARM_MAP.items():
        for parm_name in candidates:
            for key, parms in surfaces.items():
                assert parm_name in parms, (
                    "%s -> %r is not a parm on %s/%s" % (setting, parm_name, *key)
                )


def test_no_two_settings_write_the_same_parm():
    seen = {}
    for setting, candidates in render_mod._KARMA_PARM_MAP.items():
        for parm_name in candidates:
            assert parm_name not in seen, (
                "%s and %s both write %s" % (seen.get(parm_name), setting, parm_name)
            )
            seen[parm_name] = setting


@pytest.mark.parametrize("surface", _KARMA_SURFACES)
def test_every_requested_setting_is_applied_or_reported(surfaces, surface):
    node = _CatalogNode(surfaces[surface])
    outcome = RenderHandlerMixin._apply_karma_advanced_settings(node, dict(_ALL_SETTINGS))
    applied, missed = outcome["applied"], outcome["missed"]

    assert set(applied) | set(missed) == set(_ALL_SETTINGS)
    assert not set(applied) & set(missed)
    assert set(missed) == _NOT_APPLICABLE
    # 17 settings land on real parms on every Karma surface.
    assert len(applied) == len(_ALL_SETTINGS) - len(_NOT_APPLICABLE) == 17

    written = node.written()
    assert written["reflectionlimit"] == 5.0
    assert written["causticsenable"] == 1
    assert written["enablemblur"] == 1
    assert written["oracle_minsamples"] == 2
    assert written["xformsamples"] == 3
    assert written["geosamples"] == 2
    assert written["colorlimitindirect"] == 4.0
    assert written["varianceaa_thresh"] == 0.01
    assert written["oracle_variance"] == 0.005
    # Fractional bounce limits are legal (Float parms) and kept.
    assert written["diffuselimit"] == 3.0


def test_denoiser_gets_a_menu_token_not_a_toggle(surfaces):
    menu = surfaces[("Lop", "karmarendersettings")]["denoiser"]["menu_tokens"]
    for value, token in ((True, "oidn"), (False, "off"), ("optix", "optix"),
                         ("OIDN", "oidn")):
        node = _CatalogNode(surfaces[("Driver", "karma")])
        outcome = RenderHandlerMixin._apply_karma_advanced_settings(
            node, {"enable_denoiser": value})
        assert node.written() == {"denoiser": token}
        assert token in menu
        assert outcome["applied"] == {"enable_denoiser": token}


def test_unknown_or_invalid_values_are_reported_not_dropped(surfaces):
    node = _CatalogNode(surfaces[("Driver", "karma")])
    outcome = RenderHandlerMixin._apply_karma_advanced_settings(node, {
        "enable_denoiser": "neural",      # not a menu token
        "path_samples": "lots",           # not an int
        "warp_speed": 9,                  # not a setting at all
    })
    assert outcome["applied"] == {}
    assert set(outcome["missed"]) == {"enable_denoiser", "path_samples", "warp_speed"}
    assert node.written() == {}


def test_a_node_without_the_parm_reports_it(surfaces):
    # usdrender ROP is not a Karma settings surface: the parms are absent.
    usdrender = _catalog_parms("Driver", "usdrender")
    node = _CatalogNode(usdrender, path="/out/usdrender1")
    outcome = RenderHandlerMixin._apply_karma_advanced_settings(
        node, {"specular_limit": 4, "motion_blur": True})
    assert outcome["applied"] == {}
    assert set(outcome["missed"]) == {"specular_limit", "motion_blur"}
    assert "reflectionlimit" in outcome["missed"]["specular_limit"]


# ---------------------------------------------------------------------------
# render_settings handler: misses surface in the tool result
# ---------------------------------------------------------------------------

class _HandlerNode(_CatalogNode):
    def parms(self):
        return []

    def type(self):
        return types.SimpleNamespace(name=lambda: "karma")


def test_render_settings_result_names_every_miss(monkeypatch, surfaces):
    node = _HandlerNode(surfaces[("Driver", "karma")])
    monkeypatch.setattr(render_mod, "HOU_AVAILABLE", True, raising=False)
    monkeypatch.setattr(render_mod.hou, "node", lambda p: node, raising=False)
    monkeypatch.setattr(render_mod, "_detect_karma_engine", lambda n, t: "karma_cpu")
    h = handlers_mod.SynapseHandler()
    h._bridge = MagicMock()

    result = h._handle_render_settings({
        "node": "/out/karma1",
        "settings": {"pathtracedsamples": 8, "vm_samplesx": 8},
        "advanced_karma": {"specular_limit": 4, "shutter_open": 0.0},
    })

    assert result["overrides_missed"] == ["vm_samplesx"]
    assert result["settings"]["_karma_advanced_applied"] == {"specular_limit": 4.0}
    assert set(result["karma_advanced_missed"]) == {"shutter_open"}
    assert node.written() == {"pathtracedsamples": 8, "reflectionlimit": 4.0}


# ---------------------------------------------------------------------------
# render_progressively: Karma sample parm only; misses named on the pass
# ---------------------------------------------------------------------------

def _progressive_handler(settings_result):
    h = handlers_mod.SynapseHandler()
    h._bridge = MagicMock()
    h._handle_get_stage_info = MagicMock(return_value={"cameras": ["/cameras/cam1"]})
    h._handle_render = MagicMock(return_value={"image_path": "/tmp/render.exr"})
    h._handle_validate_frame = MagicMock(return_value={"valid": True})
    h._handle_render_settings = MagicMock(return_value=settings_result)
    return h


def test_progressive_writes_only_parms_karma_has(surfaces):
    h = _progressive_handler({})
    h._handle_render_progressively({"rop_path": "/out/karma1"})
    assert h._handle_render_settings.call_args_list
    rop_parms = surfaces[("Driver", "karma")]
    for call in h._handle_render_settings.call_args_list:
        written = call.args[0]["settings"]
        assert "pixelsamples" not in written
        assert "vm_samplesx" not in written
        assert "pathtracedsamples" in written
        for name in written:
            assert name in rop_parms, "%r is not a karma ROP parm" % name


def test_progressive_pass_names_overrides_the_rop_lacks():
    h = _progressive_handler({"settings": {}, "overrides_missed": ["pathtracedsamples"]})
    result = h._handle_render_progressively({"rop_path": "/out/usdrender1"})
    assert result["passes"]
    for p in result["passes"]:
        assert p["settings_missed"] == ["pathtracedsamples"]
