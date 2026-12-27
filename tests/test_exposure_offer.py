""" "Make the light dimmer": one offer with the numbers in it, and a plain yes that sets exactly those."""
import json
from pathlib import Path
from types import SimpleNamespace as N

import pytest

from synapse.panel import exposure_offer as offer
from synapse.panel.exposure_now import Light
from synapse.prompts.conversation import RUN, SAY, SHOW, Conversation
from synapse.prompts.world import World
from test_prompt_panel import NO_MODEL, panel  # noqa: F401 -- fixture

LINES = [json.loads(line) for line in (Path(__file__).parent / "data/prompts/brightness_lines.jsonl").read_text(encoding="utf-8").splitlines()]
PARM = "xn__inputsexposure_vya"


def lights(**values):
    values = values or {"dome_light": 0.0, "fill_light": 1.0, "key_light": 3.0, "rim_light": 5.0}
    return [Light(name, "/stage/" + name, value, parm=PARM) for name, value in values.items()]


def new(values):
    return {name: after for name, _path, _parm, _now, after in offer.sums(values)}


def first(line):
    asked = offer.first(line, lights())
    return "none" if asked is None else "which" if asked.asks else new(asked.values)


def reply(before, line):
    talk, asked = Conversation(), offer.first(before, lights())
    talk.ask(asked)
    step = talk.take(line, World(read=False))
    if step.confirmed is not None and step.confirmed.id == asked.id:
        return "yes"
    if step.kind == RUN and step.action == offer.ACTION:
        return new(step.values)
    if step.kind == SHOW and step.question.action == offer.ACTION:
        return "which" if step.question.asks else new(step.question.values)
    return "no" if step.kind == SAY and step.text.startswith("Dropped") else "other"


def fits(want, got):
    if isinstance(want, dict):
        return isinstance(got, dict) and want.keys() == got.keys() and all(abs(want[k] - got[k]) < .02 for k in want)
    return got == ("none" if want == "unsure" else want)


def test_the_outside_lines_read_as_when_they_were_scored():
    """A line that isn't understood goes on as before. A wrong light or number is what may not happen."""
    missed, wrong = 0, []
    for row in LINES:
        got = first(row["line"]) if row["kind"] == "first" else reply(row["before"], row["line"])
        if fits(row["offer"], got):
            continue
        missed += 1
        if isinstance(got, dict) or got == "yes":
            wrong.append((row["line"], got))
    assert not wrong and missed <= 11


@pytest.mark.parametrize("line", [
    "why is the key so bright", "is the key too bright?", "the key was too hot yesterday", "i made the key brighter", "the dome is brighter in the other shot",
    "make the chair brighter", "add a rim light", "add another light", "turn the dome off", "make the key brighter than the fill", "set the key to 4",
    "raise the key a stop and start a render", "bring the rim up and the fill down", "make it darker grey", "dim everything except the key",
    "the rim light material is too dark", "push the key back two units", "make the key 12 stops brighter", "what is the fill exposure, and drop the rim a stop",
])
def test_no_offer_for_another_job_a_question_or_a_remark(line):
    assert first(line) == "none"


@pytest.mark.parametrize("before, line, want", [
    ("the rim is a bit weak", "a bit less", {"rim_light": 5.25}),               # the amount on offer, not the light
    ("the rim is a bit weak", "make the fill brighter", {"fill_light": 2.0}),   # a request of its own is a stop
    ("make the key dimmer", "the fill too", {"key_light": 2.0, "fill_light": 0.0}),
    ("make the key dimmer", "make the chair red", "other"),
    ("make the key dimmer", "render frame 12", "other"),
    ("make the key dimmer", "make it warmer", "other"),
    ("make the key dimmer", "the fill looks fine", "other"),
    ("make the key dimmer", "wait", "no"),
    ("make the light dimmer", "2", {"fill_light": 0.0}),                        # its place in the list
])
def test_a_reply_changes_the_offer_or_leaves_it(before, line, want):
    assert fits(want, reply(before, line))


def test_it_is_the_light_just_worked_on_or_selected():
    asked = offer.first("it's too bright, turn it down", lights(), edited="/stage/rim_light")
    assert new(asked.values) == {"rim_light": 4.0}
    some = lights()
    some[1] = Light("fill_light", "/stage/fill_light", 1.0, True, PARM)
    assert new(offer.first("dimmer light please", some).values) == {"fill_light": 0.0}


def test_a_light_without_one_value_gets_no_number():
    assert offer.first("make the key dimmer", lights(key_light=None, fill_light=1.0)) is None
    asked = offer.first("all the lights down a stop", lights(key_light=None, fill_light=1.0))
    assert new(asked.values) == {"fill_light": 0.0} and "Not in this: key_light." in offer.question(asked)
    twins = [Light("key", "/stage/key", 1.0, parm=PARM), Light("key", "/obj/key", 2.0, parm=PARM)]
    assert offer.first("make the key dimmer", twins) is None


# -- in the panel ------------------------------------------------------------------------

@pytest.fixture
def lit(panel, monkeypatch):  # noqa: F811
    from synapse.panel import decision_hold
    panel.scene, panel.calls, panel.against = {light.name: light.value for light in lights()}, [], []
    monkeypatch.setattr(offer, "_scene_lights", lambda: lights(**panel.scene))
    monkeypatch.setattr(decision_hold, "conflicts", lambda tool, given, **_: [f for f in panel.against if f["node"] == given["node"]])

    def call(tool, given):
        assert tool == "houdini_set_parm" and given["parm"] == PARM
        panel.calls.append((given["node"].rsplit("/", 1)[-1], given["value"]))
        panel.scene[panel.calls[-1][0]] = given["value"]
        return {"ok": True}, None
    panel._held_tool_call = call
    panel._spatial_launch, panel._spatial_run_on_main = (lambda work: work()), (lambda fn: fn())
    monkeypatch.setattr(panel, "_show_turn_receipt", lambda *a, **k: None)
    return panel


def test_a_plain_yes_sets_exactly_what_was_on_screen(lit):
    assert lit._send("make the key dimmer") is True
    assert "key_light Exposure is 3 now. One stop down is 2. Set it?" in lit.said[-1] and lit.calls == []
    assert lit._send("yes") is True
    assert lit.calls == [("key_light", 2.0)] and "key_light Exposure is 2 now, it was 3." in lit.said[-1]
    lit._send("yes")
    assert len(lit.calls) == 1                                   # a yes is used once
    lit._send("a bit dimmer")
    assert "key_light Exposure is 2 now. Half a stop down is 1.5." in lit.said[-1]      # the one just worked on


def test_several_lights_are_asked_for_and_a_correction_changes_the_offer(lit):
    lit._send("make the light dimmer")
    assert "Which light should go down?" in lit.said[-1] and "3. key_light, Exposure 3" in lit.said[-1]
    lit._send("the key")
    lit._send("half a stop")
    assert "Half a stop down is 2.5" in lit.said[-1] and lit.calls == []
    lit._send("yes")
    assert lit.calls == [("key_light", 2.5)]


def test_a_value_the_artist_gives_is_set_at_once_and_a_bare_number_is_offered(lit):
    lit._send("make the key dimmer")
    lit._send("1.5")
    assert "Set it to 1.5?" in lit.said[-1] and lit.calls == []
    lit._send("make it 2.25")
    assert lit.calls == [("key_light", 2.25)]


@pytest.mark.parametrize("line", ["no", "scrap that", "cancel that", "never mind", "leave it"])
def test_no_changes_nothing(lit, line):
    lit._send("make the key dimmer")
    lit._send(line)
    lit._send("yes")
    assert lit.calls == []


def test_another_request_closes_the_offer(lit):
    lit._send("make the key dimmer")
    lit._send("why is the chair so dark?")
    assert any(said.startswith("Set aside: A light's Exposure") for said in lit.said) and lit.said[-1] == NO_MODEL
    lit._send("yes")
    assert lit.calls == []


def test_a_yes_to_an_old_value_shows_the_new_one(lit):
    lit._send("make the key dimmer")
    lit.scene["key_light"] = 4.0
    lit._send("yes")
    assert lit.calls == [] and "key_light Exposure is 4 now. One stop down is 3." in lit.said[-1]
    lit._send("yes")
    assert lit.calls == [("key_light", 3.0)]


def test_a_saved_decision_is_asked_about_first(lit):
    lit.against = [{"node": "/stage/key_light", "parm": PARM, "op": "set_parm", "decision": "The key stays at 3", "reasoning": "it blew out", "asked": 2, "decided": 3}]
    lit._send("make the key dimmer")
    lit._send("yes")
    assert lit.calls == [] and "Change it anyway?" in lit.said[-1]
    lit._send("yes")
    assert lit.calls == [("key_light", 2.0)]


def test_all_lights_at_once_and_one_that_fails(lit):
    works = lit._held_tool_call
    lit._held_tool_call = lambda tool, given: (None, "The node is locked.") if "key" in given["node"] else works(tool, given)
    lit._send("bring all the lights down a stop")
    lit._send("yes")
    assert lit.calls == [("dome_light", -1.0), ("fill_light", 0.0)]
    assert "fill_light Exposure is 0 now, it was 1." in lit.said[-1] and "The rest was not changed. The node is locked." in lit.said[-1]


def test_a_stopped_line_goes_along_with_the_next_one():
    host = N(_exposure_deferred=True)
    offer.refused(host, "bring the key down a stop and warm it up")
    assert 'the artist asked "bring the key down a stop and warm it up"' in offer.just_refused(host, "to 2 then")
    assert offer.just_refused(host, "build a table with four chairs around it and a lamp on top") == ""


def test_with_prompts_off_the_old_words_stay(lit, monkeypatch):
    monkeypatch.setenv("SYNAPSE_PROMPTS", "0")
    assert lit._send("make the key dimmer") is False
    assert "I only set a light's Exposure to a value you state." in lit.said[-1] and lit.calls == []
