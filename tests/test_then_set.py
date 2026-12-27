""""Is the rim too dark? if so raise it to 7": the 7 is stated, so the model may set it, and only it.

In a real window the model sent 7 four times and was refused each time."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from synapse.panel import exposure_hold, read_first
from synapse.prompts import then_set

LINES = [json.loads(line) for line in (Path(__file__).parent / "data/prompts/then_set_lines.jsonl").read_text(encoding="utf-8").splitlines()]
PARM = "xn__inputsexposure_vya"


def lets(line, value):
    """Whether the model may write ``value`` on the light, as the panel and the worker decide it."""
    if exposure_hold.refuse_request(SimpleNamespace(), line) or read_first.only_asks(line):
        return False
    worker = SimpleNamespace()
    exposure_hold.bind(worker, line)
    return not exposure_hold.blocks(worker, "houdini_set_parm", {"node": "/stage/rim", "parm": PARM, "value": value})


@pytest.mark.parametrize("line, value", [
    ("is the rim too dark? if so raise it to 7", 7), ("Is the rim too dark? Raise it to 7.", 7), ("rim too dark? make it 7", 7),
    ("if the rim is too dark raise it to 7", 7), ("set the fill to 3 if it's too hot", 3), ("is the fill at 5? if not set it to 5", 5),
    ("check the rim, if it's under 6 set it to 7", 7), ("unless the key is already at 4, set it to 4.5", 4.5),
    ("is the dome too bright? if so take it down to -1", -1), ("could you check the key and if it\u2019s too hot bring it down to 3 please", 3)])
def test_the_number_that_was_ordered_may_be_set_and_no_other(line, value):
    assert lets(line, value) and not lets(line, value + 1)


def test_the_number_it_is_checked_against_is_not_the_one_to_set():
    line = "is the rim's exposure under 6? if so set it to 7"
    assert lets(line, 7) and not lets(line, 6)


@pytest.mark.parametrize("line", [
    "is the rim too dark? if so raise it by 2", "is the rim too dark? if so rotate it to 7", "is the rim too dark? if so raise its height to 7",
    "is the rim at 7 or 5?", "is the rim too dark? i set it to 7", "is the rim too dark? don't set it to 7", "is the rim too dark? did you set it to 7?",
    "should i raise the rim to 7 if it's too dark?", "is the chair too dark? if so set it to 7", "if the rim is too dark raise the intensity to 7",
    "if it looks dark, comp will push the key to 7", "leave the key alone even if it reads dark, comp will push it to 7", "if anyone asks, the key is exposure 7"])
def test_any_other_line_states_nothing_here(line):
    assert then_set.value(line) is None and not lets(line, 7)


def test_the_lines_of_two_writers_stay_read():
    """Used lines: the second set read 33 of 40 the one time it was new, 2 of 40 others wrongly."""
    for number, least in ((1, 36), (2, 33)):
        rows = [row for row in LINES if row["set"] == number]
        assert sum(lets(row["text"], row["value"]) for row in rows if row["kind"] == "yes") >= least
        assert [row["text"] for row in rows if row["kind"] == "no" and then_set.value(exposure_hold.plain_text(row["text"])) is not None] == []
