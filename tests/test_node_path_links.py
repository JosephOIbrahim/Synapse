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
