"""The right node by name, however deep it is, and where the artist stands."""
from dataclasses import replace

import pytest

from synapse.panel import prompt_world
from synapse.prompts import dive
from synapse.scene_recipes.names import NODE

OBJ, DEEP = "/obj/geo1/tint", "/stage/sopcreate1/sopnet/create/tint"
SUB = "/obj/geo1/sub1/sub2/tint"
WHY = "why does tint do nothing"
SET = "why does the tint node do nothing"


def _sop_create(scene, name="sopcreate1", delayed=False, inner=("tint",)):
    """A SOP Create: a locked asset whose editable network is sopnet/create. Built by hand,
    as server/locked_hda.py describes it; the stand-in has no such type."""
    def build(asset):
        net = asset.createNode("subnet", "sopnet")
        net.__dict__["_child_category"] = "Sop"
        create = net.createNode("subnet", "create")
        create.__dict__["_child_category"] = "Sop"
        for child in inner:
            create.createNode("color", child)
        asset.createNode("null", "machinery")
    return scene.asset(scene.stage, name, "sopcreate", build, delayed=delayed)


def _namesakes(scene):
    geo = scene.geo()
    scene.node(geo, "color", "tint")
    _sop_create(scene)
    return geo


def _gather(scene, monkeypatch, open_in="/stage", pick=()):
    monkeypatch.setattr(prompt_world, "_open", lambda hou: open_in)
    for path in pick:
        scene.hou.node(path).__dict__["_selected"] = True
    return prompt_world.gather(scene.hou, WHY, stage=False)


def _paths(world):
    return [k.path for k in world.things if k.kind == NODE]


# -- the list ----------------------------------------------------------------------------

def test_the_list_goes_into_an_editable_network_and_mat_and_out(scene, monkeypatch):
    _namesakes(scene)
    scene.node("/mat", "subnet", "moss_tex")
    scene.node("/out", "geometry", "geo_out")
    world = _gather(scene, monkeypatch)
    assert {OBJ, DEEP, "/mat/moss_tex", "/out/geo_out"} <= set(_paths(world))
    assert "/stage/sopcreate1/machinery" not in _paths(world)
    assert world.read is True and world.unlisted is True


def test_an_unloaded_asset_is_not_opened_and_is_recorded(scene, monkeypatch):
    _sop_create(scene, delayed=True)
    scene.reset_counts()
    world = _gather(scene, monkeypatch)
    assert scene.syncs == [] and DEEP not in _paths(world)
    assert world.unlisted is True and world.read is True


def test_a_scene_with_no_asset_has_nothing_unlisted(scene, monkeypatch):
    scene.node(scene.geo(), "color", "tint")
    assert _gather(scene, monkeypatch).unlisted is False


def test_what_the_artist_is_looking_at_is_listed_inside_a_locked_asset(scene, monkeypatch):
    _sop_create(scene)
    inside = "/stage/sopcreate1/machinery"
    assert inside in _paths(_gather(scene, monkeypatch, open_in="/stage/sopcreate1"))
    assert inside in _paths(_gather(scene, monkeypatch, pick=(inside,)))


def test_400_assets_of_one_type_open_nothing(scene, monkeypatch):
    for n in range(400):
        _sop_create(scene, "sc%d" % n, delayed=True)
    scene.reset_counts()
    world = _gather(scene, monkeypatch)
    assert scene.syncs == [] and len(_paths(world)) >= 400


# -- which namesake ------------------------------------------------------------------------

@pytest.mark.parametrize("pick", [OBJ, DEEP])
def test_the_selected_namesake_is_meant(scene, monkeypatch, pick):
    _namesakes(scene)
    other = "/obj/geo1" if pick == DEEP else "/stage/sopcreate1/sopnet/create"
    found = dive.read(WHY, _gather(scene, monkeypatch, open_in=other, pick=(pick,)))
    assert (found.asks, found.values["node"]) == (None, pick)


@pytest.mark.parametrize("open_in, meant", [("/obj/geo1", OBJ), ("/stage/sopcreate1/sopnet/create", DEEP)])
def test_a_question_takes_the_one_in_the_open_network(scene, monkeypatch, open_in, meant):
    _namesakes(scene)
    found = dive.read(WHY, _gather(scene, monkeypatch, open_in=open_in))
    assert (found.asks, found.values["node"]) == (None, meant)


@pytest.mark.parametrize("open_in", ["/obj", "/stage", ""])
def test_neither_selected_nor_open_asks_with_full_paths(scene, monkeypatch, open_in):
    _namesakes(scene)
    found = dive.read(WHY, _gather(scene, monkeypatch, open_in=open_in))
    assert found.asks == "node" and set(found.options) == {OBJ, DEEP}


def test_work_asks_even_in_the_open_network(scene, monkeypatch):
    _namesakes(scene)
    monkeypatch.setenv("SYNAPSE_LEARN", "1")
    world = _gather(scene, monkeypatch, open_in="/obj/geo1")
    assert dive.read("learn tint", world).asks == "node"
    assert dive.read("learn tint", replace(world, selection=(DEEP,))).values["node"] == DEEP


def test_a_cut_list_is_not_trusted_with_a_sole_match(scene, monkeypatch):
    _namesakes(scene)
    monkeypatch.setattr(prompt_world, "MAX_NODES", 3)
    world = _gather(scene, monkeypatch)
    assert world.read is False and _paths(world).count(OBJ) + _paths(world).count(DEEP) <= 1
    sole = replace(world, things=tuple(k for k in _gather(scene, monkeypatch).things if k.path == OBJ))
    found = dive.read(WHY, sole)
    assert (found.asks, found.options) == ("node", (OBJ,))
    assert dive.read(WHY, replace(sole, selection=(OBJ,))).values["node"] == OBJ


def test_a_sole_match_beside_locked_insides_answers_a_question_not_work(scene, monkeypatch):
    geo = scene.geo()
    scene.node(geo, "color", "tint")
    _sop_create(scene, delayed=True)
    monkeypatch.setenv("SYNAPSE_LEARN", "1")
    world = _gather(scene, monkeypatch)
    assert dive.read(WHY, world).values["node"] == OBJ
    assert dive.read("learn tint", world).asks == "node"


def test_the_answer_says_the_full_path(scene, monkeypatch):
    from synapse.server import dive_read
    _namesakes(scene)
    found = dive.read(WHY, _gather(scene, monkeypatch, open_in="/stage/sopcreate1/sopnet/create"))
    reply = dive_read.read(scene.hou, "why", found.values["node"])
    assert DEEP in str(reply)


# -- the end of a path ---------------------------------------------------------------------

@pytest.mark.parametrize("at, meant", [
    ("sub2/tint", SUB), ("sub1/sub2/tint", SUB), ("create/tint", DEEP), ("Create/Tint", DEEP)])
def test_the_end_of_a_path_names_the_node(scene, monkeypatch, at, meant):
    geo = _namesakes(scene)
    scene.node(scene.node(scene.node(geo, "subnet", "sub1"), "subnet", "sub2"), "color", "tint")
    found = dive.read("why does %s do nothing" % at, _gather(scene, monkeypatch, open_in="/obj/geo1"))
    assert (found.asks, found.values["node"]) == (None, meant)


@pytest.mark.parametrize("at", ["ub2/tint", "sub1/tint"])
def test_a_tail_matches_whole_parts_only(scene, monkeypatch, at):
    geo = _namesakes(scene)
    scene.node(scene.node(scene.node(geo, "subnet", "sub1"), "subnet", "sub2"), "color", "tint")
    assert dive.named(at, _gather(scene, monkeypatch)) == ((), ())
