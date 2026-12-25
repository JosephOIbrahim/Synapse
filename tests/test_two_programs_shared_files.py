"""Files two open Houdinis share: each read, set aside and write is one turn.

The other program is a thread that starts at the worst moment. The lock is per open file,
so a thread waits for it as another program does; session_store's own thread lock is
replaced where it would hide that.
"""
from __future__ import annotations

import builtins
import contextlib
import errno
import io
import json
import os
import threading
import time

import pytest

from synapse.core import file_lock
from synapse.core.file_lock import append, locked
from synapse.server import session_store


def chat(text):
    return [{"role": "user", "content": text}]


def said(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)[0]["content"]


class OpenLock(contextlib.nullcontext):
    """Never in the way: only the lock on the file is left to hold the other one back."""
    def acquire(self, timeout=-1):
        return True

    def release(self):
        pass


@pytest.fixture
def path(tmp_path, monkeypatch):
    monkeypatch.setattr(session_store, "_lock", OpenLock())
    monkeypatch.setattr(session_store, "_refused_at", float("-inf"))
    return str(tmp_path / "conversation.json")


def other_program_at(monkeypatch, name, job):
    """Run ``job`` in a thread the first time session_store.``name`` is called."""
    real, runs = getattr(session_store, name), []

    def first(*args, **kwargs):
        if not runs:
            runs.append(threading.Thread(target=job))
            runs[0].start()
            runs[0].join(0.3)       # long enough to do harm if nothing holds it back
        return real(*args, **kwargs)
    monkeypatch.setattr(session_store, name, first)
    return runs


@pytest.mark.parametrize("moment", ["_read_owner", "_holds_a_chat", "_write_owner"])
def test_a_chat_saved_in_the_middle_of_another_save_is_kept(path, tmp_path, monkeypatch, moment):
    assert session_store.save_conversation(chat("old"), path=path, token="cccccccc")
    answers = []
    runs = other_program_at(monkeypatch, moment, lambda: answers.append(
        session_store.save_conversation(chat("theirs"), path=path, token="bbbbbbbb")))
    assert session_store.save_conversation(chat("mine"), path=path, token="aaaaaaaa")
    runs[0].join(10)
    assert answers == [True]
    kept = {p.name: said(p) for p in tmp_path.glob("conversation*.json") if "owner" not in p.name}
    assert kept == {"conversation.json": "theirs", "conversation.other-aaaaaaaa.json": "mine",
                    "conversation.other-cccccccc.json": "old"}


def test_a_chat_saved_while_another_panel_opens_is_not_parked_unread(path, tmp_path, monkeypatch):
    session_store.save_conversation(chat("old"), path=path, token="bbbbbbbb")
    runs = other_program_at(monkeypatch, "_read_owner", lambda: session_store.save_conversation(
        chat("theirs"), path=path, token="bbbbbbbb"))
    assert session_store.load_conversation_scoped(path=path, token="aaaaaaaa") == ([], "previous_parked")
    runs[0].join(10)
    assert said(path) == "theirs" and said(tmp_path / "conversation.previous.json") == "old"


def test_a_save_that_gets_no_turn_says_so_in_time_and_changes_nothing(path):
    assert session_store.save_conversation(chat("old"), path=path, token="bbbbbbbb")
    with locked(path):                      # the other Houdini froze in the middle of its save
        began = time.monotonic()
        assert not session_store.save_conversation(chat("mine"), path=path, token="aaaaaaaa")
        assert time.monotonic() - began < 3
        assert session_store.load_conversation_scoped(path=path, token="bbbbbbbb") == (chat("old"), "same_boot")
        assert session_store.load_conversation_scoped(path=path, token="aaaaaaaa") == ([], "unreadable")
        assert session_store.restore_previous_conversation(path=path, token="aaaaaaaa") == []
    assert said(path) == "old" and not [n for n in os.listdir(os.path.dirname(path)) if n.endswith(".tmp")]


def test_save_as_and_save_behind_a_frozen_houdini_wait_two_seconds_in_all(path, tmp_path):
    session_store.save_conversation(chat("old"), path=path, token="bbbbbbbb")
    new = str(tmp_path / "next" / "conversation.json")
    os.mkdir(tmp_path / "next")
    with locked(path), locked(new):
        began = time.monotonic()
        assert not session_store.move_conversation(path, new)
        assert not session_store.save_conversation(chat("mine"), path=new, token="aaaaaaaa")
        assert not session_store.save_conversation(chat("mine"), path=path, token="aaaaaaaa")
        assert time.monotonic() - began < 3


def test_a_second_chat_of_the_other_houdini_does_not_replace_its_first(path, tmp_path):
    save = session_store.save_conversation
    first = chat("a long afternoon")
    save(first, path=path, token="bbbbbbbb")
    save(chat("mine"), path=path, token="aaaaaaaa")
    save(first + chat("goes on"), path=path, token="bbbbbbbb")      # the same chat, longer
    save(chat("mine") + chat("too"), path=path, token="aaaaaaaa")
    assert len(list(tmp_path.glob("conversation.other-bbbbbbbb*.json"))) == 1
    save(chat("started afresh"), path=path, token="bbbbbbbb")       # it opened the scene again
    save(chat("mine"), path=path, token="aaaaaaaa")
    kept = [json.loads(p.read_text()) for p in tmp_path.glob("conversation.other-bbbbbbbb*.json")]
    assert sorted(kept, key=len) == [chat("started afresh"), first + chat("goes on")]


@pytest.mark.parametrize("stop", range(1, 9))
@pytest.mark.parametrize("again", [False, True])
def test_a_restore_stopped_anywhere_leaves_both_chats_under_a_kept_name(path, tmp_path, monkeypatch, stop, again):
    session_store.save_conversation(chat("yesterday"), path=path, token="bbbbbbbb")
    session_store.load_conversation_scoped(path=path, token="aaaaaaaa")
    session_store.save_conversation(chat("today"), path=path, token="aaaaaaaa")
    real, calls = os.replace, []

    def replace(src, dst):
        calls.append(src)
        if len(calls) == stop or (again and len(calls) > stop):
            raise OSError(errno.EIO, "stopped")
        real(src, dst)
    monkeypatch.setattr(os, "replace", replace)
    session_store.restore_previous_conversation(path=path, token="aaaaaaaa")
    monkeypatch.setattr(os, "replace", real)
    kept = [said(p) for p in tmp_path.glob("conversation*.json") if "owner" not in p.name]
    assert sorted(kept) == ["today", "yesterday"]


def test_a_lock_file_that_can_only_be_read_still_locks(tmp_path, monkeypatch):
    target, real = str(tmp_path / "file.json"), os.open

    def not_mine(name, flags, *args):
        if flags & os.O_RDWR and str(name) == target + ".lock":
            raise PermissionError(13, "Permission denied")
        return real(name, flags, *args)
    with locked(target):
        monkeypatch.setattr(os, "open", not_mine)
        with pytest.raises(PermissionError):
            with locked(target, 0.05):
                pass


def test_an_owner_that_cannot_be_read_is_not_guessed(path, monkeypatch):
    session_store.save_conversation(chat("theirs"), path=path, token="bbbbbbbb")
    real = builtins.open

    def held(name, mode="r", *args, **kwargs):
        if str(name).endswith(".owner.json") and mode == "r":
            raise PermissionError(13, "Access is denied")
        return real(name, mode, *args, **kwargs)
    monkeypatch.setattr(builtins, "open", held)
    assert not session_store.save_conversation(chat("mine"), path=path, token="aaaaaaaa")
    monkeypatch.setattr(builtins, "open", real)
    assert said(path) == "theirs"


def test_a_chat_with_no_owner_is_set_aside(path, tmp_path):
    session_store.save_conversation(chat("theirs"), path=path, token="bbbbbbbb")
    os.remove(path + ".owner.json")
    assert session_store.save_conversation(chat("mine"), path=path, token="aaaaaaaa")
    kept = [said(p) for p in tmp_path.glob("conversation*.json") if "owner" not in p.name]
    assert sorted(kept) == ["mine", "theirs"]


def test_a_lock_someone_holds_is_believed_the_first_time(tmp_path):
    target = str(tmp_path / "never seen.json")
    with open(target + ".lock", "w") as handle:
        file_lock._take(handle.fileno())
        with pytest.raises(PermissionError):
            with locked(target, 0.05):
                pass
    assert os.listdir(tmp_path) == ["never seen.json.lock"]


def test_a_line_waits_for_its_turn_and_is_written_even_without_one(tmp_path):
    log = tmp_path / "log.jsonl"
    with locked(log):
        append(log, "a\n", 0.05)
        late = threading.Thread(target=append, args=(log, "b\n", 5))
        late.start()
        late.join(0.2)
        assert log.read_text() == "a\n"
    late.join(10)
    assert log.read_text() == "a\nb\n"


def at_the_check(monkeypatch, wanted, job):
    """Run ``job`` right after somebody first sees that ``wanted`` does not exist."""
    import pathlib
    done = []
    for owner, name in ((os.path, "exists"), (pathlib.Path, "exists")):
        real = getattr(owner, name)

        def check(p, *args, real=real, **kwargs):
            answer = real(p, *args, **kwargs)
            if str(p) == str(wanted) and not answer and not done:
                done.append(1)
                job()
            return answer
        monkeypatch.setattr(owner, name, check)
    return done


def test_two_first_starts_agree_on_one_key(tmp_path, monkeypatch):
    crypto = pytest.importorskip("synapse.core.crypto")
    if not crypto.ENCRYPTION_AVAILABLE:
        pytest.skip("no cryptography")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("SYNAPSE_ENCRYPTION_KEY", raising=False)
    keys = []
    done = at_the_check(monkeypatch, tmp_path / ".synapse" / "encryption.key",
                        lambda: keys.append(crypto.CryptoEngine._resolve_key()))
    assert crypto.CryptoEngine._resolve_key() == keys[0] and done


@pytest.mark.parametrize("name", ["memory.md", "project.md"])
@pytest.mark.parametrize("maker", ["scene memory", "shot login"])
def test_a_project_file_the_other_houdini_just_made_is_kept(tmp_path, monkeypatch, name, maker):
    from synapse.memory import scene_memory
    from synapse.panel import shot_login
    target = tmp_path / name
    make = {("scene memory", "memory.md"): lambda: scene_memory.seed_scene_md(str(target), "shot.hip", "Show"),
            ("scene memory", "project.md"): lambda: scene_memory.seed_project_md(str(target), "Show"),
            ("shot login", "memory.md"): lambda: shot_login.init_scene_memory(str(tmp_path), "shot.hip"),
            ("shot login", "project.md"): lambda: shot_login._init_project_memory(str(tmp_path), str(tmp_path)),
            }[maker, name]
    theirs = "made and added to by the other Houdini"
    if maker == "scene memory":         # its caller looked before
        target.write_text(theirs, encoding="utf-8")
    else:
        at_the_check(monkeypatch, target, lambda: target.write_text(theirs, encoding="utf-8"))
    make()
    assert target.read_text(encoding="utf-8") == theirs


def test_the_notes_files_the_other_houdini_just_made_are_kept(tmp_path, monkeypatch):
    from synapse.memory.markdown import MarkdownSync
    notes = MarkdownSync(tmp_path)
    done = at_the_check(monkeypatch, notes.context_file, lambda: notes.context_file.write_text("theirs"))
    notes.ensure_files()
    assert notes.context_file.read_text() == "theirs" and done


def test_tidying_the_scene_notes_keeps_a_line_added_meanwhile(tmp_path, monkeypatch):
    from synapse.memory import scene_memory
    notes = tmp_path / "memory.md"
    stub = "### Session End\n- **Stopped at:** 10:00\n\n---\n\n"
    notes.write_text("# Scene Memory: a.hip\n\n---\n\n" + stub * 3, encoding="utf-8")
    late = threading.Thread(target=scene_memory._append_to_md, args=(str(notes), "### a real note\nkept\n"))
    real = builtins.open

    def reading(name, mode="r", *args, **kwargs):
        if str(name) == str(notes) and mode == "r" and not late.ident:
            with real(name, mode, *args, **kwargs) as handle:
                text = handle.read()
            late.start()
            late.join(0.3)
            return io.StringIO(text)
        return real(name, mode, *args, **kwargs)
    monkeypatch.setattr(builtins, "open", reading)
    assert scene_memory.compact_memory(str(tmp_path), dry_run=False)["removed"] == 3
    late.join(10)
    assert "a real note" in notes.read_text(encoding="utf-8")


def test_two_houdinis_saving_under_new_names_both_keep_their_scene_links(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from synapse.host import memory_lifecycle as life
    owner, real = SimpleNamespace(storage_dir=str(tmp_path)), life._lineage
    late = threading.Thread(target=life._save_lineage, args=(owner, "/shot/b.hip", ["/shot/old.hip"]))

    def reading(which):
        value = real(which)
        if not late.ident:
            late.start()
            late.join(0.3)
        return value
    monkeypatch.setattr(life, "_lineage", reading)
    life._save_lineage(owner, "/shot/a.hip", ["/shot/old.hip"])
    late.join(10)
    assert sorted(real(owner)) == sorted(map(life._key, ("/shot/a.hip", "/shot/b.hip")))


@pytest.mark.parametrize("late", ["a line", "an ending"])
def test_a_line_added_after_a_save_makes_no_extra_copy(path, tmp_path, late):
    from synapse.panel import history_view
    chats = {who: [] for who in ("aaaaaaaa", "bbbbbbbb")}
    for turn in range(4):
        for who, messages in chats.items():
            if messages and late == "a line":
                history_view.keep_line(messages, "Check: %s %d" % (who, turn))
            elif messages:
                messages[-1]["content"].append({"type": "text", "text": "stopped %d" % turn})
            messages.append({"role": "assistant", "content": [{"type": "text", "text": "%s %d" % (who, turn)}]})
            assert session_store.save_conversation(messages, path=path, token=who)
            if turn == 1:       # saved once more with only the line added
                history_view.keep_line(messages, "Check: at once")
                assert session_store.save_conversation(messages, path=path, token=who)
    assert len(list(tmp_path.glob("conversation.other-*.json"))) == 2


def test_a_changed_last_message_is_another_chat(path, tmp_path):
    for text in ("first", "other"):
        session_store.save_conversation(chat(text), path=path, token="bbbbbbbb")
        session_store.save_conversation(chat("mine"), path=path, token="aaaaaaaa")
    kept = [said(p) for p in tmp_path.glob("conversation.other-bbbbbbbb*.json")]
    assert sorted(kept) == ["first", "other"]


def _open_without_a_turn(monkeypatch, path, owner=None):
    """Open the scene while someone holds the lock too long; *owner* replaces the stamp read."""
    @contextlib.contextmanager
    def no_turn(*_targets):
        raise session_store._NoTurn(errno.EACCES, "held")
        yield
    with monkeypatch.context() as held:
        held.setattr(session_store, "_turn", no_turn)
        if owner is not None:
            held.setattr(session_store, "_read_owner", owner)
        return session_store.load_conversation_scoped(path)


@pytest.mark.parametrize("case", ["an older stamp of this Houdini", "a stamp that could not be read"])
def test_a_chat_the_panel_said_it_kept_is_not_written_over(path, tmp_path, monkeypatch, case):
    monkeypatch.setattr(session_store, "_unread", set())
    session_store.save_conversation(chat("the old chat"), path)
    owner = None
    if case.startswith("an older"):
        monkeypatch.setattr(builtins, session_store._BOOT_ATTR, "f" * 32, raising=False)
    else:
        def owner(_target):
            raise PermissionError(errno.EACCES, "held")
    assert _open_without_a_turn(monkeypatch, path, owner) == ([], "unreadable")
    assert session_store.save_conversation(chat("a new chat"), path) and said(path) == "a new chat"
    kept = [json.loads(f.read_text(encoding="utf-8")) for f in tmp_path.glob("conversation.*json") if "owner" not in f.name]
    assert chat("the old chat") in kept


@pytest.mark.parametrize("odd", [{"oops": 1}, 3, None, "text"])
def test_an_odd_file_of_another_houdini_does_not_stop_saving(path, tmp_path, odd):
    (tmp_path / "conversation.json").write_text(json.dumps(odd), encoding="utf-8")
    session_store._write_owner(path, "b" * 12)
    (tmp_path / ("conversation.other-%s.json" % ("b" * 8))).write_text(json.dumps(chat("theirs")), encoding="utf-8")
    assert session_store.save_conversation(chat("mine"), path, token="a" * 12) and said(path) == "mine"


def test_a_chat_that_is_not_a_list_goes_on_from_nothing(tmp_path, monkeypatch):
    """Python 3.12 and later raise KeyError for a sliced dict, older ones TypeError."""
    class Sliced(dict):
        def __getitem__(self, key):
            raise KeyError(key)
    files = [str(tmp_path / n) for n in ("new.json", "old.json")]
    for name in files:
        open(name, "w").close()
    answers = iter([chat("theirs"), Sliced(oops=1)])
    monkeypatch.setattr(session_store.json, "load", lambda _fh: next(answers))
    assert session_store._goes_on_from(*files) is False
