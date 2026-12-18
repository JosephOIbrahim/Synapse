"""Verify child names so a partial build never masquerades as an existing asset."""

import logging

_log = logging.getLogger(__name__)


def missing_child_names(container, expected):
    """Names from ``expected`` absent from ``container``'s children.

    Returns ``None`` when the child list cannot be read -- the caller must
    report ``incomplete`` rather than assume the chain is present.
    """
    try:
        names = {child.name() for child in container.children()}
    except Exception as exc:  # noqa: BLE001 -- unreadable is reported, not assumed away
        _log.debug("could not read children of %r: %s", container, exc)
        return None
    return [name for name in expected if name not in names]
