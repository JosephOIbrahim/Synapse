"""Take back: SYNAPSE's settings go back, and nothing the artist did since is touched."""
import json

import pytest

from synapse.core import undo_record
from synapse.core.errors import SynapseUserError
from synapse.touched import back, capture, ledger, read, record
from tests.touched.made import NOW, changed, made


@pytest.fixture
def box(scene):
    return scene.node(scene.geo(), "box", "box1")


def hand(scene, node, **values):
    with scene.building():
        for name, value in values.items():
            node.parm(name).set(value)


def values(node, *names):
    return [node.parm(n).eval() for n in names]


def take(scene, node=None, window=back.ALL):
    with scene.read_only():
        plan = back.plan(scene.hou, node, window, NOW)
    return plan, back.do(plan, scene.hou)


def test_a_chain_goes_back_to_what_was_there_before_synapse(scene, box):
    changed(scene, box, {"sizex": 5.0})
    changed(scene, box, {"sizex": 8.0, "sizey": 2.0})
    scene.loose.clear()         # the records above were put there by hand
    plan, (done, left) = take(scene, box)
    assert values(box, "sizex", "sizey") == [1.0, 1.0] and len(done) == 2 and not left and not plan.left
    assert box.userData(record.KEY) is None and not scene.loose


def test_a_value_typed_since_stays_and_is_named(scene, box):
    changed(scene, box, {"sizex": 5.0, "sizey": 6.0})
    hand(scene, box, sizex=7.0)
    plan, _ = take(scene, box)
    assert values(box, "sizex", "sizey") == [7.0, 1.0]
    assert plan.left == [("/obj/geo1/box1/sizex", "it was changed since")]


def test_a_value_typed_in_between_is_where_it_stops(scene, box):
    changed(scene, box, {"sizex": 5.0})
    hand(scene, box, sizex=7.0)
    changed(scene, box, {"sizex": 9.0})
    take(scene, box)
    assert values(box, "sizex") == [7.0]


def test_what_is_kept_can_still_be_checked(scene, box):
    changed(scene, box, {"sizex": 5.0, "sizey": 6.0})
    hand(scene, box, sizex=7.0)
    take(scene, box)
    a = read.who(box, "sizex", scene.hou, NOW)
    assert a.verdict == read.CHANGED_SINCE and "isn't recorded" in a.says
    b = read.who(box, "sizey", scene.hou, NOW)
    assert b.verdict == read.NOT_RECORDED and "taken back" in b.says


def test_the_last_request_and_today(scene, run, asking, box):
    first, second = asking("one"), asking("two")
    for scope, name in ((first, "sizex"), (second, "sizey"), (second, "sizez")):
        assert run("set_parm", asked=scope, node=box.path(), parm=name, value=4.0).success
    plan = back.plan(scene.hou, None, back.REQUEST)
    assert {i.setting for i in plan.items} == {"sizey", "sizez"}
    changed(scene, box, {"ty": 3.0}, when="2026-12-20T14:20:00Z")
    changed(scene, box, {"tz": 3.0})
    assert "tz" in (names := {i.setting for i in back.plan(scene.hou, None, back.TODAY, NOW).items}) and "ty" not in names


def test_text_and_an_expression_come_back_as_typed(scene, run):
    file = scene.node(scene.geo(), "file", "f", file="$HIP/geo/a.bgeo")
    changed(scene, file, {"file": "/other/b.bgeo"})
    box = scene.node("/obj/geo1", "box", "b")
    with scene.building():
        box.parm("sizex").setExpression("2 + 3")
    reply = run("set_parm", node=box.path(), parm="sizex", value=9.0, mode="replace")
    assert reply.success, reply.error
    take(scene)
    assert file.parm("file").unexpandedString() == "$HIP/geo/a.bgeo"
    assert box.parm("sizex").expression() == "2 + 3"


def test_animation_a_copy_and_a_made_node_are_left_and_named(scene, run, box):
    key = scene.hou.Keyframe
    with scene.building():
        for frame, value in ((1, 1.0), (24, 3.0)):
            k = key(); k.setFrame(frame); k.setValue(value); box.parm("sizex").setKeyframe(k)
    assert run("set_parm", node=box.path(), parm="sizex", value=9.0, mode="replace").success
    new = scene.node("/obj/geo1", "box", "new", sizex=3.0)
    made(scene, new, ["sizex"])
    twin = scene.node("/obj/geo1", "box", "twin", sizex=9.0)
    with scene.building():
        twin.setUserData(record.KEY, box.userData(record.KEY))
    plan, _ = take(scene)
    assert values(box, "sizex") == [9.0] and values(new, "sizex") == [3.0]
    said = dict(plan.left)
    assert "animated" in said["/obj/geo1/box1/sizex"] and "SYNAPSE made it" in said["/obj/geo1/new"]
    plan, _ = take(scene, twin)
    assert values(twin, "sizex") == [9.0] and "copy of that node" in plan.left[0][1]


def test_a_forged_old_value_is_never_written(scene, box):
    changed(scene, box, {"sizex": 5.0})
    held = json.loads(box.userData(record.KEY))
    held["changes"][0]["set"]["sizex"][0] = 77.0
    with scene.building():
        box.setUserData(record.KEY, json.dumps(held))
    take(scene, box)
    assert values(box, "sizex") == [5.0]


def test_a_locked_setting_and_a_locked_asset(scene, monkeypatch, box):
    changed(scene, box, {"sizex": 5.0})
    from synapse.server import deep_hands
    monkeypatch.setattr(deep_hands, "is_shut", lambda node: True)
    plan, _ = take(scene, box)
    assert values(box, "sizex") == [5.0] and "locked asset" in plan.left[0][1]
    monkeypatch.undo()


def test_a_scene_that_moved_on_changes_nothing(scene, box):
    changed(scene, box, {"sizex": 5.0, "sizey": 6.0})
    plan = back.plan(scene.hou, box)
    hand(scene, box, sizey=8.0)
    with pytest.raises(SynapseUserError, match="Nothing was taken back"):
        back.do(plan, scene.hou)
    assert values(box, "sizex", "sizey") == [5.0, 8.0]


def test_a_setting_houdini_refuses_keeps_its_value_and_the_rest_goes_back(scene, box, monkeypatch):
    changed(scene, box, {"sizex": 5.0, "sizey": 6.0})
    real = type(box.parm("sizex")).set

    def stubborn(self, value, **kwargs):
        real(self, 3.0 if self.name() == "sizex" and value == 1.0 else value)
    monkeypatch.setattr(type(box.parm("sizex")), "set", stubborn)
    _, (done, left) = take(scene, box)
    assert values(box, "sizex", "sizey") == [5.0, 1.0] and [i.setting for i in done] == ["sizey"]
    assert "left as it was" in left[0][1]
    assert read.who(box, "sizex", scene.hou, NOW).verdict == read.SYNAPSE_HOLDS


def test_a_deleted_node_is_named(scene, box):
    changed(scene, box, {"sizex": 5.0})
    with scene.building():
        box.destroy()
    assert back.plan(scene.hou, None).left == [("/obj/geo1/box1", "it was deleted or renamed")]


def test_nothing_private_and_one_undo_step(scene, run, asking, box, monkeypatch):
    assert run("set_parm", asked=asking("warmer for the client"), node=box.path(), parms={"sizex": 5.0, "sizey": 6.0}).success
    hand(scene, box, sizex=7.0)
    groups, real = [], scene.hou.undos.group
    monkeypatch.setattr(scene.hou.undos, "group", lambda label: groups.append(label) or real(label))
    take(scene, box)
    assert [undo_record.plain(label) for label in groups] == [back.UNDO_LABEL] and not scene.loose     # its mark is random
    held = box.userData(record.KEY)
    assert "warmer" not in held and "local-model" not in held
    assert ledger.whole(record.scene(scene.hou)["id"])


def test_what_was_set_while_making_a_node_belongs_to_the_node(scene, run, asking, box):
    first = asking("make it")
    assert run("create_node", asked=first, parent="/obj/geo1", type="box", name="new").success
    assert run("set_parm", asked=first, node="/obj/geo1/new", parm="sizex", value=2.0).success
    assert run("set_parm", asked=asking("bigger"), node="/obj/geo1/new", parm="sizex", value=4.0).success
    take(scene)
    assert values(scene.hou.node("/obj/geo1/new"), "sizex") == [2.0]


def test_records_from_another_computer_are_named(scene, box, monkeypatch, tmp_path):
    changed(scene, box, {"sizex": 5.0})
    monkeypatch.setattr(ledger, "HOME", tmp_path / "other")
    plan, _ = take(scene)
    assert values(box, "sizex") == [5.0] and "another computer" in dict(plan.left)["/obj/geo1/box1/sizex"]
