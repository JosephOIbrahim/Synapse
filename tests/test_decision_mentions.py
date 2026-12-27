"""A request that only mentions a decision is work. Nothing is saved from it, and the model gets the line."""
import pytest

from synapse.prompts import decisions as D
from synapse.prompts import decision_questions as Q


@pytest.mark.parametrize("line", [
    "bring the key back to the approved level", "render the shot at the resolution we locked", "as decided yesterday, swap the lens for the 35",
    "put the hero lens back to the agreed 50mm", "per the director's note, drop the fill to 0.4", "make the car matte like the client signed off",
    "the rim should follow what we settled on, can you fix it", "set the f-stop to the one we chose earlier", "swap in the hdri everyone agreed on",
    "follow the decision on the lens for this camera too", "bump the fill but stay inside the ratio we agreed",
    "the render res isnt what we agreed, change it to 2048x858", "going by our naming rule, rename these three lights"])
@pytest.mark.parametrize("after_edit", [False, True])
def test_a_mention_saves_nothing(line, after_edit):
    assert D.mentions(line) and D.read(line, after_edit=after_edit).kind == ""
    asked = Q.read(line)
    assert Q.leans(line) and (asked is None or asked.how == Q.OPEN)     # work, and the decision goes with it


@pytest.mark.parametrize("line", [
    "drop the rim to 4, and that's locked for the show", "make the crate red, that's the approved color from now on", "client approved the red, its final",
    "lower the dome to 0.5, the client signed off on that for all shots", "set the key to 5.5, director approved, keep it there for the sequence",
    "bring the key back to the approved level and leave it there for the whole show", "we agreed 256 samples for finals", "move the camera closer, after that the camera is locked", "the rim stays at 4, as agreed"])
def test_a_new_decision_is_still_one(line):
    assert not D.mentions(line) and D.read(line).kind in (D.SAVE, D.BOTH)


@pytest.mark.parametrize("line", ["forget what we agreed on the lens", "drop the rule about the rim"])
def test_taking_back_is_no_mention(line):
    assert not D.mentions(line) and D.read(line).kind == D.UNDO


def test_the_list_is_still_the_list():
    assert D.read("show me everything we agreed on").kind == D.LIST


@pytest.mark.parametrize("line", ["render the final frame", "can you check the final merge node", "render the final range at half res"])
def test_the_last_one_of_something_settles_nothing(line):
    assert D.read(line).kind == ""


def test_final_still_settles():
    assert D.read("make the car matte, that's final").kind == D.BOTH
