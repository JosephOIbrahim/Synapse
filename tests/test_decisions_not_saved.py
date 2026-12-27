"""A decision that went to the model and wasn't saved: the artist is told, and one press saves it."""
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6.QtGui")        # the panel is Qt
from synapse.panel import claude_worker, decision_action, prompt_drive  # noqa: E402
from synapse.panel.claim_check import reply_findings  # noqa: E402
from synapse.panel.save_claims import NOTHING_SAVED, NOTHING_SAVED_YET  # noqa: E402
from synapse.prompts import decisions as D  # noqa: E402
from test_decisions_said import standing, studio  # noqa: E402,F401 -- fixture
from test_prompt_panel import panel  # noqa: E402,F401 -- fixture

MISSED = "deep water on the harbour is greenish grey"       # nothing in it says that it is settled


def worker(*typed, reply="Got it.", edits=(), calls=(), **more):
    messages = []
    for line in typed:
        messages += [{"role": "user", "content": line}, {"role": "assistant", "content": [{"type": "text", "text": reply}]}]
    for name, result in calls:
        messages[-1:-1] = [{"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": name, "input": {}}]},
                           {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": result}]}]
    return SimpleNamespace(_messages=messages, _turn_edits=list(edits), **{"_not_to_save": None, "_saved_by_panel": False, **more})


def after(w, reply):
    w._messages[-1]["content"][0]["text"] = reply
    ledger = {}
    note = claude_worker.ClaudeWorker._check_claimed_actions(w, [{"type": "text", "text": reply}], ledger)
    assert "claim_check_failed" not in ledger
    return note or "", w._save_offer


def test_a_promise_without_a_save_is_offered():
    note, line = after(worker(MISSED), "I'll remember that.")
    assert line == MISSED and NOTHING_SAVED_YET in note and NOTHING_SAVED not in note


def test_the_line_before_remember_that_is_the_one_to_save():
    assert after(worker(MISSED, "remember that"), "Noted.")[1] == MISSED


@pytest.mark.parametrize("typed", ["what did we decide about the key?", "set the key to 5.5", "which lens did we lock"])
def test_a_promise_about_a_question_or_an_order_gets_the_words_only(typed):
    note, line = after(worker(typed), "I'll remember that.")
    assert line == "" and NOTHING_SAVED in note


def test_without_a_promise_the_line_has_to_read_like_a_decision():
    assert D.might_settle("hero res is 4k, proxies 1k")
    assert after(worker("hero res is 4k, proxies 1k"), "Got it, 4k.")[1]
    assert after(worker("the render looks noisy in the corner"), "Got it.")[1] == ""


def test_an_order_that_can_be_a_rule_is_offered_when_nothing_ran():
    line = "render the crowd as its own pass so comp can grade them separately"
    assert after(worker(line), "Good to know.")[1] == line
    assert after(worker("render the crowd"), "Good to know.")[1] == ""


def test_a_line_too_weak_to_stop_the_work_is_offered_when_nothing_was_changed():
    line = "Key light from camera left on the whole diner sequence"
    assert not D.read(line).kind
    assert after(worker(line), "Good to know.")[1] == line
    assert after(worker(line, edits=[{"node": "/obj/geo1"}]), "Good to know.")[1] == ""


def test_nothing_is_offered_after_a_save_a_no_or_without_a_panel():
    assert after(worker(MISSED, calls=[("synapse_decide", '{"recorded": true}')]), "I've saved that.")[1] == ""
    assert after(worker(MISSED, _saved_by_panel=True), "I've saved that.")[1] == ""
    assert after(worker(MISSED, _not_to_save=MISSED), "I'll remember that.")[1] == ""
    alone = worker(MISSED)
    del alone._not_to_save
    note, line = after(alone, "I'll remember that.")
    assert line == "" and NOTHING_SAVED in note


@pytest.mark.parametrize("reply", ["Decision recorded: the camera is at 35mm.", "I've set the decision: the camera is at 35mm.", "Recorded that the camera stays at 35mm."])
def test_a_recorded_decision_is_a_claim_to_have_saved_and_no_edit(reply):
    assert reply_findings(reply, worker("the camera is at 35mm", reply=reply)._messages) == {"unsaved": ["unsaved"]}


def pressed_offer(studio, line=MISSED):
    links = []
    studio._chat.append_save_offer = lambda text, line: (studio.said.append(text), links.append(line))
    decision_action.offer(studio, line)
    assert standing(studio) == []
    return lambda: studio._on_keep_clicked(links[0])


def test_one_press_saves_the_artists_own_line_and_shows_it(studio):
    press = pressed_offer(studio, "greenish grey water on the harbour, the client hates tropical")
    assert "greenish grey water on the harbour, the client hates tropical" in studio.said[-1] and "Save it" in studio.said[-1]
    press()
    saved = standing(studio)[0]["decision"]
    assert saved == "Greenish grey water on the harbour, the client hates tropical"
    assert "**Decision saved**" in studio.said[-1] and "\u201c%s\u201d" % saved in studio.said[-1] and "forget that decision" in studio.said[-1]


def test_a_second_press_shows_the_same_decision(studio):
    press = pressed_offer(studio)
    press()
    press()
    assert len(standing(studio)) == 1 and studio.said[-1].startswith("**Already decided")


def test_what_the_link_saved_is_taken_back_like_any_other(studio):
    pressed_offer(studio)()
    studio._send("forget that decision")
    assert standing(studio) == []


def test_save_that_works_only_right_after_the_offer(studio):
    decision_action.offer(studio, MISSED)
    studio._send("save that")
    assert len(standing(studio)) == 1
    decision_action.offer(studio, "the sky is overcast")
    studio._send("why is my chair so dark?")
    studio._send("save that")
    assert len(standing(studio)) == 1


def test_an_offer_belongs_to_its_scene(studio, monkeypatch):
    decision_action.offer(studio, MISSED)
    monkeypatch.setattr(prompt_drive, "_hip", lambda: "/other/scene.hip")
    studio._on_keep_clicked(MISSED)
    assert standing(studio) == [] and studio.said[-1] == decision_action.NOT_NOW


def test_back_in_its_own_scene_the_offer_still_works(studio, monkeypatch):
    decision_action.offer(studio, MISSED)
    with monkeypatch.context() as other:
        other.setattr(prompt_drive, "_hip", lambda: "/other/scene.hip")
        decision_action.offer(studio, "the sky is overcast")
        studio._on_keep_clicked(MISSED)
        assert standing(studio) == []
    studio._on_keep_clicked(MISSED)
    assert len(standing(studio)) == 1


def test_no_press_while_a_task_runs(studio):
    decision_action.offer(studio, MISSED)
    studio._worker = SimpleNamespace(isRunning=lambda: True)
    studio._on_keep_clicked(MISSED)
    studio._worker = None
    assert standing(studio) == [] and "Still working" in studio.said[-1]


def test_yes_stays_the_answer_to_the_model(studio):
    decision_action.offer(studio, MISSED)
    studio._messages[:] = [{"role": "assistant", "content": "Want me to set it now?"}]
    studio._send("yes")
    assert standing(studio) == []


def test_the_link_in_the_chat_carries_the_line(panel):  # noqa: F811
    from synapse.panel.chat_display import ChatDisplay, QUrl
    from synapse.panel.message_formatter import format_save_link
    chat, got = ChatDisplay(), []
    chat.keep_clicked.connect(got.append)
    line = 'greenish "grey" <b>50%</b> \u00e9'
    chat.append_save_offer("Not saved.", line)
    assert "Save it" in chat.toPlainText()
    href = format_save_link(line, "Save it").split('"')[1]
    chat._on_anchor_clicked(QUrl(href))
    assert got == [line]
    chat._on_anchor_clicked(QUrl("synapse-keep:%%%"))
    assert got == [line]
