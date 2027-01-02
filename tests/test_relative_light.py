"""A light named with its place, or changed by a share, gets its number; a stop says its own reason."""
import pytest

from synapse.panel import exposure_offer as offer
from test_exposure_offer import first, lights, lit  # noqa: F401 -- fixture
from test_prompt_panel import NO_MODEL, panel  # noqa: F401 -- fixture


@pytest.mark.parametrize("line, wanted", [
    ("bring the rim light behind the vase up a third of a stop", {"rim_light": 5.3333}),
    ("the key light on the left needs to come down half a stop", {"key_light": 2.5}),
    ("the rim next to her is too hot, take it down a stop", {"rim_light": 4.0}),
    ("fill light by the window, two stops brighter please", {"fill_light": 3.0}),
    ("make the key 20 percent brighter", {"key_light": 3.26}),
    ("dim the key 50%", {"key_light": 2.0}),
    ("fill 1.5 stops brighter", {"fill_light": 2.5}),
    ("rim 3x brighter", {"rim_light": 6.58}),
    ("the fill next to the key light 20% darker", {"fill_light": 0.68}),
    ("the fill to the left of the key a stop down", {"fill_light": 0.0}),
])
def test_the_place_and_the_share_are_read(line, wanted):
    got = first(line)
    assert got.keys() == wanted.keys() and all(abs(got[k] - wanted[k]) < .001 for k in wanted)


@pytest.mark.parametrize("line", [
    "move the key light behind the vase up a bit", "lower the key over the table", "make the key 20 percent bigger",
    "raise the key exposure by 20 percent", "set the key to 80 percent", "dim the key 100%", "make the vase behind the key 20% darker",
    "make the key on the vase warmer", "key light 30% softer", "fill 20% more blue", "the vase next to the key 20% darker",
    "bring the fill up to half", "brighten the key to half again", "key down to about 80 percent", "dim the key to just 25 percent", "key 50 percent brighter and 20 percent warmer"])
def test_a_line_about_something_else_gets_no_number(line):
    assert first(line) == "none"


def test_two_lights_of_one_role_and_a_place_are_asked_about():
    two = lights(key_left=1.0, key_right=2.0, rim_light=3.0)
    asked = offer.first("the key by the window half a stop up", two)
    assert asked.asks and asked.options == ("key_left", "key_right") and asked.values["by"] == .5


def test_the_offer_says_what_a_share_is_in_stops():
    said = offer.question(offer.first("make the key 20 percent brighter", lights()))
    assert "0.26 stops up (about 20 percent more light) is 3.26. Set it?" in said


def test_why_after_a_stop_gets_the_real_reason(lit):
    lit._send("make the key light prettier and a lot brighter than on tuesday")
    assert getattr(lit, "_light_refused", None)
    for line in ("why?", "why didn't you do it", "how come nothing changed"):
        assert lit._send(line) is True
        assert lit.said[-1].startswith("I stopped that myself") and "key_light Exposure is 3 now." in lit.said[-1]
    lit._send("why is the vase grey")
    assert not lit.said[-1].startswith("I stopped that")
    lit._send("why?")
    assert not lit.said[-1].startswith("I stopped that")


def test_why_without_a_stop_is_not_taken(lit):
    lit._send("why?")
    assert not any(said.startswith("I stopped that") for said in lit.said)


@pytest.mark.parametrize("between", ["/check", "/why", "undo that", "/identify off", "how many lights are there"])
def test_why_after_something_else_is_not_about_the_stop(lit, between):
    lit._send("make the key light prettier and a lot brighter than on tuesday")
    lit._send(between)
    lit.said.clear()
    lit._send("why?")
    assert not any(said.startswith("I stopped that") for said in lit.said)


@pytest.mark.parametrize("line", ["explain the rim light", "why did you change the key", "why did nothing change on the vase"])
def test_a_question_about_something_else_is_not_the_stops(lit, line):
    lit._send("make the key light prettier and a lot brighter than on tuesday")
    lit._send(line)
    assert not any(said.startswith("I stopped that") for said in lit.said)


def test_the_reason_fits_the_light(lit, monkeypatch):
    lit.scene["key_light"] = None
    lit._send("make the key light a stop brighter")
    lit._send("why?")
    assert "key_light changes over time or comes from somewhere else" in lit.said[-1]
    twins = lights(key_light=1.0) + [offer.Light("key_light", "/obj/key_light", 2.0, parm="light_exposure")]
    monkeypatch.setattr(offer, "_scene_lights", lambda: twins)
    lit._send("make the key light a stop brighter")
    lit._send("why?")
    assert "more than one light is called key_light" in lit.said[-1]


def test_a_share_can_change_the_offer(lit):
    lit._send("dim the key light half a stop")
    lit._send("make it 10 percent instead")
    assert "is 2.85. Set it?" in lit.said[-1]
