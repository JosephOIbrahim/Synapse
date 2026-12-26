"""
Process- and reopen-durable conversation store — session survival (R.2 target 3).

Why disk, not a module global
-----------------------------
The panel's conversation history used to live ONLY as ``self._messages`` on the
``SynapsePanel`` QWidget (``synapse_panel.py:335``). Closing the panel destroyed
the widget and the list with it; reopen built a fresh panel with an empty
conversation — "reopen met a fresh runtime, no chat history" (g5, 2026-08-16).

A module-level singleton would NOT survive reopen either: the Houdini
python-panel loader (``houdini/python_panels/synapse_panel.pypanel``) deletes
every ``synapse.*`` module from ``sys.modules`` on each panel creation, so any
in-memory ``synapse.*`` global is reset on reopen. The only stores that survive
BOTH the widget destruction AND that module flush live outside the ``synapse.*``
namespace: on disk (this module) or ``hou.session``. This store is disk-backed,
keyed by the HIP file (a "session" is per-scene), so a close → reopen on the
same scene restores the same conversation. It mirrors ``session_journal.py``'s
HIP-derived path so both land under ``$HIP/claude/``.

The conversation is Anthropic message format (``[{"role", "content"}, ...]``) —
JSON-serialisable by construction (it is what the API is fed). Writes are
atomic (``.tmp`` + ``os.replace``, the repo's durability idiom) and
thread-safe; reads tolerate a missing or corrupt file by returning ``[]`` so a
damaged store degrades to "fresh session", never a crash.

What is on disk is only what 5.105.6 already reads (``role``/``content``
messages; text, tool_use, tool_result, thinking and image blocks). The one
SYNAPSE-internal block key, the ending mark (``_synapse_ending``,
panel/history_view.ending_block), is taken off before the write and not kept
anywhere: the live list in the panel still has it, a reloaded chat does not.
After a reload an ending is still sent as ``ENDED_TEXT`` (matched by its
prefix), without the "Nodes left in the scene" line, as 5.105.6 sends it.

Headless: with no ``hou`` the path falls back to a temp dir, so the whole
save/restore round-trip is exercisable in pytest. Zero ``hou`` required; ``hou``
is only consulted, guarded, to resolve the HIP directory.
"""

from __future__ import annotations

import contextlib
import errno
import json
import logging
import os
import time
import shutil
import tempfile
import threading
from typing import List, Optional

from ..core.file_lock import PATIENCE, locked
from ..core.patient_write import patiently

logger = logging.getLogger("synapse.session_store")

# ---------------------------------------------------------------------------
# Houdini import guard (path resolution only)
# ---------------------------------------------------------------------------
_HOU_AVAILABLE = False
try:  # pragma: no cover - host dependent
    import hou  # type: ignore[import-untyped]
    _HOU_AVAILABLE = True
except ImportError:
    hou = None  # type: ignore[assignment]

_CONVERSATION_FILENAME = "conversation.json"
#: The mark SYNAPSE puts on an ending it wrote (panel/history_view.ENDING_KEY;
#: pinned equal by test). Never written into a chat file: see _stored_form.
ENDING_KEY = "_synapse_ending"
_lock = threading.Lock()


_refused_at = float("-inf")     # when a turn was last waited for in vain


class _NoTurn(PermissionError):
    """Another program or thread kept its turn for too long."""


@contextlib.contextmanager
def _turn(*targets: str):
    """One reader-and-writer at a time on these chats, over every thread and every
    Houdini. Raises ``_NoTurn`` after 2 s in all. What the panel does right after such
    a wait (Save As moves, then saves) waits only a moment, so it never adds up."""
    global _refused_at
    now = time.monotonic()
    until = now + (0.2 if now - _refused_at < 5 else PATIENCE)
    if not _lock.acquire(timeout=until - now):
        _refused_at = time.monotonic()
        raise _NoTurn(errno.EACCES, "this chat is still being saved")
    try:
        with contextlib.ExitStack() as stack:
            try:
                # Always in one order, so that two moves can't wait for each other.
                for _, target in sorted({os.path.normcase(os.path.abspath(t)): t for t in targets}.items()):
                    stack.enter_context(locked(target, max(0.05, until - time.monotonic())))
            except PermissionError as exc:
                _refused_at = time.monotonic()
                raise _NoTurn(*exc.args) from exc
            yield
    finally:
        _lock.release()


#: Said in the chat when this store could not do its job.
CHAT_NOT_SAVED = ("This conversation was not saved to disk (the file is in use, or the disk "
                  "is full or read-only). It is still open here, and is saved again after the next reply.")
CHAT_NOT_READ = ("This scene's saved conversation could not be read. It was not deleted: before "
                 "anything is saved here, it is kept under another name in the scene's claude folder.")
#: Chat files that were there but could not be read. A save keeps one aside first.
_unread: set = set()


def _resolve_store_dir() -> str:
    """Derive the store directory from the current HIP file, or fall back to a
    stable temp directory. Mirrors ``session_journal._resolve_log_dir`` so the
    conversation lands beside the journal under ``$HIP/claude/``."""
    if _HOU_AVAILABLE and hou is not None:
        try:
            hip_path = hou.hipFile.path()
            if hip_path:
                scene_dir = _scene_dir(hip_path)
                if scene_dir:
                    return os.path.join(scene_dir, "claude")
        except Exception:
            pass
    return os.path.join(tempfile.gettempdir(), "synapse_session")


def _scene_dir(hip_path: str) -> Optional[str]:
    """The folder whose ``claude/`` holds this scene's files, or None when
    there is none (the caller then uses its temp folder).

    For a saved scene that is the hip file's folder, as before. A scene that
    was never saved reports a path under Houdini's own install folder
    (``.../Houdini 22.0.400/bin/untitled.hip``), where a user may not write, so
    it resolves to the launch session's own folder under Houdini's temp folder,
    the one scene memory uses.
    Joining ``claude`` onto the hip path's own folder there is what made every
    save on an untitled scene fail with "Access is denied" and lose the
    conversation. One detector decides "never saved": the memory store's."""
    from synapse.memory import scene_memory
    from synapse.memory.store import hip_is_unsaved
    if hip_is_unsaved(hip_path, hou):
        return scene_memory.unsaved_memory_base()
    hip_dir = os.path.dirname(hip_path)
    return hip_dir if hip_dir and os.path.isdir(hip_dir) else None


def conversation_path(path: Optional[str] = None) -> str:
    """The resolved conversation-store path. Pass an explicit *path* to override
    HIP resolution (tests, or a caller that already knows the file)."""
    if path:
        return path
    return os.path.join(_resolve_store_dir(), _CONVERSATION_FILENAME)


def save_conversation(messages: List[dict], path: Optional[str] = None,
                      token: Optional[str] = None) -> bool:
    """Persist *messages* (Anthropic conversation format) durably.

    Atomic (``.tmp`` + ``os.replace``) and thread-safe. Best-effort: any I/O or
    serialisation failure is logged and returns ``False`` — persisting the
    transcript must never break the caller (a closing panel, a finishing
    worker). Returns ``True`` on a successful write.
    """
    if not isinstance(messages, list):
        logger.warning("session store: refusing to save non-list conversation (%s)",
                       type(messages).__name__)
        return False
    target = conversation_path(path)
    tmp = "%s.%d.tmp" % (target, os.getpid())     # two Houdinis must not share one
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with _turn(target):
            try:
                with open(tmp, "w", encoding="utf-8") as fh:
                    # default=str is the safety net for any exotic block; the
                    # Anthropic format is JSON-native so it is rarely exercised.
                    json.dump(_stored_form(messages), fh, ensure_ascii=False, default=str)
                _keep_what_is_not_ours(target, token)
                # Stamped first: under another's stamp this chat would be the other's to write over.
                if _read_owner(target) != _boot_token(token):
                    _write_owner(target, token)
                patiently(lambda: os.replace(tmp, target))
            finally:
                # A partial temp file must not masquerade as state.
                with contextlib.suppress(OSError):
                    os.remove(tmp)
        return True
    except Exception as exc:
        logger.warning("session store: save failed (%s): %s", target, exc)
        return False


def _keep_what_is_not_ours(target: str, token: Optional[str]) -> None:
    """Before *target* is replaced: move aside a chat that could not be read, one whose
    owner is not known, or one another Houdini saved there. A refusal raises, and then
    nothing is replaced. Caller has the turn."""
    if target in _unread:
        _keep_aside(target)
        _unread.discard(target)
        return
    owner = _read_owner(target)
    if owner == _boot_token(token) or owner in _stamped() or not _holds_a_chat(target):
        return
    if not owner:
        _keep_aside(target)
        return
    # One file per other Houdini, holding its latest. An earlier state of the same chat is
    # written over; another chat of that Houdini (it opened the scene again) is kept too.
    kept = target[:-len(".json")] + ".other-" + str(owner)[:8] + ".json"
    if not _goes_on_from(target, kept):
        _keep_aside(kept)
    patiently(lambda: os.replace(target, kept))


def _goes_on_from(newer: str, older: str) -> bool:
    """Does the chat in *newer* begin with all of the chat in *older*? The last message may
    have been added to since: a "Check:" line or an ending is stored in it after a save."""
    try:
        chats = []
        for path in (older, newer):
            with open(path, "r", encoding="utf-8") as fh:
                chats.append(json.load(fh))
        old, new = chats[0], chats[1][:len(chats[0])]
        return new == old or (len(new) == len(old) and new[:-1] == old[:-1] and _grew_from(new[-1], old[-1]))
    except (OSError, ValueError, TypeError, AttributeError, LookupError):   # not a list of messages
        return False


def _grew_from(new: dict, old: dict) -> bool:
    """Is all of the message *old* still in *new*, with nothing changed but lists that got longer?"""
    for key, value in old.items():
        now = new.get(key)
        if now != value and not (isinstance(value, list) and isinstance(now, list) and now[:len(value)] == value):
            return False
    return True


def _stamped() -> set:
    """Every owner this process has written. Its own chat is never another
    Houdini's, even if the token it reads now is a newer one."""
    import builtins
    return builtins.__dict__.setdefault("__synapse_stamped_tokens__", set())


def _holds_a_chat(target: str) -> bool:
    """False for no file or an empty list: closing an unused panel saves one."""
    try:
        if os.path.getsize(target) > 16:
            return True
        with open(target, "r", encoding="utf-8") as fh:
            return fh.read().strip() != "[]"
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True


def _stored_form(messages):
    """The chat as it is written: ``messages`` without any ending mark.
    ``messages`` is not changed; a message without a mark is the same object."""
    stored = []
    for message in messages:
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list) and any(
                isinstance(b, dict) and ENDING_KEY in b for b in content):
            message = dict(message, content=[
                {k: v for k, v in b.items() if k != ENDING_KEY}
                if isinstance(b, dict) and ENDING_KEY in b else b
                for b in content])
        stored.append(message)
    return stored


def save_conversation_pinned(messages: List[dict],
                             pinned_path: Optional[str] = None) -> bool:
    """Save *messages* to the file a caller loaded them from (PUX-01).

    ``save_conversation()`` with no path follows whatever scene ``hou.hipFile``
    points at NOW. A panel that loaded under scene A and saves after File >
    Open would write A's chat over scene B's store. The panel pins the path at
    load and saves through here. With no usable pinned path this is exactly
    the old unpinned call."""
    if isinstance(pinned_path, str) and pinned_path:
        return save_conversation(messages, path=pinned_path)
    return save_conversation(messages)


def same_store(path_a: Optional[str], path_b: Optional[str]) -> bool:
    """True when two conversation paths live in the same store directory."""
    if not path_a or not path_b:
        return False

    def norm(p):
        return os.path.normcase(os.path.abspath(os.path.dirname(p)))
    return norm(path_a) == norm(path_b)


# Stores this process has already followed into another folder: source store
# dir -> destination store dir (PUX-01b). Every panel pinned to a scene follows
# its Save As. The first carries the files (or parks the chat it finds there);
# a second must not park the first one's chat over the previous slot. A source
# previous the first left behind (the destination slot was taken) stays at the
# source: no later follower could carry it without parking over that slot.
# Recorded on every completed follow, even one that found nothing to carry or
# park (an empty or never-written source): its follow-up save still puts a chat
# at the destination. Dropped when a panel binds to the source store again.
_carried: dict = {}


def _store_key(path: str) -> str:
    return os.path.normcase(os.path.abspath(os.path.dirname(path)))


def _carry(src: str, dst: str) -> bool:
    if not os.path.exists(src):
        return False
    try:
        patiently(lambda: os.replace(src, dst))
    except OSError:
        shutil.move(src, dst)  # Save As to another drive
    return True


def move_conversation(src_path: str, dst_path: str) -> bool:
    """Carry a conversation store to the folder a scene was saved into (PUX-01b).

    Moves ``conversation.json``, its owner sidecar and the parked
    ``conversation.previous.json`` from beside *src_path* to beside *dst_path*.
    Same folder: nothing to do. A conversation already at the destination is
    parked into the destination's previous slot, never overwritten (an older
    previous there is kept under a timestamped name); the source's own previous
    then stays where it is. A second panel following the same Save As finds
    its store already carried here and changes nothing, even when that source
    previous was left behind or there was nothing at the source to carry, so
    the destination previous slot survives.
    Best-effort: returns ``True`` if anything moved.
    """
    if not src_path or not dst_path or same_store(src_path, dst_path):
        return False
    src_prev, dst_prev = previous_path(src_path), previous_path(dst_path)
    src_key, dst_key = _store_key(src_path), _store_key(dst_path)
    moved = False
    try:
        os.makedirs(os.path.dirname(dst_path), exist_ok=True)
        with _turn(src_path, dst_path):
            if _carried.get(src_key) == dst_key and not os.path.exists(src_path):
                return False
            parked = os.path.exists(dst_path)
            if parked:
                _keep_aside(dst_prev)       # never overwrite a parked chat
                _carry(dst_path, dst_prev)
                _carry(_owner_path(dst_path), _owner_path(dst_prev))
            pairs = [(src_path, dst_path),
                     (_owner_path(src_path), _owner_path(dst_path))]
            if not os.path.exists(dst_prev):
                pairs += [(src_prev, dst_prev),
                          (_owner_path(src_prev), _owner_path(dst_prev))]
            for src, dst in pairs:
                moved = _carry(src, dst) or moved
            # Recorded even when nothing moved: the follow-up save writes this
            # panel's chat here, and a later follower must not park it.
            _carried[src_key] = dst_key
            if src_path in _unread:     # still unread where it is now
                _unread.discard(src_path)
                _unread.add(dst_path)
    except OSError as exc:
        logger.warning("session store: move %s -> %s failed: %s",
                       src_path, dst_path, exc)
    return moved


def load_conversation(path: Optional[str] = None) -> List[dict]:
    """Restore the persisted conversation, or ``[]`` if there is none.

    A missing file (fresh scene / first run) returns ``[]``. A corrupt or
    non-list file returns ``[]`` and warns — a damaged store degrades to a
    fresh session rather than crashing the panel on reopen.
    """
    with _lock:
        return _load(conversation_path(path))


def _load(target: str) -> List[dict]:
    """``load_conversation`` for a caller that holds ``_lock``."""
    def read():
        with open(target, "r", encoding="utf-8") as fh:
            return json.load(fh)
    try:
        data = patiently(read)
    except FileNotFoundError:
        _unread.discard(target)
        return []
    except (ValueError, OSError) as exc:     # ValueError: bad JSON or bad bytes
        _unread.add(target)
        logger.warning("session store: load failed (%s): %s — starting fresh",
                       target, exc)
        return []
    if not isinstance(data, list):
        _unread.add(target)
        logger.warning("session store: stored conversation is %s, not a list — "
                       "starting fresh", type(data).__name__)
        return []
    _unread.discard(target)
    return data


def has_conversation(path: Optional[str] = None) -> bool:
    """True when a persisted conversation with at least one message exists."""
    return len(load_conversation(path)) > 0


def clear_conversation(path: Optional[str] = None) -> bool:
    """Delete the persisted conversation. Returns ``True`` if a file was
    removed, ``False`` if there was nothing to remove. Best-effort."""
    target = conversation_path(path)
    try:
        with _turn(target):
            os.remove(target)
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        logger.warning("session store: clear failed (%s): %s", target, exc)
        return False


# ---------------------------------------------------------------------------
# Boot-scoped ownership (W7-SESSCOPE, Joe word 2026-08-16)
# ---------------------------------------------------------------------------
# The disk store above survives EVERYTHING by design - widget death, the pypanel
# module flush, and full Houdini restarts. g5 wants the first two and not the
# third: close/reopen must reattach (P0.3 stays dead), but a NEW Houdini boot
# should start clean without destroying the old work. The mechanism is an owner
# stamp: a token minted once per host process, stored OUTSIDE the synapse.*
# namespace (hou.session in Houdini, builtins headless) so it survives the
# module flush but dies with the process - exactly the boot lifetime. A scoped
# load compares stamps: same boot -> reattach; different boot -> the current
# conversation is PARKED to a 'previous' slot (never deleted) and the panel
# starts clean, with restore_previous_conversation() as the one-call undo.

_OWNER_SUFFIX = ".owner.json"
_PREVIOUS_FILENAME = "conversation.previous.json"
_BOOT_ATTR = "__synapse_boot_token__"


def _boot_token(token: Optional[str] = None) -> str:
    """The per-host-process boot token. Explicit *token* wins (tests)."""
    if token:
        return token
    host = None
    if _HOU_AVAILABLE and hou is not None:
        host = getattr(hou, "session", None)
    if host is None:
        import builtins as host  # type: ignore[no-redef]
    tok = getattr(host, _BOOT_ATTR, None)
    if not tok:
        import uuid
        tok = uuid.uuid4().hex
        try:
            setattr(host, _BOOT_ATTR, tok)
        except Exception:
            pass
    return tok


def _owner_path(target: str) -> str:
    return target + _OWNER_SUFFIX


def previous_path(path: Optional[str] = None) -> str:
    """The parked-previous slot beside the active conversation."""
    return os.path.join(os.path.dirname(conversation_path(path)),
                        _PREVIOUS_FILENAME)


def _write_owner(target: str, token: Optional[str] = None) -> None:
    """Stamp *target*'s owner sidecar with the current boot token. A refusal raises."""
    opath = _owner_path(target)
    tmp = "%s.%d.tmp" % (opath, os.getpid())
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"boot": _boot_token(token)}, fh)
    patiently(lambda: os.replace(tmp, opath))
    if token is None:       # this process's own, not one a caller named
        _stamped().add(_boot_token())


def _read_owner(target: str) -> Optional[str]:
    """The boot token on *target*, or None when there is none or it makes no sense.
    A stamp that is there but held raises: whose chat it is must not be guessed."""
    def read():
        with open(_owner_path(target), "r", encoding="utf-8") as fh:
            return json.load(fh)
    try:
        data = patiently(read)
    except (FileNotFoundError, ValueError):
        return None
    return data.get("boot") if isinstance(data, dict) else None


def load_conversation_scoped(path: Optional[str] = None,
                             token: Optional[str] = None):
    """Boot-scoped restore. Returns ``(messages, scope)`` where scope is one of
    ``"same_boot"`` (reattached - the close/reopen case), ``"empty"`` (nothing
    stored), or ``"previous_parked"`` (a conversation from an earlier boot -
    or with no owner stamp, the legacy case - was moved to the previous slot
    and the caller starts clean). The slot always holds the most recent prior
    boot's work; an older one there is kept beside it under a timestamped
    name, never overwritten."""
    target = conversation_path(path)
    _carried.pop(_store_key(target), None)  # bound afresh: no longer a follower
    if not os.path.exists(target):
        _unread.discard(target)
        return [], "empty"
    messages: List[dict] = []
    prev = previous_path(path)
    try:
        with _turn(target):
            messages = _load(target)
            if not messages:
                return [], ("unreadable" if target in _unread else "empty")
            if _read_owner(target) == _boot_token(token):
                return messages, "same_boot"
            # An older parked conversation is kept beside the slot under a
            # timestamped name, never overwritten.
            _keep_aside(prev)
            patiently(lambda: os.replace(target, prev))
            try:
                os.replace(_owner_path(target), _owner_path(prev))
            except OSError:
                pass
    except _NoTurn as exc:
        logger.warning("session store: open got no turn (%s): %s", target, exc)
        with contextlib.suppress(OSError):
            if _read_owner(target) == _boot_token(token):
                messages = load_conversation(path)
        if not messages:
            _unread.add(target)     # the panel says it is kept: the next save must keep it
        # Somebody else's chat is not taken for this panel's own.
        return messages, "same_boot" if messages else "unreadable"
    except OSError as exc:
        logger.warning("session store: park failed (%s): %s - loading as-is",
                       target, exc)
        messages = messages or load_conversation(path)
        return messages, ("same_boot" if messages else
                          "unreadable" if target in _unread else "empty")
    return [], "previous_parked"


def has_previous_conversation(path: Optional[str] = None) -> bool:
    """True when a parked previous-boot conversation exists."""
    return os.path.exists(previous_path(path))


def _keep_aside(prev: str, stem: Optional[str] = None) -> Optional[str]:
    """Move an occupied parked slot (and its owner sidecar) to a timestamped
    name beside it, so the slot can take a newer conversation without ever
    overwriting one. *stem* names it after another file. Returns the kept path, or ``None`` when the slot was
    empty. Caller holds ``_lock``; an ``OSError`` propagates."""
    if not os.path.exists(prev):
        return None
    tag = time.strftime("%Y%m%dT%H%M%S")
    base = (stem or prev)[:-len(".json")]
    keep = base + "." + tag + ".json"
    n = 1
    while os.path.exists(keep):
        keep = base + ".%s-%d.json" % (tag, n)
        n += 1
    patiently(lambda: os.replace(prev, keep))
    try:
        if os.path.exists(_owner_path(prev)):
            os.replace(_owner_path(prev), _owner_path(keep))
    except OSError:
        pass
    return keep


def park_current_conversation(path: Optional[str] = None) -> bool:
    """Move this boot's saved conversation to the parked slot, for New conversation.

    ``restore_previous_conversation`` brings it back. An older one in the slot is kept
    beside it under a timestamped name. Returns ``False`` when nothing is saved here.
    An ``OSError`` means nothing was parked: whatever moved is put back first."""
    target, prev = conversation_path(path), previous_path(path)
    with _turn(target):
        if not _holds_a_chat(target):
            return False
        if _read_owner(target) not in _stamped() | {_boot_token()}:
            raise OSError(errno.EACCES, "another Houdini saved its chat here")
        aside = _keep_aside(prev)
        try:
            patiently(lambda: os.replace(target, prev))
        except OSError:
            if aside:
                with contextlib.suppress(OSError):
                    _carry(aside, prev)
                    _carry(_owner_path(aside), _owner_path(prev))
            raise
        with contextlib.suppress(OSError):
            _carry(_owner_path(target), _owner_path(prev))
    return True


def restore_previous_conversation(path: Optional[str] = None,
                                  token: Optional[str] = None) -> List[dict]:
    """Move the parked previous conversation back to the active slot, stamp it
    with the CURRENT boot token, and return its messages ([] if none parked).

    A SWAP, never an overwrite: an active conversation already on disk moves
    into the parked slot, so Restore run again brings it back. On an I/O
    error midway, whatever moved is put back and ``[]`` is returned."""
    prev = previous_path(path)
    target = conversation_path(path)
    if not os.path.exists(prev):
        return []
    try:
        with _turn(target):
            return _swap_in(prev, target, token)
    except OSError as exc:
        logger.warning("session store: restore failed (%s): %s", prev, exc)
        return []


def _swap_in(prev: str, target: str, token: Optional[str]) -> List[dict]:
    """``restore_previous_conversation`` for a caller that has the turn."""
    # A parked file that does not read as a conversation stays where it
    # is: moved into the active slot, the next save would overwrite it.
    try:
        with open(prev, "r", encoding="utf-8") as fh:
            parked = json.load(fh)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        logger.warning("session store: parked conversation unreadable (%s): %s",
                       prev, exc)
        return []
    if not isinstance(parked, list) or not parked:
        logger.warning("session store: parked conversation is empty or not a "
                       "list (%s); left in place", prev)
        return []
    # No stamp while the two change places: a chat whose owner is not known is kept
    # aside by the next save, where a wrong stamp would let it be written over.
    with contextlib.suppress(FileNotFoundError):
        patiently(lambda: os.remove(_owner_path(target)))
    # Whatever stops this halfway, a chat is under a name that is kept, never a spare one.
    # An empty chat is not one to park: Restore would then find it, and nothing to bring back.
    aside = _keep_aside(target, stem=prev) if _holds_a_chat(target) else None
    try:
        patiently(lambda: os.replace(prev, target))
    except OSError:
        if aside:
            with contextlib.suppress(OSError):
                patiently(lambda: os.replace(aside, target))
        raise
    if aside:
        try:
            patiently(lambda: os.replace(aside, prev))
        except OSError as exc:
            logger.warning("session store: the chat before Restore stays in %s: %s", aside, exc)
    _unread.discard(target)
    try:
        _write_owner(target, token)
    except OSError as exc:
        logger.warning("session store: owner stamp failed (%s): %s", target, exc)
    return parked
