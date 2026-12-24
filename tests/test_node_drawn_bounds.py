"""Layout is judged by what the network editor draws, a node's name included.

Material and Copernicus tiles hang down from their position and grow with their
inputs. The rects below were read from the editor (NetworkEditor.itemRect) on
22.0.508. Placement took them for tiles that stand on their position, and Flow
gave every node one fixed row, so a node after a shader landed on the shader.
"""
import itertools
from types import SimpleNamespace

import pytest

from synapse.server import network_flow, network_layout, network_organise, node_placement

# (position, size(), itemRect as x0, y0, x1, y1)
MEASURED = [
    ((0.0, 0.0), (1.77, 0.68), (-0.3, -0.38, 1.3, 0.3)),
    ((0.0, -2.48), (1.77, 1.88), (-0.3, -4.06, 1.3, -2.18)),
    ((0.0, -11.9), (1.77, 8.82), (-0.3, -20.42, 1.3, -11.6)),
]
SMALL, GRADE, SHADER = (size for _, size, _ in MEASURED)
LABEL = 0.45            # the type label and the name, above a hanging tile


class Net:
    def __init__(self):
        self.kids = []

    def children(self): return tuple(self.kids)
    def path(self): return "/net"
    def isNetwork(self): return True
    def isEditable(self): return True
    def networkBoxes(self): return ()
    def stickyNotes(self): return ()
    def connectionDrawStyle(self): return "rounded"


class Node:
    def __init__(self, net, name, size, context="Vop", pos=(0.0, 0.0), sources=()):
        self.net, self._name, self.tile, self.context = net, name, size, context
        self.pos, self.sources = pos, list(sources)
        net.kids.append(self)

    def path(self): return "/net/" + self._name
    def name(self): return self._name
    def parent(self): return self.net
    def position(self): return self.pos
    def size(self): return self.tile
    def sessionId(self): return id(self)
    def setPosition(self, p): self.pos = (float(p[0]), float(p[1]))
    def inputs(self): return tuple(self.sources)
    def outputs(self): return tuple(n for n in self.net.kids if self in n.sources)

    def type(self):
        return SimpleNamespace(name=lambda: "kind", description=lambda: "Some Label",
                               category=lambda: SimpleNamespace(name=lambda: self.context))

    def inputConnections(self):
        return [SimpleNamespace(inputNode=lambda s=s: s, inputIndex=lambda i=i: i)
                for i, s in enumerate(self.sources)]


def on_screen(node):
    """(x0, y0, x1, y1) with the name, worked out here, not by the code under test."""
    (x, y), (w, h) = node.pos, node.tile
    text = 0.1 * max(len(node.name()), len("Some Label"))
    if node.context in ("Vop", "Cop"):
        return x - 0.3, y + 0.3 - h, max(x + 1.3, x - 0.3 + text), y + 0.3 + LABEL
    return x, y, x + w + 0.12 + text, y + h


def assert_clear(nodes):
    for one, two in itertools.combinations(nodes, 2):
        a, b = on_screen(one), on_screen(two)
        assert not (a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]), (
            one.name(), a, two.name(), b)


def host(net):
    class Group:
        def __enter__(self): return self
        def __exit__(self, *exc): return False
    return SimpleNamespace(
        node=lambda path: net if path == "/net" else next(
            (n for n in net.kids if n.path() == path), None),
        Vector2=tuple, undos=SimpleNamespace(areEnabled=lambda: True, group=lambda label: Group()),
        nodeConnectionDrawStyle=SimpleNamespace(Rounded="rounded"))


@pytest.fixture
def net():
    node_placement._placed.clear()
    return Net()


def chain(net, context="Vop"):
    """tint -> grade -> shader -> after, plus a second branch off the tint."""
    tint = Node(net, "tint", SMALL, context)
    grade = Node(net, "grade", GRADE, context, sources=[tint])
    shader = Node(net, "shader", SHADER, context, sources=[grade])
    after = Node(net, "after_shader", SMALL, context, sources=[shader])
    side = Node(net, "a_rather_long_node_name", GRADE, context, sources=[tint])
    return [tint, grade, shader, after, side]


WAYS = pytest.mark.parametrize("way", ["vertical", "horizontal"])
HANGING = pytest.mark.parametrize("context", ["Vop", "Cop"])


@pytest.mark.parametrize("pos,size,seen", MEASURED)
def test_the_measure_covers_the_rect_the_editor_draws(net, pos, size, seen):
    x, y, w, h = node_placement.drawn_rect(Node(net, "n", size, pos=pos))
    assert (x, y) == pytest.approx(seen[:2], abs=0.011)
    assert x + w >= seen[2] and y + h >= seen[3] + LABEL


@WAYS
@HANGING
def test_nodes_placed_one_by_one_never_cover_each_other(net, way, context):
    nodes = chain(net, context)
    assert node_placement.place_nodes(nodes, way)
    assert_clear(nodes)


def test_no_big_gap_above_a_tall_shader(net):
    nodes = chain(net)
    node_placement.place_nodes(nodes, "vertical")
    for above, below in zip(nodes, nodes[1:4]):
        gap = on_screen(above)[1] - on_screen(below)[3]
        assert 0.5 < gap < 1.0, (above.name(), below.name(), gap)


@WAYS
@HANGING
def test_a_new_graph_never_covers_itself(net, way, context):
    nodes = chain(net, context)
    assert node_placement.arrange_new(nodes, way)
    assert_clear(nodes)


@WAYS
@HANGING
@pytest.mark.parametrize("compact", [False, True])
def test_flow_never_covers_a_node(net, way, context, compact):
    nodes = chain(net, context)
    stays = Node(net, "artist", SHADER, context, pos=(1.0, 2.0))
    network_flow.apply_flow(host(net), "/net", [n.path() for n in nodes], way, compact=compact)
    assert stays.pos == (1.0, 2.0)
    assert_clear(net.kids)
    settled = [n.pos for n in nodes]
    again = network_flow.apply_flow(host(net), "/net", [n.path() for n in nodes], way,
                                    compact=compact)
    assert again["status"] == "unchanged" and [n.pos for n in nodes] == settled


def test_flow_steps_around_an_artists_note(net):
    nodes = chain(net)
    note = SimpleNamespace(name=lambda: "remember", position=lambda: (-1.0, -6.0),
                           size=lambda: (3.0, 2.0), parentNetworkBox=lambda: None)
    net.stickyNotes = lambda: (note,)
    network_flow.apply_flow(host(net), "/net", [n.path() for n in nodes], "vertical")
    assert all(on_screen(n)[0] > 2.0 for n in nodes)


@WAYS
def test_flow_uses_the_spacing_new_nodes_get(net, way):
    def column(prefix):
        found = []
        for i in range(4):
            found.append(Node(net, "%s%d" % (prefix, i), (1.1296, 0.2824), "Lop",
                              sources=found[-1:]))
        return found
    placed = column("p")
    node_placement.place_nodes(placed, way)
    flowed = column("f")
    network_flow.apply_flow(host(net), "/net", [n.path() for n in flowed], way)
    axis = 1 if way == "vertical" else 0
    steps = [[round(b.pos[axis] - a.pos[axis], 3) for a, b in zip(c, c[1:])]
             for c in (placed, flowed)]
    assert steps[0] == steps[1]


@WAYS
def test_the_organiser_and_the_layout_tool_never_cover_a_node(net, way):
    nodes = chain(net)
    rects = {n.path(): node_placement.drawn_rect(n) for n in nodes}
    described = [{"path": p, "type": "kind", "context": "Vop", "description": "",
                  "size": r[2:]} for p, r in rects.items()]
    links = [{"from": s.path(), "to": n.path(), "input": 0} for n in nodes for s in n.sources]
    organised = network_organise.plan_organise(
        described, links, way, network_organise.default_studio_map())["positions"]
    settings = network_layout.validate_request(
        {"parent": "/net", "nodes": list(rects), "orientation": way})
    tidied = network_layout.plan_layout(settings, described, links)["positions"]
    for corners in (organised, tidied):
        for node in nodes:
            node.setPosition(node_placement.position_at(node, corners[node.path()]))
        assert_clear(nodes)


@pytest.mark.parametrize("context", ["Object", "Sop", "Lop", "Top", "Dop", "Chop", "Driver"])
@WAYS
def test_a_long_name_beside_a_tile_is_kept_clear(net, way, context):
    root = Node(net, "root", (1.1296, 0.2824), context)
    kids = [Node(net, "a_long_name_for_this_node_%d" % i, (1.1296, 0.2824), context,
                 sources=[root]) for i in range(3)]
    node_placement.place_nodes([root, *kids], way)
    assert_clear(net.kids)
    network_flow.apply_flow(host(net), "/net", [n.path() for n in net.kids], way)
    assert_clear(net.kids)
