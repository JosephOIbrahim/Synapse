"""What an artist calls a thing, and the thing: each rule and its opposite."""
from __future__ import annotations

import time

import pytest

from synapse.scene_recipes.contract import NodeFact, PrimFact
from synapse.scene_recipes.names import Known, _index, find, known, mentions


def prims(*rows):
    """"/world/chair" is an Xform; "/world/chair/mesh_0 Mesh" names its type."""
    return known([PrimFact(*(row.split() + ["Xform"])[:2]) for row in rows])


def nodes(*rows):
    return known(nodes=[NodeFact(*row.split()) for row in rows])


ROOM = prims("/world", "/world/chair", "/world/chair/mesh_0 Mesh", "/world/lamp", "/world/lamp/base Mesh",
             "/world/lamp/shade Mesh", "/world/table_01", "/world/table_01/top Mesh", "/cameras Scope",
             "/cameras/cam_main Camera", "/cameras/cam_close Camera", "/lights Scope",
             "/lights/key RectLight", "/lights/fill RectLight")


def one(match):
    assert match.status == "one" and match.options == (match.path,), match
    return match.path


def many(match):
    assert match.status == "many" and match.path is None, match
    return set(match.options)


def none(match):
    assert (match.status, match.path, match.options) == ("none", None, ()) and match.why, match
    return match.why


def test_known_takes_facts_and_unreadable_lists():
    assert known([PrimFact("/a", "Xform")], [NodeFact("/stage/b", "null")]) == (
        Known("/a", "Xform", "prim"), Known("/stage/b", "null", "node"))
    assert known(None, None) == ()


@pytest.mark.parametrize("phrase, path", [
    ("the chair", "/world/chair"), ("chair", "/world/chair"), ("The CHAIR.", "/world/chair"),
    ("cam_main", "/cameras/cam_main"), ("cam main", "/cameras/cam_main"), ("cam-main", "/cameras/cam_main"),
    ("the lamp base", "/world/lamp/base"), ("the lamp's base", "/world/lamp/base"),
    ("the base of the lamp", "/world/lamp/base"), ("lamp/base", "/world/lamp/base"),
    ("/world/lamp/base", "/world/lamp/base"), ("the /world/chair prim", "/world/chair"),
    ("/World/Chair", "/world/chair"), ("the table", "/world/table_01"), ("table 1", "/world/table_01"),
    ("the tables", "/world/table_01"), ("the key light", "/lights/key"), ("key", "/lights/key"),
    ("the lights", "/lights"), ("the chair prim", "/world/chair"),
])
def test_one(phrase, path):
    assert one(find(phrase, ROOM)) == path


@pytest.mark.parametrize("phrase", [
    "", "   ", "the", "the sofa", "everything", "table 2", "/world/sofa", "/world/chai", "chair base",
    "the thing", "/world/chair and /world/lamp", "the chair node", "it",
])
def test_none(phrase):
    none(find(phrase, ROOM))


def test_two_equal_candidates_are_both_named():
    things = prims("/world/chair", "/props/chair")
    assert many(find("the chair", things)) == {"/world/chair", "/props/chair"}
    things = prims("/world/lamp", "/world/lamp/base Mesh", "/props/lamp_base")
    assert many(find("the lamp base", things)) == {"/world/lamp/base", "/props/lamp_base"}
    assert one(find("lamp_base", things)) == "/props/lamp_base"       # spelled as it is


def test_a_parent_name_tells_two_apart():
    things = prims("/world/chair_1", "/world/chair_1/seat Mesh", "/world/chair_2", "/world/chair_2/seat Mesh")
    assert len(many(find("the seat", things))) == 2
    assert one(find("chair 2 seat", things)) == "/world/chair_2/seat"


def test_the_highest_prim_wins_over_its_own_descendants_only():
    things = prims("/world/chair", "/world/chair/geo", "/world/chair/geo/chair Mesh")
    assert one(find("the chair", things)) == "/world/chair"
    things = prims("/world/chair", "/world/chair_group/chair Mesh")
    assert len(many(find("the chair", things))) == 2


def test_trailing_digits():
    two = prims("/world/chair1", "/world/chair_02")
    assert many(find("the chair", two)) == {"/world/chair1", "/world/chair_02"}
    assert one(find("chair 2", two)) == "/world/chair_02"
    none(find("chair 3", two))
    none(find("chair 12", prims("/world/chair_1_2")))
    assert one(find("the chair", prims("/world/chair", "/world/chair1"))) == "/world/chair"
    assert one(find("chair1", prims("/world/chair1", "/world/chair_01"))) == "/world/chair1"
    assert len(many(find("chair 1", prims("/world/chair1", "/world/chair_01")))) == 2


def test_singular_and_plural():
    assert one(find("the chair", prims("/world/chairs"))) == "/world/chairs"
    assert one(find("the boxes", prims("/world/box"))) == "/world/box"
    assert one(find("shelves", prims("/world/shelf"))) == "/world/shelf"
    row = prims("/world/chairs", "/world/chairs/chair_1", "/world/chairs/chair_2")
    assert one(find("the chairs", row)) == "/world/chairs"
    assert many(find("the chair", row)) == {"/world/chairs/chair_1", "/world/chairs/chair_2"}
    assert many(find("all of the chairs", row)) == {"/world/chairs/chair_1", "/world/chairs/chair_2"}


def test_type_words():
    both = {"/cameras/cam_main", "/cameras/cam_close"}
    assert many(find("both cameras", ROOM)) == both
    assert many(find("the camera", prims("/a/left Camera", "/a/right Camera"))) == {"/a/left", "/a/right"}
    assert many(find("all lights", ROOM)) == {"/lights/key", "/lights/fill"}
    assert one(find("the camera", prims("/shot/cam_main Camera"))) == "/shot/cam_main"
    assert len(many(find("the camera", prims("/shot/camera1 Camera", "/shot/cam_main Camera")))) == 2
    assert find("both cameras", prims("/a Camera", "/b Camera", "/c Camera")).why.endswith("not two")
    none(find("the chair light", ROOM))


def test_types_accept_the_group_that_holds_one():
    assert one(find("the chair", ROOM, types={"Mesh"})) == "/world/chair"
    assert one(find("lamp shade", ROOM, types={"Mesh"})) == "/world/lamp/shade"
    assert "does not fit" in none(find("the chair", ROOM, types={"Camera"}))
    assert "does not fit" in none(find("the chair", prims("/world/chair"), types={"Mesh"}))


def test_a_camera_or_light_is_the_prim_inside_its_group():
    rig = prims("/world/cam_rig", "/world/cam_rig/lens Camera")
    assert one(find("the cam rig", rig, types={"Camera"})) == "/world/cam_rig/lens"
    assert many(find("the lights", ROOM, types={"RectLight"})) == {"/lights/key", "/lights/fill"}


def test_kinds():
    things = prims("/world/chair") + nodes("/stage/chair sopimport")
    assert many(find("the chair", things)) == {"/world/chair", "/stage/chair"}
    assert one(find("the chair", things, kinds={"node"})) == "/stage/chair"
    assert one(find("the chair", things, kinds=("prim",))) == "/world/chair"
    assert one(find("the chair node", things)) == "/stage/chair"
    assert one(find("the chair", things, types={"Xform"})) == "/world/chair"


@pytest.mark.parametrize("phrase", [
    "this", "this node", "the selected node", "the thing I've got selected", "what I picked", "my selection",
    "the current selection", "these nodes", "what's selected",
])
def test_the_selection(phrase):
    assert one(find(phrase, ROOM, selection=("/stage/chair",))) == "/stage/chair"
    assert many(find(phrase, ROOM, selection=("/stage/a", "/stage/b"))) == {"/stage/a", "/stage/b"}
    assert none(find(phrase, ROOM)) == "nothing is selected"
    none(find(phrase, ROOM, kinds={"prim"}, selection=("/stage/chair",)))


def test_a_name_with_this_or_selected():
    things = nodes("/stage/chair1 null", "/stage/chair2 null", "/stage/table null")
    picked = ("/stage/chair2",)
    assert one(find("this chair", things, selection=picked)) == "/stage/chair2"
    assert one(find("the selected chair", things, selection=picked)) == "/stage/chair2"
    assert one(find("this table", things, selection=picked)) == "/stage/table"
    none(find("the selected table", things, selection=picked))
    assert len(many(find("this chair", things))) == 2


def test_typos():
    for phrase in ("the chiar", "chai", "chairr", "chsir"):
        match = find(phrase, ROOM)
        assert one(match) == "/world/chair" and "typo" in match.why
    assert "typo" not in find("the chair", ROOM).why
    none(find("lammp", ROOM))                                          # four letters is too short
    none(find("chxxr", ROOM))
    none(find("crade", prims("/world/crate", "/world/grade")))        # two near names
    assert len(many(find("chiar", prims("/world/chair1", "/world/chair2")))) == 2
    none(find("chiar 3", prims("/world/chair1")))
    none(find("chair", prims("/world/chair", "/shot/chait Camera"), types={"Camera"}))
    none(find("the light", prims("/world/night")))                     # spelled right, and not here


def said(text, things=ROOM, **kw):
    found = mentions(text, things, **kw)
    assert all(a[1] <= b[0] for a, b in zip(found, found[1:]))
    return [(text[start:end], path) for start, end, path in found]


def test_mentions_names_and_paths():
    assert said("Move the lamp base to /world/chair, then look through cam_main.") == [
        ("lamp base", "/world/lamp/base"), ("/world/chair", "/world/chair"), ("cam_main", "/cameras/cam_main")]
    assert said("the chair's color and the lamp's base") == [
        ("chair", "/world/chair"), ("lamp's base", "/world/lamp/base")]
    assert said("Is it at /world/chair?") == [("/world/chair", "/world/chair")]
    assert said("put 'chair' by the TABLE") == [("chair", "/world/chair"), ("TABLE", "/world/table_01")]
    assert said("", ROOM) == said("nothing of note") == []


def test_mentions_does_not_read_names_inside_other_names():
    assert said("/world/chair/old and /props/lamp and chair_old and armchair") == []
    assert said("a lamp, base coat") == [("lamp", "/world/lamp")]


def test_mentions_leaves_out_what_is_unclear():
    things = prims("/world/chair1", "/world/chair2", "/world/lamp")
    assert said("the chair by the lamp", things) == [("lamp", "/world/lamp")]
    assert said("chair 2 by the lamp", things) == [("chair 2", "/world/chair2"), ("lamp", "/world/lamp")]
    assert said("the chiar", ROOM) == []


@pytest.mark.parametrize("word", ["key", "world", "light", "render", "geo", "out", "main"])
def test_everyday_words_need_the_or_an_exact_spelling(word):
    things = prims("/top/%s" % word, "/top/%s_a" % word)
    assert said("%s it, a %s for my %s" % (word, word, word), things) == []
    assert said("%ss" % word, things) == []
    assert said("move the %s" % word, things) == said("move this %s" % word, things) == [(word, "/top/" + word)]
    assert said("move /top/%s" % word, things) == [("/top/" + word, "/top/" + word)]
    assert said("move %s_a" % word, things) == [(word + "_a", "/top/%s_a" % word)]


def test_mentions_types():
    text = "aim cam_main at the chair"
    assert said(text, types={"Camera"}) == [("cam_main", "/cameras/cam_main")]
    assert said(text, types={"Mesh"}) == [("chair", "/world/chair")]
    things = ROOM + nodes("/stage/chair null")
    assert said("the chair", things) == []
    assert said("the chair", things, types={"Mesh"}) == [("chair", "/world/chair")]


def test_ten_thousand_prims_stay_quick():
    rows = [PrimFact("/world", "Xform"), PrimFact("/world/lamp", "Xform"), PrimFact("/world/lamp/base", "Mesh")]
    for i in range(3333):
        chair = "/world/set_%d/chair_%04d" % (i % 40, i)
        rows += [PrimFact(chair, "Xform"), PrimFact(chair + "/seat", "Mesh"), PrimFact(chair + "/leg%d_wood" % i, "Mesh")]
    things = known(rows)
    text = "move the lamp base next to chair 17, then aim cam_main at /world/set_1/chair_0001"
    asks = [lambda: find("the lamp base", things), lambda: find("the zeppelin", things),
            lambda: find("chairs", things, types={"Mesh"}), lambda: mentions(text, things)]
    for ask in asks:
        first, again = [], []
        for _ in range(5):
            _index.cache_clear()                                       # a scene not seen before
            for spent in (first, again):
                start = time.perf_counter()
                ask()
                spent.append(time.perf_counter() - start)
        assert min(again) < 0.05
        assert min(first) < 0.25     # about 0.03 when written; the room is for a busy test machine
