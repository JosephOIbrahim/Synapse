#!/usr/bin/env python3
"""
Synapse MCP Server v2 — Bridge between Claude Desktop and Houdini via WebSocket.

Connects Claude Desktop (stdio/JSON-RPC) to the Synapse WebSocket server
running inside Houdini, giving Claude Desktop full access to Houdini scene
manipulation and project memory.

v2 latency overhaul:
    - Auth handshake: skip 2s recv wait when no local key configured
    - orjson bytes passthrough: send bytes directly over WebSocket, zero-copy
    - Lock-free fast path: volatile check before acquiring _ws_lock
    - asyncio.wait() replaces wait_for() — avoids internal task overhead
    - Recv task race condition fix: explicit cancel + cleanup on reconnect
    - Fire-and-forget warmup: stdio server starts accepting immediately
    - max_size=None: skip frame validation on localhost
    - get_running_loop() everywhere (deprecated get_event_loop removed)

Architecture:
    Claude Desktop  <-[stdio/JSON-RPC]->  mcp_server.py  <-[WebSocket]->  Synapse (Houdini)

Install: python -m pip install -e ".[mcp]"   (pinned set; mcp>=1.27 drops the decorators used here)
Run: python mcp_server.py
"""

import asyncio
import atexit
import concurrent.futures
import logging
import os
import time
try:
    import orjson
    def _dumps(obj) -> bytes: return orjson.dumps(obj, option=orjson.OPT_SORT_KEYS)
    def _dumps_str(obj) -> str: return orjson.dumps(obj, option=orjson.OPT_SORT_KEYS).decode()
    def _loads(s): return orjson.loads(s)
except ImportError:
    import json
    def _dumps(obj) -> bytes: return json.dumps(obj, sort_keys=True).encode()
    def _dumps_str(obj) -> str: return json.dumps(obj, sort_keys=True)
    _loads = json.loads

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import CallToolResult, Tool, TextContent, ImageContent

import websockets

# ---------------------------------------------------------------------------
# Authentication (client-side handshake)
# ---------------------------------------------------------------------------

def _get_auth_key() -> str | None:
    """Get API key for authenticating with Synapse server.

    Sources (checked in order):
    1. SYNAPSE_API_KEY environment variable
    2. ~/.synapse/auth.key file (first non-empty, non-comment line)
    3. None (auth disabled)
    """
    env_key = os.environ.get("SYNAPSE_API_KEY", "").strip()
    if env_key:
        return env_key
    key_path = os.path.join(os.path.expanduser("~"), ".synapse", "auth.key")
    try:
        if os.path.exists(key_path):
            with open(key_path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#"):
                        return line
    except OSError:
        pass
    return None


async def _auth_handshake(ws) -> None:
    """Handle auth handshake if server requires it.

    v2 optimization: If no local key is configured, skip the 2s recv wait
    entirely. If the server requires auth, the first command will fail with
    a clear error — acceptable trade-off for eliminating 2s dead time on
    every reconnect when auth is disabled (the common case).
    """
    key = _get_auth_key()
    if not key:
        # No key configured — skip the recv wait entirely (saves ~2s)
        return

    # Key exists — wait for auth_required from server
    try:
        raw = await asyncio.wait_for(ws.recv(), timeout=2.0)
        msg = _loads(raw)
    except (asyncio.TimeoutError, Exception):
        # Server didn't send auth_required — auth not enabled server-side
        return

    if msg.get("type") != "auth_required":
        logger.warning("Expected auth_required, got %s (auth may be disabled)", msg.get("type"))
        return

    # A TEXT frame, like every command (send_command uses _dumps_str). _dumps
    # returns bytes, which websockets sends as a BINARY frame, and the Houdini
    # server up to v5.104.0 ignores binary frames, so the reply never came.
    await ws.send(_dumps_str({
        "type": "authenticate",
        "id": "auth-handshake",
        "payload": {"key": key},
    }))

    # Wait for auth_success or auth_failed
    try:
        raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
        response = _loads(raw)
    except asyncio.TimeoutError:
        raise ConnectionError("Synapse server didn't respond to authentication within 5s")

    if response.get("type") == "auth_failed":
        raise ConnectionError(
            f"Authentication failed: {response.get('error', 'invalid API key')}. "
            "Check your SYNAPSE_API_KEY or ~/.synapse/auth.key"
        )

    if response.get("type") == "auth_success":
        logger.info("Authenticated with Synapse server")
        return

    logger.warning("Unexpected auth response type: %s", response.get("type"))


# ---------------------------------------------------------------------------
# Deterministic command IDs (He2025: same input -> same ID within a session)
# ---------------------------------------------------------------------------
# Multi-client note (H4, verified NO-OP 2026-07-01): these IDs are PER-PROCESS
# (module-global counter) and the server has NO global keying/dedup by command
# id — responses echo per-connection. Two concurrent SYNAPSE stdio processes
# both sending "create_node-1" is therefore harmless. If server-side global
# keying ever appears, prefix these with os.getpid() (a one-liner). See
# docs/MCP_COEXISTENCE.md.
_cmd_seq = 0

def _cmd_id(cmd_type: str, payload: dict | None) -> str:
    global _cmd_seq
    _cmd_seq += 1
    return f"{cmd_type}-{_cmd_seq}"

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# Transport configuration
# - hwebserver backend (default): SYNAPSE_PATH="/synapse" (production inside Houdini)
# - websocket.py backend:         SYNAPSE_PATH="" (standalone testing/CI)
# Note: websocket.py accepts any path, so "/synapse" works for both backends.
SYNAPSE_PORT = int(os.environ.get("SYNAPSE_PORT", "9999"))
SYNAPSE_PATH = os.environ.get("SYNAPSE_PATH", "/synapse")
SYNAPSE_URL = f"ws://localhost:{SYNAPSE_PORT}{SYNAPSE_PATH}"

# Self-healing port discovery: the server may fail over off :9999 when a stale
# Houdini holds the port. It publishes its real bound port to a sidecar; we
# resolve it here and try the resolved port FIRST, then fall back to
# SYNAPSE_URL (9999 / $SYNAPSE_PORT). resolve_endpoint() is best-effort and
# returns the 9999 fallback when no sidecar exists — so with no sidecar the
# behavior is exactly as before.
try:
    _sys_pre = __import__("sys")
    _pkg_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "python")
    if _pkg_dir not in _sys_pre.path:
        _sys_pre.path.insert(0, _pkg_dir)
    from synapse.server.bridge_endpoint import resolve_endpoint as _resolve_endpoint
except Exception:  # pragma: no cover - resolution is best-effort
    _resolve_endpoint = None

try:
    from synapse.mcp.resend_policy import may_resend as _may_resend
except ImportError:  # pragma: no cover - without the policy, nothing is sent twice
    def _may_resend(cmd_type: str, sent: bool) -> bool:
        return not sent


try:
    from synapse.core.outcomes import (
        attached as _attached,
        for_bad_arguments as _for_bad_arguments,
        info as _outcome,
        outcome_line as _outcome_line,
    )
except ImportError:  # pragma: no cover - without the vocabulary, messages stay as they were
    _attached = _for_bad_arguments = _outcome = _outcome_line = None


def _bridge_version() -> str | None:
    """This bridge's SYNAPSE release, read once at start (Level 1, R-5 check 5).

    It is synapse.__version__, the same source Houdini reports, else the VERSION file beside
    this script. Houdini compares it before a change, so a bridge left running across an update
    is refused with the fix rather than sending a change the other side may read differently.
    """
    try:
        import synapse as _synapse_pkg
        version = getattr(_synapse_pkg, "__version__", None)
    except ImportError:  # pragma: no cover - the package is on sys.path above
        version = None
    if not version:
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION"),
                      encoding="utf-8") as fh:
                version = fh.read().strip() or None
        except OSError:
            version = None
    return version


_SYNAPSE_VERSION = _bridge_version()


def _outcome_dict(code: str, message: str) -> dict | None:
    """The outcome object for *code* (synapse.core.outcomes, Level 1), or None without it."""
    return None if _outcome is None else _outcome(code, message).to_dict()


def _say(code: str, message: str) -> str:
    """*message* as its outcome line: what happened and what to do next (Level 1)."""
    outcome = _outcome_dict(code, message)
    return message if outcome is None else _outcome_line(outcome)


def _tagged(exc_type: type, outcome, message: str, receipt: dict | None = None) -> BaseException:
    """An *exc_type* whose text is the outcome line and whose ``.outcome`` is the object.

    *outcome* is a code, or the object a failed WebSocket response carried. The raised class
    stays a builtin (tests/test_passthrough_hygiene.py reads it from the first argument), and a
    failed call's result carries the object in ``_meta`` (Level 1, R-6).

    *receipt* is a handler failure payload that is not part of the outcome (a parm-write
    receipt, say). It rides on the exception so ``_exc_outcome``/``_failure`` can put it in
    ``_meta`` instead of losing it with ``response["data"]``. It is set here rather than on a
    local before ``raise`` so the raise expression stays a builtin-named call: the hygiene
    pin in ``tests/test_passthrough_hygiene.py`` reads the class from the first argument, and
    a bare ``raise exc`` would leave it unable to tell what is raised.
    """
    if isinstance(outcome, str):
        outcome = _outcome_dict(outcome, message)
    elif isinstance(outcome, dict):
        outcome = dict(outcome, message=message)
    else:
        outcome = None
    exc = exc_type(message if outcome is None else _outcome_line(outcome))
    exc.outcome = outcome
    if isinstance(receipt, dict):
        exc.receipt = receipt
    return exc


def _lost_after_send(cmd_type: str) -> str:
    """The message for a command whose connection dropped after it was sent (Level 1, F2)."""
    return (f"The connection to Houdini dropped after {cmd_type} was sent, so it may have run. "
            "It was not sent again.")


def _fallback_code(exc_type: type | None, cmd_type: str | None = None) -> str:
    """The outcome code an exception's class names when it carries none (Level 1, R-6)."""
    if exc_type is not None:
        if issubclass(exc_type, ConnectionRefusedError):
            return "houdini.not_reachable"
        if issubclass(exc_type, ConnectionError):
            return "transport.reply_lost"
        if issubclass(exc_type, TimeoutError):
            if cmd_type and _may_resend(cmd_type, True):
                return "transport.read_retry"
            return "transport.timeout"
        if issubclass(exc_type, RuntimeError):
            return "tool.failed"
    return "tool.internal"


def _exc_outcome(exc: BaseException, cmd_type: str | None = None) -> dict | None:
    """The outcome an exception carries, else the one its class names.

    A failure's machine-readable receipt rides on the exception (``.receipt``)
    because not every failure is a ValueError: ``hou.OperationFailed`` is a
    RuntimeError, and the handler's generic arm is the only one that sees it.
    Fold it into the outcome's evidence so ``_failure`` puts it on the wire in
    ``_meta["synapse/outcome"]``.
    """
    found = None if _attached is None else _attached(exc)
    outcome = found or _outcome_dict(_fallback_code(type(exc), cmd_type), str(exc))
    receipt = getattr(exc, "receipt", None)
    if isinstance(outcome, dict) and isinstance(receipt, dict):
        outcome = dict(outcome)
        evidence = dict(outcome.get("evidence") or {})
        evidence.setdefault("receipt", receipt)
        outcome["evidence"] = evidence
    return outcome


_UNBUILT = object()  # call_tool's marker for a payload its builder never returned


def _bad_arguments(exc: BaseException) -> dict | None:
    """The outcome for arguments a tool could not turn into a request (nothing was sent)."""
    return None if _for_bad_arguments is None else _for_bad_arguments(exc).to_dict()


def _failure(outcome: dict | None, extra_text: str | None = None) -> CallToolResult:
    """A failed tool call as MCP specifies it (Level 1, R-6 and F8): flagged isError, the
    outcome line first, and the outcome object in ``_meta["synapse/outcome"]``."""
    if outcome is None:  # pragma: no cover - only without synapse.core.outcomes
        return CallToolResult(content=[TextContent(type="text", text=extra_text or "The tool failed.")],
                              isError=True)
    content = [TextContent(type="text", text=_outcome_line(outcome))]
    if extra_text is not None:
        content.append(TextContent(type="text", text=extra_text))
    return CallToolResult(content=content, isError=True, **{"_meta": {"synapse/outcome": outcome}})


def _candidate_urls() -> list:
    """Ordered, de-duplicated list of WS URLs to try.

    Resolved endpoint (from the sidecar) first, then the static SYNAPSE_URL
    fallback. A stale sidecar that points at a dead port simply fails the
    handshake and we fall through to SYNAPSE_URL.
    """
    urls = []
    if _resolve_endpoint is not None:
        try:
            host, port = _resolve_endpoint(default_port=SYNAPSE_PORT)
            urls.append(f"ws://{host}:{port}{SYNAPSE_PATH}")
        except Exception:
            pass
    if SYNAPSE_URL not in urls:
        urls.append(SYNAPSE_URL)
    return urls
PROTOCOL_VERSION = "5.4.0"
MAX_RETRIES = 2
RETRY_DELAY = 0.05
# C7: COMMAND_TIMEOUT/_SLOW_COMMANDS are single-sourced in synapse.core.timeouts
# and imported below, AFTER the sys.path insert that makes `synapse` importable
# (their only pre-import use, in send_command, resolves at call time).

logger = logging.getLogger("synapse-mcp")


# ---------------------------------------------------------------------------
# Off-loop dispatch — on an executor WE own
# ---------------------------------------------------------------------------
# Every tool dispatch used `await _off_loop(...)`, which runs on the
# event loop's DEFAULT executor. asyncio.run() calls shutdown_default_executor()
# on the way out. Under CPython that is harmless, because the next asyncio.run()
# builds a fresh loop with a fresh executor. Houdini ships its own event loop
# (haio.HoudiniEventLoop) and hands back a PERSISTENT one, so the shutdown is
# permanent: the first asyncio.run() in a hython process disables to_thread for
# the entire process.
#
# Probed on Houdini 22.0.368 / Python 3.13.10, no SYNAPSE code involved:
#     run #1: ok:1         loop_id=6234879664
#     run #2: FAIL RuntimeError: Executor shutdown has been called
#     run #3: FAIL RuntimeError: Executor shutdown has been called
# while an EXPLICIT ThreadPoolExecutor kept working across all three.
#
# Visible as 20 failures in tests/test_port_wave_scene1.py on the shipping
# interpreter and zero on the 3.14 gate, because stock asyncio makes a new loop
# each time and hides it. Depending on a process-global that any library may
# shut down is the defect; who shut it down is a detail.
_DISPATCH_EXECUTOR: "concurrent.futures.ThreadPoolExecutor | None" = None


def _dispatch_executor():
    """The executor this module owns. Created once, never handed to asyncio."""
    global _DISPATCH_EXECUTOR
    if _DISPATCH_EXECUTOR is None:
        _DISPATCH_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="synapse-mcp-dispatch",
        )
    return _DISPATCH_EXECUTOR


async def _off_loop(fn, *args, **kwargs):
    """asyncio.to_thread's contract, on an executor nothing else can shut down.

    Drop-in for `await _off_loop(fn, *args)`. Deliberately does NOT fall
    back to asyncio.to_thread on error: a silent fallback to the broken path is
    how this stayed invisible for so long.
    """
    import functools
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        _dispatch_executor(), functools.partial(fn, *args, **kwargs)
    )


# ---------------------------------------------------------------------------
# WebSocket Client
# ---------------------------------------------------------------------------

_ws_connection = None
_ws_lock = asyncio.Lock()
_pending: dict[str, asyncio.Future] = {}
_recv_task: asyncio.Task | None = None


def _is_connected() -> bool:
    """Check if the WebSocket connection is open."""
    try:
        return _ws_connection is not None and _ws_connection.state == websockets.connection.State.OPEN
    except (AttributeError, Exception):
        return False


async def _recv_loop():
    """Background task: read messages and dispatch to pending futures by ID."""
    global _ws_connection, _recv_task
    try:
        while _ws_connection is not None:
            try:
                raw = await _ws_connection.recv()
            except Exception as e:
                # Connection lost -- signal all pending futures
                logger.warning("Recv loop: connection lost (%s)", e)
                _signal_all_pending(ConnectionError(f"Connection lost: {e}"))
                break

            try:
                response = _loads(raw)
            except Exception:
                continue  # Malformed message -- skip

            resp_id = response.get("id")
            future = _pending.pop(resp_id, None) if resp_id else None
            if future and not future.done():
                future.set_result(response)
            elif resp_id:
                logger.warning("No pending future for response ID %s (discarding)", resp_id)
    finally:
        _recv_task = None


def _signal_all_pending(exc: Exception):
    """Signal all pending futures with an exception (connection lost)."""
    for fut in _pending.values():
        if not fut.done():
            fut.set_exception(exc)
    _pending.clear()


def _start_recv_loop():
    """Ensure the background recv loop is running."""
    global _recv_task
    if _recv_task is None or _recv_task.done():
        _recv_task = asyncio.get_running_loop().create_task(_recv_loop())


async def _get_connection():
    """Get or create a persistent WebSocket connection.

    v2: Lock-free fast path -- volatile check before acquiring the lock.
    The common case (connection alive) skips the lock entirely.
    Double-check inside lock for safety.
    """
    global _ws_connection, _recv_task

    # Lock-free fast path: if connected, return immediately
    if _is_connected():
        return _ws_connection

    async with _ws_lock:
        # Double-check after acquiring lock
        if _is_connected():
            return _ws_connection

        # Force cleanup of stale state -- cancel lingering recv task
        # to prevent the race where _start_recv_loop() sees the old
        # task as "not done" and skips creating a new recv loop.
        _ws_connection = None
        if _recv_task is not None and not _recv_task.done():
            _recv_task.cancel()
            try:
                await _recv_task
            except (asyncio.CancelledError, Exception):
                pass
        _recv_task = None
        # Clear any orphaned futures from the dead connection
        _signal_all_pending(ConnectionError("Connection recycled"))

        last_error = None
        # Try the resolved endpoint (from the sidecar) FIRST, then fall back
        # to SYNAPSE_URL (9999). A stale sidecar that names a dead port just
        # fails the handshake here and we fall through to the next candidate.
        for url in _candidate_urls():
            for attempt in range(MAX_RETRIES):
                try:
                    _ws_connection = await websockets.connect(
                        url,
                        open_timeout=3.0,
                        close_timeout=5.0,
                        ping_interval=None,
                        compression=None,
                        max_size=None,  # Skip frame size validation on localhost
                    )
                    await _auth_handshake(_ws_connection)
                    _start_recv_loop()
                    logger.info("Connected to Synapse at %s", url)
                    return _ws_connection
                except Exception as e:
                    last_error = e
                    if attempt < MAX_RETRIES - 1:
                        await asyncio.sleep(RETRY_DELAY * (attempt + 1))

        raise ConnectionError(
            f"Couldn't connect to Synapse (tried {', '.join(_candidate_urls())}): {last_error}\n\n"
            "Houdini might not be running, or the Synapse server hasn't started yet. "
            "Launch Houdini and start the Synapse server from the Python Panel."
        )


async def send_command(cmd_type: str, payload: dict | None = None) -> dict:
    """
    Send a SynapseCommand over WebSocket and return the response data.

    Supports true parallel dispatch -- multiple concurrent send_command
    calls share a single recv loop that routes responses by ID.
    """
    command_id = _cmd_id(cmd_type, payload)
    command = {
        "type": cmd_type,
        "id": command_id,
        "payload": payload or {},
        "sequence": 0,
        "timestamp": time.time(),
        "protocol_version": PROTOCOL_VERSION,
    }
    if _SYNAPSE_VERSION:
        # Houdini compares it with its own before a change (Level 1, R-5), and synapse_health
        # reports the comparison.
        command["synapse_version"] = _SYNAPSE_VERSION
        if cmd_type == "get_health":
            command["payload"] = dict(command["payload"], client_version=_SYNAPSE_VERSION)

    cmd_timeout = _SLOW_COMMANDS.get(cmd_type, COMMAND_TIMEOUT)
    last_err = None

    try:
        # One retry on a connection failure, and only when sending again cannot apply a
        # change twice: the bytes never left, or the command cannot change anything
        # (synapse.mcp.resend_policy). The server keeps no record of command ids.
        for _attempt in range(2):
            try:
                ws = await _get_connection()
            except OSError as e:
                # Nothing was sent. Houdini, or its SYNAPSE server, is not answering. (F3)
                raise _tagged(ConnectionError, "houdini.not_reachable",
                              f"Houdini isn't answering on the SYNAPSE port ({e})") from e

            # Register a future for this command's response
            loop = asyncio.get_running_loop()
            future: asyncio.Future = loop.create_future()
            _pending[command_id] = future

            sent = False
            try:
                await ws.send(_dumps_str(command))
                sent = True

                # Direct wait on future set -- avoids asyncio.wait_for's internal task overhead
                done, _ = await asyncio.wait({future}, timeout=cmd_timeout)
                if not done:
                    # Timeout -- future still pending
                    _pending.pop(command_id, None)
                    future.cancel()
                    raise asyncio.TimeoutError()
                response = future.result()
                break  # Success

            except asyncio.TimeoutError:
                _pending.pop(command_id, None)
                # Close stale connection on timeout
                global _ws_connection
                try:
                    if ws:
                        await ws.close()
                except Exception:
                    pass
                _ws_connection = None
                raise _tagged(
                    TimeoutError,
                    "transport.read_retry" if _may_resend(cmd_type, True) else "transport.timeout",
                    f"The {cmd_type} command took too long to respond \u2014 "
                    "Houdini may be busy with a heavy operation")
            except ConnectionError as e:
                # Future was signaled by _recv_loop disconnect
                _pending.pop(command_id, None)
                try:
                    if ws:
                        await ws.close()
                except Exception:
                    pass
                _ws_connection = None
                if not _may_resend(cmd_type, sent):
                    raise _tagged(ConnectionError, "transport.reply_lost",
                                  _lost_after_send(cmd_type)) from e
                last_err = ConnectionError(f"Connection lost during {cmd_type}")
                logger.warning("Connection lost during %s, reconnecting...", cmd_type)
            except Exception as e:
                _pending.pop(command_id, None)
                try:
                    if ws:
                        await ws.close()
                except Exception:
                    pass
                _ws_connection = None
                if not _may_resend(cmd_type, sent):
                    raise _tagged(ConnectionError, "transport.reply_lost",
                                  _lost_after_send(cmd_type)) from e
                last_err = e
                logger.warning("Connection lost during %s, reconnecting... (%s)", cmd_type, e)
        else:
            # Both attempts lost the connection before a reply. A change reaches here only
            # when neither attempt sent it; a read may have run and changes nothing.
            raise _tagged(
                ConnectionError,
                "transport.read_retry" if _may_resend(cmd_type, True) else "transport.not_sent",
                f"Lost connection while sending {cmd_type} and couldn't reconnect: {last_err}")
    finally:
        # An externally-injected cancellation \u2014 the port-wave transport watchdog
        # cancelling this coroutine's run_coroutine_threadsafe future on outer
        # timeout \u2014 raises CancelledError, a BaseException the except branches
        # above do NOT catch, bypassing per-attempt cleanup. Popping here makes
        # the _pending entry impossible to leak. Idempotent: on the success path
        # _recv_loop already consumed it; on the retry/timeout paths the except
        # branch already popped it; this default-None pop is then a no-op.
        _pending.pop(command_id, None)

    if not response.get("success", False):
        error_msg = response.get("error", "Something went wrong on the Synapse side")
        data = response.get("data") or {}
        if isinstance(data, dict) and "retry_after" in data:
            error_msg += f" (retry after {data['retry_after']}s)"
        outcome = data.get("outcome") if isinstance(data, dict) else None
        # The handler's failure payload (a parm-write receipt, say) is not part
        # of the outcome. Keep it on the exception so _exc_outcome/_failure can
        # put it in _meta instead of losing it with response["data"]. It is
        # attached inside _tagged so this raise stays a builtin-named call.
        raise _tagged(
            RuntimeError,
            outcome if isinstance(outcome, dict) else "tool.failed",
            error_msg,
            receipt=data.get("receipt") if isinstance(data, dict) else None,
        )

    return response.get("data", {})


# ---------------------------------------------------------------------------
# MCP Server
# ---------------------------------------------------------------------------

# Load TONE.md as server instructions (shapes LLM behavior when Synapse is active)
_tone_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "TONE.md")
_tone_instructions = ""
try:
    with open(_tone_path, encoding="utf-8") as _f:
        _tone_instructions = _f.read()
except FileNotFoundError:
    pass

server = Server("synapse", instructions=_tone_instructions or None)

# ---------------------------------------------------------------------------
# Tool group modules -- knowledge preambles and manifests
# ---------------------------------------------------------------------------
import mcp_tools_scene
import mcp_tools_render
import mcp_tools_usd
import mcp_tools_tops
import mcp_tools_memory
import mcp_tools_cops

TOOL_GROUPS = {
    "scene": mcp_tools_scene,
    "render": mcp_tools_render,
    "usd": mcp_tools_usd,
    "tops": mcp_tools_tops,
    "memory": mcp_tools_memory,
    "cops": mcp_tools_cops,
}

# ---------------------------------------------------------------------------
# Tool registry -- single source of truth for tool definitions and dispatch
# ---------------------------------------------------------------------------
import sys as _sys
_sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "python"))
from synapse.mcp._tool_registry import (
    TOOL_DEFS as _REGISTRY_TOOL_DEFS,
    PENDING_TOOL_REASONS,
    TOOL_DISPATCH,
)
# C7: the per-command timeout table, single-sourced so the panel client budgets
# the SAME numbers (it used to hardcode 30/35s against 120-600s tools and
# re-dispatch on timeout).
from synapse.core.timeouts import (
    COMMAND_TIMEOUT,
    SLOW_COMMANDS as _SLOW_COMMANDS,
    transport_outer_budget as _transport_outer_budget,
)

# ---------------------------------------------------------------------------
# Inspector tool wiring (Sprint 2 Week 1 / Sprint 3 Spike 1 — tool #44)
# ---------------------------------------------------------------------------
# Sprint 2 Week 1 shipped synapse_inspect_stage as a custom call_tool branch
# that composed the extraction script locally and awaited one execute_python
# round-trip over the WebSocket.
#
# Sprint 3 Spike 1 is the Strangler Fig port: the same branch now routes
# through the cognitive Dispatcher (synapse.cognitive.dispatcher.Dispatcher)
# with the Inspector tool registered as synapse.cognitive.tools.inspect_stage.
# JSON-RPC marshalling to MCP callers is unchanged — the error envelope
# shape is preserved byte-for-byte by mapping AgentToolError back to the
# {"error": ..., "message": ..., "target_path": ...} dict Sprint 2 used.
import textwrap as _inspector_textwrap
from synapse.inspector import (
    configure_transport as _inspector_configure_transport,
)
from synapse.cognitive.dispatcher import (
    AgentToolError as _AgentToolError,
    Dispatcher as _Dispatcher,
)
from synapse.cognitive.tools.inspect_stage import inspect_stage as _inspect_stage_tool

_INSPECTOR_TOOL_NAME = "synapse_inspect_stage"
_INSPECTOR_TOOL_DESC = (
    "Extracts the AST of a Houdini context, recursively. Starting at "
    "target_path (default '/stage'), walks direct children and their nested "
    "children up to a fixed depth cap and node ceiling. Returns each node's "
    "USD prim paths, topology, error state, flags, non-default key "
    "parameters and provenance. When the walk stops early it says so: "
    "truncated:true, truncation_reasons, max_depth and depth_reached name "
    "the level reached, and truncated_paths name where the walk stopped. "
    "Enables scene-aware responses across sessions."
)
_INSPECTOR_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "target_path": {
            "type": "string",
            "description": (
                "Houdini context path to inspect. Defaults to '/stage'. "
                "Must be absolute and match /[a-zA-Z0-9_/]+."
            ),
        },
        "timeout": {
            "type": "number",
            "description": (
                "Per-call transport timeout in seconds (default 30)."
            ),
        },
    },
    "required": [],
}


def _inspector_wrap_stdout_capture(code: str) -> str:
    """Wrap code with per-call stdout capture so the extraction script's
    print() output returns through _handle_execute_python's "result" field.

    Per-call isolation: every wrapped script constructs its own io.StringIO
    locally inside Houdini. No module-level buffer; two concurrent calls
    cannot share state.
    """
    indented = _inspector_textwrap.indent(code, "    ")
    return (
        "import io as _synapse_io\n"
        "import contextlib as _synapse_cl\n"
        "_synapse_buf = _synapse_io.StringIO()\n"
        "with _synapse_cl.redirect_stdout(_synapse_buf):\n"
        f"{indented}\n"
        "result = _synapse_buf.getvalue()"
    )


# Lazy Dispatcher singleton. Built once on first invocation so the
# asyncio loop exists before we capture it in the transport closure.
# Caches across calls because the loop is stable for the MCP session.
_inspector_dispatcher: _Dispatcher | None = None


def _get_inspector_dispatcher() -> _Dispatcher:
    """Build the Dispatcher singleton on first use, return it thereafter.

    Must be called from within a running asyncio event loop (i.e. from
    inside an async handler) because the sync transport closure captures
    the loop to bridge back to it via ``run_coroutine_threadsafe``.
    """
    global _inspector_dispatcher
    if _inspector_dispatcher is not None:
        return _inspector_dispatcher

    loop = asyncio.get_running_loop()

    def _sync_transport(code: str, *, timeout=None) -> str:
        """Inspector transport: runs on a worker thread; marshals the
        execute_python command back onto the MCP event loop, waits for
        the response, returns the captured stdout string."""
        wrapped = _inspector_wrap_stdout_capture(code)
        fut = asyncio.run_coroutine_threadsafe(
            send_command(
                "execute_python",
                {"content": wrapped, "atomic": False},
            ),
            loop,
        )
        effective = timeout if timeout is not None else 30.0
        try:
            data = fut.result(timeout=effective)
        except Exception as e:
            raise RuntimeError(f"execute_python transport failed: {e}") from e
        return (data or {}).get("result", "") or ""

    _inspector_configure_transport(_sync_transport)
    _inspector_dispatcher = _Dispatcher(
        is_testing=True,
        tools={_INSPECTOR_TOOL_NAME: _inspect_stage_tool},
    )
    return _inspector_dispatcher


async def _inspector_call_tool(arguments: dict) -> list:
    """Handle synapse_inspect_stage MCP tool invocation via the Dispatcher.

    Spike 1 Strangler Fig port:
      1. The Dispatcher (cognitive layer) owns tool dispatch. Its
         ``is_testing=True`` path runs the tool synchronously on the
         worker thread — no Qt event loop required.
      2. The tool (``synapse.cognitive.tools.inspect_stage.inspect_stage``)
         is a pure-Python port of the Sprint 2 Inspector. It calls the
         Inspector's transport (configured above) under the hood.
      3. ``asyncio.to_thread`` runs the whole chain off the event loop;
         the transport closure posts work back onto it via
         ``run_coroutine_threadsafe``.

    Error handling: Dispatcher never raises. Tool exceptions come back
    as ``AgentToolError`` values and are mapped back to the Sprint 2 WS
    error envelope shape so external MCP consumers see no contract
    change.
    """
    target_path = arguments.get("target_path", "/stage")
    timeout_arg = arguments.get("timeout")

    kwargs: dict = {"target_path": target_path}
    if timeout_arg is not None:
        kwargs["timeout"] = float(timeout_arg)

    try:
        dispatcher = _get_inspector_dispatcher()
        result = await _off_loop(
            dispatcher.execute, _INSPECTOR_TOOL_NAME, kwargs,
        )
    except ConnectionError as e:
        return _failure(_exc_outcome(e))
    except Exception as e:
        logger.exception("Unexpected error dispatching synapse_inspect_stage")
        return _failure(_exc_outcome(e), _dumps_str({
            "error": type(e).__name__,
            "message": str(e),
            "target_path": target_path,
        }))

    if isinstance(result, _AgentToolError):
        # The Sprint 2 WS adapter error envelope follows the outcome line, unchanged, and
        # the result is flagged isError (Level 1, R-6).
        return _failure(_agent_outcome(result), _dumps_str({
            "error": result.error_type,
            "message": result.error_message,
            "target_path": target_path,
        }))

    return [TextContent(type="text", text=_dumps_str(result))]


# ---------------------------------------------------------------------------
# Scout tool -- federated H21 docs-RAG + VEX retrieval, pure-Python, zero-hou.
#
# Like the Inspector (above) this routes through the cognitive Dispatcher, but
# it needs NO Houdini round-trip: scout reads a LOCAL corpus and grounds dotted
# API symbols against it. On first use we materialize that corpus from the
# CANONICAL repo rag/ tree (build-if-absent) and bind scout to it, so the live
# tool never serves an empty store nor the thin G:\ SideFXLabs-only one.
# ---------------------------------------------------------------------------
from synapse.cognitive.tools.scout import (
    synapse_scout as _scout_tool,
    SYNAPSE_SCOUT_SCHEMA as _SCOUT_SCHEMA,
)
from synapse.cognitive.tools import scout as _scout_module
from synapse.cognitive.tools import scout_ingest as _scout_ingest

_SCOUT_TOOL_NAME = _SCOUT_SCHEMA["name"]            # "synapse_scout"
_SCOUT_TOOL_DESC = _SCOUT_SCHEMA["description"]
_SCOUT_TOOL_SCHEMA = _SCOUT_SCHEMA["input_schema"]

_scout_dispatcher: _Dispatcher | None = None


def _get_scout_dispatcher() -> _Dispatcher:
    """Build the scout Dispatcher once. On first build, materialize the scout
    corpus from the canonical repo rag/ (build-if-absent) and point scout at
    that store so it never goes live empty and never reads the thin G:\\ one."""
    global _scout_dispatcher
    if _scout_dispatcher is not None:
        return _scout_dispatcher
    try:
        # Mirror the panel's "Corpus" button EXACTLY: scout_ingest.activate() runs
        # the canonical sequence (ensure_corpus build-if-absent/stale → bind
        # scout.RAG_ROOT/VEX_ROOT → clear caches) so the headless/MCP path and the
        # panel can't drift. Idempotent + guarded; rebuilds a stale store.
        _scout_ingest.activate()
        # Host-layer version validation (Spike 2.5): stamp the running Houdini
        # version so a symbol table built for a different build reads STALE.
        # Boundary preserved — the hou read is here (host), not in scout.
        try:
            import hou  # type: ignore
            _scout_module.EXPECTED_HOUDINI_VERSION = hou.applicationVersionString()
        except Exception:
            pass        # server outside Houdini: table integrity still checked, no version pin
    except Exception:
        logger.exception(
            "scout corpus materialization failed; synapse_scout will surface "
            "a ScoutError on call rather than serving an empty store"
        )
    _scout_dispatcher = _Dispatcher(
        is_testing=True,
        tools={_SCOUT_TOOL_NAME: _scout_tool},
        schemas={_SCOUT_TOOL_NAME: _SCOUT_SCHEMA},
    )
    return _scout_dispatcher


async def _scout_call_tool(arguments: dict) -> list:
    """Handle synapse_scout via the cognitive Dispatcher. Pure-Python, so it
    runs off the event loop via asyncio.to_thread; the Dispatcher wraps any
    ScoutError into the AgentToolError envelope (never raises)."""
    kwargs: dict = {"query": arguments.get("query", "")}
    for opt in ("domain", "k", "max_chars", "where"):
        if arguments.get(opt) is not None:
            kwargs[opt] = arguments[opt]
    try:
        dispatcher = _get_scout_dispatcher()
        result = await _off_loop(
            dispatcher.execute, _SCOUT_TOOL_NAME, kwargs,
        )
    except Exception as e:
        logger.exception("Unexpected error dispatching synapse_scout")
        return _failure(_exc_outcome(e), _dumps_str({
            "error": type(e).__name__, "message": str(e),
        }))

    if isinstance(result, _AgentToolError):
        # Scout reads local documents only, so a failure ran and failed (Level 1, R-6).
        return _failure(_agent_outcome(result, default="tool.failed"), _dumps_str({
            "error": result.error_type, "message": result.error_message,
        }))

    return [TextContent(type="text", text=_dumps_str(result))]


# ---------------------------------------------------------------------------
# BLOCKS reconciler (M5) -- synapse_apply_fixture / synapse_remove_fixture.
#
# Same port pattern as the Inspector above, and for the same reason: the tool
# is pure Python in the cognitive layer, it composes a script, and ONE
# execute_python round-trip carries it into the Houdini process. The
# difference from the Inspector is that the injected script is three lines
# calling synapse.blocks.runtime -- the reconciler implementation lives in the
# tree as importable code, not as a template string, because the F-1..F-5
# invariant harness imports and runs that same module under headless hython.
# One implementation, two callers.
#
# Own Dispatcher singleton + own transport registry, matching the Inspector /
# Scout / port-wave precedent: each family closes over the asyncio loop
# independently rather than racing over one global.
# ---------------------------------------------------------------------------
from synapse.blocks.transport import (
    configure_transport as _blocks_configure_transport,
)
from synapse.cognitive.tools.apply_fixture import (
    APPLY_FIXTURE_SCHEMA as _APPLY_FIXTURE_SCHEMA,
    REMOVE_FIXTURE_SCHEMA as _REMOVE_FIXTURE_SCHEMA,
    apply_fixture as _apply_fixture_tool,
    remove_fixture as _remove_fixture_tool,
)

_BLOCKS_APPLY_TOOL_NAME = "synapse_apply_fixture"
_BLOCKS_REMOVE_TOOL_NAME = "synapse_remove_fixture"
_BLOCKS_TOOL_NAMES = frozenset({
    _BLOCKS_APPLY_TOOL_NAME, _BLOCKS_REMOVE_TOOL_NAME,
})

# A cold apply creates and cooks LOP nodes; the Inspector only reads. 120s of
# outer headroom over the tool's own 60s default keeps a slow first cook from
# being cancelled mid-flight (same reasoning as _transport_outer_budget).
_BLOCKS_OUTER_HEADROOM = 120.0

_blocks_dispatcher: _Dispatcher | None = None


def _get_blocks_dispatcher() -> _Dispatcher:
    """Build the BLOCKS Dispatcher singleton on first use.

    Must be called from inside a running asyncio event loop: the sync
    transport closure captures the loop so it can marshal send_command back
    onto it via run_coroutine_threadsafe.
    """
    global _blocks_dispatcher
    if _blocks_dispatcher is not None:
        return _blocks_dispatcher

    loop = asyncio.get_running_loop()

    def _sync_transport(code: str, *, timeout=None) -> str:
        wrapped = _inspector_wrap_stdout_capture(code)
        fut = asyncio.run_coroutine_threadsafe(
            send_command("execute_python", {"content": wrapped, "atomic": False}),
            loop,
        )
        effective = (timeout if timeout is not None else 60.0) + _BLOCKS_OUTER_HEADROOM
        try:
            data = fut.result(timeout=effective)
        except Exception as e:
            raise RuntimeError(f"execute_python transport failed: {e}") from e
        return (data or {}).get("result", "") or ""

    _blocks_configure_transport(_sync_transport)
    _blocks_dispatcher = _Dispatcher(
        is_testing=True,
        tools={
            _BLOCKS_APPLY_TOOL_NAME: _apply_fixture_tool,
            _BLOCKS_REMOVE_TOOL_NAME: _remove_fixture_tool,
        },
        schemas={
            _BLOCKS_APPLY_TOOL_NAME: _APPLY_FIXTURE_SCHEMA,
            _BLOCKS_REMOVE_TOOL_NAME: _REMOVE_FIXTURE_SCHEMA,
        },
    )
    return _blocks_dispatcher


async def _blocks_call_tool(name: str, arguments: dict) -> list:
    """Handle a BLOCKS tool via the cognitive Dispatcher.

    A name collision is NOT an error path: it comes back as an ordinary
    result with status == "collision" and ops == 0, and is returned as JSON
    like any other success. Only transport/fixture/runtime failures become the
    error envelope.
    """
    kwargs: dict = {"fixture": arguments.get("fixture", "")}
    if arguments.get("stage_path") is not None:
        kwargs["stage_path"] = arguments["stage_path"]
    if arguments.get("timeout") is not None:
        kwargs["timeout"] = float(arguments["timeout"])

    try:
        dispatcher = _get_blocks_dispatcher()
        result = await _off_loop(dispatcher.execute, name, kwargs)
    except ConnectionError as e:
        return _failure(_exc_outcome(e))
    except Exception as e:
        logger.exception("Unexpected error dispatching %s", name)
        return _failure(_exc_outcome(e), _dumps_str({
            "error": type(e).__name__, "message": str(e),
            "fixture": kwargs.get("fixture"),
        }))

    if isinstance(result, _AgentToolError):
        return _failure(_agent_outcome(result), _dumps_str({
            "error": result.error_type,
            "message": result.error_message,
            "fixture": kwargs.get("fixture"),
        }))

    return [TextContent(type="text", text=_dumps_str(result))]


# ---------------------------------------------------------------------------
# G1 port waves -- legacy WS registry tools routed through the cognitive
# Dispatcher (Strangler Fig, docs/PORT_WAVE_MANIFEST.md OD-2 = (a) "wrap").
#
# Each ported tool is a thin passthrough built from the SAME registry entry
# the legacy TOOL_DISPATCH fallback used: same command_type, same payload
# builder, same WS round-trip into the Houdini process (the WS command
# handler stays the execution primitive). Only the dispatch mechanism moves:
# call_tool() -> Dispatcher -> injected transport -> send_command.
#
# Envelope contract (byte-for-byte, per the Inspector precedent): success
# returns _dumps_str(data) for ANY data shape, and a failure is the same
# isError result the legacy path returns (Level 1, R-6): the outcome line
# first, the outcome object in _meta. The Dispatcher never raises -- tool
# exceptions come back as AgentToolError carrying the outcome send_command
# attached, and the ORIGINAL exception class name, which _agent_outcome()
# resolves against builtins when no outcome came with it (ConnectionError
# subclasses / TimeoutError / RuntimeError subclasses / everything else).
# ---------------------------------------------------------------------------
import builtins as _builtins
from synapse.cognitive.tools.ws_passthrough import (
    configure_transport as _ws_passthrough_configure_transport,
    make_passthrough_tool as _make_ws_passthrough_tool,
    unwrap_ws_data as _unwrap_ws_data,
)

# Wave scene-1 (pilot): utility + read/introspect (11). Waves append here as
# they merge; when all 115 registry tools are listed, the TOOL_DISPATCH
# fallback in call_tool() retires per PORT_WAVE_MANIFEST "Adapter retirement".
_PORTED_WAVE_TOOLS: frozenset = frozenset({
    # -- scene-1 --
    "synapse_ping",
    "synapse_health",
    "synapse_doctor",
    "houdini_scene_info",
    "houdini_get_selection",
    "houdini_get_parm",
    "synapse_inspect_selection",
    "synapse_inspect_scene",
    "synapse_inspect_node",
    "houdini_network_explain",
    "synapse_write_report",
})

_ported_dispatcher: _Dispatcher | None = None


def _get_ported_dispatcher() -> _Dispatcher:
    """Build the port-wave Dispatcher singleton on first use.

    Must be called from within a running asyncio event loop (i.e. from an
    async handler): the sync transport closure captures the loop to marshal
    send_command back onto it via ``run_coroutine_threadsafe`` — same
    lifecycle as the Inspector/Scout dispatchers above.
    """
    global _ported_dispatcher
    if _ported_dispatcher is not None:
        return _ported_dispatcher

    loop = asyncio.get_running_loop()

    def _sync_transport(cmd_type: str, payload: dict):
        """Port-wave transport: runs on a worker thread; posts the WS command
        onto the MCP event loop and returns the raw response data.

        Exceptions from send_command (ConnectionError / RuntimeError /
        TimeoutError) propagate UNWRAPPED, with the outcome send_command
        attached, so _agent_outcome() maps them exactly as the legacy
        try/except in call_tool() does.
        """
        fut = asyncio.run_coroutine_threadsafe(
            send_command(cmd_type, payload), loop,
        )
        # send_command bounds each attempt per-command (COMMAND_TIMEOUT /
        # _SLOW_COMMANDS) and retries once on connection failure, so its true
        # worst case is ~2x the per-command budget plus reconnect. The outer
        # watchdog is pure hang insurance for a wedged event loop — a state
        # where the legacy path would block forever — so it must sit ABOVE that
        # worst case (single-sourced in synapse.core.timeouts). The old
        # cmd_timeout+60 dropped below 2x above 60s (render/tops/sequence),
        # pre-empting the retry and cancelling a would-be success mid-flight.
        outer = _transport_outer_budget(cmd_type)
        try:
            return fut.result(timeout=outer)
        except TimeoutError:
            if fut.done():
                raise  # send_command's own TimeoutError — pass through as-is
            fut.cancel()
            raise _tagged(
                TimeoutError,
                "transport.read_retry" if _may_resend(cmd_type, True) else "transport.timeout",
                f"The {cmd_type} command took too long to respond — "
                "Houdini may be busy with a heavy operation")

    _ws_passthrough_configure_transport(_sync_transport)
    tools = {}
    for _name in _PORTED_WAVE_TOOLS:
        _cmd_type, _build_payload = TOOL_DISPATCH[_name]
        tools[_name] = _make_ws_passthrough_tool(_name, _cmd_type, _build_payload)
    _ported_dispatcher = _Dispatcher(is_testing=True, tools=tools)
    return _ported_dispatcher


def _agent_outcome(err: _AgentToolError, cmd_type: str | None = None,
                   default: str | None = None) -> dict | None:
    """The outcome of a failed Dispatcher call (Level 1, R-6).

    It is the one the exception carried: send_command attaches one to everything it raises,
    and a passthrough tool to an argument error. Otherwise the recorded class NAME is resolved
    against builtins, which reproduces the legacy isinstance routing for send_command's
    builtin raise surface. A custom subclass falls through to the generic outcome, or to
    *default* when the caller knows better (the BW-2 divergence pinned in
    tests/test_passthrough_hygiene.py).
    """
    if isinstance(err.outcome, dict) and err.outcome.get("outcome"):
        return err.outcome
    exc_type = getattr(_builtins, err.error_type, None)
    if not (isinstance(exc_type, type) and issubclass(exc_type, BaseException)):
        exc_type = None
    code = _fallback_code(exc_type, cmd_type)
    if code == "tool.internal" and default:
        code = default
    return _outcome_dict(code, err.error_message)


async def _ported_call_tool(name: str, arguments: dict) -> list:
    """Handle a port-wave tool via the cognitive Dispatcher.

    Same shape as _inspector_call_tool: _off_loop runs the dispatch off the
    event loop, on an executor this module owns. NOT asyncio.to_thread — that
    uses the default executor, which asyncio.run() shuts down permanently under
    Houdini's persistent loop; see _off_loop. The transport closure posts the WS
    round-trip back onto it. Dispatcher never raises — failures return as
    AgentToolError and are mapped onto the legacy error envelope.
    """
    try:
        dispatcher = _get_ported_dispatcher()
        result = await _off_loop(dispatcher.execute, name, arguments)
        if isinstance(result, _AgentToolError):
            outcome = _agent_outcome(result, TOOL_DISPATCH[name][0])
            if outcome is None or outcome.get("code") == "tool.internal":
                # Legacy generic branch logged the traceback; keep that signal.
                logger.error(
                    "Unexpected error in tool %s: %s: %s\n%s",
                    name, result.error_type, result.error_message,
                    result.traceback_str,
                )
            return _failure(outcome)
        return [TextContent(type="text", text=_dumps_str(_unwrap_ws_data(result)))]
    except Exception as e:
        # Defensive only: dispatcher.execute never raises; this guards the
        # surrounding plumbing (singleton build, unwrap). Same outcome as the
        # legacy catch-all.
        logger.exception("Unexpected error in tool %s", name)
        return _failure(_exc_outcome(e))


# ---------------------------------------------------------------------------
# Graph synthesis: BOTH halves (synapse_propose_graph + synapse_instantiate_graph)
# are HOST tools in the canonical registry, routed over the WS path to command
# handlers that run IN the Houdini process (command_type propose_graph /
# instantiate_graph). They are NOT intercepted in-process here: propose's
# validator is a LIVE hou oracle, and this mcp_server process has no hou, so
# propose must reach the Houdini process exactly like the build half. Both run in
# that one process and share its single ProposalStore. No special-casing below —
# they flow through TOOL_DISPATCH -> send_command -> WS like every other host tool.
# ---------------------------------------------------------------------------


@server.list_tools()
async def list_tools():
    """Register all Synapse MCP tools.

    Tools generated from the canonical registry in synapse.mcp._tool_registry.
    Group-info tools are local-only (served without Houdini connection).
    """
    tools = []

    # All tools from the canonical registry
    for name, cmd_type, payload_fn, desc, schema, ro, destr, idemp in _REGISTRY_TOOL_DEFS:
        tools.append(Tool(
            name=name,
            description=desc,
            inputSchema=schema,
        ))

    # Group-info tools -- local knowledge preambles, no Houdini needed
    for group_name, knowledge in _GROUP_INFO_TOOLS.items():
        tools.append(Tool(
            name=group_name,
            description=f"[TOOL GROUP] {knowledge[:200]}...",
            inputSchema={"type": "object", "properties": {}, "required": []},
        ))

    # Inspector tool #44 -- local Python composing one execute_python
    # round-trip plus client-side StageAST construction. Dispatched via
    # a dedicated branch in call_tool() rather than TOOL_DISPATCH.
    tools.append(Tool(
        name=_INSPECTOR_TOOL_NAME,
        description=_INSPECTOR_TOOL_DESC,
        inputSchema=_INSPECTOR_TOOL_SCHEMA,
    ))

    # Scout tool -- local federated docs-RAG + VEX retrieval with phantom-API
    # grounding. Dispatched via a dedicated branch in call_tool() (pure-Python,
    # no Houdini round-trip).
    tools.append(Tool(
        name=_SCOUT_TOOL_NAME,
        description=_SCOUT_TOOL_DESC,
        inputSchema=_SCOUT_TOOL_SCHEMA,
    ))

    # BLOCKS reconciler (M5) -- local Python composing one execute_python
    # round-trip into synapse.blocks.runtime. Dispatched via a dedicated
    # branch in call_tool(), same as the Inspector.
    for _blocks_name, _blocks_schema in (
        (_BLOCKS_APPLY_TOOL_NAME, _APPLY_FIXTURE_SCHEMA),
        (_BLOCKS_REMOVE_TOOL_NAME, _REMOVE_FIXTURE_SCHEMA),
    ):
        tools.append(Tool(
            name=_blocks_name,
            description=_blocks_schema["description"],
            inputSchema=_blocks_schema["input_schema"],
        ))

    return tools


# Group knowledge -- served locally, no Houdini connection needed
_GROUP_INFO_TOOLS = {
    "synapse_group_scene": mcp_tools_scene.GROUP_KNOWLEDGE,
    "synapse_group_render": mcp_tools_render.GROUP_KNOWLEDGE,
    "synapse_group_usd": mcp_tools_usd.GROUP_KNOWLEDGE,
    "synapse_group_tops": mcp_tools_tops.GROUP_KNOWLEDGE,
    "synapse_group_memory": mcp_tools_memory.GROUP_KNOWLEDGE,
    "synapse_group_cops": mcp_tools_cops.GROUP_KNOWLEDGE,
}


# Image delivery for image-producing tools (R-023). The panel's vision
# attachment path already owns ONE byte ceiling and ONE display-media map; the
# stdio bridge reuses them so a file the panel would refuse is refused here
# too. The file on disk is the authority for the media type -- the handler's
# `format` label is not (an EXR used to ship labelled image/png, read whole).
from synapse.panel.vision_attach import (  # noqa: E402  (after the sys.path setup above)
    _MAX_RAW_BYTES as _IMAGE_MAX_RAW_BYTES,
    _MEDIA as _IMAGE_MEDIA,
)


def _image_result_blocks(data: dict):
    """MCP content blocks for an image-producing tool result (R-023).

    Only a real display media type inside the shared byte ceiling becomes
    ImageContent. An over-budget file is refused in text with its size named;
    a format the API cannot display (EXR, TIFF, ...) returns the result text,
    which carries the output path. A missing file stays the tool failure it
    already was.
    """
    meta = {
        "width": data.get("width"),
        "height": data.get("height"),
        "format": data.get("format"),
    }
    # Include render-specific metadata
    if "engine" in data:
        meta["rop"] = data.get("rop")
        meta["rop_type"] = data.get("rop_type")
        meta["engine"] = data.get("engine")
    image_path = data.get("image_path") or ""
    if not image_path or not os.path.isfile(image_path):
        return _failure(_outcome_dict("tool.failed", (
            f"The capture ran but the image file wasn't found at {image_path} — "
            "it may have been cleaned up or the path changed")))
    size = os.path.getsize(image_path)
    ext = os.path.splitext(image_path)[1].lower()
    media = _IMAGE_MEDIA.get(ext)
    if media is None:
        # The path may be extensionless while the result declares a format.
        declared = str(data.get("format") or "").lower()
        media = _IMAGE_MEDIA.get("." + ("jpeg" if declared == "jpg" else declared))
    if size > _IMAGE_MAX_RAW_BYTES:
        return [TextContent(type="text", text=_dumps_str(dict(
            meta,
            image_omitted=(
                f"{image_path} is {size / 1e6:.1f} MB, over the "
                f"{_IMAGE_MAX_RAW_BYTES / 1e6:.1f} MB limit for an attached "
                "image; the file was not attached"))))]
    if size == 0:
        return [TextContent(type="text", text=_dumps_str(dict(
            meta,
            image_omitted=f"{image_path} is empty; the file was not attached")))]
    if media is None:
        return [TextContent(type="text", text=_dumps_str(dict(
            meta,
            image_omitted=(
                f"{image_path} is {ext or 'an unknown type'}, which the API "
                "cannot display; the file was not attached -- the output "
                "path above is where it lives"))))]
    import base64
    with open(image_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("utf-8")
    return [
        ImageContent(type="image", data=b64, mimeType=media),
        TextContent(type="text", text=_dumps_str(meta)),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict):
    """Dispatch MCP tool call to Synapse via WebSocket."""
    # Group-info tools return knowledge preamble directly (no Houdini)
    if name in _GROUP_INFO_TOOLS:
        return [TextContent(type="text", text=_GROUP_INFO_TOOLS[name])]

    # Inspector tool #44 -- custom pipeline (script composition, single
    # execute_python round-trip, StageAST parse, JSON serialization).
    if name == _INSPECTOR_TOOL_NAME:
        return await _inspector_call_tool(arguments)

    # Scout tool -- pure-Python federated retrieval + phantom-API grounding.
    if name == _SCOUT_TOOL_NAME:
        return await _scout_call_tool(arguments)

    # BLOCKS reconciler (M5) -- fixture apply/remove via the cognitive
    # Dispatcher and one execute_python round-trip.
    if name in _BLOCKS_TOOL_NAMES:
        return await _blocks_call_tool(name, arguments)

    # G1 port waves -- ported registry tools route through the cognitive
    # Dispatcher (Strangler Fig). Same command_type + payload + response
    # envelope as the TOOL_DISPATCH fallback below; the WS handler stays the
    # execution primitive (PORT_WAVE_MANIFEST OD-2(a)).
    if name in _PORTED_WAVE_TOOLS:
        return await _ported_call_tool(name, arguments)

    if name in PENDING_TOOL_REASONS:
        return _failure(_outcome_dict("tool.withheld", PENDING_TOOL_REASONS[name]))

    if name not in TOOL_DISPATCH:
        return _failure(_outcome_dict("request.unknown_tool", f"I don't recognize the tool '{name}'"))

    cmd_type, build_payload = TOOL_DISPATCH[name]
    from synapse.core.manual_history import STOP, includes_history
    if includes_history(cmd_type, arguments):
        return _failure(_outcome_dict("policy.safety_guard", STOP))

    payload = _UNBUILT
    try:
        payload = build_payload(arguments)
        data = await send_command(cmd_type, payload)

        # Image-producing tools: the file decides what may be sent (R-023).
        if name in ("houdini_capture_viewport", "houdini_render"):
            return _image_result_blocks(data)

        return [TextContent(type="text", text=_dumps_str(data))]
    except (ConnectionError, RuntimeError) as e:
        # A failed call is flagged isError with its outcome line first (Level 1, R-6 and F8).
        return _failure(_exc_outcome(e, cmd_type))
    except Exception as e:
        if payload is _UNBUILT and isinstance(e, (KeyError, ValueError, TypeError)):
            # Nothing was sent: the arguments do not fit the tool. The port-wave passthrough
            # gives these the same outcome (synapse.cognitive.tools.ws_passthrough).
            return _failure(_bad_arguments(e))
        logger.exception("Unexpected error in tool %s", name)
        return _failure(_exc_outcome(e, cmd_type))


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

async def _warmup():
    """Pre-connect to Synapse on startup -- makes first tool call instant.

    Uses _get_connection() to avoid a race with concurrent tool calls
    that would create a second connection and orphan the recv loop.
    """
    try:
        await _get_connection()
        logger.info("Warmup: connected to %s", SYNAPSE_URL)
    except Exception:
        logger.info("Warmup: Synapse not available yet (will retry on first tool call)")


def _atexit_cleanup():
    """Close the persistent WebSocket on interpreter shutdown."""
    global _ws_connection
    if _ws_connection is not None:
        try:
            loop = asyncio.get_event_loop()
            if not loop.is_closed():
                loop.run_until_complete(_ws_connection.close())
        except Exception:
            pass
        _ws_connection = None
    _signal_all_pending(ConnectionError("MCP server shutting down"))

atexit.register(_atexit_cleanup)


async def main():
    """Run the Synapse MCP server on stdio."""
    # Fire-and-forget warmup -- stdio server starts accepting immediately
    asyncio.get_running_loop().create_task(_warmup())
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )


if __name__ == "__main__":
    # Logging to stderr only -- never print to stdout (corrupts stdio JSON-RPC)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        stream=__import__("sys").stderr,
    )
    asyncio.run(main())
