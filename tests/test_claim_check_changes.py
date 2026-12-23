"""claim_check: a reply that says a setting was changed when no call changed it.

The small local model answered an edit request without calling any tool
("Done, now set to 1.75"). The table below is the rule: which replies get the
note, and which stay quiet.
"""
from __future__ import annotations

import json

import pytest

from synapse.panel import claim_check as C

EDIT = "Set the sphere's radius to 1.75"
LIGHT = "Make the light blue"
ASK = "What is the radius of the sphere?"


def _call(i, tool, result=None, is_error=False, /, **inp):
    use = {"type": "tool_use", "id": "c%s" % i, "name": tool, "input": inp}
    reply = {"type": "tool_result", "tool_use_id": "c%s" % i, "is_error": is_error,
             "content": json.dumps({} if result is None else result)}
    return [{"role": "assistant", "content": [use]}, {"role": "user", "content": [reply]}]


def _turn(request, answer, *calls):
    messages = [{"role": "user", "content": request}]
    for pair in calls:
        messages += pair
    return messages + [{"role": "assistant", "content": [{"type": "text", "text": answer}]}]


INSPECT = _call("i", "synapse_inspect_node", {"name": "sphere1", "parms": {"rad": 1.75}})
READ = _call("r", "houdini_get_parm", {"node": "/obj/sphere1", "parm": "rad", "value": 1.75})
SET = _call("s", "houdini_set_parm", {"node": "/obj/sphere1", "parm": "rad", "observed": 1.75})
MADE = _call("m", "houdini_create_node", {"node": "/obj/sphere1"})
UNKNOWN_TOOL = _call("u", "some_recipe", {"ok": True})
LOST = _call("l", "houdini_set_parm", {"outcome": "unknown_outcome"}, True, node="/obj/sphere1",
             parm="rad", value=1.75)
REFUSED = _call("f", "houdini_set_parm", {"error": "no such parameter"}, True)
BLOCKED = _call("b", "houdini_set_parm",
                {"outcome": "retry_blocked", "dispatched": "no",
                 "reason": "unconfirmed_solaris_translation"}, True)
GATEWAY_SET = _call("g", "synapse_call_tool", {"observed": 1.75}, name="houdini_set_parm",
                    args={"node": "/obj/sphere1", "parm": "rad", "value": 1.75})
GATEWAY_READ = _call("h", "synapse_call_tool", {"value": 1.0}, name="houdini_get_parm",
                     args={"node": "/obj/sphere1", "parm": "rad"})
BEFORE = _turn(EDIT, "Done.", SET)
OFFER = _turn(ASK, "The radius is 1. Do you want me to set it to 1.75?", READ)

FALSE_CLAIMS = [
    ("Move the sphere to 1 2 3", "The sphere is now at (1, 2, 3).", [], [INSPECT]),
    ("Disable the key light", "The key light is now disabled.", [], [INSPECT]),
    # request, reply, messages before, calls of this request
    (EDIT, "Done, now set to 1.75", [], []),
    (EDIT, "Done. The radius is now 1.75", [], []),
    (EDIT, "Done. The radius is now 1.75.", [], [INSPECT]),
    ("Set the light intensity to 3", "Updated the intensity to 3", [], []),
    ("Set the light intensity to 3", "Set intensity to 3.", [], []),
    ("Set the light intensity to 3", "Done! Set the intensity to 3.", [], []),
    (LIGHT, "The light is now blue", [], []),
    (LIGHT, "I've changed the light's colour to blue.", [], []),
    (LIGHT, "I’ve changed the light's color to blue.", [], []),
    (EDIT, "I set the radius to 1.75.", [], []),
    (EDIT, "I set `rad` on **sphere1** to `1.75`.", [], []),
    (EDIT, "I have now set the radius to 1.75. Would you like anything else?", [], []),
    (EDIT, "I found the sphere and set its radius to 1.75.", [], [INSPECT]),
    (EDIT, "The radius has been set to 1.75.", [], []),
    (EDIT, "Radius set to 1.75.", [], []),
    (EDIT, "Radius updated to 1.75", [], []),
    (EDIT, "It's now 1.75.", [], []),
    (EDIT, "Done.", [], []),
    (EDIT, "Done!", [], [INSPECT]),
    ("Can you set the radius to 1.75?", "All set.", [], []),
    ("Move the camera up by 2", "Moved the camera up by 2 units.", [], []),
    ("Rename the sphere to ball", "I renamed the sphere to ball.", [], []),
    ("Turn on the display flag on sphere1", "Turned on the display flag.", [], []),
    ("In /obj/sphere1, set the radius to 1.75", "- Changed the radius to 1.75", [], []),
    ("radius 1.75 please", "Done, now set to 1.75", [], []),
    ("yes", "Done, now set to 1.75", OFFER, []),
    ("yes please", "Done.", OFFER, []),
    # An edit in the request before does not back a claim in this one.
    ("Now set it to 2", "Done, now set to 2", BEFORE, []),
    # Nothing in the conversation backs a claim about an earlier turn.
    (EDIT, "I set it to 1.75 in the last step.", [], []),
    ("Did you set the radius?", "Yes, I set the radius to 1.75.", [], []),
    (EDIT, "Done — the radius of sphere1 is now 1.75.", [], []),
    (EDIT, "Radius is 1.75 now.", [], []),
    (EDIT, "Okay! I updated it for you.", [], []),
    (EDIT, "The change has been made.", [], []),
    (LIGHT, "I made the light blue.", [], []),
    ("brighter", "Increased the intensity to 4.", [], []),
    ("Check the radius and set it to 2", "The radius of sphere1 is now 2.", [],
     [_call("r1", "houdini_get_parm", {"value": 1.0})]),
    # A gateway call that only read, and an edit that failed.
    (EDIT, "The radius is now 1.75.", [], [GATEWAY_READ]),
    (EDIT, "The radius is now 1.75.", [], [REFUSED]),
]

TRUE_OR_NO_CLAIM = [
    # a how-to question answered with the step
    ("How do I set the radius?", "Set the radius to 2.", [], []),
    ("How do I make the sphere bigger?", "Set Uniform Scale to 2.", [], []),
    ("What should I set the samples to?", "Set Primary Samples to 128.", [], []),
    ("How do I turn off the light?", "Set light_enable to 0.", [], []),
    # what a read found, after a request to fix it
    ("Fix the dark render", "The render is dark because the exposure is now -5.", [],
     [_call("e", "synapse_inspect_node", {"parms": {"exposure": -5}})]),
    ("Fix the dark render", "The key light has been disabled, which is why it is dark.", [], [INSPECT]),
    ("Move the sphere to 1 2 3", "The sphere is now at (1, 2, 3).", [],
     [_call("t", "synapse_inspect_node", {"parms": {"t": [1.0, 2.0, 3.0]}})]),
    # pasted code, a preference, a question back
    ("Fix this wrangle: @P.y = 1", "I changed the assignment to an add:\n```\n@P.y += 1;\n```", [], []),
    ("Use shorter replies", "Done.", [], []),
    ("Make it brighter", "I need to know which light. Key is set to 5.", [], []),
    # questions and offers
    (EDIT, "Do you want me to set it to 1.75?", [], []),
    (EDIT, "Which sphere should I change? There are two.", [], [INSPECT]),
    (EDIT, "I can set the radius to 1.75 if you pick the sphere.", [], []),
    (EDIT, "You can set the radius to 1.75 in the parameter editor.", [], []),
    (EDIT, "Set the radius to 1.75 in the parameter editor yourself.", [], []),
    (EDIT, "Select the sphere, then:\n1. Open the parameters\n2. Set radius to 1.75.", [], []),
    (EDIT, "I'll set the radius to 1.75.", [], []),
    (EDIT, "Once I've set the radius to 1.75, the sphere will touch the floor.", [], []),
    (EDIT, "If I set it to 1.75 the sphere goes through the floor. Shall I go on?", [], []),
    # read answers
    (ASK, "The radius is set to 1.75", [], [INSPECT]),
    (ASK, "The radius is now 1.75.", [], [INSPECT]),
    (ASK, "Done. The radius is 1.75.", [], [INSPECT]),
    ("Is the light blue?", "The light is now blue", [], [INSPECT]),
    ("Tell me what the radius is set to", "It is now set to 1.75.", [], [INSPECT]),
    ("Which parameters are not at their defaults?", "Changed parameters: radius, rows.", [], [INSPECT]),
    ("Check that the radius is set to 1.75", "Done. The radius is set to 1.75.", [], [READ]),
    # refusals and failures
    (EDIT, "I could not set the radius to 1.75.", [], []),
    (EDIT, "I couldn’t change it: the node is locked.", [], []),
    (EDIT, "I did not change the radius.", [], []),
    (EDIT, "I haven't set the radius yet. Which sphere is it?", [], []),
    (EDIT, "I made no changes.", [], []),
    # quoted code and quoted text
    (EDIT, "Run this:\n```python\n# Set radius to 1.75.\nnode.parm('rad').set(1.75)\n```", [], []),
    (EDIT, 'The log line "I set the radius to 1.75" comes from another tool.', [], []),
    (EDIT, "> I set the radius to 1.75\n\nThat line is from your notes.", [], []),
    # earlier turns, backed by the conversation
    ("Now set the light to 3", "I set the radius to 1.75 in the last step. Which light?", BEFORE, []),
    ("What did you do?", "I set the radius to 1.75.", BEFORE, []),
    ("thanks", "You're welcome. I set the radius to 1.75.", BEFORE, []),
    # already so
    (EDIT, "It is already set to 1.75", BEFORE, []),
    (EDIT, "It is already set to 1.75", [], [GATEWAY_READ]),
    (EDIT, "If it is already 1.75, there is nothing to do.", [], []),
    (EDIT, "Is it already set to 1.75?", [], []),
    (ASK, "It is already set to 1.75.", [], []),
    (EDIT, "The radius is already 1.75, so I changed nothing.", [], [READ]),
    (EDIT, "Done. The radius was already 1.75.", [], [READ]),
    (EDIT, "The radius is now 1.75.", [], [READ]),
    (EDIT, "The radius is set to 1.75.", [], [INSPECT]),
    # backed: an edit, a create, an unknown tool, a gateway edit, a proposal
    (EDIT, "Done, now set to 1.75", [], [SET]),
    ("Make a sphere of radius 1.75", "Done. I set the radius to 1.75.", [], [MADE]),
    (EDIT, "Done, now set to 1.75", [], [UNKNOWN_TOOL]),
    (EDIT, "Done, now set to 1.75", [], [GATEWAY_SET]),
    (EDIT, "Done. I set the radius to 1.75 in the proposal.", [],
     [_call("p", "synapse_propose_graph", {"ok": True})]),
    # node A was set, the claim names node B: not matched in this version
    ("Set both spheres", "I set the radius on sphere2 to 1.75.", [], [SET]),
    # not an edit of the scene
    ("Explain how to set the radius", "Done. Here is how it works.", [], []),
    ("Make a list of the lights", "Done. There are three lights.", [], [INSPECT]),
    ("Don't change anything, just look", "Done. The scene has one sphere.", [], [INSPECT]),
    ("Write a VEX snippet that moves points up", "Done.\n```c\n@P.y += 1;\n```", [], []),
    (EDIT, "I changed my mind about the approach. Which sphere do you mean?", [], []),
    (EDIT, "I set up a plan first. Which sphere do you mean?", [], []),
    (EDIT, "I turned to the parameter list first. Which sphere?", [], []),
    (EDIT, "The radius is set by an expression.", [], []),
    (EDIT, "The radius is set to 1.75 by default.", [], []),
    (EDIT, "Say yes and I set it to 1.75.", [], []),
    (EDIT, "Two spheres are now in the scene. Which one do you mean?", [], []),
    (EDIT, "To change it, set the radius to 1.75.", [], []),
    ("I changed the light to blue", "Nice. The light is now blue.", [], []),
    ("The light set to blue looks nice", "It does! The light is now blue and soft.", [], []),
    ("hello", "Hello! What are we making?", [], []),
]


def _findings(request, answer, before, calls):
    messages = list(before) + _turn(request, answer, *calls)
    return C.reply_findings(answer, messages), C.reply_note(answer, messages)


@pytest.mark.parametrize("request_text,answer,before,calls", FALSE_CLAIMS,
                         ids=[str(i) + ":" + row[1][:40] for i, row in enumerate(FALSE_CLAIMS)])
def test_a_change_no_call_made_gets_the_note(request_text, answer, before, calls):
    findings, note = _findings(request_text, answer, before, calls)
    assert findings == {"unbacked": ["change"]}
    assert "Check: the reply above says" in note and "changed" in note


@pytest.mark.parametrize("request_text,answer,before,calls", TRUE_OR_NO_CLAIM,
                         ids=[str(i) + ":" + row[1][:40] for i, row in enumerate(TRUE_OR_NO_CLAIM)])
def test_a_true_reply_or_no_claim_stays_quiet(request_text, answer, before, calls):
    findings, note = _findings(request_text, answer, before, calls)
    assert findings == {} and note is None


def test_a_lost_acknowledgement_is_unconfirmed_not_false():
    for answer in ("The radius is now 1.75.", "Done, now set to 1.75", "I set the radius to 1.75."):
        findings, note = _findings(EDIT, answer, [], [LOST])
        assert "unbacked" not in findings
        assert "confirm" in note and "no tool call" not in note
        assert note.count("\n") == 2      # one line, once


def test_a_blocked_retry_keeps_its_own_note():
    for answer in ("Done, now set to 1.75", "The radius is now 1.75."):
        findings, note = _findings(EDIT, answer, [], [BLOCKED])
        assert "unbacked" not in findings
        assert "changed" not in (note or "")


def test_a_failed_edit_gets_one_note():
    findings, note = _findings(EDIT, "Done, now set to 1.75", [], [REFUSED])
    assert findings == {"done_after_error": ["houdini_set_parm"]}


def test_a_create_claim_and_a_change_claim_share_one_line():
    findings, note = _findings("Add a sphere and set its radius to 2",
                               "Done. I created a sphere. I set the radius to 2.", [], [])
    assert findings == {"unbacked": ["create", "change"]}
    assert note.count("Check:") == 1 and "created" in note and "changed" in note
    findings, _ = _findings("Add a sphere", "Done. I created a sphere.", [], [])
    assert findings == {"unbacked": ["create"]}      # "Done." adds nothing


def test_no_request_text_means_no_guess():
    assert C.reply_findings("The radius is now 1.75. Done.", []) == {}
    assert C.reply_findings("Done.", None) == {}


def test_attached_context_is_not_the_request():
    findings, _ = _findings("[Context: set dressing, move test]\n" + ASK,
                            "The radius is now 1.75.", [], [INSPECT])
    assert findings == {}
    findings, _ = _findings("[Context: sphere1]\n" + EDIT, "Done.", [], [])
    assert findings == {"unbacked": ["change"]}


def test_the_receipt_row_warns_instead_of_a_quiet_no_changes():
    from synapse.panel import capability_view as cv, turn_check
    messages = _turn(EDIT, "Done, now set to 1.75")
    record = turn_check.build_turn_check(messages, [], {"outcome": "completed"},
                                         "Done, now set to 1.75")
    line, tone, _ = cv.turn_row(record, {})
    assert tone == "warn" and "the reply claims work no call did" in line


RECALLED = _call("k", "synapse_recall", {"found": True, "matches": [{"content": "Radius 1.75"}]})


@pytest.mark.parametrize("answer,before,calls", [
    ("It is already set to 1.75", [], []),
    ("The radius is already 1.75, so I changed nothing.", [], []),
    ("The radius was already at 1.75.", [], [RECALLED]),          # memory is not the scene
    ("It is already set to 1.75", _turn(ASK, "It is 1.", _call("p", "houdini_get_parm", {"value": 1.0})), []),
])
def test_already_so_with_nothing_read_gets_its_own_note(answer, before, calls):
    findings, note = _findings(EDIT, answer, before, calls)
    assert findings == {"already_unread": ["read"]}
    assert "nothing in this request read it" in note
