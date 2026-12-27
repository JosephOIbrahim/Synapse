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
    # LOP names in a LOP network: the LOP prefixes may be stripped here.
    assert A.resolve(given, _exists, category="Lop") == real


@pytest.mark.parametrize("given", [
    "geo",            # a different idea, not a spelling of one
    "lop_grid",       # rewrite target 'grid' is not in this registry
    "usdlight",       # ambiguous: which light?
    "rop_terrain",
    "",
    "karma::light",   # namespaced names are deliberate
    "labs::thing::1.0",
])
def test_no_rewrite_without_a_real_target(given):
    assert A.resolve(given, _exists, category="Lop") is None


@pytest.mark.parametrize("given, category, real", [
    ("lop/camera", "Lop", "camera"),
    ("LOP/Camera", "Lop", "camera"),
    ("lop/cam", "Lop", "camera"),
    ("vop/shader::2.0", "Vop", "shader::2.0"),
    ("vop/shader::9.0", "Vop", "shader"),
    ("vop/pack::shader", "Vop", "pack::shader"),
    ("sop/sphere", "Lop", None),        # another network's node stays refused
    ("obj/merge", "Sop", None),
    ("lop/camera", "", None),           # network unknown: nothing is stripped
    ("/stage/camera", "Lop", None),     # a path is not a type
    ("lop/a/camera", "Lop", None),
    ("lop/", "Lop", None),
])
def test_the_lookups_own_spelling_resolves(given, category, real):
    names = {"camera", "sphere", "merge", "shader", "shader::2.0", "pack::shader"}
    assert A.resolve(given, names.__contains__, category=category) == real


def test_a_python_node_is_still_seen_behind_the_slash():
    from synapse.panel.worker_policy import is_python_node_type
    assert is_python_node_type("lop/pythonscript")
    assert is_python_node_type("lop/python_script")


def test_never_returns_the_name_itself():
    assert "camera" not in A.candidates("camera")


def test_a_raising_lookup_never_invents_a_type():
    def broken(_name):
        raise RuntimeError("registry unreadable")
    assert A.resolve("lop_camera", broken, category="Lop") is None


def test_note_names_both_types():
    note = A.resolution_note("lop_camera", "camera")
    assert "'lop_camera'" in note and "'camera'" in note


# -- create_node handler path ------------------------------------------------

def test_create_node_alias_helper_uses_the_parent_category(monkeypatch):
    from synapse.server import handlers_node as hn
    cat = SimpleNamespace(name=lambda: "Lop")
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


# -- 12-07: versions, 'lop:' prefix, Lop-only renames, fixed hints -------------

# Neutral Lop registry with the primitive and light types the renames and
# hints point at.
LOP_TYPES_2 = LOP_TYPES | {"cube", "plane", "light", "sopcreate", "reference",
                           "loadlayer"}


def _exists2(name):
    return name in LOP_TYPES_2


@pytest.mark.parametrize("given, real", [
    ("camera::2.0", "camera"),       # that version does not exist
    ("cam::2.0", "camera"),
    ("lop_cam::2.0", "camera"),
    ("lop:cam::2.0", "camera"),
    ("lop:camera", "camera"),
    ("lop::null", "null"),
    ("lop_sphere::2.0", "sphere"),
    ("domelight::9.0", "domelight"),
    ("box", "cube"),
    ("lop_box", "cube"),
    ("grid", "plane"),
    ("lop_grid", "plane"),
])
def test_lop_rewrites_resolve(given, real):
    assert A.resolve(given, _exists2, category="Lop") == real


@pytest.mark.parametrize("given", [
    "geo",                # ambiguous: needs a choice, not a rename
    "rect",               # needs a lighttype parm to be right
    "rectlight",
    "karma::light::2.0",  # namespaced stays deliberate
    "geo+box",
])
def test_lop_never_guesses(given):
    assert A.resolve(given, _exists2, category="Lop") is None


@pytest.mark.parametrize("category", [None, "Sop", "Obj", "Vop"])
def test_renames_are_lop_only(category):
    assert A.resolve("box", _exists2, category=category) is None
    assert A.resolve("grid", _exists2, category=category) is None


def test_category_object_is_read_by_name():
    class Cat:
        def name(self):
            return "Lop"
    assert A.resolve("box", _exists2, category=Cat()) == "cube"

    class Broken:
        def name(self):
            raise RuntimeError("gone")
    assert A.resolve("box", _exists2, category=Broken()) is None


@pytest.mark.parametrize("given, needle", [
    ("geo", "'sopcreate'"),
    ("lop_geo", "'sopcreate'"),
    ("geo::2.0", "'sopcreate'"),
    ("stagein", "'reference'"),
    ("rop_terrain", "'sopcreate'"),
    ("rect", "'UsdLuxRectLight'"),
    ("rect_light", "'UsdLuxRectLight'"),
    ("light_rect", "'UsdLuxRectLight'"),
    ("lop_rectlight", "'UsdLuxRectLight'"),
    ("arealight", "'UsdLuxRectLight'"),
    ("spherelight", "'UsdLuxSphereLight'"),
    ("hlight", "'point'"),
    ("envlight", "'domelight'"),
    ("lop_ambientlight", "'domelight'"),
])
def test_no_such_lop_type_hint(given, needle):
    hint = A.no_such_type_hint(given, "Lop")
    assert hint.startswith("'%s' is not a LOP type." % given)
    assert needle in hint


@pytest.mark.parametrize("given, category", [
    ("geo", "Obj"),          # geo is a real OBJ type
    ("geo", None),
    ("camera", "Lop"),       # not in the table
    ("usdprimlite", "Lop"),
    ("", "Lop"),
])
def test_no_hint_outside_lop_or_table(given, category):
    assert A.no_such_type_hint(given, category) is None


def test_every_named_lop_type_is_in_the_catalogue():
    """Every rename target, and every type or lighttype token a hint names,
    exists in the 22.0.400 LOP catalogue."""
    import json
    import re
    path = os.path.join(_ROOT, "rag", "catalog", "h22.0.400", "Lop.json")
    if not os.path.exists(path):
        pytest.skip("22.0.400 LOP catalogue not in this checkout")
    with open(path, encoding="utf-8") as fh:
        types_ = json.load(fh)["types"]
    tokens = set()
    for p in types_["light"]["parms"]:
        if p.get("name") == "lighttype":
            tokens = set(p.get("menu_tokens") or [])
    assert tokens, "light LOP has no lighttype menu"
    for target in A._LOP_SYNONYMS.values():
        assert target in types_, target
    for key, advice in A._LOP_NO_SUCH_TYPE.items():
        assert key not in types_, key  # the table only answers real misses
        for quoted in re.findall(r"'([^']+)'", advice):
            assert quoted in types_ or quoted in tokens, (key, quoted)


def test_create_node_description_pairs_each_example_with_its_context():
    """A bare "e.g. 'geo'" was copied into /stage; each example names its
    network now."""
    from synapse.mcp._tool_registry import TOOL_JSON
    props = TOOL_JSON["houdini_create_node"]["inputSchema"]["properties"]
    text = props["type"]["description"]
    assert "'camera' in /stage" in text and "'geo' in /obj" in text
    assert "/stage" in props["parent"]["description"]


# -- the hint on the create_node and build_graph paths --------------------------

class _NamedCat:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name

    def nodeTypes(self):
        return {}


def test_create_node_hint_is_fixed_for_lop(monkeypatch):
    from synapse.server import handlers_node as hn
    parent = SimpleNamespace(childTypeCategory=lambda: _NamedCat("Lop"))
    hint = hn._invalid_type_hint(parent, "geo")
    assert hint and "'sopcreate'" in hint


def test_create_node_hint_is_untouched_outside_lop(monkeypatch):
    from synapse.server import handlers_node as hn
    parent = SimpleNamespace(childTypeCategory=lambda: _NamedCat("Sop"))
    # Empty catalogue: the live hint is None, and the Lop table must not fire.
    assert hn._invalid_type_hint(parent, "geo") is None


def test_create_node_handler_answers_geo_on_stage_with_the_fixed_hint(monkeypatch):
    U = pytest.importorskip("test_node_undo_grouping")
    handler, hou_mock, rec = _env(monkeypatch, U)

    class _Parent(U._MockNode):
        def createNode(self, node_type, name=None):
            if node_type not in LOP_TYPES_2:
                raise RuntimeError("Invalid node type name")
            return super().createNode(node_type, name)

        def childTypeCategory(self):
            return _NamedCat("Lop")

    parent = _Parent(rec, "/stage", "stage", "stage")
    hou_mock.node = MagicMock(return_value=parent)
    hou_mock.nodeType = lambda cat, t: object() if t in LOP_TYPES_2 else None

    with pytest.raises(ValueError) as ei:
        handler._handle_create_node({"parent": "/stage", "type": "geo"})
    assert "'geo' is not a LOP type" in str(ei.value)
    assert "'sopcreate'" in str(ei.value)

    result = handler._handle_create_node({"parent": "/stage", "type": "box"})
    assert result["type"] == "cube" and result["type_requested"] == "box"


def test_build_graph_rejects_rect_with_the_fixed_hint(monkeypatch):
    from synapse.server import handlers_solaris_graph as hsg
    monkeypatch.setattr(hsg, "hou", SimpleNamespace(
        nodeType=lambda cat, t: object() if t in LOP_TYPES_2 else None), raising=False)
    monkeypatch.setattr(hsg, "_absent_type_remediation", lambda t: None)
    parent = SimpleNamespace(childTypeCategory=lambda: _Cat())
    node_map = {"k": {"type": "rect"}, "g": {"type": "grid"}}
    with pytest.raises(SynapseUserError) as ei:
        hsg._validate_node_types(parent, node_map)
    assert "'UsdLuxRectLight'" in str(ei.value)
    assert node_map["g"]["type"] == "plane"


# -- a prefix is stripped only in its own context (12-08 crux review) ----------
#
# The 5.105.4 crux review found that a prefix naming ANOTHER context was
# stripped too, which created a different node than the one meant: in a SOP
# network 'obj_merge' became 'merge' although 'object_merge' exists. Before the
# repair existed, those names got the closest-types hint (which lists both), so
# the model could pick. These cases are checked against the 22.0.400 catalogue,
# where every wrong target below is a real type in that network.

def _catalogue_types(category):
    import json
    path = os.path.join(_ROOT, "rag", "catalog", "h22.0.400", category + ".json")
    if not os.path.exists(path):
        pytest.skip("22.0.400 catalogue not in this checkout")
    with open(path, encoding="utf-8") as fh:
        return set(json.load(fh)["types"])


@pytest.mark.parametrize("category, given, wrong", [
    ("Sop", "obj_merge", "merge"),       # meant object_merge
    ("Sop", "usd_file", "file"),         # meant usdimport / usdexport
    ("Sop", "usd_material", "material"),
    ("Sop", "top_partition", "partition"),
    ("Sop", "lop_box", "box"),
    ("Dop", "cop_noise", "noise"),
    ("Cop", "lop_light", "light"),
    ("Cop", "usd_light", "light"),
    ("Lop", "sop_sphere", "sphere"),
    ("Object", "sop_null", "null"),
])
def test_a_prefix_from_another_context_is_never_stripped(category, given, wrong):
    types_ = _catalogue_types(category)
    assert wrong in types_, "the case must be a real wrong target in %s" % category
    assert wrong not in A.candidates(given, category)
    assert A.resolve(given, lambda n: n in types_, category=category) is None


@pytest.mark.parametrize("category, given, real", [
    ("Sop", "sop_merge", "merge"),
    ("Sop", "SOP_Box", "box"),
    ("Object", "obj_geo", "geo"),
    ("Lop", "usd_camera", "camera"),
    ("Lop", "solaris_sphere", "sphere"),
    ("Lop", "lop:camera", "camera"),
    ("Dop", "houdini_noise", "noise"),   # names no context: stripped anywhere
    ("Cop", "cop_blur", "blur"),         # Copernicus
    ("Cop2", "cop_blur", "blur"),        # the old compositor
    ("Top", "top_wedge", "wedge"),
])
def test_a_prefix_from_its_own_context_is_stripped(category, given, real):
    types_ = _catalogue_types(category)
    assert A.resolve(given, lambda n: n in types_, category=category) == real


@pytest.mark.parametrize("given", ["lop_camera", "usd_cam", "sop_box", "obj_geo"])
def test_without_a_category_no_context_prefix_is_stripped(given):
    everything = LOP_TYPES | {"box", "geo"}
    assert A.resolve(given, lambda n: n in everything) is None
    assert A.resolve("houdini_camera", lambda n: n in everything) == "camera"


def test_every_prefix_names_its_contexts():
    # A new prefix must say where it may be stripped; None only for the one
    # that names no context.
    assert A._PREFIX_CATEGORIES == {
        "lop_": ("Lop",), "usd_": ("Lop",), "solaris_": ("Lop",),
        "sop_": ("Sop",), "obj_": ("Object",), "cop_": ("Cop", "Cop2"),
        "top_": ("Top",), "houdini_": None,
    }


@pytest.mark.parametrize("given, needle", [
    ("obj_geo", "'sopcreate'"),
    ("sop_geo", "'sopcreate'"),
    ("obj_envlight", "'domelight'"),
    ("obj_hlight", "'point'"),
    ("sop_stagein", "'reference'"),
    ("top_rectlight", "UsdLuxRectLight"),
])
def test_the_lop_hint_still_strips_every_prefix(given, needle):
    # The hint path creates nothing, so a prefix from another context is
    # stripped there as before: an OBJ or SOP name typed in /stage gets the
    # fixed sentence, not the closest-types list.
    hint = A.no_such_type_hint(given, "Lop")
    assert hint is not None and needle in hint


def test_create_node_handler_cross_context_prefix_gets_the_hint(monkeypatch):
    """End to end in a SOP network: 'obj_merge' is refused with the closest
    real types, never created as 'merge'."""
    U = pytest.importorskip("test_node_undo_grouping")
    handler, hou_mock, rec = _env(monkeypatch, U)
    sop_types = {"merge", "object_merge", "box"}
    created = []

    class _Parent(U._MockNode):
        def createNode(self, node_type, name=None):
            if node_type not in sop_types:
                raise RuntimeError("Invalid node type name")
            created.append(node_type)
            return super().createNode(node_type, name)

        def childTypeCategory(self):
            return _NamedCat("Sop")

    parent = _Parent(rec, "/obj/geo1", "geo1", "geo")
    hou_mock.node = MagicMock(return_value=parent)
    hou_mock.nodeType = lambda cat, t: object() if t in sop_types else None
    from synapse.server import handlers_node as hn
    monkeypatch.setattr(hn, "_invalid_type_hint",
                        lambda p, t: "closest real types: merge, object_merge")

    with pytest.raises(ValueError) as ei:
        handler._handle_create_node({"parent": "/obj/geo1", "type": "obj_merge"})
    # The hint text itself is stubbed here; the real check is that no node
    # was created and the refusal carries the hint.
    assert "closest real types" in str(ei.value)
    assert created == []


# -- review gaps: pins the crux review's mutants B1 and G1 survived ------------

def test_create_node_repair_keeps_the_callers_node_name(monkeypatch):
    U = pytest.importorskip("test_node_undo_grouping")
    handler, hou_mock, rec = _env(monkeypatch, U)
    calls = []

    class _Parent(U._MockNode):
        def createNode(self, node_type, name=None):
            calls.append((node_type, name))
            if node_type not in LOP_TYPES:
                raise RuntimeError("Invalid node type name")
            return super().createNode(node_type, name)

        def childTypeCategory(self):
            return _NamedCat("Lop")

    parent = _Parent(rec, "/stage", "stage", "stage")
    hou_mock.node = MagicMock(return_value=parent)
    hou_mock.nodeType = lambda cat, t: object() if t in LOP_TYPES else None

    result = handler._handle_create_node(
        {"parent": "/stage", "type": "lop_camera", "name": "shotcam"})
    assert calls == [("lop_camera", "shotcam"), ("camera", "shotcam")]
    assert result["type"] == "camera"
    assert result["name"] == "shotcam"


def test_system_prompt_tells_the_model_to_call_only_its_tools():
    from synapse.panel.system_prompt import build_system_prompt
    prompt = build_system_prompt({})
    assert "Call only tools that are in your tool list." in prompt
