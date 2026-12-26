"""Opening what Houdini left unloaded, within limits, and naming the rest."""
from synapse.server import deep_path


def _asset(scene, parent, name, kind="studio::tool::1.0", inner=None):
    def build(asset):
        asset.createNode("null", "deep")
        if inner:
            inner(asset)
    return scene.asset(parent, name, kind, build, delayed=True)


def test_a_path_into_a_closed_asset_is_found(scene):
    tool = _asset(scene, scene.geo(), "tool")
    assert deep_path.is_closed(tool)
    node, why = deep_path.node_at(scene.hou, tool.path() + "/deep")
    assert (node.name(), why) == ("deep", "")


def test_neighbours_stay_closed(scene):
    g = scene.geo()
    tool, other = _asset(scene, g, "tool"), _asset(scene, g, "other", "studio::other::1.0")
    deep_path.node_at(scene.hou, tool.path() + "/deep")
    assert deep_path.is_closed(other)


def test_a_wrong_name_says_the_last_level_that_exists(scene):
    tool = _asset(scene, scene.geo(), "tool")
    assert deep_path.node_at(scene.hou, tool.path() + "/nope") == (
        None, "Couldn't find nope inside %s" % tool.path())


def test_past_the_limit_assets_are_named_not_passed_over(scene):
    g = scene.geo()
    tools = [
        _asset(scene, g, "t%d" % n, "studio::t%d::1.0" % n) for n in range(3)]
    opener = deep_path.Opener(scene.hou, limit=1)
    assert [len(opener.children(t)) for t in tools] == [1, 0, 0]
    assert [entry[2] for entry in opener.closed] == [deep_path.LIMIT] * 2


def test_an_asset_that_will_not_open_says_so(scene, monkeypatch):
    tool = _asset(scene, scene.geo(), "tool")
    monkeypatch.setattr(deep_path.walk, "children", lambda node, hou=None: [])
    opener = deep_path.Opener(scene.hou)
    assert opener.children(tool) == [] and opener.closed[0][2] == deep_path.REFUSED
    node, why = deep_path.node_at(scene.hou, tool.path() + "/deep")
    assert node is None and "could not be opened" in why


def test_many_of_one_type_are_one_line():
    closed = [("/obj/g/t%d" % n, "tool", deep_path.LIMIT) for n in range(412)]
    assert deep_path.closed_line(closed) == "/obj/g/t0 (tool) and 411 more of this type not opened"
