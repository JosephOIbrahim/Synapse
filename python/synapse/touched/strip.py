"""Take SYNAPSE's records out of the open scene, for a file that leaves without them.

The two user-data entries go, and the words of a request in SYNAPSE's own sticky notes and shot setups. This computer's log
stays. User data sits on the node, not in a take, so takes need no visit of their own (not confirmed in Houdini).
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from ..core import undo_record
from ..server.deep_hands import is_shut
from . import inline, record, request_code, request_notes, usd_history

_log = logging.getLogger(__name__)


def strip(hou: Any) -> Dict[str, list]:
    """``{"cleared": [paths], "left": [(path, why)]}``: one undo step over every node that can be
    reached. ``left`` also names what couldn't be looked into."""
    cleared, left = [], []
    with undo_record.build("SYNAPSE: strip records", hou.undos):
        histories, reasons = [], []
        waiting = [hou.node("/")]
        while waiting:
            node = waiting.pop()
            path = node.path()
            try:
                _load(node)
                waiting.extend(node.children())
            except Exception as exc:  # noqa: BLE001 -- named, and the walk goes on
                _log.debug("strip: %s not opened", path, exc_info=True)
                left.append((path, "what is inside it couldn't be read (%s)" % type(exc).__name__))
            if node.userData(usd_history.KEY) is not None:
                histories.append(node)
            _clear(node, path, cleared, left)
            _clear_notes(node, path, cleared, left)
            request_code.look(node, reasons, left)
        for node in histories:
            path = node.path()
            if is_shut(node):
                left.append((path, "it writes the history into the USD, and it is inside a locked asset, so it stays"))
            else:
                left += inline.take_out(node)
                cleared.append(path)
        done, unreached = request_code.clean(hou, reasons)
        cleared.extend(done)
        left.extend(unreached)
    return {"cleared": sorted(set(cleared)), "left": sorted(left)}


def _load(node) -> None:
    """An asset whose inside hasn't loaded would hide its records."""
    asset = getattr(node, "isDelayedDefinition", None)
    if asset is not None and asset():
        node.syncDelayedDefinition()


def _clear(node, path, cleared, left) -> None:
    try:
        keys = [k for k in (record.KEY, record.SCENE_KEY) if node.userData(k) is not None]
        if not keys:
            return
        owner = _asset_above(node)
        if is_shut(node):           # writing there raises nothing, and is gone when the scene is opened again
            left.append((path, "it is part of the contents of the asset %s, which is locked, so the record stays" % owner))
            return
        for key in keys:
            node.destroyUserData(key)
        cleared.append(path)
        if owner:
            left.append((path, "removed here, but the definition of %s may still hold it until the "
                               "asset is saved" % owner))
    except Exception as exc:  # noqa: BLE001
        _log.debug("strip: %s not cleared", path, exc_info=True)
        owner = None
        try:
            owner = _asset_above(node)
        except Exception:  # noqa: BLE001
            _log.debug("strip: no asset found above %s", path, exc_info=True)
        why = "it is part of the contents of the asset %s, which is locked" % owner if owner \
            else "its record couldn't be removed (%s)" % type(exc).__name__
        left.append((path, why))


def _clear_notes(node, path, cleared, left) -> None:
    try:
        if not node.isNetwork():
            return
        done, unreached = request_notes.forget(node)
        cleared.extend(done)
        left.extend(unreached)
        owner = _asset_above(node) if done else ""
        if owner:
            left.append((path, "its notes are cleared here, but the definition of %s may still hold the words "
                               "until the asset is saved" % owner))
    except Exception as exc:  # noqa: BLE001
        _log.debug("strip: notes in %s not cleared", path, exc_info=True)
        left.append((path, "words of a request in its sticky notes couldn't be removed (%s)" % type(exc).__name__))


def _asset_above(node) -> str:
    """The nearest asset whose definition holds this node, or "". A node in an asset's editable
    network is saved with the scene."""
    editable = getattr(node, "isEditableInsideLockedHDA", None)
    if editable is not None and editable():
        return ""
    above = node.parent()
    for _ in range(64):  # as in capture: never loop for ever on a stand-in
        if above is None:
            break
        if above.type().definition() is not None:
            return above.path()
        above = above.parent()
    return ""
