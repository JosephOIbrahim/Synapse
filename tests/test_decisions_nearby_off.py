"""What SYNAPSE does by default: no saved decision goes along with an order, and every line that 5.115.0 saved is saved.

``decided_lines/saved_in_5.115.0.json``: lines written to be decisions, by what the published 5.115.0 did with them. Many end
by pointing back ("lens locked as approved"), and a check for orders had swallowed those.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
from synapse.panel import decision_action, prompt_drive                                     # noqa: E402
from synapse.prompts import decision_uses as U                                              # noqa: E402
from test_decisions_said import standing, studio                                            # noqa: E402,F401
from test_prompt_panel import panel                                                         # noqa: E402,F401

PUBLISHED = json.loads((Path(__file__).parent / "decided_lines" / "saved_in_5.115.0.json").read_text(encoding="utf-8"))
POINTS_BACK = ("approved", "agreed", "signed off", "usual", "discussed", "decided", "standard", "show look", "approved it")


def test_it_is_off_unless_somebody_switches_it_on():
    env = {k: v for k, v in os.environ.items() if k != "SYNAPSE_DECISIONS_NEARBY"}
    env["PYTHONPATH"] = str(Path(__file__).parents[1] / "python")
    got = subprocess.run([sys.executable, "-c", "from synapse.panel import decision_action as d; print(d.NEARBY)"],
                         env=env, capture_output=True, text=True, timeout=120)
    assert got.stdout.split()[-1:] == ["0"], got.stderr


@pytest.mark.parametrize("line", [
    "put the approved level back on the key", "set the key back to the approved level", "set the key to what we agreed",
    "make the key what the client approved", "the client approved it, set the key back to that level",
    "can you put the approved level back on the key?", "key back to the signed-off level, please", "set the key to whatever we decided",
    "make the key feel like late afternoon", "add a rim light", "the key isn't at the approved level, fix it",
    "is the key at the approved level? if not, set it"])
def test_an_order_gets_no_decision_and_no_question_after_it(studio, line):      # noqa: F811
    studio._send("the key stays at exposure 5.5")
    prompt_drive.start_over(studio)
    studio._send(line)
    assert decision_action.context(studio) == [] and getattr(studio, "_order_used", None) is None
    assert len(standing(studio)) == 1


def test_a_question_still_gets_its_answer(studio):      # noqa: F811
    studio._send("the key stays at exposure 5.5")
    prompt_drive.start_over(studio)
    studio._send("what did we decide about the key?")
    assert "exposure 5.5" in studio.said[-1]
    studio._send("how hot is the key?")
    assert "exposure 5.5" in decision_action.context(studio)[0]


@pytest.mark.parametrize("line", [w for w in PUBLISHED["saved"] if w.rstrip(".,").endswith(POINTS_BACK) or "locked" in w])
def test_what_the_last_version_saved_is_saved(studio, line):    # noqa: F811
    studio._send(line)
    assert len(standing(studio)) == 1


def test_no_decided_line_is_taken_for_an_order():
    assert [w for w in PUBLISHED["saved"] + PUBLISHED["asked"] if U.orders_back(w)] == []


@pytest.mark.parametrize("line", ["freeze the look as signed off", "naming convention as discussed"])
def test_what_it_asked_about_is_asked(studio, line):    # noqa: F811
    assert line in PUBLISHED["asked"]
    studio._send(line)
    assert prompt_drive.talk(studio).waiting.action == "decision_save"
