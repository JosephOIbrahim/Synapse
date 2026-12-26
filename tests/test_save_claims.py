"""A reply that says something was saved, with no save behind it (panel/save_claims.py)."""
from __future__ import annotations

import json

import pytest

from synapse.panel import claim_check as C
from synapse.panel import save_claims as S

CLAIMS = [
    "Got it, I've saved that: the camera stays at 35mm.",
    "Noted. I'll keep the key under 6 from here on.",
    "I've recorded the colour space choice for this show.",
    "That's on the decisions list now.",
    "Done \u2014 logged as a standing rule for every shot.",
    "I'll remember that for the rest of the project.",
    "Your call about the dome light has been stored. Anything else?",
    "Okay, locking that in: fps is 24.",
    "I also wrote down that this is the level for all interiors.",
    "Added to the project's decisions.",
    "It's in memory, so I won't suggest it again.",
    "Consider it noted.",
    "The approval is now on record.",
    "I have committed the frame range 1001-1120 to the show notes.",
    "We've put that on file.",
    "I won't forget that you dislike lens flares.",
    "It'll be remembered the next time you open this shot.",
    "Lens choice locked in.",
    "The note's saved.",
    "Got that recorded.",
    "I'll make sure to remember it.",
    "Right, that rule is now in the books.",
    "No problem, saved for the whole show.",
    "I changed the key to 4 and noted why.",
]

NOT_CLAIMS = [
    "Would you like me to save that as a standing decision?",
    "I can record that for the show if you want.",
    "If you say it as a decision, I'll save it.",
    "I wasn't able to save that decision.",
    "Nothing has been recorded yet.",
    "I can't store decisions from here, sorry.",
    "I saved the hip file to $HIP/shots/sh040_v003.hip.",
    "The pyro cache was saved to $HIP/cache.",
    "The render finished and the EXR was saved in your render folder.",
    "I've saved the light rig as a preset called key_rim_fill.",
    "I stored the velocity attribute on the points.",
    "We saved the 35mm decision earlier, so I left the camera alone.",
    "That was recorded last week: finals are 2048x858.",
    "According to the decision noted earlier, the dome stays off.",
    "You asked me to remember the lens.",
    "The recorded decision says the dome stays off.",
    "This saved about 2 GB of memory.",
    "The key light's parameters are locked in place.",
    "I logged in to check.",
    "> Saved: the camera stays at 35mm.",
    "The roughness is set to 0.3.",
]


@pytest.mark.parametrize("reply", CLAIMS)
def test_a_claim_is_read(reply):
    assert S.claims_save(reply)


@pytest.mark.parametrize("reply", NOT_CLAIMS)
def test_other_words_are_not_a_claim(reply):
    assert not S.claims_save(reply)


def _turn(name=None, result=None, is_error=False, inp=None):
    messages = [{"role": "user", "content": "keep the camera at 35mm"}]
    if name:
        messages += [
            {"role": "assistant", "content": [{"type": "tool_use", "id": "c1", "name": name,
                                               "input": inp or {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1",
                                          "content": json.dumps(result or {}), "is_error": is_error}]}]
    return messages


REPLY = "Noted, I've saved that."


def test_no_call_is_flagged_with_the_plain_line():
    assert C.reply_findings(REPLY, _turn()) == {"unsaved": ["unsaved"]}
    assert C.reply_note(REPLY, _turn()) == "\n\n" + S.NOTHING_SAVED


@pytest.mark.parametrize("name", sorted(S.SAVING_TOOLS))
def test_a_save_that_ran_is_quiet_and_one_that_failed_is_not(name):
    assert C.reply_findings(REPLY, _turn(name, {"recorded": True})) == {}
    assert C.reply_findings(REPLY, _turn(name, {"error": "disk"}, True))["unsaved"] == ["unsaved"]


def test_a_save_through_the_gateway_counts():
    messages = _turn("synapse_call_tool", {"recorded": True},
                     inp={"name": "synapse_decide", "arguments": {"decision": "35mm"}})
    assert C.reply_findings(REPLY, messages) == {}


def test_a_lost_answer_is_not_confirmed():
    messages = _turn("synapse_decide", {"outcome": "unknown_outcome"}, True)
    assert C.reply_note(REPLY, messages).strip() == S.NOT_CONFIRMED


def test_the_light_rule_counts_only_when_stored():
    for stored in (True, False):
        messages = _turn("synapse_light_by_role", {"status": "built", "decision": {"recorded": stored}})
        assert ("unsaved" in C.reply_findings("The rule is saved.", messages)) is not stored


def test_the_panel_saved_it_first():
    assert C.reply_findings(REPLY, _turn(), saved_by_panel=True) == {}
    assert C.reply_note(REPLY, _turn(), saved_by_panel=True) is None


def test_added_to_memory_is_not_read_as_a_new_node():
    assert C.reply_findings("I added it to memory.", _turn()) == {"unsaved": ["unsaved"]}


@pytest.mark.parametrize("by_panel", [False, True])
def test_the_worker_shows_the_line_and_keeps_the_no_edit_line(by_panel):
    from unittest.mock import MagicMock

    from synapse.panel import claude_worker as cw
    from synapse.panel.truth_gate import NO_EDIT_RAN

    worker = MagicMock()
    worker._system = worker._scene_note = ""
    worker._saved_by_panel = by_panel
    worker._records_empty = None
    worker._messages = [{"role": "user", "content": "set the key to 4"}]
    note = cw.ClaudeWorker._check_claimed_actions(worker, [{"type": "text", "text": "I'll remember that."}], {})
    assert (S.NOTHING_SAVED in (note or "")) is not by_panel
    if NO_EDIT_RAN.strip() in (note or "") and not by_panel:
        assert note.index(S.NOTHING_SAVED) < note.index(NO_EDIT_RAN.strip())
