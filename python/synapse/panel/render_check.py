"""The firefly check on a finished render: when to run it, and what to say about it.

Pure python: no Qt, no hou, no cv2. The pixels are read and scanned in the RETINA
worker, a separate process (``synapse.host.retina_worker``); this module only decides
whether a render gets a check, runs one check at a time off the main thread, and turns
the answer into one line for the chat (and a row on the Review face).

**Off unless set up.** Without a worker Python (``SYNAPSE_RETINA_WORKER_PYTHON``, or the
one saved with sight) there is no worker, so :func:`check_for` returns None: no thread and
no row. :func:`why_not` says so once per session, after the first render it could have read.

**With sight on**, the same background run then compares the render with the last one like
it (``synapse.sight.renders``). Its lines are the record's ``sight``, apart from the
firefly ``text``: a failure in one never hides the other.

**What is covered.** A render SYNAPSE ran and whose result came back to the panel's
chat with a product on disk (``houdini_render``). Renders started in Houdini's own UI,
by husk outside SYNAPSE, or as a sequence carry no such result and get no check.
"""

from __future__ import annotations

import html
import json
import logging
import os
import threading
from typing import Any, Callable, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

_REASON_LIMIT = 160

#: Said once per session. Turning it on is a prompt, handled by synapse.sight.settings.
OFF = ("The firefly check is off, so this render was not checked. To turn it on, type \"turn on sight\" "
       "with the full path to a python.exe that has OpenCV.")
_said_off = False


def _body(result: Any) -> Dict[str, Any]:
    """The render handler's own dict: ``result`` itself (Qt fallback path), or the JSON
    inside an MCP ``content`` text block. Empty when there is none."""
    if not isinstance(result, dict):
        return {}
    if isinstance(result.get("retina"), dict):
        return result
    content = result.get("content")
    for item in content if isinstance(content, list) else ():
        try:
            parsed = json.loads(item["text"])
        except (KeyError, TypeError, ValueError):
            continue
        if isinstance(parsed, dict) and isinstance(parsed.get("retina"), dict):
            return parsed
    return {}


def check_for(result: Any, receipt: Any) -> Optional[Dict[str, Any]]:
    """The check a render's ``result`` calls for, or None for no check.

    ``receipt`` is the T0 event for the same render. A failed one means the file on disk
    is missing, empty or from an earlier render, so there is nothing to scan; so does a
    viewport flipbook standing in for the render."""
    from synapse.host.retina_worker import configured_python

    if not configured_python() or not isinstance(receipt, dict):
        return None
    body = _body(result)
    product = body.get("output_file")
    if (receipt.get("verdict") == "fail" or body.get("flipbook_fallback")
            or not isinstance(product, str) or not product.lower().endswith(".exr")):
        return None
    check = {"product": product, "render": body["retina"].get("render_nonce")}
    known = _render_facts(body)
    return {**check, "facts": known} if known else check


def _render_facts(body: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """What sight needs to pair this render with an earlier one, or None. Read here,
    straight after the render, because the next call may change the scene."""
    try:
        from synapse.sight import renders, settings

        return renders.facts(body) if settings.is_on() else None
    except Exception as exc:  # noqa: BLE001 - the firefly check goes ahead without it
        logger.warning("sight could not note this render: %s", exc)
        return None


def why_not(result: Any, receipt: Any) -> Optional[str]:
    """The chat line for a render that gets no check though the check is set up, or
    None when there is nothing to say (not a render, or it gets one). With no worker
    the line is :data:`OFF`, once per session."""
    from synapse.host.retina_worker import configured_python

    if not isinstance(receipt, dict):
        return None
    body = _body(result)
    product = body.get("output_file")
    if not configured_python():
        global _said_off
        if (_said_off or receipt.get("verdict") == "fail" or body.get("flipbook_fallback")
                or not isinstance(product, str) or not product.lower().endswith(".exr")):
            return None
        _said_off = True
        return OFF
    if body.get("flipbook_fallback"):
        reason = "this is a viewport picture, not a render"
    elif receipt.get("verdict") == "fail":
        failed = [str(c.get("name")).replace("_", " ") for c in receipt.get("checks") or ()
                  if isinstance(c, dict) and c.get("pass") is False]
        reason = "the render did not pass its file check" + (
            f" ({', '.join(failed)})" if failed else "")
    elif not isinstance(product, str) or not product.lower().endswith(".exr"):
        reason = "it reads EXR files only"
    else:
        return None
    return f"Firefly check did not run: {reason}."


def _scan(product: str) -> Dict[str, Any]:
    from synapse.host.retina_worker import run_fireflies

    return run_fireflies(product, roots=[os.path.dirname(os.path.abspath(product))])


def _look(known: Dict[str, Any]) -> Tuple[str, ...]:
    """The comparison with the last render like this one. Sight switched off since
    the render finished: no worker starts, and a late answer is dropped. Paused reads
    off on the button, so nothing is compared then either."""
    from synapse.sight import last, renders, settings

    offs = settings.off_count()
    if settings.paused() or not settings.is_on():
        return ()
    with settings.looking(offs):
        lines = renders.look(known)
    if settings.off_count() != offs or not settings.is_on():
        last.remember(None)
        return ()
    return lines


class RenderChecker:
    """Runs checks one at a time on a background thread.

    ``publish`` gets ``{"product", "render", "passed", "text"}`` on that thread, and
    ``sight`` when there was an earlier render to compare with; the panel passes a Qt
    signal's ``emit``. While one runs, only the newest request waits:
    an artist iterating wants the last frame's answer, not a queue."""

    def __init__(self, publish: Callable[[Dict[str, Any]], None],
                 scan: Callable[[str], Dict[str, Any]] = _scan,
                 look: Callable[[Dict[str, Any]], Tuple[str, ...]] = _look) -> None:
        self._publish, self._scan, self._look = publish, scan, look
        self._lock = threading.Lock()
        self._running = False
        self._waiting: Optional[Dict[str, Any]] = None

    def submit(self, check: Dict[str, Any]) -> None:
        with self._lock:
            if self._running:
                self._waiting = check
                return
            self._running = True
        threading.Thread(target=self._work, args=(check,),
                         name="synapse-render-check", daemon=True).start()

    def _work(self, check: Optional[Dict[str, Any]]) -> None:
        while check is not None:
            try:
                passed, text = describe(self._scan(check["product"]))
            except Exception as exc:  # noqa: BLE001 - said in the row, never raised into Qt
                logger.warning("render check failed on %s: %s", check["product"], exc)
                passed, text = None, _no_answer(f"{type(exc).__name__}: {exc}")
            record = {k: v for k, v in check.items() if k != "facts"}
            record.update(passed=passed, text=text)
            try:
                lines = self._look(check["facts"]) if check.get("facts") else ()
            except Exception as exc:  # noqa: BLE001 - said in the chat, like a failed scan
                logger.warning("render comparison failed on %s: %s", check["product"], exc)
                lines = ("Could not compare this render with an earlier one.",)
            if lines:
                record["sight"] = tuple(lines)
            try:
                self._publish(record)
            except RuntimeError:
                pass  # the panel closed while the scan ran; nobody is left to tell
            with self._lock:
                check, self._waiting = self._waiting, None
                self._running = check is not None


def _no_answer(reason: Any) -> str:
    reason = str(reason or "no reason given")
    if reason.startswith("inconclusive: "):
        reason = reason[len("inconclusive: "):]
    if len(reason) > _REASON_LIMIT:
        reason = reason[:_REASON_LIMIT].rstrip() + "..."
    return f"Fireflies: no answer ({reason})"


def describe(result: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    """``(passed, line)`` for a worker result. ``passed`` is the check's own verdict:
    possible fireflies are for the artist to judge and do not fail a frame (owner ruling
    QC-FIREFLY-RULES); None means the check could not answer."""
    check = result.get("check") or {}
    passed, count = check.get("pass"), check.get("count")
    if passed is None or count is None:
        return None, _no_answer(result.get("reason") or check.get("detail"))
    text = "Fireflies: none found" if count == 0 else f"Fireflies: {count:,} possible"
    if count and result.get("mask_path"):
        text += f", marked in {os.path.basename(result['mask_path'])}"
    broken = check.get("nonfinite_pixels")
    if broken:
        text += f"; {broken:,} broken pixel{'' if broken == 1 else 's'} (NaN or Inf)"
    ran = (check.get("backend") or {}).get("noise")
    return passed, text + {"cuda": " (on the GPU)", "cpu": " (on the CPU)"}.get(ran, "")


def with_answer(receipt: Dict[str, Any], record: Dict[str, Any]) -> Dict[str, Any]:
    """The T0 ``receipt`` with the answer as its last check row. The face draws a check's
    name as rich text, so the line is escaped: it can carry a file name."""
    row = {"name": html.escape(record["text"]), "pass": record["passed"]}
    return {**receipt, "checks": [*(receipt.get("checks") or []), row]}
