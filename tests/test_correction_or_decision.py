"""A line right after an edit: a correction to carry out, a decision to save, or a question about the edit.

The lines in data/decisions were written by people who hadn't seen the code. All of them have
been used for repairs, so the counts here hold what was reached. They are no measure of new lines.
"""
import json
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtGui")        # the panel is Qt
from synapse.panel import decision_action, saved_reasons  # noqa: E402
from synapse.prompts import decision_questions as Q  # noqa: E402
from synapse.prompts import decisions as D  # noqa: E402
from test_decisions_not_saved import after, worker  # noqa: E402
from test_decisions_said import standing, studio  # noqa: E402,F401 -- fixture
from test_prompt_panel import NO_MODEL, panel  # noqa: E402,F401 -- fixture
from test_saved_reasons import HIT, MISS, _worker  # noqa: E402

DATA = Path(__file__).resolve().parent / "data/decisions"
ROWS = [row for row in json.loads((DATA / "lines.json").read_text(encoding="utf-8")) if row["set"] in "6789"]
WHYS = [json.loads(row) for row in (DATA / "why_after_edit.jsonl").read_text(encoding="utf-8").splitlines()]
EDIT = {"op": "set_parm", "node": "/stage/key", "parm": "exposure", "value": 3}
CORRECTIONS = ["no, i meant the rim, not the key", "not that one, the other camera", "you changed the wrong one, it's the bounce card at 0.5",
               "the fill, not the key", "roughness, not color", "it's the left one, not the right one", "sorry, i meant 3 not 0.3"]


# -- a correction ----------------------------------------------------------------------------

@pytest.mark.parametrize("line", CORRECTIONS)
def test_a_correction_goes_to_work_without_a_question(studio, line):
    studio._last_edits = [EDIT]
    studio._send(line)
    assert not any("could be a decision" in said for said in studio.said) and standing(studio) == []


def test_the_same_words_without_an_edit_before_them_are_still_asked_about():
    line = "karma is the renderer, not mantra"
    assert D.read(line).kind == D.SAVE and D.read(line, after_edit=True).kind == ""


@pytest.mark.parametrize("line", ["no, 65mm, and that's the lens for the whole sequence", "not the fill, the rim. and it stays at 2 from now on"])
def test_a_correction_that_is_to_stay_is_saved_and_carried_out(line):
    assert D.read(line, after_edit=True) == D.Said(D.BOTH)


def test_a_correction_is_not_offered_for_saving_under_the_reply():
    assert after(worker("no, i meant the rim, not the key", _earlier_edits=[EDIT]), "I'll remember that.")[1] == ""


# -- a plain statement -----------------------------------------------------------------------

@pytest.mark.parametrize("line", ["the fill is staying at 0.3", "we're leaving the fill at 0.3", "the rim is good at 2, leave it there",
                                  "i want the fill to stay at 0.3", "40mm is the lens for this shot", "180 degree shutter is the house standard"])
def test_a_value_that_stays_is_saved(studio, line):
    studio._send(line)
    assert len(standing(studio)) == 1


@pytest.mark.parametrize("line", ["the dome stays black in the viewport no matter what i pick", "names in here are a mess, box1 box2 everywhere",
                                  "the camera is locked off in the plate", "i want the fog to stay low in the valley", "keep it at 2 for this test"])
def test_a_complaint_a_wish_and_a_fact_are_not_saved(line):
    said = D.read(line)
    assert not (said.kind in (D.SAVE, D.BOTH) and said.sure)


def test_the_outside_lines_read_as_well_as_they_did():
    got = {}
    for row in ROWS:
        said = D.read(row["text"], after_edit=bool(row.get("after_edit")))
        saved = said.kind in (D.SAVE, D.BOTH)
        got.setdefault((row["label"]), []).append("" if not saved else "saved" if said.sure else "asked")
    assert got["NOT"].count("saved") <= 3 and got["NOT"].count("asked") <= 4        # of 420
    assert got["SAVE"].count("saved") >= 200 and got["SAVE"].count("") <= 24        # of 250


# -- a question about the edit ---------------------------------------------------------------

@pytest.mark.parametrize("line", ["why did you do that", "why that value?", "why 3 and not 4?", "you moved the camera, why?"])
def test_why_did_you_do_that_opens_no_records(studio, line):
    studio._last_edits = [EDIT]
    assert decision_action.take(studio, line) is None and studio._asks_own_edit == Q.SURE
    assert "/stage/key exposure to 3" in decision_action.context(studio)[0]
    w = _worker(line, HIT)
    decision_action.bind(studio, w)
    saved_reasons.open_records(w)
    assert w.ran == [] and len(w._messages) == 1


def test_a_why_that_could_be_either_gets_a_record_that_fits_and_no_empty_look(studio):
    studio._last_edits = [EDIT]
    line = "why is the key at 3"
    decision_action.take(studio, line)
    assert studio._asks_own_edit == Q.MAYBE
    sent = "[Context: %s]\n%s" % (decision_action.context(studio)[0], line)
    for answer, messages in ((HIT, 3), (MISS, 1)):
        w = _worker(sent, answer)
        w._asks_own_edit = Q.MAYBE
        saved_reasons.open_records(w)
        assert w.ran[0]["input"] == {"query": line} and len(w._messages) == messages


@pytest.mark.parametrize("line", ["why did we go with 3?", "why did the client want 3?"])
def test_a_why_about_the_team_is_for_the_records(studio, line):
    studio._last_edits = [EDIT]
    assert Q.own_edit(line) == ""
    decision_action.take(studio, line)
    assert not studio._asks_own_edit


def test_without_an_edit_nothing_changes(studio):
    studio._last_edits = []
    decision_action.take(studio, "why did you do that")
    assert not studio._asks_own_edit


def test_the_outside_whys():
    own = [Q.own_edit(r["line"]) for r in WHYS if r["about"] == "own"]
    other = [Q.own_edit(r["line"]) for r in WHYS if r["about"] == "other"]
    assert own.count("") <= 6 and other.count(Q.SURE) <= 2                          # of 70 and 70


# -- the note under an answer that is right --------------------------------------------------

CITED = "According to the project records, the key stays at 5.5."


@pytest.fixture
def known(monkeypatch):
    def have(*rows):
        monkeypatch.setattr(decision_action, "_asked", lambda call: {"decisions": [
            {"decision": d, "reasoning": why, "guards": [], "decided_by": ""} for d, why in rows]})
    return have


@pytest.mark.parametrize("note", [saved_reasons.EMPTY_NOTE, saved_reasons.UNREAD_NOTE])
def test_no_note_contradicts_a_decision_that_stands(known, note):
    known(("The key stays at 5.5", ""))
    assert saved_reasons.beside(note, CITED) == ""


def test_another_value_or_no_decision_keeps_the_note(known):
    known(("The key stays at 4", ""))
    assert saved_reasons.beside(saved_reasons.EMPTY_NOTE, CITED) == saved_reasons.EMPTY_NOTE
    known()
    assert saved_reasons.beside(saved_reasons.EMPTY_NOTE, CITED) == saved_reasons.EMPTY_NOTE


def test_a_made_up_reason_beside_a_real_decision_is_still_labeled(known):
    made_up = CITED[:-1] + " because the plate was shot at dusk."
    known(("The key stays at 5.5", ""))
    assert saved_reasons.beside(saved_reasons.EMPTY_NOTE, made_up) == saved_reasons.NO_REASON_NOTE
    known(("The key stays at 5.5", "it clips the hair above that"))
    assert "it clips the hair above that" in saved_reasons.beside(saved_reasons.EMPTY_NOTE, made_up)
    assert saved_reasons.beside(saved_reasons.EMPTY_NOTE, CITED[:-1] + " because it clips the hair above that.") == ""


def test_a_reply_without_a_note_reads_no_store(monkeypatch):
    monkeypatch.setattr(decision_action, "_asked", lambda call: pytest.fail("the store was read"))
    assert saved_reasons.beside("", CITED) == ""
