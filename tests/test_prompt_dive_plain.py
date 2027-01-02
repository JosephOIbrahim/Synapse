"""The dive's questions in artists' own words. The two lists were written by helpers who had seen no code; both were
used while the reader was tuned, so they guard it and say nothing about words nobody has tried yet."""
import json
import random
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tests")]
from synapse.prompts import dive, dive_plain, reader, second  # noqa: E402
from synapse.prompts.world import World  # noqa: E402
from synapse.scene_recipes.names import NODE, Known  # noqa: E402

LISTS = {name: [json.loads(line) for line in (ROOT / "tests/data/prompts" / name).read_text(encoding="utf-8").splitlines()]
         for name in ("dive_plain_a.jsonl", "dive_plain_b.jsonl")}
ACTION = {"trace": dive.TRACE, "why": dive.WHY, "reach": dive.REACH}
CARRIED = ("heat", "piece", "height", "name", "orient", "age", "ids", "top_faces", "velocity", "density", "temperature")
PICKED = "/obj/geo1/picked"


def path_of(said):
    name = re.sub(r"^(?:the|my|this|our) | node$", "", said)
    return "" if not name or name == "wrangle" else name if name.startswith("/") else "/obj/geo1/" + name.replace(" ", "_")


def scene(rows, **more):
    """A scene that holds every node and every setting the lines name."""
    paths = {path_of(row["node"]) for row in rows} - {""} | {PICKED, "/obj/geo1/null1"}
    keys = frozenset(dive_plain.spelled(row["thing"]) for row in rows if row["thing"] and row["thing"] not in CARRIED)
    given = dict(things=tuple(Known(p, "x", NODE) for p in sorted(paths)), selection=(PICKED,), network="/obj/geo1",
                 panes=dict.fromkeys(paths, keys), carries=dict.fromkeys(paths, CARRIED))
    return World(**{**given, **more})


@pytest.mark.parametrize("name, floor", [("dive_plain_a.jsonl", 135), ("dive_plain_b.jsonl", 94)])
def test_most_are_read_and_name_the_right_node_and_value(name, floor):
    rows = [row for row in LISTS[name] if row["kind"] != "other"]
    world, right, wrong = scene(LISTS[name]), 0, []
    for row in rows:
        got = dive.read(row["line"], world)
        if not got:
            continue
        said = dive_plain.spelled(row["thing"]), dive._value(row["thing"]) if row["thing"] else ""
        what = got.values.get("what", "")
        fits = got.action == ACTION[row["kind"]]
        if not fits:
            wrong.append((row["line"], got.action))
        right += fits and got.values.get("node") == (path_of(row["node"]) or PICKED) and (
            not row["thing"] or what == said[1] or dive_plain.spelled(what) == said[0])
    assert wrong == []
    assert right >= floor, right


@pytest.mark.parametrize("name", LISTS)
@pytest.mark.parametrize("more", [{}, {"selection": ()}, {"things": (), "panes": {}, "carries": {}}, {"read": False}])
def test_nothing_else_is_taken(name, more):
    others = [row["line"] for row in LISTS[name] if row["kind"] == "other"]
    assert len(others) >= 60
    world = scene(LISTS[name], **more)
    assert [line for line in others if dive.read(line, world)] == []


def test_every_line_read_makes_the_panel_look_first():
    for rows in LISTS.values():
        world = scene(rows)
        assert [row["line"] for row in rows if dive.read(row["line"], world) and not reader.might(row["line"])] == []


def test_a_question_in_plain_words_costs_no_second_model_call():
    world = World()
    for line in ("what time is it", "why is my coffee cold", "who wrote this shader", "where is the office"):
        assert not second.worth(reader.read(line, world), line)


@pytest.mark.parametrize("line", [
    "where does Cd come from and make it red", "noise1 does nothing so bypass it", "what drives sizex, can you halve it",
    "she said \"where does Cd come from on OUT\"", "don't change anything on noise1", "why does ctrl z do nothing",
    "what uses noise1 and why is it slow"])
def test_an_order_or_a_second_question_is_the_models(line):
    paths = "/obj/geo1/noise1", "/obj/geo1/OUT", "/obj/geo1/ctrl"
    world = World(things=tuple(Known(p, "x", NODE) for p in paths), selection=(paths[0],), network="/obj/geo1",
                  panes={paths[0]: frozenset({"sizex"})}, carries=dict.fromkeys(paths, ("Cd",)))
    assert dive.read(line, world) is None


def test_no_line_breaks_the_reader():
    pick = random.Random(5)
    words = sorted({word for rows in LISTS.values() for row in rows for word in row["line"].split()}) + ["/", "'", "?", ".", "@", "//", "\u2460", "/a/b"]
    world = scene([row for rows in LISTS.values() for row in rows])
    for _ in range(1500):
        dive.read(" ".join(pick.choices(words, k=pick.randint(1, 12))), world)


ML = World(things=(Known("/obj/ml/wilt_score", "onnx", NODE), Known("/obj/ml/predict_lean", "ml_regressioninference", NODE),
                   Known("/obj/ml/table", "box", NODE)), selection=("/obj/ml/wilt_score",), network="/obj/ml")


@pytest.mark.parametrize("line, node, what", [
    ("does this onnx take what im feeding it", "/obj/ml/wilt_score", ""),
    ("predict_lean - is the model ok with the data coming in", "/obj/ml/predict_lean", ""),
    ("wilt_score model - shapes good", "/obj/ml/wilt_score", ""),
    ("which inputs does this model need", "/obj/ml/wilt_score", "expects"),
    ("check every onnx in here", "/", "scene"),
])
def test_a_model_file_in_plain_words(line, node, what):
    got = dive.read(line, ML)
    assert got and got.action == dive.MODEL and got.values["node"] == node and got.values.get("what", "") == what, got


@pytest.mark.parametrize("line", ["is the model on the table right", "which model are you", "is the local model running ok", "train a new model",
                                  "convert this model to onnx", "is this character model right", "switch the model", "make the model fit the node",
                                  "what's a good input shape for an onnx in general"])
def test_other_models_are_not_model_files(line):
    got = dive.read(line, ML)
    assert got is None or got.action != dive.MODEL, got


@pytest.mark.parametrize("line", [
    "The model in the node wilt_score gives two answers for each point position. I need the second one as a point attribute called risk.",
    "the model in wilt_score takes positions and gives two numbers. i want the first on the points as an attribute named heat",
    "predict_lean needs P as its input, and i'd like its output as an attribute called lean",
    "wilt_score takes P. put the second output in a point attribute called risk",
])
def test_what_the_artist_wants_of_a_model_is_no_question_about_it(line):
    assert dive.read(line, ML) is None


@pytest.mark.parametrize("line", ["what attribute do i need to feed the model in wilt_score", "i want to know which inputs the model in wilt_score takes",
                                  "what inputs does the onnx model in wilt_score need, i want to feed it the P attribute on every point"])
def test_a_question_with_a_want_in_it_is_still_one(line):
    assert dive.read(line, ML).action == dive.MODEL


def test_without_a_node_that_reads_one_a_model_is_a_character():
    assert dive.read("is the model ok", World(things=(Known("/obj/geo1/box1", "box", NODE),), selection=("/obj/geo1/box1",))) is None


@pytest.mark.parametrize("line, action", [
    ("if i change the Height slider what else moves dont want to break anything", dive.REACH),
    ("this Height is referenced from where", dive.REACH),
    ("if I change the Height nothing moves, why", dive.WHY),
])
def test_before_a_change_and_after_one(line, action):
    world = World(things=(Known("/obj/CTRL", "null", NODE),), selection=("/obj/CTRL",), network="/obj", panes={"/obj/CTRL": frozenset({"height"})})
    got = dive.read(line, world)
    assert got and got.action == action and got.values["node"] == "/obj/CTRL"


def test_the_hero_material_is_the_prims_not_the_objects():
    from synapse.scene_recipes.names import PRIM
    things = (Known("/obj/hero", "geo", NODE), Known("/stage/OUT", "null", NODE), Known("/shot/hero", "Mesh", PRIM))
    got = dive.read("who assigns the hero material", World(things=things, selection=("/stage/OUT",), network="/stage"))
    assert got and got.values["node"] == "/shot/hero"
    unread = dive.read("who assigns the hero material", World(things=things[:2], selection=("/stage/OUT",), network="/stage"))
    assert unread and unread.asks == "node" and set(unread.options) == {"/stage/OUT", "/obj/hero"}


# -- where a sealed exam showed that the words don't tell which question is meant ------------------------------------

RIG = World(things=tuple(Known("/obj/g/" + n, t, NODE) for n, t in (("OUT", "null"), ("tint", "color"), ("plate", "box"), ("seeds", "scatter"), ("CTRL", "null"))),
            selection=("/obj/g/OUT",), network="/obj/g", network_known=True, carries={"/obj/g/OUT": ("Cd",)},
            panes={"/obj/g/OUT": frozenset(), "/obj/g/CTRL": frozenset({"height"}), "/obj/g/seeds": frozenset({"npts"}), "/obj/g/tint": frozenset({"colorr"})})


@pytest.mark.parametrize("line", [
    "the wall came in blue and I didn't change anything, who is doing the colour",     # nothing happened, or who made it
    "I thought it would be red but OUT is still blue, where is that blue from",
    "the height on CTRL, what is it hooked up to, the other one must not move",
    "show me what drives from height of CTRL",                                          # what it drives, or what drives it
    "about to make it taller, what else moves the height on CTRL when i touch it",
    "res change on seeds not doing anything",                                           # no setting of that name
    "I set the count on seeds to 50000 and it looks exactly the same",
])
def test_words_that_could_mean_two_questions_are_not_answered(line):
    assert dive.read(line, RIG) is None, dive.read(line, RIG)


def test_a_change_made_here_beside_another_name_is_asked_about():
    world = World(things=RIG.things, selection=("/obj/g/tint",), network="/obj/g", panes=RIG.panes)
    got = dive.read("I changed the plate colour here and it looks the same", world)
    assert got.asks == "node" and got.options == ("/obj/g/tint", "/obj/g/plate")


@pytest.mark.parametrize("line, action", [("I moved the height on CTRL and nothing changes", dive.WHY), ("nothing happens on seeds when I change npts", dive.WHY),
                                          ("what does the height on CTRL drive", dive.REACH)])
def test_plain_ones_beside_them_still_are(line, action):
    got = dive.read(line, RIG)
    assert got and got.action == action, got


@pytest.mark.parametrize("line", ["hook seeds up downstream", "select everything that follows CTRL", "drop a null after OUT downstream", "wire tint into OUT downstream"])
def test_a_job_with_a_wires_words_is_no_question(line):
    assert dive.read(line, RIG) is None


@pytest.mark.parametrize("line", ["my tweak on seeds did nothing", "the fix on seeds did nothing"])
def test_a_word_for_the_change_itself_is_no_setting(line):
    got = dive.read(line, RIG)
    assert got and got.action == dive.WHY, got


@pytest.mark.parametrize("line", ["i set npts on seeds but the count is off make it 2", "i changed npts on seeds but i want it higher not lower",
                                  "back up seeds before i change anything", "after i edit seeds can you still make it red"])
def test_a_line_that_asks_for_work_gets_no_card(line):
    assert dive.read(line, RIG) is None
