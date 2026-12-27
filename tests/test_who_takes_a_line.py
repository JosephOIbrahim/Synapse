"""Typed lines are read in a fixed order: decisions, undo orders, records, then the setups and the answers about the scene.
Each has patches of its own. Here one line goes the whole way through the panel, and only one of them may take it.

What none of them reads has to reach the model. A decision or a correction that the reader misses is no exception."""
import pytest

from test_decisions_said import standing, studio  # noqa: F401 -- fixture
from test_prompt_panel import NO_MODEL, panel  # noqa: F401 -- fixture
from test_undo_or_decision import both  # noqa: F401 -- fixture

MODEL, SAVED, UNDONE, PANEL = "the model", "a saved decision", "the undo order", "an answer or a setup of the panel's own"


def taker(both, line):  # noqa: F811
    """Who took the line, right after SYNAPSE made a box."""
    both.build()
    kept, said, built = len(standing(both)), len(both.said), len(both.built)
    both._send(line)
    took = [who for who, did in ((SAVED, len(standing(both)) > kept), (UNDONE, both.boxes == []),
                                 (MODEL, NO_MODEL in both.said[said:]), (PANEL, len(both.built) > built)) if did]
    return took or [PANEL]


@pytest.mark.parametrize("line", [
    "no, the rim, not the key", "no, I meant the fill light", "not that one, the other light", "that's the wrong light",
    "too much, halve it", "no, make it warmer instead"])
def test_a_correction_goes_to_the_model_and_asks_nothing(both, line):  # noqa: F811
    assert taker(both, line) == [MODEL], both.said[-1]


@pytest.mark.parametrize("line", ["the key stays at 5.5", "the fill is staying at 0.3", "from now on the key stays at 5.5"])
def test_a_plain_decision_is_saved(both, line):  # noqa: F811
    assert taker(both, line)[0] == SAVED, both.said[-1]


@pytest.mark.parametrize("line", [
    "the dome does nothing in this shot, leave it", "what feeds the rim and why is it so soft",
    "we like the grain the way it came out", "why did you do that", "the lens on this one reads a bit long to me",
    "the material on the chair is the one the client picked", "make the chair darker", "is it brighter than the plate",
    "how many points does the scatter make", "there is no box1, what is the mountain doing",
    "the cache is fine, leave it alone", "don't cache the sim yet"])
def test_what_nobody_reads_whole_goes_to_the_model(both, line):  # noqa: F811
    assert taker(both, line) == [MODEL], both.said[-1]


@pytest.mark.parametrize("line", ["undo that", "can you undo that?", "take that back"])
def test_undo_is_still_the_undo_order(both, line):  # noqa: F811
    assert taker(both, line) == [UNDONE], both.said[-1]


@pytest.mark.parametrize("line", [
    "take back what you did to the key", "show me the updates", "what have we decided so far?", "add a 35mm camera on the chair",
    "make a water sim", "make the key light dimmer", "make the lights brighter", "cache the sim"])
def test_the_panels_own_lines_stay_with_the_panel(both, line):  # noqa: F811
    assert taker(both, line) == [PANEL], both.said[-1]


@pytest.fixture
def asked(both):  # noqa: F811
    """A material's question waits: the chair, red, roughness 0.3."""
    from dataclasses import replace

    from test_setup_details import SCENE
    both.world = replace(both.world, things=SCENE.things)
    both._send("chair mat red .3 rough")
    assert both._prompt_talk.waiting is not None, both.said[-1]
    return both


@pytest.mark.parametrize("line, who", [("grey, 0.8 rough", PANEL), ("softer", PANEL), ("yes", PANEL), ("no", PANEL),
                                       ("why does the shot look so flat", MODEL)])
def test_a_detail_belongs_to_the_question_that_waits(asked, line, who):
    kept, said = len(standing(asked)), len(asked.said)
    asked._send(line)
    assert (NO_MODEL in asked.said[said:]) == (who == MODEL) and len(standing(asked)) == kept, asked.said[-1]


@pytest.mark.parametrize("line", ["add a warm rim light", "add one more light after the grade", "drop a null at the end"])
def test_a_request_for_one_new_thing_goes_to_the_model(both, line):  # noqa: F811
    """The one-thing check (panel/one_thing.py) works on the model's calls, so it takes no line itself."""
    from synapse.panel import one_thing
    assert taker(both, line) == [MODEL], both.said[-1]
    assert one_thing.one(line) in (one_thing.LIGHT, one_thing.NULL)


@pytest.mark.parametrize("line", ["make the key light dimmer", "make the lights brighter", "take back what you did to the key"])
def test_a_line_about_a_light_that_is_there_asks_for_no_new_one(line):
    from synapse.panel import one_thing
    assert one_thing.one(line) is None


@pytest.mark.parametrize("line", ["should the rim be brighter?", "is the box too big?", "should we undo that or keep it?"])
def test_an_opinion_goes_to_the_model_and_changes_nothing(both, line):  # noqa: F811
    from synapse.panel import read_first
    assert taker(both, line) == [MODEL] and read_first.only_asks(line), both.said[-1]
