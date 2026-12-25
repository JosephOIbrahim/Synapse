"""Thin host adapter for the supervised RETINA worker (NR-WORKER-SUPERVISED).

The host never touches pixels. This module writes a small request JSON, launches
the R4 CPU worker interpreter on ``retina/worker_entrypoint.py`` under a timeout,
kills it when the timeout passes, and validates the one result JSON the worker
writes beside the request. Only paths and small JSON cross the boundary (I-3).

Invariants:

* **I-1** No ``cv2``, no ``numpy``, no ``retina`` module, no ``hou``. Standard library
  only, but for two small sight modules loaded when used: ``synapse.sight.contract``
  (the answer's shape) and ``synapse.sight.settings`` (the saved interpreter). The protocol constants below are copies of the worker's, kept in
  step by ``tests/test_retina_worker_contract.py``.
* **I-2** Refuses the main thread. A call on ``threading.main_thread()`` (Houdini's
  UI thread) raises :class:`MainThreadRefused` before anything is written or
  launched. Raising, not returning inconclusive, because the call is a caller bug
  that would block the UI for up to the timeout; it must fail loudly in
  development, not read as "the scan could not run".
* **D3** The interpreter is ``SYNAPSE_RETINA_WORKER_PYTHON``, else the one the artist
  named when turning sight on (:func:`configured_python`), an explicit absolute
  path to an existing ``*.exe`` file (owner DECISION 2026-11-10: a ``.bat``/``.cmd``
  or any other suffix is not launched). Unset, relative, not an ``.exe``, or not an
  existing file (a bare ``python`` included): inconclusive ``not_configured``.
  Nothing is discovered.
* **D4** Default timeout :data:`DEFAULT_TIMEOUT_S` (60 s), a safety bound, not a
  QC time budget.
* **I-7** A request that cannot be written, a worker that cannot start, times
  out, floods its pipes, exits non-zero, or leaves a missing, oversized or garbled
  result (a missing key included) gives an inconclusive result that says why. What raises is caller error:
  :class:`MainThreadRefused`, :class:`ValueError` for a bad ``timeout``, and the
  ``TypeError`` of arguments that are not paths (``roots=None``, say).

The worker runs as ``<python> -E -s -B -m retina.worker_entrypoint <request>`` with
the repository root (found from this file) as its working directory. ``-E``
ignores ``PYTHONPATH``/``PYTHONHOME``, which inside Houdini point at Houdini's own
Python; ``-s`` drops the user site; ``-B`` writes no bytecode into the tree.
(``-I`` is not used: it implies ``-P``, which removes the working directory from
``sys.path`` and with it ``retina``.)

Returned dict (also the shape of an adapter-side inconclusive)::

    {"protocol", "request_id", "op",
     "status": "ok"|"refused"|"error"|"inconclusive",
     "code": <str or None>, "pass": True|False|None, "reason": <str or None>,
     "check": {"name", "pass", "detail", ...}, "event": <tier-1 event or None>,
     "mask_path": <str or None>,
     "worker": {"python", "returncode", "elapsed_s", "stderr_tail"}}

Sight's three ops (docs/SIGHT.md) have their own functions: :func:`run_change` returns a
``synapse.sight.contract.Finding``, :func:`run_check` a tuple of its ``Check`` and :func:`run_hello` a small dict. Every problem
with the worker, its result or the arguments becomes an answer in plain words there;
only a call on the main thread raises.

``refused`` and ``error`` come from the worker; ``inconclusive`` from this adapter.
``event`` is None when the adapter, not the worker, wrote the result (it imports no
``retina`` module to build one); ``check`` is always present so a caller can roll it
up.
"""

from __future__ import annotations

import json
import logging
import math
import os
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

#: Environment variable naming the worker interpreter (owner ruling D3).
ENV_VAR = "SYNAPSE_RETINA_WORKER_PYTHON"

#: Protocol tag; must equal ``retina.worker_entrypoint.PROTOCOL``.
PROTOCOL = "synapse.retina.worker/1"

#: Worker module, run with ``-m`` from the repository root.
WORKER_MODULE = "retina.worker_entrypoint"

#: Safety bound on one worker run, seconds (owner ruling D4).
DEFAULT_TIMEOUT_S = 60.0

#: The same for sight: a comparison is part of an answer, so it may not hold one up.
CHANGE_TIMEOUT_S = 10.0
HELLO_TIMEOUT_S = 20.0

#: Check names per op; must match the worker's ``CHECK_NAMES``.
CHECK_NAMES = {"fireflies": "firefly_scan", "change": "picture_change", "check": "picture_check",
               "sequence": "picture_sequence", "hello": "worker_hello"}

_STDOUT_LIMIT = 64 * 1024
_STDERR_LIMIT = 64 * 1024
_RESULT_LIMIT = 4 * 1024 * 1024
_STDERR_TAIL = 2000

_WORKER_STATUSES = ("ok", "refused", "error")
#: The keys copied from a worker result into the returned dict.
_RESULT_KEYS = ("protocol", "request_id", "op", "status", "code", "pass", "reason",
                "check", "event", "mask_path")
_VERDICTS = {True: "pass", False: "fail", None: "inconclusive"}

# python/synapse/host/retina_worker.py -> the repository root.
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


class MainThreadRefused(RuntimeError):
    """The adapter was called on the main thread (I-2)."""


logger = logging.getLogger(__name__)


def configured_python() -> str:
    """The worker's Python: the environment variable, else the one saved with sight's
    settings, else "". Not checked here: every launch does that."""
    named = os.environ.get(ENV_VAR, "")
    if named:
        return named
    try:
        from synapse.sight.settings import saved_python

        saved = saved_python()
    except Exception:  # noqa: BLE001 - no settings, or damaged ones, mean not set up
        logger.debug("no saved worker Python", exc_info=True)
        return ""
    return saved if isinstance(saved, str) else ""


def _worker_argv(python: str, request_path: str) -> List[str]:
    """The worker command line. A seam: tests swap in stand-in commands."""
    return [python, "-E", "-s", "-B", "-m", WORKER_MODULE, request_path]


def _result_path_for(request_path: str) -> str:
    """Mirror of ``retina.worker_entrypoint.result_path_for``."""
    base = request_path[: -len(".json")] if request_path.lower().endswith(".json") else request_path
    return base + ".result.json"


def _check_name(op: str) -> str:
    return CHECK_NAMES.get(op, op or "worker")


def _inconclusive(request_id: str, op: str, code: str, reason: str,
                  worker: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "protocol": PROTOCOL,
        "request_id": request_id,
        "op": op,
        "status": "inconclusive",
        "code": code,
        "pass": None,
        "reason": reason,
        "check": {"name": _check_name(op), "pass": None, "detail": f"inconclusive: {reason}"},
        "event": None,
        "mask_path": None,
        "worker": worker,
    }


def _same_dir(a: str, b: str) -> bool:
    def norm(p: str) -> str:
        return os.path.normcase(os.path.dirname(os.path.realpath(p)))

    return norm(a) == norm(b)


def _validate_result(raw: Any, request_id: str, op: str, product: str) -> Optional[str]:
    """Why ``raw`` is not a valid answer to this request, or None when it is."""
    if not isinstance(raw, dict):
        return f"result is a JSON {type(raw).__name__}, not an object"
    if raw.get("protocol") != PROTOCOL:
        return f"result protocol {raw.get('protocol')!r} is not {PROTOCOL!r}"
    if raw.get("request_id") != request_id:
        return f"result answers request {raw.get('request_id')!r}, not {request_id!r}"
    if raw.get("op") != op:
        return f"result is for op {raw.get('op')!r}, not {op!r}"
    # Every key the caller's result copies must be present: a missing one would
    # otherwise raise KeyError out of run_worker instead of reading inconclusive.
    missing = [key for key in _RESULT_KEYS if key not in raw]
    if missing:
        return f"result lacks {', '.join(missing)}"
    status = raw.get("status")
    if status not in _WORKER_STATUSES:
        return f"result status {status!r} is not one of {list(_WORKER_STATUSES)}"
    passed = raw.get("pass", "missing")
    if not (passed is True or passed is False or passed is None):
        return f"result pass {passed!r} is not true, false or null"
    reason = raw.get("reason")
    if passed is None:
        if not isinstance(reason, str) or not reason:
            return "result pass is null without a reason"
    elif reason is not None:
        return "result carries a reason with a pass/fail verdict"
    code = raw.get("code")
    if code is not None and not isinstance(code, str):
        return f"result code {code!r} is not a string"
    if status != "ok" and (passed is not None or not code):
        return f"a {status} result must have pass null and a code"
    check = raw.get("check")
    if not isinstance(check, dict):
        return "result has no check"
    if not isinstance(check.get("name"), str) or not isinstance(check.get("detail"), str):
        return "result check lacks a name or detail"
    if "pass" not in check or check["pass"] is not passed:
        return f"result check pass {check.get('pass')!r} disagrees with result pass {passed!r}"
    event = raw.get("event")
    if not isinstance(event, dict):
        return "result has no event"
    if event.get("ch") != "perception" or event.get("tier") != 1:
        return f"result event is not a tier-1 perception event (ch {event.get('ch')!r}, tier {event.get('tier')!r})"
    if event.get("checks") != [check]:
        return "result event does not carry exactly the result's check"
    if event.get("verdict") != _VERDICTS[passed]:
        return f"result event verdict {event.get('verdict')!r} disagrees with pass {passed!r}"
    mask = raw.get("mask_path")
    if mask is not None:
        if not isinstance(mask, str) or status != "ok":
            return "result mask_path is not a string on an ok result"
        if not _same_dir(mask, product):
            return f"result mask {mask!r} is not beside the frame {product!r}"
    return None


def _number(value: Any, low: float, high: float) -> bool:
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value) and low <= value <= high)


def _bad_region(region: Any) -> Optional[str]:
    if not isinstance(region, dict):
        return "a region is not an object"
    box, points, stops = region.get("box"), region.get("points"), region.get("stops")
    if not (isinstance(box, list) and len(box) == 4 and all(_number(v, 0, 1) for v in box)
            and box[0] < box[2] and box[1] < box[3]):
        return f"a region has box {box!r}"
    if not _number(region.get("share"), 0, 1):
        return f"a region has share {region.get('share')!r}"
    if region.get("kind") not in ("brighter", "darker", "color", "shape"):
        return f"a region has kind {region.get('kind')!r}"
    if stops is not None and not _number(stops, -64, 64):
        return f"a region has stops {stops!r}"
    if not (isinstance(points, list) and len(points) <= 3
            and all(isinstance(p, list) and len(p) == 2 and all(_number(v, 0, 1) for v in p) for p in points)):
        return "a region has bad points"
    return None


def _bad_finding(finding: Any, picture: str) -> Optional[str]:
    """Why a worker's ``finding`` is not one this host can use, or None."""
    if not isinstance(finding, dict):
        return "result has no finding"
    status, why = finding.get("status"), finding.get("why")
    if status not in ("changed", "unchanged", "unclear"):
        return f"finding status {status!r} is not one the worker gives"
    if not isinstance(why, str) or (status == "unclear") != bool(why):
        return "finding has a reason exactly when it is unclear, and this one does not"
    regions = finding.get("regions")
    if not isinstance(regions, list) or len(regions) > 6 or (status == "changed") != bool(regions):
        return "finding regions do not fit its status"
    for region in regions:
        bad = _bad_region(region)
        if bad:
            return bad
    more = finding.get("more_regions")
    if isinstance(more, bool) or not isinstance(more, int) or more < 0:
        return f"finding more_regions is {more!r}"
    if not isinstance(finding.get("whole_picture"), bool) or not isinstance(finding.get("tiny"), bool):
        return "finding whole_picture or tiny is not true or false"
    if not _number(finding.get("share"), 0, 1) or not _number(finding.get("took_ms"), 0, 1e9):
        return "finding share or took_ms is out of range"
    if finding.get("ran_on") not in ("cpu", "gpu"):
        return f"finding ran_on is {finding.get('ran_on')!r}"
    drawn = finding.get("picture")
    if drawn and (not picture or not isinstance(drawn, str)
                  or os.path.normcase(os.path.realpath(drawn)) != os.path.normcase(os.path.realpath(picture))):
        return "finding names a picture nobody asked for"
    return None


def _bad_look(look: Any) -> Optional[str]:
    if not isinstance(look, dict) or not isinstance(look.get("why"), str) or look.get("ran_on") not in ("cpu", "gpu"):
        return "result has no usable look"
    checks = look.get("checks")
    if not isinstance(checks, list) or len(checks) > 8 or bool(checks) == bool(look["why"]):
        return "look has answers exactly when it has no reason, and this one does not"
    for check in checks:
        if not isinstance(check, dict) or check.get("answer") not in ("ok", "fault", "unsure") \
                or check.get("name") not in ("empty", "dark", "bright", "noise", "subject"):
            return "look has an answer this host does not know"
        if not all(_number(v, 0, 1e9) for k, v in check.items() if k not in ("name", "answer")):
            return f"look has a bad number for {check['name']}"
        if check["name"] in ("bright", "noise") and not _number(check.get("share"), 0, 1):
            return f"look has no share for {check['name']}"
    return None


def _bad_sequence(run: Any, asked: Dict[str, Any]) -> Optional[str]:
    if not isinstance(run, dict) or run.get("ran_on") not in ("", "cpu", "gpu", "both") \
            or not isinstance(run.get("why_cpu"), str):
        return "result has no usable sequence"
    rows = run.get("frames")
    if not isinstance(rows, list) or [r.get("frame") if isinstance(r, dict) else None for r in rows] \
            != list(range(asked["first"], asked["last"] + 1)):
        return "sequence does not have the frames asked for"
    known = {"change": ("changed", "unchanged"), "fireflies": ("clean", "fireflies")}[asked["job"]]
    for row in rows:
        if row.get("status") not in (*known, "broken", "unclear", "missing", "unread"):
            return f"frame {row['frame']} has a status this host does not know"
        if row["status"] == "fireflies" and not _number(row.get("count"), 1, 1e9):
            return f"frame {row['frame']} has no count"
        if row["status"] in ("unclear", "missing", "unread") and not isinstance(row.get("why"), str):
            return f"frame {row['frame']} has no reason"
        if row["status"] == "changed":
            if not _number(row.get("share"), 0, 1) or not isinstance(row.get("regions"), list) \
                    or not (row["regions"] or row.get("whole_picture") is True):
                return f"frame {row['frame']} says changed without saying where"
            for region in row["regions"]:
                box = region.get("box") if isinstance(region, dict) else None
                if not isinstance(box, list) or len(box) != 4 or not all(_number(v, 0, 1) for v in box) \
                        or region.get("kind") not in ("brighter", "darker", "color", "shape"):
                    return f"frame {row['frame']} has a damaged area"
    return None


def _bad_hello(hello: Any) -> Optional[str]:
    if not isinstance(hello, dict):
        return "result has no hello"
    if not all(isinstance(hello.get(k), str) for k in ("opencv", "numpy", "openimageio", "gpu_name", "gpu_why")):
        return "hello lacks a version or a name"
    return None if isinstance(hello.get("gpu"), bool) else "hello gpu is not true or false"


def _launch(argv: List[str], cwd: str, timeout: float) -> Dict[str, Any]:
    """Run ``argv`` with bounded pipes and a hard deadline (the pattern of
    ``synapse.loop.subprocess_port._run_bounded``, copied, not imported).

    Returns ``{"returncode", "stderr", "failure"}``; ``failure`` is None or one of
    ``("timeout", why)``, ``("output_limit", why)``, ``("launch_failed", why)``.
    The child is killed on every path that leaves it running.
    """
    try:
        process = subprocess.Popen(
            argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, bufsize=0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, ValueError) as exc:
        return {"returncode": None, "stderr": "",
                "failure": ("launch_failed", f"worker could not start: {type(exc).__name__}: {exc}")}
    deadline = time.monotonic() + timeout
    stdout, stderr = bytearray(), bytearray()
    failure: List[Any] = []
    lock, wake = threading.Lock(), threading.Event()

    def fail(code: str, message: str) -> None:
        with lock:
            if not failure:
                failure.append((code, message))
        wake.set()

    def read(stream: Any, captured: bytearray, limit: int, name: str) -> None:
        try:
            while True:
                chunk = stream.read(16384)
                if not chunk:
                    return
                remaining = limit - len(captured)
                captured.extend(chunk[:remaining])
                if len(chunk) > remaining:
                    fail("output_limit", f"worker {name} exceeds {limit} byte limit; killed")
                    return
        except (OSError, ValueError) as exc:
            fail("output_limit", f"worker {name} read failed: {type(exc).__name__}")
        finally:
            stream.close()
            wake.set()

    threads = [
        threading.Thread(target=read, args=(process.stdout, stdout, _STDOUT_LIMIT, "stdout"), daemon=True),
        threading.Thread(target=read, args=(process.stderr, stderr, _STDERR_LIMIT, "stderr"), daemon=True),
    ]
    try:
        for thread in threads:
            thread.start()
        while True:
            with lock:
                if failure:
                    break
            if process.poll() is not None and all(not t.is_alive() for t in threads):
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                fail("timeout", f"worker timed out after {timeout:g} s; killed")
                break
            wake.wait(min(remaining, 0.02))
            wake.clear()
    finally:
        if process.poll() is None:
            process.kill()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        for thread in threads:
            if thread.ident is not None:
                thread.join(timeout=1)
    return {
        "returncode": process.returncode,
        "stderr": bytes(stderr).decode("utf-8", errors="replace"),
        "failure": failure[0] if failure else None,
    }


def _refuse_main_thread() -> None:
    if threading.current_thread() is threading.main_thread():
        raise MainThreadRefused(
            "the RETINA worker adapter blocks for up to its timeout and refuses the main "
            "thread (I-2); call it from a worker thread")


def _exchange(op: str, fields: Dict[str, Any], python: str, timeout: float,
              work_dir: Optional[str] = None) -> Dict[str, Any]:
    """One worker run: check the interpreter, write the request, launch, read and
    validate the result. A problem is an ``inconclusive`` result with a code."""
    request_id = uuid.uuid4().hex
    started = time.monotonic()
    worker: Dict[str, Any] = {"python": None, "returncode": None, "elapsed_s": 0.0, "stderr_tail": ""}

    def done(result: Dict[str, Any]) -> Dict[str, Any]:
        worker["elapsed_s"] = round(time.monotonic() - started, 3)
        return result

    worker["python"] = python or None
    # PLAN_GAP: D3 says "explicit path, no discovery" but not whether a relative
    # path counts. Implemented as: absolute path to an existing file only; a bare
    # "python" or a relative path would resolve against PATH/cwd, i.e. discovery.
    # Owner DECISION 2026-11-10: the file must also be a *.exe (any case). A
    # .bat/.cmd would run through cmd.exe and re-parse the command line; every
    # other suffix (none included) is not launched either, on every platform.
    if (not python or not os.path.isabs(python) or not python.lower().endswith(".exe")
            or not os.path.isfile(python)):
        return done(_inconclusive(
            request_id, op, "not_configured",
            f"worker not configured: {ENV_VAR} or sight's settings must name an existing interpreter *.exe by "
            f"absolute path (got {python!r}); no interpreter is discovered", worker))
    entry = os.path.join(_REPO_ROOT, *WORKER_MODULE.split(".")) + ".py"
    if not os.path.isfile(entry):
        return done(_inconclusive(request_id, op, "entrypoint_missing",
                                  f"worker entrypoint not found at {entry}", worker))

    request = {"protocol": PROTOCOL, "request_id": request_id, "op": op, **fields}
    try:
        call_dir = tempfile.mkdtemp(prefix="retina-worker-", dir=work_dir)
    except OSError as exc:
        return done(_inconclusive(request_id, op, "request_failed",
                                  f"could not create the request directory in {work_dir!r}: "
                                  f"{type(exc).__name__}: {exc}", worker))
    try:
        request_path = os.path.join(call_dir, f"request-{request_id}.json")
        result_path = _result_path_for(request_path)
        try:
            with open(request_path, "w", encoding="utf-8") as fh:
                json.dump(request, fh)
        except OSError as exc:
            return done(_inconclusive(request_id, op, "request_failed",
                                      f"could not write the request: {type(exc).__name__}: {exc}",
                                      worker))

        run = _launch(_worker_argv(python, request_path), _REPO_ROOT, float(timeout))
        worker["returncode"] = run["returncode"]
        worker["stderr_tail"] = run["stderr"][-_STDERR_TAIL:]
        if run["failure"] is not None:
            code, why = run["failure"]
            return done(_inconclusive(request_id, op, code, why, worker))
        # PLAN_GAP: the plan does not say what a non-zero exit with a valid result
        # means. Implemented as: inconclusive. The worker exits 0 whenever it
        # wrote a result, so anything else is a crash after (or while) writing.
        if run["returncode"] != 0:
            tail = worker["stderr_tail"].strip().splitlines()[-1:] or [""]
            return done(_inconclusive(
                request_id, op, "worker_exit",
                f"worker exited with status {run['returncode']}: {tail[0]}", worker))
        if not os.path.isfile(result_path):
            return done(_inconclusive(request_id, op, "no_result",
                                      "worker exited 0 without writing a result", worker))
        size = os.path.getsize(result_path)
        if size > _RESULT_LIMIT:
            return done(_inconclusive(request_id, op, "bad_result",
                                      f"result is {size} bytes, over the {_RESULT_LIMIT} byte cap", worker))
        try:
            with open(result_path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError, RecursionError) as exc:
            # RecursionError: a deeply nested document under the size cap.
            return done(_inconclusive(request_id, op, "bad_result",
                                      f"result is not readable JSON: {type(exc).__name__}: {exc}", worker))
        why = _validate_result(raw, request_id, op, fields.get("product", ""))
        if why is None and op == "change" and raw["status"] == "ok":
            why = _bad_finding(raw.get("finding"), fields.get("picture", ""))
        if why is None and op == "hello" and raw["status"] == "ok":
            why = _bad_hello(raw.get("hello"))
        if why is None and op == "check" and raw["status"] == "ok":
            why = _bad_look(raw.get("look"))
        if why is None and op == "sequence" and raw["status"] == "ok":
            why = _bad_sequence(raw.get("sequence"), fields)
        if why is not None:
            return done(_inconclusive(request_id, op, "bad_result", why, worker))
        result = {key: raw[key] for key in _RESULT_KEYS}
        for extra in ("finding", "hello", "look", "sequence"):
            if op in ("change", "hello", "check", "sequence") and extra in raw:
                result[extra] = raw[extra]
        result["worker"] = worker
        return done(result)
    finally:
        shutil.rmtree(call_dir, ignore_errors=True)


def run_worker(op: str, product: str, *, roots: Sequence[str], subimage: int = 0,
               mask: str = "beside_frame", timeout: float = DEFAULT_TIMEOUT_S,
               work_dir: Optional[str] = None) -> Dict[str, Any]:
    """Run one worker request and return the validated result (module docstring).

    ``op`` is passed through unchanged: the worker owns the allowlist and refuses
    anything outside it. ``roots`` are the read-only roots the product must resolve
    inside. ``work_dir`` holds a per-call directory for the request and result
    (default: the system temp directory); it is removed afterwards. The mask, when
    the policy is ``beside_frame``, is written beside the frame and kept.

    Raises :class:`MainThreadRefused` on the main thread, :class:`ValueError`
    for a ``timeout`` that is not a positive finite number, and ``TypeError`` for
    a ``product`` or ``roots`` that is not a path / an iterable of paths.
    """
    _refuse_main_thread()
    if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout) or timeout <= 0):
        raise ValueError(f"timeout must be a positive finite number of seconds, got {timeout!r}")

    product_abs = os.path.abspath(os.fspath(product))
    fields = {
        "product": product_abs,
        "subimage": subimage,
        "roots": [os.path.abspath(os.fspath(r)) for r in roots],
        "mask": mask,
        "now": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    return _exchange(op, fields, configured_python(), timeout, work_dir)


def run_fireflies(product: str, *, roots: Sequence[str], subimage: int = 0,
                  timeout: float = DEFAULT_TIMEOUT_S,
                  work_dir: Optional[str] = None) -> Dict[str, Any]:
    """The firefly scan of one EXR part in the worker; mask written beside the frame."""
    return run_worker("fireflies", product, roots=roots, subimage=subimage,
                      mask="beside_frame", timeout=timeout, work_dir=work_dir)


#: What an artist reads when the worker gave no answer. Clauses: the receipt puts words
#: in front. The exact cause goes to the log.
_PLAIN = {
    "not_configured": "no Python with OpenCV is set up, or its python.exe is not where it was",
    "entrypoint_missing": "a SYNAPSE file is missing, so pictures cannot be looked at",
    "request_failed": "SYNAPSE could not write to its temporary folder",
    "launch_failed": "the Python with OpenCV did not start",
    "timeout": "looking at the picture took too long, so it was stopped",
    "unavailable": "OpenCV, NumPy or OpenImageIO is missing from the Python that looks at pictures",
    "not_found": "one of the pictures is no longer there",
    "unreadable": "one of the pictures could not be read",
    "too_large": "the picture is too large",
    "outside_roots": "a picture was outside the folders SYNAPSE may read",
    "unsafe_picture_path": "the comparison picture could not be saved safely",
}
_PLAIN_OTHER = "looking at the picture stopped because of a problem"


def _plain(result: Dict[str, Any]) -> str:
    logger.warning("sight worker: %s %s: %s (stderr: %s)", result.get("op"), result.get("code"),
                   result.get("reason"), result["worker"].get("stderr_tail"))
    return _PLAIN.get(str(result.get("code")), _PLAIN_OTHER)


def _checks(look: Any) -> tuple:
    """A worker's ``look`` as a tuple of ``Check``: () when it is not one this host can use."""
    from synapse.sight.contract import UNSURE, Check

    if _bad_look(look):
        logger.warning("sight worker: unusable look: %s", _bad_look(look))
        return ()
    if look["why"]:
        return (Check("picture", UNSURE, {"why": look["why"]}),)
    return tuple(Check(c["name"], c["answer"], {k: v for k, v in c.items() if k not in ("name", "answer")})
                 for c in look["checks"])


def run_change(before: Sequence[str], after: Sequence[str], *, roots: Sequence[str], mode: str,
               picture: str = "", timeout: float = CHANGE_TIMEOUT_S, look: bool = False) -> Any:
    """Compare pictures in the worker; return a ``synapse.sight.contract.Finding``.

    ``before`` and ``after`` are .png or .exr paths, oldest first, inside ``roots``.
    ``mode`` is "viewport" or "render". ``picture`` is where to save before, after and
    the marked areas side by side: a .png path inside ``roots``, or "" for none; the
    Finding's ``picture`` is "" when it was not saved.

    With ``look`` the same worker run also checks the last ``after`` picture by itself,
    and the Finding's ``checks`` holds the answers. A damaged answer to that is left out;
    the comparison still stands.

    Any problem gives an unclear Finding that says why in plain words. Raises only
    :class:`MainThreadRefused`, on the main thread."""
    _refuse_main_thread()
    from synapse.sight.contract import UNCLEAR, Finding, Region

    try:
        if not _number(timeout, 1e-3, 3600):
            raise ValueError(f"timeout {timeout!r}")
        if isinstance(before, (str, bytes)) or isinstance(after, (str, bytes)) or isinstance(roots, (str, bytes)):
            raise TypeError("before, after and roots are lists")

        def full(paths: Sequence[str]) -> List[str]:
            return [os.path.abspath(os.fspath(p)) for p in paths]

        fields = {"before": full(before), "after": full(after), "roots": full(roots), "mode": mode,
                  "picture": os.path.abspath(os.fspath(picture)) if picture else ""}
        if look:
            fields["look"] = True
        result = _exchange("change", fields, configured_python(), float(timeout))
        if result["status"] != "ok":
            return Finding(UNCLEAR, _plain(result), took_ms=result["worker"]["elapsed_s"] * 1000.0)
        got = result["finding"]
        regions = tuple(
            Region(box=tuple(r["box"]), share=float(r["share"]), kind=r["kind"], stops=r["stops"],
                   points=tuple(tuple(p) for p in r["points"])) for r in got["regions"])
        # The whole run, start-up included: that is what the artist waited for.
        return Finding(status=got["status"], why=got["why"], share=float(got["share"]), regions=regions,
                       more_regions=got["more_regions"], whole_picture=got["whole_picture"], tiny=got["tiny"],
                       picture=got.get("picture") or "", ran_on=got["ran_on"],
                       took_ms=result["worker"]["elapsed_s"] * 1000.0,
                       checks=_checks(result.get("look")) if look else ())
    except Exception:  # noqa: BLE001 - sight never raises into its caller
        logger.warning("sight could not compare the pictures", exc_info=True)
        return Finding(UNCLEAR, _PLAIN_OTHER)


def run_check(picture: str, *, roots: Sequence[str], mode: str, subject: Optional[Sequence[float]] = None,
              timeout: float = CHANGE_TIMEOUT_S) -> tuple:
    """Check one picture in the worker; return a tuple of ``synapse.sight.contract.Check``.

    ``picture`` is a .png or .exr inside ``roots``. ``subject`` is where the scene says the
    subject is (``synapse.sight.framing.subject_box``), or None. Any problem gives one
    unsure Check named "picture" with the reason in plain words. Raises only
    :class:`MainThreadRefused`, on the main thread."""
    _refuse_main_thread()
    from synapse.sight.contract import UNSURE, Check

    def unsure(why: str) -> tuple:
        return (Check("picture", UNSURE, {"why": why}),)

    try:
        if not _number(timeout, 1e-3, 3600):
            raise ValueError(f"timeout {timeout!r}")
        if isinstance(roots, (str, bytes)):
            raise TypeError("roots is a list")
        fields = {"look_at": os.path.abspath(os.fspath(picture)), "mode": mode,
                  "roots": [os.path.abspath(os.fspath(r)) for r in roots],
                  "subject": [float(v) for v in subject] if subject is not None else None}
        result = _exchange("check", fields, configured_python(), float(timeout))
        if result["status"] != "ok":
            return unsure(_plain(result))
        return _checks(result["look"])
    except Exception:  # noqa: BLE001 - sight never raises into its caller
        logger.warning("sight could not check the picture", exc_info=True)
        return unsure("the check stopped because of a problem")


def run_sequence(job: str, patterns: Sequence[str], first: int, last: int, *, roots: Sequence[str],
                 mode: str = "render", workers: int = 0, timeout: Optional[float] = None) -> Any:
    """One job over a run of frames in one worker; return a ``synapse.sight.contract.Frames``.

    ``job`` is "change", with ``patterns`` before and after, or "fireflies", with one. A
    pattern is a full path with one $F4 in the file name. Without ``timeout`` it may take
    a minute and 20 s for each frame. Any problem gives Frames with a plain ``why``.
    Raises only :class:`MainThreadRefused`, on the main thread."""
    _refuse_main_thread()
    from synapse.sight.contract import Frames

    try:
        if isinstance(patterns, (str, bytes)) or isinstance(roots, (str, bytes)):
            raise TypeError("patterns and roots are lists")
        timeout = float(timeout or 60 + 20 * (last - first + 1))
        fields = {"job": job, "patterns": [os.path.abspath(os.fspath(p)) for p in patterns], "first": first,
                  "last": last, "mode": mode, "workers": workers, "roots": [os.path.abspath(os.fspath(r)) for r in roots]}
        result = _exchange("sequence", fields, configured_python(), timeout)
        took = result["worker"]["elapsed_s"] * 1000.0
        if result["status"] != "ok":
            return Frames(job, why=_plain(result), took_ms=took)
        got = result["sequence"]
        return Frames(job, tuple(got["frames"]), "", got["ran_on"], got["why_cpu"], took)
    except Exception:  # noqa: BLE001 - sight never raises into its caller
        logger.warning("sight could not run the sequence", exc_info=True)
        return Frames(job, why="the check stopped because of a problem")


def run_hello(python: str, timeout: float = HELLO_TIMEOUT_S) -> Dict[str, Any]:
    """Start ``python`` once and ask what it has: ``{"ok", "why", "opencv", "gpu", "gpu_name"}``.

    ``why`` is set when ``ok`` is False. ``gpu`` says whether its OpenCV can use a
    graphics card. Raises only :class:`MainThreadRefused`, on the main thread."""
    _refuse_main_thread()
    answer = {"ok": False, "why": "", "opencv": "", "gpu": False, "gpu_name": ""}
    try:
        python = os.fspath(python)
        if not (os.path.isabs(python) and python.lower().endswith(".exe") and os.path.isfile(python)):
            return {**answer, "why": "it has to be the full path to a python.exe that exists"}
        if not _number(timeout, 1e-3, 3600):
            raise ValueError(f"timeout {timeout!r}")
        result = _exchange("hello", {}, python, float(timeout))
        if result["status"] != "ok":
            _plain(result)
            why = {"unavailable": "OpenCV, NumPy or OpenImageIO is missing from it",
                   "launch_failed": "it did not start",
                   "timeout": "it took too long to answer"}.get(result["code"], "it did not give a usable answer")
            return {**answer, "why": why}
        got = result["hello"]
        return {**answer, "ok": True, "opencv": got["opencv"], "gpu": got["gpu"], "gpu_name": got["gpu_name"]}
    except Exception:  # noqa: BLE001 - said to the artist, never raised
        logger.warning("sight could not check a Python", exc_info=True)
        return {**answer, "why": "the check stopped because of a problem"}


__all__ = [
    "ENV_VAR",
    "PROTOCOL",
    "WORKER_MODULE",
    "DEFAULT_TIMEOUT_S",
    "MainThreadRefused",
    "run_worker",
    "run_fireflies",
    "configured_python",
    "run_change",
    "run_check",
    "run_sequence",
    "run_hello",
]
