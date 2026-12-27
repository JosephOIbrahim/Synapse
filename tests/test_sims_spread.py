"""A pile that runs out along one level axis only is not a pile."""
import random

from synapse.sims import qc


def _fall(sx, sz, n=1000, up=1, drop=-0.8):
    rng = random.Random(1)
    before = [[rng.uniform(-0.2, 0.2) for _ in range(3)] for _ in range(n)]
    after = [list(p) for p in before]
    level = [a for a in range(3) if a != up]
    for p in after:
        p[up] += drop
        p[level[0]] *= 1 + sx
        p[level[1]] *= 1 + sz
    return before, after


def test_a_round_pile_passes():
    assert qc.check_spreads_both_ways(*_fall(2.0, 1.8))["ok"]
    assert qc.check_spreads_both_ways(*_fall(2.0, 1.8, up=2), up=2)["ok"]


def test_one_way_sand_fails_where_the_other_checks_pass():
    before, after = _fall(2.0, 0.0)             # as measured in Houdini on the processor
    limits = {"box_min": [-2, -2, -2], "box_max": [2, 2, 2], "floor_y": -1.1}
    assert qc.check_not_stuck(before, after)["ok"]
    assert qc.check_bounds_within(after, limits["box_min"], limits["box_max"])["ok"]
    assert qc.check_floor(after, limits["floor_y"])["ok"]
    got = qc.check_spreads_both_ways(before, after)
    assert not got["ok"] and "z=0 " in got["detail"]
    assert not qc.check_spreads_both_ways(*_fall(0.0, 2.0))["ok"]


def test_a_tilted_few_grains_do_not_hide_it():
    before, after = _fall(2.0, 0.0)
    for p in after[:20]:                        # 2 percent of the grains strayed
        p[2] += 1.0
    assert not qc.check_spreads_both_ways(before, after)["ok"]


def test_a_block_that_only_falls_and_unlike_frames_fail():
    before, after = _fall(0.0, 0.0)
    assert not qc.check_spreads_both_ways(before, after)["ok"]
    assert not qc.check_spreads_both_ways(before, after[:-1])["ok"]
    assert not qc.check_spreads_both_ways([], [])["ok"]
