"""With no layout in the call, every builder follows the remembered direction."""
import sys
import types
from unittest.mock import MagicMock

import pytest

from synapse.server import handler_helpers, handlers_network_layout, handlers_solaris_graph
from synapse.server import handlers_solaris_assemble, main_thread, solaris_lookdev
from test_solaris_evolution_regressions import _request, scene  # noqa: F401 -- fixture
from test_solaris_assembly_readback import scene as chain_scene  # noqa: F401 -- fixture

WAYS = ("vertical", "horizontal")


class _At:
    def __init__(self, spot):
        self.position = lambda: spot


def _remember(monkeypatch, module, way):
    monkeypatch.setattr(module, "current_direction", lambda: way)


@pytest.mark.parametrize("asked", (None, *WAYS))
@pytest.mark.parametrize("way", WAYS)
def test_build_graph(scene, monkeypatch, way, asked):  # noqa: F811
    _remember(monkeypatch, handlers_solaris_graph, way)
    result = scene.run({**_request(), **({"layout": asked} if asked else {})})
    expected = asked or way
    a, b = scene.node("source").pos, scene.node("sink").pos
    assert result["layout"]["requested"] == expected
    assert (a[0] == b[0] and a[1] > b[1]) if expected == "vertical" else (a[1] == b[1] and a[0] < b[0])


@pytest.mark.parametrize("asked", (None, *WAYS))
@pytest.mark.parametrize("way", WAYS)
def test_network_layout_tool(monkeypatch, way, asked):
    _remember(monkeypatch, handlers_network_layout, way)
    monkeypatch.setattr(handlers_network_layout, "hou", object())
    monkeypatch.setattr(handlers_network_layout, "run_on_main", lambda fn, **kw: fn())
    monkeypatch.setattr(handlers_network_layout, "apply_layout", lambda hou, settings: settings)
    payload = {"parent": "/stage", "nodes": ["/stage/a"], **({"orientation": asked} if asked else {})}
    got = handlers_network_layout.NetworkLayoutMixin()._handle_layout_network(payload)
    assert got["orientation"] == (asked or way)


@pytest.mark.parametrize("way", WAYS)
def test_lookdev_template(scene, monkeypatch, way):  # noqa: F811
    _remember(monkeypatch, handlers_solaris_graph, way)
    monkeypatch.setattr(solaris_lookdev, "build_lookdev", lambda hou, settings: settings)
    built = handlers_solaris_graph.SolarisGraphMixin()._handle_solaris_build_graph(
        {"template": "copernicus_lookdev"})
    assert built["layout"] == way


@pytest.mark.parametrize("way", WAYS)
def test_assemble_chain(chain_scene, monkeypatch, way):  # noqa: F811
    _remember(monkeypatch, handlers_solaris_assemble, way)
    receipt = handlers_solaris_assemble.SolarisAssembleMixin()._handle_solaris_assemble_chain(
        {"parent": "/stage", "mode": "nodes", "nodes": ["/stage/a", "/stage/b"], "dry_run": True})
    assert receipt["layout"]["requested"] == way


@pytest.mark.parametrize("way", WAYS)
def test_section_boxes_hold_the_right_nodes_in_both_directions(monkeypatch, way):
    ranks = {"geo": 100, "mat": 200, "cam": 400, "light": 500, "rs": 700, "rop": 800}
    ids = list(ranks)
    spots = handler_helpers._compute_dag_positions(
        ids, [{"from": a, "to": b} for a, b in zip(ids, ids[1:])], orientation=way)
    nodes = {i: _At(spots[i]) for i in ids}
    drawn = {}

    class Box:
        def __init__(self, name):
            self.key = name
            drawn[name] = []

        def addNode(self, node):
            drawn[self.key].append(next(i for i, n in nodes.items() if n is node))

        def __getattr__(self, name):
            return lambda *args: None

    monkeypatch.setattr(handler_helpers, "_HOU_AVAILABLE", True)
    monkeypatch.setattr(handler_helpers, "hou", types.SimpleNamespace(Color=lambda c: c))
    parent = types.SimpleNamespace(networkBoxes=lambda: [], createNetworkBox=Box)
    handler_helpers._apply_section_boxes(parent, nodes, ranks, "OUT", way)
    assert [sorted(v) for v in drawn.values()] == [["geo", "mat"], ["cam", "light"], ["rop", "rs"]]



@pytest.mark.parametrize("way", WAYS)
def test_light_by_role_runs_the_chosen_way(monkeypatch, way):
    from synapse.server import handlers_light_role as rig

    class Rig(dict):
        """A LOP network that records where the rig's items are put."""
        def path(self):
            return "/stage"

        def createNode(self, kind, name):
            self[name] = Made(self)
            return self[name]

        def createStickyNote(self, name):
            return self.createNode("", name)

        def createNetworkBox(self, name):
            return MagicMock()

        def networkBoxes(self):
            return []

        def node(self, name):
            return self.get(name)

        def childTypeCategory(self):
            return "Lop"

    class Made(MagicMock):
        def __init__(self, network=None, **kw):
            super().__init__(**kw)
            self.at = (2.0, 5.0)
            self.parent = lambda: network
            self.position = lambda: self.at
            self.setPosition = lambda spot: setattr(self, "at", tuple(spot))
            self.parentNetworkBox = lambda: None
            self.errors = lambda: ()
            self.inputs = lambda: ()

        def _get_child_mock(self, **kw):
            return MagicMock(**kw)

    network = Rig()
    start = Made(network)
    prim = MagicMock()
    prim.GetPath.return_value = "/World/hero"
    start.stage.return_value.Traverse.return_value = [prim]
    network.displayNode = lambda: start
    native = MagicMock(node=lambda path: network, lopNodeTypeCategory=lambda: "Lop",
                       Vector2=lambda *xy: xy)
    monkeypatch.setitem(sys.modules, "pxr", MagicMock())
    monkeypatch.setattr(rig, "check_links", lambda *a: [])
    _remember(monkeypatch, rig, way)
    built = rig.build(native, {"parent": "/stage", "node": "", "subject": "/World/hero", "rule": "r"})
    assert built["status"] == "built"
    sticky = network.pop(rig.STICKY_NAME)
    spots = [start.at, *(n.at for n in network.values())]
    across, along = (0, 1) if way == "vertical" else (1, 0)
    assert len({s[across] for s in spots}) == 1
    flow = [s[along] for s in spots]
    assert flow == sorted(flow, reverse=way == "vertical") and len(set(flow)) == len(flow)
    if way == "horizontal":   # the note stays between its neighbours' boxes
        links = network[rig.LINKS_NODE].at
        assert sticky.at[0] + 5.0 < links[0] + rig._COLUMN_GAP and sticky.at[1] + 1.4 < links[1]
