"""Tests for the Solaris compose tools (solaris_compose_tools.py).

These tools are hou-orchestration -- the meaningful gate is the LIVE [REAL]
verification on H21.0.671 (recorded per-mile in the commit history). This is a
thin CI net: import + the department-order invariant + the no-hou guard.

A minimal hou stub is installed in sys.modules so the package import chain
doesn't ImportError under CI (no Houdini). Monkeypatch rebinds auto-restore.
"""

import sys
import types
from pathlib import Path

import pytest

if "hou" not in sys.modules:
    sys.modules["hou"] = types.ModuleType("hou")

from synapse.server import solaris_compose_tools as t  # noqa: E402
from synapse.server import solaris_compose as sc  # noqa: E402


def test_department_order_render_strongest_first():
    # Conceptual strongest-first; the sublayer LOP is filled weakest-first
    # (verified: sublayer LOP composes filepathN as strongest).
    assert t.DEPARTMENT_LAYERS_STRONGEST_FIRST == [
        "render", "fx", "lighting", "animation", "layout",
    ]


def test_build_requires_hou(monkeypatch):
    monkeypatch.setattr(t, "HOU_AVAILABLE", False, raising=False)
    with pytest.raises(sc.ComposeError):
        t.build_karma_xpu_shot(object(), shot="x")


def test_the_request_is_not_written_into_the_shot(monkeypatch):
    """The reason goes into the USD, so it is fixed text and not what the artist typed."""
    from unittest.mock import MagicMock
    from synapse.mcp._tool_registry import TOOL_DEFS
    from synapse.server import handlers_solaris_compose as h, main_thread
    schema = next(d[4] for d in TOOL_DEFS if d[0] == "synapse_solaris_shotsetup_karma_xpu")
    assert "reason" not in schema["properties"]

    built = MagicMock(return_value={})
    monkeypatch.setattr(h, "HOU_AVAILABLE", True)
    monkeypatch.setattr(h, "hou", MagicMock())
    monkeypatch.setattr(h._sc, "resolve_stage", lambda path: path)
    monkeypatch.setattr(h._tools, "build_karma_xpu_shot", built)
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, **kw: fn())
    mixin = next(v for k, v in vars(h).items() if k.endswith("Mixin"))
    mixin()._handle_solaris_shotsetup_karma_xpu(
        {"shot": "sh010", "resolution": [64, 64], "reason": "For acme_launch"})
    built.assert_called_once()
    assert "acme_launch" not in str(built.mock_calls)


def test_set_helper_skips_locked(monkeypatch):
    from unittest.mock import MagicMock
    monkeypatch.setattr(t, "HOU_AVAILABLE", True, raising=False)
    node = MagicMock()
    locked = MagicMock()
    locked.isLocked.return_value = True
    node.parm.return_value = locked
    assert t._set(node, "resolution2", 1920) is False  # locked -> skipped
    locked.set.assert_not_called()


def test_set_helper_missing_parm():
    from unittest.mock import MagicMock
    node = MagicMock()
    node.parm.return_value = None
    assert t._set(node, "no_such_parm", 1) is False


# -- Mile 3: matlib_bind target expansion + guards --------------------------

class _FakePrim:
    def __init__(self, path, type_name="Mesh"):
        self._path = path
        self._type = type_name

    def GetPath(self):
        return self._path

    def GetTypeName(self):
        return self._type

    def IsValid(self):
        return True


class _FakeStage:
    def __init__(self, prims):
        self._prims = {p._path: p for p in prims}

    def Traverse(self):
        return list(self._prims.values())

    def GetPrimAtPath(self, p):
        return self._prims.get(p)


def test_expand_targets_exact():
    st = _FakeStage([_FakePrim("/geo/a"), _FakePrim("/geo/b")])
    assert t._expand_targets(st, "/geo/a") == ["/geo/a"]


def test_expand_targets_missing_exact_returns_empty():
    st = _FakeStage([_FakePrim("/geo/a")])
    assert t._expand_targets(st, "/nope") == []


def test_expand_targets_glob():
    st = _FakeStage([_FakePrim("/geo/a"), _FakePrim("/geo/b"), _FakePrim("/other/c")])
    assert sorted(t._expand_targets(st, "/geo/*")) == ["/geo/a", "/geo/b"]


def test_expand_targets_type_expression():
    st = _FakeStage([_FakePrim("/geo/a", "Mesh"), _FakePrim("/lights/l", "SphereLight")])
    assert t._expand_targets(st, "//Mesh") == ["/geo/a"]


def test_bind_material_requires_hou(monkeypatch):
    monkeypatch.setattr(t, "HOU_AVAILABLE", False, raising=False)
    with pytest.raises(sc.ComposeError):
        t.bind_material(object(), "/materials/m", "/geo/x")


def test_ensure_mtlx_material_requires_hou(monkeypatch):
    monkeypatch.setattr(t, "HOU_AVAILABLE", False, raising=False)
    with pytest.raises(sc.ComposeError):
        t.ensure_mtlx_material(object(), "m")


# -- Mile 4: assess_render_ready clause logic (real in-memory USD; skips w/o pxr) --

def _build_render_stage(tmp_path, *, with_rs=True, camera=True, bind_mesh=True,
                        product=True, product_dir=None, aov=True, engine="xpu",
                        osl=False, volume=False):
    pytest.importorskip("pxr")
    from pxr import Usd, UsdShade, UsdRender, Sdf
    s = Usd.Stage.CreateInMemory()
    s.DefinePrim("/cam", "Camera")
    mesh = s.DefinePrim("/geo/m", "Mesh")
    mat = UsdShade.Material.Define(s, "/mats/red")
    if bind_mesh:
        UsdShade.MaterialBindingAPI.Apply(mesh).Bind(mat)
    if osl:
        UsdShade.Shader.Define(s, "/mats/red/osl_surf").CreateIdAttr("osl_oslsurface")
    if volume:
        s.DefinePrim("/vol", "Volume")
    if with_rs:
        rs = s.DefinePrim("/Render/rs", "RenderSettings")
        if camera:
            UsdRender.Settings(rs).CreateCameraRel().SetTargets(["/cam"])
        if engine:
            rs.CreateAttribute("karma:engine", Sdf.ValueTypeNames.Token).Set(engine)
        if product:
            rp = s.DefinePrim("/Render/Products/beauty", "RenderProduct")
            pdir = product_dir if product_dir is not None else str(tmp_path)
            UsdRender.Product(rp).CreateProductNameAttr(pdir + "/out.exr")
        if aov:
            s.DefinePrim("/Render/rs/beauty", "RenderVar")
    return s


def test_render_ready_good(tmp_path):
    rep = t._assess_stage(_build_render_stage(tmp_path))
    assert rep["ready"] is True, rep
    assert all(v in ("pass", "n/a") for v in rep["clauses"].values()), rep["clauses"]


def test_render_ready_missing_rendersettings(tmp_path):
    rep = t._assess_stage(_build_render_stage(tmp_path, with_rs=False))
    assert rep["ready"] is False
    assert rep["clauses"]["rendersettings"] == "fail"
    assert rep["clauses"]["camera"] == "fail"


def test_render_ready_unresolved_camera(tmp_path):
    rep = t._assess_stage(_build_render_stage(tmp_path, camera=False))
    assert rep["clauses"]["camera"] == "fail"


def test_render_ready_unbound_mesh(tmp_path):
    rep = t._assess_stage(_build_render_stage(tmp_path, bind_mesh=False))
    assert rep["clauses"]["materials_bound"] == "fail"
    assert "/geo/m" in rep["details"]["materials_bound"]["unbound"]


def test_render_ready_bad_product_dir(tmp_path):
    rep = t._assess_stage(_build_render_stage(tmp_path, product_dir="/no/such/synapse/dir"))
    assert rep["clauses"]["output_path"] == "fail"


@pytest.mark.parametrize("on_settings", [False, True])
def test_a_picture_path_with_a_frame_in_it_is_a_path(tmp_path, on_settings):
    """Karma writes it as one value a frame. Read without a frame it is empty, and the shot was said to have none."""
    Sdf = pytest.importorskip("pxr.Sdf")
    stage = _build_render_stage(tmp_path)
    product = next(p for p in stage.Traverse() if p.GetTypeName() == "RenderProduct")
    path = str(tmp_path / "beauty.0001.exr")
    if on_settings:
        settings = next(p for p in stage.Traverse() if p.GetTypeName() == "RenderSettings")
        product.GetAttribute("productName").Clear()
        settings.CreateAttribute("productName", Sdf.ValueTypeNames.Token).Set(path, 1)
    else:
        product.GetAttribute("productName").Clear()
        product.GetAttribute("productName").Set(path, 1)
    rep = t._assess_stage(stage)
    assert rep["clauses"]["output_path"] == "pass" and rep["details"]["product_paths"] == [path]


def test_render_ready_no_aovs(tmp_path):
    rep = t._assess_stage(_build_render_stage(tmp_path, aov=False))
    assert rep["clauses"]["aovs"] == "fail"


def test_render_ready_xpu_osl_incompatible(tmp_path):
    rep = t._assess_stage(_build_render_stage(tmp_path, engine="xpu", osl=True))
    assert rep["clauses"]["xpu_compatible"] == "fail"


def test_render_ready_cpu_skips_xpu_check(tmp_path):
    rep = t._assess_stage(_build_render_stage(tmp_path, engine="cpu", osl=True))
    assert rep["clauses"]["xpu_compatible"] == "n/a"



# -- bp5: explicit-path recipe keys; existing legacy assertions unchanged --

def _recipe_ready_stage(tmp_path):
    stage = _build_render_stage(tmp_path, engine="cpu")
    from pxr import UsdRender
    settings = UsdRender.Settings(stage.GetPrimAtPath("/Render/rs"))
    settings.CreateProductsRel().SetTargets(["/Render/Products/beauty"])
    product = UsdRender.Product(stage.GetPrimAtPath("/Render/Products/beauty"))
    product.CreateOrderedVarsRel().SetTargets(["/Render/rs/beauty"])
    var = UsdRender.Var(stage.GetPrimAtPath("/Render/rs/beauty"))
    var.CreateSourceNameAttr().Set("C")
    var.CreateDataTypeAttr().Set("color3f")
    stage.DefinePrim("/lights/key", "RectLight")
    stage.DefinePrim("/lights/dome", "DomeLight")
    return stage


def _recipe_branch():
    edge = {"src_id": "settings", "src_output": 0, "dst_id": "render", "dst_input": 0}
    return {"expected": [edge], "observed": [dict(edge)], "complete": True}


def test_recipe_assessor_explicit_path_lights_products_and_branch(tmp_path):
    stage = _recipe_ready_stage(tmp_path)
    report = t._assess_stage(stage, render_settings_path="/Render/rs", render_input_branch=_recipe_branch())
    assert report["ready"], report
    assert report["details"]["render_settings_path"] == "/Render/rs"
    assert report["details"]["camera_targets"] == ["/cam"]
    assert report["details"]["two_authored_lights"]["count"] == 2
    assert report["clauses"]["products_authored"] == "pass"
    assert report["clauses"]["render_input_branch"] == "pass"


def test_recipe_assessor_missing_named_settings_does_not_use_first(tmp_path):
    report = t._assess_stage(_recipe_ready_stage(tmp_path),
                             render_settings_path="/Render/not_there", render_input_branch=_recipe_branch())
    assert report["clauses"]["rendersettings"] == "fail"
    assert report["clauses"]["camera"] == "fail"
    assert report["clauses"]["products_authored"] == "fail"


def test_recipe_assessor_t7_camera_valid_but_render_branch_removed(tmp_path):
    branch = _recipe_branch()
    branch["observed"] = []
    report = t._assess_stage(_recipe_ready_stage(tmp_path),
                             render_settings_path="/Render/rs", render_input_branch=branch)
    assert report["clauses"]["camera"] == "pass"
    assert report["clauses"]["render_input_branch"] == "fail"
    assert not report["ready"]


def test_recipe_assessor_second_settings_does_not_borrow_products(tmp_path):
    pytest.importorskip("pxr")
    from pxr import UsdRender
    stage = _recipe_ready_stage(tmp_path)
    second = stage.DefinePrim("/Render/second", "RenderSettings")
    UsdRender.Settings(second).CreateCameraRel().SetTargets(["/cam"])
    report = t._assess_stage(stage, render_settings_path="/Render/second", render_input_branch=_recipe_branch())
    assert report["clauses"]["camera"] == "pass"
    assert report["clauses"]["products_authored"] == "fail"
    assert report["clauses"]["aovs"] == "fail"
    assert report["clauses"]["output_path"] == "fail"


def test_recipe_assessor_one_authored_light_fails(tmp_path):
    stage = _recipe_ready_stage(tmp_path)
    stage.GetPrimAtPath("/lights/dome").SetActive(False)
    report = t._assess_stage(stage, render_settings_path="/Render/rs", render_input_branch=_recipe_branch())
    assert report["clauses"]["two_authored_lights"] == "fail"
    assert report["details"]["two_authored_lights"]["count"] == 1


def test_recipe_assessor_unlinked_or_unauthored_var_fails(tmp_path):
    stage = _recipe_ready_stage(tmp_path)
    stage.GetPrimAtPath("/Render/rs/beauty").GetAttribute("sourceName").Clear()
    report = t._assess_stage(stage, render_settings_path="/Render/rs", render_input_branch=_recipe_branch())
    assert report["clauses"]["products_authored"] == "fail"


def test_recipe_assessor_truncation_cannot_pass(tmp_path):
    report = t._assess_stage(_recipe_ready_stage(tmp_path), max_prims=1,
                             render_settings_path="/Render/rs", render_input_branch=_recipe_branch())
    assert report["clauses"]["traversal_complete"] == "fail"


def test_recipe_assessor_explicit_empty_path_is_not_legacy_mode(tmp_path):
    report = t._assess_stage(_recipe_ready_stage(tmp_path), render_settings_path="",
                             render_input_branch=_recipe_branch())
    assert report["clauses"]["rendersettings"] == "fail"


# -- R-027: failed parm writes are reported, and 'created' means the layer
#    stack + engine actually landed ------------------------------------------
#
# The defect: build_karma_xpu_shot discarded every _set() return except
# engine_set, so a locked/absent num_files left the sublayer LOP on its default
# count while the receipt still reported all five department layers wired and
# status 'created'. These fakes make each write land or fail per parm.

class _FakeType:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name


class _FakeParm:
    def __init__(self, name):
        self.name = name
        self.locked = False
        self.reject = False
        self.sets = []

    def isLocked(self):
        return self.locked

    def set(self, value):
        if self.reject:
            raise RuntimeError("parm rejected: %s" % self.name)
        self.sets.append(value)

    def pressButton(self):
        self.sets.append("pressed")


class _FakeNode:
    def __init__(self, type_name, name):
        self._type = _FakeType(type_name)
        self._name = name
        self._parms = {}

    def path(self):
        return "/stage/" + self._name

    def type(self):
        return self._type

    def parm(self, name):
        if name not in self._parms:
            self._parms[name] = _FakeParm(name)
        return self._parms[name]

    def setGenericFlag(self, *args):
        pass

    def layoutChildren(self):
        pass


def _compose_env(monkeypatch, tmp_path, locked=(), rejected=()):
    """Plant the compose tier's headless deps; return {node name: fake node}.

    ``locked``/``rejected`` hold (node type, parm name) pairs -- matching nodes
    are born with that parm locked or raising on set().
    """
    class _FakeSdfLayer:
        @staticmethod
        def CreateNew(fp):
            Path(fp).write_text("#usda 1.0\n")
            return types.SimpleNamespace(Save=lambda: None)

    fake_pxr = types.ModuleType("pxr")
    fake_pxr.Sdf = types.SimpleNamespace(Layer=_FakeSdfLayer)
    monkeypatch.setitem(sys.modules, "pxr", fake_pxr)

    nodes = {}

    def _mk(type_name, name):
        node = _FakeNode(type_name, name)
        for tn, pn in locked:
            if tn == type_name:
                node.parm(pn).locked = True
        for tn, pn in rejected:
            if tn == type_name:
                node.parm(pn).reject = True
        nodes[name] = node
        return node

    monkeypatch.setattr(t, "sc", types.SimpleNamespace(
        create_lop=lambda stage, type_name, name: _mk(type_name, name),
        make_pythonscript_lop=lambda stage, name, code: _mk("pythonscript", name),
        wire=lambda node, src, input_index=0: None,
        read_stage=lambda node: None,
        composition_errors=lambda stage: [],
        ComposeError=sc.ComposeError,
    ))
    monkeypatch.setattr(t, "HOU_AVAILABLE", True, raising=False)
    monkeypatch.setattr(
        t, "hou",
        types.SimpleNamespace(expandString=lambda s: s.replace("$HIP", str(tmp_path))),
    )
    return nodes


def _run_build(monkeypatch, tmp_path, **env):
    _compose_env(monkeypatch, tmp_path, **env)
    stage = types.SimpleNamespace(layoutChildren=lambda: None)
    return t.build_karma_xpu_shot(
        stage, shot="r027", layer_dir=tmp_path.as_posix(), verify=False
    )


def test_locked_num_files_is_reported_and_downgrades_status(tmp_path, monkeypatch):
    """The finding's probe: a locked num_files must not read as 'created'."""
    result = _run_build(monkeypatch, tmp_path, locked={("sublayer", "num_files")})
    assert result["status"] == "partial"
    assert "sublayer.num_files" in result["parms_missed"]
    assert "num_files" in result["critical_parms_missed"]
    # The build still attempted the whole stack -- it reported, it did not abort.
    assert len(result["department_parm_paths"]) == 5


def test_locked_filepath_is_reported_and_downgrades_status(tmp_path, monkeypatch):
    result = _run_build(monkeypatch, tmp_path, locked={("sublayer", "filepath3")})
    assert result["status"] == "partial"
    assert "sublayer.filepath3" in result["parms_missed"]
    assert "filepath3" in result["critical_parms_missed"]


def test_locked_engine_is_reported_and_downgrades_status(tmp_path, monkeypatch):
    result = _run_build(monkeypatch, tmp_path, locked={("karmarendersettings", "engine")})
    assert result["status"] == "partial"
    assert result["engine_set"] is False
    assert "karmarendersettings.engine" in result["parms_missed"]
    assert "engine" in result["critical_parms_missed"]


def test_rejected_critical_set_is_reported(tmp_path, monkeypatch):
    """A parm that exists and is unlocked but raises on set() is a miss too."""
    result = _run_build(monkeypatch, tmp_path, rejected={("sublayer", "filepath1")})
    assert result["status"] == "partial"
    assert "sublayer.filepath1" in result["parms_missed"]
    assert "filepath1" in result["critical_parms_missed"]


def test_noncritical_miss_is_reported_but_keeps_created(tmp_path, monkeypatch):
    """Every failed write is named; only num_files/filepathN/engine gate status."""
    result = _run_build(
        monkeypatch, tmp_path, locked={("karmarendersettings", "picture")}
    )
    assert result["status"] == "created"
    assert result["parms_missed"] == ["karmarendersettings.picture"]
    assert result["critical_parms_missed"] == []


def test_all_parms_landing_claims_created_with_empty_misses(tmp_path, monkeypatch):
    """Positive control: an empty parms_missed is the claim every write landed."""
    result = _run_build(monkeypatch, tmp_path)
    assert result["status"] == "created"
    assert result["parms_missed"] == []
    assert result["critical_parms_missed"] == []


def test_the_resolution_menu_is_pressed_before_the_height_is_set(tmp_path, monkeypatch):
    """Houdini keeps the height locked to the camera until the menu's callback runs."""
    nodes = _compose_env(monkeypatch, tmp_path)
    order = []

    class Parm(_FakeParm):
        def set(self, value):
            order.append((self.name, value))

        def pressButton(self):
            order.append((self.name, "pressed"))

    make = t.sc.create_lop
    monkeypatch.setattr(t.sc, "create_lop", lambda stage, kind, name: _with_parms(make(stage, kind, name), Parm))
    t.build_karma_xpu_shot(types.SimpleNamespace(layoutChildren=lambda: None), shot="r027",
                           layer_dir=tmp_path.as_posix(), resolution=(1080, 1920), verify=False)
    assert nodes
    steps = [step for step in order if step[0].startswith(("res_", "resolution"))]
    assert steps == [("res_mode", "manual"), ("res_mode", "pressed"),
                     ("resolutionx", 1080), ("resolutiony", 1920)]


def _with_parms(node, kind):
    node.parm = lambda name: node._parms.setdefault(name, kind(name))
    return node


# ---------------------------------------------------------------------------
# S1207 leg 2 -- real parm names, checked against the live catalogue
# (rag/catalog/h22.0.400/Lop.json; 22.0.429 lists the same names).
# ---------------------------------------------------------------------------

import json  # noqa: E402
import re  # noqa: E402

_LOP_CATALOG = Path(__file__).resolve().parent.parent / "rag" / "catalog" / "h22.0.400" / "Lop.json"


def _lop_parm_names(type_name):
    """Catalogue parm names, plus x/y/z/w and r/g/b/a component names for
    tuple parms (hou names tuple components with those suffixes)."""
    data = json.loads(_LOP_CATALOG.read_text(encoding="utf-8"))
    names = []
    for p in data["types"][type_name]["parms"]:
        names.append(p["name"])
        n = p.get("num_components") or 1
        if n > 1:
            for scheme in ("xyzw", "rgba"):
                names.extend(p["name"] + c for c in scheme[:n])
    return names


def _lop_parm(type_name, parm_name):
    data = json.loads(_LOP_CATALOG.read_text(encoding="utf-8"))
    for p in data["types"][type_name]["parms"]:
        if p["name"] == parm_name:
            return p
    raise KeyError(parm_name)


def _catalog_has(type_name, parm_name):
    """True when ``parm_name`` is a real instance of a catalogue parm
    (multiparm templates use '#' for the instance number)."""
    for name in _lop_parm_names(type_name):
        pat = "^" + re.escape(name).replace("\\#", "[0-9]+") + "$"
        if re.match(pat, parm_name):
            return True
    return False


def test_karma_shot_writes_exr_to_picture_not_checkpoint(tmp_path, monkeypatch):
    """productName on karmarendersettings is the Checkpoint File parm; the
    output image parm is picture."""
    assert _lop_parm("karmarendersettings", "picture")["label"] == "Output Picture"
    assert _lop_parm("karmarendersettings", "productName")["label"] == "Checkpoint File"
    nodes = _compose_env(monkeypatch, tmp_path)
    stage = types.SimpleNamespace(layoutChildren=lambda: None)
    result = t.build_karma_xpu_shot(stage, shot="s1", layer_dir=tmp_path.as_posix(), verify=False)
    krs = nodes["s1_karma_xpu"]
    assert krs.parm("picture").sets == ["$HIP/render/s1.$F4.exr"]
    assert krs.parm("productName").sets == []  # checkpoint path left alone
    for pname, parm in krs._parms.items():
        if parm.sets:
            assert _catalog_has("karmarendersettings", pname), pname
    assert result["parms_missed"] == []


def _bind_env(monkeypatch, locked=()):
    """Headless deps for bind_material; returns {node name: fake node}."""
    nodes = {}

    def _mk(type_name, name):
        node = _FakeNode(type_name, name)
        for pn in locked:
            node.parm(pn).locked = True
        nodes[name] = node
        return node

    bound = types.SimpleNamespace(
        GetPath=lambda: "/materials/m",
        GetPrim=lambda: types.SimpleNamespace(IsValid=lambda: True),
        __bool__=lambda self=None: True,
    )

    class _Binding:
        def __init__(self, prim):
            pass

        def ComputeBoundMaterial(self):
            return (bound, None)

    fake_pxr = types.ModuleType("pxr")
    fake_pxr.UsdShade = types.SimpleNamespace(MaterialBindingAPI=_Binding)
    monkeypatch.setitem(sys.modules, "pxr", fake_pxr)
    stage = types.SimpleNamespace(GetPrimAtPath=lambda p: object())
    monkeypatch.setattr(t, "sc", types.SimpleNamespace(
        create_lop=lambda st, type_name, name: _mk(type_name, name),
        wire=lambda node, src, input_index=0: None,
        read_stage=lambda node: stage,
        ComposeError=sc.ComposeError,
    ))
    monkeypatch.setattr(t, "_expand_targets", lambda st, pat, limit=100000: [pat])
    monkeypatch.setattr(t, "HOU_AVAILABLE", True, raising=False)
    return nodes


def _bind(strength, **env):
    stage_node = types.SimpleNamespace(children=lambda: [], displayNode=lambda: None)
    return t.bind_material(stage_node, "/materials/m", ["/geo/a", "/geo/b"],
                           input_node=object(), strength=strength)


def test_bind_strength_writes_bindstrength_menu(monkeypatch):
    menu = _lop_parm("assignmaterial", "bindstrength#")["menu_tokens"]
    assert "weak" in menu
    nodes = _bind_env(monkeypatch)
    result = _bind("Weak")
    assign = nodes["synapse_bind"]
    assert assign.parm("bindstrength1").sets == ["weak"]
    assert assign.parm("bindstrength2").sets == ["weak"]
    assert "strength1" not in assign._parms  # the phantom is never touched
    for pname, parm in assign._parms.items():
        if parm.sets:
            assert _catalog_has("assignmaterial", pname), pname
    assert result["parms_missed"] == []
    assert "strength_rejected" not in result


def test_bind_strength_miss_is_reported(monkeypatch):
    _bind_env(monkeypatch, locked=("bindstrength1",))
    result = _bind("strong")
    assert result["parms_missed"] == ["assignmaterial.bindstrength1"]


def test_bind_strength_outside_menu_is_rejected_not_written(monkeypatch):
    nodes = _bind_env(monkeypatch)
    result = _bind(0.5)
    assign = nodes["synapse_bind"]
    assert not any(n.startswith("bindstrength") for n in assign._parms)
    assert "0.5" in result["strength_rejected"]
    # An empty parms_missed claims every write landed -- this one did not.
    assert result["parms_missed"] == ["assignmaterial.bindstrength"]


def test_bind_without_strength_leaves_the_menu_alone(monkeypatch):
    nodes = _bind_env(monkeypatch)
    result = _bind(None)
    assert not any("strength" in n for n in nodes["synapse_bind"]._parms)
    assert result["parms_missed"] == []
    assert "strength_rejected" not in result
