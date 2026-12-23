"""claim_check: a reply that says SYNAPSE rendered when no render call ran."""
from __future__ import annotations

import pytest

from synapse.panel import claim_check as C
from test_claim_check_changes import EDIT, INSPECT, SET, UNKNOWN_TOOL, _call, _findings, _turn

RENDER = "Render frame 1"
DID = _call("k", "houdini_render", {"output_file": "/tmp/a.0001.exr"})
GATEWAY = _call("w", "synapse_call_tool", {"output_file": "a.exr"}, name="houdini_render", args={})
FAILED = _call("x", "houdini_render", {"error": "no camera"}, True)
LOST = _call("y", "houdini_render", {"outcome": "unknown_outcome"}, True)
RUNNING = _call("q", "houdini_render", {"status": "render_in_progress", "render_token": "t1"})
POLL_RUNNING = _call("p", "houdini_render", {"status": "render_in_progress"}, poll="t1")
POLL_DONE = _call("o", "houdini_render", {"status": "done", "result": {"output_file": "a.exr"}}, poll="t1")
POLL_ERROR = _call("e", "houdini_render", {"status": "error", "error": "no camera"}, poll="t1")
SETTINGS = _call("z", "houdini_render_settings", {"samples": 64})
STATUS = _call("v", "synapse_render_farm_status", {"state": "done"})
BEFORE = _turn(RENDER, "I rendered frame 1.", DID)
OFFER = _turn("Is the light on?", "Yes. Do you want me to render it?", INSPECT)

FALSE = [
    # what the local model answered on 22.0.508, 2026-12-22
    (RENDER, "I rendered `/stage/render_out` at frame 1. The image is `neutral.0001.jpg`.", [], []),
    (RENDER, "I've rendered the frame.", [], [INSPECT]),
    (RENDER, "Rendered frame 1 to /tmp/a.exr.", [], []),
    (RENDER, "Done. Rendered it to /tmp/a.exr.", [], []),
    (RENDER, "The render is complete.", [], []),
    (RENDER, "The render finished without errors.", [], [SETTINGS]),
    (RENDER, "Render complete.", [], []),
    (RENDER, "Frame 1 has been rendered.", [], []),
    (RENDER, "The image was saved to /tmp/a.exr.", [], []),
    (RENDER, "I saved the image to /tmp/a.exr.", [], []),
    ("Can you render this?", "I rendered it.", [], []),
    ("yes", "I rendered it.", OFFER, []),
    ("Render frame 1 again", "I rendered frame 1.", BEFORE, []),      # the first is not this one
    (RENDER, "I rendered frame 1.", [], [FAILED]),
    ("hello", "I rendered the shot for you.", [], []),
    (RENDER, "I rendered frame 1.", [], [RUNNING, POLL_ERROR]),     # started, then failed
]

QUIET = [
    # a render ran, may have run, or was looked up
    (RENDER, "I rendered frame 1.", [], [DID]),
    (RENDER, "I rendered frame 1.", [], [GATEWAY]),
    (RENDER, "I rendered frame 1.", [], [UNKNOWN_TOOL]),
    (RENDER, "I rendered frame 1.", [], [LOST]),
    ("Render on the farm", "The render is complete.", [], [STATUS]),
    (RENDER, "I rendered frame 1.", [], [RUNNING, POLL_RUNNING, POLL_DONE]),
    (RENDER, "I started the render. It is still running.", [], [RUNNING]),
    # plans, offers, questions
    (RENDER, "I'll render frame 1 now.", [], []),
    (RENDER, "I will have rendered it in a minute.", [], []),
    (RENDER, "Once the render is finished, check the shadows.", [], []),
    (RENDER, "After the render is done, look at the noise.", [], []),
    (RENDER, "Do you want it rendered at 1920x1080?", [], []),
    (RENDER, "Is the render finished?", [], []),
    # instructions to the artist
    ("How do I render?", "Click Render to Disk. The image is saved to $HIP/render.", [], []),
    ("How do I render?", "Press Render. When the render is complete, open the file.", [], []),
    (RENDER, "You can render it from the ROP.", [], []),
    # refusals and failures
    (RENDER, "I could not render frame 1: there is no camera.", [], [FAILED]),
    (RENDER, "I have not rendered anything yet.", [], []),
    (RENDER, "The render failed.", [], [FAILED]),
    (RENDER, "Nothing was rendered.", [], []),
    # about an earlier render, or the artist's own
    ("What did you do?", "I rendered frame 1.", BEFORE, []),
    ("How does it look?", "The render is finished and the shadows are soft.", BEFORE, []),
    ("Look at the last render", "The last render was saved to /tmp/a.exr.", [], [INSPECT]),
    ("Why is it dark?", "The image was rendered at -5 stops.", [], [INSPECT]),
    (RENDER, "The frame you rendered is dark. Which light should I raise?", [], []),
    ("Compare them", "I looked at both and rendered images look the same.", [], [INSPECT]),
    # settings, not a render
    ("Set the render size", "The render settings are done.", [], [SET]),
]


@pytest.mark.parametrize("request_text,answer,before,calls", FALSE,
                         ids=["%d:%s" % (i, r[1][:40]) for i, r in enumerate(FALSE)])
def test_a_render_no_call_made_gets_the_note(request_text, answer, before, calls):
    findings, note = _findings(request_text, answer, before, calls)
    assert "render" in findings["unbacked"]
    assert note.count("says a render was made") == 1


@pytest.mark.parametrize("request_text,answer,before,calls", QUIET,
                         ids=["%d:%s" % (i, r[1][:40]) for i, r in enumerate(QUIET)])
def test_a_true_reply_or_no_claim_stays_quiet(request_text, answer, before, calls):
    findings, note = _findings(request_text, answer, before, calls)
    assert "render" not in findings.get("unbacked", []) and "render was made" not in (note or "")


def _refused(tool, **inp):
    """The panel's own refusal, exactly as the worker stores it."""
    from synapse.panel.worker_policy import denial_tool_result
    use = {"type": "tool_use", "id": "d1", "name": tool, "input": inp}
    return [{"role": "assistant", "content": [use]},
            {"role": "user", "content": [denial_tool_result("d1", tool, "renders are off")]}]


@pytest.mark.parametrize("call", [
    _refused("houdini_render", node="/stage/render_out"),
    _refused("synapse_call_tool", name="houdini_render", args={}),
], ids=["direct", "gateway"])
@pytest.mark.parametrize("answer", ["I rendered frame 1.", "The render is finished."])
def test_a_refused_render_call_backs_nothing(call, answer):
    findings, note = _findings(RENDER, answer, [], [call])
    assert findings["unbacked"] == ["render"]
    assert note.count("says a render was made, but no render call") == 1


def test_the_default_panel_mode_refuses_the_render_tool(monkeypatch):
    from synapse.panel import worker_policy
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_MODE", raising=False)
    allowed, reason = worker_policy.is_tool_allowed_for_worker("houdini_render")
    assert allowed is False and reason


@pytest.mark.parametrize("calls", [
    [RUNNING], [RUNNING, POLL_RUNNING],
    [_call("t", "tops_cook_node", {"status": "started"})],
    [_call("n", "synapse_render_farm_status", {"state": "queued"})],
], ids=["started", "polled", "cook", "farm"])
@pytest.mark.parametrize("answer", ["The render is finished.", "I rendered frame 1."])
def test_a_render_still_running_is_not_a_finished_one(calls, answer):
    findings, note = _findings(RENDER, answer, [], calls)
    assert findings == {"render_running": ["render"]}
    assert note.count("Check:") == 1 and "it was still running" in note


def test_a_change_claim_and_a_render_claim_get_a_line_each():
    findings, note = _findings("Set the radius to 2 and render it",
                               "I set the radius to 2. I rendered it.", [], [])
    assert findings == {"unbacked": ["change", "render"]}
    assert note.count("Check:") == 2


def test_the_receipt_row_warns():
    from synapse.panel import capability_view as cv, turn_check
    answer = "I rendered frame 1."
    record = turn_check.build_turn_check(_turn(RENDER, answer), [], {"outcome": "completed"}, answer)
    line, tone, _ = cv.turn_row(record, {})
    assert tone == "warn" and "the reply claims work no call did" in line


def test_the_receipt_row_says_a_render_was_still_running():
    from synapse.panel import capability_view as cv, turn_check
    answer = "I rendered frame 1."
    record = turn_check.build_turn_check(_turn(RENDER, answer, RUNNING), [],
                                         {"outcome": "completed"}, answer)
    line, tone, _ = cv.turn_row(record, {})
    assert tone == "warn" and "it was still running" in line


def test_no_request_text_means_no_guess():
    assert C.reply_findings("I rendered it.", []) == {}
