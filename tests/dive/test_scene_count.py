"""The finished scene is counted, with every later step in it, or it is said that it can't be."""
import pytest

from synapse.panel import counted
from synapse.server import scene_count
from synapse.sims import smart_cache
from test_answer_cook import no_window  # noqa: F401 -- fixture


def ask(scene, line, network="/obj/geo1", cook=True):
    with scene.read_only(cook=cook):
        return scene_count.count(scene.hou, line, network)


def rows(scene, points=10, gone="0-3"):
    """A box on each point of a line, and a last step that takes four of the points away before it."""
    g = scene.geo()
    box = scene.node(g, "box", "bolt")
    dots = scene.node(g, "grid", "dots", rows=points, cols=2)
    cut = scene.node(g, "blast", "cut", dots, group=gone, grouptype="points")
    copies = scene.node(g, "copytopoints", "place", box, cut)
    end = scene.node(g, "blast", "last", copies, group="0-11", grouptype="prims")
    scene.display(end)
    return g


def test_the_last_step_is_in_the_number(scene):
    rows(scene)
    said = ask(scene, "how many bolts are left?")
    assert not said.missing
    assert said.lines[0].startswith("/obj/geo1/last, the finished result shown in /obj/geo1: 112 points, 84 primitives, in 14 separate connected pieces")


def test_a_named_node_is_counted_beside_the_end(scene):
    rows(scene)
    said = ask(scene, "how many points does dots have")
    assert "/obj/geo1/last" in said.lines[0]
    assert said.lines[1].startswith("/obj/geo1/dots by itself, before any later step: 20 points")


def test_from_the_object_level_each_shown_object_is_told(scene):
    rows(scene)
    other = scene.geo("rock")
    scene.display(scene.node(other, "box", "b"))
    said = ask(scene, "how many polygons in the scene", "/obj")
    assert any("/obj/rock" in li and "6 primitives" in li for li in said.lines) and "together: 120 points, 90 primitives" in said.lines[-1]
    assert ask(scene, "polycount of rock", "/obj").lines[0].startswith("/obj/rock/b, the finished result")


def test_from_inside_a_subnet_the_end_of_the_object_counts(scene):
    g = scene.geo()
    net = scene.node(g, "subnet", "deep", scene.node(g, "box", "crate"))
    scene.display(scene.node(net, "grid", "inner", rows=3, cols=3))
    scene.display(scene.node(g, "blast", "last", scene.node(g, "box", "other"), group="0", grouptype="prims"))
    said = ask(scene, "how many primitives?", net.path())
    assert said.lines[0].startswith("/obj/geo1/last") and "5 primitives" in said.lines[0]
    assert "/obj/geo1/deep/inner" in said.lines[1]


def test_a_group_is_counted(scene):
    g = scene.geo()
    box = scene.node(g, "box", "crate")
    scene.display(scene.node(g, "groupcreate", "mark", box, groupname="lid", grouptype="primitive", basegroup="0-1"))
    assert "in the group lid" in ask(scene, "how many prims are in lid?").lines[0]


def test_a_simulation_gives_no_number_and_does_not_start(scene):
    g = scene.geo()
    sim = scene.node(g, "vellumsolver", "drop", scene.node(g, "grid", "cloth", rows=10, cols=10))
    scene.display(scene.node(g, "null", "OUT", sim))
    said = ask(scene, "how many points?", cook=False)
    assert not said.lines and "simulation" in said.missing[0] and "To get the number" in said.missing[0] and "100" not in said.missing[0]
    assert counted.line(said).startswith(counted.CANNOT)


@pytest.fixture
def stage(scene):
    pytest.importorskip("pxr")
    last = None
    for name in ("key", "rim", "fill"):
        last = scene.node("/stage", "light", name, *([last] if last else []), primpath="/lights/" + name)
    last = scene.node("/stage", "camera", "cam", last, primpath="/cameras/cam")
    last = scene.node("/stage", "prune", "less", last, primpattern1="/lights/rim", method="deactivate")
    scene.display(scene.node("/stage", "null", "OUT", last))
    return scene


def own_expression(scene, node, name, text):
    """An expression that Houdini puts on a new node of this type. Its text is a guess; that a new camera has one is measured."""
    with scene.building():
        parm = scene.hou.node(node).parm(name)
        parm.setExpression(text)
        parm._state.came_with = text
    return parm


def simulation_elsewhere(scene):
    g = scene.geo("pool")
    scene.display(scene.node(g, "vellumsolver", "drop", scene.node(g, "grid", "cloth")))


LOOKUP = 'if(1, 0, npoints(chs("lookatprim")))'


def test_expressions_that_a_camera_comes_with_do_not_stop_the_count(stage):
    simulation_elsewhere(stage)
    for name in ("lookatprimposx", "lookatprimposy", "lookatprimposz"):
        own_expression(stage, "/stage/cam", name, LOOKUP)
    assert "2 lights" in ask(stage, "how many lights", "/stage").lines[0]


def test_an_expression_somebody_typed_still_stops_it_when_a_simulation_could_be_behind_it(stage):
    simulation_elsewhere(stage)
    with stage.building():
        stage.hou.node("/stage/cam").parm("lookatprimposx").setExpression(LOOKUP)
    said = ask(stage, "how many lights", "/stage", cook=False)
    assert not said.lines and "only known once it runs" in said.missing[0]


def test_with_nothing_in_the_scene_that_could_run_away_it_does_not(stage):
    with stage.building():
        stage.hou.node("/stage/cam").parm("lookatprimposx").setExpression(LOOKUP)
    assert "2 lights" in ask(stage, "how many lights", "/stage").lines[0]


@pytest.mark.parametrize("network", ["/stage", "/obj"])
def test_a_pruned_light_is_not_counted(stage, network):
    said = ask(stage, "how many lights do we have", network)
    assert "2 lights (/lights/fill, /lights/key), 1 camera (/cameras/cam), 0 materials" in said.lines[0], said


def test_a_hidden_light_is_told_apart(stage):
    with stage.building():
        stage.hou.node("/stage/less").parm("method").set("makeinvisible")
    assert "2 lights (/lights/fill, /lights/key), not counting 1 hidden light (/lights/rim), 1 camera" in ask(stage, "how many lights", "/stage").lines[0]


def test_a_file_that_was_never_read_is_not_opened(stage):
    stage.add_usd("/lib/set.usda", 'def Xform "set"\n{\n}\n')
    stage.display(stage.node("/stage", "sublayer", "shot", stage.hou.node("/stage/OUT"), filepath1="/lib/set.usda"))
    said = ask(stage, "how many lights", "/stage", cook=False)
    assert not said.lines and "loads a file" in said.missing[0]
    stage.cook_all()
    assert "2 lights" in ask(stage, "how many lights", "/stage", cook=False).lines[0]


@pytest.mark.parametrize("line", [
    "how many points are left after the blast?", "polycount?", "is it over 2 million polys", "number of lights on the stage", "count the prims on OUT",
    "can you count the materials for me", "points on the rock after the delete?", "need the total of copies for the sheet",
    "do we still have more than 20 lights in there?", "light count pls", "how many bolts ended up on the plate", "number of jars after I removed the cracked ones",
    "are there more cups than plates in here", "do we still have at least 30 lanterns", "quantity of barrels on the pier?", "count the pots for me",
    "is the petal count over a thousand"])
def test_these_ask_for_a_count(line):
    assert counted.asks(line)


@pytest.mark.parametrize("line", [
    "scatter 500 points on the grid", "how many samples is it using", "set the copies to 40", "why are there so many points", "add three lights",
    "how do I count the points of a mesh?", "how many frames is the shot", "delete half the points", "make a light", "what's the force total count on scatter1?",
    "which node takes the points away", "how long does this take", "move the camera 3 units", "", None, "is the key light on?",
    "best way to get a point count in general?", "set the leaf count to 40", "does 7 count as too bright with these lights?"])
def test_these_do_not(line):
    assert not counted.asks(line)


@pytest.mark.parametrize("names, counts", [("*", True), ("rock* wood*", True), ("/stage/looks/*", True), ("../*", False), ("/obj/*", False), ("mat_`$F`*", False)])
def test_a_material_library_that_takes_all_its_shaders_does_not_stop_the_count(stage, monkeypatch, names, counts):
    plain = smart_cache._string_type        # the stand-in doesn't tell that this one is a node reference; Houdini does (22.0.508)
    monkeypatch.setattr(smart_cache, "_string_type", lambda parm, hou: "NodeReference" if parm.name() == "matnode1" else plain(parm, hou))
    simulation_elsewhere(stage)
    with stage.building():
        lib = stage.hou.node("/stage").createNode("materiallibrary", "looks")
        lib.setInput(0, stage.hou.node("/stage/less"))
        stage.hou.node("/stage/OUT").setInput(0, lib)
        lib.parm("materials").set(1)
        lib.parm("matnode1").set(names)
    said = ask(stage, "how many lights", "/stage")
    assert ("2 lights" in said.lines[0] if counts else "only known once it runs" in said.missing[0]), said
