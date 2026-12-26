"""Faults found by an independent review and a breaker, each repaired once."""
import json

import pytest

from synapse.server import deep_hands, deep_path, introspection, level_view


@pytest.fixture
def ready(scene, monkeypatch):
    monkeypatch.setattr(introspection, "hou", scene.hou, raising=False)
    return scene, scene.geo()


def asset(scene, parent, name, build, **kw):
    return scene.asset(parent, name, "studio::%s::1.0" % name, build, **kw)


def test_not_cooked_is_said_even_when_the_lists_fill_the_reply(ready, monkeypatch):
    scene, _g = ready
    lib = scene.node("/stage", "materiallibrary", "mats")
    for n in range(40):
        scene.node(lib, "mtlximage", "a_rather_long_texture_node_name_%02d" % n)
    monkeypatch.setattr(type(lib), "needsToCook", lambda self: True)
    reply = level_view.level(scene.hou, lib.path())
    assert "No problem found" in reply["search_note"] and "not cooked" in reply["search_note"]
    assert len(json.dumps(reply)) <= level_view.REPLY_CHARS


def test_quiet_trouble_names_the_node_with_the_error(ready):
    scene, g = ready
    kept = {}
    a = asset(scene, g, "tool_a", lambda n: kept.update(warns=n.createNode("null", "warns")))
    b = asset(scene, g, "tool_b", lambda n: kept.update(fails=n.createNode("null", "fails")))
    scene.cook_all()
    scene.set_warning(kept["warns"], "odd")
    scene.set_error(kept["fails"], "broken")
    assert a and b
    note = level_view.level(scene.hou, g.path())["search_note"]
    assert "/obj/geo1/tool_b/fails has an error" in note


def test_next_never_sends_the_reader_back_into_an_asset_that_will_not_open(ready, monkeypatch):
    scene, g = ready
    tool = asset(scene, g, "tool", lambda n: n.createNode("null", "deep"), delayed=True)
    monkeypatch.setattr(deep_path.walk, "children", lambda node, hou=None: [])
    root = tool.path()
    seen = []
    for _ in range(3):
        reply = level_view.level(scene.hou, root)
        assert reply["complete"] is False
        root = reply["next"]["args"].get("root")
        if root is None:
            break
        assert root != tool.path()
        seen.append(root)
    assert seen


def test_a_node_that_cannot_say_whether_it_is_loaded_is_not_called_read(ready, monkeypatch):
    scene, g = ready
    tool = asset(scene, g, "tool", lambda n: n.createNode("null", "deep"), delayed=True)

    def fails():
        raise RuntimeError("gone")
    monkeypatch.setitem(tool.__dict__, "isDelayedDefinition", fails)
    assert level_view.level(scene.hou, g.path())["complete"] is False


def test_a_full_path_finds_that_node_and_no_namesake(ready):
    scene, g = ready
    for name in ("fx_a", "fx_b"):
        scene.node(scene.node(g, "subnet", name), "null", "points")
    reply = level_view.level(scene.hou, "/obj", "/obj/geo1/fx_b/points")
    assert reply["next"]["args"] == {"node": "/obj/geo1/fx_b/points"} and "'/obj/geo1/fx_b/points': 1 found" in reply["search_note"]


def test_what_was_asked_for_comes_before_other_trouble(ready):
    scene, g = ready
    scene.node(scene.node(g, "subnet", "net"), "null", "wanted_leaf")
    scene.set_error(scene.node(g, "null", "broken"), "bad")
    assert level_view.level(scene.hou, g.path(), "wanted_leaf")["next"]["args"] == {"node": "/obj/geo1/net/wanted_leaf"}


def test_a_long_sentence_does_not_match_the_whole_scene(ready):
    scene, g = ready
    for n in range(30):
        scene.node(g, "null", "filler_%d" % n)
    scene.node(g, "null", "moss_tint")
    reply = level_view.level(scene.hou, g.path(), "the moss tint on this wall is null and wrong")
    assert reply["found"][0].startswith("/obj/geo1/moss_tint") and len(reply["found"]) == 1


def test_nothing_found_says_settings_are_not_searched(ready):
    scene, g = ready
    assert "not settings" in level_view.level(scene.hou, g.path(), "snippet")["search_note"]


def test_one_container_says_its_inner_problems_were_not_read(ready):
    scene, g = ready
    net = scene.node(g, "subnet", "net")
    scene.set_error(scene.node(net, "null", "broken"), "bad")
    assert "not read here" in introspection.inspect_node_detail(net.path())["inside"]["note"]


def test_a_wrong_parent_keeps_its_hint():
    assert str(deep_hands.missing("/a/b", "Couldn't find b inside /a", "Children at that path: bb")) == \
        "Couldn't find b inside /a. Children at that path: bb"


# -- after the second exam: a call per level ran out before the bottom ----------------------

def nested(scene, g, **kw):
    def build(tool):
        a = tool.createNode("subnet", "setup")
        b = a.createNode("subnet", "roots")
        b.createNode("scatter", "count_here")
    return asset(scene, g, "fuzz", build, **kw)


def test_a_small_branch_is_listed_to_its_end_in_one_reply(ready):
    scene, g = ready
    tool = nested(scene, g, delayed=True)
    reply = level_view.level(scene.hou, tool.path())
    assert "setup/roots/count_here [scatter]" in reply["below"]
    assert list(reply)[-1] == "next" and len(json.dumps(reply)) <= level_view.REPLY_CHARS


def test_a_large_branch_is_not_listed_and_a_full_reply_stays_in_size(ready):
    scene, g = ready
    scene.node(g, "null", "beside")
    sub = scene.node(g, "subnet", "big")
    scene.node(sub, "null", "beside")
    deep = scene.node(sub, "subnet", "inner")
    for n in range(level_view.FEW_BELOW - 3):
        scene.node(deep, "null", "a_node_with_quite_a_long_descriptive_name_%02d" % n)
    reply = level_view.level(scene.hou, g.path())
    assert "nodes not shown" in reply["below"][-1]
    assert len(json.dumps(reply)) <= level_view.REPLY_CHARS
    for n in range(10):
        scene.node(deep, "null", "more_%d" % n)
    assert "below" not in level_view.level(scene.hou, g.path())


def test_a_closed_asset_below_is_marked_and_stays_closed(ready):
    scene, g = ready
    sub = scene.node(g, "subnet", "holder")
    tool = asset(scene, sub, "shut", lambda n: n.createNode("null", "x"), delayed=True)
    scene.reset_counts()
    lines = [line for line, _n in level_view._further_down(g, {tool.path()})]
    assert lines == ["holder/shut [studio::shut] closed, not read"]
    assert scene.syncs == []


def test_a_setting_that_can_not_be_read_is_counted(ready, monkeypatch):
    scene, g = ready
    node = scene.node(g, "scatter", "pts")
    node.parm("npts").set(12)
    monkeypatch.setattr(type(node.parm("npts")), "containingFolders",
                        lambda self: (_ for _ in ()).throw(RuntimeError("no")), raising=False)
    assert introspection.inspect_node_detail(node.path(), compact=True)["settings_not_read"] >= 1


# -- the cleanup team's read ---------------------------------------------------------------

def test_a_locked_node_below_an_open_level_is_marked(ready):
    scene, g = ready
    scene.node(g, "null", "beside")
    holder = scene.node(g, "subnet", "holder")
    scene.node(scene.node(holder, "subnet", "mine"), "null", "free")
    asset(scene, holder, "tool", lambda n: n.createNode("subnet", "inner").createNode("null", "x"))
    below = level_view.level(scene.hou, g.path())["below"]
    assert "holder/tool/inner/x [null] locked" in below and "holder/mine/free [null]" in below


def test_a_network_that_cannot_be_read_is_not_shown_as_an_end(ready, monkeypatch):
    scene, g = ready
    scene.node(g, "null", "beside")
    holder = scene.node(g, "subnet", "holder")
    bad = scene.node(holder, "subnet", "bad")
    scene.node(bad, "null", "x")
    plain = type(bad).children

    def children(self):
        if self.path() == bad.path():
            raise scene.hou.OperationFailed("gone")
        return plain(self)
    monkeypatch.setattr(type(bad), "children", children)
    assert "holder/bad [subnet] not read" in level_view.level(scene.hou, g.path())["below"]


def test_unread_settings_survive_the_cut_for_a_small_model():
    from synapse.panel.model_reply import REPLY_BUDGET_CHARS, budget_value
    reply = {"list_%d" % n: ["an entry of some length %d" % m for m in range(40)] for n in range(12)}
    reply["settings_not_read"] = 7
    assert budget_value(reply, REPLY_BUDGET_CHARS)["settings_not_read"] == 7
