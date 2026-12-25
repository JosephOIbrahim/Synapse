"""One writer at a time on a file that two programs save. Standard library only.

The lock is on ``<file>.lock`` and the system drops it when its owner dies, so a
crash leaves nothing to clean up. Waiting is short and bounded: when another
program keeps the lock, ``PermissionError`` is raised, which callers already
treat as a save to try again. Where a drive can't lock at all (some network
shares) the write goes on unlocked, as before. Such a drive may also answer "access
denied", the same as a lock someone holds, so a file this process never got a lock on
is written after the wait.
"""

from __future__ import annotations

import contextlib
import errno
import logging
import os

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


@contextlib.contextmanager
def locked(path):
    """Hold the lock for ``path``. Not reentrant."""
    try:
        fd = os.open(str(path) + ".lock", os.O_RDWR | os.O_CREAT, 0o666)
    except OSError:     # a folder that can't be written: the write itself says so
        yield
        return
    try:
        try:
            patiently(lambda: _take(fd), 0.1 if str(path) in _refused - _granted else PATIENCE)
            _granted.add(str(path))
        except PermissionError:
            if str(path) in _granted:
                raise
            _refused.add(str(path))
            logger.warning("no lock on %s after %.0f s; saving without one", path, PATIENCE)
        yield
    finally:
        _release(fd)
