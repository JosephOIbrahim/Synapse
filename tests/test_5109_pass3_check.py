"""Holes the check of 5.109 pass 3 found in keeping memory and chats."""
from __future__ import annotations

import builtins
import errno
import os
import pathlib
import subprocess
import sys
import time

import pytest

import synapse.memory.store as st
from synapse.core import file_lock
from synapse.memory.models import Memory, MemoryType
from synapse.server import session_store as ss

CHAT = [{"role": "user", "content": "hi"}]


def _memory(name):
    return Memory(id=name, content="content " + name, memory_type=MemoryType.NOTE)


def _store(folder):
    store = st.MemoryStore(folder)
    store._flusher_running = False
    store._flush_event.set()
    store._wait_loaded(5)
    return store


def test_a_half_written_first_line_is_taken_back(tmp_path, monkeypatch):
    store = _store(tmp_path)
    assert not store.memory_file.exists()

    class Half:
        def __init__(self, fh):
            self.fh = fh

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.fh.close()

        def fileno(self):
            return self.fh.fileno()

        def write(self, text):
            self.fh.write(text[:len(text) // 2])
            self.fh.flush()
            raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(st, "open", lambda *a, **k: Half(builtins.open(*a, **k)), raising=False)
    store._write_buffer.append(_memory("a").to_json() + "\n")
    store._flush_writes()
    monkeypatch.undo()
    assert store.memory_file.stat().st_size == 0
    assert not _store(tmp_path).is_degraded


def test_a_kept_file_that_stayed_is_removed_at_the_next_save(tmp_path, monkeypatch):
    store = _store(tmp_path)
    kept = pathlib.Path(str(store.memory_file) + ".kept-1")
    kept.write_text(_memory("k").to_json() + "\n", encoding="utf-8")
    store = _store(tmp_path)
    real = pathlib.Path.unlink

    def held(self, *a, **k):
        if ".kept-" in self.name:
            raise PermissionError(13, "held")
        return real(self, *a, **k)

    monkeypatch.setattr(pathlib.Path, "unlink", held)
    store.save()
    monkeypatch.undo()
    store.delete("k")
    store.save()
    assert not kept.exists()
    assert _store(tmp_path).get("k") is None


def _others(folder):
    return [n for n in os.listdir(folder) if ".other-" in n]


def test_an_unused_panel_leaves_no_copy_each_boot(tmp_path):
    path = str(tmp_path / "conversation.json")
    for boot in "abcd":
        ss.load_conversation_scoped(path, token=boot * 32)
        assert ss.save_conversation([], path, token=boot * 32)
    assert _others(tmp_path) == []


def test_a_new_token_in_one_process_does_not_copy_its_own_chat(tmp_path, monkeypatch):
    path = str(tmp_path / "conversation.json")
    monkeypatch.setattr(builtins, "__synapse_boot_token__", "1" * 32, raising=False)
    assert ss.save_conversation(CHAT, path)
    monkeypatch.setattr(builtins, "__synapse_boot_token__", "2" * 32)
    assert ss.save_conversation(CHAT, path)
    assert _others(tmp_path) == []


def test_an_unreadable_chat_survives_save_as(tmp_path):
    a, b = tmp_path / "A" / "conversation.json", tmp_path / "B" / "conversation.json"
    a.parent.mkdir()
    a.write_text("[{broken PRECIOUS", encoding="utf-8")
    assert ss.load_conversation_scoped(str(a))[1] == "unreadable"
    ss.move_conversation(str(a), str(b))
    assert ss.save_conversation(CHAT, str(b))
    assert any("PRECIOUS" in p.read_text(encoding="utf-8") for p in tmp_path.rglob("*.json"))


def test_a_save_waits_out_another_programs_long_save(tmp_path):
    """Another program holds the store's lock for a second, as with a large store."""
    target = tmp_path / "memory.jsonl"
    code = ("import sys, time\nfrom synapse.core.file_lock import locked\n"
            "with locked(sys.argv[1]):\n    print('held', flush=True)\n    time.sleep(1.0)\n")
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
    other = subprocess.Popen([sys.executable, "-c", code, str(target)],
                             stdout=subprocess.PIPE, text=True, env=env)
    try:
        assert other.stdout.readline().strip() == "held"
        started = time.monotonic()
        with file_lock.locked(target):
            assert time.monotonic() - started > 0.5
    finally:
        other.wait(timeout=10)


def test_a_drive_that_answers_access_denied_to_every_lock_still_saves(tmp_path, monkeypatch):
    # Not seen on a real share. Without this, every save there would be refused.
    from synapse.core import file_lock

    def denied(fd):
        raise PermissionError(13, "access denied")
    monkeypatch.setattr(file_lock, "_take", denied)
    monkeypatch.setattr(file_lock, "PATIENCE", 0.05)
    target = tmp_path / "memory.jsonl"
    with file_lock.locked(target):
        target.write_text("saved")
    assert target.read_text() == "saved"
    file_lock._granted.add(str(target))         # here a refusal means someone holds it
    with pytest.raises(PermissionError):
        with file_lock.locked(target):
            pass
