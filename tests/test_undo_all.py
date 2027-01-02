""""Undo everything": SYNAPSE's steps since the scene was opened, after one yes, and never anybody else's.

The scene and its undo list are the stand-in of undo_list.py. The calls go the panel's road, as in
test_undo_request.py.
"""
import random

import pytest

from synapse.core import undo_record as record, undo_words
from synapse.panel import undo_all, undo_request

from test_prompt_panel import panel  # noqa: F401
from test_undo_request import ask, fresh, hou  # noqa: F401
from test_undo_steps import request_  # noqa: F401


def own(hou, name="mine", label="Move node"):  # noqa: F811
    """An edit by the artist."""
    done = hou.__dict__.setdefault("own_work", [])
    hou.undos.write(label, lambda: done.append(name), lambda: done.remove(name))


def select(hou, label="Change selection"):  # noqa: F811
    hou.undos.write(label, lambda: None, lambda: None)


@pytest.fixture
def chat(panel, hou, ask, monkeypatch):  # noqa: F811
    shown = []
    real = panel._chat.append_synapse_message
    monkeypatch.setattr(panel._chat, "append_synapse_message", lambda text, **k: (shown.append(text), real(text, **k))[1])
    system = panel._chat.append_system_message
    monkeypatch.setattr(panel._chat, "append_system_message", lambda text, *a, **k: (shown.append(text), system(text, *a, **k))[1])
    panel.shown, panel.ask = shown, ask
    return panel


def three(ask):  # noqa: F811
    for line, name in (("make a", "a"), ("make b", "b"), ("make c", "c")):
        ask(line).make("/stage", "null", name=name)


# -- the order ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("line", [
    "undo everything you did since I opened the scene", "Undo everything SYNAPSE changed", "revert all your changes since the scene was opened",
    "please undo all of it since I opened this file", "take back everything you did since opening the scene", "undo everything you did today",
    "can you undo everything you've done in this session?", "roll back all of your edits since we started, thanks"])
def test_the_order_is_heard(line):
    assert undo_all.means_all(line)


@pytest.mark.parametrize("line", [
    "undo that", "undo everything but the camera", "undo everything since lunch", "undo all the lights", "undo your last change",
    "undo everything you did to the key light", "don't undo everything you did today", "what did you change since I opened the scene?",
    "undo everything I did today", "undo everything you just did", "scrap the whole session idea", "take back everything I said",
    "undo everything you did today except the fog", "undo everything you did and make it blue", "rewind the timeline", "undo my work today"])
def test_another_line_is_not(line):
    assert not undo_all.means_all(line)


# -- one yes ------------------------------------------------------------------------------------------

def test_three_requests_go_after_one_yes(chat, hou):  # noqa: F811
    own(hou)
    opened = hou.picture()["stage"]
    three(chat.ask)
    assert chat._send("undo everything") is True
    asked = chat.shown[-1]
    assert "Undo 3 steps in Houdini, for 3 requests" in asked and "\"make b\": 1 step" in asked
    assert "all of SYNAPSE's steps since this scene was opened" in asked and len(hou.undos.undoLabels()) == 4
    chat._send("yes")
    assert hou.picture()["stage"] == opened and hou.undos.undoLabels() == ("Move node",)
    assert "Those were all of SYNAPSE's steps" in chat.shown[-1] and "3 times for all of it" in chat.shown[-1]
    chat._send("yes")
    assert hou.undos.undoLabels() == ("Move node",)


@pytest.mark.parametrize("answer", ["no", "yes but keep b", "maybe", "what stays?"])
def test_without_a_plain_yes_nothing_goes(chat, hou, answer):  # noqa: F811
    three(chat.ask)
    chat._send("undo everything")
    chat._send(answer)
    assert len(hou.undos.undoLabels()) == 3


def test_a_step_that_came_after_the_question_asks_again(chat, hou):  # noqa: F811
    three(chat.ask)
    chat._send("undo everything")
    own(hou)
    chat._send("yes")
    assert len(hou.undos.undoLabels()) == 4
    assert "Something changed since that question" in chat.shown[-2] and "“Move node”" in chat.shown[-1]


def test_it_goes_down_to_the_artists_step_and_names_what_stays(chat, hou):  # noqa: F811
    chat.ask("make a").make("/stage", "null", name="a")
    own(hou)
    chat.ask("make b").make("/stage", "null", name="b")
    chat.ask("make c").make("/stage", "null", name="c")
    select(hou)
    chat._send("undo everything you did since I opened the scene")
    asked = chat.shown[-1]
    assert "for 2 requests" in asked and "“Move node”, which isn't a step of SYNAPSE's. SYNAPSE doesn't undo past it." in asked and "One older request: \"make a\"" in asked
    assert "another program" not in asked
    assert "all of SYNAPSE's steps" not in asked
    chat._send("yes")
    assert hou.undos.undoLabels()[0] == "Move node" and hou.node("/stage/a") and hou.own_work == ["mine"]
    assert "\"make a\"" in chat.shown[-1] and "all of SYNAPSE's steps" not in chat.shown[-1]


def test_the_artists_step_inside_a_request_keeps_that_request_whole(chat, hou):  # noqa: F811
    turn = chat.ask("make two")
    turn.make("/stage", "null", name="a")
    own(hou)
    turn.make("/stage", "null", name="b")
    chat._send("undo everything you did today")
    assert "lies between the steps for \"make two\"" in chat.shown[-1] and len(hou.undos.undoLabels()) == 3
    chat.ask("make c").make("/stage", "null", name="c")
    chat._send("undo everything")
    assert "that request stays whole" in chat.shown[-1]
    chat._send("yes")
    assert hou.node("/stage/a") and hou.node("/stage/b") and not hou.node("/stage/c")


# -- what "everything" may not claim ------------------------------------------------------------------

def test_a_list_that_lost_its_oldest_steps(hou, ask):  # noqa: F811
    three(ask)
    del hou.undos._undo[0]
    plan = record.reach(hou.undos)
    assert plan.how == record.TAKEN and len(plan.requests) == 2 and not plan.all
    assert "doesn't reach back to SYNAPSE's first one" in " ".join(undo_all._stays(plan))


def test_a_request_that_lost_its_first_half_stays_whole(hou, ask):  # noqa: F811
    turn = ask("make two")
    turn.make("/stage", "null", name="a")
    turn.make("/stage", "null", name="b")
    del hou.undos._undo[0]
    plan = record.reach(hou.undos)
    assert plan.how == record.CUT and not plan.labels
    assert "no longer holds all of \"make two\"" in undo_all._nothing(plan)


def test_a_merge_empties_the_list(hou, ask):  # noqa: F811
    three(ask)
    hou.undos._undo.clear()
    assert record.reach(hou.undos).how == record.GONE
    ask("make d").make("/stage", "null", name="d")
    plan = record.reach(hou.undos)
    assert len(plan.requests) == 1 and not plan.all


def test_more_requests_than_undo_that_remembers(hou, ask):  # noqa: F811
    empty = hou.picture()
    for i in range(60):
        ask("make %d" % i).make("/stage", "null", name="n%d" % i)
    plan = record.reach(hou.undos)
    assert len(plan.requests) == 60 and plan.all
    assert record.take_back_all(hou.undos, plan).how == record.TAKEN and hou.picture() == empty


@pytest.mark.parametrize("what", ["silent", "unlisted"])
def test_work_without_a_step_is_named(hou, ask, what):  # noqa: F811
    three(ask)
    setattr(record._requests[1], what, True)
    plan = record.reach(hou.undos)
    assert not plan.all and "Part of \"make b\": it left no undo step" in " ".join(undo_all._stays(plan))


def outside(ask, name="o"):  # noqa: F811
    ask("x").call("houdini_create_node", "create_node", outside=True, parent="/stage", type="null", name=name)


def test_another_programs_change_goes_too_and_is_named(chat, hou):  # noqa: F811
    outside(chat.ask)
    three(chat.ask)
    plan = record.reach(hou.undos)
    assert len(plan.requests) == 3 and len(plan.labels) == 4 and not plan.stop
    chat._send("undo everything")
    assert "no request, but a button or another program: “SYNAPSE: houdini_create_node" in chat.shown[-1]
    chat._send("yes")
    assert not hou.node("/stage").children()


def test_another_programs_change_that_fell_off_the_list_is_named(hou, ask):  # noqa: F811
    outside(ask)
    three(ask)
    del hou.undos._undo[0]
    plan = record.reach(hou.undos)
    assert not plan.all and "another program's" in " ".join(undo_all._stays(plan))


@pytest.mark.parametrize("label", ["SYNAPSE: Flow \u00b7 Down", "Import World Labs Gaussian splat", "SYNAPSE Identify cleanup"])
def test_a_buttons_step_is_synapses(chat, hou, label):  # noqa: F811
    own(hou, "button", label)
    chat._send("undo everything you did since I opened the scene")
    assert "a button or another program: “%s” (1 step)" % label in chat.shown[-1] and "all of SYNAPSE's steps" not in chat.shown[-1]
    chat._send("yes")
    assert hou.own_work == []


def test_begun_again_after_a_redo(hou, ask):  # noqa: F811
    """A call that leaves no step keeps the redo list, so the first change can still come back."""
    ask("make a").make("/stage", "null", name="a")
    hou.undos.performUndo()
    ask("look").call("synapse_sim_cache", "sim_cache", action="status", node="/stage")
    hou.undos.performRedo()
    ask("make b").make("/stage", "null", name="b")
    assert record.reach(hou.undos).all
    del hou.undos._undo[0]
    assert not record.reach(hou.undos).all


def test_a_look_at_a_cache_is_no_change(hou, ask):  # noqa: F811
    ask("make a").make("/stage", "null", name="a")
    ask("how far is the cache").call("synapse_sim_cache", "sim_cache", action="status", node="/stage")
    plan = record.reach(hou.undos)
    assert plan.all and not plan.loose


def test_work_with_undo_off_has_its_own_reason(hou, ask):  # noqa: F811
    hou.undos.on = False
    ask("make a").make("/stage", "null", name="a")
    hou.undos.on = True
    plan = record.reach(hou.undos)
    assert plan.how == record.NO_STEP and "left no step" in undo_all._nothing(plan)


def test_asked_again_when_all_of_it_is_gone(chat, hou):  # noqa: F811
    own(hou)
    three(chat.ask)
    chat._send("undo everything")
    chat._send("yes")
    chat._send("undo everything you did since I opened the scene")
    assert "None of SYNAPSE's steps is in Houdini's undo list now" in chat.shown[-1]


@pytest.mark.parametrize("count", [1, 3])
@pytest.mark.parametrize("line", ["undo everything but make a", "undo everything but the camera", "undo everything except a", "undo everything you did but not the light",
    "undo everything. I still need the camera", "undo everything, the camera excepted", "undo everything, well, the last three", "undo everything, camera stays",
    "undo everything, I'm keeping the camera", "undo everything, just the last two", "undo everything and the camera should stay", "undo everything (camera stays)"])
def test_an_exception_undoes_nothing(chat, hou, line, count):  # noqa: F811
    for i in range(count):
        chat.ask("make a camera and a light").make("/stage", "null", name="n%d" % i)
    chat._send(line)
    assert len(hou.undos.undoLabels()) == count and "Undo it?" not in "".join(chat.shown)


@pytest.mark.parametrize("line", ["undo everything, camera stays", "undo everything, I'm keeping the camera"])
def test_an_exception_is_answered_and_not_kept_as_a_decision(chat, hou, line):  # noqa: F811
    chat.ask("make a camera and a light").make("/stage", "null", name="camera")
    chat._send(line)
    assert "leave a part of it out" in chat.shown[-1] and "Decision saved" not in "".join(chat.shown)


@pytest.mark.parametrize("line, rest", [
    ("undo everything, it looks bad", ""), ("undo everything, just do it", ""), ("undo everything, the client hates it", ""),
    ("undo everything and add a light that stays on the rock", "add a light that stays on the rock"), ("undo everything, i want to start over", "i want to start over")])
def test_a_remark_or_new_work_sets_no_limit(line, rest):
    order = undo_words.read(line, ["make a light"])
    assert order.everything and not order.limited and order.rest == rest


def test_a_part_of_it_is_not_all_of_it(chat, hou):  # noqa: F811
    three(chat.ask)
    chat.ask("scatter rocks").make("/stage", "null", name="rocks")
    chat._send("undo everything you did to the rocks")
    assert len(hou.undos.undoLabels()) == 4 and "Undo it?" not in "".join(chat.shown)


def test_all_of_it_undone_by_hand_and_begun_again(hou, ask):  # noqa: F811
    three(ask)
    for _ in range(3):
        hou.undos.performUndo()
    ask("make d").make("/stage", "null", name="d")
    plan = record.reach(hou.undos)
    assert len(plan.requests) == 1 and plan.all


def test_another_scene_has_none_of_it(hou, ask):  # noqa: F811
    three(ask)
    hou.hipFile.clear()
    record.new_scene(running=False)
    assert record.reach(hou.undos).how == record.NOTHING


def test_a_running_cache_stops_it(chat, hou, monkeypatch):  # noqa: F811
    from synapse.sims import cache_control
    three(chat.ask)
    chat._send("undo everything")
    monkeypatch.setattr(cache_control, "writing", lambda: ("/obj/sim/cache",))
    chat._send("yes")
    assert len(hou.undos.undoLabels()) == 3 and "A cache is being written on /obj/sim/cache" in chat.shown[-1]


def test_the_step_that_started_a_cache_is_not_passed(hou, ask):  # noqa: F811
    ask("make a").make("/stage", "null", name="a")
    own(hou, "c", record.START_CACHE)
    plan = record.reach(hou.undos)
    assert plan.how == record.NEWER and "a cache that SYNAPSE started" in undo_all._nothing(plan)


def test_houdini_stops_partway(chat, hou, monkeypatch):  # noqa: F811
    three(chat.ask)
    chat._send("undo everything")
    real, count = hou.undos.performUndo, []

    def undo():
        count.append(1)
        if len(count) == 3:
            raise RuntimeError("no")
        real()
    monkeypatch.setattr(hou.undos, "performUndo", undo, raising=False)
    chat._send("yes")
    said = chat.shown[-1]
    assert "2 of 3 steps are undone: all of \"make c\", \"make b\"" in said and "half undone" not in said
    assert len(hou.undos.undoLabels()) == 1 and not hou.undos._depth


def test_a_request_left_half_undone_is_named(chat, hou, monkeypatch):  # noqa: F811
    turn = chat.ask("make two")
    turn.make("/stage", "null", name="a")
    turn.make("/stage", "null", name="b")
    chat._send("undo everything you did today")
    real, count = hou.undos.performUndo, []
    monkeypatch.setattr(hou.undos, "performUndo", lambda: (count.append(1), real() if len(count) == 1 else 1 / 0), raising=False)
    chat._send("yes")
    assert "1 of 2 steps are undone. \"make two\" may be half undone" in chat.shown[-1]


def test_a_step_that_adds_a_step_of_its_own_is_noticed(hou, ask, monkeypatch):  # noqa: F811
    """A node whose callback edits the scene while it is undone."""
    three(ask)
    plan, real = record.reach(hou.undos), hou.undos.performUndo
    monkeypatch.setattr(hou.undos, "performUndo", lambda: (real(), own(hou, "echo", "Callback")), raising=False)
    done = record.take_back_all(hou.undos, plan)
    assert done.how == record.STOPPED and done.steps == 0 and done.part is None


@pytest.mark.parametrize("mode", ["auto", "mouse up", "manual"])
def test_nothing_cooks_meanwhile_and_the_mode_comes_back(hou, mode):  # noqa: F811
    hou._mode = mode
    with pytest.raises(ValueError), undo_all._no_cooking(hou):
        assert hou._mode == "manual"
        raise ValueError
    assert hou._mode == mode and hou.undos.undoLabels() == ()


@pytest.mark.parametrize("how", ["done", "no", "changed since", "blocked", "stopped"])
def test_it_leaves_no_step_of_its_own(chat, hou, monkeypatch, how):  # noqa: F811
    """Houdini makes an undo step of a change of the update mode. That step emptied the artist's redo list."""
    three(chat.ask)
    own(hou, "undone by hand")
    hou.undos.performUndo()
    steps, redo = hou.undos.undoLabels(), hou.undos.redoLabels()
    assert redo == ("Move node",) and hou._mode == "auto"
    chat._send("undo everything")
    assert (hou.undos.undoLabels(), hou.undos.redoLabels()) == (steps, redo)
    if how == "changed since":
        hou.undos.performUndo()
        steps, redo = hou.undos.undoLabels(), hou.undos.redoLabels()
    elif how == "blocked":
        monkeypatch.setattr(chat, "_spatial_running", True, raising=False)
    elif how == "stopped":
        real, left = hou.undos.performUndo, [1]

        def once():
            if not left:
                raise RuntimeError("no")
            left.pop()
            real()
        monkeypatch.setattr(hou.undos, "performUndo", once)
    chat._send("no" if how == "no" else "yes")
    gone = {"done": 3, "stopped": 1}.get(how, 0)
    assert hou.undos.undoLabels() == steps[gone:] and hou._mode == "auto"
    assert hou.undos.redoLabels() == tuple(reversed(steps[:gone])) + redo


def put_back(hou, panel=None):  # noqa: F811
    record.begin("take back SYNAPSE's changes", panel)
    with record.build(record.PUT_BACK, hou.undos):
        hou.undos.write("x", lambda: None, lambda: None)


def test_asked_twice_it_doesnt_bring_synapses_values_back(chat, hou):  # noqa: F811
    """The settings under the artist's own step went back as one step. Undoing that one would undo the wrong thing."""
    three(chat.ask)
    own(hou)
    put_back(hou, chat)
    steps = hou.undos.undoLabels()
    chat._send("undo everything you did since I opened the scene")
    assert "the one that put settings back to before SYNAPSE" in chat.shown[-1]
    chat._send("yes")
    assert hou.undos.undoLabels() == steps
    chat.ask("make d").make("/stage", "null", name="d")          # newer work still goes, down to that step
    chat._send("undo everything you did since I opened the scene")
    chat._send("yes")
    assert hou.undos.undoLabels() == steps and "The step that put settings back" in chat.shown[-1]


def test_with_all_of_it_in_reach_that_step_goes_too(chat, hou):  # noqa: F811
    three(chat.ask)
    put_back(hou, chat)
    chat._send("undo everything")
    chat._send("yes")
    assert not hou.undos.undoLabels()


# -- any order of work --------------------------------------------------------------------------------

@pytest.mark.parametrize("seed", range(150))
def test_any_mix_of_work(hou, ask, seed):  # noqa: F811
    """Whatever happened: no step of the artist's goes, "all" means that no node of SYNAPSE's is left,
    and a request goes whole or not at all."""
    rng, turn, n = random.Random(seed), None, 0
    for _ in range(rng.randrange(3, 30)):
        what = rng.choice("rrssssaacuudo")
        if what == "r" or turn is None:
            turn = ask("request %d" % n)
        elif what == "s":
            turn.make("/stage", "null", name="s%d" % n)
        elif what == "a":
            own(hou, "a%d" % n)
        elif what == "c":
            select(hou)
        elif what == "u" and hou.undos._undo:
            hou.undos.performUndo()
        elif what == "d" and hou.undos._undo and rng.random() < .3:
            del hou.undos._undo[0]
        elif what == "o" and rng.random() < .3:
            turn.call("houdini_create_node", "create_node", outside=True, parent="/stage", type="null", name="o%d" % n)
        n += 1
    artists, before = list(getattr(hou, "own_work", [])), {x._name for x in hou.node("/stage")._nodes}
    plan = record.reach(hou.undos)
    if plan.how != record.TAKEN:
        assert not plan.labels and not (plan.all and before)
        return
    assert record.take_back_all(hou.undos, plan).how == record.TAKEN
    after = {x._name for x in hou.node("/stage")._nodes}
    assert getattr(hou, "own_work", []) == artists
    assert not plan.all or not after
    for request in plan.requests:
        assert not [path for path, _ in request.made if path.rsplit("/", 1)[1] in after]
    assert record.reach(hou.undos).how != record.TAKEN
