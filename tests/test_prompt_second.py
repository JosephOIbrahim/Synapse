"""The local model's reading of a line is checked by code, and always asks. No model here."""
import pytest

from synapse.prompts import reader, second
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, PRIM, Known

WORLD = World(things=(Known("/world/chair", "Mesh", PRIM), Known("/world/floor", "Mesh", PRIM),
                      Known("/world/pebble", "Mesh", PRIM), Known("/obj/bowl_geo", "geo", NODE)))


def test_a_setup_becomes_a_question_with_values_from_the_line():
    line = "honestly the chair deserves a proper look through a 50mm"
    got = second.reading({"job": "camera", "thing": "the chair", "place": None}, line, WORLD)
    assert (got.route, got.action) == (reader.ASK, "camera")
    assert got.values["look_at"] == "/world/chair" and got.values["focal_length"] == 50.0


@pytest.mark.parametrize("answer", [
    None, [], "camera", {}, {"job": "none"}, {"job": "delete_all"}, {"job": "local_only", "thing": None, "place": None}])
def test_anything_else_is_no_reading(answer):
    assert second.reading(answer, "do something with the chair", WORLD) is None


def test_words_that_are_not_in_the_line_name_nothing():
    got = second.reading({"job": "material", "thing": "the floor", "place": None}, "something green would suit it", WORLD)
    assert "target" not in got.values and got.route == reader.ASK


def test_every_setup_asks_even_with_nothing_named():
    faulty = World(things=WORLD.things, faults={"/obj/bowl_geo": "srgb"}, caches=("/obj/bowl_geo",))
    for job in second.SETUPS:
        assert second.reading({"job": job, "thing": None, "place": None}, "please", faulty).route == reader.ASK


def test_repair_needs_a_fault_and_setups_need_the_switch():
    say = {"thing": None, "place": None}
    assert second.reading({"job": "repair_shader", **say}, "fix it", WORLD) is None
    assert second.reading({"job": "camera", **say}, "a camera", World(recipes=False)) is None


def test_ordinary_chat_costs_no_call():
    for line in ("thanks, that looks good", "what time is it", "'add a camera' he said to me"):
        first = reader.read(line, WORLD)
        assert not second.worth(first, line)


def test_a_value_counts_only_when_the_line_states_it():
    given = {"focal_length": 85, "name": "cam_made_up", "count": 3}
    got = second.reading({"job": "camera", "thing": None, "place": None, "values": given}, "a portrait view, 85 or so", WORLD)
    assert got.values == {"focal_length": 85.0}
    got = second.reading({"job": "camera", "thing": None, "place": None, "values": {"focal_length": 35}}, "a 50mm camera", WORLD)
    assert got.values["focal_length"] == 50.0                # the code's own reading wins
    got = second.reading({"job": "light_rig", "thing": None, "place": None, "values": {"rim": False}}, "light it", WORLD)
    assert "rim" not in got.values


@pytest.mark.parametrize("line", ["make the key light warmer", "add a camera tomorrow", "don't scatter pebbles on the floor",
                                  "render the chair in arnold with a new camera"])
def test_a_line_the_rules_refused_on_purpose_is_never_reopened(line):
    assert not second.worth(reader.read(line, WORLD), line)


def test_the_model_can_not_replace_the_job_the_rules_found():
    first = reader.Reading(reader.ASK, "camera", {}, "look_at")
    assert second.reading({"job": "material", "thing": "the chair"}, "the chair please", WORLD, first) is None
