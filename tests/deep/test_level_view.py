"""inspect_scene's one-level reply for a small model (server/level_view.py)."""
import json

import pytest

from synapse.panel.model_reply import REPLY_BUDGET_CHARS, shape_tool_result
from synapse.server import deep_path, introspection, level_view

LIMIT = level_view.REPLY_CHARS
#: Six levels of these under /obj make paths of about 200 characters.
LONG = "a_rather_long_but_plain_network_name_%d"


@pytest.fixture
def hou(scene, monkeypatch):
    monkeypatch.setattr(introspection, "hou", scene.hou)
    return scene


def sent(reply):
    """What a 16k model is given, checked to be the reply as composed."""
    text = json.dumps(reply, default=str)
    assert len(text) <= LIMIT < REPLY_BUDGET_CHARS
    block = {"type": "tool_result", "tool_use_id": "t", "content": text}
    shaped = shape_tool_result(block, "synapse_inspect_scene", small_window=True)
    assert shaped["content"] == text
    return reply


def view(hou, root="/", find=None):
    before = hou.fingerprint()
    reply = sent(level_view.level(hou.hou, root=root, find=find))
    assert hou.fingerprint() == before
    return reply


def deep(hou, levels=6, name=LONG):
    net = hou.geo()
    for n in range(levels):
        net = hou.node(net, "subnet", name % n)
    return net


def asset(hou, parent, name, kind="studio::tool::1.0", error=None, delayed=True):
    def build(inside):
        node = hou.node(inside, "null", "deep")
        if error:
            hou.set_error(node, error)
    return hou.asset(parent, name, kind, build, delayed=delayed)


def test_keys_come_in_order_and_a_deep_problem_has_its_full_path(hou):
    bottom = deep(hou)
    bad = hou.node(bottom, "null", "broken")
    hou.set_error(bad, "cannot read the file")
    reply = view(hou, "/obj/geo1")
    assert list(reply)[:5] == ["complete", "search_note", "at", "up", "issues"]
    assert list(reply)[-2:] == ["level", "next"]
    assert reply["complete"] is True and "every level" in reply["search_note"]
    assert reply["at"]["editable"] is True
    assert reply["issues"][0] == {"path": bad.path(), "error": "cannot read the file"}
    assert reply["next"] == {"tool": "synapse_inspect_node", "args": {"node": bad.path()}}


def test_a_level_of_one_container_is_passed_through(hou):
    bottom = deep(hou, name="sub%d")
    hou.node(bottom, "null", "a")
    hou.node(bottom, "null", "b")
    reply = view(hou, "/obj/geo1")
    assert reply["at"]["path"] == bottom.path()
    assert "Went past 6 levels" in reply["search_note"]


def test_trouble_then_containers_then_types(hou):
    g = hou.geo()
    for n in range(12):
        hou.node(g, "null", "n%d" % n)
    box = hou.node(g, "subnet", "holder")
    hou.set_error(hou.node(box, "null", "inner"), "broken")
    hou.node(hou.node(g, "subnet", "quiet"), "null", "x")
    lines = view(hou, "/obj/geo1")["level"]
    assert lines[0] == "holder [subnet] 1 inside, 1 problem"
    assert lines[1] == "quiet [subnet] 1 inside"
    assert lines[2] == "null x12: n0, n1, n2 and 9 more"


def test_a_scene_root_with_300_nodes_and_60_problems(hou):
    g = hou.geo()
    for n in range(300):
        node = hou.node(g, "null", "n%d" % n)
        if n < 60:
            hou.set_error(node, "something long went wrong here " * 5)
    for root in ("/", "/obj/geo1"):
        reply = view(hou, root)
        assert reply["issues"][-1].endswith("more problems not shown")
        shown = len(reply["issues"]) - 1
        assert shown >= 3
        assert int(reply["issues"][-1].split()[0]) == 60 - shown
    assert reply["level"][-1].endswith("more nodes not shown")


def test_400_closed_assets_of_one_type_are_counted_in_one_line(hou):
    g = hou.geo()
    for n in range(400):
        asset(hou, g, "t%d" % n)
    reply = view(hou, "/obj/geo1")
    assert reply["complete"] is False
    assert reply["search_note"].startswith("Not read: ")
    assert "more of this type" in reply["search_note"]
    assert "every level" not in reply["search_note"]
    assert any("closed" in line and "x392" in line for line in reply["level"])
    assert reply["next"]["args"]["root"].startswith("/obj/geo1/t")


def test_200_character_paths_with_problems_and_find(hou):
    bottom = deep(hou)
    for n in range(20):
        hou.set_error(hou.node(bottom, "null", "broken%d" % n), "bad input")
    for n in range(4):
        asset(hou, bottom, "tool%d" % n, "studio::t%d::1.0" % n)
    assert len(bottom.path()) > 200
    for root, find in (("/", None), (bottom.path(), None), ("/", "broken")):
        reply = view(hou, root, find)
        assert reply["issues"][0]["path"].startswith("/obj/geo1/")
        assert reply["next"]["args"]["node"] == reply["issues"][0]["path"]
    assert reply["found"][0].startswith(bottom.path()[:30])
    assert "'broken': 20 found" in reply["search_note"]


def test_a_locked_asset_lists_its_editable_network_first(hou):
    def build(inside):
        hou.node(hou.node(inside, "subnet", "sopnet"), "subnet", "create")
        hou.node(inside, "null", "machinery")
    lop = hou.asset(hou.geo(), "maker", "studio::sopcreate::1.0", build)
    reply = view(hou, lop.path())
    assert reply["at"]["locked"] is True
    assert reply["level"][0].startswith("sopnet/create: editable")
    at = reply["level"].index("Read only from here:")
    assert any("machinery" in line for line in reply["level"][at + 1:])


def test_a_material_level_shows_the_wiring(hou):
    lib = hou.node("/stage", "materiallibrary", "mats")
    tex = hou.node(lib, "mtlximage", "tex", file="/nowhere/rock.exr")
    std = hou.node(lib, "mtlxstandard_surface", "std")
    with hou.building():
        std.setNamedInput("base_color", tex, "out")
    reply = view(hou, lib.path())
    assert "level" not in reply
    assert any("base_color: tex" in line for line in reply["shader_nodes"])


def test_an_asset_that_will_not_open_is_named(hou, monkeypatch):
    tool = asset(hou, hou.geo(), "tool")
    hou.node("/obj/geo1", "null", "other")
    monkeypatch.setattr(deep_path.walk, "children", lambda node, hou=None: [])
    reply = view(hou, "/obj/geo1")
    assert reply["complete"] is False
    assert tool.path() in reply["search_note"] and "could not be opened" in reply["search_note"]


def test_an_errors_call_that_raises_is_not_no_problem(hou, monkeypatch):
    node = hou.node(hou.geo(), "null", "shy")
    hou.node("/obj/geo1", "null", "other")

    def refuse():
        raise hou.hou.OperationFailed("no")
    monkeypatch.setattr(node, "errors", refuse, raising=False)
    reply = view(hou, "/obj/geo1")
    assert reply["complete"] is False
    assert reply["search_note"].startswith("Not read: errors on 1")


def test_a_path_that_does_not_exist_says_how_far_it_got(hou):
    hou.geo()
    with pytest.raises(ValueError, match="Couldn't find nope inside /obj/geo1"):
        level_view.level(hou.hou, root="/obj/geo1/nope")


def test_the_handler_gives_the_level_only_when_compact(hou, monkeypatch):
    from synapse.server import handlers, main_thread
    hou.node(hou.geo(), "null", "a")
    monkeypatch.setattr(handlers, "HOU_AVAILABLE", True)
    monkeypatch.setattr(handlers, "hou", hou.hou, raising=False)
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, **_kw: fn())
    call = handlers.SynapseHandler._handle_inspect_scene
    assert "at" in call(None, {"root": "/obj", "compact": True})
    assert "network_tree" in call(None, {"root": "/obj"})


def test_a_cut_not_read_list_ends_on_a_whole_path():
    from synapse.panel.model_reply import budget_value
    named = ", ".join("/obj/geo1/network_number_%03d" % n for n in range(200))
    reply = budget_value({"complete": False, "search_note": "Not read: %s." % named,
                          "network_tree": [{"path": "/x" * 900}]}, "synapse_inspect_scene")
    assert reply["complete"] is False
    last = reply["search_note"].rstrip(" …").split(", ")[-1]
    assert last in named.split(", ")
