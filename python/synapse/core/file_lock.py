"""One writer at a time on a file that two programs save. Standard library only.

The lock is on ``<file>.lock`` and the system drops it when its owner dies, so a
crash leaves nothing to clean up. Waiting is short and bounded: when another
program keeps the lock, ``PermissionError`` is raised, which callers already
treat as a save to try again. Where a drive can't lock at all (some network
shares) the write goes on unlocked, as before.
"""

from __future__ import annotations

import contextlib
import errno
import logging
import os

from .patient_write import patiently

logger = logging.getLogger("synapse.file_lock")
_BUSY = (errno.EACCES, errno.EAGAIN, errno.EDEADLK)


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
        patiently(lambda: _take(fd))
        yield
    finally:
        _release(fd)
