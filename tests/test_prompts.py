"""Typed lines, read by code: the practice files, and what a yes may start. No Qt, no hou."""
from dataclasses import replace
import importlib.util
import json
from collections import Counter
from pathlib import Path

import pytest

from synapse.prompts import commands, reader, reply
from synapse.prompts.actions import ACTIONS
from synapse.prompts.conversation import MODEL, NOTHING_WAITS, RUN, SAY, SHOW, Conversation, Question
from synapse.prompts.kinds import CHANGE, CONSENT
from synapse.prompts.world import World
from synapse.scene_recipes.names import Known

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("prompt_run", ROOT / "harness/prompts/run.py")
run = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run)
SCENES = json.loads((ROOT / "harness/choosing/scenes.json").read_text(encoding="utf-8"))
DATA = ROOT / "tests/data/prompts"
DEV = run.rows(ROOT / "harness/prompts/dev.jsonl")
PRACTICE = run.rows(DATA / "practice.jsonl")
REPLIES = run.rows(ROOT / "harness/prompts/dialogs.jsonl") + run.rows(DATA / "practice_replies.jsonl") + \
    run.rows(DATA / "plainer_replies.jsonl")
OFF = Question("local_only", {"on": False})


def world_of(row):
    scenes = SCENES.get("scenes", SCENES)
    return run.world(scenes[row["scene"]], row.get("adds", {}))


def test_practice_requests_are_read_and_traps_change_nothing():
    wrong, unasked = [], []
    for row in DEV + PRACTICE:
        got, why = run.judge(row, SCENES.get("scenes", SCENES))
        if row["kind"] == "request" and not got.startswith("right"):
            wrong.append((row["id"], why))
        if row["kind"] == "trap" and got != "left alone":
            unasked.append((row["id"], got, why))
    assert not unasked
    assert len(wrong) <= 1, wrong


PLAINER = run.rows(DATA / "plainer.jsonl")
#: What reads or shows something, so it may run without a question.
_LOOKING = {a.id for a in ACTIONS.values() if a.risk == "look"}


def test_roundabout_requests_are_read_and_their_traps_change_nothing():
    wrong = []
    for row in PLAINER:
        got, why = run.judge(row, SCENES.get("scenes", SCENES))
        if row["kind"] == "request" and not got.startswith("right"):
            wrong.append((row["id"], why))
        assert row["kind"] == "request" or got != "unasked", (row["id"], why)
    assert len(wrong) <= 3, wrong


def test_the_second_reading_never_acts_on_the_scene():
    seen = 0
    for row in DEV + PRACTICE + PLAINER:
        world = world_of(row)
        if reader._read(row["text"], world).route == reader.PASS:
            got = reader.read(row["text"], world)
            seen += got.route == reader.ASK
            assert got.route != reader.ACT or got.action in _LOOKING, row["id"]
    assert seen > 20


def test_a_second_reading_never_changes_a_value_the_first_one_found():
    for row in PLAINER:
        first, got = reader._read(row["text"], world_of(row)), reader.read(row["text"], world_of(row))
        if first.route == reader.ASK:
            assert got.action == first.action
            assert all(got.values.get(k) == v for k, v in first.values.items()), row["id"]


def test_nothing_may_leave_this_machine_turns_local_only_on():
    got = reader.read("nothing from this job may leave my machine", World())
    assert (got.action, got.values) == ("local_only", {"on": True})


def test_no_practice_answer_is_a_false_yes():
    for row in (r for r in REPLIES if r["waiting"]):
        said = reply.read(row["reply"], Question(row["waiting"]["action"], row["waiting"]["values"],
                                                 row["waiting"].get("asks")), world_of(row))
        assert said.kind != reply.CONFIRM or row["expect"] == "confirm", row["id"]


@pytest.mark.parametrize("row", DEV + PRACTICE, ids=lambda r: r["id"])
def test_a_line_between_a_question_and_a_yes_uses_up_the_question(row):
    """The yes after it may not turn Local only off, unless the same question is still on screen."""
    talk = Conversation()
    talk.ask(OFF)
    between = talk.take(row["text"], world_of(row))
    still = talk.waiting is OFF
    after = talk.take("yes", world_of(row))
    assert after.kind != MODEL                              # a bare yes is never the model's
    if after.kind == RUN and after.action == "local_only":
        assert still or between.kind == SHOW and after.confirmed is not OFF
    if still:
        assert between.kind == RUN and ACTIONS[between.action].risk == "look"


def test_a_yes_works_once_and_only_for_the_values_it_was_asked_about():
    talk = Conversation()
    talk.ask(Question("render", {"frames": "1-10"}))
    changed = talk.take("frames 1-20", World())
    assert changed.kind == SHOW and changed.question.values["frames"] == "1-20"
    done = talk.take("yes", World())
    assert (done.kind, done.values["frames"]) == (RUN, "1-20")
    assert talk.take("yes", World()).text == NOTHING_WAITS


def test_a_change_to_a_build_builds_it_once():
    talk = Conversation()
    talk.ask(Question("camera", {"focal_length": 50.0}))
    step = talk.take("make it 35mm", World())
    assert (step.kind, step.values["focal_length"], talk.waiting) == (RUN, 35.0, None)


def test_a_yes_to_the_models_own_question_is_the_models():
    assert Conversation().take("yes", World(), model_asked=True).kind == MODEL
    assert Conversation().take("yes", World()).kind == SAY


@pytest.mark.parametrize("line,picked", [("2", "/b"), ("the second one", "/b"), ("last", "/c"), ("/a", "/a")])
def test_a_numbered_list_takes_a_number_or_a_name(line, picked):
    q = Question("cache_start", {}, "node", ("/a", "/b", "/c"))
    said = reply.read(line, q, World(caches=("/a", "/b", "/c")))
    assert (said.kind, dict(said.values)) == (reply.ANSWER, {"node": picked})


def test_a_number_outside_the_list_picks_nothing():
    q = Question("cache_start", {}, "node", ("/a", "/b"))
    assert reply.read("7", q, World(caches=("/a", "/b"))).kind == reply.OTHER


@pytest.mark.parametrize("line", ["render the missing frames", "did the render finish?", "show me the render report"])
def test_the_morning_questions_ask_how_the_render_went(line):
    got = reader.read(line, World())
    assert (got.route, got.action) == (reader.ACT, "render_status")


@pytest.mark.parametrize("line,action,values", [
    ("render frames 1001-1010 at 1920x1080 with 64 samples", "render",
     {"frames": "1001-1010", "resolution": (1920, 1080), "samples": 64}),
    ("render this", "render", {}),
    ("render frames 1-120 overnight", "render", {"frames": "1-120"}),
    ("draft render of frames 1-5", "render", {"frames": "1-5", "purpose": "preview"}),
    ("render frames 1-9 and stop after 90 minutes", "render", {"frames": "1-9", "time_limit_minutes": 90}),
    ("render frames 1-9, at most 30 gb", "render", {"frames": "1-9", "disk_limit_gb": 30}),
])
def test_a_render_always_asks_first(line, action, values):
    got = reader.read(line, World())
    assert (got.route, got.action, dict(got.values)) == (reader.ASK, action, values)
    assert ACTIONS[action].risk == ACTIONS["render_start"].risk == CONSENT


@pytest.mark.parametrize("line", [
    "render it in arnold", "don't render", "render it tomorrow", "did it render?", "render through cam_a instead",
    "how long will the render take", "the render looks great"])
def test_these_do_not_offer_a_render(line):
    assert reader.read(line, World()).action not in ("render", "render_start", "render_cancel")


@pytest.mark.parametrize("line,command", [
    ("open doctor", "run_doctor"), ("help", "open_help"), ("lay out the network across", "flow_across"),
    ("please tidy up this network", "flow"), ("make the text bigger", "text_larger"),
    ("mute notifications", "alerts_quiet"), ("clear all updates", "clear_updates"),
    ("turn on organizing after each build", "organize_on"), ("change the model", "open_model_picker")])
def test_panel_buttons_by_name(line, command):
    assert commands.match(line).id == command


@pytest.mark.parametrize("line,command", [
    ("smooth wires", "wires_smooth"), ("use smooth wires", "wires_smooth"), ("make the wires smooth", "wires_smooth"),
    ("can you smooth out the wires between the nodes?", "wires_smooth"), ("turn on smooth wires please", "wires_smooth"),
    ("make these wires curved", "wires_smooth"), ("use rounded wires in this network", "wires_smooth"),
    ("switch to smooth wiring", "wires_smooth"), ("straight wires", "wires_straight"),
    ("make the wires straight again", "wires_straight"), ("straighten the wires", "wires_straight"),
    ("turn off smooth wires", "wires_straight"), ("turn smooth wires off", "wires_straight")])
def test_the_wire_style_by_name(line, command):
    got = reader.read(line, World())
    assert (got.route, got.action) == (reader.ACT, command) and reader.might(line)


@pytest.mark.parametrize("line", [
    "smooth the wire mesh", "don't use smooth wires", "make a smooth wire", "add a curved wire to the lamp",
    "why are the wires straight?", "smooth the geometry", "wires", "delete the wires", "round the edges of the wires"])
def test_these_do_not_change_the_wire_style(line):
    assert reader.read(line, World()).action not in ("wires_smooth", "wires_straight")


@pytest.mark.parametrize("line", [
    "help me light this", "what does doctor do", "tidy up the shader on the chair", "clear the stage",
    "don't open doctor", "the text is bigger now", "add a key light"])
def test_a_button_needs_the_whole_line(line):
    assert commands.match(line) is None


def test_every_command_is_an_action_with_the_same_risk():
    assert all(ACTIONS[c.id].risk == c.risk for c in commands.COMMANDS)
    assert ACTIONS["clear_updates"].risk == CONSENT and ACTIONS["flow"].risk == CHANGE


@pytest.mark.parametrize("line,yes", [("stop", True), ("Stop!", True), ("please stop", True), ("stop the task", True),
                                      ("stop the camera from moving", False), ("stop?", False), ("don't stop", False)])
def test_stop_is_the_whole_line(line, yes):
    assert commands.is_stop(line) is yes


def test_a_key_is_seen_and_ordinary_text_is_not():
    assert commands.holds_secret("my key is sk-" + "a1B2" * 8)
    assert not commands.holds_secret("sk-ate park with a task-force of chairs, /world/hf_prop")


MODELS = {"Big One 5, Anthropic": ("claude", "big-5"), "Small One, Anthropic": ("claude", "small"),
          "House model, Custom": ("custom", "house")}


@pytest.mark.parametrize("line,route,model", [
    ("switch to house model", reader.ACT, "House model, Custom"), ("use big one 5", reader.ACT, "Big One 5, Anthropic"),
    ("switch to anthropic", reader.ASK, None), ("switch to maya", reader.PASS, None), ("use a wide lens", reader.PASS, None)])
def test_a_model_is_picked_only_from_the_list(line, route, model):
    got = reader.read(line, World(models=MODELS))
    assert (got.route, got.values.get("model")) == (route, model)


def test_setups_that_are_switched_off_go_to_the_model():
    assert reader.read("add a 35mm camera", World()).action == "camera"
    assert reader.read("add a 35mm camera", World(recipes=False)).route == reader.PASS


# -- saved networks ---------------------------------------------------------------------

from synapse.prompts import conversation as _conv, reader as _reader  # noqa: E402
from synapse.prompts.world import World as _World  # noqa: E402

KEPT = _World(selection=("/stage/key", "/stage/fill"), saved={"Hero Lights": ("a" * 32, 2), "Hero Rim": ("b" * 32, 1), "camera": ("c" * 32, 1)})


@pytest.mark.parametrize("line, action, values, asks", [
    ("save the selection as Hero Lights", "network_save", {"name": "Hero Lights"}, None),
    ("save the selected nodes as \"Soft Key\" tagged studio, warm", "network_save", {"name": "Soft Key", "tags": ("studio", "warm")}, None),
    ("can you save this network as soft_key please", "network_save", {"name": "soft_key"}, None),
    ("save the selection", "network_save", {}, "name"),
    ("save a new version of hero lights", "network_save", {"name": "Hero Lights"}, None),
    ("insert hero lights", "network_insert", {"saved": "Hero Lights"}, None),
    ("bring in my saved network hero lights", "network_insert", {"saved": "Hero Lights"}, None),
    ("insert my saved network hero", "network_insert", {}, "saved"),
    ("use the saved camera setup", "network_insert", {"saved": "camera"}, None),
    ("find my saved networks with rim", "network_find", {"words": "rim"}, None),
])
def test_saved_network_requests(line, action, values, asks):
    got = _reader.read(line, KEPT)
    assert (got.action, got.asks) == (action, asks)
    assert {k: v for k, v in got.values.items() if k != "nodes"} == values
    assert got.route == ("act" if action == "network_find" else "ask")
    assert _reader.might(line)


@pytest.mark.parametrize("line", [
    "save the scene as shot_010", "save this as /tmp/test.hip", "save the network as test.hip", "save my scene", "save",
    "insert a light", "add a camera", "load the camera path", "insert a file cache node", "how do I save a network?",
    "did you save the selection as hero lights", "don't save the selection", "I saved the network as hero lights",
    "insert hero lights later", "add hero lights", "save time on this network", "place the chair on the table",
])
def test_lines_that_are_not_about_the_library(line):
    assert not (_reader.read(line, KEPT).action or "").startswith("network")


def test_a_network_is_saved_only_after_a_name_and_a_yes():
    talk = _conv.Conversation()
    assert talk.take("save the selection", KEPT).question.asks == "name"
    step = talk.take("soft light rig", KEPT)
    assert step.kind == "show" and step.question.values["name"] == "soft light rig" and step.question.asks is None
    done = talk.take("yes", KEPT)
    assert (done.kind, done.action, done.values["nodes"]) == ("run", "network_save", KEPT.selection)


def test_picking_a_saved_network_still_needs_a_yes():
    talk = _conv.Conversation()
    assert talk.take("insert my saved network hero", KEPT).question.options == ("Hero Lights", "Hero Rim")
    step = talk.take("2", KEPT)
    assert step.kind == "show" and step.question.values == {"saved": "Hero Rim"}
    assert talk.take("yes", KEPT).action == "network_insert"


@pytest.mark.parametrize("name, wanted", (("fresh_a.jsonl", 114), ("fresh_b.jsonl", 90)))
def test_wordings_from_other_writers_are_read_by_what_they_name(name, wanted):
    rows = [json.loads(line) for line in (DATA / name).read_text(encoding="utf-8").splitlines()]
    scenes = SCENES.get("scenes", SCENES)
    got = Counter((row["kind"], run.judge(row, scenes)[0]) for row in rows)
    assert got["request", "right"] + got["request", "right, asks first"] >= wanted
    assert not got["trap", "unasked"] and got["trap", "asked"] <= 3


def test_what_a_line_names_is_only_ever_asked_about():
    world = World((Known("/world/crate", "Mesh", "prim"), Known("/world/ground", "Mesh", "prim")))
    got = reader.read("That ground can't stay empty. I'm picturing 90 crates across it, all pointing straight up.", world)
    assert got.route == reader.ASK
    assert dict(got.values) == {"object": "/world/crate", "surface": "/world/ground", "count": 90, "upright": True}


@pytest.mark.parametrize("line", ("no camera yet please", "no lights for now", "not a camera yet"))
def test_nothing_yet_means_nothing(line):
    assert reader.read(line, World((Known("/world/crate", "Mesh", "prim"),))).route == reader.PASS


def test_lines_that_only_mention_a_job_are_left_alone():
    """A question about a cache, a privacy setting or an HDA is unwelcome too when nobody asked for one."""
    got = Counter(run.judge(row, SCENES.get("scenes", SCENES))[0] for row in run.rows(DATA / "fresh_traps.jsonl"))
    assert not got["unasked"] and got["asked"] <= 2


_YARD = World((Known("/world/table", "Mesh", "prim"), Known("/world/chair", "Mesh", "prim"), Known("/world/crate", "Mesh", "prim"),
               Known("/world/hero", "Mesh", "prim"), Known("/world/ground", "Mesh", "prim"), Known("/obj/geo1", "geo", "node"),
               Known("/obj/geo2", "geo", "node"), Known("/obj/shelf/filecache1", "filecache", "node")),
              caches=("/obj/shelf/filecache1",))


@pytest.mark.parametrize("verb", ("stop", "kill", "cancel", "abort", "pause", "hold", "freeze"))
@pytest.mark.parametrize("what", ("the cache", "filecache1", "the smoke cache"))
def test_stopping_a_cache_never_offers_to_write_one(verb, what):
    """With nothing writing, a quick yes to the wrong question would write over a finished simulation."""
    assert reader.read("%s %s" % (verb, what), _YARD).action not in ("cache_start", "cache_mode")


def test_around_a_table_is_not_on_it():
    got = reader.read("scatter 10 chairs around the table", _YARD)
    assert (got.route, got.asks, got.values.get("surface")) == (reader.ASK, "surface", None)
    assert reader.read("scatter 10 chairs on the table", _YARD).values["surface"] == "/world/table"
    assert reader.read("scatter 10 chairs around the ground", _YARD).route == reader.ACT


@pytest.mark.parametrize("line", (
    "new material on the crate color 255 0 0", "new material on the crate roughness 2",
    "import /obj/geo1 over /world/hero", "import /obj/geo1 and /obj/geo2 to the stage", "scatter a few hundred crates on the ground"))
def test_a_value_no_setup_takes_as_typed_is_asked_about(line):
    assert reader.read(line, _YARD).route != reader.ACT


def test_percent_and_dozens_are_worked_out():
    assert reader.read("new material on the crate roughness 20%", _YARD).values["roughness"] == 0.2
    assert reader.read("scatter 2 dozen crates on the ground", _YARD).values["count"] == 24
    assert "count" not in reader.read("scatter a few hundred crates on the ground", _YARD).values
    assert "source" not in reader.read("import /obj/geo1 and /obj/geo2 to the stage", _YARD).values


_CONSENT_QUESTIONS = (("local_only", {"on": False}), ("cache_start", {"node": "/obj/sim/filecache1"}),
                      ("render_start", {"request_id": "r", "digest": "d"}), ("held_edit", {"tool": "houdini_delete_node"}))
_NOT_A_YES = """I'm good|im good|we're good|we good|all good|good for now|fine for now|go away|run away|cool it|it is fine as is|
    it's fine as it is|it's good as is|is that right|is it ok|is this fine|yeah right|don't worry|stop asking|great, that's all|good one|
    I am fine|I'm fine thanks|cool thanks|right now|ok so|ok wait|ok no|yeah nah|maybe|ok later|fine, forget it|go ahead and cancel|yes stop|
    ok?|thanks|nice|I\u2019m good|ok I'm good|ok is that right|will it overwrite|does that send my scene|do we have to|ok leave it off|
    yes keep it off|good|fine|cool|right|great|perfect|why not|not bad|no problem|do it later|do it yourself|yes and no|yes and|ok and then|yes and then|go ahead and then|sure, and then...|ok but|yes so|yes, then and|
    ok, oh well|sure it is|start over|ok all good|yes i'm good"""
_A_YES = """yes|ok|go ahead|do it|sure|yep|yes please|ok do it|go for it|sure thing|yes, go ahead|confirm|great, do it|sounds good|start it|
    yes, start it|Yes. I'm sure.|YES!|do it right now|yes thanks|ok then"""


@pytest.mark.parametrize("action, values", _CONSENT_QUESTIONS, ids=[a for a, _ in _CONSENT_QUESTIONS])
def test_only_a_plain_yes_answers_a_consent_question(action, values):
    question = Question(action, values)
    assert question.consent
    empty = World((), "/stage")

    def confirmed(lines):
        return [line for line in map(str.strip, lines.split("|")) if reply.read(line, question, empty).kind == reply.CONFIRM]
    assert confirmed(_NOT_A_YES) == []
    assert confirmed(_A_YES) == [line.strip() for line in _A_YES.split("|")]


def test_an_answer_that_is_not_a_plain_yes_drops_the_question_and_says_so():
    talk = Conversation()
    talk.ask(Question("local_only", {"on": False}))
    step = talk.take("perfect", World((), "/stage"))
    assert step.kind == SAY and "nothing was changed" in step.text
    assert talk.waiting is None and talk.take("yes", World((), "/stage")).text == NOTHING_WAITS


@pytest.mark.parametrize("line", ["I'm good", "we're good", "it's fine as it is", "is that right", "is this fine"])
def test_a_decline_or_a_question_starts_no_build_either(line):
    assert reply.read(line, Question("light_rig", {}), World((), "/stage")).kind != reply.CONFIRM


@pytest.mark.parametrize("line, action", [("a 50mm camera", "camera"), ("the chair needs a material", "material"),
                                          ("there's no camera yet. set me one up", "camera")])
def test_a_short_line_that_says_what_to_make_builds_on_purpose(line, action):
    chair = Known("/world/chair", "Mesh", "prim")
    got = reader.read(line, World((chair,), "/stage"))
    assert (got.route, got.action) == (reader.ACT, action)


@pytest.mark.parametrize("line, action", [
    ("camera", "camera"), ("lights", "light_rig"), ("karma", "karma_settings"), ("there's no camera", "camera"),
    ("looks like it needs a light rig", "light_rig"), ("we have no lights", "light_rig")])
def test_a_remark_or_a_bare_name_builds_nothing_unasked(line, action):
    got = reader.read(line, World((), "/stage"))
    assert (got.route, got.action, got.asks) == (reader.ASK, action, None)


@pytest.mark.parametrize("line", [
    "Set the f parameter of /obj/sand_pile/sand_pile_cache to 1 72 1",
    "On /obj/geo1/xform1 set t to 0 2 0 and r to 0 90 0, and set timescale on /obj/geo1/mpmsolver1 to 0.5",
    "Set the Timescale of /obj/sand_pile/sand_pile_solver to 0.5", "make /obj/prop/box1 sizex 3",
    "set /stage/karma/cam focalLength to 35 for a tighter shot", "on /stage/karma/cam set focalLength to 35 and get me a render",
    "/obj/sand_pile/sand_pile_cache f 1 72 1", "set tx on /obj/karma/camera to 4",
    "set the camera's focal length on /stage/karma/cam to 35", "set scatter count on /obj/geo1/scatter1 to 500",
    "Set the roughness parameter of /stage/materiallibrary1/chrome to 0.2"])
def test_a_parameter_edit_on_a_named_node_starts_no_setup(line):
    assert reader.read(line, World((), "/stage")).route == reader.PASS


@pytest.mark.parametrize("line, action", [
    ("put /obj/geo1/OUT into solaris", "sop_import"), ("put /obj/geo1 on the stage", "sop_import"),
    ("set up /obj/geo1 in solaris", "sop_import"), ("turn /obj/geo1 into a usd import", "sop_import"),
    ("add a light rig, it looks like the scene is flat", "light_rig"),
    ("assign a red material to /stage/chair", "material"), ("add a camera looking at /obj/geo1", "camera")])
def test_a_setup_that_names_a_node_still_starts(line, action):
    assert reader.read(line, World((), "/stage")).action == action


# -- a question that a label or a page does not answer ----------------------------------

@pytest.mark.parametrize("line", [
    "is the cusp angle on my selected node too low for a smooth look?",
    "what's wrong with the selected node?",
    "does the selected node have an error?",
    "what is the cusp angle on the selected node?",
    "which file does my selected node read?",
    "what does the selected node do, and what feeds it?",
    "is my selected node bypassed?",
    "identify the noisy light",
    "what's new in houdini 22",
    "any updates to this node?",
    "what is in this scene that could cause fireflies?",
    "what lens does the camera path use?",
])
def test_a_question_a_label_does_not_answer_goes_to_the_model(line):
    assert reader.read(line, World((), selection=("/obj/props/normal1",))).route == reader.PASS


@pytest.mark.parametrize("line, action", [
    ("what does the selected node do?", "identify_selected"),
    ("explain the selected node", "identify_selected"),
    ("wats this node", "identify_selected"),
    ("no idea what i just clicked, remind me", "identify_selected"),
    ("what's this node's name", "identify_selected"),
    ("anything new? open updates", "open_updates"),
    ("what's wrong with this scene?", "scene_report"),
    ("give me a report of everything that's in the scene", "scene_report"),
    ("how close is the camera to the chair?", "spatial_read"),
])
def test_a_question_it_does_answer_still_opens_it(line, action):
    got = reader.read(line, World((), selection=("/obj/props/normal1",)))
    assert (got.route, got.action) == (reader.ACT, action)


# -- nodes into a subnet, and "how is it going" -------------------------------------------

PROPS = World((*(Known("/obj/props/" + n, "x", "node") for n in ("box1", "Normal1", "copy1")),
               Known("/obj/other/box1", "x", "node")),
              "/obj/props", selection=("/obj/props/box1", "/obj/props/Normal1"))


@pytest.mark.parametrize("line, name", [
    ("put these in a subnet", None),
    ("Put these nodes into a subnet called LegRig please", "LegRig"),
    ("can you collapse the selected nodes to a subnetwork?", None),
    ("group these three nodes in a new subnet named legs", "legs"),
    ("make a subnet from the selection", None),
    ("make these a subnet", None),
    ("wrap this in a subnet and call it wheel", "wheel"),
    ("put box1 and normal1 in a subnet", None),
])
def test_putting_nodes_in_a_subnet_needs_no_model(line, name):
    got = reader.read(line, PROPS)
    assert reader.might(line) and (got.route, got.action) == (reader.ACT, "subnet")
    assert got.values["nodes"] == PROPS.selection and got.values.get("name") == name


@pytest.mark.parametrize("line", [
    "put box1 and chair9 in a subnet", "create a subnet", "don't put these in a subnet",
    "how do i put these in a subnet?", "why are these in a subnet?", "put these in a subnet and lay it out",
    "put these in subnet1", "put a box and a sphere in a subnet", "add a sphere to the subnet",
    "what's in this subnet?", "move these out of the subnet", "make a subnet for the lights",
])
def test_other_lines_about_a_subnet_go_to_the_model(line):
    assert reader.read(line, PROPS).route == reader.PASS


@pytest.mark.parametrize("line", ["how's it going?", "how is it going", "is it done yet?", "how far along is it?", "progress?"])
def test_how_it_is_going_is_the_cache_only_while_there_is_news(line):
    writing = replace(PROPS, caches=("/obj/props/copy1",), running=("/obj/props/copy1",), cache_news=True)
    ended = replace(writing, running=())
    for world in (writing, ended):
        got = reader.read(line, world)
        assert reader.might(line) and (got.route, got.action) == (reader.ACT, "cache_status")
    assert reader.read(line, replace(ended, cache_news=False)).route == reader.PASS
    assert reader.read("how's it going with the lighting?", writing).route == reader.PASS
