"""Building inside locked Houdini assets: redirect, unlock, or refuse.

A locked HDA (a SOP Create LOP, a Component Geometry LOP, any locked digital
asset) refuses ``createNode`` and ``setInput`` inside it with
``hou.PermissionError: Cannot create a node inside a locked asset``. A model
that is only told that retries the same call; one live turn made four in a
row and never found ``<sopcreate>/sopnet/create``, the network the SOP Create
exists to hold. This module is the one source of truth for what SYNAPSE does
instead:

1. **Redirect** -- the asset declares an editable network inside (its HDA
   ``DiveTarget`` / ``EditableNodes`` sections, read from Houdini at run
   time; ``COMPOUND_ENTRY_POINTS`` is the fallback): build there, and say so
   in the reply.
2. **Unlock** -- any other locked asset, when the ``unlock_locked_assets``
   setting allows it. The default, ``created_this_request``, allows it only
   for an asset the CALLER's request created: the handler passes the record
   its call carries (``core/request_scope.py``, ``from_payload``). Another
   open request's record does not count, and no record means no unlock.
   ``allowEditingOfContents()`` runs inside the caller's undo group, so the
   artist's one Ctrl+Z puts the lock back (probed on hython 22.0.400,
   2026-12-09: undo restores ``isLockedHDA() == True`` and
   ``matchesCurrentDefinition() == True``). ``matchCurrentDefinition()``
   re-locks by discarding edits, so it is called in one case only: the same
   call unlocked the asset and then failed before it created or wired
   anything (:meth:`ParentPlan.relock_on_failure`). The contents still match
   the definition then, so nothing is discarded. A failure after anything
   was made leaves the asset unlocked with the partial work, for the
   artist's Ctrl+Z; build_graph's failure path keeps its own one-step
   undo.
3. **Refuse** -- a locked node the artist already had, or the setting is
   ``never``, or the type is in ``NEVER_UNLOCK_TYPES``: a clear error naming
   the node, its editable networks, and the downstream route that changes
   its output without unlocking it.

hou-free by construction: every Houdini call goes through the node object the
caller hands in, so the module imports and tests without Houdini.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from ..core.errors import SynapseUserError

_log = logging.getLogger(__name__)

# Fallback map of editable networks inside locked Solaris compound LOPs,
# relative to the compound. The live source is each asset's own HDA sections
# (edit_entry_points reads DiveTarget then EditableNodes); this map answers
# when the definition cannot be read. Probed on hython 22.0.400 (2026-12-09):
# DiveTarget == EditableNodes for each type and both equal these values.
# materiallibrary is NOT here: it is not an HDA (isLockedHDA False, child
# category Vop, same probe), so a create inside it needs nothing.
COMPOUND_ENTRY_POINTS: Dict[str, Tuple[str, ...]] = {
    "componentgeometry": ("sopnet/geo",),
    "componentmaterial": ("edit",),
    "componentoutput": ("extras",),
    "sopcreate": ("sopnet/create",),
}

# Locked assets SYNAPSE never unlocks, whatever the setting says. Unlocking an
# instance detaches it from its definition; for these the network around the
# editable island is machinery the asset's own parms drive
# (componentgeometry's Fix SOP Outputs button recreates the output nodes; the
# anatomy doc, rag/skills/houdini21-reference/solaris_compound_node_anatomy.md,
# calls it "locked machinery -- read it for understanding, never edit it").
# Each has an editable network to build in, so an unlock is never needed.
# Seeded only with types the repo documents; add a type with its evidence.
NEVER_UNLOCK_TYPES = frozenset(COMPOUND_ENTRY_POINTS)

# One setting decides which locked assets may be unlocked:
#   created_this_request -- only an asset this same request created (default)
#   always               -- any locked asset not in NEVER_UNLOCK_TYPES
#   never                -- none
# Environment variable first, then the panel settings key, then the default.
# There is deliberately NO per-call argument: the model cannot grant itself
# an unlock.
UNLOCK_SETTING = "unlock_locked_assets"
UNLOCK_ENV_VAR = "SYNAPSE_UNLOCK_LOCKED_ASSETS"
UNLOCK_CREATED_THIS_REQUEST = "created_this_request"
UNLOCK_ALWAYS = "always"
UNLOCK_NEVER = "never"
UNLOCK_MODES = (UNLOCK_CREATED_THIS_REQUEST, UNLOCK_ALWAYS, UNLOCK_NEVER)
UNLOCK_LOCKED_ASSETS_DEFAULT = UNLOCK_CREATED_THIS_REQUEST

_LOCKED_TEXT = "locked asset"


def is_locked_hda(node) -> bool:
    """True only when the node is a genuinely locked HDA.

    Strict identity check: hou returns a real bool, while permissive test
    mocks return truthy MagicMocks that must not read as locked.
    """
    try:
        return node.isLockedHDA() is True
    except Exception as exc:  # noqa: BLE001 -- not an OP node: not locked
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


_VERSION_RE = re.compile(r"^\d+(\.\d+)*$")


def core_type_name(name) -> str:
    """The core name of a full node type name.

    Houdini's form is ``[scope_network::][namespace::]name[::version]``.
    ``studio::sopcreate::1.0`` and ``sopcreate::2.0`` both read
    ``sopcreate``; ``studio::sopcreate`` reads ``sopcreate`` (a two-part
    name is ``name::version`` only when the second part is a version
    number). Scope-network parts carry a ``/`` (``Lop/subnet``) and are
    dropped."""
    if not isinstance(name, str) or not name:
        return ""
    parts = name.split("::")
    while len(parts) > 1 and "/" in parts[0]:
        parts = parts[1:]
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        return parts[0] if _VERSION_RE.match(parts[1]) else parts[1]
    return parts[-2] if _VERSION_RE.match(parts[-1]) else parts[-1]


def type_base(node) -> str:
    """The node type's core name, without scope, namespace or version
    (``studio::sopcreate::1.0`` reads ``sopcreate``).

    Asks Houdini first (``NodeType.nameComponents()``: scope network,
    namespace, name, version); falls back to parsing ``name()``."""
    try:
        node_type = node.type()
    except Exception as exc:  # noqa: BLE001
        _log.debug("locked_hda: %s", exc)
        return ""
    try:
        parts = node_type.nameComponents()
        if (isinstance(parts, (tuple, list)) and len(parts) == 4
                and isinstance(parts[2], str) and parts[2]):
            return parts[2]
    except Exception as exc:  # noqa: BLE001 -- older/fake type: parse the name
        _log.debug("locked_hda: %s", exc)
    try:
        name = node_type.name()
    except Exception as exc:  # noqa: BLE001
        _log.debug("locked_hda: %s", exc)
        return ""
    return core_type_name(name)


def _category_name(node) -> str:
    try:
        name = node.type().category().name()
    except Exception as exc:  # noqa: BLE001
        _log.debug("locked_hda: %s", exc)
        return ""
    return name if isinstance(name, str) else ""


def _section_paths(node) -> List[str]:
    """Relative paths the asset's own definition declares editable:
    ``DiveTarget`` first, then each ``EditableNodes`` entry. [] when the
    definition or the sections cannot be read."""
    try:
        definition = node.type().definition()
        if definition is None:
            return []
        sections = definition.sections()
    except Exception as exc:  # noqa: BLE001 -- no definition: use the map
        _log.debug("locked_hda: %s", exc)
        return []
    if not isinstance(sections, dict):
        return []
    out: List[str] = []
    for key in ("DiveTarget", "EditableNodes"):
        section = sections.get(key)
        if section is None:
            continue
        try:
            text = section.contents()
        except Exception as exc:  # noqa: BLE001
            _log.debug("locked_hda: %s", exc)
            continue
        if not isinstance(text, str):
            continue
        for rel in text.split():
            rel = rel.strip().strip("/")
            if rel and rel not in out:
                out.append(rel)
    return out


def entry_relpaths(node) -> List[str]:
    """Relative editable-network paths for ``node``: its HDA sections, then
    the fallback map for its type."""
    rels = _section_paths(node)
    for rel in COMPOUND_ENTRY_POINTS.get(type_base(node), ()):
        if rel not in rels:
            rels.append(rel)
    return rels


def _entry_nodes(node) -> List[Any]:
    found = []
    for rel in entry_relpaths(node):
        try:
            sub = node.node(rel)
        except Exception as exc:  # noqa: BLE001
            _log.debug("locked_hda: %s", exc)
            sub = None
        if sub is not None:
            found.append(sub)
    return found


def _open_entry_nodes(node) -> List[Any]:
    """The editable networks of ``node``, without those a lock further out shuts too."""
    subs = _entry_nodes(node)
    return [sub for sub in subs if not _inside_locked(sub)] if _inside_locked(node) else subs


def edit_entry_points(node) -> List[str]:
    """Absolute paths of the editable networks inside ``node`` that exist."""
    out = []
    for sub in _open_entry_nodes(node):
        path = _path(sub)
        if path not in out:
            out.append(path)
    return out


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


def _settings_value() -> Optional[str]:
    """The ``unlock_locked_assets`` key from the panel settings file, if it
    holds a known mode. Read fresh: a change takes effect on the next call."""
    try:
        from ..panel.settings import load_settings
        value = load_settings().get(UNLOCK_SETTING)
    except Exception as exc:  # noqa: BLE001 -- unreadable settings: fall through
        _log.debug("locked_hda: %s", exc)
        return None
    return value if value in UNLOCK_MODES else None


def unlock_mode() -> str:
    """The active mode: ``SYNAPSE_UNLOCK_LOCKED_ASSETS``, then the settings
    key, then ``UNLOCK_LOCKED_ASSETS_DEFAULT``. An unknown value in the
    environment reads as ``never`` (fail closed)."""
    raw = os.environ.get(UNLOCK_ENV_VAR, "").strip().lower()
    if raw:
        return raw if raw in UNLOCK_MODES else UNLOCK_NEVER
    stored = _settings_value()
    if stored is not None:
        return stored
    return UNLOCK_LOCKED_ASSETS_DEFAULT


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


def _reads_it(owner) -> str:
    """Where the last new node goes: the node that takes the asset's output now, or its flag."""
    try:
        after = [n.name() for n in owner.outputs()]
    except Exception as exc:  # noqa: BLE001 -- the route stands without the name
        _log.debug("locked_hda: %s", exc)
        after = []
    if not after:
        return "give the last one the display flag"
    more = " and %d more" % (len(after) - 2) if len(after) > 2 else ""
    return "wire the last one into %s%s" % (" and ".join(after[:2]) if not more else ", ".join(after[:2]), more)


def _downstream_route(owner) -> str:
    """How to change what the asset gives without opening it. A node that is only added
    changes nothing, so the wires are part of it."""
    route = ("To change its result, add nodes after it, beside it, and wire them in: connect %s to the "
             "first one, and %s. An unwired node changes nothing." % (_path(owner).rsplit("/", 1)[-1], _reads_it(owner)))
    if _category_name(owner) == "Lop":
        route += " Edit Properties, Configure Primitive, or Assign Material can change what it puts on the stage."
    return route


def refusal(owner, reason: str = "") -> SynapseUserError:
    """The error for a build inside a locked asset SYNAPSE will not unlock.

    Names the node, says it is a locked asset, lists its editable networks,
    and names the downstream route that changes its output without an
    unlock."""
    path = _path(owner)
    points = edit_entry_points(owner)
    parts = ["%s is a locked asset, so nothing can be created or wired "
             "inside it." % path]
    if points:
        parts.append("Build in its editable network instead: %s."
                     % ", ".join(points))
    parts.append(_downstream_route(owner))
    if reason:          # last: a small model is sent only the start of an error
        parts.append(reason)
    suggestion = ("Nothing was created. The artist can unlock it in Houdini "
                  "(right-click > Allow Editing of Contents) if the inside "
                  "really has to change.")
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

    def relock_on_failure(self):
        """Context manager for the build that follows :meth:`apply`.

        On an exception, when this plan unlocked an asset and the caller
        never called ``guard.touched()`` (nothing created or wired inside),
        re-lock it with ``matchCurrentDefinition()`` so a failed call leaves
        no unlocked asset behind. Never masks the original exception."""
        return _RelockGuard(self)

    def receipt(self, dry_run: bool = False) -> Dict[str, Any]:
        """The ``parent_resolution`` block for the reply."""
        out: Dict[str, Any] = {"requested": self.requested,
                               "used": _path(self.node), "note": self.note}
        if self.unlock is not None:
            out["unlocked" if not dry_run else "would_unlock"] = _path(self.unlock)
            if dry_run:
                out["note"] = self.note.replace("unlocked ", "would unlock ", 1)
        return out


class _RelockGuard:
    __slots__ = ("_plan", "_touched", "relocked")

    def __init__(self, plan):
        self._plan = plan
        self._touched = False
        self.relocked = False

    def touched(self) -> None:
        """Something was created or wired inside: never re-lock."""
        self._touched = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        owner = self._plan.unlock
        if exc_type is None or owner is None or self._touched:
            return False
        try:
            if is_locked_hda(owner):
                return False
            owner.matchCurrentDefinition()
            self.relocked = True
        except Exception as relock_exc:  # noqa: BLE001 -- the original error wins
            _log.warning("locked_hda: could not re-lock %s after a failed "
                         "call: %s", _path(owner), relock_exc)
        return False


def _may_unlock(owner, scope=None) -> Tuple[bool, str]:
    """Whether the active setting lets SYNAPSE unlock ``owner``, and if not,
    the sentence that says why. ``scope`` is the caller's own request record
    (None: the call carries none, so ``created_this_request`` refuses)."""
    if type_base(owner) in NEVER_UNLOCK_TYPES:
        return False, ("SYNAPSE never unlocks a %s: its inside is driven by "
                       "its own parameters." % type_base(owner))
    mode = unlock_mode()
    if mode == UNLOCK_ALWAYS:
        return True, ""
    if mode == UNLOCK_NEVER:
        return False, "Unlocking locked assets is switched off (%s=never)." % UNLOCK_SETTING
    if scope is None:
        return False, ("This call carries no request record, and SYNAPSE only "
                       "unlocks assets it created in the same request.")
    # The resolved node's own path: a string the caller sent is never judged.
    if scope.covers(_path(owner)):
        return True, ""
    return False, ("It was already in the scene before this request, and "
                   "SYNAPSE only unlocks assets it created in the same request.")


def plan_parent(node, *, allow_redirect: bool = True, scope=None) -> ParentPlan:
    """Decide where a create under ``node`` goes. Raises the refusal.

    No Houdini state changes here: an unlock is only planned, and the caller
    applies it inside its undo group (:meth:`ParentPlan.apply`).
    ``allow_redirect=False`` is for edits to nodes that already exist in
    ``node`` (a wire): they cannot move to another network, so only the unlock
    or the refusal applies. ``scope`` is the caller's request record
    (``request_scope.from_payload(payload)``)."""
    requested = _path(node)
    owner = locked_owner(node)
    if owner is None:
        return ParentPlan(node, requested)

    if owner is node and allow_redirect:
        targets = _open_entry_nodes(node)
        if targets:
            target = targets[0]
            return ParentPlan(
                target, requested, redirected=True,
                note="built inside %s (the editable network of %s, a "
                     "locked asset)" % (_path(target), requested))

    allowed, why = _may_unlock(owner, scope)
    if not allowed:
        raise refusal(owner, reason=why)
    return ParentPlan(
        node, requested, unlock=owner,
        note="unlocked %s (Allow Editing of Contents) to build inside it. "
             "Check the lock and Houdini's next step before using Undo." % _path(owner))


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
    for sub in _entry_nodes(parent):
        try:
            found = sub.node(leaf)
        except Exception as exc:  # noqa: BLE001
            _log.debug("locked_hda: %s", exc)
            found = None
        if found is not None:
            return found, ("%s is inside %s's editable network: used %s"
                           % (path, parent_path, _path(found)))
    return None, ""


# ── Child-category hints ─────────────────────────────────────────────
# A type that does not exist in the parent's network often exists in
# another one: a shader asked for in /stage, a SOP asked for in /stage.

def wrong_network_hint(node_type: str, parent_category: str, parent_path: str,
                       exists_in) -> Optional[str]:
    """One sentence naming the network ``node_type`` belongs in, or None.

    ``exists_in(category_name, type_name) -> bool`` asks the live registry;
    pure otherwise. Only answers when the type is absent from the parent's
    category and present in exactly the category the sentence names."""
    if not isinstance(node_type, str) or not node_type:
        return None
    base = parent_path.rstrip("/") or "/"
    try:
        if exists_in(parent_category, node_type):
            return None
    except Exception as exc:  # noqa: BLE001
        _log.debug("locked_hda: %s", exc)
        return None

    def _has(category):
        try:
            return bool(exists_in(category, node_type))
        except Exception as exc:  # noqa: BLE001
            _log.debug("locked_hda: %s", exc)
            return False

    if parent_category == "Lop":
        if _has("Vop"):
            return ("'%s' is a shader (VOP) node, not a LOP. Create a "
                    "'materiallibrary' LOP in %s and create the shader inside "
                    "it. Materials land under /materials by default; set "
                    "matpathprefix only for a path the artist names."
                    % (node_type, base))
        if _has("Sop"):
            return ("'%s' is a SOP, not a LOP. Create a 'sopcreate' LOP in %s "
                    "and create the SOPs inside <that node>/sopnet/create, "
                    "ending with an Output (or null) SOP set as display. Keep "
                    "its default prim path; for a path the artist names, set "
                    "pathprefix (not primpath)." % (node_type, base))
    if parent_category == "Object" and _has("Sop"):
        return ("'%s' is a SOP. Create a 'geo' object in %s and create the "
                "SOP inside it." % (node_type, base))
    if parent_category == "Sop" and _has("Lop"):
        return ("'%s' is a LOP: create it in a LOP network such as /stage, "
                "not inside a SOP network." % node_type)
    return None
