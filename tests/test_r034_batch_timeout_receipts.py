"""R-034 (CONDUCTOR-7) — a timed-out batch stops, reports, and resumes without replay.

The audit's failure mode: ``batch_commands`` marshalled with a 30 s budget while
every client waited 60 s, so a caller told "timed out" left a payload that kept
issuing steps -- and a retry re-sent the same command list and applied every
step that had already run a second time.

These tests drive the shipped handler against:

* a registry double that counts executions per step and can block inside a
  step (a slow mutation);
* a marshal double that implements ``run_on_main``'s DOCUMENTED contract: the
  payload runs on its own thread and may outlive the caller's wait.

What is asserted: no step starts after the caller stopped waiting, a step that
was in flight is reported ``unknown`` (never ``failed``), a retry with the same
``batch_id`` never executes a completed step twice, an in-flight step left with
no outcome is never re-executed, and the marshal budget is the client budget.

No Houdini, no hython, no network.
"""
from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

from synapse.core.errors import SynapseUserError
from synapse.core.protocol import SynapseCommand

_FOUND = object()


def _live_main_thread():
    """The LIVE main_thread module, resolved at call time.

    ``tests/test_main_thread.py`` replaces ``sys.modules['synapse.server.main_thread']``
    with a freshly loaded module object at import, so a ``MainThreadTimeout``
    imported at collection time can split identity from the class the handler
    and ``run_on_main`` resolve at call time. Production resolves it live, and
    so must a test that asserts on it.
    """
    from synapse.server import main_thread
    return main_thread


# ---------------------------------------------------------------------------
# Doubles
# ---------------------------------------------------------------------------

class _Registry:
    """Registry double: one behaviour per command type, executions recorded."""

    def __init__(self, behaviours):
        self._behaviours = behaviours
        self.executions = []
        self._lock = threading.Lock()
        self._floor_gate = SimpleNamespace(current_op_id=lambda: None)

    def get(self, command_type):
        return _FOUND if command_type in self._behaviours else None

    def invoke(self, command_type, payload, ctx=None):
        with self._lock:
            # Every step in these tests carries its index; the batch envelope
            # itself (a wire-level test) carries none and is not a step.
            if isinstance(payload, dict) and "index" in payload:
                self.executions.append(payload["index"])
        return self._behaviours[command_type](payload)


class _Marshal:
    """run_on_main's contract: the payload may still be running when the wait ends."""

    def __init__(self, wait):
        self.wait = wait
        self.timeouts = []
        self.threads = []

    def __call__(self, fn, timeout=None, label=None):
        self.timeouts.append((timeout, label))
        box = {}

        def run():
            try:
                box["value"] = fn()
            except BaseException as error:  # the payload's own death reaches the caller
                box["error"] = error

        thread = threading.Thread(target=run, daemon=True)
        self.threads.append(thread)
        thread.start()
        thread.join(self.wait)
        if thread.is_alive():
            exc = _live_main_thread().MainThreadTimeout(
                "Houdini's main thread didn't respond in time -- it may be "
                "busy cooking or rendering. The call may still be running; "
                "check the scene before trying again.")
            exc.started = True  # the payload had begun
            raise exc
        if "error" in box:
            raise box["error"]
        return box["value"]

    def join(self):
        for thread in self.threads:
            thread.join(10)


def _never_starts(fn, timeout=None, label=None):
    exc = _live_main_thread().MainThreadTimeout(
        "Houdini's main thread didn't respond in time")
    exc.started = False  # C4 abandoned before fn() ran
    raise exc


def _make(monkeypatch, behaviours):
    from synapse.server import handlers as handlers_module

    handler = handlers_module.SynapseHandler()
    registry = _Registry(behaviours)
    handler._registry = registry
    monkeypatch.setenv("SYNAPSE_LIVE_ENVELOPE", "0")
    monkeypatch.setattr(handler, "_submit_logs", lambda *a, **k: None)
    return handlers_module, handler, registry


def _set_batch_budget(monkeypatch, seconds):
    """Patch the ONE canonical table entry the handler, marshal and client read."""
    from synapse.core import timeouts

    monkeypatch.setitem(timeouts.SLOW_COMMANDS, "batch_commands", seconds)


def _indices(registry):
    return [index for index in registry.executions]


# ---------------------------------------------------------------------------
# A timed-out batch stops issuing steps and reports which ones ran
# ---------------------------------------------------------------------------

def test_a_slow_step_stops_the_batch_and_reports_states(monkeypatch):
    gate = threading.Event()

    def slow(payload):
        gate.wait(5.0)
        return {"index": payload["index"]}

    handlers_module, handler, registry = _make(monkeypatch, {
        "fast": lambda p: {"index": p["index"]},
        "slow": slow,
        "never": lambda p: {"index": p["index"]},
    })
    monkeypatch.setattr(handlers_module, "_would_run_inline_on_main", lambda: False)
    _set_batch_budget(monkeypatch, 1.5)
    marshal = _Marshal(wait=1.7)
    monkeypatch.setattr(handlers_module, "run_on_main_observed", marshal)

    commands = [
        {"type": "fast", "payload": {"index": 0}},
        {"type": "slow", "payload": {"index": 1}},
        {"type": "never", "payload": {"index": 2}},
    ]
    with pytest.raises(_live_main_thread().MainThreadTimeout) as caught:
        handler._handle_batch_commands({"commands": commands, "batch_id": "b-slow"})

    receipt = caught.value.receipt
    assert receipt["batch_id"] == "b-slow"
    assert [step["status"] for step in receipt["steps"]] == [
        "ok", "unknown", "not_run"]
    assert receipt["unknown_steps"] == [1]
    assert receipt["status"] == "in_progress"
    assert caught.value.started is True
    assert caught.value.batch_id == "b-slow"

    message = str(caught.value)
    assert "b-slow" in message
    assert "1=unknown" in message
    assert "batch_id=b-slow" in message
    assert "unknown" in message and "check" in message.lower()

    gate.set()
    marshal.join()

    assert _indices(registry) == [0, 1], (
        "no step may start after the caller stopped waiting")


def test_a_timeout_before_dispatch_reports_nothing_applied(monkeypatch):
    handlers_module, handler, registry = _make(monkeypatch, {
        "fast": lambda p: {"index": p["index"]},
    })
    monkeypatch.setattr(handlers_module, "_would_run_inline_on_main", lambda: False)
    monkeypatch.setattr(handlers_module, "run_on_main_observed", _never_starts)

    with pytest.raises(_live_main_thread().MainThreadTimeout) as caught:
        handler._handle_batch_commands({
            "commands": [{"type": "fast", "payload": {"index": 0}}],
            "batch_id": "b-never",
        })

    receipt = caught.value.receipt
    assert receipt["status"] == "not_started"
    assert receipt["not_run_steps"] == [0]
    assert "never began" in str(caught.value)
    assert "nothing was applied" in str(caught.value)
    assert _indices(registry) == []


# ---------------------------------------------------------------------------
# The applied-step guard: a retry never replays a completed step
# ---------------------------------------------------------------------------

def test_a_retry_with_the_same_batch_id_skips_completed_steps(monkeypatch):
    gate = threading.Event()

    def slow(payload):
        gate.wait(5.0)
        return {"index": payload["index"]}

    handlers_module, handler, registry = _make(monkeypatch, {
        "fast": lambda p: {"index": p["index"]},
        "slow": slow,
    })
    monkeypatch.setattr(handlers_module, "_would_run_inline_on_main", lambda: False)
    _set_batch_budget(monkeypatch, 1.5)
    marshal = _Marshal(wait=1.7)
    monkeypatch.setattr(handlers_module, "run_on_main_observed", marshal)

    commands = [
        {"type": "fast", "payload": {"index": 0}},
        {"type": "slow", "payload": {"index": 1}},
        {"type": "fast", "payload": {"index": 2}},
        {"type": "fast", "payload": {"index": 3}},
    ]
    with pytest.raises(_live_main_thread().MainThreadTimeout):
        handler._handle_batch_commands({"commands": commands, "batch_id": "b-retry"})

    gate.set()
    marshal.join()
    # Step 1 finished; step 2 never started (the deadline stopped the loop).
    assert _indices(registry) == [0, 1]

    # A retry: normal budget, same id. Completed steps must not run again.
    _set_batch_budget(monkeypatch, 30.0)
    marshal.wait = 10.0
    result = handler._handle_batch_commands(
        {"commands": commands, "batch_id": "b-retry"})

    assert _indices(registry) == [0, 1, 2, 3], "no step executes twice"
    assert result["resumed"] == [0, 1]
    assert result["statuses"] == ["ok", "ok", "ok", "ok"]
    assert result["batch_status"] == "complete"
    assert result["results"] == [
        {"index": 0}, {"index": 1}, {"index": 2}, {"index": 3}]


def test_a_fresh_batch_id_starts_a_fresh_batch(monkeypatch):
    """The guard is id-scoped: a new id is the explicit way to run everything again."""
    handlers_module, handler, registry = _make(monkeypatch, {
        "fast": lambda p: {"index": p["index"]},
    })

    commands = [{"type": "fast", "payload": {"index": 0}},
                {"type": "fast", "payload": {"index": 1}}]
    handler._handle_batch_commands({"commands": commands, "batch_id": "b-one"})
    result = handler._handle_batch_commands({"commands": commands, "batch_id": "b-two"})

    assert _indices(registry) == [0, 1, 0, 1]
    assert result["resumed"] == []


def test_a_step_left_in_flight_is_reported_unknown_and_never_replayed(monkeypatch):
    class _PayloadDied(BaseException):
        """The payload died inside a step, so its receipt stayed in flight."""

    def dies(payload):
        raise _PayloadDied("payload died mid-step")

    handlers_module, handler, registry = _make(monkeypatch, {
        "dies": dies,
        "never": lambda p: {"index": p["index"]},
    })

    commands = [{"type": "dies", "payload": {"index": 0}},
                {"type": "never", "payload": {"index": 1}}]
    with pytest.raises(_PayloadDied):
        handler._handle_batch_commands({"commands": commands, "batch_id": "b-died"})

    result = handler._handle_batch_commands(
        {"commands": commands, "batch_id": "b-died"})

    assert _indices(registry) == [0], "an unknown step is never re-executed"
    assert result["statuses"] == ["unknown", "not_run"]
    assert result["batch_status"] == "in_progress"
    assert "not re-run" in result["errors"][0].lower()


def test_reusing_a_batch_id_for_a_different_command_list_is_refused(monkeypatch):
    handlers_module, handler, registry = _make(monkeypatch, {
        "fast": lambda p: {"index": p["index"]},
    })

    handler._handle_batch_commands({
        "commands": [{"type": "fast", "payload": {"index": 0}}],
        "batch_id": "b-conflict",
    })
    with pytest.raises(SynapseUserError, match="batch_id"):
        handler._handle_batch_commands({
            "commands": [{"type": "fast", "payload": {"index": 1}}],
            "batch_id": "b-conflict",
        })
    assert _indices(registry) == [0]


# ---------------------------------------------------------------------------
# Budgets: the marshal is the client's budget (C7's one canonical table)
# ---------------------------------------------------------------------------

def test_the_marshal_budget_is_the_client_budget(monkeypatch):
    from synapse.core import timeouts

    handlers_module, handler, registry = _make(monkeypatch, {
        "fast": lambda p: {"index": p["index"]},
    })
    captured = {}

    def marshal(fn, timeout=None, label=None):
        captured["timeout"] = timeout
        captured["label"] = label
        return fn()

    monkeypatch.setattr(handlers_module, "run_on_main_observed", marshal)
    handler._handle_batch_commands(
        {"commands": [{"type": "fast", "payload": {"index": 0}}]})

    assert captured["label"] == "batch_commands"
    assert captured["timeout"] == timeouts.SLOW_COMMANDS["batch_commands"]
    assert captured["timeout"] == timeouts.timeout_for("batch_commands")
    # The MCP tool name the stdio client budgets on resolves to the same value.
    assert captured["timeout"] == timeouts.timeout_for("synapse_batch")


# ---------------------------------------------------------------------------
# The wire: a timed-out batch is an unknown outcome AND it carries its receipt
# ---------------------------------------------------------------------------

def test_the_wire_reports_unknown_outcome_with_the_batch_receipt(monkeypatch):
    gate = threading.Event()

    def slow(payload):
        gate.wait(5.0)
        return {"index": payload["index"]}

    handlers_module, handler, registry = _make(monkeypatch, {
        "fast": lambda p: {"index": p["index"]},
        "slow": slow,
    })
    # The wire path resolves via handle(), so the envelope command itself must
    # dispatch to the shipped batch handler.
    registry._behaviours["batch_commands"] = handler._handle_batch_commands
    monkeypatch.setattr(handlers_module, "_would_run_inline_on_main", lambda: False)
    _set_batch_budget(monkeypatch, 1.5)
    marshal = _Marshal(wait=1.7)
    monkeypatch.setattr(handlers_module, "run_on_main_observed", marshal)

    response = handler.handle(SynapseCommand(
        id="r034-1",
        type="batch_commands",
        payload={
            "commands": [
                {"type": "fast", "payload": {"index": 0}},
                {"type": "slow", "payload": {"index": 1}},
                {"type": "fast", "payload": {"index": 2}},
            ],
            "batch_id": "b-wire",
        },
        sequence=1,
    ))

    wire = json.loads(response.to_json())
    assert wire["success"] is False
    outcome = wire["data"]["outcome"]
    assert (outcome["code"], outcome["outcome"], outcome["dispatched"]) == (
        "transport.timeout", "unknown_outcome", "maybe")
    receipt = wire["data"]["receipt"]
    assert receipt["batch_id"] == "b-wire"
    assert [step["status"] for step in receipt["steps"]] == [
        "ok", "unknown", "not_run"]

    gate.set()
    marshal.join()
    assert _indices(registry) == [0, 1], "the wire reply did not let step 2 start"


# ---------------------------------------------------------------------------
# The receipt store's own contract (bounded, snapshot is non-destructive)
# ---------------------------------------------------------------------------

def test_snapshot_renders_in_flight_as_unknown_without_mutating_it():
    from synapse.server.batch_receipts import BatchReceipts

    receipts = BatchReceipts("b-unit", 2, "fp")
    receipts.begin(0)
    snapshot = receipts.snapshot()

    assert snapshot["steps"] == [
        {"index": 0, "status": "unknown"},
        {"index": 1, "status": "not_run"},
    ]
    assert snapshot["status"] == "in_progress"
    # The live receipt is untouched: the payload may still complete step 0.
    assert receipts.status(0) == "in_progress"
    receipts.finish_ok(0, {"done": True})
    assert receipts.status(0) == "ok"


def test_the_store_is_bounded_and_evicts_settled_batches_first():
    from synapse.server.batch_receipts import BatchReceiptStore

    store = BatchReceiptStore(capacity=2)
    settled = store.get_or_create("settled", [{"type": "a"}])
    settled.begin(0)
    settled.finish_ok(0, {})
    running = store.get_or_create("running", [{"type": "b"}])
    running.begin(0)

    store.get_or_create("newest", [{"type": "c"}])

    assert len(store) == 2
    assert store.get("settled") is None, "a settled batch is evicted first"
    assert store.get("running") is running, "an in-flight batch is kept"
    assert store.get("newest") is not None


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("stop", [False, True])
def test_partial_change_stops_even_a_nested_batch_and_cannot_be_replayed(monkeypatch, nested, stop):
    from synapse.core.created_nodes import warn_partial
    from synapse.server.handlers import _batch_store

    def partial(_payload):
        exc = RuntimeError("packaging failed")
        warn_partial(exc, "Check the file and installed definition.")
        raise exc

    def sub(payload):
        return handler._handle_batch_commands(payload)

    _, handler, registry = _make(monkeypatch, {
        "batch_commands": sub, "package": partial, "after": lambda p: {"done": True},
    })
    step = {"type": "package", "payload": {"index": 0}}
    later = {"type": "after", "payload": {"index": 1}}
    if nested:
        step = {"type": "batch_commands", "payload": {
            "batch_id": "child-partial", "commands": [step, later]}}
    batch = {"commands": [step, later], "batch_id": "outer-partial", "stop_on_error": stop}
    first = handler._handle_batch_commands(batch)
    again = handler._handle_batch_commands(batch)
    assert _indices(registry) == [0]
    for receipt in (first, again):
        assert receipt["statuses"] == ["unknown", "not_run"]
        assert receipt["results"] == [None, None] and receipt["resumed"] == []
        assert receipt["batch_status"] != "complete"
        message = receipt["errors"][0]
        assert "packaging failed" in message and "installed definition" in message
        assert "Changes may remain" in message and "not re-run" in message.lower()
    record = _batch_store(handler).get_or_create(batch["batch_id"], batch["commands"])
    assert record.error(0) == first["errors"][0] == again["errors"][0]
    assert record.snapshot()["unknown_steps"] == [0]


def test_prewrite_validation_can_retry_and_a_completed_sibling_is_not_repeated(monkeypatch):
    def first_invalid(_payload):
        if _indices(registry).count(0) == 1:
            raise ValueError("missing name")
        return {"valid": True}

    _, handler, registry = _make(monkeypatch, {
        "validate": first_invalid, "after": lambda p: {"done": True},
    })
    batch = {"commands": [{"type": "validate", "payload": {"index": 0}},
                          {"type": "after", "payload": {"index": 1}}],
             "batch_id": "validation"}
    first = handler._handle_batch_commands(batch)
    assert first["statuses"] == ["error", "ok"] and "missing name" in first["errors"][0]
    again = handler._handle_batch_commands(batch)
    assert again["statuses"] == ["ok", "ok"] and again["resumed"] == [1]
    assert _indices(registry) == [0, 1, 0]


@pytest.mark.parametrize("partial", [True, False])
def test_nested_group_close_failure_keeps_uncertain_step_stopped(monkeypatch, partial):
    import contextlib
    from synapse.core.created_nodes import warn_partial

    depth = 0

    @contextlib.contextmanager
    def group(_name):
        nonlocal depth
        depth += 1
        try:
            yield
            if depth == 2:
                raise RuntimeError("child close failed")
        finally:
            depth -= 1

    def change(_payload):
        if partial:
            exc = RuntimeError("asset save failed")
            warn_partial(exc, "Inspect installed definitions.")
            raise exc
        return {"applied": True}

    mod, handler, registry = _make(monkeypatch, {"change": change, "later": lambda p: {}})
    registry._behaviours["batch_commands"] = handler._handle_batch_commands
    monkeypatch.setattr(mod, "HOU_AVAILABLE", True)
    monkeypatch.setattr(mod, "hou", SimpleNamespace(undos=SimpleNamespace(group=group)), raising=False)
    batch = {"batch_id": "group-close", "commands": [
        {"type": "batch_commands", "payload": {
            "commands": [{"type": "change", "payload": {"index": 0}}]}},
        {"type": "later", "payload": {"index": 1}}]}
    failed = handler._handle_batch_commands(batch)
    again = handler._handle_batch_commands(batch)
    assert _indices(registry) == [0] and failed["statuses"] == ["unknown", "not_run"]
    assert "child close failed" in failed["errors"][0] and failed["errors"] == again["errors"]
    if partial:
        assert "asset save failed" in failed["errors"][0] and "installed definitions" in failed["errors"][0]


def test_nested_read_followed_by_prewrite_validation_remains_retryable(monkeypatch):
    def validate(_payload):
        if _indices(registry).count(1) == 1:
            raise ValueError("missing field")
        return {"valid": True}

    _, handler, registry = _make(monkeypatch, {"get_parm": lambda p: {"value": 1}, "validate": validate})
    registry._behaviours["batch_commands"] = handler._handle_batch_commands
    batch = {"batch_id": "read-before-val", "commands": [
        {"type": "batch_commands", "payload": {"batch_id": "child-val", "commands": [
            {"type": "get_parm", "payload": {"index": 0}},
            {"type": "validate", "payload": {"index": 1}}]}}]}
    first = handler._handle_batch_commands(batch)
    again = handler._handle_batch_commands(batch)
    assert first["statuses"] == ["error"] and "missing field" in first["errors"][0]
    assert again["statuses"] == ["ok"] and _indices(registry) == [0, 1, 1]


@pytest.mark.parametrize("case", [
    "unknown", "partial", "applied", "python_deadline", "vex_deadline",
    "interrupted", "timed_out", "reply_lost",
])
def test_batch_recognizes_existing_uncertain_write_receipts_and_codes(monkeypatch, case):
    from synapse.core.errors import ExecutionAborted, ExecutionDeadlineExceeded
    from synapse.server.parm_authored import PARM_WRITE_RECEIPT_SCHEMA

    def stop(_payload):
        if case.endswith("deadline"):
            raise ExecutionDeadlineExceeded("budget expired")
        if case == "interrupted":
            raise ExecutionAborted("interrupted")
        if case == "timed_out":
            exc = _live_main_thread().MainThreadTimeout("lost response")
            exc.started = True
        elif case == "reply_lost":
            exc = RuntimeError("lost response")
            exc.outcome = {"outcome": "unknown_outcome", "dispatched": "maybe"}
        else:
            exc = RuntimeError("unverified setter")
            exc.receipt = {"schema": PARM_WRITE_RECEIPT_SCHEMA, "write": case,
                           "readback": {"state": "unknown"}}
        raise exc

    name = {"python_deadline": "execute_python", "vex_deadline": "execute_vex"}.get(case, "set_parm")
    _, handler, registry = _make(monkeypatch, {name: stop, "later": lambda p: {}})
    batch = {"batch_id": "typed", "commands": [
        {"type": name, "payload": {"index": 0}}, {"type": "later", "payload": {"index": 1}}]}
    first = handler._handle_batch_commands(batch)
    again = handler._handle_batch_commands(batch)
    assert first["statuses"] == again["statuses"] == ["unknown", "not_run"]
    assert first["errors"] == again["errors"] and "Changes may remain" in first["errors"][0]
    if case in ("partial", "unknown", "applied"):
        assert first["results"] == again["results"]
        assert first["results"][0]["receipt"]["write"] == case
    assert _indices(registry) == [0]


@pytest.mark.parametrize("case", ["not_attempted", "never_started"])
def test_proven_prewrite_exceptions_still_allow_retry(monkeypatch, case):
    from synapse.server.parm_authored import PARM_WRITE_RECEIPT_SCHEMA

    def validate(_payload):
        if len(_indices(registry)) == 1:
            if case == "not_attempted":
                exc = ValueError("invalid value")
                exc.receipt = {"schema": PARM_WRITE_RECEIPT_SCHEMA, "write": "not_attempted"}
            else:
                exc = _live_main_thread().MainThreadTimeout("not begun")
                exc.started = False
            raise exc
        return {"done": True}

    _, handler, registry = _make(monkeypatch, {"set_parm": validate})
    batch = {"batch_id": "prewrite", "commands": [{"type": "set_parm", "payload": {"index": 0}}]}
    assert handler._handle_batch_commands(batch)["statuses"] == ["error"]
    assert handler._handle_batch_commands(batch)["statuses"] == ["ok"]
    assert _indices(registry) == [0, 0]


def test_unknown_receipt_prevents_resuming_an_earlier_failed_step(monkeypatch):
    from synapse.core.created_nodes import warn_partial

    def change(payload):
        if payload["index"] == 0:
            raise ValueError("prewrite error")
        exc = RuntimeError("failed after apply")
        warn_partial(exc)
        raise exc

    _, handler, registry = _make(monkeypatch, {"change": change})
    batch = {"batch_id": "hold-all", "commands": [
        {"type": "change", "payload": {"index": i}} for i in range(3)]}
    first = handler._handle_batch_commands(batch)
    again = handler._handle_batch_commands(batch)
    assert first["statuses"] == again["statuses"] == ["error", "unknown", "not_run"]
    assert first["errors"] == again["errors"] and _indices(registry) == [0, 1]


def test_top_group_close_failure_cannot_be_retried_as_a_success(monkeypatch):
    import contextlib

    groups = []

    @contextlib.contextmanager
    def group(_name):
        groups.append(_name)
        yield
        if len(groups) == 1:
            raise RuntimeError("top group close failed")

    mod, handler, registry = _make(monkeypatch, {"change": lambda p: {"applied": True}})
    monkeypatch.setattr(mod, "HOU_AVAILABLE", True)
    monkeypatch.setattr(mod, "hou", SimpleNamespace(undos=SimpleNamespace(group=group)), raising=False)
    batch = {"batch_id": "direct-close", "commands": [{"type": "change", "payload": {"index": 0}}]}
    with pytest.raises(RuntimeError, match="top group close failed") as problem:
        handler._handle_batch_commands(batch)
    assert "Changes may remain" in problem.value.synapse_partial
    again = handler._handle_batch_commands(batch)
    assert again["statuses"] == ["unknown"] and "top group close failed" in again["errors"][0]
    assert again["batch_status"] != "complete" and _indices(registry) == [0]
    assert groups == ["synapse_batch"]


@pytest.mark.parametrize("observed", ["unknown", "mismatch", "match"])
def test_returned_parameter_readback_keeps_its_evidence(monkeypatch, observed):
    from synapse.server.parm_authored import PARM_WRITE_RECEIPT_SCHEMA
    record = {"receipt": {"schema": PARM_WRITE_RECEIPT_SCHEMA, "write": "applied",
                          "readback": {"state": observed}}}
    _, handler, registry = _make(monkeypatch, {"set_parm": lambda p: record, "after": lambda p: {}})
    batch = {"batch_id": "readback", "commands": [
        {"type": "set_parm", "payload": {"index": 0}}, {"type": "after", "payload": {"index": 1}}]}
    first = handler._handle_batch_commands(batch)
    again = handler._handle_batch_commands(batch)
    assert first["results"][0] == again["results"][0] == record
    if observed == "unknown":
        assert _indices(registry) == [0]
        assert first["statuses"] == again["statuses"] == ["unknown", "not_run"]
        assert "readback" in first["errors"][0] and first["errors"] == again["errors"]
    else:
        assert _indices(registry) == [0, 1] and again["statuses"] == ["ok", "ok"]
