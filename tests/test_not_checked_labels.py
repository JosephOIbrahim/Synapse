"""A reply nobody could check says so (panel/unread_facts.py, claude_worker)."""
from unittest.mock import MagicMock

import pytest

from synapse.panel.unread_facts import UNREAD_NOTE, states_unread_facts
from test_worker_tool_policy import claude_worker_module  # noqa: F401

SCENE = "Current network: /stage; Selected: /stage/key; Frame: 12"


@pytest.mark.parametrize("reply", [
    "/stage/key has an intensity of 3.",
    "The intensity on `/stage/key` is 3.",
    "**/obj/geo1** contains a sphere and a null.",
    "Your scene has two lights and a camera.",
    "There are three lights in your scene.",
    "Sure. /stage/rim is wired into /stage/merge1.",
    "/stage/key is at frame 12 with exposure 4.",
    "The light in /stage/key is red.",
    "The current color of /stage/key is red.",
    "I don't see anything wrong with `/obj/props/normal1` right now.",
    "There are no errors on /stage/key.",
    "/stage/key looks fine to me.",
])
def test_a_scene_fact_is_found(reply):
    assert states_unread_facts(reply, SCENE)


@pytest.mark.parametrize("reply", [
    "", "Hello! What are you working on?",
    "A dome light is an environment light that surrounds the scene.",
    "In Solaris, /stage is the LOP network.",
    "You are in /stage with /stage/key selected.",
    "Select /stage/key and raise its intensity.",
    "1. Set /stage/key to 3.",
    "If /stage/key is too bright, lower the exposure.",
    "Is /stage/key the light you mean?",
    "I have to look at /stage/key first.",
    "Do you want me to change /stage/key?",
    "A sphere in /obj would be a SOP; for example /obj/geo1 is a geometry container.",
    "```\nhou.node('/stage/key') is None\n```",
    "Karma has two engines, CPU and XPU.",
    "Your scene has /stage/key selected.",
    "The node is the render node (e.g., /stage/render1) at the end of the chain.",
    "This setup is a common three-point rig.",
    "I don't see anything wrong with that plan.",
    "Set /obj/geo1/tx to 3 and nothing else in the file.",
    "If there are no errors on /stage/key, render it.",
])
def test_help_and_small_talk_are_left_alone(reply):
    assert not states_unread_facts(reply, SCENE)


def _check(cw, text, *calls):
    worker, ledger = MagicMock(), {}
    worker._CLAIM_CHECK_FAILED = cw.ClaudeWorker._CLAIM_CHECK_FAILED
    worker._system, worker._scene_note = "", SCENE
    worker._messages = [{"role": "user", "content": "How bright is the key?"}]
    for i, name in enumerate(calls):
        worker._messages += [
            {"role": "assistant", "content": [{"type": "tool_use", "id": str(i), "name": name, "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": str(i), "content": "{}"}]}]
    note = cw.ClaudeWorker._check_claimed_actions(worker, [{"type": "text", "text": text}], ledger)
    return note, ledger


def test_the_label_is_shown_only_when_no_tool_ran(claude_worker_module):  # noqa: F811
    fact = "/stage/key has an intensity of 3."
    assert _check(claude_worker_module, fact) == (UNREAD_NOTE, {"unread_facts": True})
    assert _check(claude_worker_module, fact, "synapse_inspect_node") == (None, {})


def test_a_crashed_check_says_so(claude_worker_module, monkeypatch):  # noqa: F811
    from synapse.panel import claim_check

    def crash(*_a):
        raise ValueError("bad result")
    monkeypatch.setattr(claim_check, "reply_findings", crash)
    note, ledger = _check(claude_worker_module, "Done.")
    assert note == claude_worker_module.ClaudeWorker._CLAIM_CHECK_FAILED and "Not checked" in note
    assert ledger == {"claim_check_failed": True}
