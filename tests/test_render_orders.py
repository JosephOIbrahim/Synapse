"""A typed render order is heard as one, with its own limits, and nothing else is.

The lines in fixtures/render_order_lines.json were written by a helper that had seen neither the word rules nor
this test: 90 orders and 60 lines that only mention a render.
"""
import json
from pathlib import Path

import pytest

from synapse.prompts import reader
from synapse.prompts.world import World

LINES = json.loads((Path(__file__).parent / "fixtures" / "render_order_lines.json").read_text(encoding="utf-8"))
LONG = "render frames 1-20 at 1280x720, 64 samples, stop after 1 hour, at most 5 gb"


def values(line):
    order = reader.orders_a_render(line)
    return order.values if order else None


def test_the_line_from_the_window_check_is_read_whole():
    whole = {"frames": "1-20", "resolution": (1280, 720), "samples": 64, "time_limit_minutes": 60, "disk_limit_gb": 5}
    assert values(LONG) == whole
    got = reader.read(LONG, World())
    assert (got.route, got.action, got.values) == (reader.ASK, "render", whole)


def test_most_orders_from_a_stranger_are_heard():
    missed = [line for line in LINES["order"] if reader.read(line, World()).action != "render"]
    assert len(missed) <= 7, missed


def test_no_other_line_is_taken_for_an_order():
    taken = [row["line"] for row in LINES["other"] if reader.orders_a_render(row["line"]) or
             reader.read(row["line"], World()).action == "render"]
    assert taken == []


@pytest.mark.parametrize("line, part", [
    ("render 1001 to 1024 at half res", {"frames": "1001-1024", "resolution": ("times", 0.5)}),
    ("render frames 1-100x5 at 2k", {"frames": "1-100x5", "resolution": ("wide", 2048)}),
    ("render the current frame", {"frames": "current"}),
    ("can you render the last frame at 1k square please", {"frames": "last", "resolution": (1024, 1024)}),
    ("render it, don't let it run more than an hour and a half", {"time_limit_minutes": 90}),
    ("render the shot tonight, max 90 min", {"time_limit_minutes": 90}),
    ("test render of frame 12, 16spp", {"purpose": "preview", "frames": "12", "samples": 16}),
    ("render frames 1-5, under 200 mb", {"frames": "1-5", "unused": ("200 mb",)}),      # whole gigabytes only, so it is told
    ("render frames 1-5 through the closeup cam", {"frames": "1-5", "unused": ("closeup cam",)}),
])
def test_what_an_order_says(line, part):
    assert values(line) == part


@pytest.mark.parametrize("line", [
    "final renders use at most 128 samples", "render frames 1-5, at most 20 gb, and keep it that way",
    "from now on render at 1280x720 with 64 samples", "render every shot at 1080p, 128 samples", "always render frames 1-20",
    "don't render frames 1-20", "render frames 1-20 tomorrow", "how long would frames 1-20 at 1080p take to render?",
    "make the key brighter and render frames 1-5", "render the crowd as its own pass", "the render finally came through",
    "cache frames 1-20, at most 5 gb", "render frames 1-20 in redshift", "render times are killing me",
    "render settings at 1280x720, 64 samples", "stop the render after 1 hour"])
def test_what_is_no_order(line):
    assert values(line) is None


@pytest.mark.parametrize("line", ["make a fire and render it", "make a fire test, then render it", "do the fire and render",
                                  "make a small fire, render frames 1-20", "make a smoke and render it"])
def test_a_setup_before_the_render_is_not_dropped(line):
    assert reader.read(line, World()).action != "render"


@pytest.mark.parametrize("line", ["fire off a render", "fire off a test render of frames 1-5", "render the fire", "ok fire the render",
                                  "final render of the fire, at most 50 gb"])
def test_fire_as_a_verb_or_after_the_render_is_an_order(line):
    assert reader.read(line, World()).action == "render"
