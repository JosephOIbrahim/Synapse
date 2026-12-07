"""TYPEALIAS (12-06): near-miss node type names are repaired, never invented.

A local model asked to add a camera wrote 'lop_camera' or 'usd_cam'; each miss
cost a whole model round. These tests pin the fixed rewrites, the rule that a
rewrite must exist in the live category, and the three create paths that use it.
"""
import os
import sys
import types
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "python")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from synapse.core import type_alias as A  # noqa: E402
from synapse.core.errors import SynapseUserError  # noqa: E402

# A small neutral LOP registry: the names hou.nodeType(category, name) accepts.
LOP_TYPES = {"camera", "domelight", "distantlight", "sphere", "null", "sublayer"}


def _exists(name):
    return name in LOP_TYPES


@pytest.mark.parametrize("given, real", [
    ("lop_camera", "camera"),
    ("usd_cam", "camera"),
    ("cam", "camera"),
    ("lop_domelight", "domelight"),
    ("light_dome", "domelight"),
    ("usd_light_dome", "domelight"),
    ("dome_light", "domelight"),
    ("lop_distant_light", "distantlight"),
    ("lightdistant", "distantlight"),
    ("lop_distantlight", "distantlight"),
    ("LOP_Sphere", "sphere"),
])
def test_near_misses_resolve(given, real):
    assert A.resolve(given, _exists) == real


@pytest.mark.parametrize("given", [
    "geo",            # a different idea, not a spelling of one
    "lop_grid",       # rewrite target 'grid' is not in this registry
    "usdlight",       # ambiguous: which light?
    "rop_terrain",
    "",
    "camera::2.0",    # versioned names are deliberate
    "karma::light",   # namespaced names are deliberate
])
def test_no_rewrite_without_a_real_target(given):
    assert A.resolve(given, _exists) is None


def test_never_returns_the_name_itself():
    assert "camera" not in A.candidates("camera")


def test_a_raising_lookup_never_invents_a_type():
    def broken(_name):
        raise RuntimeError("registry unreadable")
    assert A.resolve("lop_camera", broken) is None


def test_note_names_both_types():
    note = A.resolution_note("lop_camera", "camera")
    assert "'lop_camera'" in note and "'camera'" in note


# -- create_node handler path ------------------------------------------------

def test_create_node_alias_helper_uses_the_parent_category(monkeypatch):
    from synapse.server import handlers_node as hn
    cat = object()
    seen = []

    def node_type(category, name):
        seen.append(category)
        return object() if name in LOP_TYPES else None

    monkeypatch.setattr(hn, "hou", SimpleNamespace(nodeType=node_type), raising=False)
    parent = SimpleNamespace(childTypeCategory=lambda: cat)
    assert hn._resolve_type_alias(parent, "lop_camera") == "camera"
    assert seen and all(c is cat for c in seen)
    assert hn._resolve_type_alias(parent, "geo") is None


# -- build_graph validation path ------------------------------------------------

class _Cat:
    def name(self):
        return "Lop"

    def nodeTypes(self):
        return {}


def test_build_graph_rewrites_near_miss_and_reports_it(monkeypatch):
    from synapse.server import handlers_solaris_graph as hsg
    monkeypatch.setattr(hsg, "hou", SimpleNamespace(
        nodeType=lambda cat, t: object() if t in LOP_TYPES else None), raising=False)
    parent = SimpleNamespace(childTypeCategory=lambda: _Cat())
    node_map = {"c": {"type": "lop_camera"}, "d": {"type": "domelight"}}
    notes = hsg._validate_node_types(parent, node_map)
    assert node_map["c"]["type"] == "camera"
    assert node_map["d"]["type"] == "domelight"
    assert len(notes) == 1 and "'lop_camera'" in notes[0]


def test_build_graph_still_rejects_what_it_cannot_repair(monkeypatch):
    from synapse.server import handlers_solaris_graph as hsg
    monkeypatch.setattr(hsg, "hou", SimpleNamespace(
        nodeType=lambda cat, t: object() if t in LOP_TYPES else None), raising=False)
    monkeypatch.setattr(hsg, "_absent_type_remediation", lambda t: None)
    parent = SimpleNamespace(childTypeCategory=lambda: _Cat())
    node_map = {"c": {"type": "lop_camera"}, "g": {"type": "rop_terrain"}}
    with pytest.raises(SynapseUserError) as ei:
        hsg._validate_node_types(parent, node_map)
    assert "rop_terrain" in str(ei.value)


# -- compose create_lop path ----------------------------------------------------

def test_compose_create_lop_repairs_near_miss(monkeypatch):
    from synapse.server import solaris_compose as sc
    h = types.SimpleNamespace()
    cat = object()
    h.lopNodeTypeCategory = lambda: cat
    h.nodeType = lambda c, name: object() if name in LOP_TYPES else None
    monkeypatch.setattr(sc, "hou", h, raising=False)
    monkeypatch.setattr(sc, "HOU_AVAILABLE", True, raising=False)
    parent = MagicMock()
    sc.create_lop(parent, "lop_camera", "cam1")
    parent.createNode.assert_called_once_with("camera", "cam1")
    with pytest.raises(sc.PhantomNodeTypeError):
        sc.create_lop(MagicMock(), "rop_terrain")


# -- create_node handler, end to end (mock hou, one undo group) -----------------

def test_create_node_handler_repairs_and_reports(monkeypatch):
    U = pytest.importorskip("test_node_undo_grouping")
    handler, hou_mock, rec = _env(monkeypatch, U)

    class _Parent(U._MockNode):
        def createNode(self, node_type, name=None):
            if node_type not in LOP_TYPES:
                raise RuntimeError("Invalid node type name")
            return super().createNode(node_type, name)

        def childTypeCategory(self):
            return "Lop"

    parent = _Parent(rec, "/stage", "stage", "stage")
    hou_mock.node = MagicMock(return_value=parent)
    hou_mock.nodeType = lambda cat, t: object() if t in LOP_TYPES else None

    result = handler._handle_create_node({"parent": "/stage", "type": "lop_camera"})
    assert result["type"] == "camera"
    assert result["type_requested"] == "lop_camera"
    assert "'lop_camera'" in result["note"]
    assert rec.groups == ["synapse_node_create"] and rec.depth == 0


def _env(monkeypatch, U):
    rec = U._UndoRecorder()
    hou_mock = types.ModuleType("hou")
    hou_mock.undos = rec
    from synapse.server import handlers_node
    monkeypatch.setattr(handlers_node, "hou", hou_mock, raising=False)
    monkeypatch.setattr(handlers_node, "HOU_AVAILABLE", True, raising=False)
    if "hdefereval" not in sys.modules:
        hde = types.ModuleType("hdefereval")
        hde.executeInMainThreadWithResult = lambda fn: fn()
        hde.executeDeferred = lambda fn: fn()
        sys.modules["hdefereval"] = hde
    handler = type("H", (handlers_node.NodeHandlerMixin,),
                   {"_get_bridge": lambda self: None, "_session_id": None})()
    return handler, hou_mock, rec
