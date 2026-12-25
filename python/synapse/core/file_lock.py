"""One writer at a time on a file that two programs save. Standard library only.

The lock is on ``<file>.lock`` and the system drops it when its owner dies, so a
crash leaves nothing to clean up. Waiting is short and bounded: when another
program keeps the lock, ``PermissionError`` is raised, which callers already
treat as a save to try again. Where a drive can't lock at all (some network
shares) the write goes on unlocked, as before. Such a drive may also answer "access
denied", the same as a lock someone holds, so after a refusal a file of our own is
tried beside it: if that one can be locked, the drive can, and someone has the first.
"""

from __future__ import annotations

import contextlib
import errno
import logging
import os
import threading

from .patient_write import patiently

logger = logging.getLogger("synapse.file_lock")
_BUSY = (errno.EACCES, errno.EAGAIN, errno.EDEADLK)
#: A whole save of 20,000 records holds the lock for about 0.8 s.
PATIENCE = 2.0
#: Files whose drive has granted this process a lock: a refusal there means someone has it.
_granted: set = set()
_refused: set = set()       # never granted, and waited for once: not worth the wait each time


def _release(fd: int) -> None:
    """Closing frees the lock; Windows asks for an explicit unlock first."""
    if os.name == "nt":
        import msvcrt
        with contextlib.suppress(OSError):
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    os.close(fd)


def _take(fd: int) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in _BUSY:
            raise PermissionError(exc.errno, "another program is saving this file") from exc
        logger.debug("this drive cannot lock files: %s", exc)


def _drive_locks(path) -> bool:
    """Can this drive lock a file nobody else knows of?"""
    own = "%s.%d-%d.lock" % (path, os.getpid(), threading.get_ident())
    try:
        fd = os.open(own, os.O_RDWR | os.O_CREAT, 0o666)
    except OSError:
        return False
    try:
        _take(fd)
        return True
    except PermissionError:
        return False
    finally:
        _release(fd)
        with contextlib.suppress(OSError):
            os.remove(own)


@contextlib.contextmanager
def locked(path, patience=PATIENCE):
    """Hold the lock for ``path``, waited for up to ``patience`` seconds. Not reentrant."""
    try:
        try:
            fd = os.open(str(path) + ".lock", os.O_RDWR | os.O_CREAT, 0o666)
        except PermissionError:     # another user's lock file in a shared folder: reading it is enough
            fd = os.open(str(path) + ".lock", os.O_RDONLY)
    except OSError:     # a folder that can't be written: the write itself says so
        yield
        return
    try:
        try:
            patiently(lambda: _take(fd), 0.1 if str(path) in _refused - _granted else patience)
            _granted.add(str(path))
        except PermissionError:
            if str(path) in _granted or _drive_locks(path):
                raise
            _refused.add(str(path))
            logger.warning("no lock on %s after %.0f s; saving without one", path, patience)
        yield
    finally:
        _release(fd)


def append(path, text: str, patience: float = 0.25) -> None:
    """Add ``text`` at the end of a file that several programs add to. On Windows an
    append is a seek and then a write, so two at once can land on each other. A line
    that has waited a moment is written anyway: a frozen program must not cost it."""
    with contextlib.ExitStack() as turn:
        try:
            turn.enter_context(locked(path, patience))
        except PermissionError:
            logger.debug("no turn on %s; adding to it anyway", path)
        with open(path, "a", encoding="utf-8") as stream:
            stream.write(text)
