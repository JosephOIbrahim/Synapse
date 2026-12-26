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
