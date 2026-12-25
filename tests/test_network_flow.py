"""Flow's layout: direction, targets it may move, boxes, one undo step. Fake hou."""
from types import SimpleNamespace

import pytest

from synapse.core.errors import NodeNotFoundError, SynapseUserError
from synapse.server import network_flow as flow
from synapse.server.undo_scope import is_agent_label


class Undos:
    def __init__(self):
        self.enabled, self.labels, self.depth = True, [], 0

    def areEnabled(self):
        return self.enabled

    def group(self, label):
        undos = self

        class Group:
            def __enter__(self):
                undos.labels.append(label)
                undos.depth += 1

            def __exit__(self, *exc):
                undos.depth -= 1
        return Group()


class Node:
    ids = iter(range(100, 10**6))

    def __init__(self, hou, path, pos=(0.0, 0.0), kind="null"):
        self.hou, self._path, self.pos, self.kind = hou, path, pos, kind
        self.sid, self.sources, self.editable, self.wires = next(self.ids), [], True, "straight"

    def path(self): return self._path
    def parent(self): return self.hou.node(self._path.rpartition("/")[0])
    def children(self): return [n for n in self.hou.nodes.values() if n.parent() is self]
    def isNetwork(self): return True
    def isEditable(self): return self.editable
    def sessionId(self): return self.sid
    def type(self): return SimpleNamespace(name=lambda: self.kind)
    def position(self): return self.pos
    def networkBoxes(self): return self.hou.boxes
    def stickyNotes(self): return []
    def userData(self, key): return None
    def connectionDrawStyle(self): return self.wires

    def setConnectionDrawStyle(self, style):
        assert self.hou.undos.depth == 1, "wires changed outside the undo group"
        self.wires = style

    def setPosition(self, value):
        assert self.hou.undos.depth == 1, "moved outside the undo group"
        self.pos = tuple(value)

    def inputConnections(self):
        return [SimpleNamespace(inputNode=lambda s=s: s, inputIndex=lambda i=i: i)
                for i, s in enumerate(self.sources)]


class Box:
    def __init__(self, *items):
        self.contents, self.fits = list(items), 0

    def name(self): return "box"
    def items(self): return self.contents
    def fitAroundContents(self): self.fits += 1


class Hou:
    Vector2 = staticmethod(tuple)
    nodeConnectionDrawStyle = SimpleNamespace(Rounded="rounded", Straight="straight")

    def __init__(self):
        self.nodes, self.boxes, self.undos = {}, [], Undos()
        self.add("/stage")

    def node(self, path): return self.nodes.get(path)

    def add(self, path, **kw):
        self.nodes[path] = Node(self, path, **kw)
        return self.nodes[path]


@pytest.fixture(autouse=True)
def _empty_record(monkeypatch):
    monkeypatch.setattr(flow, "_made", {})


@pytest.fixture
def scene():
    """a -> b -> c, piled on one spot."""
    hou = Hou()
    a, b, c = (hou.add("/stage/" + n) for n in "abc")
    b.sources, c.sources = [a], [b]
    return hou, [a, b, c]


def paths(nodes):
    return [n.path() for n in nodes]


@pytest.mark.parametrize("direction", ["vertical", "horizontal"])
def test_a_wired_chain_runs_in_the_direction(scene, direction):
    hou, chain = scene
    out = flow.apply_flow(hou, "/stage", paths(chain), direction)
    xs, ys = [n.pos[0] for n in chain], [n.pos[1] for n in chain]
    if direction == "vertical":
        assert xs == [xs[0]] * 3 and ys[0] > ys[1] > ys[2]
    else:
        assert ys == [ys[0]] * 3 and xs[0] < xs[1] < xs[2]
    assert out["status"] == "updated"


def test_one_click_is_one_undo_step_an_agent_may_not_take_back(scene):
    hou, chain = scene
    flow.apply_flow(hou, "/stage", paths(chain), "vertical")
    flow.apply_flow(hou, "/stage", paths(chain), "horizontal", compact=True)
    assert hou.undos.labels == ["SYNAPSE: Flow · Vertical", "SYNAPSE: Flow · Compact"]
    assert not any(is_agent_label(label) for label in hou.undos.labels)
    assert is_agent_label("SYNAPSE: Focus layout")


def test_a_second_click_changes_nothing_and_adds_no_undo_step(scene):
    hou, chain = scene
    flow.apply_flow(hou, "/stage", paths(chain), "vertical")
    assert flow.apply_flow(hou, "/stage", paths(chain), "vertical") == {"status": "unchanged", "moved": []}
    assert len(hou.undos.labels) == 1


def test_going_back_to_vertical_restores_the_vertical_layout(scene):
    hou, chain = scene
    flow.apply_flow(hou, "/stage", paths(chain), "vertical")
    first = [n.pos for n in chain]
    flow.apply_flow(hou, "/stage", paths(chain), "horizontal")
    assert [n.pos for n in chain] != first
    flow.apply_flow(hou, "/stage", paths(chain), "vertical")
    assert [n.pos for n in chain] == first


def test_compact_is_tighter_in_the_same_direction(scene):
    hou, chain = scene
    flow.apply_flow(hou, "/stage", paths(chain), "vertical")
    wide = chain[0].pos[1] - chain[2].pos[1]
    flow.apply_flow(hou, "/stage", paths(chain), "vertical", compact=True)
    assert 0 < chain[0].pos[1] - chain[2].pos[1] < wide
    assert len({n.pos[0] for n in chain}) == 1


@pytest.mark.parametrize("direction", ["vertical", "horizontal"])
def test_unnamed_nodes_never_move_and_are_not_covered(scene, direction):
    hou, chain = scene
    others = [hou.add("/stage/o%d" % i, pos=pos) for i, pos in
              enumerate([(0.0, -3.0), (6.0, 0.0), (6.5, -3.0), (0.0, -6.0)])]
    before = [n.pos for n in others]
    flow.apply_flow(hou, "/stage", paths(chain), direction)
    assert [n.pos for n in others] == before
    for mine in chain:
        for other in others:
            assert abs(mine.pos[0] - other.pos[0]) >= 3.0 or abs(mine.pos[1] - other.pos[1]) >= 1.0
    settled = [n.pos for n in chain]
    flow.apply_flow(hou, "/stage", paths(chain), direction)
    assert [n.pos for n in chain] == settled


def test_only_a_box_whose_whole_contents_moved_is_refitted(scene):
    hou, chain = scene
    other = hou.add("/stage/other", pos=(50.0, 50.0))
    whole, partial, empty = Box(chain[0], chain[2]), Box(chain[1], other), Box()
    hou.boxes = [whole, partial, empty]
    flow.apply_flow(hou, "/stage", paths(chain), "vertical")
    assert (whole.fits, partial.fits, empty.fits) == (1, 0, 0)
    ys = [n.pos[1] for n in chain]
    assert ys[0] > ys[2] > ys[1]        # the box keeps a stretch of its own, still in wire order


def test_the_organisers_notes_follow_the_boxes_flow_moved(scene, monkeypatch):
    organise = pytest.importorskip("synapse.server.network_organise")
    hou, chain = scene
    hou.boxes = [Box(*chain)]
    seated = []
    monkeypatch.setattr(organise, "seat_notes", lambda native, parent: seated.append(native.undos.depth))
    flow.apply_flow(hou, "/stage", paths(chain), "vertical")
    assert seated == [1]                # once, inside the undo group


def test_refusals_move_nothing(scene):
    hou, chain = scene
    with pytest.raises(NodeNotFoundError):
        flow.apply_flow(hou, "/nope", paths(chain), "vertical")
    hou.undos.enabled = False
    with pytest.raises(SynapseUserError, match="undo is off"):
        flow.apply_flow(hou, "/stage", paths(chain), "vertical")
    hou.undos.enabled = True
    chain[0].sources = [chain[2]]
    with pytest.raises(SynapseUserError, match="cycle"):
        flow.apply_flow(hou, "/stage", paths(chain), "vertical")
    hou.node("/stage").editable = False
    with pytest.raises(SynapseUserError, match="locked"):
        flow.apply_flow(hou, "/stage", paths(chain), "vertical")
    assert {n.pos for n in chain} == {(0.0, 0.0)} and hou.undos.labels == []


def test_flow_rounds_the_wires_of_its_own_network_in_the_same_undo_step(scene):
    hou, chain = scene
    other = hou.add("/obj")
    out = flow.apply_flow(hou, "/stage", paths(chain), "vertical")
    assert out["smoothed"] is True and hou.node("/stage").wires == "rounded"
    assert other.wires == "straight" and hou.undos.labels == ["SYNAPSE: Flow · Vertical"]


def test_wires_the_artist_made_straight_go_smooth_though_nothing_moves(scene):
    hou, chain = scene
    flow.apply_flow(hou, "/stage", paths(chain), "vertical")
    hou.node("/stage").wires = "straight"           # Shift+S
    out = flow.apply_flow(hou, "/stage", paths(chain), "vertical")
    assert out == {"status": "updated", "moved": [], "smoothed": True}
    assert hou.node("/stage").wires == "rounded" and len(hou.undos.labels) == 2


@pytest.mark.parametrize("style", ["straight", "rounded"])
def test_with_smooth_off_flow_leaves_the_wires_alone(scene, style):
    hou, chain = scene
    hou.node("/stage").wires = style
    out = flow.apply_flow(hou, "/stage", paths(chain), "vertical", smooth=False)
    assert out["moved"] and not out["smoothed"] and hou.node("/stage").wires == style


def test_the_wires_change_alone_and_back_each_in_one_undo_step(scene):
    hou, chain = scene
    assert flow.set_wires(hou, "/stage", True) == {"status": "updated", "network": "/stage"}
    assert flow.set_wires(hou, "/stage", True)["status"] == "unchanged"
    assert flow.set_wires(hou, "/stage", False)["status"] == "updated"
    assert hou.node("/stage").wires == "straight" and {n.pos for n in chain} == {(0.0, 0.0)}
    assert hou.undos.labels == ["SYNAPSE: Flow · Smooth wires", "SYNAPSE: Flow · Straight wires"]
    assert not any(is_agent_label(label) for label in hou.undos.labels)


def test_wires_are_not_changed_where_flow_may_not_work(scene):
    hou, _chain = scene
    with pytest.raises(NodeNotFoundError):
        flow.set_wires(hou, "/nope", True)
    hou.undos.enabled = False
    with pytest.raises(SynapseUserError, match="wire change could not be taken back"):
        flow.set_wires(hou, "/stage", True)
    hou.undos.enabled = True
    hou.node("/stage").editable = False
    with pytest.raises(SynapseUserError, match="locked"):
        flow.set_wires(hou, "/stage", True)
    assert hou.node("/stage").wires == "straight" and hou.undos.labels == []


def test_owned_nodes_are_exactly_the_recorded_ones(scene):
    hou, (a, b, c) = scene
    hou.add("/stage/artist")
    inner = hou.add("/stage/a/inner")
    flow.note_made(hou, paths([a, b, c, inner]) + ["/stage/gone"])
    assert flow.owned_nodes(hou, "/stage") == ["/stage/a", "/stage/b", "/stage/c"]
    assert flow.owned_nodes(hou, "/stage/a") == ["/stage/a/inner"]
    hou.add("/stage/a")                              # the artist re-made one at the same path
    b.kind = "xform"                                 # or changed what it is
    del hou.nodes["/stage/c"]
    assert flow.owned_nodes(hou, "/stage") == []


@pytest.mark.parametrize("smooth", [True, False])
def test_a_build_without_wire_styles_still_gets_its_layout(scene, monkeypatch, smooth):
    hou, chain = scene
    monkeypatch.delattr(Hou, "nodeConnectionDrawStyle")
    out = flow.apply_flow(hou, "/stage", paths(chain), "vertical", smooth=smooth)
    assert out["status"] == "updated" and out["moved"] and out["smoothed"] is False
    monkeypatch.delattr(Node, "setConnectionDrawStyle")
    with pytest.raises(flow.SynapseUserError, match="wire style"):
        flow.set_wires(hou, "/stage", smooth)
