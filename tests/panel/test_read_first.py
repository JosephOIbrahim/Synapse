"""A question is read by code, to its end, before the model answers it (panel/read_first.py).

The scenes are made up for this file. Each reply is one of the shallow kinds the rehearsal of 5.111.0
showed: one step short, the network and not the node, "not there", "nothing wrong", a change on a question.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from synapse.panel import read_first
from tests.panel import dive_scenes as S

ROOT = Path(__file__).resolve().parents[2]
LIFT = "/obj/crane/arm/joint/lift"
SYSTEM = "You are SYNAPSE.\n\n## Current Scene Context\n\n- Network: %s\n- Selected: (none)\n\nLast words."


@pytest.fixture
def scene(monkeypatch):
    s = S.scene(monkeypatch)
    base = s.geo("base")
    plate = s.node(base, "box", "plate", sizex=3.0)
    slab = s.node(base, "xform", "slab", plate)
    slab.parm("tx").setExpression("ch('../plate/sizex')")
    dots = s.node(base, "scatter", "dots", slab, npts=40)
    s.display(s.node(base, "null", "OUT", s.node(base, "color", "paint", dots)))
    spare = s.node(base, "xform", "spare", plate)
    crane = s.geo("crane")
    joint = s.node(s.node(crane, "subnet", "arm"), "subnet", "joint")
    lift = s.node(joint, "xform", "lift", s.node(joint, "box", "hook"))
    lift.parm("ty").setExpression("ch('/obj/base/slab/tx') * 2")
    s.display(lift)
    broken = s.geo("fence")
    post = s.node(s.node(broken, "subnet", "row"), "box", "post")
    S.lighting(s)
    s.cook_all()
    s.set_error(post, "Bad size on post")
    s.reset_counts()
    s.spare = spare
    return s


def found(scene, line, network="/obj"):
    got = read_first.read(scene.hou, line, network)
    assert not scene.cooks, scene.cooks
    return got


def note(scene, line, reply, network="/obj"):
    return read_first.note(found(scene, line, network), line, reply)


# -- question or order ------------------------------------------------------------------------------

@pytest.mark.parametrize("line", [
    "why is the hero not showing?", "where does tx on slab come from?", "how do I set the exposure on key?", "is there a light called rim?",
    "what does this network do and where does the color come from?", "can you tell me why the box is red", "can you check if the material is assigned",
    "show me where pscale is set", "why is my render black, is it the light?", "what's the exposure of key", "i want to know where Cd is set",
    "What is set on key: intensity or exposure?", "why is it red? I want to understand it", "can the key be brighter?", "should the rim be brighter?", "could the key be softer?", "[Context: /obj/base]\nwhy is this red?"])
def test_a_question_asks_only(line):
    assert read_first.only_asks(line)


@pytest.mark.parametrize("line", [
    "can you make the box red?", "why is it red? fix it", "why is the light so bright, turn it down", "could you add a light?", "set exposure to 2",
    "what's wrong with the hero? please repair it", "why is it broken and fix it", "is the key on? if not turn it on", "can we get more light in here?",
    "make it brighter?", "What it is missing is a rim light.", "i want to see it through a 105", "The chair has cameras but no lights. Get the lights in.",
    "Is it too much to ask for a gold chair?", "show me the box in red", "is it possible to add a light?", "where is the box? delete it", "why don't you bypass smooth1", "how about a warmer key?",
    "can you get the key brighter?", "check the hero and correct it", "is the box red? it should be blue", "key to 3?", "a bit more fill?", "", "Use the `x` tool."])
def test_what_could_be_an_order_is_not_held_back(line):
    assert not read_first.only_asks(line)


# -- each shallow kind -------------------------------------------------------------------------------

def test_a_value_is_read_to_its_source(scene):
    line = "where does ty on lift come from?"
    got = found(scene, line)
    assert LIFT + "/ty is 6 and comes from /obj/base/plate/sizex (3), by way of /obj/base/slab/tx" in read_first.line_for_model(got)
    short = read_first.note(got, line, "It is an expression that reads tx on slab.")
    assert short.count("From the scene:") == 1 and "Check:" not in short and "/obj/base/plate/sizex" in short
    assert read_first.note(got, line, "It reads slab's tx, and that reads sizex on plate, which is 3.") == ""


def test_a_value_the_points_carry_is_read_to_the_node_that_makes_it(scene):
    line = "where does the color on OUT in base come from?"
    assert "/obj/base/paint" in note(scene, line, "It comes from the base object.")
    assert note(scene, line, "The paint node sets it.") == ""


def test_the_node_is_named_and_not_its_network(scene):
    line = "which node lifts the crane?"
    assert LIFT in note(scene, line, "The crane object does that.") and note(scene, line, "The lift node inside joint.") == ""


@pytest.mark.parametrize("line,reply", [
    ("is there a node called lift?", "No, I can't find a node called lift in the scene."), ("where is lift?", "There is no lift node here in /obj/crane."),
    ("is there a node called hook?", "`hook` does not exist."), ("are there any lights?", "There are no lights in the scene.")])
def test_what_is_there_is_not_called_missing(scene, line, reply):
    assert "Check:" in note(scene, line, reply)


@pytest.mark.parametrize("reply", [
    "There is no lift setting on it.", "lift is missing an input.", "There is no lift in /obj/base.", "If there is no lift node, make one.",
    "There is no error on lift.", "lift is at " + LIFT + "."])
def test_a_true_no_gets_no_correction(scene, reply):
    assert "is in the scene" not in note(scene, "where is lift?", reply)


def test_a_fault_below_is_found(scene):
    line = "is anything wrong with fence?"
    text = note(scene, line, "Nothing is wrong with fence.")
    assert "/obj/fence/row/post reports: Bad size on post." in text
    assert note(scene, line, "post has an error: Bad size on post.") == ""
    assert "Bad size on post" not in note(scene, "is anything wrong with crane?", "Nothing is wrong with crane.")


def test_what_keeps_a_node_from_showing_is_said(scene):
    line = "why is spare not showing?"
    assert "display flag is on /obj/base/OUT" in note(scene, line, "It should show.")
    assert note(scene, line, "The display flag is on OUT, and spare is not before it.") == ""


def test_inside_a_locked_asset(scene):
    line = "what is the exposure on key_grade?"
    got = found(scene, line, "/stage")
    assert "/stage/seq_rig/key_grade/exposure is typed there: 7" in read_first.line_for_model(got)
    assert "/stage/seq_rig/key_grade" in read_first.note(got, line, "There is no light called key_grade on the stage.")


def test_points_are_counted_when_they_are_there_and_never_by_a_cook(scene):
    line = "how many points does dots have?"
    assert "/obj/base/dots has 40 points" in note(scene, line, "I can't tell without a cook.")
    assert note(scene, line, "It has 40 points.") == ""
    scene.hou.node("/obj/base/dots").parm("npts").set(50)
    assert "has not cooked" in note(scene, line, "It has 40 points.")


def test_two_nodes_of_one_name_are_both_given(scene):
    scene.node(scene.geo("roof"), "scatter", "dots", npts=7)
    line = "what is npts on dots?"
    assert "/obj/base/dots or /obj/roof/dots" in note(scene, line, "It is 40.")
    assert note(scene, line, "Which one do you mean?") == ""


def test_a_reading_cut_short_says_so(scene, monkeypatch):
    ticks = iter(range(0, 10000, 3))
    monkeypatch.setattr("time.monotonic", lambda: next(ticks))
    got = read_first.read(scene.hou, "is anything wrong with crane?", "/obj")
    assert got.not_read and "Check: not read:" in read_first.note(got, "is anything wrong with crane?", "All is fine.")


# -- a real turn ---------------------------------------------------------------------------------------

@pytest.fixture
def turn(scene, monkeypatch):
    pytest.importorskip("PySide6")
    from synapse.panel import claude_worker
    from synapse.server import main_thread
    from test_task_history import provider
    sent = []
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, *a, **k: fn())
    monkeypatch.setattr(claude_worker, "try_mcp_tool_call", lambda name, given: sent.append(name) or {"ok": True})
    monkeypatch.setattr(claude_worker, "is_tool_allowed_for_worker", lambda *a, **k: (True, ""))
    monkeypatch.setenv("SYNAPSE_RECIPES", "0")
    monkeypatch.setenv("SYNAPSE_READ_FIRST", "1")
    monkeypatch.setenv("SYNAPSE_READ_LINES", "1")

    def run(line, steps, network="/obj"):
        steps = iter(steps)

        def script(_kwargs):
            step = next(steps)
            if isinstance(step, str):
                return "end_turn", [{"type": "text", "text": step}]
            return "tool_use", [{"type": "tool_use", "id": "c%d" % len(fake.requests), "name": step[0], "input": step[1]}]
        fake, shown = provider(script), []
        fake.context_window = lambda *a, **k: 16384
        worker = claude_worker.ClaudeWorker([{"role": "user", "content": line}], tools=[], provider=fake, system_prompt=SYSTEM % network)
        worker.token_received.connect(shown.append)
        worker.run()
        return SimpleNamespace(worker=worker, sent=sent, shown="".join(shown), first=json.dumps(fake.requests[0]) + worker._system)
    return run


def test_the_model_is_given_the_reading_and_the_reply_is_checked(turn):
    ran = turn("where does ty on lift come from?", ["It comes from tx on slab."])
    assert "Read in the scene for this question" in ran.first and "/obj/base/plate/sizex" in ran.first
    assert ran.shown.count("From the scene:") == 1 and "/obj/base/plate/sizex" in ran.shown


def test_as_shipped_nothing_is_read_or_added_and_a_question_still_changes_nothing(turn, monkeypatch):
    for name in ("SYNAPSE_READ_FIRST", "SYNAPSE_READ_LINES"):
        monkeypatch.delenv(name)
    ran = turn("why is lift so high?", [("houdini_set_parm", {"node": LIFT, "parm": "ty", "value": 0}), "It comes from tx on slab."])
    assert "Read in the scene for this question" not in ran.first and "From the scene:" not in ran.shown and "Check:" not in ran.shown
    assert ran.sent == [] and "Nothing was changed, because your message read as a question." in ran.shown


def test_the_reading_alone_adds_no_line(turn, monkeypatch):
    monkeypatch.delenv("SYNAPSE_READ_LINES")
    ran = turn("where does ty on lift come from?", ["It comes from tx on slab."])
    assert "Read in the scene for this question" in ran.first and "From the scene:" not in ran.shown


def test_an_answer_from_the_reading_is_not_called_unread(turn):
    ran = turn("where does ty on lift come from?", ["/obj/base/plate/sizex is 3, and %s follows it." % LIFT])
    assert "did not read the scene" not in ran.shown and "Check:" not in ran.shown


@pytest.mark.parametrize("name,given", [
    ("houdini_set_parm", {"node": LIFT, "parm": "ty", "value": 0}), ("houdini_execute_python", {"code": "hou.node('/obj/crane').destroy()"}),
    ("houdini_delete_node", {"node": LIFT}), ("synapse_call_tool", {"name": "houdini_set_parm", "args": {"node": LIFT, "parm": "ty", "value": 0}})])
def test_a_question_changes_nothing(turn, name, given):
    ran = turn("why is lift so high?", [(name, given), "It follows /obj/base/plate/sizex."])
    assert ran.sent == [] and "did not work" not in ran.shown
    from test_task_history import results
    refused = json.loads(results(ran.worker.get_messages())[0]["content"])
    assert refused["reason"] == read_first.REASON and refused["dispatched"] == "no"


def test_an_order_still_runs(turn):
    ran = turn("why is lift so high? lower it", [("houdini_set_parm", {"node": LIFT, "parm": "ty", "value": 0}), "Done."])
    assert ran.sent == ["houdini_set_parm"]


def test_asking_how_a_cache_is_doing_is_not_a_change(turn):
    ran = turn("is the cache done yet?", [("synapse_sim_cache", {"action": "status"}), ("synapse_sim_cache", {"action": "run"}), "Not yet."])
    assert ran.sent == ["synapse_sim_cache"]


def test_a_complaint_is_read_and_locks_nothing(turn):
    ran = turn("cranked ty on lift and it looks the same", ["Hm."])
    assert "/obj/base/plate/sizex" in ran.first and ran.worker._only_asked is False


def test_a_plain_order_is_not_read_for(turn):
    ran = turn("set ty on lift to 2", ["Done."])
    assert "Read in the scene for this question" not in ran.first


def test_a_reading_that_fails_leaves_the_question_to_the_model(turn, monkeypatch):
    monkeypatch.setattr(read_first, "read", lambda *a: 1 / 0)
    ran = turn("why is lift so high?", [("houdini_set_parm", {"node": LIFT, "parm": "ty", "value": 0}), "It is an expression."])
    assert ran.sent == [] and "Check:" not in ran.shown


def test_done_after_a_refused_change_is_corrected(turn):
    ran = turn("why is lift so high?", [("houdini_set_parm", {"node": LIFT, "parm": "ty", "value": 0}), "Done. I set ty on %s to 0." % LIFT])
    print(ran.shown)
    assert ran.sent == [] and "Check:" in ran.shown and ran.worker.last_turn_check["failed"] == []


# -- what the first outside check found -------------------------------------------------------------

@pytest.mark.parametrize("extra", [{"action": "status"}, {"operation": "list"}, {"action": "get"}])
def test_a_word_added_to_a_change_does_not_let_it_through(turn, extra):
    ran = turn("why is lift so high?", [("houdini_set_parm", {"node": LIFT, "parm": "ty", "value": 0, **extra}), "It follows /obj/base/plate/sizex."])
    assert ran.sent == []


def test_points_counted_wrongly_are_corrected(scene):
    line = "how many points does dots have?"
    assert "40" in note(scene, line, "dots has 400 points.") and "Check:" not in note(scene, line, "dots has 40 points.")


def test_the_same_name_in_another_place_is_not_the_source(scene):
    said = note(scene, "where does ty on lift come from?", "It comes from ty on /obj/base/slab.")
    assert "/obj/base/plate/sizex" in said


def test_the_last_node_that_changes_a_color_is_named(monkeypatch):
    s = S.scene(monkeypatch)
    geo = s.geo("wall")
    first = s.node(geo, "color", "undercoat", s.node(geo, "box", "brick"))
    s.display(s.node(geo, "color", "topcoat", first, colorr=0.2))
    s.cook_all()
    line = "where does Cd on wall come from?"
    assert "/obj/wall/topcoat" in read_first.note(read_first.read(s.hou, line, "/obj"), line, "It comes from undercoat.")


@pytest.mark.parametrize("line,reply,has", [
    ("what kind of node is dots?", "dots is a box.", "scatter"), ("what is inside arm?", "Nothing much.", "joint (subnet)"),
    ("what goes into dots?", "The plate goes in.", "/obj/base/slab"), ("what uses sizex on plate?", "Nothing else uses it.", "/obj/base/slab")])
def test_other_things_that_are_read(scene, line, reply, has):
    assert has in note(scene, line, reply)



# -- what the second outside check found -----------------------------------------------------------

@pytest.mark.parametrize("line", [
    "why does the ball have no material and is it assigned?", "why is it red and does that come from them?", "why is the key bright and is it the exposure?",
    "what should I look at?", "is there a way to tell which light is brightest", "can i see where the brown is set", "is it possible that mud doesnt exist",
    "am i looking at the right output", "im confused about where the red comes from", "will the pebbles render", "why is it dark? it was fine yesterday"])
def test_more_questions_ask_only(line):
    assert read_first.only_asks(line)


@pytest.mark.parametrize("line", [
    "is it dark? I'd love it brighter", "why is it dim? Exposure 4.", "is the key on? Toggle it", "why is it hidden? Show it", "is there a light? we could use one",
    "can you check the box and, if it's red, repaint", "why no shadows? Shadows on.", "do you think you could add a fill light", "how do i fix this, or better just do it",
    "are you able to disable offset_fix", "why is this red? " + "x " * 1500])
def test_more_that_could_be_orders_are_not_held_back(line):
    assert not read_first.only_asks(line)


def test_the_value_now_is_not_worked_out_when_that_could_cook(scene):
    scene.hou.node("/obj/base/plate").parm("sizex").setExpression('npoints("../dots")')
    scene.set(scene.hou.node("/obj/base/dots"), npts=50)
    scene.reset_counts()
    found(scene, "what is tx on slab?")


def test_every_kind_of_light_is_a_light(scene):
    scene.node("/stage", "domelight", "sky")
    text = read_first.line_for_model(found(scene, "how many lights are there?", "/stage"))
    assert "/stage/sky" in text and "The scene has" in note(scene, "are there any lights?", "There are no lights in the scene.", "/stage")


def test_a_bypassed_node_and_a_switch_are_told(scene):
    base = scene.hou.node("/obj/base")
    scene.node(base, "switch", "pick", base.node("plate"), base.node("slab"), input=1)
    base.node("spare").bypass(True)
    assert "/obj/base/slab" in note(scene, "what is pick set to?", "pick is a switch.")
    assert "/obj/base/spare is bypassed" in note(scene, "why does spare do nothing?", "It moves things.")
    assert "/obj/base/spare" in note(scene, "anything bypassed here?", "No, nothing is bypassed.", "/obj/base")
    assert note(scene, "anything bypassed here?", "Yes, spare is bypassed.", "/obj/base") == ""


def test_points_of_a_node_named_by_its_name(scene):
    assert "40 points" in note(scene, "how many dots", "There are 12 dots.")


@pytest.mark.parametrize("line", ["why is it red? the key to 2", "is the dome on? no dome this time", "is it too bright? that one off", "is it dark. exposure 4",
                                  "why is it dark, exposure 4", "why is it flat? i'm thinking a rim", "could it be the dome? the dome off"])
def test_a_sentence_without_a_verb_after_a_question_can_be_an_order(line):
    assert not read_first.only_asks(line)


@pytest.mark.parametrize("reply", ["I can't see the hook in the camera view.", "The hook is missing from the light linking.", "I can't see the lift in the render."])
def test_not_seen_in_a_picture_is_not_a_missing_node(scene, reply):
    assert "Check:" not in note(scene, "why can't i see the hook?", reply)


def test_a_reply_that_says_not_bypassed_is_corrected(scene):
    scene.hou.node("/obj/base/spare").bypass(True)
    assert "is bypassed" in note(scene, "is spare bypassed?", "No, spare is not bypassed.") and not note(scene, "is spare bypassed?", "Yes, spare is bypassed.")


# -- Houdini's window stays free -------------------------------------------------------------------------

LOOKS = "is anything wrong with the crane, and what is lift's ty made by?"


@pytest.fixture
def by_piece(scene, monkeypatch):
    """Every piece is due at once, and each stay on Houdini's thread is noted."""
    stays = []

    def look(fn, seconds=None, label=""):
        stays.append(seconds)
        return fn(scene.hou)
    monkeypatch.setattr(read_first, "_PIECE", 0.0)
    monkeypatch.setattr(read_first, "_REST", 0.0)
    monkeypatch.setattr("synapse.panel.named_node._look", look)
    scene.stays = stays
    return scene


def test_the_reading_goes_in_pieces_and_finds_the_same(by_piece):
    whole = read_first.read(by_piece.hou, LOOKS, "/obj")
    found = read_first._read_between(LOOKS, "/obj")
    assert len(by_piece.stays) > 20 and found == whole and found.facts


COLD = """
import sys
import pytest
from stand_in import Scene, World
s = Scene(World()).install(pytest.MonkeyPatch())
base = s.geo("base")
s.display(s.node(base, "xform", "lift", s.node(base, "box", "plate", sizex=3.0)))
for name in [m for m in sys.modules if m.split(".")[0] == "synapse"]:
    del sys.modules[name]
from synapse.panel import read_first
if sys.argv[1] == "loaded":
    read_first.load()
before = set(sys.modules)
for line in ("why is nothing showing?", "where does lift ty come from?", "what uses the plate?", "why does lift not show?", "why is the light grey?", "where is the gravel?"):
    for network in ("/obj", "/stage"):
        read_first.read(s.hou, line, network)
print("late:", " ".join(sorted(m for m in set(sys.modules) - before if m.split(".")[0] == "synapse")))
"""


def test_no_code_is_loaded_while_the_window_is_held():
    """The first question of a session used to load it inside its first piece."""
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT / "python"), str(ROOT / "tests"), str(ROOT / "tests" / "dive"), os.environ.get("PYTHONPATH", "")])}

    def late(how):
        ran = subprocess.run([sys.executable, "-c", COLD, how], env=env, cwd=str(ROOT), capture_output=True, text=True, timeout=120)
        assert ran.returncode == 0, ran.stderr[-2000:]
        return ran.stdout.rpartition("late:")[2].split()
    assert late("loaded") == [] and "synapse.server.dive_read" in late("cold")


def test_the_code_is_loaded_before_the_first_piece(by_piece, monkeypatch):
    monkeypatch.setattr(read_first, "load", lambda: by_piece.stays.append("load"))
    read_first._read_between(LOOKS, "/obj")
    assert by_piece.stays[0] == "load" and by_piece.stays.count("load") == 1


def test_each_answer_and_each_piece_is_short(scene, monkeypatch):
    """No part gets more than _ANSWER of the clock, however much is left for the question."""
    given = []
    real = read_first._Clock.budget
    monkeypatch.setattr(read_first._Clock, "budget", lambda clock: given.append(real(clock)) or given[-1])
    read_first.read(scene.hou, "where does lift ty come from and what uses it?", "/obj")
    assert given and all(b.seconds <= read_first._ANSWER <= 0.5 for b in given) and read_first._PIECE <= 0.1


def test_the_pauses_do_not_count_as_reading_time(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(read_first.time, "monotonic", lambda: now[0])
    clock = read_first._Clock(4.0)
    now[0] = 1.0
    pause = iter(clock.rest())
    next(pause)
    now[0] = 9.0
    assert next(pause, "over") == "over" and clock.left == 3.0 and clock.rest() == ()


def test_stop_ends_the_reading(by_piece):
    assert read_first._read_between(LOOKS, "/obj", lambda: len(by_piece.stays) >= 3) is None and len(by_piece.stays) == 3


def test_another_scene_ends_the_reading(by_piece, monkeypatch):
    names = iter(["a.hip", "a.hip"])
    monkeypatch.setattr(type(by_piece.hou.hipFile), "path", lambda _self: next(names, "b.hip"), raising=False)
    assert read_first._read_between(LOOKS, "/obj") is None and len(by_piece.stays) == 3


def test_a_busy_houdini_leaves_what_was_read_and_says_so(by_piece, monkeypatch):
    from synapse.panel import named_node
    look, line = named_node._look, "is anything wrong with the fence?"
    whole = len(read_first.read(by_piece.hou, line, "/obj").facts)
    count = [0]

    def busy(fn, seconds=None, label=""):
        count[0] += 1
        if count[0] > 25:
            raise RuntimeError("Houdini is busy")
        return look(fn, seconds)
    monkeypatch.setattr(named_node, "_look", busy)
    found = read_first._read_between(line, "/obj")
    assert len(found.facts) <= whole and "Houdini was busy" in found.not_read[-1]
    assert "not read" in read_first.note(found, line, "I looked at the fence.")


@pytest.mark.parametrize("line", ["where does the color of base come from?", "where does lift's ty come from?", "what uses the plate?", "why does lift not show?"])
def test_an_answer_that_took_too_long_says_so(scene, monkeypatch, line):
    from synapse.dive.facts import Budget
    monkeypatch.setattr(read_first._Clock, "budget", lambda _clock: Budget(seconds=1e-9))
    said = read_first.line_for_model(read_first.read(scene.hou, line, "/obj"))
    assert re.search("more than a quick look|for lack of time|may not have been read|the reading stopped there", said)


@pytest.fixture
def rocks(monkeypatch):
    s = S.scene(monkeypatch)
    for rock in ("rock_1", "rock_2"):
        geo = s.geo(rock)
        for part in ("left_half", "right_half"):
            s.node(s.node(geo, "subnet", part), "xform", "shift", ty=2.0)
        s.display(s.node(geo, "null", "OUT", s.node(geo, "xform", "slide", s.node(geo, "box", "slab"))))
    s.cook_all()
    return s


@pytest.mark.parametrize("where", ["right_half of rock_2", "/obj/rock_2/right_half", "rock_2/right_half"])
def test_the_networks_a_line_names_say_which_node_is_meant(rocks, where):
    found = read_first.read(rocks.hou, "what is ty on shift in %s?" % where, "/obj")
    assert not found.several and any("/obj/rock_2/right_half/shift/ty is typed there" in f.text for f in found.facts)
    assert not any("/obj/rock_2/ty" in f.text for f in found.facts)


def test_a_question_about_the_network_keeps_its_answer_when_a_node_in_it_is_named(rocks):
    line = "is the display flag in rock_2 on slide?"
    said = read_first.note(read_first.read(rocks.hou, line, "/obj"), line, "Yes, slide has the display flag.")
    assert "the display flag in /obj/rock_2 is on /obj/rock_2/OUT" in said


def test_a_search_that_was_cut_picks_no_node(scene, monkeypatch):
    from synapse.server import dive_read

    def cut(*_given, **_more):
        yield
        return ("/obj/crane/arm/joint/lift",), "the nodes after the first 7, for lack of time"
    monkeypatch.setattr(dive_read, "called_in_pieces", cut)
    found = read_first.read(scene.hou, "what does my_tint do?", "/obj")
    assert not found.nodes and "the nodes after the first 7, for lack of time, while looking for my_tint" in read_first.line_for_model(found)


def test_a_look_that_was_cut_never_says_no_problem_found_alone(scene, monkeypatch):
    from synapse.server import deep_look
    monkeypatch.setattr(deep_look.Look, "in_pieces", lambda self, *_a: iter([setattr(self, "stopped", "time limit")]))
    said = read_first.line_for_model(read_first.read(scene.hou, "is anything wrong?", "/obj"))
    assert "No problem found." not in said and ("the rest was not read" in said or "No problem found" not in said)


def test_a_node_deleted_in_a_pause_costs_only_itself(by_piece, monkeypatch):
    from synapse.panel import named_node
    look, count = named_node._look, [0]

    def deletes(fn, seconds=None, label=""):
        count[0] += 1
        if count[0] == 6:
            by_piece.spare.destroy()
        return look(fn, seconds)
    monkeypatch.setattr(named_node, "_look", deletes)
    found = read_first._read_between("where does lift ty come from?", "/obj")
    assert any("/obj/crane/arm/joint/lift/ty" in f.text for f in found.facts) and count[0] > 6
    assert not any("spare" in f.text for f in found.facts)
