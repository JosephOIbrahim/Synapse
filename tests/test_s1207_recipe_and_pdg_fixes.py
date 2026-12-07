"""s1207 leg 3: recipe node names that break a create, and the PDG rollback call.

Pure Python, no hou. Names are checked against the 22.0.400 catalogue.

* Turntable / camera recipes created the Object type ``cam`` under whatever
  parent they got; under a LOP network (/stage) that fails. They now pick
  ``camera`` + ``focalLength`` for a LOP parent and ``cam`` + ``focal`` else.
* recipe_book used SOP type ``uvtexture``; the type is ``texture``.
* The PDG rollback called ``dirtyAllTasks(remove_files=...)``; the live
  signature is ``dirtyAllTasks(self, remove_outputs)`` (deprecated for
  ``dirtyAllWorkItems``). Not yet proven live; fakes only.
"""
import json
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

import shared.bridge as b
from shared.bridge import LosslessExecutionBridge, Operation
from shared.types import AgentID
from synapse.panel.recipe_book import RECIPES
from synapse.routing.recipes import RecipeRegistry

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "rag" / "catalog" / "h22.0.400"


def _types(name):
    return json.loads((CATALOG / name).read_text(encoding="utf-8"))["types"]


def _parm_names(table, node_type):
    return {p.get("name") for p in table[node_type].get("parms") or []}


# ---- fake hou for executing recipe code ---------------------------------

class _Parm:
    def __init__(self, log, name):
        self._log, self._name = log, name

    def set(self, value):
        self._log.append(("set", self._name, value))

    def setExpression(self, expr):
        self._log.append(("expr", self._name, expr))


class _Cam:
    def __init__(self, log):
        self._log = log

    def parm(self, name):
        return _Parm(self._log, name)

    def path(self):
        return "/x/cam"


class _Category:
    def __init__(self, name):
        self._n = name

    def name(self):
        return self._n


class _Parent:
    def __init__(self, category, log):
        self._cat, self._log = category, log

    def childTypeCategory(self):
        return _Category(self._cat)

    def createNode(self, node_type, name):
        self._log.append(("create", node_type, name))
        # Mirror Houdini: Object 'cam' does not exist in a LOP network and
        # LOP 'camera' does not exist under /obj.
        valid = {"Lop": "camera", "Object": "cam"}[self._cat]
        if node_type != valid:
            raise RuntimeError("Invalid node type name: " + node_type)
        return _Cam(self._log)


def _run(code, nodes):
    log = []
    fake = types.ModuleType("hou")
    fake.node = lambda path: nodes(log).get(path)
    ns = {}
    saved = sys.modules.get("hou")
    sys.modules["hou"] = fake
    try:
        exec(code, ns)
    finally:
        if saved is None:
            sys.modules.pop("hou", None)
        else:
            sys.modules["hou"] = saved
    return log


def _code(recipe_name, params):
    recipe = next(r for r in RecipeRegistry().recipes if r.name == recipe_name)
    step = next(s for s in recipe.steps if s.action == "execute_python")
    return step.instantiate(params).payload["code"]


def _stage_only(cat):
    return lambda log: {"/stage": _Parent(cat, log)}


# ---- findings 1 and 2 ---------------------------------------------------

def test_catalogue_names_behind_the_camera_fix():
    lop = _types("Lop.json")
    obj = _types("Object.json")
    assert "focalLength" in _parm_names(lop, "camera")
    assert "cam" in obj
    assert "camera" not in obj  # why a static type cannot serve both parents


@pytest.mark.parametrize("recipe,params", [
    ("turntable_render", {"target": "/obj/geo1"}),
    ("camera_rig", {"parent": "/stage"}),
])
def test_camera_under_lop_network_uses_lop_camera(recipe, params):
    log = _run(_code(recipe, params), _stage_only("Lop"))
    created = [e for e in log if e[0] == "create"]
    assert created and created[0][1] == "camera"
    assert ("set", "focalLength", 50) in log


@pytest.mark.parametrize("recipe,params", [
    ("turntable_render", {"target": "/obj/geo1"}),
    ("camera_rig", {"parent": "/obj"}),
])
def test_camera_under_obj_keeps_cam(recipe, params):
    nodes = lambda log: {"/obj": _Parent("Object", log)}
    log = _run(_code(recipe, params), nodes)
    created = [e for e in log if e[0] == "create"]
    assert created and created[0][1] == "cam"
    assert ("set", "focal", 50) in log


def test_camera_rig_without_parent_falls_back_to_stage():
    log = _run(_code("camera_rig", {"parent": ""}), _stage_only("Lop"))
    assert [e for e in log if e[0] == "create"][0][1] == "camera"


# ---- finding 3 ----------------------------------------------------------

def test_weighted_scatter_uses_texture_sop():
    sop = _types("Sop.json")
    assert "texture" in sop and "uvtexture" not in sop
    recipe = RECIPES["sop"]["weighted_scatter"] if "sop" in RECIPES else next(
        r["weighted_scatter"] for r in RECIPES.values() if "weighted_scatter" in r)
    names = [n["type"] for n in recipe["nodes"]]
    assert "uvtexture" not in names
    assert "texture" in names
    node_names = {n["name"] for n in recipe["nodes"]}
    for src, dst, _ in recipe["connections"]:
        assert src in node_names and dst in node_names


# ---- finding 4 ----------------------------------------------------------

class _Ctx:
    def __init__(self):
        self._h = []

    def addEventHandler(self, fn, etype):
        self._h.append((fn, etype))
        return SimpleNamespace(fn=fn, etype=etype)

    def removeEventHandler(self, w):
        pass

    def cancelCook(self):
        pass


class _Top:
    """Live 22.0.400 signature: positional remove_outputs, no remove_files."""

    def __init__(self, path, new_name):
        self._path, self.ctx, self.calls = path, _Ctx(), []
        if new_name:
            self.dirtyAllWorkItems = lambda remove_outputs: self.calls.append(
                ("dirtyAllWorkItems", remove_outputs))
        self.dirtyAllTasks = lambda remove_outputs: self.calls.append(
            ("dirtyAllTasks", remove_outputs))

    def executeGraph(self):
        for fn, etype in self.ctx._h:
            if etype == "CookError":
                fn(SimpleNamespace(type="CookError", message="work item failed"))

    def getPDGGraphContext(self):
        return self.ctx


class _Hou:
    def __init__(self, top):
        self._top = top

    def node(self, path):
        return self._top if path == self._top._path else None


class _Hdef:
    def executeInMainThreadWithResult(self, fn):
        return fn()


async def _fail_cook(monkeypatch, top, **kwargs):
    mod = types.ModuleType("pdg")
    mod.EventType = SimpleNamespace(CookComplete="CookComplete", CookError="CookError")
    monkeypatch.setattr(b, "_HOU_AVAILABLE", True)
    monkeypatch.setattr(b, "hou", _Hou(top))
    monkeypatch.setattr(b, "hdefereval", _Hdef())
    monkeypatch.setattr(b, "_GATES_AVAILABLE", False)
    monkeypatch.setitem(sys.modules, "pdg", mod)
    op = Operation(
        agent_id=AgentID.CONDUCTOR,
        operation_type="cook_pdg_chain",
        summary="test cook",
        fn=lambda **k: None,
        kwargs=dict({"node_path": top._path, "cook_timeout": 5.0}, **kwargs),
    )
    return await LosslessExecutionBridge().execute_async(op)


@pytest.mark.asyncio
async def test_rollback_prefers_dirty_all_work_items(monkeypatch):
    top = _Top("/obj/topnet1", new_name=True)
    result = await _fail_cook(monkeypatch, top)
    assert top.calls == [("dirtyAllWorkItems", False)]
    assert result.integrity.delta_hash == "pdg_rolled_back"


@pytest.mark.asyncio
async def test_rollback_falls_back_to_dirty_all_tasks_positional(monkeypatch):
    top = _Top("/obj/topnet1", new_name=False)
    result = await _fail_cook(monkeypatch, top)
    assert top.calls == [("dirtyAllTasks", False)]
    assert result.integrity.delta_hash == "pdg_rolled_back"


@pytest.mark.asyncio
async def test_rollback_passes_remove_generated_files_flag(monkeypatch):
    top = _Top("/obj/topnet1", new_name=True)
    await _fail_cook(monkeypatch, top, remove_generated_files=True)
    assert top.calls == [("dirtyAllWorkItems", True)]
