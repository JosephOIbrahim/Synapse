"""The right node by name, however deep it is, and where the artist stands."""
from dataclasses import replace

import pytest

from synapse.panel import context_bar, named_node, prompt_world, system_prompt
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


def test_many_assets_of_one_type_open_nothing(scene, monkeypatch):
    for n in range(120):      # the stand-in takes 45 s to build 400
        _sop_create(scene, "sc%d" % n, delayed=True)
    scene.reset_counts()
    world = _gather(scene, monkeypatch)
    assert scene.syncs == [] and len(_paths(world)) >= 120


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


# -- the edit held back (panel/named_node.py) ----------------------------------------------

ORDER = "Set the tint node colorr to 0.5."


def _stray(scene, monkeypatch, node, request=ORDER, pick=(), made=()):
    from synapse.server import main_thread
    # hou.NodeType.nameWithCategory() is real; the stand-in has no copy of it.
    monkeypatch.setattr(type(scene.hou.node("/obj").type()), "nameWithCategory",
                        lambda self: "%s/%s" % (self._category, self._name), raising=False)
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, *a, **k: fn())
    for path in pick:
        scene.hou.node(path).__dict__["_selected"] = True
    return named_node.stray(request, "houdini_set_parm", {"node": node, "parm": "colorr", "value": 0.5}, made)


@pytest.mark.parametrize("node", [OBJ, DEEP])
def test_work_on_a_namesake_nobody_selected_is_asked(scene, monkeypatch, node):
    _namesakes(scene)
    found = _stray(scene, monkeypatch, node)
    assert set(found["among"]) == {OBJ, DEEP} and found["node"] == node
    said = named_node.refusal(found)
    assert OBJ in said and DEEP in said and len(said) <= 300


def test_the_selected_namesake_goes_through_and_the_other_is_held(scene, monkeypatch):
    _namesakes(scene)
    assert _stray(scene, monkeypatch, DEEP, pick=(DEEP,)) is None
    found = _stray(scene, monkeypatch, OBJ)
    assert found["named"] == DEEP and "among" not in found


def test_a_namesake_in_an_asset_not_loaded_yet_is_asked_about_too(scene, monkeypatch):
    """The edit itself goes down into an unloaded asset, so the check before it does too."""
    scene.node(scene.geo(), "color", "tint")
    _sop_create(scene, delayed=True)
    assert set(_stray(scene, monkeypatch, DEEP)["among"]) == {OBJ, DEEP}


def test_a_sole_deep_node_is_meant_over_an_unrelated_one(scene, monkeypatch):
    _sop_create(scene)
    scene.node(scene.geo(), "color", "paint")
    assert _stray(scene, monkeypatch, "/obj/geo1/paint")["named"] == DEEP


def test_no_hold_without_a_namesake_at_another_depth(scene, monkeypatch):
    for name in ("geo1", "geo2"):
        scene.node(scene.geo(name), "color", "tint")
    assert _stray(scene, monkeypatch, OBJ) is None


@pytest.mark.parametrize("request_, made", [
    ("Set colorr on %s to 0.5." % OBJ, ()), (ORDER, (OBJ,)), ("Set the color node colorr to 0.5.", ())])
def test_no_false_hold(scene, monkeypatch, request_, made):
    geo = _namesakes(scene)
    scene.node(scene.node(geo, "subnet", "deep"), "color", "color")
    scene.node(geo, "color", "color1")
    node = "/obj/geo1/color1" if "color node" in request_ else OBJ
    assert _stray(scene, monkeypatch, node, request_, made=made) is None


def test_many_namesakes_stay_inside_the_reply_limit(scene, monkeypatch):
    geo = scene.geo()
    net = geo
    for n in range(6):
        net = scene.node(net, "subnet", "a_long_subnet_name_%d" % n)
        scene.node(net, "color", "tint")
    found = _stray(scene, monkeypatch, net.path() + "/tint")
    assert " more" in named_node.refusal(found) and len(named_node.refusal(found)) <= 300
    assert "more than one node" in named_node.stopped(found) and named_node.way_on(found)


# -- where the artist stands (panel/system_prompt.py, context_bar.py) -------------------------

def _prompt(network):
    return system_prompt.build_system_prompt({"network": network, "selection": []})


def _scene_line(network):
    return next((line for line in _prompt(network).splitlines() if line.startswith("- Here: ")), "")


def test_the_line_says_the_kind_the_levels_and_the_lock(scene):
    _sop_create(scene)
    line = _scene_line("/stage/sopcreate1/sopnet/create")
    assert line.startswith("- Here: SOPs. Above: sopcreate1 (") and "locked asset) > sopnet." in line
    assert line.endswith("This network is editable inside sopcreate1.")
    assert "- Network: /stage/sopcreate1/sopnet/create\n" in _prompt("/stage/sopcreate1/sopnet/create")


def test_a_locked_part_and_the_asset_itself(scene):
    _sop_create(scene)
    assert _scene_line("/stage/sopcreate1").endswith("This network is a locked asset.")


def test_a_top_network_stays_short_and_a_very_deep_one_is_capped(scene):
    net = scene.geo()
    assert _scene_line("/obj/geo1") == "- Here: SOPs."
    for n in range(12):
        net = scene.node(net, "subnet", "level%d" % n)
    line = _scene_line(net.path())
    assert "Above: ... > level7 > level8 > level9 > level10." in line and len(line) < 120


@pytest.mark.parametrize("network, guidance", [
    ("/stage", system_prompt._SOLARIS_CONTEXT_GUIDANCE),
    ("/stage/sopcreate1/sopnet/create", system_prompt._OBJ_CONTEXT_GUIDANCE),
    ("/stage/mats", None), ("/mat", None)])
def test_guidance_follows_the_networks_real_kind(scene, network, guidance):
    _sop_create(scene)
    scene.node(scene.stage, "materiallibrary", "mats")
    assert system_prompt._solaris_context_block({"network": network}) == guidance


def test_a_network_that_is_not_there_adds_nothing(scene):
    assert _scene_line("/obj/nope") == ""


@pytest.mark.parametrize("network, kind", [
    ("/stage/mats", "VOP"), ("/stage/sopcreate1/sopnet/create", "SOP"), ("/stage", "LOP")])
def test_the_bar_names_the_real_kind(scene, monkeypatch, network, kind):
    _sop_create(scene)
    scene.node(scene.stage, "materiallibrary", "mats")
    monkeypatch.setattr(context_bar, "hou", scene.hou, raising=False)
    monkeypatch.setattr(context_bar, "_HOU_AVAILABLE", True)
    assert context_bar._detect_network_type(network) == kind
