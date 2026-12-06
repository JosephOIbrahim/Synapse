"""Recall against a fixed set of stored decisions and questions.

The set is the bar for the matcher in synapse.memory.store: a change to it
must leave every case as it is, or change the expected result here on
purpose. A wrong record is a worse answer than none, so many cases are
questions that must find nothing.
"""
import json
from pathlib import Path

import pytest

from synapse.memory import store

CASES = json.loads(
    (Path(__file__).parent / "fixtures" / "recall_cases_v1.json").read_text(encoding="utf-8"))["cases"]


@pytest.fixture
def notes(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "HOU_AVAILABLE", False)
    monkeypatch.setenv("SYNAPSE_MEMORY_BACKEND", "jsonl")
    # Without this the store reads, or creates, ~/.synapse/encryption.key.
    from cryptography.fernet import Fernet
    monkeypatch.setenv("SYNAPSE_ENCRYPTION_KEY", Fernet.generate_key().decode())
    return store.SynapseMemory(str(tmp_path))


@pytest.mark.parametrize("case", CASES, ids=[f"{i}:{c['question']}" for i, c in enumerate(CASES)])
def test_recall_finds_exactly_this(notes, case):
    names = {}
    for n, record in enumerate(case["records"]):
        made = notes.decision(record[0], record[1] if len(record) > 1 else "because")
        made.created_at = "2026-12-01T00:00:%02d" % n  # later in the list is newer
        names[made.id] = "R%d" % n
    assert [names[m.id] for m in notes.recall(case["question"])] == case["found"]


def test_the_set_is_not_empty_or_all_misses():
    assert len(CASES) >= 120
    assert sum(1 for c in CASES if c["found"]) >= 40
    assert sum(1 for c in CASES if not c["found"]) >= 30
