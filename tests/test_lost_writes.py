"""What the artist saved does not vanish: two programs, a held file, a full disk."""
from __future__ import annotations

import builtins
import errno
import os
import threading
from pathlib import Path

import pytest

from synapse.core.file_lock import locked
from synapse.memory.markdown import MarkdownSync
from synapse.memory.models import Memory, MemoryType
from synapse.memory.store import MemoryStore
from synapse.server import session_store


def note(text):
    return Memory(content=text, memory_type=MemoryType.NOTE)


def quiet_store(folder):
    store = MemoryStore(folder, background_load=False)
    store._flusher_running = False
    store._flush_event.set()
    store._flusher.join(5)
    return store


def on_disk(folder):
    return sorted(m.content for m in quiet_store(folder).all())


def test_a_save_waits_its_turn_and_says_when_it_could_not(tmp_path):
    store = quiet_store(tmp_path)
    with locked(store.memory_file):         # another Houdini is saving
        with pytest.raises(PermissionError):
            store.add_durable_if_absent(note("mine"))
    assert store.health()["unsaved"]
    store.flush()
    assert on_disk(tmp_path) == ["mine"]


def test_a_full_disk_leaves_no_half_line(tmp_path, monkeypatch):
    store = quiet_store(tmp_path)
    store.add_durable_if_absent(note("old"))
    real = builtins.open

    def full(path, mode="r", *args, **kwargs):
        handle = real(path, mode, *args, **kwargs)
        if mode == "a" and str(path) == str(store.memory_file):
            write = handle.write

            def half(text):
                write(text[:len(text) // 2])
                handle.flush()
                raise OSError(errno.ENOSPC, "No space left on device")
            handle.write = half
        return handle
    monkeypatch.setattr(builtins, "open", full)
    store.add(note("new"))
    store.flush()
    monkeypatch.setattr(builtins, "open", real)
    store.flush()
    assert not quiet_store(tmp_path).is_degraded
    assert on_disk(tmp_path) == ["new", "old"]


def test_a_file_held_until_exit_loses_nothing(tmp_path, monkeypatch):
    store = quiet_store(tmp_path)
    store.add_durable_if_absent(note("old"))
    real = os.replace

    def held(src, dst):
        if str(dst) == str(store.memory_file):
            raise PermissionError(13, "Access is denied")
        return real(src, dst)
    monkeypatch.setattr(os, "replace", held)
    changed = store.all()[0]
    changed.summary = "edited"
    store.update(changed)
    store.add(note("new"))
    store._shutdown_flush()
    monkeypatch.setattr(os, "replace", real)

    again = quiet_store(tmp_path)
    assert sorted(m.content for m in again.all()) == ["new", "old"]
    again.flush()
    assert not list(tmp_path.glob("memory.jsonl.kept-*"))
    assert "edited" in [m.summary for m in quiet_store(tmp_path).all()]


def said(folder):
    return "".join(p.read_text(encoding="utf-8") for p in folder.glob("conversation*.json"))


@pytest.mark.parametrize("damage", ["cut short", "held"])
def test_a_chat_that_could_not_be_read_is_not_written_over(tmp_path, monkeypatch, damage):
    path = str(tmp_path / "conversation.json")
    session_store.save_conversation([{"role": "user", "content": "OLDCHAT"}], path=path, token="a")
    real = builtins.open
    if damage == "cut short":
        text = (tmp_path / "conversation.json").read_text(encoding="utf-8")
        (tmp_path / "conversation.json").write_text(text[:-2], encoding="utf-8")
    else:
        def held(p, mode="r", *args, **kwargs):
            if str(p) == path and mode == "r":
                raise PermissionError(13, "Access is denied")
            return real(p, mode, *args, **kwargs)
        monkeypatch.setattr(builtins, "open", held)
    assert session_store.load_conversation_scoped(path=path, token="a") == ([], "unreadable")
    monkeypatch.setattr(builtins, "open", real)
    assert session_store.save_conversation([{"role": "user", "content": "NEW"}], path=path, token="a")
    assert "OLDCHAT" in said(tmp_path) and "NEW" in said(tmp_path)


def test_another_houdinis_chat_is_kept(tmp_path):
    path = str(tmp_path / "conversation.json")
    chats = {"aaaaaaaa": [], "bbbbbbbb": []}
    for turn, who in enumerate(["bbbbbbbb", "aaaaaaaa", "bbbbbbbb", "aaaaaaaa"]):
        chats[who].append({"role": "user", "content": "%s-%d" % (who, turn)})
        session_store.save_conversation(chats[who], path=path, token=who)
    assert "bbbbbbbb-2" in said(tmp_path) and "aaaaaaaa-3" in said(tmp_path)
    assert len(list(tmp_path.glob("conversation.other-*.json"))) == 2


def test_a_full_disk_does_not_empty_decisions_md(tmp_path, monkeypatch):
    mirror = MarkdownSync(tmp_path)
    mirror.ensure_files()
    before = mirror.decisions_file.read_bytes()

    def full(*args):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(OSError):
        mirror.append_decision(note("second"))
    assert mirror.decisions_file.read_bytes() == before


def test_a_new_projects_first_decision_survives_a_second_houdini(tmp_path, monkeypatch):
    """The other Houdini records its first decision just as this one makes decisions.md."""
    other, write = MarkdownSync(tmp_path), Path.write_text
    saves = []

    def write_text(path, *args, **kwargs):
        if path.name == "decisions.md" and not saves:
            saves.append(threading.Thread(target=other.append_decision, args=(note("from the other"),)))
            saves[0].start()
            saves[0].join(0.5)          # done by now, unless it waits its turn
        return write(path, *args, **kwargs)
    monkeypatch.setattr(Path, "write_text", write_text)
    mine = MarkdownSync(tmp_path)
    mine.append_decision(note("mine"))
    saves[0].join(10)
    text = mine.get_context_for_ai()
    assert "from the other" in text and "mine" in text


def test_a_settings_lock_left_by_a_crash_does_not_stop_saving(tmp_path):
    from synapse.panel import settings
    path = tmp_path / "panel_settings.json"
    lock = tmp_path / "panel_settings.json.lock"
    lock.write_text("")
    assert not settings.save_settings({"profile": "expert"}, path=path)   # fresh: someone is saving
    os.utime(lock, (1, 1))
    assert settings.save_settings({"profile": "expert"}, path=path)
