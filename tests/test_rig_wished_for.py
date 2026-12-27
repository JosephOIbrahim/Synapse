"""A light rig that is wished for in a statement is offered, whatever the rest of the line tells.

A check for nouns that no setup knows ("grain", "deserves", "frame") had stopped such lines, and the local model then
built a rig of its own. What the line tells beside the wish is no wish; what is joined to the rig still is.
"""
import pytest

from synapse.prompts import reader as typed
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, PRIM, Known

BARE = World(things=(Known("/world/vase", "Mesh", PRIM), Known("/world/table", "Mesh", PRIM), Known("/stage/vase", "cube", NODE)), render_settings=True)
LIT = World(things=(*BARE.things, Known("/lights/key", "RectLight", PRIM), Known("/stage/key", "light", NODE)), lights=("/lights/key",), render_settings=True)
RIGS = ("three point lighting", "a three point setup", "a basic light rig", "studio lights", "some proper studio lighting")


def built(line, world=BARE):
    return typed.read(line, world).action


@pytest.mark.parametrize("rig", RIGS)
@pytest.mark.parametrize("line", (
    "this deserves %s", "the picture falls apart, it wants %s", "i think the still life calls for %s", "the vase sits in the dark and wants %s",
    "this blocking pass needs %s", "nothing reads in this frame, %s would fix that"))
def test_a_rig_wished_for_in_a_statement_is_offered_and_not_built(line, rig):
    for world in (BARE, LIT):
        got = typed.read(line % rig, world)
        assert (got.route, got.action) == (typed.ASK, "light_rig"), got


@pytest.mark.parametrize("rig", RIGS)
@pytest.mark.parametrize("line", (
    "i'd love %s with a cyclorama", "this needs %s and a turntable", "needs %s, plus a bounce card", "i need %s and a backdrop wall", "a cyclorama and %s would be nice"))
def test_what_is_joined_to_the_rig_is_a_wish_that_the_setup_would_leave_out(line, rig):
    assert built(line % rig) is None


@pytest.mark.parametrize("rig", RIGS)
@pytest.mark.parametrize("line", (
    "the show doesn't need %s", "other people want %s, i prefer one lamp", "my friend swears by %s for product work", "%s would be too much here",
    "the lighter on the other shot used %s and hated it", "the tutorial showed %s in the first chapter", "a student of mine wished for %s, i said no"))
def test_a_statement_that_wishes_for_nothing_offers_nothing(line, rig):
    assert built(line % rig) is None and built(line % rig, LIT) is None


@pytest.mark.parametrize("line", (
    "honestly this vase deserves some three point lighting", "we're missing a light rig and i need one before review", "i could really use a three point setup on this vase",
    "What this shot is missing is a simple key, fill and rim.", "Three point lighting is what I'm after for this one.", "i can't read the form of the vase without basic three point lighting"))
def test_a_wish_that_stands_beside_the_rig_is_heard_whatever_else_is_told(line):
    for world in (BARE, LIT):
        got = typed.read(line, world)
        assert (got.route, got.action) == (typed.ASK, "light_rig"), got


@pytest.mark.parametrize("line", (
    "the vase looks better without a three point setup", "i like three point lighting but this one stays dark", "good to see three point lighting done well for once",
    "wish i had a three point setup and a camera on it", "the client needs a light rig eventually", "i would love to learn how three point lighting works",
    "i needed three point lighting on the last show", "do i need three point lighting here?", "it would have been nice to have studio lights", "the director wants studio lights, we said no",
    "the director wants a full studio light setup but thats next months worry", "my flatmate needs a light rig for a short film", "he wants studio lights in the garage, can you believe it", "i refuse to use three point setups anymore, they all look the same"))
def test_a_wish_for_later_for_others_or_for_more_is_not_taken_for_it(line):
    assert built(line) is None and built(line, LIT) is None


def test_one_light_stays_one_light():
    assert built("the vase gets lost in the background, can you add a rim light to it") == "one_light"
    assert built("this deserves a rim light") != "light_rig"
