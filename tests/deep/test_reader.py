"""The scene reads open what they can, and say what they could not read."""
import json

import pytest

from synapse.panel.model_reply import REPLY_BUDGET_CHARS, budget_value
from synapse.server import deep_look, deep_path, introspection, scene_report


@pytest.fixture
def hou(scene, monkeypatch):
    monkeypatch.setattr(introspection, "hou", scene.hou)
    return scene


def _tool(scene, parent, name="tool", kind="studio::tool::1.0", error=None, warning=None,
          inner=None, delayed=True):
    """A locked asset, delayed by default, with one node inside."""
    def build(asset):
        deep = scene.node(asset, "null", "deep")
        if error:
            scene.set_error(deep, error)
        if warning:
            scene.set_warning(deep, warning)
        if inner:
            inner(asset)
    return scene.asset(parent, name, kind, build, delayed=delayed)


def _refuse(monkeypatch):
    monkeypatch.setattr(deep_path.walk, "children", lambda node, hou=None: [])


def _report(scene):
    return scene_report.gather(scene.hou.node("/"), introspection._node_issues, {"name": "a.hip"})


def paths(result):
    return [i["path"] for i in result["issues"]]


# -- unloaded assets ----------------------------------------------------------

def test_an_unloaded_asset_is_opened_and_read(hou):
    tool = _tool(hou, hou.geo(), error="broken")
    hou.set_error(tool, "asset failed")
    result = introspection.inspect_scene()
    assert tool.path() + "/deep" in paths(result)
    assert not deep_path.is_closed(tool)


def test_find_opens_past_the_ordinary_limit(hou):
    g = hou.geo()
    for n in range(12):
        _tool(hou, g, "t%d" % n)
    assert introspection.inspect_scene(find="deep")["found_note"].startswith("12 nodes match")


def test_past_the_limit_the_rest_are_named_first_and_nothing_says_every_level(hou):
    g = hou.geo()
    for n in range(400):
        _tool(hou, g, "t%d" % n)
    result = introspection.inspect_scene(max_depth=9)
    note = result["search_note"]
    assert note.startswith("Not read: ") and "391 more of this type not opened" in note
    assert "every level" not in note and result["complete"] is False
    assert len(hou.syncs) == deep_path.OPEN_LIMIT


def test_an_asset_that_refuses_to_open_is_not_read_as_empty(hou, monkeypatch):
    tool = _tool(hou, hou.geo(), error="broken")
    _refuse(monkeypatch)
    result = introspection.inspect_scene(max_depth=9, find="deep")
    assert tool.path() in result["search_note"] and "could not be opened" in result["search_note"]
    assert "every level" not in result["search_note"] and result["complete"] is False
    assert "in what was read" in result["found_note"]


def test_an_asset_inside_an_asset_is_opened_too(hou):
    g = hou.geo()

    def nest(asset):
        _tool(hou, asset, "within", "studio::within::1.0", error="far down")
    tool = _tool(hou, g, inner=nest)
    hou.set_error(tool, "asset failed")
    assert tool.path() + "/within/deep" in paths(introspection.inspect_scene())


def test_what_the_artist_can_edit_is_read_before_anything_is_opened(hou, monkeypatch):
    g = hou.geo()
    _tool(hou, g)
    sub = hou.node(hou.node(g, "subnet", "a"), "subnet", "b")
    hou.node(sub, "null", "mine")
    order = []
    real = introspection._node_issues
    monkeypatch.setattr(introspection, "_node_issues",
                        lambda node: order.append((node.name(), len(hou.syncs))) or real(node))
    introspection.inspect_scene(max_depth=1)
    assert ("mine", 0) in order and ("deep", 1) in order


def test_a_root_and_a_path_inside_an_unloaded_asset_resolve(hou):
    tool = _tool(hou, hou.geo())
    assert introspection.inspect_node_detail(tool.path() + "/deep")["name"] == "deep"
    other = _tool(hou, hou.geo(), "other", "studio::other::1.0")
    tree = introspection.inspect_scene(root=other.path() + "/deep")
    assert tree["network_tree"][0]["name"] == "deep"
    with pytest.raises(ValueError, match="Couldn't find nope inside %s" % tool.path()):
        introspection.inspect_node_detail(tool.path() + "/nope")


def test_a_path_into_an_asset_that_will_not_open_says_why(hou, monkeypatch):
    tool = _tool(hou, hou.geo())
    _refuse(monkeypatch)
    with pytest.raises(ValueError, match="could not be opened"):
        introspection.inspect_scene(root=tool.path() + "/deep")


# -- what is inside a locked asset --------------------------------------------

def test_a_warning_inside_an_asset_that_reports_trouble_is_named(hou):
    tool = _tool(hou, hou.geo(), warning="odd input", delayed=False)
    hou.set_warning(tool, "asset warns")
    assert tool.path() + "/deep" in paths(introspection.inspect_scene())


def test_a_warning_inside_a_quiet_asset_is_counted(hou):
    _tool(hou, hou.geo(), warning="odd input", delayed=False)
    result = introspection.inspect_scene()
    assert result["issues"] == []
    assert "1 nodes inside locked assets have warnings the assets do not report" in result["search_note"]


# -- a read that fails --------------------------------------------------------

def _raising(node):
    def errors():
        raise RuntimeError("no")
    node.__dict__["errors"] = errors
    return node


def test_errors_that_cannot_be_read_are_not_no_errors(hou):
    bad = _raising(hou.node(hou.geo(), "null", "shy"))
    assert introspection._node_issues(bad)["not_read"]
    result = introspection.inspect_scene()
    assert bad.path() in result["search_note"] and result["complete"] is False
    assert "every level" not in result["search_note"]
    report = _report(hou)
    assert scene_report.headline(report).startswith("No problems found in what was read")
    assert bad.path() in scene_report.headline(report)


# -- shader networks ----------------------------------------------------------

def _materials(scene):
    lib = scene.node("/stage", "materiallibrary", "mats")
    mat = scene.node(lib, "subnet", "gold")
    std = scene.node(mat, "mtlxstandard_surface", "std")
    out = scene.node(mat, "subnetconnector", "surface_output", connectorkind="output")
    sub = scene.node(mat, "subnet", "layers")
    img = scene.node(sub, "mtlximage", "tex", file="/nowhere/gone.exr")
    end = scene.node(sub, "suboutput", "suboutput1")
    with scene.building():
        out.setInput(0, std)
        end.setInput(0, img)
        std.setInput(0, sub)
    return lib, mat


def test_a_nested_shader_fault_is_found_from_the_material_and_the_library(hou):
    lib, mat = _materials(hou)
    for asked in (mat, lib):
        info = introspection.inspect_node_detail(asked.path())
        assert any("layers/tex: no file on disk" in line for line in info["shader_checks"])
        assert "found no fault" not in info.get("shader_note", "")


def test_a_shader_network_that_was_not_read_is_never_called_faultless(hou, monkeypatch):
    lib = hou.node("/stage", "materiallibrary", "mats")

    def build(asset):
        hou.node(asset, "mtlxstandard_surface", "std")
    closed = hou.node(lib, "subnet", "gold")
    std = hou.node(closed, "mtlxstandard_surface", "std")
    out = hou.node(closed, "subnetconnector", "surface_output", connectorkind="output")
    with hou.building():
        out.setInput(0, std)
    real = type(closed).children

    def children(node):
        if node.path() == closed.path():
            raise RuntimeError("no")
        return real(node)
    monkeypatch.setattr(type(closed), "children", children)
    info = introspection.inspect_node_detail(lib.path())
    assert closed.path() in info["shader_note"]
    assert "found no fault" not in info["shader_note"]


# -- what is inside, on inspect_node ------------------------------------------

def test_a_container_says_what_is_inside(hou):
    g = hou.geo()
    sub = hou.node(g, "subnet", "grp")
    for n in range(11):
        hou.node(sub, "null", "n%d" % n)
    hou.node(hou.node(sub, "subnet", "more"), "box", "box1")
    _tool(hou, sub)
    info = introspection.inspect_node_detail(sub.path(), compact=True)
    inside = info["inside"]
    assert (inside["nodes"], inside["below"], inside["closed"]) == (13, 14, 1)
    assert len(inside["first"]) == 8 and inside["first"][0] == "n0 (null)"
    assert info["parent"] == g.path()
    assert len(hou.syncs) == 0
    seen = budget_value(info, "synapse_inspect_node")
    assert seen["inside"]["nodes"] == 13 and seen["parent"] == g.path()
    assert len(json.dumps(seen)) <= REPLY_BUDGET_CHARS


def test_a_container_that_will_not_open_does_not_say_it_is_empty(hou, monkeypatch):
    tool = _tool(hou, hou.geo())
    _refuse(monkeypatch)
    inside = introspection.inspect_node_detail(tool.path(), compact=True)["inside"]
    assert "nodes" not in inside and "could not be opened" in inside["note"]


# -- the report ---------------------------------------------------------------

def test_the_report_does_not_say_no_problems_about_what_it_did_not_read(hou, monkeypatch):
    tool = _tool(hou, hou.geo())
    _refuse(monkeypatch)
    report = _report(hou)
    head = scene_report.headline(report)
    assert head.startswith("No problems found in what was read") and tool.path() in head
    assert "every level" not in scene_report.scope(report)
    assert tool.path() in scene_report.chat_text(report)
    assert tool.path() in scene_report.as_html(report)


def test_the_report_headline_owns_up_to_an_error_inside_a_quiet_asset(hou):
    _tool(hou, hou.geo(), error="inner", delayed=False)
    head = scene_report.headline(_report(hou))
    assert head.startswith("No problems found in what was read") and "locked asset" in head


def test_the_reader_offers_what_it_left_closed(hou):
    for n in range(3):
        _tool(hou, hou.geo(), "t%d" % n)
    look = deep_look.Look(hou.hou.node("/"), introspection._node_issues, lambda *_a: None,
                          hou=hou.hou, open_limit=1)
    look.later(hou.hou.node("/"), None)
    look.below(lambda: None, 1000)
    assert len(look.closed) == 2 and look.unreadable == []
