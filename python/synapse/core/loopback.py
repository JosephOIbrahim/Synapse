"""One address for the name ``localhost``: the one that was checked is the one that is used.

Windows gives ``::1`` first for that name. A model server listens on ``127.0.0.1`` as a rule, and there a
refused try takes about two seconds, so a check with a limit of two seconds ended before it reached the
server. The numeric address is tried first here, and the name is never looked up, so it can't lead off this
machine either.

A connection check finds out which of the two addresses answers on a port. If it succeeds, everything after it,
the chat too, goes to that address alone. When the server is gone from there, a request fails as for any server
that is down; it doesn't go on to whatever else may listen under the same name. Only another check that
succeeds moves it. (Outside ``panel``, whose modules are loaded anew when the panel is reopened.)
"""
from __future__ import annotations

import socket
import threading
import time

ADDRESSES = ("127.0.0.1", "::1")
#: How long the first address may take while there is another. A server on this machine opens at once.
FIRST_TRY_S = 1.0
_lock = threading.Lock()
_checked: "dict[int, str]" = {}                  # port -> the address the last good check spoke to
_now = threading.local()


class check:                                     # noqa: N801 -- reads as ``with loopback.check() as at``
    """While a check runs, on its thread only: its first request finds the address, the rest of it stays there."""

    def __enter__(self):
        self.found, self.before = {}, getattr(_now, "found", None)
        _now.found = self.found
        return self

    def __exit__(self, *_):
        _now.found = self.before

    def keep(self) -> None:
        """The check succeeded: from now on the name means what it found."""
        with _lock:
            _checked.update(self.found)


def _create(address, timeout=None, source_address=None):
    host, port = address
    if str(host).lower() != "localhost":
        return socket.create_connection(address, timeout, source_address)
    found = getattr(_now, "found", None)
    with _lock:
        known = _checked.get(port)
    if found is not None and port in found:
        tries = (found[port],)
    elif known and found is None:
        tries = (known,)
    else:
        tries = tuple(sorted(ADDRESSES, key=lambda one: one != known)) if known else ADDRESSES
    limited = isinstance(timeout, (int, float))
    end = time.monotonic() + timeout if limited else None
    for one in tries[:-1]:
        try:
            sock = socket.create_connection((one, port), min(timeout, FIRST_TRY_S) if limited else FIRST_TRY_S, source_address)
        except OSError:
            continue
        sock.settimeout(timeout if limited or timeout is None else socket.getdefaulttimeout())
        break
    else:
        one = tries[-1]
        sock = socket.create_connection((one, port), max(end - time.monotonic(), 0.05) if limited else timeout, source_address)
        if limited:
            sock.settimeout(timeout)
    if found is not None:
        found[port] = one
    return sock


def direct(conn):
    """``conn``, an ``http.client`` connection, with ``localhost`` opened by number. Other hosts open as before."""
    conn._create_connection = _create
    return conn


def forget() -> None:
    with _lock:
        _checked.clear()
