"""The rule itself, on bare graphs: a reason counts only when it is on every way."""
from synapse.dive.why_checks import found
from synapse.dive.measured import READ
from synapse.dive.why_ways import BLOCKED, UNSURE, Ways, judge


def graph(*hops, blind=()):
    ways = Ways()
    for hop in hops:
        up, down, *state = hop.split() if isinstance(hop, str) else hop
        check = found("bypass", f"{up} stops", up, ground=READ) if state == [BLOCKED] else None
        ways.add(up, down, *(state or ["open"]), check)
    ways.blind.update({b: "code" for b in blind})
    return ways


def test_one_block_on_the_only_way_stops_it():
    v = judge(graph("a b", "b c blocked", "c out"), ["a"], "out")
    assert v.stopped and [h.up for h in v.stops] == ["b"] and v.way == ("a", "b", "c")


def test_a_second_open_way_clears_the_first():
    v = judge(graph("a b", "b out blocked", "a c", "c out"), ["a"], "out")
    assert not v.stopped and v.open_way == ("a", "c", "out") and [h.up for h in v.aside] == ["b"]


def test_an_unsure_way_is_enough_to_not_say_it():
    v = judge(graph("a out blocked", "a c", "c out unsure"), ["a"], "out")
    assert not v.stopped and v.unsure_way and not v.open_way


def test_two_ways_stopped_by_two_things_name_both():
    v = judge(graph("a b", "b out blocked", "a c", "c out blocked"), ["a"], "out")
    assert v.stopped and {h.up for h in v.stops} == {"b", "c"}


def test_only_the_first_stop_on_a_way_is_named():
    v = judge(graph("a b blocked", "b c", "c out blocked"), ["a"], "out")
    assert v.stopped and [h.up for h in v.stops] == ["a"]


def test_a_block_on_a_side_branch_is_not_mentioned():
    v = judge(graph("a out", "a side blocked", "x out blocked"), ["a"], "out")
    assert v.open_way and not v.stops and not v.aside


def test_a_blind_place_the_output_listens_to_takes_the_proof_away():
    assert not judge(graph("a b blocked", "b out", "p out", blind=["p"]), ["a"], "out").stopped
    assert judge(graph("a b blocked", "b out", "p b blocked", blind=["q"]), ["a"], "out").stopped


def unconnected(verdict):
    return not verdict.known and not verdict.hidden


def test_not_connected_needs_everything_read():
    assert unconnected(judge(graph("x out"), ["a"], "out"))
    assert not unconnected(judge(graph("x out", blind=["x"]), ["a"], "out"))
    cut = graph("x out")
    cut.cut_short = "more than 10 nodes"
    assert not unconnected(judge(cut, ["a"], "out"))


def test_the_same_pair_over_two_wires():
    """A switch fed twice by one node: the picked input is open, the other one blocked."""
    v = judge(graph("a s", "a s blocked", "s out"), ["a"], "out")
    assert v.open_way and not v.stopped


def test_loops_end():
    assert judge(graph("a b", "b a", "b out"), ["a"], "out").open_way
    assert UNSURE == "unsure"
