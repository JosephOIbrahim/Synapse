"""Building inside locked Houdini assets: redirect, unlock, or refuse.

A locked HDA (a SOP Create LOP, a Component Geometry LOP, any locked digital
asset) refuses ``createNode`` and ``setInput`` inside it with
``hou.PermissionError: Cannot create a node inside a locked asset``. A model
that is only told that retries the same call; one live turn made four in a
row and never found ``<sopcreate>/sopnet/create``, the network the SOP Create
exists to hold. This module is the one source of truth for what SYNAPSE does
instead:

1. **Redirect** -- the parent is a compound LOP with a known editable network
   inside (``COMPOUND_ENTRY_POINTS``): build there, and say so in the reply.
2. **Unlock** -- any other locked asset, when ``unlock_locked_assets`` allows
   it: ``allowEditingOfContents()`` on the asset, inside the caller's undo
   group, and the reply names the node that was unlocked.
3. **Refuse** -- the setting is off, or the asset's type is in
   ``NEVER_UNLOCK_TYPES``: a clear error naming the node, its editable
   networks, and how to allow the unlock.

hou-free by construction: every Houdini call goes through the node object the
caller hands in, so the module imports and tests without Houdini.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from ..core.errors import SynapseUserError

_log = logging.getLogger(__name__)

# User-editable islands inside locked Solaris compound LOPs, relative to the
# compound node. Everything else inside these HDAs is locked machinery that
# floods a flat traversal (a fresh componentoutput carries 93 internal nodes).
# Verified live on Houdini 22.0.400 (hython probe, 2026-08-15); documented in
# rag/skills/houdini21-reference/solaris_compound_node_anatomy.md.
#
# materiallibrary is NOT here: it is not a locked compound. The same anatomy
# doc records a fresh one as an empty Vop-context container with 0 children,
# and _handle_create_node has always created its MaterialX shader and UV
# reader directly inside a new materiallibrary.
COMPOUND_ENTRY_POINTS: Dict[str, Tuple[str, ...]] = {
    "componentgeometry": ("sopnet/geo",),
    "componentmaterial": ("edit",),
    "componentoutput": ("extras",),
    "sopcreate": ("sopnet/create",),
}

# Locked assets SYNAPSE never unlocks, whatever the setting says. Unlocking an
# instance detaches it from its definition; for these the surrounding network
# is machinery the asset's own parms drive (componentgeometry's Fix SOP Outputs
# button recreates the output nodes; the anatomy doc calls everything outside
# the editable islands "locked machinery -- read it for understanding, never
# edit it"). Each one already has an editable network to build in, so an
# unlock is never needed: a build that cannot use the entry point is refused.
# Seeded only with types the repo documents; add a type with its evidence.
NEVER_UNLOCK_TYPES = frozenset(COMPOUND_ENTRY_POINTS)

# One setting decides what happens to a locked asset that has no editable
# network: unlock it (True) or refuse and say how to allow it (False).
# Precedence: the per-call ``unlock_locked_assets`` argument, then the
# environment variable, then the panel settings file key, then this default.
UNLOCK_SETTING = "unlock_locked_assets"
UNLOCK_ENV_VAR = "SYNAPSE_UNLOCK_LOCKED_ASSETS"
UNLOCK_LOCKED_ASSETS_DEFAULT = True

_TRUE = ("1", "true", "yes", "on")
_FALSE = ("0", "false", "no", "off")

_LOCKED_TEXT = "locked asset"


def is_locked_hda(node) -> bool:
    """True only when the node is a genuinely locked HDA.

    Strict identity check: hou returns a real bool, while permissive test
    mocks return truthy MagicMocks that must not read as locked.
    """
    try:
        return node.isLockedHDA() is True
    except Exception as exc:  # noqa: BLE001 -- not an OP node, or no hou: not locked
        _log.debug("locked_hda: %s", exc)
        return False


def _inside_locked(node) -> bool:
    """True when ``node`` sits inside a locked asset and is not one of its
    editable islands. Same strict-bool rule as :func:`is_locked_hda`."""
    try:
        if node.isInsideLockedHDA() is not True:
            return False
        return node.isEditableInsideLockedHDA() is not True
    except Exception as exc:  # noqa: BLE001
        _log.debug("locked_hda: %s", exc)
        return False


def type_base(node) -> str:
    """The node's type name without namespace version (``sopcreate::2.0``
    reads ``sopcreate``)."""
    try:
        name = node.type().name()
    except Exception as exc:  # noqa: BLE001
        _log.debug("locked_hda: %s", exc)
        return ""
    return str(name).split("::")[0] if isinstance(name, str) else ""


def edit_entry_points(node) -> List[str]:
    """Absolute paths of the editable networks inside ``node`` that exist."""
    found: List[str] = []
    for rel in COMPOUND_ENTRY_POINTS.get(type_base(node), ()):
        try:
            sub = node.node(rel)
        except Exception as exc:  # noqa: BLE001
            _log.debug("locked_hda: %s", exc)
            sub = None
        if sub is not None:
            try:
                found.append(sub.path())
            except Exception as exc:  # noqa: BLE001
                _log.debug("locked_hda: %s", exc)
                pass
    return found


def locked_owner(node):
    """The locked asset that makes ``node`` uneditable, or None.

    ``node`` itself when it is a locked HDA; otherwise, for a node inside a
    locked asset (and not one of its editable islands), the nearest locked
    ancestor."""
    if is_locked_hda(node):
        return node
    if not _inside_locked(node):
        return None
    current = node
    for _ in range(64):   # a network deeper than this is not a real scene
        try:
            current = current.parent()
        except Exception as exc:  # noqa: BLE001
            _log.debug("locked_hda: %s", exc)
            return None
        if current is None:
            return None
        if is_locked_hda(current):
            return current
    return None


def _bool_text(raw) -> Optional[bool]:
    if not isinstance(raw, str):
        return None
    text = raw.strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    return None


def _settings_value() -> Optional[bool]:
    """The ``unlock_locked_assets`` key from the panel settings file, if it
    holds a bool. Read fresh: a settings change takes effect on the next call."""
    try:
        from ..panel.settings import load_settings
        value = load_settings().get(UNLOCK_SETTING)
    except Exception as exc:  # noqa: BLE001 -- unreadable settings: fall through
        _log.debug("locked_hda: %s", exc)
        return None
    return value if isinstance(value, bool) else None


def unlock_allowed(per_call=None) -> bool:
    """Whether a locked asset with no editable network may be unlocked.

    ``per_call`` (a bool from the tool call) wins; then
    ``SYNAPSE_UNLOCK_LOCKED_ASSETS``; then the settings file key; then
    ``UNLOCK_LOCKED_ASSETS_DEFAULT``."""
    if isinstance(per_call, bool):
        return per_call
    env = _bool_text(os.environ.get(UNLOCK_ENV_VAR, ""))
    if env is not None:
        return env
    stored = _settings_value()
    if stored is not None:
        return stored
    return UNLOCK_LOCKED_ASSETS_DEFAULT


def read_per_call(payload: Dict) -> Optional[bool]:
    """The per-call override from a payload: True, False, or None (absent)."""
    if UNLOCK_SETTING not in payload or payload.get(UNLOCK_SETTING) is None:
        return None
    value = payload[UNLOCK_SETTING]
    if not isinstance(value, bool):
        raise SynapseUserError("%s must be a boolean" % UNLOCK_SETTING)
    return value


def is_locked_asset_error(exc: BaseException) -> bool:
    """True for Houdini's 'Cannot create a node inside a locked asset' (and
    the same refusal for wiring/editing)."""
    return _LOCKED_TEXT in str(exc).lower()


def _path(node) -> str:
    try:
        return node.path()
    except Exception as exc:  # noqa: BLE001
        _log.debug("locked_hda: %s", exc)
        return "<unknown>"


def refusal(owner, reason: str = "") -> SynapseUserError:
    """The error for a build the setting or the denylist does not allow.

    Names the node, says it is a locked asset, lists its editable networks,
    and says how to allow the unlock."""
    path = _path(owner)
    points = edit_entry_points(owner)
    parts = ["%s is a locked asset, so nothing can be created or wired "
             "inside it." % path]
    if reason:
        parts.append(reason)
    if points:
        parts.append("Build in its editable network instead: %s."
                     % ", ".join(points))
    if type_base(owner) in NEVER_UNLOCK_TYPES:
        suggestion = ("Use the editable network named above as the parent. "
                      "Nothing was created.")
    else:
        suggestion = ("Nothing was created. To unlock it (Allow Editing of "
                      "Contents), pass %s=true on this call, or set %s=1 / "
                      "the panel setting %s to true."
                      % (UNLOCK_SETTING, UNLOCK_ENV_VAR, UNLOCK_SETTING))
    return SynapseUserError(" ".join(parts), suggestion=suggestion)


def enrich_locked_error(node, exc: BaseException) -> SynapseUserError:
    """Houdini's bare locked-asset refusal, with the asset that caused it and
    its editable networks named."""
    owner = locked_owner(node) or node
    return refusal(owner, reason="Houdini said: %s." % str(exc).strip().rstrip("."))


class ParentPlan:
    """Where a create goes, and what must happen first.

    ``node`` is the network to build in. ``unlock`` is the asset to unlock
    inside the caller's undo group (None for no unlock). ``note`` is the
    sentence for the reply. ``requested`` is the path the caller asked for."""

    __slots__ = ("node", "requested", "unlock", "note", "redirected")

    def __init__(self, node, requested: str, unlock=None, note: str = "",
                 redirected: bool = False):
        self.node = node
        self.requested = requested
        self.unlock = unlock
        self.note = note
        self.redirected = redirected

    @property
    def changed(self) -> bool:
        return self.redirected or self.unlock is not None

    def apply(self) -> None:
        """Unlock, when planned. Call INSIDE the caller's undo group, so the
        artist's one Ctrl+Z takes the unlock back with the build."""
        if self.unlock is not None:
            self.unlock.allowEditingOfContents()

    def receipt(self, dry_run: bool = False) -> Dict[str, Any]:
        """The ``parent_resolution`` block for the reply."""
        out: Dict[str, Any] = {"requested": self.requested,
                               "used": _path(self.node), "note": self.note}
        if self.unlock is not None:
            out["unlocked" if not dry_run else "would_unlock"] = _path(self.unlock)
        return out


def plan_parent(node, per_call=None, *, allow_redirect: bool = True) -> ParentPlan:
    """Decide where a create under ``node`` goes. Raises the refusal.

    No Houdini state changes here: an unlock is only planned, and the caller
    applies it inside its undo group (:meth:`ParentPlan.apply`).
    ``allow_redirect=False`` is for edits to nodes that already exist in
    ``node`` (a wire): they cannot move to another network, so only the unlock
    or the refusal applies."""
    requested = _path(node)
    owner = locked_owner(node)
    if owner is None:
        return ParentPlan(node, requested)

    if owner is node and allow_redirect:
        points = edit_entry_points(node)
        if points:
            target = None
            for rel in COMPOUND_ENTRY_POINTS.get(type_base(node), ()):
                try:
                    target = node.node(rel)
                except Exception as exc:  # noqa: BLE001
                    _log.debug("locked_hda: %s", exc)
                    target = None
                if target is not None:
                    break
            if target is not None:
                return ParentPlan(
                    target, requested, redirected=True,
                    note="built inside %s (the editable network of %s, a "
                         "locked asset)" % (_path(target), requested))

    if type_base(owner) in NEVER_UNLOCK_TYPES:
        raise refusal(owner, reason="SYNAPSE never unlocks a %s: its inside is "
                                    "regenerated from its own parameters."
                      % type_base(owner))
    if not unlock_allowed(per_call):
        raise refusal(owner, reason="Unlocking locked assets is switched off.")
    return ParentPlan(
        node, requested, unlock=owner,
        note="unlocked %s (Allow Editing of Contents) to build inside it"
             % _path(owner))


def resolve_moved_path(hou_mod, path: str):
    """A node path that does not exist, found inside an editable network.

    A node created through a redirect lives at ``<compound>/sopnet/create/box1``
    but a model may still name it ``<compound>/box1``. Returns
    ``(node, note)`` or ``(None, "")``."""
    if not isinstance(path, str) or "/" not in path.strip("/"):
        return None, ""
    parent_path, _, leaf = path.rstrip("/").rpartition("/")
    try:
        parent = hou_mod.node(parent_path)
    except Exception as exc:  # noqa: BLE001
        _log.debug("locked_hda: %s", exc)
        return None, ""
    if parent is None or not is_locked_hda(parent):
        return None, ""
    for rel in COMPOUND_ENTRY_POINTS.get(type_base(parent), ()):
        try:
            found = parent.node(rel + "/" + leaf)
        except Exception as exc:  # noqa: BLE001
            _log.debug("locked_hda: %s", exc)
            found = None
        if found is not None:
            return found, ("%s is inside %s's editable network: used %s"
                           % (path, parent_path, _path(found)))
    return None, ""
