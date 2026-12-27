"""A setting that follows a control keeps doing so unless the artist asks for the link to go.

"replace" used to clear the expression in one call, and the small model sends "replace" as soon
as a plain write is refused. No SYNAPSE tool writes an expression back."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from synapse.core import request_scope
from synapse.panel import link_words
from synapse.server import parm_authored, parm_write
from synapse.server.parm_authored import ParmWriteRefused, author_parm_write

from test_parm_write_truth import _Linked, _Parm


def follower(text='ch("../rig/lift")*2', controls=("lift",)):
    rig = {"../rig/" + n: _Parm(1.5, name=n) for n in controls}
    parm = _Linked(text, 3.0, name="ty")
    parm.node = lambda: SimpleNamespace(path=lambda: "/obj/arm", parm=rig.get)
    return parm


def test_replace_leaves_the_link_and_names_the_control():
    ty = follower()
    with pytest.raises(ParmWriteRefused) as refused:
        author_parm_write([ty], [5.0], "replace", keep_links=True)
    said = str(refused.value)
    assert refused.value.code == "parm.link_stays" and not ty.writes and ty.keyframes()
    # What a small model is sent of an error ends at 300 characters.
    assert "set /obj/light1/lift instead" in said[:300] and "now 1.5" in said[:300] and "ask the artist" in said[:300]


def test_the_plain_write_says_the_same():
    with pytest.raises(ParmWriteRefused) as refused:
        author_parm_write([follower()], [5.0])
    assert "set /obj/light1/lift instead" in str(refused.value)[:300]


def test_two_controls_are_not_chosen_between():
    text = 'ch("../rig/lift") + ch("../rig/drop")'
    with pytest.raises(ParmWriteRefused) as refused:
        author_parm_write([follower(text, ("lift", "drop"))], [5.0], "replace", keep_links=True)
    assert "instead" not in str(refused.value) and text in str(refused.value)


def test_keys_still_go_with_replace():
    keyed = _Parm(2.0, keys=((1.0, 2.0), (24.0, 9.0)), name="ty")
    author_parm_write([keyed], [5.0], "replace", keep_links=True)
    assert keyed.eval() == 5.0


def test_one_linked_part_of_a_vector_stops_all_of_it():
    parts = [_Parm(1.0, name="tx"), follower(), _Parm(0.0, name="tz")]
    with pytest.raises(ParmWriteRefused):
        author_parm_write(parts, [2.0, 5.0, 0.0], "replace", keep_links=True)
    assert parts[0].eval() == 1.0


def test_who_is_held_to_it():
    from synapse.mcp._tool_registry import TOOL_DEFS
    assert not parm_write.links_stay({"node": "/obj/arm"})                  # a call from outside the panel
    scope = request_scope.begin("test")
    try:
        sent = request_scope.dispatch_input("houdini_set_parm", {"node": "/obj/arm"}, scope)
        build = next(d[2] for d in TOOL_DEFS if d[0] == "houdini_set_parm")
        assert not parm_write.links_stay(build(sent))
        scope.links_may_go = False
        assert parm_write.links_stay(build(sent))
    finally:
        request_scope.end(scope)
    assert parm_write.links_stay(build(sent))                               # the request has ended


@pytest.mark.parametrize("text", [
    "Break the link on the left post and set it to 4.",
    "Remove the expression from sizey and make it 2",
    "Unlink ty and put 5 there.",
    "Set tx to 3, it no longer needs to follow the rig",
    "hardcode the height to 3",
    "Replace the expression on ty with 5",
    "make the second one independent, 4 units tall",
    "delete the channel reference on ty then set 2",
])
def test_words_that_ask_for_it(text):
    assert link_words.may_go(text)


@pytest.mark.parametrize("text", [
    "Make the left post 4 units tall.",
    "Set ty on arm to 5.",
    "Can you raise the shelf a little?",
    "Make it taller but don't break the link",
    "Set sizey to 3 without breaking the expression.",
    "Make the wall 4 high and keep everything linked",
    "yes",
    "Change the width to 2, please.",
    "",
])
def test_words_that_do_not(text):
    assert not link_words.may_go(text)


def test_a_yes_counts_for_the_question_before_it():
    asked = "ty follows /obj/rig/lift. Should I remove the link and set 5 there?"
    assert link_words.may_go("yes please", asked)
    assert not link_words.may_go("yes please", "ty follows /obj/rig/lift. Should I set lift to 2.5?")
    assert not link_words.may_go("yes, but don't break the link", asked)
    assert not link_words.may_go("make it 5", asked)


@pytest.mark.parametrize("request_, before, may", [
    ("Make the arm sit at 5.", "", False),
    ("Break the link and set ty to 5.", "", True),
    ("yes", "Should I break the link on ty and set 5?", True),
])
def test_the_panel_reads_it_from_the_request(monkeypatch, request_, before, may):
    pytest.importorskip("PySide6")
    from unittest.mock import MagicMock
    from synapse.panel import claude_worker as cw
    call = {"node": "/obj/arm", "parm": "ty", "value": 5, "mode": "replace"}
    worker = cw.ClaudeWorker(messages=[
        {"role": "user", "content": "hello"}, {"role": "assistant", "content": before or "Hi."},
        {"role": "user", "content": request_}, {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t1", "name": "houdini_set_parm", "input": call}]}],
        enforce_worker_policy=False)
    worker.tool_status = MagicMock()
    worker._request_scope = request_scope.begin("test")
    seen = []
    monkeypatch.setattr(cw, "try_mcp_tool_call", lambda name, given: seen.append(
        parm_write.links_stay(given)) or {"content": [{"type": "text", "text": "{}"}]})
    try:
        worker._execute_tool_block({"id": "t1", "name": "houdini_set_parm", "input": call})
    finally:
        request_scope.end(worker._request_scope)
    assert seen == [not may]
