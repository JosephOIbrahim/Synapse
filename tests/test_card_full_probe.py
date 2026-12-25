"""The nearly-full-card check says FAILED when it should. Its card run needs an NVIDIA card."""
import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("numpy")
_SPEC = importlib.util.spec_from_file_location(
    "card_full_probe", Path(__file__).parents[1] / "harness" / "probes" / "card_full_probe.py")
probe = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(probe)

WHY = "the card has 1400 MB free; this needs 994 MB and leaves 1024 MB for other programs"
ROWS = [{"frame": 1, "status": "fireflies", "count": 4}, {"frame": 2, "status": "clean", "count": 0}]


def run(on, why="", rows=ROWS):
    return {"frames": rows, "ran_on": on, "why_cpu": why}


def judged(card=run("gpu"), full=run("both", WHY), start=3000, least=(1900, 1100), cpu=run("cpu")):
    return " ".join(probe.judge(cpu, card, full, start, least))


def test_a_good_run_has_nothing_wrong():
    assert judged() == ""


@pytest.mark.parametrize("over, says", [
    ({"card": run("cpu", WHY)}, "there was room"),
    ({"full": run("gpu")}, "the frames ran on: gpu"),
    ({"full": run("both", "")}, "gives no reason"),
    ({"full": run("both", WHY, ROWS[:1])}, "answers are not the same"),
    ({"card": run("gpu", "", [dict(ROWS[0], count=5), ROWS[1]])}, "answers are not the same"),
    ({"least": (1900, 400)}, "only 400 MB"),
    ({"start": 1500, "full": run("cpu", WHY)}, "no room, and the card was used"),
    ({"cpu": run("cpu", "", [dict(ROWS[0], status="unread")])}, "could not read"),
])
def test_what_is_wrong_is_said(over, says):
    assert says in judged(**over)


def test_a_card_that_was_full_from_the_start_passes_on_the_processor():
    assert judged(card=run("cpu", WHY), full=run("cpu", WHY), start=1500) == ""


def test_the_room_a_4k_frame_needs():
    assert 1950 < probe.NEED < 2150 and probe.KEEP + probe.STEP < probe.NEED      # so filling up does move the work
