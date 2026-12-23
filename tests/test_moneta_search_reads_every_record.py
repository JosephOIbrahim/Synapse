"""Text search on the Moneta store must not lose a record to its age.

Moneta's own query ranks by similarity times a utility that halves every few
hours. While search only scored Moneta's top 50, an older note or a saved render
fix dropped out as soon as enough other records were stored. The JSONL store
always found it. These tests hold the two stores to the same answer.
"""
import sys
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from synapse.memory import moneta_runtime as mr
from synapse.memory.embedding import HashEmbedder
from synapse.memory.models import Memory, MemoryQuery, MemoryType
from synapse.memory.store import MemoryStore
from synapse.server.render_diagnostics import query_known_fixes

pytestmark = pytest.mark.skipif(
    not mr.moneta_available(), reason=f"Moneta not importable: {mr.import_error()}")

_NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
_DECISIONS = 120


def _stamp(hours_ago):
    return (_NOW - timedelta(hours=hours_ago)).isoformat()


def _records():
    """Three days old: one render fix and one note. After them, many decisions
    that share words with both."""
    old = [
        Memory(content="Render fix for fireflies: raised the pixel samples and it cleared",
               memory_type=MemoryType.FEEDBACK, tags=["render_fix", "success", "fireflies"],
               created_at=_stamp(72)),
        Memory(content="The gravel scatter was too heavy for the lookdev machine",
               memory_type=MemoryType.NOTE, created_at=_stamp(72)),
    ]
    new = [
        Memory(content=f"Render the gravel shot {i} for review with the lookdev light",
               memory_type=MemoryType.DECISION, created_at=_stamp(1))
        for i in range(_DECISIONS)
    ]
    return old, new


@pytest.fixture
def stores(tmp_path):
    from synapse.memory.moneta_store import MonetaBackedStore

    moneta = MonetaBackedStore.from_storage_dir(
        tmp_path / "moneta", HashEmbedder(dim=64), dual_write_jsonl=False)
    jsonl = MemoryStore(tmp_path / "jsonl")
    old, new = _records()
    for memory in old + new:
        moneta.add(memory)
        jsonl.add(memory)
    ecs = moneta._handle.ecs
    old_ids = {m.id for m in old}
    # Age the two old records the way the clock would.
    for row in list(ecs.iter_rows()):
        if Memory.from_json(row.payload).id in old_ids:
            ecs.remove(row.entity_id)
            ecs.hydrate_row(replace(row, utility=0.0001, last_evaluated=time.time()))
    yield moneta, jsonl, old
    moneta.close()


def _ids(store, **kwargs):
    return [hit.memory.id for hit in store.search(MemoryQuery(**kwargs))]


def test_an_old_note_is_found_among_many_newer_decisions(stores):
    moneta, jsonl, (_, note) = stores
    query = dict(text="gravel scatter heavy", limit=5)
    assert _ids(moneta, **query)[0] == note.id
    assert _ids(moneta, **query) == _ids(jsonl, **query)


def test_a_saved_render_fix_is_found_among_many_newer_decisions(stores):
    moneta, _, (fix, _) = stores

    class Memory_:
        store = moneta

    found = query_known_fixes(Memory_, "fireflies", [])
    assert [f["memory_id"] for f in found] == [fix.id]


def test_a_kind_filter_is_not_starved_by_other_kinds(stores):
    moneta, jsonl, (_, note) = stores
    query = dict(text="lookdev", memory_types=[MemoryType.NOTE], limit=5)
    assert _ids(moneta, **query) == [note.id] == _ids(jsonl, **query)
