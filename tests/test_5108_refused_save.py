"""A save Windows refuses is tried again, and never lost (5.108).

The refusal is os.replace raising PermissionError, as a virus scanner holding
memory.jsonl does. Stores here run with their background thread stopped.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from types import SimpleNamespace

import pytest

import synapse.cognitive.tools.write_report  # noqa: F401 -- loads the module
from synapse.core import patient_write
from synapse.memory.models import Memory, MemoryType
from synapse.memory.store import MemoryStore
from synapse.panel import health_strip
from synapse.server import write_plane


report_module = sys.modules["synapse.cognitive.tools.write_report"]   # the package exports its function


def note(text, kind=MemoryType.NOTE):
    return Memory(content=text, memory_type=kind)


def quiet_store(folder):
    store = MemoryStore(folder, background_load=False)
    store._flusher_running = False
    store._flush_event.set()
    store._flusher.join(5)
    return store


def on_disk(folder):
    return sorted(m.content for m in quiet_store(folder).all())


@pytest.fixture
def scanner(monkeypatch):
    """Refuses os.replace while ``left`` is above 0."""
    real, state = os.replace, SimpleNamespace(left=0, tries=0)

    def replace(src, dst):
        state.tries += 1
        if state.left > 0:
            state.left -= 1
            raise PermissionError(13, "Access is denied")
        return real(src, dst)
    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(patient_write, "PATIENCE", 0.5)
    return state


@pytest.fixture
def impatient(monkeypatch):
    """No half second of waiting in tests about what happens after it."""
    monkeypatch.setattr(report_module, "patiently", lambda action, patience=0: action())


def test_a_short_refusal_is_not_noticed(tmp_path, scanner):
    scanner.left = 4
    report_module.write_report("a.txt", "new", base_dir=str(tmp_path))
    assert (tmp_path / "a.txt").read_text() == "new" and scanner.tries == 5
    assert not list(tmp_path.glob("*.tmp"))


def test_a_refusal_for_good_is_raised_after_half_a_second():
    began = time.monotonic()

    def always():
        raise PermissionError(13, "Access is denied")
    with pytest.raises(PermissionError):
        patient_write.patiently(always)
    assert 0.45 <= time.monotonic() - began < 3


def test_another_error_is_raised_at_once_and_a_wrapped_refusal_is_known():
    calls = []

    def full():
        calls.append(1)
        raise OSError(28, "No space left on device")
    with pytest.raises(OSError):
        patient_write.patiently(full)
    assert len(calls) == 1
    try:
        try:
            raise PermissionError(13, "Access is denied")
        except PermissionError as inner:
            raise RuntimeError("snapshot failed") from inner
    except RuntimeError as outer:
        assert patient_write.refused(outer)


@pytest.mark.parametrize("later", ["next save", "exit"])
def test_an_edit_whose_save_was_refused_lands_later(tmp_path, scanner, impatient, later):
    store = quiet_store(tmp_path)
    old = note("old note")
    store.add_durable_if_absent(old)
    store.add(note("a new note"))
    changed = store.get(old.id)
    changed.tags = ["x"]
    store.update(changed)
    scanner.left = 99
    store.flush()
    assert "a new note" not in on_disk(tmp_path)
    assert "Access is denied" in store.health()["unsaved"]
    scanner.left = 0
    store.flush() if later == "next save" else store._shutdown_flush()
    assert on_disk(tmp_path) == ["a new note", "old note"]
    assert quiet_store(tmp_path).get(old.id).tags == ["x"]
    assert "unsaved" not in store.health() and store.health()["reason"] == ""


def test_a_refused_decision_raises_and_still_lands_at_exit(tmp_path, scanner, impatient):
    store = quiet_store(tmp_path)
    store.add_durable_if_absent(note("old note"))
    scanner.left = 99
    with pytest.raises(PermissionError):
        store.add_durable_if_absent(note("a decision", MemoryType.DECISION))
    scanner.left = 0
    store._shutdown_flush()
    assert on_disk(tmp_path) == ["a decision", "old note"]


def test_the_background_thread_waits_longer_each_time(tmp_path, scanner, impatient):
    store = quiet_store(tmp_path)
    scanner.left = 99
    waits = []
    for _ in range(8):
        with pytest.raises(PermissionError):
            store.save()
        waits.append(store._retry_wait)
    assert waits[:3] == [2.0, 4.0, 8.0] and waits[-1] == 60.0


def test_memory_health_says_unsaved(tmp_path, scanner, impatient):
    store = quiet_store(tmp_path)
    store.add_durable_if_absent(note("old note"))
    assert write_plane.read_store_write_health(store)["status"] == "ok"
    scanner.left = 99
    with pytest.raises(PermissionError):
        store.save()
    seen = write_plane.read_store_write_health(store)
    assert seen["status"] == "degraded" and seen["accepting_writes"] is True
    assert "not saved yet" in seen["reason"]
    strip = health_strip._read_write_health(store)
    cell = health_strip.cell_memory({"backend": "jsonl", "write_health": strip})
    assert cell.value == "unsaved" and "did not reach the disk" in cell.reason
    assert "discarded" not in cell.reason


def test_moneta_retries_its_snapshot_and_says_unsaved():
    from synapse.memory.moneta_store import MonetaBackedStore
    refusals = [3]

    def snapshot(_ecs):
        if refusals[0]:
            refusals[0] -= 1
            raise PermissionError(13, "Access is denied")
    store = MonetaBackedStore.__new__(MonetaBackedStore)
    store._lock, store._unsaved, store._last_save = threading.RLock(), "", 0.0
    store._load_issue, store._strict_deposit_failed, store._closed = None, False, False
    store._handle = SimpleNamespace(durability=SimpleNamespace(snapshot_ecs=snapshot),
                                    ecs=SimpleNamespace(n=2, iter_rows=lambda: iter(())))
    store.save()
    assert refusals == [0] and "unsaved" not in store.health()
    refusals[0] = 10_000
    store.save()                                            # best effort: no raise
    assert "Access is denied" in store.health()["unsaved"]
    refusals[0] = 0
    store.save(require_durable=True)
    assert "unsaved" not in store.health()


@pytest.mark.parametrize("newer", [True, False])
def test_a_closed_store_never_writes_over_newer_memory(tmp_path, scanner, impatient, newer):
    from synapse.memory import store as module
    old = quiet_store(tmp_path)
    old.add(note("first"))
    old.save()
    old.add(note("waiting"))
    scanner.left = 99
    module._close_memory_quietly(SimpleNamespace(store=old, save=old.save), "reset")
    scanner.left = 0
    if newer:
        other = quiet_store(tmp_path)
        other.add(note("newer"))
        other.save()
    old._shutdown_flush()
    assert on_disk(tmp_path) == (["first", "newer"] if newer else ["first", "waiting"])


def test_a_refused_index_does_not_report_memory_unsaved(tmp_path, monkeypatch):
    real = report_module.write_report

    def refuse(name, *a, **k):
        if name == "index.json":
            raise PermissionError(13, "Access is denied")
        return real(name, *a, **k)
    monkeypatch.setattr(report_module, "write_report", refuse)
    store = quiet_store(tmp_path)
    store.add(note("kept"))
    store.save()
    assert "unsaved" not in store.health() and on_disk(tmp_path) == ["kept"]


def test_a_save_under_way_at_exit_gets_a_last_try(tmp_path, scanner, impatient):
    """Closing while a save is still being refused: what that save leaves is tried once more."""
    store = quiet_store(tmp_path)
    store.add(note("typed at the last moment"))
    began, go = threading.Event(), threading.Event()
    real = store._save_unlocked

    def slow():
        store._save_unlocked = real
        began.set()
        go.wait(5)
        scanner.left = 1
        real()
    store._save_unlocked = slow

    def save():
        with pytest.raises(PermissionError):
            store.save()
    saving = threading.Thread(target=save)
    saving.start()
    began.wait(5)
    with store._write_lock:
        store._write_buffer.clear()             # the save has already taken the waiting lines
    threading.Timer(0.2, go.set).start()
    store._shutdown_flush()
    saving.join(5)
    assert on_disk(tmp_path) == ["typed at the last moment"]


def test_the_retry_keeps_what_another_session_saved(tmp_path, scanner, impatient):
    first = quiet_store(tmp_path)
    old, dropped = note("old"), note("dropped here")
    first.add(old)
    first.add(dropped)
    first.save()
    first.delete(dropped.id)
    first.add(note("waiting"))
    scanner.left = 99
    first.flush()
    scanner.left = 0
    other = quiet_store(tmp_path)
    other.add(note("theirs"))
    other.save()
    first.flush()
    assert on_disk(tmp_path) == ["old", "theirs", "waiting"]


def test_the_retry_writes_nothing_over_a_file_it_cannot_read(tmp_path, scanner, impatient):
    store = quiet_store(tmp_path)
    store.add(note("old"))
    store.save()
    scanner.left = 99
    with pytest.raises(PermissionError):
        store.add_durable_if_absent(note("waiting"))
    scanner.left = 0
    theirs = store.memory_file.read_text() + "{not a record\n"
    store.memory_file.write_text(theirs)
    store.flush()
    assert store.memory_file.read_text() == theirs and "unsaved" in store.health()


def _memory(folder):
    from synapse.memory.store import SynapseMemory
    memory = SynapseMemory.__new__(SynapseMemory)
    memory.store, memory._on_memory_added = quiet_store(folder), []
    return memory


def test_a_refused_decision_is_not_called_unrecorded(tmp_path, scanner, impatient, monkeypatch):
    from synapse.memory.store import NotOnDiskYet
    from synapse.session import tracker
    memory = _memory(tmp_path)
    monkeypatch.setattr(tracker, "HOU_AVAILABLE", False)
    kept = note("Key light stays warm", MemoryType.DECISION)
    kept.summary = kept.content

    def decision(**_):
        try:
            memory.store.add_durable_if_absent(kept)
        except Exception as exc:
            assert memory._kept_for_later(kept)
            raise NotOnDiskYet(kept, exc) from exc
        return kept
    bridge = tracker.SynapseBridge.__new__(tracker.SynapseBridge)
    bridge._synapse = SimpleNamespace(decision=decision, storage_dir=tmp_path, store=memory.store)
    bridge._markdown_sync, bridge.invalidate_context_cache = None, lambda: None
    scanner.left = 99
    got = bridge.handle_memory_decide({"decision": "Key light stays warm"})
    assert got["recorded"] is True and got["on_disk"] is False and "error" not in got
    assert "not on disk yet" in got["warnings"][0] and "Don't record it again" in got["warnings"][0]
    scanner.left = 0
    memory.store._shutdown_flush()
    assert on_disk(tmp_path) == ["Key light stays warm"]


def test_a_real_refused_decision_says_it_is_waiting(tmp_path, scanner, impatient, monkeypatch):
    from synapse.memory.store import NotOnDiskYet, SynapseMemory
    monkeypatch.setenv("SYNAPSE_MEMORY_BACKEND", "jsonl")
    memory = SynapseMemory(project_path=str(tmp_path))
    memory.store._flusher_running = False
    scanner.left = 99
    with pytest.raises(NotOnDiskYet) as told:
        memory.decision(decision="Key light stays warm", reasoning="", alternatives=[], tags=[])
    assert memory.store.get(told.value.memory.id) is not None
    scanner.left = 0
    memory.store._shutdown_flush()
    assert len(memory.store.all()) == 1 and "unsaved" not in memory.store.health()


def test_a_decision_the_store_did_not_keep_is_an_error(tmp_path):
    memory = _memory(tmp_path)
    assert not memory._kept_for_later(note("never got in"))


def test_an_append_does_not_hide_what_another_session_appended(tmp_path):
    """Both append, then this one rewrites the file: the other's line is still there."""
    first = quiet_store(tmp_path)
    old = note("old")
    first.add(old)
    first.save()
    other = quiet_store(tmp_path)
    other.add(note("theirs"))
    other.flush()
    first.add(note("ours"))
    first.flush()
    changed = first.get(old.id)
    changed.tags = ["x"]
    first.update(changed)
    first.flush()
    assert on_disk(tmp_path) == ["old", "ours", "theirs"]
    assert quiet_store(tmp_path).get(old.id).tags == ["x"]


def test_a_durable_save_keeps_what_another_session_appended(tmp_path):
    first, other = quiet_store(tmp_path), quiet_store(tmp_path)
    other.add(note("theirs"))
    other.flush()
    first.add_durable_if_absent(note("a decision", MemoryType.DECISION))
    assert on_disk(tmp_path) == ["a decision", "theirs"]


def test_a_line_added_during_an_append_is_kept(tmp_path, monkeypatch):
    first, other = quiet_store(tmp_path), quiet_store(tmp_path)
    old = note("old")
    first.add_durable_if_absent(old)
    other.add(note("theirs"))
    first.add(note("ours"))
    real, calls = first._file_state, []

    def state():
        got = real()
        calls.append(1)
        if len(calls) == 1:         # just after this one looked, before it writes
            other.flush()
        return got
    monkeypatch.setattr(first, "_file_state", state)
    first.flush()
    other.flush()       # the other waited its turn; its next try lands
    first.delete(old.id)
    first.flush()
    assert on_disk(tmp_path) == ["ours", "theirs"]


def test_a_save_that_lands_just_after_this_one_is_kept(tmp_path, monkeypatch):
    first, other = quiet_store(tmp_path), quiet_store(tmp_path)
    old = note("old")
    first.add_durable_if_absent(old)
    real = report_module.write_report

    def write(name, *a, **k):
        if name == "index.json" and other is not None and not other.all():
            other.add(note("theirs"))
            other.flush()
        return real(name, *a, **k)
    monkeypatch.setattr(report_module, "write_report", write)
    first.add_durable_if_absent(note("ours"))
    other.flush()       # the other waited its turn; its next try lands
    first.delete(old.id)
    first.flush()
    assert on_disk(tmp_path) == ["ours", "theirs"]
