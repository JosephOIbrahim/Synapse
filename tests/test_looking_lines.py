"""A line that only looks is never met with an offer to build."""
import json
from pathlib import Path

import pytest

from synapse.prompts import reader
from synapse.prompts.actions import ACTIONS
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, PRIM, Known

DATA = Path(__file__).resolve().parent / "data/prompts/look_lines.jsonl"
LINES = [pytest.param(row["line"], row["want"], id=row["line"])
         for row in map(json.loads, DATA.read_text(encoding="utf-8").splitlines())]
STAGE = World(tuple(Known("/world/" + n, "Mesh", PRIM) for n in ("chair", "table", "ground", "rock"))
              + (Known("/obj/rock_geo", "geo", NODE),), "/stage")


def look_route(line):
    got = reader.read(line, STAGE)
    return "build" if got.action and ACTIONS[got.action].risk in ("change", "consent") else "not_build"


@pytest.mark.parametrize("line, want", LINES)
def test_a_line_that_only_looks_is_offered_no_build(line, want):
    assert look_route(line) == want


@pytest.mark.parametrize("line, want", [
    ("scrap the lights", "not_build"), ("can you ditch the three point rig", "not_build"), ("kill the camera", "not_build"),
    ("take out the scatter", "not_build"), ("drop the lights", "not_build"),
    ("drop a three point light rig on the chair", "build"), ("scrap the lights and set up a new three point rig on the chair", "build")])
def test_a_line_that_takes_something_away_is_offered_no_new_one(line, want):
    assert look_route(line) == want


from test_prompt_panel import NO_MODEL, panel  # noqa: E402,F401


def test_looking_for_lights_offers_no_lights(panel):
    assert panel._send("list all the lights") is False
    assert panel.said == [NO_MODEL] and not panel.built
