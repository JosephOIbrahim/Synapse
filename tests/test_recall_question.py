"""Recall reads the day, the order and the shot in a question, and says which
decision is the newer one. Pure Python, JSONL store."""
from __future__ import annotations

import time
from datetime import date

import pytest

from synapse.memory import recall_question as rq, store
from synapse.memory.models import Memory, MemoryType
from synapse.session.tracker import SynapseBridge

WEDNESDAY = date(2026, 12, 23)

DECISIONS = [
    ("2026-10-05", "Smoke plume voxel size set to 0.08", "Quick turnaround for blocking."),
    ("2026-10-06", "sh110 uses a locked-off camera", "The matte painting only holds from one angle."),
    ("2026-10-07", "sh120 uses a crane move for its camera", "The reveal needs height."),
    ("2026-10-14", "Truck paint is matte olive", "Gloss picked up the sun too strongly."),
    ("2026-10-19", "Smoke plume voxel size lowered to 0.03", "The plume edge looked blocky in review."),
    ("2026-10-23", "Textures delivered as rat files", "They load faster than exr on the farm."),
    ("2026-10-26", "Rim light warmed to 4200K", "It has to match the sunset plate."),
    ("2026-11-02", "Sun angle dropped to 12 degrees", "Long shadows sell the late hour."),
]


@pytest.fixture
def memory(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "HOU_AVAILABLE", False)
    monkeypatch.setenv("SYNAPSE_MEMORY_BACKEND", "jsonl")
    from cryptography.fernet import Fernet
    monkeypatch.setenv("SYNAPSE_ENCRYPTION_KEY", Fernet.generate_key().decode())
    made = store.SynapseMemory(str(tmp_path))
    for day, decision, reason in DECISIONS:
        put(made, "**Decision:** %s\n**Reasoning:** %s" % (decision, reason), day)
    return made


def put(memory, content, day, kind=MemoryType.DECISION, source="ai"):
    record = Memory(content=content, memory_type=kind, source=source)
    record.created_at = day + "T15:00:00Z"
    memory.store.add(record)


def ask(memory, query):
    bridge = SynapseBridge.__new__(SynapseBridge)
    bridge._synapse = memory
    return bridge.handle_memory_recall({"query": query})


@pytest.mark.parametrize("text, first, last", [
    ("on 2026-10-14", date(2026, 10, 14), date(2026, 10, 14)),
    ("on October 14th", date(2026, 10, 14), date(2026, 10, 14)),
    ("on 14 Oct 2025", date(2025, 10, 14), date(2025, 10, 14)),
    ("on Dec 30", date(2025, 12, 30), date(2025, 12, 30)),        # not yet this year
    ("last Tuesday", date(2026, 12, 22), date(2026, 12, 22)),
    ("last Wednesday", date(2026, 12, 16), date(2026, 12, 16)),
    ("on Wednesday", WEDNESDAY, WEDNESDAY),
    ("yesterday", date(2026, 12, 22), date(2026, 12, 22)),
    ("last week", date(2026, 12, 14), date(2026, 12, 20)),
])
def test_a_day_is_read(text, first, last):
    assert rq.read("What did we decide %s?" % text, WEDNESDAY).days == (first, last)


@pytest.mark.parametrize("text", ["on 2026-13-40", "the last light"])
def test_what_is_not_a_day_is_not_read_as_one(text):
    assert rq.read(text, WEDNESDAY).days is None


@pytest.mark.parametrize("text, order", [
    ("What was it before we changed it?", rq.PREVIOUS), ("What was it before?", rq.PREVIOUS),
    ("Why is the blur before the merge?", None), ("What did we previously decide about fog?", None),
    ("What was the voxel size originally?", rq.OLDEST), ("What was our latest decision?", rq.NEWEST),
])
def test_the_order_asked_for(text, order):
    assert rq.read(text, WEDNESDAY).order == order


@pytest.mark.parametrize("question, first", [
    ("Why is the smoke voxel size so small?", "0.03"),
    ("What was the plume voxel size originally?", "0.08"),
    ("What was the smoke plume voxel size before we changed it?", "0.08"),
    ("Why is the camera locked off in shot 110?", "sh110"),
    ("What did we decide on 2026-10-14?", "olive"),
    ("What was the very first decision?", "0.08"),
    ("What was our latest decision?", "12 degrees"),
])
def test_the_decision_asked_for_comes_first(memory, question, first):
    assert first in memory.recall(question)[0].content


def test_two_subjects_bring_back_both(memory):
    got = memory.recall("What did we decide for the rim light and the sun angle?")
    assert "4200K" in got[0].content and "12 degrees" in got[1].content


@pytest.mark.parametrize("question", [
    "What did we decide for the explosion and the trees?",
    "Why is there fog in shot 130?", "Why is the moon so low?", "What did we decide on October 30, 2026?",
    "What did we decide?", "What was the original title font?",
])
def test_what_was_never_decided_is_still_not_found(memory, question):
    assert memory.recall(question) == []


def test_a_switch_outranks_the_decision_it_replaced_and_both_are_named(memory):
    put(memory, "**Decision:** Bottle shot uses a 50mm lens\n**Reasoning:** Client asked.", "2026-12-01")
    put(memory, "**Decision:** Switched the bottle shot to 85mm\n**Reasoning:** Distortion.", "2026-12-10")
    out = ask(memory, "bottle shot lens")
    assert "85mm" in out["matches"][0]["content"] and "50mm" in out["matches"][1]["content"]
    assert "dated 2026-12-01" in out["answer_rule"] and "newest" in out["answer_rule"]


def test_asked_for_the_older_one_the_answer_names_the_later_one(memory):
    out = ask(memory, "What was the plume voxel size originally?")
    assert "0.08" in out["matches"][0]["content"]
    assert "earlier decision" in out["answer_rule"] and "dated 2026-10-19" in out["answer_rule"]


def test_a_note_answers_as_a_note_and_never_as_a_decision(memory):
    put(memory, "The client prefers the wider crop on the poster", "2026-10-15", MemoryType.NOTE, "user")
    put(memory, "Cached poster crop test 4", "2026-10-15", MemoryType.NOTE, "auto")
    out = ask(memory, "Why is the poster crop wider?")
    assert out["found"] is False and out["matches"] == []
    assert [n["content"] for n in out["notes"]] == ["The client prefers the wider crop on the poster"]
    assert "not a recorded decision" in out["answer_rule"]


def test_a_question_with_no_subject_gets_no_notes(memory):
    put(memory, "Anything at all", "2026-10-30", MemoryType.NOTE, "user")
    assert "notes" not in ask(memory, "What did we decide on 2026-10-30?")


def test_the_day_is_the_artists_day(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("needs tzset")
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    try:
        assert rq.local_day("2026-12-24T01:30:00Z") == WEDNESDAY
    finally:
        monkeypatch.undo()
        time.tzset()
