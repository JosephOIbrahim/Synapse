"""hython: synapse_light_by_role on a real LOP network.

tests/test_light_by_role.py covers the fields, the code and the recall half
with no Houdini. This module builds a small stage (a subject at /TEAPOT and a
set piece at /set/floor), runs the build the tool calls, and checks what only
a real session shows:

  * eleven nodes in one chain, named by role, display on OUTPUT;
  * five boxes in role order, and a sticky without the artist's words in FILL + LINKS;
  * on the cooked stage, by computed membership, set lights skip the subject
    and light the floor, hero lights light only the subject;
  * a second call changes nothing; a subject that is not there builds nothing;
  * one undo takes the whole build back out.

Runs only under hython:  python .synapse/hytest.py tests/test_light_by_role_hython.py
"""
import sys
from pathlib import Path

import pytest

pytest.importorskip("hou")

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO / "python") not in sys.path:
    sys.path.insert(0, str(_REPO / "python"))

import hou  # noqa: E402

if not isinstance(getattr(hou, "__file__", None), str):  # a stand-in another test installed
    pytest.skip("needs the real hou (run under hython)", allow_module_level=True)

from synapse.core.errors import SynapseUserError  # noqa: E402
from synapse.server import handlers_light_role as lr  # noqa: E402

RULE = "Light TEAPOT by role. Set lights skip the teapot, hero lights light only the teapot."


@pytest.fixture
def net():
    net = hou.node("/obj").createNode("lopnet", "light_role_test")
    teapot_geo = net.createNode("cube", "kettle")
    teapot_geo.parm("primpath").set("/TEAPOT/body")
    floor = net.createNode("cube", "floor")
    floor.parm("primpath").set("/set/floor")
    floor.setInput(0, teapot_geo)
    scene = net.createNode("null", "SCENE_INPUT")
    scene.setInput(0, floor)
    scene.setDisplayFlag(True)
    yield net
    net.destroy()


def _build(net, subject="TEAPOT"):
    return lr.build(hou, {"subject": subject, "rule": RULE, "parent": net.path(), "node": None})


def test_one_call_lights_boxes_and_writes_the_rule(net):
    result = _build(net)
    assert result["status"] == "built" and result["subject"] == "/TEAPOT"
    names = [n for n, _ in lr.SET_LIGHTS + lr.HERO_LIGHTS] + [
        lr.FILL[0], lr.LINKS_NODE, "karma_settings", "OUTPUT"]
    chain, node = [], net.node("OUTPUT")
    while node is not None and node.name() != "SCENE_INPUT":
        chain.append(node.name())
        node = node.inputs()[0]
    assert list(reversed(chain)) == names
    assert net.displayNode().name() == "OUTPUT"
    boxes = {b.name(): b for b in net.networkBoxes()}
    assert set(boxes) == {b[0] for b in lr.BOXES}
    assert boxes["HERO_LIGHTS"].comment() == "HERO LIGHTS · TEAPOT"
    assert {i.name() for i in boxes["SCENE"].items()} == {"kettle", "floor", "SCENE_INPUT"}
    sticky = net.stickyNotes()[0]
    assert sticky.text() == lr.STICKY_TEXT and RULE not in sticky.text() and sticky.parentNetworkBox().name() == "FILL_AND_LINKS"
    ys = [min(i.position()[1] for i in boxes[b[0]].items()) for b in lr.BOXES]
    assert ys == sorted(ys, reverse=True)  # read top to bottom in role order
    stage = net.node("OUTPUT").stage()
    witness = result["links"]["set_prim_tested"]
    assert witness and witness.startswith("/set/")
    assert result["links"]["set_lights_skip"] == "/TEAPOT"
    assert result["links"]["hero_lights_light_only"] == "/TEAPOT"
    assert "need no follow-up" in result["links"]["note"]
    assert result["links"]["set_side_checked"] is True
    assert lr.check_links(stage, "/TEAPOT", witness) == []
    # The check is real: an unlinked stage fails it on both sides.
    assert lr.check_links(net.node("SCENE_INPUT").stage(), "/TEAPOT", witness)
    assert stage.GetPrimAtPath("/lights/set").GetTypeName() == "Scope"


def test_with_no_set_prim_the_result_says_the_set_side_was_not_checked():
    net = hou.node("/obj").createNode("lopnet", "light_role_alone")
    try:
        geo = net.createNode("cube", "kettle")
        geo.parm("primpath").set("/TEAPOT/body")
        geo.setDisplayFlag(True)
        links = _build(net)["links"]
        assert links["set_prim_tested"] is None and links["set_side_checked"] is False
        assert "need no follow-up" not in links["note"]
        assert "nothing was there to test the set side against" in links["note"]
    finally:
        net.destroy()


def test_a_second_call_changes_nothing(net):
    _build(net)
    before = len(net.children())
    again = _build(net, subject="floor")
    assert again["status"] == "unchanged"
    # The second request named another subject: the result says it was not
    # applied and shows what the rig there was built for.
    assert "was not applied" in again["message"]
    assert "HERO LIGHTS · TEAPOT" in again["existing_boxes"]
    assert len(net.children()) == before and len(net.stickyNotes()) == 1


def test_lights_already_at_the_rig_prim_paths_are_not_authored_over(net):
    upstream = net.createNode("light::2.0", "someone_elses_key")
    upstream.parm("primpath").set(lr.SET_LIGHTS[0][1])
    upstream.setInput(0, net.node("SCENE_INPUT"))
    upstream.setDisplayFlag(True)
    before = len(net.children())
    with pytest.raises(SynapseUserError, match="already has prims at"):
        _build(net)
    assert len(net.children()) == before and not net.networkBoxes()


def test_a_subject_that_is_not_there_builds_nothing(net):
    before = len(net.children())
    with pytest.raises(SynapseUserError):
        _build(net, subject="kettle")
    assert len(net.children()) == before and not net.networkBoxes()


def test_one_undo_takes_the_build_back(net):
    before = {n.name() for n in net.children()}
    _build(net)
    hou.undos.performUndo()
    assert {n.name() for n in net.children()} == before
    assert not net.networkBoxes() and not net.stickyNotes()


def test_links_that_do_not_read_back_leave_nothing_behind(net, monkeypatch):
    before = {n.name() for n in net.children()}
    display = net.displayNode().name()
    monkeypatch.setattr(lr, "check_links", lambda *a: ["forced: hero light misses"])
    with pytest.raises(SynapseUserError, match="did not read back"):
        _build(net)
    assert {n.name() for n in net.children()} == before
    assert not net.networkBoxes() and not net.stickyNotes()
    assert net.displayNode().name() == display
