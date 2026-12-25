"""Compensation within a single open creation group. Never advance global history."""

import logging

from .manual_history import PARTIAL


def warn_partial(exc, detail=""):
    """Keep exception types, receipts and outcome codes intact at the command boundary."""
    if not getattr(exc, "synapse_partial", None):
        exc.synapse_partial = detail if PARTIAL in detail else (detail + " " + PARTIAL).strip()


def failure_text(exc, message=None):
    text = str(exc) if message is None else message
    # ``synapse_cause`` only explains a refusal; ``synapse_partial`` also marks the
    # outcome as uncertain (a batch stops there and will not re-run the step).
    for name in ("synapse_cause", "synapse_partial"):
        hint = getattr(exc, name, "")
        if isinstance(hint, str) and hint:
            text = f"{hint} {text}"
    return text


class CreatedNodes:
    """Record only fresh handles returned synchronously, never paths or existing inputs."""

    def __init__(self):
        self._nodes = []

    def __enter__(self):
        return self

    def __call__(self, node):
        if node is not None:
            self._nodes.append(node)
        return node

    def release(self):
        """Stop removing these handles before an external definition or rewire can own them."""
        self._nodes.clear()

    def __exit__(self, kind, error, traceback):
        if error is None:
            return
        residue = []
        for node in reversed(self._nodes):
            path = "<new node>"
            try:
                path = node.path()
                parent, name = node.parent(), node.name()
                node.destroy()
                # Only verify by name. Never use a lookup result as a removal target.
                if parent.node(name) is not None:
                    residue.append(path)
            except Exception as exc:
                logging.getLogger(__name__).warning("Could not verify cleanup of %s: %s", path, exc)
                residue.append(path)
        if residue:
            warn_partial(error, "Cleanup incomplete. Inspect " + ", ".join(map(str, residue)) + ".")
