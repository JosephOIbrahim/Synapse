"""Session journal for SYNAPSE — append-only log of tool executions,
slash commands, and events.  Stored at $HIP/claude/journal.log and
searchable via /journal.  Feeds into scene memory.

Thread-safe, works with or without Houdini (hou).
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import sys
import tempfile
import threading
import time

from synapse.panel.designsystem import tokens as _ds
from html import escape as html_escape
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Houdini import guard
# ---------------------------------------------------------------------------
_HOU_AVAILABLE = False
try:
    import hou  # type: ignore[import-untyped]
    _HOU_AVAILABLE = True
except ImportError:
    hou = None

# ---------------------------------------------------------------------------
# Tool summarisation helpers
# ---------------------------------------------------------------------------
def _first(inp: dict, *keys: str) -> str:
    """The first non-empty value among ``keys``, as text; "" when none.
    Each summary names the tool's real input keys (mcp/_tool_registry.py)
    first and ``path`` last, for older callers that sent it."""
    for key in keys:
        value = inp.get(key)
        if value not in (None, ""):
            return str(value)
    return ""


def _created_at(inp: dict) -> str:
    """houdini_create_node sends ``parent`` and an optional ``name``: the
    node's requested path is parent/name (Houdini may rename it)."""
    parent = _first(inp, "parent")
    name = _first(inp, "name")
    if parent and name:
        return parent.rstrip("/") + "/" + name
    return parent or _first(inp, "path")


def _set_words(inp: dict) -> str:
    """houdini_set_parm sends ``node`` with ``parm`` and ``value``, or
    ``parms`` ({name: value}), or ``flags``."""
    node = _first(inp, "node", "path")
    parms = inp.get("parms")
    if isinstance(parms, dict) and parms:
        return "Set %s: %s" % (node, ", ".join(
            "%s = %s" % (k, v) for k, v in parms.items()))
    if inp.get("repair"):
        return "Applied the shader fix on %s" % node
    flags = inp.get("flags")
    if isinstance(flags, dict) and flags:
        return "Set flags on %s: %s" % (node, ", ".join(
            "%s = %s" % (k, v) for k, v in flags.items()))
    return "Set %s/%s = %s" % (node, inp.get("parm", ""), inp.get("value", ""))


# Keys checked against each tool's input schema in mcp/_tool_registry.py.
TOOL_SUMMARIES: Dict[str, Any] = {
    "houdini_create_node": lambda inp, res, err: (
        f"Created {inp.get('type', '')} at {_created_at(inp)}"
    ),
    "houdini_set_parm": lambda inp, res, err: _set_words(inp),
    "houdini_connect_nodes": lambda inp, res, err: (
        f"Connected {_first(inp, 'source')} -> {_first(inp, 'target', 'destination')}"
    ),
    "houdini_delete_node": lambda inp, res, err: (
        f"Deleted {_first(inp, 'node', 'path')}"
    ),
    "houdini_execute_python": lambda inp, res, err: (
        f"Ran Python ({len(inp.get('code', ''))} chars)"
    ),
    "houdini_execute_vex": lambda inp, res, err: (
        f"Ran VEX on {_first(inp, 'input_node', 'node_path', 'path')}"
        if _first(inp, 'input_node', 'node_path', 'path')
        else f"Ran VEX ({len(inp.get('snippet', ''))} chars)"
    ),
    "houdini_render": lambda inp, res, err: (
        f"Rendered {_first(inp, 'node', 'rop_path', 'path') or 'the ROP the server found'}"
    ),
    "houdini_hda_package": lambda inp, res, err: (
        f"Packaged HDA '{inp.get('name', '')}'"
    ),
}


def _summarize_tool(
    tool_name: str,
    tool_input: dict,
    result: Any,
    error: Optional[str],
) -> str:
    """Return a concise one-line summary for a tool execution."""
    summarizer = TOOL_SUMMARIES.get(tool_name)
    if summarizer is not None:
        try:
            summary = summarizer(tool_input, result, error)
        except Exception:
            summary = _truncate_input(tool_input)
    else:
        summary = _truncate_input(tool_input)

    if error:
        truncated_err = error[:60]
        summary = f"{summary} [FAILED: {truncated_err}]"

    return summary


def _truncate_input(tool_input: dict, max_len: int = 80) -> str:
    """JSON-dump *tool_input* and truncate to *max_len* characters."""
    try:
        raw = json.dumps(tool_input, ensure_ascii=False, default=str)
    except Exception:
        raw = str(tool_input)
    if len(raw) > max_len:
        return raw[: max_len - 3] + "..."
    return raw


def _resolve_log_dir() -> str:
    """Derive a log directory from the current Houdini scene or fall back to
    a temp directory.
    """
    if _HOU_AVAILABLE and hou is not None:
        try:
            from synapse.server.main_thread import run_on_main
            # The same folder the conversation uses: an unsaved scene's path is
            # under Houdini's install folder. Resolved in ONE main-thread call,
            # because the unsaved check and its folder read hou as well.
            from synapse.server.session_store import _scene_dir

            def _resolve():
                hip_path = hou.hipFile.path()
                return _scene_dir(hip_path) if hip_path else None
            scene_dir = run_on_main(_resolve, label="session_journal:scene_dir")
            if scene_dir:
                return os.path.join(scene_dir, "claude")
        except Exception:
            pass
    return os.path.join(tempfile.gettempdir(), "synapse_journal")


# ---------------------------------------------------------------------------
# SessionJournal
# ---------------------------------------------------------------------------
class SessionJournal:
    """Append-only session journal.  One line per entry, plain text."""

    def __init__(self, log_dir: str = "") -> None:
        if not log_dir:
            log_dir = _resolve_log_dir()

        self._log_dir: str = log_dir
        os.makedirs(self._log_dir, exist_ok=True)

        self._log_path: str = os.path.join(self._log_dir, "journal.log")
        self._lock = threading.Lock()

        # In-memory counters
        self._tool_count: int = 0
        self._cmd_count: int = 0
        self._event_count: int = 0
        self._start_time: float = time.time()

    # -- internal helpers ---------------------------------------------------

    @staticmethod
    def _timestamp() -> str:
        """Stamp one entry with a full local date-time plus UTC offset.

        Per entry, not once per file: the journal is append-only and is not
        rotated, so a single header would leave every line after midnight as
        ambiguous as no date at all.  The offset is explicit so the stamp never
        has to be *assumed* to be local or UTC, and so elapsed-time arithmetic
        across a DST boundary stays correct -- INTENT.md Section 9 asks for
        measured time-to-result and dispatch-stop latency, neither of which is
        computable from a time of day alone.

        Lines written before this carry a bare ``%H:%M:%S``; readers must keep
        accepting both (see harness/notes/econ/econ_call_evidence.py).
        """
        return datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S%z")

    def _append(self, line: str) -> None:
        """Thread-safe append of a single line to the journal file."""
        with self._lock:
            try:
                with open(self._log_path, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError as exc:
                logger.warning("journal write error: %s", exc)

    # -- public API ---------------------------------------------------------

    def log_tool(
        self,
        tool_name: str,
        tool_input: dict,
        result: Any,
        error: Optional[str] = None,
        duration_ms: int = 0,
    ) -> None:
        """Log a tool execution."""
        summary = _summarize_tool(tool_name, tool_input, result, error)
        ts = self._timestamp()
        line = f"[{ts}] TOOL {tool_name}: {summary} ({duration_ms} ms)"
        self._append(line)
        self._tool_count += 1

    def log_command(self, command: str, result_summary: str = "") -> None:
        """Log a slash command execution."""
        ts = self._timestamp()
        line = f"[{ts}] CMD {command}: {result_summary}"
        self._append(line)
        self._cmd_count += 1

    def log_event(self, event_type: str, message: str) -> None:
        """Log a generic event (shot_login, diagnosis, preflight, error, etc.)."""
        ts = self._timestamp()
        line = f"[{ts}] {event_type.upper()} {message}"
        self._append(line)
        self._event_count += 1

    def search(self, query: str, limit: int = 50) -> List[str]:
        """Search journal entries matching *query* (case-insensitive).

        Returns matching lines most-recent-first.  If *query* is empty,
        returns the last *limit* entries.
        """
        if not query:
            return self.get_entries(limit)

        query_lower = query.lower()
        try:
            with self._lock:
                with open(self._log_path, "r", encoding="utf-8") as fh:
                    lines = fh.read().splitlines()
        except FileNotFoundError:
            return []
        except OSError as exc:
            logger.warning("journal read error: %s", exc)
            return []

        matched = [ln for ln in lines if query_lower in ln.lower()]
        matched.reverse()
        return matched[:limit]

    def get_session_summary(self) -> str:
        """Brief summary of the current session from in-memory counters."""
        elapsed_min = int((time.time() - self._start_time) / 60)
        return (
            f"Session: {elapsed_min}min, "
            f"{self._tool_count} tools, "
            f"{self._cmd_count} commands"
        )

    def get_entries(self, limit: int = 50) -> List[str]:
        """Return the last *limit* entries from the journal file."""
        try:
            with self._lock:
                with open(self._log_path, "r", encoding="utf-8") as fh:
                    lines = fh.read().splitlines()
        except FileNotFoundError:
            return []
        except OSError as exc:
            logger.warning("journal read error: %s", exc)
            return []

        return lines[-limit:]


# ---------------------------------------------------------------------------
# HTML formatter
# ---------------------------------------------------------------------------

def format_journal_html(entries: List[str], query: str = "") -> str:
    """Format journal entries as HTML for a QTextEdit widget.

    - Monospace font for log lines.
    - Matching *query* terms highlighted in bold orange.
    - Header line with counts.
    """
    parts: List[str] = [
        "<div style='font-family: monospace; font-size: 13px;'>"
    ]

    # Header
    if query:
        header = f"Found {len(entries)} entries matching '<b>{html_escape(query)}</b>'"
    else:
        header = f"Last {len(entries)} entries"
    parts.append(f"<p style='color: {_ds.TEXT_SECONDARY};'>{header}</p>")

    # Entries
    for entry in entries:
        safe = html_escape(entry)
        if query:
            # Case-insensitive highlight
            lower_safe = safe.lower()
            lower_q = query.lower()
            idx = 0
            highlighted: List[str] = []
            while idx < len(safe):
                pos = lower_safe.find(lower_q, idx)
                if pos == -1:
                    highlighted.append(safe[idx:])
                    break
                highlighted.append(safe[idx:pos])
                matched_text = safe[pos : pos + len(query)]
                highlighted.append(
                    f"<b style='color: {_ds.WARN};'>{matched_text}</b>"
                )
                idx = pos + len(query)
            safe = "".join(highlighted)
        parts.append(f"<div style='margin: 2px 0;'>{safe}</div>")

    parts.append("</div>")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------
_journal_instance: Optional[SessionJournal] = None


def get_journal(log_dir: str = "") -> SessionJournal:
    """Get or create the singleton journal instance."""
    global _journal_instance
    if _journal_instance is None:
        _journal_instance = SessionJournal(log_dir)
    return _journal_instance
