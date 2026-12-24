"""Try a refused file write again for half a second.

On Windows a virus scanner, an indexer or a backup tool can hold a file open
for a moment, and replacing it then fails with "Access is denied" (seen about
once in 40 runs of the memory tests on one machine, on 5.106.0 and 5.107.0).
The next try a few hundredths of a second later works. Standard library only.
"""

from __future__ import annotations

import time
from typing import Callable, TypeVar

T = TypeVar("T")

#: Seconds to keep trying before the refusal is reported.
PATIENCE = 0.5
_FIRST_WAIT = 0.01
_LONGEST_WAIT = 0.1


def refused(exc: BaseException) -> bool:
    """True when ``exc``, or what caused it, is a "someone holds that file" refusal."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        if isinstance(exc, PermissionError):
            return True
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__
    return False


def patiently(action: Callable[[], T], patience: float = PATIENCE) -> T:
    """Run ``action`` again while it is refused, for up to ``patience`` seconds.
    The last refusal is raised; any other error is raised at once. ``action``
    must be safe to repeat: a refused try has changed nothing."""
    deadline, wait = time.monotonic() + patience, _FIRST_WAIT
    while True:
        try:
            return action()
        except Exception as exc:
            left = deadline - time.monotonic()
            if left <= 0 or not refused(exc):
                raise
        time.sleep(min(wait, left))
        wait = min(wait * 2, _LONGEST_WAIT)
