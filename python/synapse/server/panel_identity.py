"""Who the in-process panel is, as the /mcp endpoint sees it.

In studio mode the role check (``rbac.rbac_refusal``) refuses write tools to a
caller with no role. The panel's own worker reaches tools through the local
``/mcp`` endpoint, so without an identity it would count as a viewer and a
studio deploy would lock its own panel out.

The identity is a per-process secret. It is generated at import, held only in
this module, and sent only by the panel's loopback client
(``panel.tool_executor``). A LAN caller cannot read it, and a header name alone
proves nothing. A request that carries the secret but comes from a
non-loopback peer is refused too. When the transport exposes no peer address,
the secret alone decides.

The role given to the panel is the artist's (``Role.ARTIST``), whatever the
deploy config's default role is.
"""

from __future__ import annotations

import hmac
import ipaddress
import logging
import secrets
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator, Optional

from .rbac import Role

logger = logging.getLogger(__name__)

PANEL_HEADER = "X-Synapse-Panel-Token"
PANEL_ROLE = Role.ARTIST

_TOKEN = secrets.token_urlsafe(32)
_CALLER_ROLE: ContextVar[Optional[Role]] = ContextVar("synapse_mcp_caller_role", default=None)
_CALLER_PEER: ContextVar[Optional[str]] = ContextVar("synapse_mcp_caller_peer", default=None)

# Ways a transport request may expose its peer, tried in order. Never a header.
_PEER_ATTRS = ("clientAddress", "remoteAddress", "client_address", "remote_addr", "peer")


def panel_token() -> str:
    """The secret the in-process panel sends. Never log it."""
    return _TOKEN


def _is_loopback(address: str) -> bool:
    host = str(address).strip()
    if host.startswith("[") and "]" in host:
        host = host[1:host.index("]")]
    elif host.count(":") == 1:
        host = host.split(":", 1)[0]
    if host.lower() == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    # A dual-stack listener may report an IPv4 peer as ::ffff:127.0.0.1; older
    # Pythons (Houdini's 3.11 build) don't call that loopback, so unwrap it.
    mapped = getattr(ip, "ipv4_mapped", None)
    return (mapped or ip).is_loopback


def request_peer(request) -> Optional[str]:
    """The request's peer address if the transport exposes one, else None."""
    for attr in _PEER_ATTRS:
        value = getattr(request, attr, None)
        if value is None:
            continue
        try:
            value = value() if callable(value) else value
        except (TypeError, AttributeError, OSError, RuntimeError):
            continue  # this transport doesn't expose that peer accessor
        if isinstance(value, (tuple, list)) and value:
            value = value[0]
        if value:
            return str(value)
    return None


def panel_role_for(header_token: Optional[str], peer: Optional[str]) -> Optional[Role]:
    """``PANEL_ROLE`` when the secret matches and the peer is loopback or unknown."""
    if not header_token:
        return None
    if not hmac.compare_digest(str(header_token).encode("utf-8"), _TOKEN.encode("utf-8")):
        return None
    if peer is not None and not _is_loopback(peer):
        return None
    return PANEL_ROLE


def role_for_request(request, header_lookup) -> Optional[Role]:
    """Role for one /mcp request. ``header_lookup(request, name)`` reads a header.

    The /mcp glue calls this on every POST, local mode included. A peer accessor
    that raises an error ``request_peer`` does not name (a hou error, a
    ValueError) leaves the caller with no role. It never becomes an HTTP 500,
    and it never falls back to the secret alone.
    """
    try:
        peer = request_peer(request)
    except Exception as exc:  # any unlisted accessor error: roleless, logged
        logger.warning("The /mcp peer accessor raised %s; this caller has no role.",
                       type(exc).__name__)
        return None
    return panel_role_for(header_lookup(request, PANEL_HEADER), peer)


def safe_request_peer(request) -> Optional[str]:
    """``request_peer`` for logging: any accessor error gives None, never raises."""
    try:
        return request_peer(request)
    except Exception as exc:  # logging only; role_for_request decides the role
        logger.warning("The peer accessor raised %s; peer logged as unknown.",
                       type(exc).__name__)
        return None


@contextmanager
def caller_role(role: Optional[Role], peer: Optional[str] = None) -> Iterator[None]:
    """Bind the caller's role (and peer address, for the audit) for one /mcp request."""
    token = _CALLER_ROLE.set(role)
    peer_token = _CALLER_PEER.set(peer)
    try:
        yield
    finally:
        _CALLER_PEER.reset(peer_token)
        _CALLER_ROLE.reset(token)


def current_caller_role() -> Optional[Role]:
    """The role bound for the current /mcp request, or None (no role)."""
    return _CALLER_ROLE.get()


def current_caller_peer() -> Optional[str]:
    """The peer address bound for the current /mcp request, or None (unknown)."""
    return _CALLER_PEER.get()
