"""What the artist did to a node that goes and that doesn't keep it from going is said in the question: where it lies,
its shape. Anything else of theirs in such a node keeps it there."""
import pytest

from synapse.panel import record_action
from synapse.server import main_thread
from synapse.touched import back, wiring
from tests.touched.test_wiring import live, put_between  # noqa: F401


@pytest.fixture
def made(live):  # noqa: F811
    with live.synapse():
        geo = live.hou.node("/obj").createNode("geo", "mine")
        box = geo.createNode("box", "box1")
        geo.createNode("xform", "xform1").setInput(0, box)
    return geo, box


def along(live):  # noqa: F811
    return wiring.plan(live.hou).along


def ask(live):  # noqa: F811
    return record_action._plan_back({"window": back.OPENED}, live.hou)[0]


def test_untouched_nothing_is_said(live, made):  # noqa: F811
    assert along(live) == [] and "What you did" not in ask(live)


def test_places_and_shapes_are_named(live, made):  # noqa: F811
    geo, box = made
    with live.artist("Move items"):
        box.setPosition((4.0, 4.0))
        geo.setPosition((1.0, 4.0))
        box.setUserData("nodeshape", "circle")
    assert along(live) == [(geo.path(), wiring.MOVED), (box.path(), wiring.DATA), (box.path(), wiring.MOVED)]
    assert "**What you did to them goes too:** you moved /obj/mine, /obj/mine/box1, and you changed the node shape or other data on /obj/mine/box1." in ask(live)


OTHERS = {
    "a value": lambda geo, box: box.parm("sizex").set(3.0),
    "a comment": lambda geo, box: box.setComment("mine"),
    "a colour": lambda geo, box: box.setColor((1, 0, 0)),
    "a bypass": lambda geo, box: box.bypass(True),
    "a name": lambda geo, box: box.setName("hero"),
    "a wire": lambda geo, box: geo.node("xform1").setInput(0, None),
    "a node": lambda geo, box: geo.createNode("null", "own"),
    "the display flag inside": lambda geo, box: box.setDisplayFlag(True),
}


@pytest.mark.parametrize("what", OTHERS)
def test_everything_else_of_theirs_keeps_the_node(live, made, what):  # noqa: F811
    with live.artist("Change"):
        OTHERS[what](*made)
    got = wiring.plan(live.hou)
    assert not got.nodes and not got.along


def test_a_move_isnt_forgotten_when_synapse_works_on(live, made):  # noqa: F811
    geo, box = made
    with live.artist("Move items"):
        box.setPosition((4.0, 4.0))
    with live.synapse():
        box.parm("sizex").set(2.0)
    assert along(live) == [(box.path(), wiring.MOVED)]


def test_what_synapse_places_is_its_own(live, made):  # noqa: F811
    geo, box = made
    with live.artist("Move items"):
        box.setPosition((4.0, 4.0))
    with main_thread.quiet_write(live.hou):
        box.setPosition((0.0, 2.0))
        box.setUserData("synapse_touched", "x")
    assert along(live) == []


def test_undone_or_back_where_it_was_is_no_move(live, made):  # noqa: F811
    geo, box = made
    with live.artist("Move items"):
        box.setPosition((4.0, 4.0))
    live.undo()
    assert along(live) == []


def test_a_node_that_moves_after_the_question_asks_again(live, made):  # noqa: F811
    _, values, _ = record_action._plan_back({"window": back.OPENED}, live.hou)
    with live.artist("Move items"):
        made[1].setPosition((4.0, 4.0))
    record_action._take_back(values, live.hou)
    assert live.hou.node("/obj/mine") is not None


def test_the_display_flag_the_artist_gave_synapses_node(live):  # noqa: F811
    x = put_between(live)
    with live.artist("Set display"):
        x.setDisplayFlag(True)
    got = wiring.plan(live.hou)
    assert not got.nodes and [path for path, _ in got.left] == [x.path()]
