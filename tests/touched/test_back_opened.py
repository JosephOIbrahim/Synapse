"""Undoing everything, part two: SYNAPSE's settings since the scene was opened, past the node's own 60 records, and never
over what the artist typed."""
import random

import pytest

from synapse.touched import back, capture, record
from tests.touched import made
from tests.touched.made import NOW
from tests.touched.test_back import box, hand, take, values  # noqa: F401


@pytest.fixture(autouse=True)
def watched(scene):
    capture.watch(scene.hou)


def changed(scene, node, values):
    return made.changed(scene, node, values, run=capture.run())


def opened(scene, node=None):
    with scene.read_only():
        return back.plan(scene.hou, node, back.OPENED, NOW)


@pytest.mark.parametrize("window", [back.ALL, back.OPENED])
@pytest.mark.parametrize("edits", [59, 60, 61, 200])
def test_more_edits_than_a_node_keeps_go_back_to_the_first_value(scene, box, edits, window):
    for n in range(edits):
        changed(scene, box, {"sizex": 2.0 + n})
    plan, (done, left) = take(scene, box, window)
    assert values(box, "sizex") == [1.0] and len(done) == 1 and not left and not plan.left


def test_a_setting_whose_only_record_fell_off_goes_back_too(scene, box):
    changed(scene, box, {"sizey": 9.0})
    for n in range(80):
        changed(scene, box, {"sizex": 2.0 + n})
    take(scene, box, back.OPENED)
    assert values(box, "sizex", "sizey") == [1.0, 1.0]


def test_a_value_typed_before_the_oldest_record_is_where_it_stops(scene, box):
    for n in range(30):
        changed(scene, box, {"sizex": 2.0 + n})
    hand(scene, box, sizex=500.0)
    for n in range(70):
        changed(scene, box, {"sizex": 600.0 + n})
    take(scene, box, back.OPENED)
    assert values(box, "sizex") == [500.0]


def test_a_changed_setting_is_held_out_with_all_three_values(scene, box):
    changed(scene, box, {"sizex": 5.0, "sizey": 6.0})
    hand(scene, box, sizex=7.0)
    plan = opened(scene)
    assert [i.setting for i in plan.items] == ["sizey"] and not plan.left
    mine, = plan.mine
    assert [s["raw"] for s in (mine.now, mine.ours, mine.then)] == [7.0, 5.0, 1.0]
    back.do(plan, scene.hou)
    assert values(box, "sizex", "sizey") == [7.0, 1.0]


def test_an_earlier_opening_is_left_out(scene, box, monkeypatch):
    changed(scene, box, {"sizex": 5.0})
    monkeypatch.setattr(capture, "RUN", "f" * 32)
    changed(scene, box, {"sizey": 6.0})
    plan = opened(scene)
    assert [i.setting for i in plan.items] == ["sizey"]


@pytest.mark.parametrize("after", [0, 75])
@pytest.mark.parametrize("undone", [1, 2, 3])
def test_what_was_undone_in_houdini_is_no_change_of_the_artists(scene, box, undone, after):
    """Undo takes the value and the node's record back. The log's line stays, and mustn't be read as something typed."""
    changed(scene, box, {"sizex": 5.0})
    with scene.building():
        kept = box.userData(record.KEY)
    for n in range(undone):
        changed(scene, box, {"sizex": 20.0 + n})
    with scene.building():
        box.parm("sizex").set(5.0)
        box.setUserData(record.KEY, kept)
    for n in range(after):
        changed(scene, box, {"sizex": 100.0 + n})
    plan, (done, left) = take(scene, box, back.OPENED)
    if not after:
        assert values(box, "sizex") == [1.0] and not plan.mine and not plan.left and not left
        return
    asked, = plan.mine                  # the log alone can't tell an undone edit from a live one, so it is asked about
    assert not asked.sure and asked.then["raw"] == 1.0 and not plan.items and values(box, "sizex") == [174.0]


@pytest.mark.parametrize("more", [0, 75])
@pytest.mark.parametrize("work, mine", [
    ((2, 3, "undo", "3"), (3, 1)),                      # the artist types what was undone
    ((2, 3, "2"), (2, 1)),                              # or SYNAPSE's value from before its last
    ((2, 3, "5", 6, "2"), (2, 5))])                     # and had typed something in between
def test_a_typed_value_that_looks_like_synapses_is_asked_about(scene, box, work, mine, more):
    kept = []
    for step in work:
        if step == "undo":
            value, data = kept.pop()
            with scene.building():
                box.parm("sizex").set(value)
                box.setUserData(record.KEY, data)
            continue
        kept.append((box.parm("sizex").eval(), box.userData(record.KEY)))
        hand(scene, box, sizex=float(step)) if isinstance(step, str) else changed(scene, box, {"sizex": float(step)})
    for n in range(more):
        changed(scene, box, {"sizey": 10.0 + n})
    plan = opened(scene)
    asked, = [i for i in plan.mine if i.setting == "sizex"]
    assert (asked.now["raw"], asked.then["raw"]) == mine and "sizex" not in {i.setting for i in plan.items}


def test_a_part_taken_back_keeps_the_order_of_what_is_left(scene, box):
    changed(scene, box, {"sizex": 2.0, "sizey": 5.0})
    changed(scene, box, {"sizey": 9.0})
    hand(scene, box, sizey=100.0)
    take(scene, box, back.OPENED)
    asked, = opened(scene).mine
    assert asked.ours["raw"] == 9.0
    hand(scene, box, sizey=5.0)
    assert not opened(scene).items


def test_a_part_taken_back_of_a_record_the_node_no_longer_has(scene, box):
    changed(scene, box, {"sizex": 2.0, "sizey": 5.0})
    for n in range(70):
        changed(scene, box, {"sizex": 20.0 + n})
    changed(scene, box, {"sizey": 9.0})
    hand(scene, box, sizex=500.0)
    take(scene, box, back.OPENED)
    asked, = opened(scene).mine
    assert values(box, "sizey") == [1.0] and (asked.setting, asked.ours["raw"], asked.then["raw"]) == ("sizex", 89.0, 1.0)


@pytest.mark.parametrize("edits", [5, 70])
def test_asked_again_there_is_nothing_left(scene, box, edits):
    for n in range(edits):
        changed(scene, box, {"sizex": 2.0 + n})
    take(scene, box, back.OPENED)
    plan = opened(scene)
    assert not plan.items and not plan.mine and not plan.left


def test_after_the_undo_a_setting_that_reads_differently_is_found(scene, box):
    changed(scene, box, {"sizex": 5.0, "sizey": 6.0})
    hand(scene, box, sizex=1.0, sizey=1.0)
    assert back.unlike(scene.hou) == (2, [])
    hand(scene, box, sizey=2.0)                         # a node's own answer to the undo
    count, (item,) = back.unlike(scene.hou)
    assert count == 2 and (item.setting, item.now["raw"], item.then["raw"]) == ("sizey", 2.0, 1.0)


@pytest.mark.parametrize("seed", range(60))
def test_random_work_never_loses_what_the_artist_typed(scene, box, seed):
    """The artist's last word on a setting stays, whatever SYNAPSE did before or after; the rest goes to the start."""
    rng, last, value = random.Random(seed), {}, 10.0
    names = ("sizex", "sizey", "sizez")
    for _ in range(rng.choice((8, 40, 130))):
        name, value = rng.choice(names), value + 1.0
        if rng.random() < 0.15:
            hand(scene, box, **{name: value})
            last[name] = value
        else:
            changed(scene, box, {name: value})
    plan = opened(scene)
    asked = {i.setting for i in plan.mine}
    before = dict(zip(names, values(box, *names)))
    back.do(plan, scene.hou)
    for name, now in zip(names, values(box, *names)):
        if name in asked:
            assert now == before[name] == last[name]
        elif name not in {p.rsplit("/", 1)[-1] for p, _ in plan.left}:
            assert now == last.get(name, 1.0)
        else:
            assert now == before[name]
