"""Tool text that named things which were not so (5.105.7 seat run, 2026-12-09).

1. build_graph's refusal offered "the live node at /stage/key_light1" for a
   node that did not exist; the model set existing:true on it four times.
2. The delete guard said a node "existed before" the request that had made it:
   houdini_assign_material's node was never put on the request record.

Hou-free: hou is a stub, nodes are small fakes.
"""

import sys
import types

import pytest

if "hou" not in sys.modules:
    sys.modules["hou"] = types.ModuleType("hou")

from synapse.core import request_scope as rs
from synapse.core.errors import SynapseUserError
from synapse.server import handlers_solaris_graph as hsg
from synapse.server import locked_hda, main_thread


# ── build_graph: a live node is named only when it was checked ───────

class _Node:
    def __init__(self, path, parent=None):
        self._path, self._parent, self.children = path, parent, {}

    def path(self):
        return self._path

    def parent(self):
        return self._parent

    def node(self, name):
        return self.children.get(name)

    def add(self, name):
        child = _Node(self._path.rstrip("/") + "/" + name, self)
        self.children[name] = child
        return child


@pytest.fixture
def build(monkeypatch):
    """build(nodes, connections) -> the refusal text, /stage holding sphere."""
    stage, obj = _Node("/stage"), _Node("/obj")
    by_path = {n.path(): n for n in (stage, obj, stage.add("sphere"), obj.add("box"))}
    hou = types.SimpleNamespace(node=by_path.get)
    monkeypatch.setattr(hsg, "hou", hou, raising=False)
    monkeypatch.setattr(hsg, "HOU_AVAILABLE", True)
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, **kw: fn())
    monkeypatch.setattr(locked_hda, "locked_owner", lambda node: None)

    def run(nodes, connections=()):
        with pytest.raises(SynapseUserError) as err:
            hsg.SolarisGraphMixin()._handle_solaris_build_graph(
                {"parent": "/stage", "nodes": nodes, "connections": list(connections)})
        return str(err.value)
    run.hou = hou
    return run


def test_a_typeless_node_with_an_absent_path_is_told_so(build):
    text = build([{"id": "key_light", "path": "/stage/key_light1"}])
    assert "Node 'key_light' needs a node type" in text
    assert "There is no node at /stage/key_light1" in text
    assert "existing: true will not work" in text
    assert "live node at" not in text


def test_a_typeless_node_with_a_live_path_is_offered_existing(build):
    text = build([{"id": "s", "path": "/stage/sphere", "parms": {"tx": 1}}])
    assert "existing: true to reference the live node at /stage/sphere" in text
    assert "There is no node" not in text


def test_a_live_path_in_another_network_is_not_offered(build):
    """resolve_plan refuses it, so neither sentence would be true."""
    text = build([{"id": "b", "path": "/obj/box"}])
    assert "needs a node type" in text
    assert "/obj/box" not in text


def test_an_unlisted_live_source_gets_the_exact_fix():
    """build_graph reads such a wire as the live node now; a template's own check still says it."""
    _ok, errors, _ = hsg.validate_graph([{"id": "cam", "type": "camera"}], [{"from": "sphere", "to": "cam"}],
                                        None, {"sphere": True})
    text = "; ".join(errors)
    assert "unknown source id: 'sphere'" in text
    assert '{"id": "sphere", "existing": true, "name": "sphere"}' in text


def test_a_node_given_as_the_network_is_told_which_network(build):
    build.hou.node("/stage/sphere").childTypeCategory = lambda: None
    with pytest.raises(SynapseUserError) as err:
        hsg.SolarisGraphMixin()._handle_solaris_build_graph(
            {"parent": "/stage/sphere", "nodes": [{"id": "k", "type": "light"}]})
    assert "/stage/sphere is a node, not a network" in str(err.value)
    assert 'parent: "/stage"' in str(err.value) + str(getattr(err.value, "suggestion", ""))


def test_an_unlisted_absent_source_gets_no_fix(build):
    text = build([{"id": "cam", "type": "camera"}], [{"from": "cam", "to": "ghost"}])
    assert "unknown target id: 'ghost'" in text
    assert "existing" not in text


def test_a_failed_check_keeps_the_refusal_and_claims_nothing(build, monkeypatch):
    def busy(fn, **kw):
        raise RuntimeError("main thread busy")
    monkeypatch.setattr(main_thread, "run_on_main", busy)
    text = build([{"id": "k", "path": "/stage/k1"}])
    assert "Node 'k' needs a node type" in text
    assert "There is no node" not in text and "live node at" not in text
    assert "busy" not in text


def test_validate_graph_alone_claims_nothing_about_the_scene():
    _ok, errors, _ = hsg.validate_graph([{"id": "k", "path": "/stage/k1"}], [])
    assert "needs a node type" in errors[0]
    assert "/stage/k1" not in errors[0]


def test_existing_not_found_asks_for_a_type():
    """'drop existing' alone is the typeless call that fails again."""
    with pytest.raises(SynapseUserError) as err:
        hsg._resolve_existing_node(_Node("/stage"), {"id": "k", "name": "k"})
    assert "'type'" in err.value.suggestion


# ── the request record ───────────────────────────────────────────────

SEAT_ASSIGN = {  # shape of the 2026-12-09 result: the material was missing
    "node_path": "/stage/assign_matte_grey_shader",
    "prim_pattern": "/World/geo", "material_path": "/materials/matte_grey_shader",
    "material_path_verified": False,
    "material_error": "/materials/matte_grey_shader is not on the stage",
    "synapse_reported_misses": ["material_error: not on the stage"],
}


def test_assign_material_is_recorded_even_with_a_missing_material():
    paths = rs.created_paths_from_result("houdini_assign_material", SEAT_ASSIGN)
    assert paths == ["/stage/assign_matte_grey_shader"]


LIGHTS = {
    "status": "built", "parent": "/stage", "set_lights": ["set_key", "set_rim"],
    "hero_lights": ["hero_key"], "fill": "fill", "links": {"node": "light_links"},
    "display": "/stage/OUTPUT", "nodes_created": 7,
}


def test_light_by_role_records_the_nodes_it_names_only_when_built():
    read = rs.created_paths_from_result
    assert read("synapse_light_by_role", LIGHTS) == [
        "/stage/set_key", "/stage/set_rim", "/stage/hero_key", "/stage/fill",
        "/stage/light_links", "/stage/OUTPUT"]
    assert read("synapse_light_by_role", dict(LIGHTS, status="unchanged")) == []
    assert read("synapse_light_by_role", {"status": "built"}) == []


@pytest.mark.parametrize("tool,result,want", [
    ("houdini_create_textured_material",
     {"matlib_path": "/stage/m", "shader_path": "/stage/m/s", "assign_node": "/stage/a"},
     ["/stage/m", "/stage/m/s", "/stage/a"]),
    ("houdini_create_usd_prim", {"created_node": "/stage/p", "cook_error": "x"}, ["/stage/p"]),
    ("houdini_modify_usd_prim", {"created_node": "/stage/p"}, ["/stage/p"]),
    ("houdini_set_usd_attribute", {"created_node": "/stage/p"}, ["/stage/p"]),
    ("houdini_reference_usd", {"node": "/stage/ref"}, ["/stage/ref"]),
    ("houdini_configure_light_linking", {"node": "/stage/ll"}, ["/stage/ll"]),
    ("cops_create_node", {"path": "/obj/c/n"}, ["/obj/c/n"]),
    ("cops_create_network", {"network_path": "/obj/c"}, ["/obj/c"]),
])
def test_other_tools_that_always_create(tool, result, want):
    assert rs.created_paths_from_result(tool, result) == want


@pytest.mark.parametrize("tool,result", [
    # reused, edited or only planned: never on the record
    ("synapse_solaris_build_graph",
     {"nodes_created": [], "nodes_reused": [{"id": "a", "path": "/stage/a"}]}),
    ("synapse_solaris_build_graph",
     {"status": "preview", "dry_run": True, "nodes_created": [{"id": "a", "path": "/stage/a"}]}),
    ("houdini_connect_nodes", {"source": "/stage/a", "target": "/stage/b"}),
    ("houdini_set_parm", {"node": "/stage/a", "path": "/stage/a"}),
    ("houdini_layout_network", {"path": "/stage", "node": "/stage"}),
    ("cops_set_opencl", {"node": "/obj/c/n"}),
])
def test_reused_edited_or_planned_nodes_are_never_recorded(tool, result):
    assert rs.created_paths_from_result(tool, result) == []


# ── the delete refusal ───────────────────────────────────────────────

def test_the_refusal_says_only_what_the_record_knows(monkeypatch):
    from synapse.panel import worker_policy as wp
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_MODE", raising=False)
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_ALLOWLIST", raising=False)
    scope = rs.RequestScope("t")
    ok, why = wp.is_tool_allowed_for_worker(
        "houdini_delete_node", request_scope=scope, tool_input={"node": "/stage/x"})
    assert not ok and "existed before" not in why
    assert "/stage/x is not on this request's record of created nodes" in why
    assert "Nothing was deleted" in why
    ok, why = wp.is_tool_allowed_for_worker(
        "houdini_delete_node", request_scope=scope,
        tool_input={"nodes": ["/stage/x", "/stage/y"]})
    assert not ok and "existed before" not in why


def test_the_handler_refusal_says_the_same():
    from synapse.server.handlers_node import _check_request_scope
    scope = rs.begin("t")
    try:
        with pytest.raises(SynapseUserError) as err:
            _check_request_scope({rs.SCOPE_ARG: scope.token}, _Node("/stage/x"), "delete")
    finally:
        rs.end(scope)
    assert "not on this request's record of created nodes" in str(err.value)
