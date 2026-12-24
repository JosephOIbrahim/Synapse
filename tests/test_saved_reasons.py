"""Why-questions and the saved decisions (panel/saved_reasons.py). Replies are the local model's
own wordings from the 5.107 memory test."""
import json
from types import SimpleNamespace

import pytest

from synapse.panel import saved_reasons as sr

HIT = {"found": True, "count": 1, "matches": [{"id": "d1", "summary": "Seagulls removed", "content": "...", "date": "2026-11-10"}]}
MISS = {"found": False, "count": 0, "matches": [], "answer_rule": "No stored decision matches."}


@pytest.mark.parametrize("text,may,ours", [
    ("Why did we get rid of the birds?", True, True),
    ("Why aren\u2019t we doing the blur in the render?", True, True),
    ("What was the thinking behind the slow claw?", True, True),
    ("Did we already decide on a rim color?", True, True),
    ("How come the wires are all copies?", True, False),
    ("Why is the floor so shiny?", True, False),
    ("Why is my render black?", False, False),
    ("Why won't this light turn on?", False, False),
    ("Why is the merge not cooking?", False, False),
    ("Add a key light", False, False),
    ("", False, False),
    ("Why did we\n" + "x" * 300, False, False),
])
def test_which_questions_the_records_may_answer(text, may, ours):
    assert sr.question(text) == (may, ours)


def _worker(text, answer, small=True, tools=(sr.RECALL,), error=False):
    ran = []

    def run(call):
        ran.append(dict(call))
        return {"type": "tool_result", "tool_use_id": call["id"], "is_error": error,
                "content": answer if isinstance(answer, str) else json.dumps(answer)}
    return SimpleNamespace(_compact_inspect=small, _tools=[{"name": n} for n in tools], ran=ran,
                           _messages=[{"role": "user", "content": text}], _execute_tool_block=run)


def test_a_match_is_in_the_conversation_before_the_model_is_asked():
    w = _worker("Why is the floor so shiny?", HIT)
    sr.open_records(w)
    assert w.ran[0]["name"] == sr.RECALL and w.ran[0]["input"] == {"query": "Why is the floor so shiny?"}
    question, call, answer = w._messages
    assert call["content"][0]["id"] == answer["content"][0]["tool_use_id"]
    assert json.loads(answer["content"][0]["content"])["found"] is True and w._records_empty is False


def test_an_empty_look_is_told_only_for_a_choice_the_team_made():
    ours, scene = _worker("Why did we add a second key light?", MISS), _worker("Why is the floor so shiny?", MISS)
    sr.open_records(ours)
    sr.open_records(scene)
    assert len(ours._messages) == 3 and len(scene._messages) == 1
    assert ours._records_empty and scene._records_empty


@pytest.mark.parametrize("worker", [
    lambda: _worker("Add a key light", HIT),
    lambda: _worker("Why did we add it?", HIT, small=False),
    lambda: _worker("Why did we add it?", HIT, tools=("houdini_get_parm",)),
])
def test_other_requests_and_large_models_are_left_alone(worker):
    w = worker()
    sr.open_records(w)
    assert w.ran == [] and len(w._messages) == 1


@pytest.mark.parametrize("answer,error", [("not json", False), (HIT, True), ({"error": "no memory", "found": False}, False)])
def test_a_look_that_failed_claims_nothing(answer, error):
    w = _worker("Why did we add it?", answer, error=error)
    sr.open_records(w)
    assert len(w._messages) == 1 and w._records_empty is False


FOUND = ["I found the reason in the project records.", "I found the reason in the project notes.",
         "I found the reason in the project memory records, not the live scene.",
         "I found the reason in the scene's memory records.", "According to the project notes from November 9th, it is set to 0.05.",
         "The decision recorded on 2026-11-10 says the seagulls were removed."]
NONE = ["I found no matching decision in the records, and I also couldn't find any smoke nodes.",
        "I found no matching decision in our records about switching the denoiser.",
        "I found no matching decision about the monitor in memory.",
        "I found no recorded decision or reason for the fan's speed in the scene memory.",
        "I found no matching decision in my memory records about the battery pack being red.",
        "There is no stored reason for adding a second key light.", "There\u2019s no record of that choice here.",
        "I found no matching decision about shortening the opening shot."]
OTHER = ["If you remember the reason, I can record it now so we have it for next time.", "I'll look in the project records.",
         "Do you want me to check the saved decisions?", "The floor is shiny because its roughness is 0.1.",
         "I found the light in /stage.", "Common reasons for choosing half float EXRs include smaller files.",
         "Release notes list the change.", "I set the roughness to 0.4."]


@pytest.mark.parametrize("reply", FOUND + NONE)
def test_citing_records_nobody_opened_is_labeled(reply):
    assert sr.note(reply, [{"role": "user", "content": "Why?"}]) == sr.UNREAD_NOTE


@pytest.mark.parametrize("reply", OTHER)
def test_other_replies_are_left_alone(reply):
    assert sr.note(reply, []) == "" and sr.note(reply, [], True, False) == ""


def test_after_an_empty_look_only_a_made_up_reason_is_labeled():
    for reply in FOUND + ["I found the reason."]:
        assert sr.note(reply, [], True, False) == sr.EMPTY_NOTE
    for reply in NONE:
        assert sr.note(reply, [], True, False) == ""
    assert sr.note("I found the reason: the light is off.", [], True, True) == ""      # a call read the scene


def _asked(answer, name=sr.RECALL):
    return [{"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": name, "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": json.dumps(answer)}]}]


def test_a_record_that_was_shown_may_be_cited():
    assert sr.note(FOUND[0], _asked(HIT)) == ""
    assert sr.note(FOUND[0], _asked(dict(MISS, notes=[{"content": "n"}]))) == ""
    assert sr.note(FOUND[0], _asked({"notes": "all of them"}, "synapse_project_setup")) == ""
    assert sr.note(FOUND[0], _asked(MISS)) == sr.EMPTY_NOTE and sr.note(NONE[0], _asked(MISS)) == ""
    assert sr.note(FOUND[0], _asked({}, "houdini_get_parm")) == sr.UNREAD_NOTE
