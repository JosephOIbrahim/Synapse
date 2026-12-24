"""The attention log is written only when something will read it.

A sleep pass is the only reader, and both ways to run one are off by default.
Before this, every matching search added lines to ``.moneta/wal.log`` and
nothing ever removed them.
"""
import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from synapse.memory import moneta_runtime as mr
from synapse.memory.embedding import HashEmbedder
from synapse.memory.models import Memory, MemoryQuery

pytestmark = pytest.mark.skipif(
    not mr.moneta_available(), reason=f"Moneta not importable: {mr.import_error()}")

_OPT_INS = ("SYNAPSE_ALLOW_SLEEP_PASS", "SYNAPSE_AUTO_CONSOLIDATE")


@pytest.fixture(autouse=True)
def _defaults(monkeypatch):
    for name in _OPT_INS:
        monkeypatch.delenv(name, raising=False)


def _open(path):
    from synapse.memory.moneta_store import MonetaBackedStore
    return MonetaBackedStore.from_storage_dir(path, HashEmbedder(dim=16), dual_write_jsonl=False)


def _log(path):
    wal = path / ".moneta" / "wal.log"
    return wal.read_text(encoding="utf-8").splitlines() if wal.exists() else []


def _search(store, times=3):
    for _ in range(times):
        assert store.search(MemoryQuery(text="gravel"))


def test_a_search_writes_no_attention_by_default(tmp_path):
    store = _open(tmp_path)
    store.add(Memory(content="Gravel scatter density"))
    _search(store)
    assert _log(tmp_path) == []
    store.close()


@pytest.mark.parametrize("name", _OPT_INS)
def test_a_search_still_signals_when_a_prune_is_opted_into(tmp_path, monkeypatch, name):
    monkeypatch.setenv(name, "1")
    store = _open(tmp_path)
    store.add(Memory(content="Gravel scatter density"))
    _search(store)
    assert len(_log(tmp_path)) == 3
    store.close()


def _leave_a_log(tmp_path, monkeypatch):
    monkeypatch.setenv(_OPT_INS[0], "1")
    store = _open(tmp_path)
    memories = [Memory(content=f"Gravel scatter density {i}") for i in range(4)]
    for memory in memories:
        store.add(memory)
    _search(store)
    # A normal close saves, and the save clears the log. Houdini killed or crashed
    # leaves the files as they are now, which is what an earlier version left behind.
    folder, kept = tmp_path / ".moneta", tmp_path / "kept"
    shutil.copytree(folder, kept)
    store.close()
    shutil.rmtree(folder)
    kept.rename(folder)
    assert _log(tmp_path)
    return {m.id: m.to_json() for m in memories}


def test_opening_clears_a_log_left_by_an_earlier_version(tmp_path, monkeypatch):
    before = _leave_a_log(tmp_path, monkeypatch)
    monkeypatch.delenv(_OPT_INS[0])
    store = _open(tmp_path)
    assert _log(tmp_path) == []
    rows = json.loads((tmp_path / ".moneta" / "snapshot.json").read_text(encoding="utf-8"))["rows"]
    assert {Memory.from_json(r["payload"]).id: r["payload"] for r in rows} == before
    assert any(r["attended_count"] for r in rows), "the signals were dropped, not applied"
    store.close()
    again = _open(tmp_path)
    assert {m.id for m in again.all()} == set(before)
    again.close()


def test_opening_keeps_the_log_for_an_opted_in_prune(tmp_path, monkeypatch):
    _leave_a_log(tmp_path, monkeypatch)
    lines = _log(tmp_path)
    store = _open(tmp_path)
    assert _log(tmp_path) == lines
    store.close()


def test_a_log_that_cannot_be_applied_is_left_alone(tmp_path, monkeypatch):
    before = _leave_a_log(tmp_path, monkeypatch)
    lines = _log(tmp_path)
    monkeypatch.delenv(_OPT_INS[0])
    import moneta.attention_log as attention_log

    def broken(*args, **kwargs):
        raise RuntimeError("fixture reducer unavailable")

    monkeypatch.setattr(attention_log, "reduce_attention_log", broken)
    store = _open(tmp_path)
    assert _log(tmp_path) == lines
    assert {m.id for m in store.all()} == set(before)
    store.close()
