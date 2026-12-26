"""A question about a light's brightness is never an order, and an order without a value is told the number."""
import sys
from types import SimpleNamespace as N

import pytest

from synapse.panel import exposure_hold as hold
from synapse.panel import exposure_now as now

LIGHTS = [now.Light("key_light", "/stage/key_light", 4.0), now.Light("fill_light", "/stage/fill_light", 2.0),
          now.Light("rim_light", "/stage/rim_light", 3.5), now.Light("dome_light", "/stage/dome_light", .5)]

ASKED = """if I change key_light exposure does rim_light change
key_light and fill_light exposure?
if i raise the exposure on the key will the fill look darker
when I lower the dome exposure does the rim follow
what happens to the noise if I drop the key by a stop
what if the rim exposure was lower
should the fill be brighter?
does lowering the key by a stop change the ratio
is the key a stop brighter than the fill
is the fill two stops under the key?
do you think the rim is too bright
did someone lower the key exposure
who lowered the key by half a stop
why did you make the rim darker
how many stops between key and fill
what would half a stop less on the key be
how much brighter is the key than the fill
which light is brightest, key exposure or rim exposure
key exposure too high?
is a stop up on the rim going to clip
would the shot be better with the key darker
is it normal for exposure to be 12
can the exposure go below zero
can I raise the exposure on the dome without blowing out the sky
will doubling the intensity be the same as one stop of exposure
does exposure 3 mean 8 times brighter
tell me what a stop less on key would be
hey quick one, is the dome brighter than the rim
so is raising the key exposure by 1 the same as doubling intensity
was the fill always this dark
have you changed the key exposure
do I need to raise the exposure on the fill
whats the diff between raising exposure and raising intensity
rim exposure higher than key?
the key is at 4, is that too bright?
i lowered the fill exposure, does that affect the reflections?
could a brighter dome hide the noise
is there a reason the key exposure went up
which is darker the fill or the dome
am i right that a stop up doubles the light
how do I make the key brighter
how would you lower the exposure on the rim
wondering if the key is too bright
i wonder whether the rim should be darker
any idea why the rim got brighter
does the exposure of the key change if i move it closer
total stops from dome to key?
difference between rim and fill in stops""".splitlines()

# The line, and the Exposure it comes to where it gives an amount.
ORDERED = """a bit less exposure on the key;
bring the key exposure down a stop;3
could the rim be a touch darker?;
can you make the fill half a stop brighter?;2.5
key down 1.5 stops;2.5
double the light on the fill;3
rim brighter please;
the key is too bright, take it down;
lower the dome by half a stop;0
dome +1 ev;1.5
drop fill_light by 0.5 exposure;1.5
give me a stop and a half more on the rim;5
pull the key exposure down 2/3 of a stop;3.33
if it's too bright lower the key exposure;
if the key is too hot, bring it down a stop;3
if you can, lower the key a stop;3
would you mind bringing the key down one stop?;3
can we get the fill a stop up?;3
let's try the rim two stops lower;1.5
make it brighter;
can you check the key and then bring it down a stop?;
I'd like the dome a bit dimmer;
increase the exposure of the rim light by 1;4.5
halve the key's brightness;3
what about half a stop less on the key?;3.5
key needs to be a quarter stop darker;3.75
fill up a couple of stops;4
kill the key exposure by 3 stops;1
maybe a touch more exposure on the fill?;
how about we lower the rim by a stop;2.5
can the key be a stop darker?;3
key -1;3
less fill;
more rim!;
halve the key;3
rim down a touch;
crank the sun up;
knock rim_L down a bit;
bump the rim another stop;4.5
shave half a stop from rim light;3
double the fill's light;3
quarter the light coming from the key;2""".splitlines()

NOT_ABOUT_LEVEL = """turn the key light off
bring the key light down 2 meters
move the sun up
make the chair darker
take the back wall down
bring up the light rig
turn on the top light
turn the top bevel down
take the area down by 5
more lights
one more light
make a key light
another light please
less light nodes""".splitlines()


@pytest.mark.parametrize("line", ASKED)
def test_a_question_goes_on_and_nothing_can_be_written_in_its_turn(line):
    assert hold.refuse_request(N(), line) is False
    worker = N()
    hold.bind(worker, line, N())
    write = {"node": "/stage/key_light", "parm": "xn__inputsexposure_vya", "value": 3}
    assert hold.blocks(worker, "houdini_set_parm", write)


@pytest.mark.parametrize("line", ORDERED)
def test_an_order_without_a_value_is_told_today_and_the_new_number(line):
    line, _, comes_to = line.partition(";")
    assert hold.refuse_request(N(), line) is True
    said = now.words(hold.plain_text(line), LIGHTS)
    if comes_to:
        assert "What you ask comes to %s." % comes_to in said and "Exposure to %s." % comes_to in said


@pytest.mark.parametrize("line", NOT_ABOUT_LEVEL)
def test_other_words_about_lights_are_not_held(line):
    assert hold.refuse_request(N(), line) is False


def test_the_line_it_offers_is_one_it_accepts():
    said = now.words("bring the key exposure down a stop", LIGHTS)
    assert said == ("I only set a light's Exposure to a value you state. key_light Exposure is 4 now. What you ask comes to 3. "
                    "To do it, send: set the key_light Exposure to 3. I did not send this edit.")
    assert hold.refuse_request(N(), "set the key_light Exposure to 3") is False


@pytest.mark.parametrize("line, lights, wanted, never", [
    ("a bit less exposure on the key", LIGHTS, "Half a stop less is 3.5.", "comes to"),
    ("make it a stop brighter", LIGHTS, "Exposure is now: key_light 4, fill_light 2, rim_light 3.5, dome_light 0.5. Tell me which light", "comes to"),
    ("make it a stop brighter", LIGHTS[:1], "comes to 5.", "which light"),
    ("make it a stop brighter", [*LIGHTS[:3], now.Light("dome_light", "/stage/dome_light", .5, True)], "dome_light Exposure is 0.5 now. What you ask comes to 1.5.", "key_light"),
    ("the kicker a stop brighter", LIGHTS, "Tell me which light", "comes to"),        # no such light: no sum for another one
    ("the key a stop brighter", [now.Light("key_light", "/stage/key_light", None)], "Tell me the value", "comes to"),       # it moves
    ("make the key a stop brighter than the fill", LIGHTS, "key_light Exposure is 4 now.", "comes to"),
    ("make the key 2 stops up and the rim 1 stop down", LIGHTS, "key_light Exposure is 4 now.", "comes to"),
    ("make the key exposure not so bright", LIGHTS, "key_light Exposure is 4 now.", "comes to"),
    ("lower the key exposure", [], "for example: set the key Exposure to 2.", "comes to"),
])
def test_a_number_is_only_given_when_it_is_sure(line, lights, wanted, never):
    said = now.words(hold.plain_text(line), lights)
    assert wanted in said and never not in said and said.endswith("I did not send this edit.")


class Parm:
    def __init__(self, value, keys=()):
        self.value, self.keys = value, keys

    def eval(self):
        assert not self.keys, "evaluating a moving value can cook"
        return self.value

    def keyframes(self):
        return self.keys


def node(path, locked=False, **parms):
    return N(path=lambda: path, name=lambda: path.rsplit("/", 1)[-1], parm=parms.get, isInsideLockedHDA=lambda: locked,
             isSelected=lambda: False)


def test_the_lights_are_read_from_the_scene(monkeypatch):
    level, control = "xn__inputsexposure_vya", "xn__inputsexposure_control_wcb"
    found = [node("/stage/key", **{level: Parm(4.0), control: Parm("set")}), node("/stage/unset", **{level: Parm(0.0), control: Parm("none")}),
             node("/stage/moving", **{level: Parm(1.0, (1,))}), node("/stage/asset/inner", True, **{level: Parm(9.0)}), node("/stage/linker")]
    kinds = lambda **types: N(nodeTypes=lambda: {name: N(instances=lambda nodes=nodes: nodes) for name, nodes in types.items()})
    hou = N(lopNodeTypeCategory=lambda: kinds(light=found, cube=[node("/stage/cube", **{level: Parm(7.0)})]),
            objNodeTypeCategory=lambda: kinds(hlight=[node("/obj/rim", light_exposure=Parm(2.5))]))
    assert [(light.path, light.value) for light in now.lights(hou)] == [
        ("/obj/rim", 2.5), ("/stage/key", 4.0), ("/stage/moving", None), ("/stage/unset", None)]
    monkeypatch.setitem(sys.modules, "hou", hou)
    assert "key Exposure is 4 now. What you ask comes to 3." in now.stop_message("key down a stop")
    monkeypatch.setitem(sys.modules, "hou", N())
    assert now.stop_message("key down a stop") == hold.STOP


# The line and the Exposure it comes to with key 2, fill 1, rim 5 and dome 0. "-" gives today's value
# and no sum, because a wrong number is worse than none.
SUMS = """make the key one and a half stops brighter|3.5
make the key 1 and a half stops brighter|3.5
make the key two and a half stops brighter|4.5
bring the fill down two thirds of a stop|0.33
raise the key exposure by 0.3 of a stop|-
make the key a tenth of a stop brighter|-
raise the key by 1,5 stops|-
make the key 1-2 stops brighter|-
make the key 1 or 2 stops brighter|-
raise the exposure of the key by half|-
cut the key exposure by a quarter|-
drop the key exposure to 80%|-
raise the key exposure to 150%|-
raise the key exposure by 1e2|-
raise the key a stop and lower the rim|-
don't raise the key a stop|-
the key is no longer too bright, add a stop|-
add half a stop to everything but the key|-
raise every light except the key by a stop|-
raise the key exposure a stop, the fill is fine|-
raise the key a stop and move the fill closer|-
key exposure minus 1|1
key exposure minus one stop|1
make the key a stop darker, it's too dark|-
make the key ten stops brighter|-
make the key six stops brighter|8
the key is one stop hotter than it should be, fix it|-
double the fill's light|2
double the key exposure|-
halve the key|1
make the rim 20% brighter|5.26
quarter the light coming from the key|0
key down 1/3 stop|1.67
key up 1 1/2 stops|3.5
key +1 stop|3
key -.5|1.5
rim_light down by 0.5|4.5
bring the key down a couple of stops|0
could you please take the rim down half a stop, thanks|4.5
the key is too bright, take it down a stop|1
bump the rim another stop|6
a stop and a half more on the rim|6.5
cut the key's brightness in half|1
take a quarter stop off the fill|0.75
crank the key down two stops|0
key a stop up from yesterday|-
if you can, lower the key a stop|1
key light 2 a stop brighter|none
key light up 2 stops|4""".splitlines()
FEW = [now.Light("key_light", "/stage/key_light", 2.0), now.Light("fill_light", "/stage/fill_light", 1.0),
       now.Light("rim_light", "/stage/rim_light", 5.0), now.Light("dome", "/stage/dome", 0.0)]


@pytest.mark.parametrize("line", SUMS)
def test_a_sum_is_right_or_left_out(line):
    line, comes_to = line.split("|")
    said = now.words(hold.plain_text(line), FEW)
    if comes_to in ("-", "none"):
        assert "comes to" not in said and "send:" not in said and "Half a stop" not in said
        assert ("Tell me which light" in said) is (comes_to == "none")
    else:
        assert said.count("comes to") == 1 and "comes to %s." % comes_to in said and "Exposure to %s." % comes_to in said


def test_several_lights_each_get_their_number():
    said = now.words("raise the key and the fill by one stop", FEW)
    assert "key_light Exposure is 2 now. What you ask comes to 3. fill_light Exposure is 1 now. What you ask comes to 2." in said
    assert "send a line for each light" in said and "rim" not in said
    two = [now.Light("key_light", "/stage/key_light", 2.0), now.Light("key_light2", "/stage/key_light2", 7.0)]
    for line in ("make key light 2 a stop brighter", "key_light2 up a stop"):
        assert "set the key_light2 Exposure to 8." in now.words(line, two)


@pytest.mark.parametrize("line, comes_to", [
    ("rim down 1 stop, it's burning the hair", "4"), ("could you drop the fill by half a stop please?", "0.5"),
    ("subtract 0.75 from key exposure", "1.25"), ("bump key +0.5", "2.5"), ("yo crank the rim another 2 stops", "7"),
    ("rim down a stop, but not yet", ""), ("rim down a stop, or two", ""), ("fill should be half as bright as the key", "")])
def test_a_reason_behind_the_order_changes_nothing_and_a_condition_does(line, comes_to):
    said = now.words(hold.plain_text(line), FEW)
    assert ("comes to %s." % comes_to in said) if comes_to else "comes to" not in said


@pytest.mark.parametrize("line", """set fill to 3
key to 3 please
rim at 3
fill 3 pls
bring the rim down to 3
dome -> 3
key_light: 3
lower key to 3, it's blowing out""".splitlines())
def test_a_light_and_its_number_state_the_exposure(line):
    assert writes(line) is True


@pytest.mark.parametrize("line", ["move the key to 3", "make 3 key lights", "set the key to 3 meters", "set the fill size to 3", "the key is at 3",
                                  "key the camera at 3", "raise the key 3", "should the key be at 3", "key to 3, not yet"])
def test_a_number_that_may_be_something_else_states_none(line):
    assert writes(line) is not True


def writes(line):
    if hold.refuse_request(N(), line):
        return "held"
    worker = N()
    hold.bind(worker, line, N())
    return not hold.blocks(worker, "houdini_set_parm", {"node": "/stage/key", "parm": "xn__inputsexposure_vya", "value": 3.0})


@pytest.mark.parametrize("line", """how do i set the exposure to 3
should the key exposure be set to 3?
is it wise to set the key exposure to 3?
exposure 3 on the key, is that too much?
the key exposure is set to 3, right?
i set the key exposure to 3, why is it still dark
if the exposure is at 3 it clips
exposure 3 is too bright
the key exposure was at 3 yesterday
if I set the exposure to 3 does it clip
should i set it to exposure 3
does an exposure of 3 clip?""".splitlines())
def test_a_number_that_is_asked_about_or_told_is_not_written(line):
    assert writes(line) is False


@pytest.mark.parametrize("line", """set the key exposure to 3
exposure 3 on the key
is the key at 2 set it to exposure 3
can you set the key exposure to 3?
the exposure was 2, set it to 3
the key is dark, set the exposure to 3
if it is dark, set the exposure to 3
key exposure is 2, make it 3
i want the key exposure at 3
key exposure to 3 please
the key exposure should be 3""".splitlines())
def test_a_number_that_is_ordered_is_written(line):
    assert writes(line) is True


@pytest.mark.parametrize("line", """bring the key light down to the floor
bring the backlight down to eye level
knock the rim down to the ground plane
bring the sun down to the horizon
bring the lights up to the ceiling
use a darker sky texture
build a three point light setup, key brighter than fill
set the camera fstop up a stop
turn off the key light, it stops the render""".splitlines())
def test_work_that_is_no_light_level_is_not_held(line):
    assert hold.refuse_request(N(), line) is False


@pytest.mark.parametrize("line", ["key light and " * 400 + "zzz", "light " * 3000, "a " * 5000 + "key"])
def test_a_long_pasted_line_is_read_at_once(line):
    from time import perf_counter
    start = perf_counter()
    hold.refuse_request(N(), line)
    assert perf_counter() - start < 5


def test_an_answer_keeps_the_limits_of_the_request_it_answers():
    write = {"node": "/stage/dome", "parm": "xn__inputsintensity_i0a", "value": 3}
    earlier = "build a three point rig but leave the brightness of the dome alone"
    alone, both = N(), N()
    hold.bind(alone, "softer shadows", N())
    hold.bind_to_both(both, "softer shadows", earlier, N())
    assert hold.blocks(both, "houdini_set_parm", write) and not hold.blocks(alone, "houdini_set_parm", write)
