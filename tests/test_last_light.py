""""A bit less", right after a light was changed, and what an answer to a question of SYNAPSE's does.

The lines in data/prompts/last_light_lines.jsonl are by two writers who hadn't seen the code. The first
set was used for repairs after its one score, the second was scored once: see COUNTS.
"""
import json
from pathlib import Path
from types import SimpleNamespace as N

import pytest

from synapse.panel import exposure_offer as offer
from synapse.panel import prompt_drive, worked_on
from synapse.panel.exposure_now import Light
from synapse.prompts import place
from synapse.prompts import reply as R

from test_exposure_offer import PARM, lit  # noqa: F401 -- fixture
from test_prompt_panel import NO_MODEL, panel  # noqa: F401 -- fixture

LINES = [json.loads(line) for line in (Path(__file__).resolve().parent / "data/prompts/last_light_lines.jsonl").read_text(encoding="utf-8").splitlines()]
NAMES = ("key_light", "fill_left", "rim_01", "dome")
RIG = [Light(name, "/stage/" + name, value, parm=PARM) for name, value in zip(NAMES, (4.0, 1.5, 4.2, 0.0))]
LAST = ("/stage/key_light",)


def after_a_light(line, moved=1.0, lights=RIG, last=LAST):
    asked = offer.first(line, lights, last) if offer.of_a_level(line) else None
    return asked or offer.nameless(line, lights, last, moved)


def which(line):
    asked = offer._question([Light(l.name, l.path, 3.0 if l.name == "key_light" else l.value, parm=PARM) for l in RIG], (), -1.0, "make it dimmer")
    said = offer.read(line, asked)
    about = said.values.get("about") or () if said.kind == R.ANSWER else ()
    return about[0] if len(about) == 1 else None


def test_the_outside_lines_read_as_when_they_were_scored():
    """Offers and picks among 60 lines each. No line gets the wrong way, the wrong light or a wrong place."""
    for writer, right, picked in (("fresh", 57, 44), ("fresh2", 49, 44)):
        mine = [row for row in LINES if row["writer"] == writer]
        offers = [(row, after_a_light(row["line"])) for row in mine if row["set"] == "A"]
        made = [(row, asked) for row, asked in offers if asked is not None]
        assert not [row["line"] for row, asked in made if asked.values["about"] != ("key_light",) or (asked.values["by"] > 0) != (row["way"] == "up")]
        assert len(made) >= right, sorted(row["line"] for row, asked in offers if asked is None)
        assert [row["line"] for row in mine if row["set"] == "B" and after_a_light(row["line"])] == []
        picks = [(row, which(row["line"])) for row in mine if row["set"] == "C"]
        assert not [(row["line"], got) for row, got in picks if got and got != row["pick"]]
        assert sum(bool(got) for _row, got in picks) >= picked


@pytest.mark.parametrize("line, moved, by", [
    ("a bit less", 1.0, -.5), ("more", 1.0, 1.0), ("half a stop less", 1.0, -.5),
    ("too much", 1.0, -.5), ("too much", -1.0, .5), ("still too much", -1.0, -.5), ("not enough", -2.0, -1.0), ("same again", .75, .75),
    ("too much", 0.0, None), ("not enough", 0.0, None),            # nobody knows which way it went
    ("a bit warmer", 1.0, None), ("softer", 1.0, None), ("put it back", 1.0, None), ("no more", 1.0, None), ("less noise", 1.0, None),
    ("text is huge, dial it down", 1.0, None), ("add one more", 1.0, None), ("why is it so bright?", 1.0, None)])
def test_what_a_line_without_a_light_comes_to(line, moved, by):
    asked = after_a_light(line, moved)
    assert (asked and asked.values["by"]) == by


def test_where_two_lights_fit_it_asks_and_picks_none():
    both = after_a_light("a bit less", last=("/stage/key_light", "/stage/dome"))
    assert both.asks and both.options == ("key_light", "dome") and "fill_left" not in offer.question(both)
    chosen = [Light(l.name, l.path, l.value, l.name == "rim_01", PARM) for l in RIG]
    assert after_a_light("a bit less", lights=chosen).options == ("key_light", "rim_01")
    assert offer.read("the second one", both).values["about"] == ("dome",)
    assert offer.read("both", both).values["about"] == ("key_light", "dome")
    assert offer.read("the rim", both).values["about"] == ("rim_01",)          # one that wasn't listed can still be named


@pytest.mark.parametrize("line, want", [
    ("last but one", "c"), ("second from the top", "b"), ("bottom of the list", "d"), ("frist one", "a"), ("the one after b", "c"),
    ("the one before a", ""), ("the fifth", ""), ("the middle one", ""), ("the one behind her", ""), ("left", ""), ("the last one i made", ""), ("the first?", "")])
def test_a_place_on_the_list(line, want):
    assert place.pick(line, ("a", "b", "c", "d")) == want


def test_a_name_with_the_word_in_it_is_no_place():
    assert place.pick("the top one", ("table_leg", "table_top")) == ""


# -- in the panel ------------------------------------------------------------------------

def test_a_bit_less_after_a_light_offers_and_sets_on_yes(lit):  # noqa: F811
    lit._send("make the key dimmer")
    lit._send("yes")
    lit._send("a bit less")
    assert "key_light Exposure is 2 now. Half a stop down is 1.5." in lit.said[-1] and len(lit.calls) == 1
    lit._send("yes")
    assert lit.calls[-1] == ("key_light", 1.5)
    lit._send("too much")                          # it went half a stop down
    assert "A quarter stop up is 1.75" in lit.said[-1]


def test_the_model_changed_the_light(lit):  # noqa: F811
    lit._levels_before = {"/stage/key_light": 2.0}
    lit._last_edits = [{"op": "set_parm", "node": "/stage/key_light", "parm": "exposure", "value": 3}]
    lit._send("way too much")
    assert "key_light Exposure is 3 now. Half a stop down is 2.5." in lit.said[-1]


def test_a_remark_gets_its_answer_first_and_then_the_offer(lit):  # noqa: F811
    lit._levels_before = {"/stage/key_light": 2.0}
    lit._last_edits = [{"op": "set_parm", "node": "/stage/key_light", "parm": "exposure", "value": 3}]
    lit._send("whoa, too much")
    assert lit.said[-1] == NO_MODEL and offer.after_answer(lit)
    assert "key_light Exposure is 3 now. Half a stop down is 2.5." in lit.said[-1]


@pytest.mark.parametrize("edits", [
    [], [{"op": "set_parm", "node": "/stage/chair", "parm": "roughness", "value": 1}],
    [{"op": "set_parm", "node": "/stage/key_light", "parm": PARM, "value": 3}, {"op": "set_parm", "node": "/stage/key_light", "parm": "xn__inputscolor_r", "value": 1}]])
def test_after_other_work_the_line_is_the_models(lit, edits):  # noqa: F811
    lit._last_edits = edits
    lit._send("a bit less")
    assert lit.said[-1] == NO_MODEL


def test_a_line_that_is_not_read_goes_with_the_sums(lit):  # noqa: F811
    lit._messages = []
    lit._last_edits = [{"op": "set_parm", "node": "/stage/key_light", "parm": PARM, "value": 3}]
    worked_on.edited(lit)
    told = worked_on.context(lit, "rather more restrained")
    assert not told or "key_light Exposure is 3 now, half a stop less is 2.5" in told
    assert "half a stop less is 2.5" in offer.levels_for(lit) and "don't ask for a number" in offer.levels_for(lit)
    lit._last_edits = []
    assert offer.levels_for(lit) == ""


def test_the_question_goes_along_and_stands_again_under_the_answer(lit):  # noqa: F811
    lit._send("make the light dimmer")
    lit._send("the one behind her")
    assert lit.said[-1] == NO_MODEL and lit.calls == []
    left = prompt_drive.left_waiting(lit, "the one behind her")
    assert '"make the light dimmer"' in left and "Which light should go down?" in left and "Set nothing" in left
    assert offer.after_answer(lit) and lit.said[-1].startswith("Which light should go down?")
    lit._send("the last one")
    assert "rim_light" in lit.said[-1] and "Set it?" in lit.said[-1]


def test_an_answer_with_no_value_keeps_the_first_requests_limits(lit):  # noqa: F811
    lit._send("make the light dimmer")
    lit._send("hmm not sure really")
    assert prompt_drive.answered_request(lit, "hmm not sure really") == "make the light dimmer"
    assert prompt_drive.answered_request(lit, "set the fill exposure to 2 and rotate it") == ""
    assert "only to a value the artist gave" in prompt_drive.left_waiting(lit, "hmm not sure really")


def test_every_kind_of_dropped_question_is_passed_on(panel):  # noqa: F811
    from synapse.prompts.actions import ACTIONS
    from synapse.prompts.conversation import Question
    for action in ACTIONS:
        asked = Question(action, {}, "node", ("/obj/a", "/obj/b"), line="do the thing")
        panel._prompt_words = (asked.id, "Which one? [1]\n\n1. /obj/a\n2. /obj/b")
        panel._prompt_left = None
        prompt_drive._pass_on(panel, asked, "the big one")
        left = prompt_drive.left_waiting(panel, "the big one")
        if action == "local_only":
            assert left == ""
            continue
        assert '"do the thing"' in left and "Which one? (1) / 1. /obj/a / 2. /obj/b" in left, action
        assert "yes or no" not in left


def test_a_consent_without_a_yes_is_passed_on_as_not_agreed(panel):  # noqa: F811
    from synapse.prompts.conversation import Question
    asked = Question("render", {}, line="render the shot")
    assert asked.consent
    prompt_drive._pass_on(panel, asked, "how long does that take")
    assert "did not say yes" in prompt_drive.left_waiting(panel, "how long does that take")


def test_a_light_that_a_setup_made_is_the_one_changed_last(lit):  # noqa: F811
    lit._last_edits = [{"op": "set_parm", "node": "/stage/key_light", "parm": PARM, "value": 3}]
    lit._recipe_admission, lit._recipe_prompted = None, True
    lit._recipe_chat = (lit._conversation_path, lit._messages)
    receipt = {"outcome": "built", "made": ["/stage/rim_light"]}
    lit._recipe_done("one_light", {"role": "rim"}, "/stage", {"receipt": receipt, "receipt_text": "Built."}, None)
    lit._send("a bit less")
    assert "rim_light Exposure is " in lit.said[-1] and "key_light" not in lit.said[-1] and "Set it?" in lit.said[-1]
    lit._send("no")
    lit._recipe_chat = (lit._conversation_path, lit._messages)
    lit._recipe_done("material", {}, "/stage", {"receipt": {"outcome": "built", "made": ["/stage/gold"]}, "receipt_text": "Built."}, None)
    lit._send("a bit less")
    assert lit.said[-1] == NO_MODEL
