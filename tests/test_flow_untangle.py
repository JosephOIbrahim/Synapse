"""Fewer crossed wires in Flow: the count, the layout it picks, and what it must keep."""
import random

import pytest

from synapse.server import network_flow as flow
from synapse.server.flow_untangle import MAX_WIRES, cost, stepped, tangle
from test_network_flow import Box, Hou, _empty_record, paths  # noqa: F401

BOTH = pytest.mark.parametrize("direction", ["vertical", "horizontal"])
SHOT = ("matlib>a_mtl matlib>b_mtl matlib>c_mtl a>a_mtl b>b_mtl c>c_mtl a_mtl>assets b_mtl>assets "
        "c_mtl>assets key>lights fill>lights rim>lights dome>lights assets>shot lights>shot "
        "camera>shot shot>settings camera>settings settings>render settings>preview")
MERGE = " ".join("p%02d>x%02d x%02d>all" % (i, i, i) if i % 3 else "p%02d>all" % i
                 for i in range(14)) + " all>out"
SKIPS = "in>a a>b b>c c>solve in>solve rest>b rest>post solve>post side>vdb vdb>solve post>out in>out"
SHAPES = pytest.mark.parametrize("text", [SHOT, MERGE, SKIPS], ids=["shot", "merge", "skips"])


def wires(text):
    count, found = {}, []
    for pair in text.split():
        a, b = pair.split(">")
        found.append({"from": a, "to": b, "input": count.get(b, 0)})
        count[b] = count.get(b, 0) + 1
    return found


def tiles(connections, size=(2.4, 0.28)):
    return {n: size for e in connections for n in (e["from"], e["to"])}


def plain(connections, sizes, direction, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(flow, "MAX_WIRES", -1)
        return flow.plan_flow(list(sizes), connections, direction, sizes=sizes)


def overlaps(corners, sizes):
    rects = [(*c, *sizes[n]) for n, c in corners.items()]
    return [1 for i, (x, y, w, h) in enumerate(rects) for X, Y, W, H in rects[i + 1:]
            if x < X + W - 1e-6 and X < x + w - 1e-6 and y < Y + H - 1e-6 and Y < y + h - 1e-6]


# -- the count --------------------------------------------------------------------

@pytest.mark.parametrize("smooth", [True, False])
def test_the_count_sees_a_crossing_and_a_wire_behind_a_node(smooth):
    size = (1.0, 0.3)
    pair = [{"from": "a", "to": "d"}, {"from": "b", "to": "c"}]
    spots = {"a": (0, 4), "b": (3, 4), "c": (0, 0), "d": (3, 0)}
    sizes = dict.fromkeys(spots, size)
    assert tangle(spots, sizes, pair, smooth=smooth) == (1, 0)
    assert tangle({**spots, "c": (3, 0), "d": (0, 0)}, sizes, pair, smooth=smooth) == (0, 0)
    chain = {"a": (0, 4), "between": (0, 2), "c": (0, 0)}
    assert tangle(chain, dict.fromkeys(chain, size), [{"from": "a", "to": "c"}],
                  smooth=smooth) == (0, 1)


def test_wires_that_leave_one_output_together_do_not_cross():
    spots = {"a": (0, 4), "b": (0, 0), "c": (3, 0)}
    assert tangle(spots, dict.fromkeys(spots, (1.0, 0.3)),
                  [{"from": "a", "to": "b"}, {"from": "a", "to": "c"}]) == (0, 0)


# -- the layout -------------------------------------------------------------------

@BOTH
@SHAPES
def test_a_tangled_network_gets_less_tangled_and_keeps_its_direction(text, direction, monkeypatch):
    connections = wires(text)
    sizes = tiles(connections)
    before = plain(connections, sizes, direction, monkeypatch)
    after = flow.plan_flow(list(sizes), connections, direction, sizes=sizes)
    assert cost(after, sizes, connections) <= 0.75 * cost(before, sizes, connections)
    assert not overlaps(after, sizes)
    for edge in connections:
        (ax, ay), (bx, by) = after[edge["from"]], after[edge["to"]]
        assert ay > by if direction == "vertical" else ax < bx


@BOTH
def test_a_merge_with_many_inputs_has_no_crossing_left(direction):
    connections = wires(MERGE)
    sizes = tiles(connections)
    assert tangle(flow.plan_flow(list(sizes), connections, direction, sizes=sizes),
                  sizes, connections) == (0, 0)


def test_a_merge_laid_out_left_to_right_sits_a_full_row_below_its_inputs():
    # Houdini 22.0.508 took the lowest wire down, up and down again when the merge was level with it.
    connections = wires(MERGE)
    sizes = tiles(connections)
    after = flow.plan_flow(list(sizes), connections, "horizontal", sizes=sizes)
    inputs = [after[e["from"]][1] for e in connections if e["to"] == "all"]
    assert after["all"][1] + sizes["all"][1] <= min(inputs) - 0.9


@BOTH
@pytest.mark.parametrize("seed", range(6))
def test_any_graph_is_never_more_tangled_than_the_plain_layout(seed, direction, monkeypatch):
    rng = random.Random(seed)
    connections = wires(" ".join(
        "n%d>n%d" % (rng.randrange(i), i) for i in range(1, 16) for _ in range(rng.randint(1, 2))))
    sizes = {n: (rng.uniform(1, 4), rng.uniform(0.3, 2)) for n in tiles(connections)}
    before = plain(connections, sizes, direction, monkeypatch)
    after = flow.plan_flow(list(sizes), connections, direction, sizes=sizes)
    assert cost(after, sizes, connections) <= cost(before, sizes, connections)
    assert not overlaps(after, sizes)


@BOTH
def test_a_network_with_no_tangle_or_too_many_wires_keeps_the_plain_layout(direction, monkeypatch):
    many = wires(" ".join("a%d>b%d" % (i * 7 % 40, i // 4) for i in range(MAX_WIRES + 1)))
    for connections in (wires("a>b b>c b>d"), many):
        sizes = tiles(connections)
        assert (flow.plan_flow(list(sizes), connections, direction, sizes=sizes)
                == plain(connections, sizes, direction, monkeypatch))


@BOTH
def test_nodes_with_no_wire_stay_beside_the_untangled_ones(direction):
    connections = wires(SHOT)
    sizes = {**tiles(connections), "loose1": (2.4, 0.28), "loose2": (2.4, 0.28)}
    after = flow.plan_flow(list(sizes), connections, direction, sizes=sizes)
    assert not overlaps(after, sizes)
    axis = 1 if direction == "horizontal" else 0
    wired = [c[axis] for n, c in after.items() if not n.startswith("loose")]
    loose = [c[axis] for n, c in after.items() if n.startswith("loose")]
    assert max(loose) < min(wired) if axis else min(loose) > max(wired)


def test_steps_are_not_used_where_a_wire_would_run_back():
    def steps(text):
        connections = wires(text)
        order = sorted(tiles(connections))      # the names below run upstream first
        return stepped(order, connections, tiles(connections), spacing=(1.2, 3.5), margin=(0.4, 0.6))
    assert steps("a>c b>c c>d")
    assert steps("a>c b>c c>d a>e") is None     # c's stretch holds a, and e starts at the left


def test_a_material_is_judged_by_wires_on_its_sides(monkeypatch):
    connections = wires("uv>base uv>rough uv>bump noise>mix base>mix mix>surface metal>surface "
                        "rough>surface bump>surface surface>out bump>out")
    sizes = tiles(connections, (1.7, 1.6))
    before = plain(connections, sizes, "horizontal", monkeypatch)
    after = flow.plan_flow(list(sizes), connections, "horizontal", sizes=sizes, sideways_wires=True)
    assert cost(after, sizes, connections, True) < cost(before, sizes, connections, True)
    assert not overlaps(after, sizes)


# -- what Flow promises -----------------------------------------------------------

def tangled(hou):
    nodes = {}
    for edge in wires(SHOT):
        for name in (edge["from"], edge["to"]):
            if name not in nodes:
                nodes[name] = hou.add("/stage/" + name)
        nodes[edge["to"]].sources.append(nodes[edge["from"]])
    return list(nodes.values())


@BOTH
def test_untangling_is_one_undo_step_and_a_second_flow_moves_nothing(direction):
    hou = Hou()
    nodes = tangled(hou)
    other = hou.add("/stage/other", pos=(3.0, -3.0))
    assert flow.apply_flow(hou, "/stage", paths(nodes), direction)["status"] == "updated"
    settled = [n.pos for n in nodes]
    assert other.pos == (3.0, -3.0) and len(hou.undos.labels) == 1
    assert flow.apply_flow(hou, "/stage", paths(nodes), direction)["status"] == "unchanged"
    assert [n.pos for n in nodes] == settled and len(hou.undos.labels) == 1


@BOTH
def test_boxes_keep_a_stretch_of_their_own(direction):
    hou = Hou()
    nodes = tangled(hou)
    lights = [n for n in nodes if n.path().rpartition("/")[2] in ("key", "fill", "rim", "dome", "lights")]
    hou.boxes = [Box(*lights)]
    flow.apply_flow(hou, "/stage", paths(nodes), direction)
    axis = 0 if direction == "horizontal" else 1
    inside = [n.pos[axis] for n in lights]
    others = [n.pos[axis] for n in nodes if n not in lights]
    assert not [p for p in others if min(inside) <= p <= max(inside)]
    assert hou.boxes[0].fits == 1
