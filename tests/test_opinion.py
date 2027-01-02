""""Should the rim be brighter?" gets an answer and at most an offer. "Could you make it brighter?" is an order."""
import json
from pathlib import Path
from types import SimpleNamespace as N

import pytest

from synapse.panel import exposure_offer, read_first
from synapse.prompts import opinion
from synapse.prompts.conversation import RUN, SHOW, Conversation, Question
from test_exposure_offer import lights, lit  # noqa: F401 -- fixture
from test_prompt_panel import NO_MODEL, panel  # noqa: F401 -- fixture
from test_setup_details import MATERIAL, SCENE

ROWS = [json.loads(line) for line in (Path(__file__).parent / "data/prompts/opinion_lines.jsonl").read_text(encoding="utf-8").splitlines()]


def held(kind):
    return [(read_first.only_asks(row["line"]), row["line"]) for row in ROWS if row["kind"] == kind]


@pytest.mark.parametrize("kind, most", [("opinion", 21), ("question", 1)])
def test_outside_questions_change_nothing(kind, most):
    let_through = [line for on, line in held(kind) if not on]
    assert len(let_through) <= most, let_through


@pytest.mark.parametrize("kind, most", [("order", 3), ("both", 2)])
def test_outside_orders_still_go_to_work(kind, most):
    stopped = [line for on, line in held(kind) if on]
    assert len(stopped) <= most, stopped


@pytest.mark.parametrize("line", [
    "should the rim be brighter?", "could the key be softer?", "would it help to add a dome?", "is it too shiny?", "the rim should be brighter, right?",
    "Should the key be at 2?", "should we drop the key and add a dome", "[Context: /stage/key]\nshould it be warmer?", "would you do it differently?"])
def test_an_opinion_is_asked_for(line):
    assert opinion.asks(line) and read_first.only_asks(line)


@pytest.mark.parametrize("line", [
    "could you make the key softer?", "can you add a rim light?", "is it too dark? if so raise the key", "could the size be 4?", "the rim should be brighter",
    "why is it flat? i'm thinking a rim", "should be warmer, right? make it so", "is it too tight, loosen it if you think so", "can we get the fill down a bit?",
    "should the rim be brighter? please do it", ""])
def test_an_order_stays_an_order(line):
    assert not opinion.asks(line) and not read_first.only_asks(line)


def test_a_look_is_no_order():
    for line in ("how can i get it softer", "is there a way to see which light is brightest", "show me where the color is set", "why is the render so slow"):
        assert not opinion.orders(line), line


# -- in the panel --------------------------------------------------------------------------------

def test_the_model_answers_and_the_step_comes_under_it(lit):  # noqa: F811
    assert lit._send("should the rim be brighter?") is False and lit.said == [NO_MODEL]     # it went to the model, no light was set
    assert "no new value" in exposure_offer.for_an_opinion(lit)
    assert exposure_offer.after_answer(lit) is True
    assert lit.said[-1].startswith("If you want to try it: rim_light Exposure is 5 now. One stop up is 6. Set it?")
    assert lit.calls == []
    lit._send("yes")
    assert lit.calls == [("rim_light", 6.0)]


def test_the_end_of_the_answer_brings_the_step(lit):  # noqa: F811
    lit._send("should the rim be brighter?")
    lit._worker = N(get_terminal_messages=lambda: [], _turn_edits=[], _abort=False)
    lit._stream_buf = ["It holds up. A little more would lift the edge."]
    lit._on_done()
    assert "A little more" in lit.said[-2] and "One stop up is 6" in lit.said[-1]


def test_the_step_has_the_value_of_that_moment_and_is_gone_when_stopped(lit):  # noqa: F811
    lit._send("should the rim be brighter?")
    lit.scene = {"rim_light": 2.0, "key_light": 1.0}
    assert exposure_offer.after_answer(lit) and "Exposure is 2 now" in lit.said[-1]
    lit._send("no")
    lit._send("should the rim be brighter?")
    assert exposure_offer.after_answer(lit, stopped=True) is False and exposure_offer.after_answer(lit) is False
    lit._send("should the rim be brighter?")
    lit._send("why is my chair so dark?")
    assert exposure_offer.after_answer(lit) is False            # another line came since


@pytest.mark.parametrize("line, about, by", [
    ("is the rim too bright?", "rim_light", -1), ("do you think the key is too hot?", "key_light", -1), ("shouldn't the fill be a bit lower?", "fill_light", -.5),
    ("would the rim look better a stop down?", "rim_light", -1), ("is the rim bright?", None, 0), ("should the rim be warmer?", None, 0), ("do the debris bounce too much?", None, 0)])
def test_the_step_goes_the_way_that_was_asked_about(lit, line, about, by):  # noqa: F811
    lit._send(line)
    kept = lit._offer_after
    assert (kept is None) if about is None else (kept.values["about"], kept.values["by"]) == ((about,), by)


def test_what_can_be_an_order_too_gets_the_step_at_once(lit):  # noqa: F811
    assert lit._send("could the key be brighter?") is True
    assert lit.said[-1].startswith("key_light Exposure is 3 now. One stop up is 4. Set it?")


def test_other_opinions_open_nothing(lit):  # noqa: F811
    for line in ("purple bounce on that side... good or gross?", "should the chair be metal?", "should the key be at 2?", "is the exposure too high?"):
        lit.said.clear()
        assert lit._send(line) is False and lit.said == [NO_MODEL] and not lit.built, line
    assert "name one step" in exposure_offer.for_an_opinion(N())


def test_an_opinion_about_a_waiting_setup_is_shown_and_not_built():
    talk = Conversation()
    talk.ask(Question("material", MATERIAL))
    step = talk.take("could it be grey?", SCENE)
    assert step.kind == SHOW and step.question.values["base_color"] in ("grey", "gray")
    assert talk.take("yes", SCENE).kind == RUN
    talk.ask(Question("material", MATERIAL))
    assert talk.take("should it be grey?", SCENE).kind != RUN


def test_an_offer_with_a_number_that_is_only_asked_about_is_shown():
    talk = Conversation()
    talk.ask(exposure_offer.first("make the key brighter", lights()))
    step = talk.take("should it be 3.5?", SCENE)
    assert step.kind != RUN


@pytest.mark.parametrize("line", ["would love a warm sun from the left", "would really like a soft rim on the hero", "would prefer a low sun", "could do a spot on the sign", "might need a fill on the shadow side"])
def test_a_wish_without_its_i_is_no_question(line):
    """The light tool was refused on one of these: "The artist asked a question"."""
    from synapse.panel.read_first import only_asks
    assert not opinion.asks(line) and not only_asks(line)


@pytest.mark.parametrize("line", ["would love to know why the sun is so hot", "would like to hear if the rim works", "could do a second fill, or is that too much?", "would a warm sun help?", "could the sun be warmer?", "would that need a fill?"])
def test_a_question_that_starts_like_one_stays_a_question(line):
    from synapse.panel.read_first import only_asks
    assert only_asks(line)


@pytest.mark.parametrize("line", ["would love your thoughts on the key light", "would appreciate some feedback on the rim", "would like a second opinion on the lighting", "would love to check whether the key is clipping"])
def test_a_wish_for_advice_changes_nothing(line):
    assert opinion.asks(line)
