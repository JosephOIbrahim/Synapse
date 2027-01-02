"""One question and one undo step for everything since the opening: settings, wires, flags and nodes (touched/back.py)."""
import pytest

from synapse.core.errors import SynapseUserError
from synapse.panel import record_action
from synapse.prompts.conversation import Question
from synapse.touched import back, capture, wiring
from tests.touched import made
from tests.touched.test_wiring import live, put_between  # noqa: F401


@pytest.fixture
def work(live):  # noqa: F811
    """SYNAPSE set a size, put a node in between and switched a flag. Then the artist worked on."""
    live.size = live.a.parm("sizex")
    live.was, live.look0 = live.size.eval(), live.look()
    with live.synapse():
        made.changed(live.scene, live.a, {"sizex": 7.0}, run=capture.run())
    live.x = put_between(live)
    with live.synapse():
        made.made(live.scene, live.x, [], run=capture.run())
    with live.synapse():
        live.b.bypass(True)
    with live.artist("Change"):
        live.a.parm("sizey").set(3.0)
    return live


def ask(live):  # noqa: F811
    with live.scene.building():
        return record_action.plan(Question(record_action.TAKE_BACK, {"window": back.OPENED}), live.hou)


def yes(live, values):  # noqa: F811
    with live.scene.building():
        return record_action.do(record_action.TAKE_BACK, values, live.hou)


def test_the_question_names_all_of_it_and_one_undo_brings_it_back(work):
    live = work  # noqa: F811
    said, values, _ = ask(live)
    assert said.startswith("Take back 1 setting SYNAPSE set and what SYNAPSE did to the wires and flags of 1 node, and delete 1 node SYNAPSE made")
    for words in ("/x, which SYNAPSE made, is deleted", "/b: input 1 goes from x back to a", "/b is no longer bypassed", "goes from 7 back to", "can't see every kind of use"):
        assert words in said
    assert "These stay" not in said
    there, steps = live.look(), len(live.list)
    done = yes(live, values)
    assert "one undo step" in done and "1 node" in done and len(live.list) == steps + 1
    assert live.size.eval() == live.was and live.a.parm("sizey").eval() == 3.0
    after = live.look()
    assert {k: v[:5] for k, v in after.items()} == {k: v[:5] for k, v in live.look0.items()}
    assert not ask(live)[0]
    live.undo()
    assert live.look() == there


def test_a_setting_on_a_node_that_goes_is_not_listed(work):
    with work.synapse():
        made.changed(work.scene, work.x, {"tx": 2.0}, run=capture.run())
    got = back.plan(work.hou, None, back.OPENED)
    assert [i.path for i in got.items] == [work.a.path()] and len(got.rest.nodes) == 1 and not got.left


def test_other_windows_and_one_node_keep_to_settings(work):
    assert not back.plan(work.hou, None, back.ALL).rest.nodes and not back.plan(work.hou, work.x, back.OPENED).rest.nodes


def test_changed_after_the_question_nothing_goes(work):
    _, values, _ = ask(work)
    with work.artist():
        work.x.parm("tx").set(5.0)
    there = work.look()
    assert "changed after the list was made" in yes(work, values) and work.look() == there


def test_when_it_goes_wrong_halfway_all_of_it_is_undone(work, monkeypatch):
    _, values, _ = ask(work)
    there, steps = work.look(), len(work.list)
    from stand_in import node as N
    destroy = N.NodeBase.destroy

    def more(node, *args, **kwargs):                # a callback of the artist's that deletes another one
        destroy(node, *args, **kwargs)
        if node is work.x:
            destroy(work.b)
    monkeypatch.setattr(N.NodeBase, "destroy", more)
    assert "Nothing was taken back" in yes(work, values)
    assert work.look() == there and len(work.list) == steps


def test_when_houdini_keeps_the_step_it_says_what_to_press(work, monkeypatch):
    _, values, _ = ask(work)
    monkeypatch.setattr(wiring, "_check", lambda *a: (_ for _ in ()).throw(ValueError("no")))
    monkeypatch.setitem(work.hou.undos.__dict__, "performUndo", lambda: None)
    assert "Edit > Undo once" in yes(work, values)


def test_a_setting_that_does_not_go_back_keeps_the_node_it_names(work, monkeypatch):
    with work.artist():
        user = work.geo.createNode("object_merge", "user")
    name = next(p.name() for p in user.parms() if isinstance(p.eval(), str))
    with work.synapse():
        made.changed(work.scene, user, {name: work.x.path()}, run=capture.run())
    with work.artist():
        user.setPosition((1, 1))
    _, values, _ = ask(work)
    assert values["plan"].rest.nodes
    put = back._put

    def stuck(parm, state, hou):
        if parm.node() is user and not state.get("raw"):
            raise ValueError("no")
        put(parm, state, hou)
    monkeypatch.setattr(back, "_put", stuck)
    done = yes(work, values)
    assert "didn't go back" in done and "1 setting" in done and "node" not in done.split("\n")[0]
    assert work.hou.node(work.geo.path() + "/x") is not None and user.parm(name).eval() == work.x.path()


def test_an_edited_node_stays_and_has_one_reason(work):
    with work.artist():
        work.x.parm("tx").set(5.0)
    said, _, _ = ask(work)
    assert said.count("/x: ") == 1 and "you changed it" in said and "deleted:" not in said and "is deleted" not in said


def test_a_plan_made_by_hand_still_raises_for_the_caller(work):
    plan = back.plan(work.hou, None, back.OPENED)
    with work.artist():
        work.b.setInput(0, None)
    with work.scene.building(), pytest.raises(SynapseUserError):
        back.do(plan, work.hou)


@pytest.mark.parametrize("word", ["p.setPosition((0, 0, 0))", "hou_node.setUserData('a', 'b')", "# Code for me", "# Code"])
def test_rewritten_code_is_seen_whatever_it_says(work, word):
    with work.synapse():
        code = work.geo.createNode("attribwrangle", "code")
        code.parm("snippet").set(word)
    with work.artist():
        code.parm("snippet").set(word + "\n// an hour of work")
    assert "/code" not in "".join(path for path, _ in back.plan(work.hou, None, back.OPENED).rest.nodes)


def test_moved_or_selected_is_no_touch(work):
    with work.artist():
        work.x.setPosition((4, 4))
    assert back.plan(work.hou, None, back.OPENED).rest.nodes


def test_a_node_with_a_setting_on_another_take_stays(work):
    work.scene.add_take("red", parms=(work.x.parmTuple("t"),))
    said, _, _ = ask(work)
    assert "another take changes it" in said and "is deleted" not in said


def test_the_render_flag_goes_back_and_is_named(live):  # noqa: F811
    with live.scene.building():
        live.b.setRenderFlag(True)
    with live.synapse():
        live.a.setRenderFlag(True)
    with live.artist():
        live.b.parm("tx").set(1.0)
    said, values, _ = ask(live)
    assert "renders b again" in said
    yes(live, values)
    assert live.b.isRenderFlagSet() and not live.a.isRenderFlagSet()


def test_only_the_inputs_that_change_are_named(live):  # noqa: F811
    with live.scene.building():
        both = live.scene.node(live.geo, "boolean", "both", live.a)
        other = live.scene.node(live.geo, "box", "other")
    with live.synapse():
        both.setInput(1, other)
    said, values, _ = ask(live)
    assert "/both: input 2 goes from other back to nothing" in said and "input 1" not in said


def test_an_edit_that_could_not_be_looked_at_is_counted(live, monkeypatch):  # noqa: F811
    real = capture._on_main
    for turns in ((False, True), (True, False)):
        left = list(turns)

        def busy(work, label="", left=left):
            if left and left.pop(0) is False:
                raise TimeoutError("busy")
            return real(work, label)
        was = wiring.plan(live.hou).missed
        monkeypatch.setattr(capture, "_on_main", busy)
        put_between(live, "n%d" % turns[0])
        monkeypatch.setattr(capture, "_on_main", real)
        assert wiring.plan(live.hou).missed == was + 1
    assert "I can't tell which nodes, wires and flags they changed" in ask(live)[2]


def test_when_houdini_left_no_step_nobody_presses_undo(work, monkeypatch):
    _, values, _ = ask(work)
    newest = work.hou.undos.undoLabels
    monkeypatch.setattr(wiring, "do", lambda *a: (_ for _ in ()).throw(ValueError("no")))
    monkeypatch.setitem(work.hou.undos.__dict__, "undoLabels", lambda: newest()[-4:])
    assert "Nothing was taken back" in yes(work, values) and "Press" not in yes(work, values)


@pytest.mark.parametrize("text, uses", [("../x*", True), ("../*", True), ("/obj/geo1/?", True), ("x* other", True), ("wall*", False),
                                        ("a * b /* x\n of */", False), ("*", False)])
def test_a_pattern_that_fits_the_name_is_a_use(work, text, uses):
    with work.artist():
        user = work.geo.createNode("attribwrangle", "user")
        user.parm("snippet").set(text.replace("/* x", "/* y"))
    assert bool(back.plan(work.hou, None, back.OPENED).rest.nodes) is not uses
