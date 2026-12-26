"""New nodes find a free spot and nothing else in the network moves."""
import ast
import itertools
import types
from pathlib import Path

import pytest

import synapse.server.node_placement as placement

W, H = 1.1296, 0.2824
SOURCE = Path(placement.__file__).resolve().parents[1]


class Item:
    def __init__(self, rect):
        self.rect = rect

    def position(self):
        return self.rect[:2]

    def size(self):
        return self.rect[2:]


class Node:
    ids = itertools.count(1)

    def __init__(self, parent, name, pos=(0.0, 0.0), size=(W, H), kind="null"):
        self._parent, self._name, self.pos, self.tile, self.kind = parent, name, pos, size, kind
        self._id = next(Node.ids)
        self.kids, self.links, self.box = [], {}, None
        self.boxes, self.notes, self.gone, self.moves = [], [], False, []
        if parent is not None:
            parent.kids.append(self)

    def path(self):
        if self.gone:
            raise RuntimeError("ObjectWasDeleted")
        return "/" + self._name if self._parent is None else self._parent.path() + "/" + self._name

    def name(self):
        return self._name

    def type(self):
        return types.SimpleNamespace(name=lambda: self.kind)

    def parent(self):
        return self._parent

    def sessionId(self):
        return self._id

    def children(self):
        return tuple(self.kids)

    def networkBoxes(self):
        return tuple(self.boxes)

    def stickyNotes(self):
        return tuple(self.notes)

    def parentNetworkBox(self):
        return self.box

    def position(self):
        return self.pos

    def size(self):
        return self.tile

    def setPosition(self, pos):
        self.moves.append(HOU.undos.depth)
        self.pos = (float(pos[0]), float(pos[1]))

    def setInput(self, index, node, output=0):
        self.links[index] = node

    def inputs(self):
        return tuple(self.links[i] for i in sorted(self.links))

    def inputConnections(self):
        return [types.SimpleNamespace(inputNode=lambda n=n: n, inputIndex=lambda i=i: i)
                for i, n in self.links.items()]

    def outputs(self):
        return tuple(n for n in self._parent.kids if self in n.links.values())

    def createNode(self, kind, name=None):
        return Node(self, name or "%s%d" % (kind, len(self.kids) + 1), kind=kind)

    def destroy(self):
        self._parent.kids.remove(self)
        self.gone = True

    def isLockedHDA(self):
        return False

    def isEditable(self):
        return True

    def isInsideLockedHDA(self):
        return False

    def cook(self, force=False):
        pass

    def parm(self, name):
        return None

    def _shoves_neighbours(self, *args, **kwargs):
        raise AssertionError("a native call that moves the artist's nodes")

    moveToGoodPosition = layoutChildren = _shoves_neighbours


class Undos:
    depth = 0
    labels = []

    def group(self, label):
        outer = self

        class Group:
            def __enter__(self):
                outer.labels.append(label)
                outer.depth += 1

            def __exit__(self, *exc):
                outer.depth -= 1
                return False
        return Group()


HOU = types.SimpleNamespace(undos=Undos())


@pytest.fixture(autouse=True)
def direction(monkeypatch):
    chosen = {"now": "vertical"}
    monkeypatch.setattr(placement, "current_direction", lambda: chosen["now"])
    placement._placed.clear()
    HOU.undos = Undos()
    HOU.undos.labels = []
    return lambda value: chosen.update(now=value)


@pytest.fixture
def net():
    return Node(None, "net")


@pytest.fixture
def handler(monkeypatch, net):
    from synapse.server import handlers_node

    def find(path):
        node = net
        parts = path.strip("/").split("/")[1:]
        for part in parts:
            node = next((k for k in node.kids if k.name() == part), None)
            if node is None:
                return None
        return node

    HOU.node = find
    monkeypatch.setattr(handlers_node, "hou", HOU, raising=False)
    monkeypatch.setattr(handlers_node, "HOU_AVAILABLE", True, raising=False)
    monkeypatch.setattr(handlers_node.locked_hda, "plan_parent",
                        lambda node, **kw: types.SimpleNamespace(
                            node=node, changed=False, unlock=None, note="", apply=lambda: None,
                            relock_on_failure=lambda: _Relock()))
    return type("H", (handlers_node.NodeHandlerMixin,),
                {"_get_bridge": lambda self: None, "_session_id": None})()


class _Relock:
    def __enter__(self):
        return types.SimpleNamespace(touched=lambda: None)

    def __exit__(self, *exc):
        return False


def overlaps(a, b):
    return (a[0] < b[0] + b[2] and b[0] < a[0] + a[2]
            and a[1] < b[1] + b[3] and b[1] < a[1] + a[3])


def rect(node):
    return (*node.pos, *node.tile)


def assert_clear(net):
    items = [rect(n) for n in net.kids] + [i.rect for i in net.boxes + net.notes]
    for a, b in itertools.combinations(items, 2):
        assert not overlaps(a, b), (a, b)


# -- nothing of the artist's moves -------------------------------------------

@pytest.mark.parametrize("way", ["vertical", "horizontal"])
@pytest.mark.parametrize("wiring", ["unwired", "input", "output", "mixed"])
def test_the_artists_nodes_stay_exactly_where_they_were(net, direction, way, wiring):
    direction(way)
    a = Node(net, "a", (0.1234567, 5.0))
    b = Node(net, "b", (0.1234567, 3.8))
    c = Node(net, "c", (4.0, 3.8))
    b.setInput(0, a)
    c.setInput(0, a)
    before = {n: n.pos for n in net.kids}
    new = Node(net, "new")
    if wiring in ("input", "mixed"):
        new.setInput(0, a)
    if wiring in ("output", "mixed"):
        b.setInput(0, new)
    assert placement.place_node(new)
    assert {n: n.pos for n in before} == before
    assert_clear(net)


def test_a_wired_node_goes_under_its_input_or_right_of_it(net, direction):
    a = Node(net, "a", (2.0, 7.0))
    down = Node(net, "down")
    down.setInput(0, a)
    placement.place_node(down)
    assert down.pos == pytest.approx((2.0, 5.8))
    direction("horizontal")
    right = Node(net, "right")
    right.setInput(0, a)
    placement.place_node(right)
    assert right.pos == pytest.approx((5.5, 7.0))


def test_a_node_that_only_feeds_another_goes_above_it(net):
    b = Node(net, "b", (2.0, 7.0))
    new = Node(net, "new")
    b.setInput(0, new)
    placement.place_node(new)
    assert new.pos[0] == 2.0 and new.pos[1] > b.pos[1] + H


def test_a_branch_sits_beside_its_sibling_on_the_same_row(net):
    a = Node(net, "a", (0.0, 0.0))
    b = Node(net, "b", (0.0, -1.2))
    b.setInput(0, a)
    c = Node(net, "c")
    c.setInput(0, a)
    placement.place_node(c)
    assert c.pos == pytest.approx((3.5, -1.2))


def test_boxes_and_notes_are_kept_clear(net):
    a = Node(net, "a", (0.0, 0.0))
    net.notes.append(Item((-1.0, -2.5, 3.0, 1.8)))
    net.boxes.append(Item((-20.0, -9.0, 40.0, 6.0)))
    new = Node(net, "new")
    placement.place_node(new)
    assert not any(overlaps(rect(new), i.rect) for i in net.boxes + net.notes)
    assert overlaps(rect(a), rect(a)) and not overlaps(rect(new), rect(a))
    assert new.pos[0] == 0.0 and new.pos[1] < -9.0


# -- the direction -----------------------------------------------------------

@pytest.mark.parametrize("way", ["vertical", "horizontal"])
def test_six_nodes_made_one_by_one_make_a_column_or_a_row(net, handler, direction, way):
    direction(way)
    for i in range(6):
        handler._handle_create_node({"parent": "/net", "type": "null", "name": "n%d" % i})
    xs = [n.pos[0] for n in net.kids]
    ys = [n.pos[1] for n in net.kids]
    if way == "vertical":
        assert len(set(xs)) == 1 and ys == sorted(ys, reverse=True) and len(set(ys)) == 6
    else:
        assert max(ys) - min(ys) < 1e-6 and xs == sorted(xs) and len(set(xs)) == 6
    assert_clear(net)


def test_creating_is_still_one_undo_step_and_moves_only_the_new_node(net, handler):
    artist = Node(net, "artist", (3.0, 3.0))
    handler._handle_create_node({"parent": "/net", "type": "null", "name": "n"})
    assert HOU.undos.labels == ["synapse_node_create"]
    assert net.kids[-1].moves == [1] and artist.moves == []


# -- wiring afterwards ---------------------------------------------------------

def _pair(handler, net):
    for name in ("merge", "grid"):
        handler._handle_create_node({"parent": "/net", "type": "null", "name": name})
    return net.kids[-2:]


def _connect(handler):
    handler._handle_connect_nodes({"source": "/net/grid", "target": "/net/merge"})


def test_a_target_made_before_its_input_moves_below_it(net, handler):
    merge, grid = _pair(handler, net)
    spot = grid.pos
    _connect(handler)
    assert merge.pos[1] < grid.pos[1] and grid.pos == spot
    assert HOU.undos.labels[-1] == "synapse_node_connect" and merge.moves[-1] == 1


@pytest.mark.parametrize("touched", ["moved", "boxed", "feeds", "artist_input"])
def test_a_target_that_may_be_the_artists_stays(net, handler, touched):
    merge, grid = _pair(handler, net)
    other = Node(net, "other", (9.0, 9.0))
    if touched == "moved":
        merge.pos = (merge.pos[0] + 0.5, merge.pos[1])
    elif touched == "boxed":
        merge.box = object()
    elif touched == "feeds":
        other.setInput(0, merge)
    else:
        merge.setInput(1, other)
    before = {n: n.pos for n in net.kids}
    _connect(handler)
    assert {n: n.pos for n in net.kids} == before


def test_a_later_node_with_the_same_path_is_not_ours(net, handler):
    merge, grid = _pair(handler, net)
    spot = merge.pos
    merge.destroy()
    artist = Node(net, "merge", spot)
    _connect(handler)
    assert artist.pos == spot


# -- wired into a chain that was there -------------------------------------------

@pytest.fixture
def request_record():
    from synapse.core import request_scope
    record = request_scope.begin("test")
    yield record
    request_scope.end(record)


class Chain:
    """The artist's a -> b, and calls that carry this request's record."""

    def __init__(self, net, handler, record, way, gap=None):
        self.net, self.handler, self.record = net, handler, record
        step = gap or (1.2 if way == "vertical" else 3.5)
        self.a = Node(net, "a", (2.0, 7.0))
        self.b = Node(net, "b", (2.0, 7.0 - step) if way == "vertical" else (2.0 + step, 7.0))
        self.b.setInput(0, self.a)
        self.before = (self.a.pos, self.b.pos)

    def make(self, name):
        out = self.handler._handle_create_node({"parent": "/net", "type": "null", "name": name})
        self.record.record([out["path"]])
        return self.net.kids[-1]

    def wire(self, *pairs, record=True):
        for source, target, *index in pairs:
            payload = {"source": "/net/" + source, "target": "/net/" + target,
                       "target_input": index[0] if index else 0}
            if record:
                payload["_synapse_request_scope"] = self.record.token
            self.handler._handle_connect_nodes(payload)
        assert (self.a.pos, self.b.pos) == self.before
        assert self.a.moves == [] and self.b.moves == []


ORDERS = [[("a", "n"), ("n", "b")], [("n", "b"), ("a", "n")]]


@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("way,spot", [("vertical", (2.0, 6.4)), ("horizontal", (3.75, 7.0))])
def test_a_node_wired_into_a_chain_moves_between_its_ends(
        net, handler, direction, request_record, order, way, spot):
    direction(way)
    chain = Chain(net, handler, request_record, way)
    new = chain.make("n")
    chain.wire(*order)
    assert new.pos == pytest.approx(spot)
    assert set(HOU.undos.labels[1:]) == {"synapse_node_connect"} and set(new.moves) == {1}
    assert_clear(net)


@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("way,gap,spot", [("vertical", 0.6, (5.5, 7.0)),
                                          ("horizontal", 1.5, (2.0, 5.8))])
def test_with_no_room_between_it_sits_beside_the_wire_level_with_its_input(
        net, handler, direction, request_record, order, way, gap, spot):
    direction(way)
    chain = Chain(net, handler, request_record, way, gap)
    new = chain.make("n")
    chain.wire(*order)
    assert new.pos == pytest.approx(spot)
    assert_clear(net)


def test_a_note_or_a_box_in_the_gap_is_not_covered(net, handler, request_record):
    chain = Chain(net, handler, request_record, "vertical", 3.0)
    net.notes.append(Item((1.5, 5.3, 2.0, 1.0)))
    net.boxes.append(Item((5.0, 6.5, 2.0, 1.0)))
    chain.make("n")
    chain.wire(*ORDERS[0])
    assert_clear(net)


@pytest.mark.parametrize("order", list(itertools.permutations([("a", "n"), ("n", "m"), ("m", "b")])))
def test_two_nodes_wired_in_end_up_by_the_chain(net, handler, request_record, order):
    chain = Chain(net, handler, request_record, "vertical")
    n, m = chain.make("n"), chain.make("m")
    chain.wire(*order)
    assert m.pos[1] < n.pos[1] and m.pos[0] == n.pos[0]
    assert abs(n.pos[1] - 7.0) <= 1.2 + 1e-6 and n.pos[1] - m.pos[1] <= 1.2 + 1e-6
    assert_clear(net)


def test_a_second_input_that_is_new_does_not_pull_it_away(net, handler, request_record):
    chain = Chain(net, handler, request_record, "vertical")
    side, new = chain.make("side"), chain.make("n")
    spot = side.pos
    chain.wire(("a", "n"), ("side", "n", 1), ("n", "b"))
    assert new.pos == pytest.approx((2.0, 6.4)) and side.pos == spot


@pytest.mark.parametrize("why", ["moved", "boxed", "other_request", "no_record", "tidied",
                                 "laid_out", "moved_between_wires"])
def test_a_node_that_is_not_loose_and_ours_stays(net, handler, request_record, why):
    chain = Chain(net, handler, request_record, "vertical")
    new = chain.make("n")
    if why in ("moved", "tidied"):
        new.pos = (9.0, 2.0)
    elif why == "boxed":
        new.box = object()
    elif why == "other_request":
        request_record.forget("/net/n")
    elif why == "laid_out":
        placement.arrange_new([new])
    elif why == "moved_between_wires":
        chain.wire(("a", "n"))
        new.pos = (9.0, 2.0)
    spot = new.pos
    chain.wire(*ORDERS[0], record=why != "no_record")
    assert new.pos == spot


def test_a_rewired_node_follows_its_new_input_and_an_unwired_one_stays(net, handler, request_record):
    chain = Chain(net, handler, request_record, "vertical")
    Node(net, "c", (20.0, 7.0))
    new = chain.make("n")
    chain.wire(("a", "n"))
    spot = new.pos
    new.links.clear()
    assert new.pos == spot
    chain.wire(("c", "n"))
    assert new.pos == pytest.approx((20.0, 5.8))


# -- groups ----------------------------------------------------------------------

@pytest.mark.parametrize("way", ["vertical", "horizontal"])
def test_a_new_graph_lands_whole_in_free_space(net, direction, way):
    direction(way)
    artist = [Node(net, "a%d" % i, (i * 0.7, -i * 0.9)) for i in range(5)]
    before = [n.pos for n in artist]
    a, b, m = (Node(net, n, size=s) for n, s in (("x", (W, 4.0)), ("y", (W, H)), ("m", (W, 2.0))))
    m.setInput(0, a)
    m.setInput(1, b)
    assert placement.arrange_new([m, a, b])
    assert [n.pos for n in artist] == before
    for p, q in itertools.combinations(net.kids[-3:] + artist[-1:], 2):
        assert not overlaps(rect(p), rect(q))
    if way == "vertical":
        assert m.pos[1] < min(a.pos[1], b.pos[1])
    else:
        assert m.pos[0] > max(a.pos[0], b.pos[0])


def test_waiting_nodes_are_not_taken_for_obstacles(net):
    chain = [Node(net, n) for n in "abc"]
    chain[1].setInput(0, chain[0])
    chain[2].setInput(0, chain[1])
    assert placement.place_nodes([chain[0], None, *chain[1:]])
    assert len({n.pos[0] for n in chain}) == 1
    assert [n.pos[1] for n in chain] == sorted((n.pos[1] for n in chain), reverse=True)


def test_a_host_that_refuses_never_raises(net):
    class Broken:
        def __getattr__(self, name):
            raise RuntimeError(name)
    for call in (placement.place_node, placement.arrange_children):
        call(Broken())
    assert placement.place_node(Broken()) is False
    assert placement.replace_after_connect(Broken(), Broken()) is False


def test_random_networks_never_overlap():
    import random
    rng = random.Random(9)
    for _ in range(150):
        blocks = [(rng.uniform(-9, 9), rng.uniform(-9, 9), rng.uniform(.3, 6), rng.uniform(.2, 5))
                  for _ in range(rng.randint(1, 25))]
        for way in ("vertical", "horizontal"):
            for kw in ({"inputs": blocks[:2]}, {"outputs": blocks[:1]}, {"last": blocks[0]}, {}):
                size = (rng.uniform(.5, 3), rng.uniform(.2, 3))
                spot = placement.free_position(size, blocks, way, **kw)
                assert not any(overlaps((*spot, *size), b) for b in blocks)


# -- ratchet -----------------------------------------------------------------------

# Calls that rearrange a whole network. Recipe and planner code strings are not
# calls and are not counted here.
ALLOWED = {
    "farm/native_driver.py": 1,                     # its own empty scene in a farm process
}


def test_no_live_code_lets_houdini_shove_the_artists_nodes():
    found = {}
    for path in SOURCE.rglob("*.py"):
        for call in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                    and call.func.attr in ("moveToGoodPosition", "layoutChildren")):
                name = path.relative_to(SOURCE).as_posix()
                found[name] = found.get(name, 0) + 1
    assert found == ALLOWED, "use synapse.server.node_placement instead"
