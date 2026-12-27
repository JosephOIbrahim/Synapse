"""A node put between two of the artist's nodes stays in line with them when the network is tidied.

In a window (22.0.508) it was placed between them and then moved 3 units aside: tidying kept the
step between new nodes, 1 unit, from nodes that stay 1 unit apart.
"""
import pytest

from synapse.server import network_flow as flow

TILE = (1.9, 0.2824)
CHAIN = {"box": (0.0, 0.0), "move": (0.0, -1.0), "normal": (0.0, -2.0)}


def aside(corner, direction="vertical", chained=True, others=CHAIN):
    return flow.step_aside({"smooth": corner}, {"smooth": TILE}, [(*c, *TILE) for c in others.values()],
                           direction, chained)["smooth"]


def test_between_two_nodes_it_stays_in_line():
    assert aside((0.0, -0.5)) == (0.0, -0.5)
    assert aside((3.5, 0.0), "horizontal", others={"a": (0.0, 0.0), "b": (7.0, 0.0)}) == (3.5, 0.0)


def test_where_it_does_not_fit_it_still_steps_aside():
    assert aside((0.0, -0.9))[0] >= 3.0


def test_nodes_that_are_in_no_chain_keep_the_full_step():
    assert aside((0.0, -0.5), chained=False)[0] >= 3.0


class N:
    def __init__(self):
        self.ins, self.outs = [], []

    def inputs(self): return self.ins
    def outputs(self): return self.outs


@pytest.mark.parametrize("before, after, chained", [(1, 1, True), (1, 0, False), (0, 1, False)])
def test_a_chain_needs_an_artists_node_on_both_ends(before, after, chained):
    a, new, b = N(), N(), N()
    new.ins, new.outs = [a] * before, [b] * after
    assert flow.in_a_chain([new]) is chained
    assert flow.in_a_chain([a, new, b]) is False
