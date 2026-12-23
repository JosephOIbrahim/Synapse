"""A finished render gets the firefly check: on the GPU, or on the CPU without one.

Runs with no Houdini, no Qt, no cv2 and no card. The render result and the T0 receipt
are the real shapes (``compute_receipt`` against files on disk); the scan is a stand-in
except where a test says otherwise. The scan's own GPU and CPU paths are covered by
``test_retina_fireflies_cuda.py``, the worker process by ``test_retina_worker_contract.py``.
"""

from __future__ import annotations

import ast
import json
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "python"), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from retina.tests.fixtures import exr_synth  # noqa: E402
from synapse.host.retina_worker import ENV_VAR  # noqa: E402
from synapse.panel.render_check import (  # noqa: E402
    RenderChecker, check_for, describe, why_not, with_answer)
from synapse.panel.render_receipt import compute_receipt  # noqa: E402


@pytest.fixture
def worker_set(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "C:/worker/python.exe")


def _render(tmp_path, *, name="beauty.0001.exr", nonce="r1", done="r1", **extra):
    """A finished ``houdini_render`` result with its manifest, product and sentinel."""
    product = tmp_path / name
    exr_synth.write_bytes(product, exr_synth.multipart_exr_bytes(width=64, height=36, fingerprint="f"))
    if done:
        Path(f"{product}.done").write_text(json.dumps({"render_nonce": done}), encoding="utf-8")
    manifest = tmp_path / f"{name}.{nonce}.json"
    manifest.write_text(json.dumps({
        "schema": "retina_manifest/v1", "output_file": str(product), "products": [str(product)],
        "claim": "render:file_truth", "render_nonce": nonce, "done_wired": True}), encoding="utf-8")
    return {"output_file": str(product), "image_path": str(product),
            "retina": {"manifest_path": str(manifest), "render_nonce": nonce}, **extra}


def _due(result, tool="houdini_render"):
    return check_for(result, compute_receipt(tool, result))


# ------------------------------------------------------------- which renders


def test_a_finished_render_is_due_a_check(worker_set, tmp_path):
    result = _render(tmp_path)
    assert _due(result) == {"product": result["output_file"], "render": "r1"}


def test_the_mcp_shape_is_due_too(worker_set, tmp_path):
    result = _render(tmp_path)
    wrapped = {"content": [{"type": "text", "text": "not json"},
                           {"type": "text", "text": json.dumps(result)}]}
    assert _due(wrapped) == {"product": result["output_file"], "render": "r1"}


def test_nothing_happens_without_a_worker(monkeypatch, tmp_path):
    monkeypatch.delenv(ENV_VAR, raising=False)
    assert _due(_render(tmp_path)) is None


@pytest.mark.parametrize("case", ["earlier frame", "flipbook", "not an exr", "no retina block", "not a render"])
def test_renders_with_nothing_to_scan(worker_set, tmp_path, case):
    tool = "houdini_render"
    if case == "earlier frame":
        result = _render(tmp_path, done="r0")  # the sentinel is a previous render's
    elif case == "flipbook":
        result = _render(tmp_path, flipbook_fallback=True)
    elif case == "not an exr":
        result = _render(tmp_path, name="beauty.0001.png")
    elif case == "no retina block":
        result = _render(tmp_path)
        del result["retina"]
    else:
        result, tool = _render(tmp_path), "houdini_create_node"
    assert _due(result, tool) is None


@pytest.mark.parametrize("case, reason", [
    ("earlier frame", "the render did not pass its file check"),
    ("flipbook", "this is a viewport picture, not a render"),
    ("not an exr", "it reads EXR files only"),
])
def test_a_render_it_cannot_read_says_why(worker_set, tmp_path, case, reason):
    result = _render(tmp_path, **{"earlier frame": {"done": "r0"},
                                  "flipbook": {"flipbook_fallback": True},
                                  "not an exr": {"name": "beauty.0001.png"}}[case])
    line = why_not(result, compute_receipt("houdini_render", result))
    assert line.startswith("Firefly check did not run: " + reason)


def test_no_line_without_a_worker_or_when_the_check_runs(worker_set, monkeypatch, tmp_path):
    result = _render(tmp_path)
    receipt = compute_receipt("houdini_render", result)
    assert why_not(result, receipt) is None and why_not(result, None) is None
    monkeypatch.delenv(ENV_VAR)
    late = _render(tmp_path, done="r0")
    assert why_not(late, compute_receipt("houdini_render", late)) is None


def test_a_render_with_no_worker_says_once_that_the_check_is_off(monkeypatch, tmp_path):
    from synapse.panel import render_check
    monkeypatch.delenv(ENV_VAR, raising=False)
    monkeypatch.setenv("SYNAPSE_SIGHT_SETTINGS", str(tmp_path / "none.json"))
    monkeypatch.setattr(render_check, "_said_off", False)
    result = _render(tmp_path)
    receipt = compute_receipt("houdini_render", result)
    assert "firefly check is off" in why_not(result, receipt)
    assert why_not(result, receipt) is None


# ------------------------------------------------------------- running it


def _ok(count=0, noise="cuda", reason=None, **extra):
    return {"check": {"pass": True, "count": count, "detail": "",
                      "backend": {"noise": noise, "reason": reason}, **extra}}


def test_the_scan_runs_off_the_calling_thread_and_publishes():
    seen, done = {}, threading.Event()

    def scan(product):
        seen["thread"] = threading.current_thread()
        return _ok()

    def publish(record):
        seen["record"] = record
        done.set()

    RenderChecker(publish, scan).submit({"product": "a.exr", "render": "r1"})
    assert done.wait(10)
    assert seen["thread"] is not threading.current_thread() and seen["thread"].daemon
    assert seen["record"] == {"product": "a.exr", "render": "r1", "passed": True,
                              "text": "Fireflies: none found (on the GPU)"}


def test_one_scan_at_a_time_and_only_the_newest_waits():
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    scanned, published = [], []

    def scan(product):
        scanned.append(product)
        started.set()
        assert release.wait(10)
        return _ok()

    def publish(record):
        published.append(record["product"])
        if record["product"] == "d":
            finished.set()

    checker = RenderChecker(publish, scan)
    checker.submit({"product": "a"})
    assert started.wait(10)
    for product in "bcd":
        checker.submit({"product": product})
    release.set()
    assert finished.wait(10)
    assert scanned == published == ["a", "d"]


def test_a_crash_is_a_row_and_the_next_render_is_still_checked():
    rows, got = [], threading.Semaphore(0)

    def scan(product):
        if product == "bad":
            raise OSError("disk gone")
        return _ok()

    checker = RenderChecker(lambda record: (rows.append(record), got.release()), scan)
    for product in ("bad", "good"):
        checker.submit({"product": product})
        assert got.acquire(timeout=10)
    assert (rows[0]["passed"], rows[0]["text"]) == (None, "Fireflies: no answer (OSError: disk gone)")
    assert rows[1]["passed"] is True


def test_a_closed_panel_does_not_raise():
    called = threading.Event()

    def publish(_record):
        called.set()
        raise RuntimeError("Internal C++ object already deleted")

    checker = RenderChecker(publish, lambda _product: _ok())
    checker._work({"product": "a"})  # on this thread, so a raise would fail the test
    assert called.is_set() and checker._running is False


def test_a_worker_that_cannot_start_says_so(monkeypatch, tmp_path):
    # The real adapter, off the main thread, with a worker path that does not exist.
    monkeypatch.setenv(ENV_VAR, str(tmp_path / "missing.exe"))
    check, box, done = _due(_render(tmp_path)), {}, threading.Event()
    RenderChecker(lambda record: (box.update(record), done.set())).submit(check)
    assert done.wait(30)
    assert box["passed"] is None and "worker not configured" in box["text"]


# ------------------------------------------------------------- what it says


@pytest.mark.parametrize("result, expected", [
    (_ok(), (True, "Fireflies: none found (on the GPU)")),
    ({**_ok(5076), "mask_path": "x/beauty.0001.fireflies.png"},
     (True, "Fireflies: 5,076 possible, marked in beauty.0001.fireflies.png (on the GPU)")),
    (_ok(3, noise="cpu", reason="no CUDA device"), (True, "Fireflies: 3 possible (on the CPU)")),
    (_ok(nonfinite_pixels=1), (True, "Fireflies: none found; 1 broken pixel (NaN or Inf) (on the GPU)")),
    ({"check": {"pass": None, "count": None, "detail": "inconclusive: too dark"}, "reason": None},
     (None, "Fireflies: no answer (too dark)")),
    ({}, (None, "Fireflies: no answer (no reason given)")),
])
def test_the_line(result, expected):
    assert describe(result) == expected


def test_a_long_reason_is_cut():
    passed, text = describe({"reason": "x" * 1000})
    assert passed is None and len(text) < 200


def test_the_answer_is_one_more_row_and_leaves_the_receipt_alone():
    receipt = {"verdict": "pass", "checks": [{"name": "products_exist", "pass": True}]}
    shown = with_answer(receipt, {"passed": None, "text": "a<b & c"})
    assert shown["checks"] == [*receipt["checks"], {"name": "a&lt;b &amp; c", "pass": None}]
    assert shown["verdict"] == "pass" and len(receipt["checks"]) == 1


# ------------------------------------------------------------- the CPU fallback


def test_without_a_card_the_scan_runs_on_the_cpu_and_the_row_says_so():
    np = pytest.importorskip("numpy")
    from test_retina_fireflies_cuda import _median5, _noisy_object, fake_cv2
    from retina import firefly_scan

    cv2 = fake_cv2()
    lum = _noisy_object()
    local = _median5(lum)
    step, ran = firefly_scan._noise_step(np, cv2, lum, local, lum - local, 6.0, "auto")
    assert ran["noise"] == "cpu" and ran["reason"]
    assert step["candidates"][30, 40]  # the planted firefly
    check = firefly_scan.firefly_check({"count": 1, "width": 96, "height": 72, "backend": ran})
    assert describe({"check": check}) == (True, "Fireflies: 1 possible (on the CPU)")


# ------------------------------------------------------------- the panel wiring


def _function(path, name):
    source = (ROOT / path).read_text(encoding="utf-8")
    node = next(n for n in ast.walk(ast.parse(source))
                if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.unparse(node)


def test_the_worker_thread_only_announces_the_check():
    # Qt is absent in stock CI, so the wiring is read, not run.
    body = _function("python/synapse/panel/claude_worker.py", "_emit_render_receipt")
    assert body.index("self.render_receipt.emit(event)") < body.index("self.render_check_due.emit(check)")
    assert "RenderChecker" not in body and "run_fireflies" not in body


def test_the_panel_runs_it_and_shows_the_answer():
    panel = "python/synapse/panel/synapse_panel.py"
    assert "render_check_due.connect(self._on_render_check_due)" in _function(panel, "_start_worker")
    assert "_render_check_done.connect(self._on_render_check_done)" in _function(panel, "_on_render_check_due")
    assert "self._render_check_latest, self._render_receipt_event = (None, event)" in \
        _function(panel, "_on_render_receipt")
    assert "rf.set_receipt(with_answer(" in _function(panel, "_on_render_check_done")


def _panel_method(name):
    """The panel's own method, run without Qt."""
    import textwrap
    space = {}
    exec(textwrap.dedent(_function("python/synapse/panel/synapse_panel.py", name)), space)  # noqa: S102
    return space[name]


def test_the_answer_is_said_in_the_chat():
    from types import SimpleNamespace
    said = []
    chat = SimpleNamespace(append_system_message=said.append)
    latest = {"product": "a.exr", "render": "r2"}
    panel = SimpleNamespace(_chat=chat, _review_face=None, _render_check_latest=latest,
                            _render_receipt_event={})
    done = _panel_method("_on_render_check_done")
    text = "Fireflies: 181 possible, marked in a.fireflies.png (on the GPU)"
    done(panel, {**latest, "passed": True, "text": text})
    assert said == [text + "."]
    done(panel, {**latest, "passed": True, "text": text, "sight": ("In the render: brighter.",)})
    assert said[1:] == [text + ".", "In the render: brighter."]
    del said[1:]
    done(panel, {**latest, "render": "r1", "passed": True, "text": text})     # an older render's
    assert len(said) == 1
    line = "Firefly check did not run: it reads EXR files only."
    _panel_method("_on_render_check_due")(panel, {"line": line})
    assert said[1:] == [line]
