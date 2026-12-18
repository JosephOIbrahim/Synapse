"""Read-only history snapshots age the receipt after a manual Houdini Undo.

Matching labels can describe different edits. No snapshot grants the panel
permission to move the artist's global history.
"""

import logging

logger = logging.getLogger(__name__)

# Top-level undo labels SYNAPSE writes: the bridge's "SYNAPSE: <tool>: {...}",
# tool-impl groups ("SYNAPSE: Create ...", "SYNAPSE insert ..."), and the
# handler-level "synapse_*" groups when a handler runs outside the bridge.
SYNAPSE_PREFIXES = ("SYNAPSE: ", "SYNAPSE ", "synapse_")


def hou_undos():
    """hou.undos inside Houdini; None headless (REVERT then refuses)."""
    try:
        import hou
        return hou.undos
    except Exception as exc:  # noqa: BLE001
        logger.debug("turn_revert: hou.undos unavailable: %s", exc)
        return None


def is_synapse_label(label) -> bool:
    return isinstance(label, str) and label.startswith(SYNAPSE_PREFIXES)


def snapshot(undos):
    """The undo stack's labels (next-to-undo first), or None if unreadable."""
    try:
        if undos is None or not undos.areEnabled():
            return None
        return tuple(undos.undoLabels())
    except Exception as exc:  # noqa: BLE001 -- unreadable history: REVERT will refuse
        logger.debug("turn_revert: undo labels unreadable: %s", exc)
        return None


def turn_entries(before, after):
    """Labels added on top of ``before`` to reach ``after`` (next-to-undo
    first), or None when ``after`` is not ``before`` plus new entries (the
    artist undid past the turn's start, or the stack was trimmed)."""
    if before is None or after is None:
        return None
    added = len(after) - len(before)
    if added < 0 or tuple(after[added:]) != tuple(before):
        return None
    return tuple(after[:added])


def turn_gone(before, after, now) -> bool:
    """True when the undo stack, read as ``now``, no longer holds the turn the
    way the turn left it (``before`` -> ``after``).

    That is what an artist's own undo does: the turn's step comes off the top
    and ``now`` stops ending in ``after``. Newer entries on top of the turn (a
    click in the network editor, a manual edit) do not make it gone: the step
    is still there, under them. This is only a receipt freshness hint.

    Only a readable history is evidence. A snapshot that is None, a turn whose
    record is not a clean extension, and a turn that left no step on the stack
    all answer False: nothing can be said to be gone.
    """
    if not turn_entries(before, after) or now is None:
        return False
    return turn_entries(after, now) is None


def _refused(reason):
    from synapse.core.manual_history import GUIDANCE
    return False, "REVERT refused. %s Nothing was changed. %s" % (reason, GUIDANCE)


def revert_turn(undos, before, after):
    """Label diagnostics are read-only, even when every label matches."""
    entries = turn_entries(before, after)
    if entries is None:
        return _refused("the undo history for that turn could not be read.")
    if not entries:
        return _refused("that turn left nothing on the undo stack.")
    foreign = [label for label in entries if not is_synapse_label(label)]
    if foreign:
        return _refused("something other than SYNAPSE was recorded during that turn (%s)."
                        % foreign[0])
    now = snapshot(undos)
    if now is None:
        return _refused("undo is disabled or unreadable right now.")
    newer = turn_entries(after, now)         # what sits on top of the turn now
    if newer is None:
        return _refused("the undo history changed after that turn.")
    if newer:
        return _refused('"%s" is above that turn in Undo history.' % newer[0])
    return _refused("SYNAPSE Revert is unavailable.")


def history_note():
    """Use a label rather than an action or a keyboard shortcut."""
    from synapse.core.manual_history import GUIDANCE
    from synapse.panel.designsystem import components as c
    note = c.label("Houdini Undo only", role="caption")
    note.setWordWrap(True)  # Keep narrow Review and receipt layouts inside their dock.
    note.setToolTip("SYNAPSE Revert is unavailable. " + GUIDANCE)
    note.setAccessibleDescription(note.toolTip())
    return note
