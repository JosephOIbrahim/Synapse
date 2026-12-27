"""The post-build organiser hook the panel calls when a turn ends.

Deterministic, no model call. Groups the nodes the turn made by parent network
and hands each group to ``apply_organise`` in the remembered layout direction.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def made_by_network(check) -> dict:
    """{parent path: [made node paths]} from a turn-check record."""
    groups = {}
    if not isinstance(check, dict):
        return groups
    for path in check.get("made") or ():
        if isinstance(path, str) and path.startswith("/") and path.count("/") >= 2:
            members = groups.setdefault(path.rsplit("/", 1)[0], [])
            if path not in members:
                members.append(path)
    return groups


def _errors(hou_mod):
    from synapse.core.errors import NodeNotFoundError, SynapseUserError
    errors = [SynapseUserError, NodeNotFoundError, ValueError, KeyError, OSError]
    hou_error = getattr(hou_mod, "Error", None)
    if isinstance(hou_error, type) and issubclass(hou_error, BaseException):
        errors.append(hou_error)
    return tuple(errors)


def organise_after_turn(check, hou_mod, *, enabled, apply=None,
                        studio_map=None, direction=None) -> list:
    """Run the organiser for each network the turn made nodes in.

    Returns the list of apply results, plus ``{"status": "failed", ...}`` for a
    pass that died partway (part of it may have landed; ``undo_step`` says whether
    it was a step in the undo list). ``apply``, ``studio_map`` and ``direction`` are
    seams for tests; production resolves them here. The artist's request isn't taken:
    what this writes is saved in the scene, and a request can name a client.
    """
    if not enabled or hou_mod is None:
        return []
    groups = made_by_network(check)
    if not groups:
        return []
    from synapse.core.layout_direction import current_direction
    from synapse.core.undo_record import panel_call
    from synapse.server import network_organise as org
    apply = apply or org.apply_organise
    direction = direction or current_direction()
    studio_map = studio_map if studio_map is not None else org.load_studio_map()
    reason = studio_map.get("reason")
    if reason:
        logger.info("organiser: %s", reason)
    receipt = dict(check)
    results, errors = [], _errors(hou_mod)
    for network, paths in sorted(groups.items()):
        try:
            with panel_call():
                results.append(apply(hou_mod, network, paths, direction, studio_map, receipt))
        except errors as exc:
            logger.warning("organiser skipped %s: %s", network, exc)
            if isinstance(exc, org.OrganiseWriteError):
                results.append({"status": "failed", "network": network, "reason": str(exc),
                                "undo_step": exc.undo_step})
    return results
