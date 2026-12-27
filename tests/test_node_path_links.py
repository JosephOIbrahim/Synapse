"""A node path in a reply links to that node, or to none: never to one with a shorter name."""
import re

import pytest

from synapse.panel import message_formatter as mf


def links(text):
    return re.findall(r'href="node:([^"]+)"', mf.format_response(text))


def shown(text):
    return re.sub(r"<[^>]+>", "", mf.format_response(text)).replace("\u25aa", "").replace("&#9642;", "").replace("&#160;", " ")


@pytest.mark.parametrize("path", ["/stage/key-light", "/stage/key.L", "/obj/geo1/rock-v1.2/OUT", "/mat/a_b", "/stage/x"])
def test_the_whole_name_is_linked(path):
    assert links("Look at %s now" % path) == [path]
    assert links("Look at %s." % path) == [path]
    assert links("Look at **%s**, then on" % path) == [path]
    assert links("(%s)" % path) == [path]


@pytest.mark.parametrize("text", [
    "/stage/key- is bright", "/stage/key--fill", "/stage/light[1-4]", "/stage/key@4", "$HIP/geo/rock.bgeo",
    "/mnt/show/stage/key", "D:/show/obj/geo1", "/stage/a..b"])
def test_no_link_where_the_node_can_not_be_told(text):
    assert links(text) == []


def test_a_setting_behind_a_path_links_its_prim():
    text = "/materials/gold.inputs:base_color is blue"
    assert links(text) == ["/materials/gold"]
    assert ".inputs:base_color" in shown(text)


def test_a_colon_behind_a_path_is_a_colon():
    assert links("/stage/key-light: too bright") == ["/stage/key-light"]


def test_nothing_of_the_line_is_lost():
    assert "/stage/key- is bright" in shown("/stage/key- is bright")
    assert re.search(r"/stage/key\W*\.", shown("See /stage/key."))


@pytest.mark.parametrize("text", ["/obj/a->/obj/b", "/obj/a -> /obj/b", "/obj/a-/obj/b"])
def test_both_ends_of_a_wire_are_linked(text):
    assert links(text) == ["/obj/a", "/obj/b"]


def test_a_dotted_run_is_linked_whole():
    assert links("set /obj/geo1/sphere1.tx to 2") == ["/obj/geo1/sphere1.tx"]


class _Node:
    def __init__(self, path):
        self.path, self.picked = path, False

    def parent(self):
        return self.path.rpartition("/")[0]

    def setSelected(self, *_, **__):
        self.picked = True


@pytest.mark.parametrize("asked, there, shown", [
    ("/obj/geo1/sphere1.tx", "/obj/geo1/sphere1", True),        # a setting written with a dot
    ("/obj/geo1/sphere1/tx", "/obj/geo1/sphere1", True),
    ("/obj/geo1/sphere1.v2", "/obj/geo1/sphere1", False),       # no such setting: never a shorter name
    ("/obj/geo1.a/null1", "/obj/geo1", False),
])
def test_a_click_on_a_setting_shows_its_node(monkeypatch, asked, there, shown):
    pytest.importorskip("PySide6")
    import sys
    import types
    from synapse.panel import dnd
    node = _Node(there)
    editor = types.SimpleNamespace(type=lambda: 1, isCurrentTab=lambda: True, setPwd=lambda p: None,
                                   homeToSelection=lambda: None)
    hou = types.SimpleNamespace(
        node=lambda p: node if p == there else None,
        parm=lambda p: types.SimpleNamespace(node=lambda: node) if p == there + "/tx" else None,
        ui=types.SimpleNamespace(paneTabs=lambda: [editor]), paneTabType=types.SimpleNamespace(NetworkEditor=1))
    monkeypatch.setitem(sys.modules, "hou", hou)
    assert dnd.show_node(asked) is shown and node.picked is shown


def test_a_node_whose_name_holds_a_dot_is_shown_as_it_is(monkeypatch):
    pytest.importorskip("PySide6")
    import sys
    import types
    from synapse.panel import dnd
    node = _Node("/obj/geo1/rock.tx")
    editor = types.SimpleNamespace(type=lambda: 1, isCurrentTab=lambda: True, setPwd=lambda p: None,
                                   homeToSelection=lambda: None)
    hou = types.SimpleNamespace(node=lambda p: node if p == node.path else None, parm=lambda p: None,
                                ui=types.SimpleNamespace(paneTabs=lambda: [editor]),
                                paneTabType=types.SimpleNamespace(NetworkEditor=1))
    monkeypatch.setitem(sys.modules, "hou", hou)
    assert dnd.show_node(node.path) is True
