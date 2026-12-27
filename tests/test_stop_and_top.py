"""Everyday "stop" and "top" reach the model as they were meant: no Exposure hold for a ball that
stops at the wall, no farm tools for a lamp on top of the shelf."""
from types import SimpleNamespace

import pytest

from synapse.panel import exposure_hold, turn_tools


def held(line):
    return exposure_hold.refuse_request(SimpleNamespace(), line)


def farm(line):
    return any(name.startswith("tops_") for name in turn_tools.wanted([line]))


@pytest.mark.parametrize("line", [
    "stop the curtain from sliding up the rail", "the marbles should roll down the ramp and stop at the bottom",
    "set the emission to stop after two seconds", "the smoke doesn't stop rising, add a ceiling",
    "make the elevator go up and stop on the third floor", "add drag so the leaves stop spinning",
    "the door key turns and stops halfway", "make the car come to a stop, then turn the wheel", "add a stop sign beside the road",
    "set up three lights with the back light a stop hotter than the key"])
def test_a_motion_that_stops_is_no_exposure(line):
    assert not held(line)


@pytest.mark.parametrize("line", [
    "take the key down a stop", "stop down the rim a little", "stop the key down a touch", "a stop less on the fill",
    "raise the key 1/3 stop", "lower the fill by a stop and a half", "reduce the sun by a couple of stops",
    "kick the rim up a third of a stop", "bring the fill to a stop under the key", "few stops up on the dome",
    "set up the key a stop hotter"])
def test_a_stop_of_light_is_still_held(line):
    assert held(line)


@pytest.mark.parametrize("line", [
    "put the lamp on top of the shelf", "add snow on top", "view it from the top", "delete the top row of bricks",
    "why is the table top so dark", "color the mountain tops white", "it wobbles at the top", "put the logo ON TOP"])
def test_the_top_of_a_thing_brings_no_farm_tools(line):
    assert not farm(line)


@pytest.mark.parametrize("line", [
    "why did my TOP cook fail", "my tops are stuck at 40 percent", "cancel the tops cook", "is the topnet done",
    "restart the TOPs scheduler", "show me the errors in TOPs", "how do I run this in tops", "which work items failed",
    "the top net won't start"])
def test_tops_still_does(line):
    assert farm(line)
