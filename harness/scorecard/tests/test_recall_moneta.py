"""The recall questions with a scratch Moneta store behind them (decision of
2026-12-07 16:37): probe_recall --backend moneta counts calls into the moneta
package, refuses a jsonl fallback, and the card reports the _moneta headlines.
Pure python: no Ollama, no Houdini, no synapse or moneta import.

    python -m pytest harness/scorecard/tests -q
"""
import importlib
import os
import sys
import threading
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
os.environ["SCORECARD_FIXTURES"] = "public"

import probe_recall as pr  # noqa: E402
import run  # noqa: E402


@pytest.fixture
def fakepkg(tmp_path, monkeypatch):
    """A package outside this test file, so its calls are the only ones that count."""
    pkg = tmp_path / "fakemon"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("def recall():\n    return _inner()\n\n\ndef _inner():\n    return 1\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    sys.modules.pop("fakemon", None)
    mod = importlib.import_module("fakemon")
    yield pkg, mod
    sys.modules.pop("fakemon", None)


def test_the_counter_counts_calls_into_the_package_only(fakepkg):
    pkg, mod = fakepkg
    c = pr.CallCounter(pkg)
    c.start()
    try:
        c.phase = "store"
        mod.recall()
        c.phase = "recall"
        mod.recall()
        len("outside the package")
    finally:
        c.stop()
    rec = c.record(str(pkg / "__init__.py"))
    assert rec["calls"] == 4 and rec["calls_by_phase"] == {"store": 2, "recall": 2}
    assert rec["distinct_functions"] == 2 and rec["module"] == "moneta"


def test_the_counter_sees_a_thread_started_after_it(fakepkg):
    pkg, mod = fakepkg
    c = pr.CallCounter(pkg)
    c.start()
    try:
        c.phase = "recall"
        t = threading.Thread(target=mod.recall)
        t.start()
        t.join()
    finally:
        c.stop()
    assert c.by_phase.get("recall") == 2


def test_the_counter_is_off_after_stop(fakepkg):
    pkg, mod = fakepkg
    c = pr.CallCounter(pkg)
    c.start()
    c.stop()
    mod.recall()
    assert c.calls == 0 and sys.getprofile() is None


class _Store:
    """Stands in for synapse.memory.store: what it served, and any recorded fallback."""

    def __init__(self, served, fell=None):
        self.served, self.fell = served, fell

    def _classify_backend(self, _store):
        return self.served

    def backend_fallback(self):
        return self.fell


class _Mem:
    store = object()


@pytest.mark.parametrize("served, fell", [
    ("jsonl", {"requested": "moneta", "served": "jsonl", "reason": "Moneta not importable"}),
    ("jsonl", None),
    ("moneta", {"requested": "moneta", "served": "jsonl", "reason": "stale"}),
])
def test_a_moneta_run_that_the_tree_served_otherwise_is_refused(served, fell):
    with pytest.raises(SystemExit, match="not exercised"):
        pr.require_backend(_Store(served, fell), _Mem(), "moneta")


def test_a_moneta_run_the_tree_served_with_moneta_goes_ahead():
    pr.require_backend(_Store("moneta"), _Mem(), "moneta")
    pr.require_backend(_Store("jsonl"), _Mem(), "jsonl")


def test_the_jsonl_default_is_unchanged():
    assert pr.BACKENDS[0] == "jsonl"
    assert "recall_moneta" in run.PARTS and "recall_moneta" not in run.DEFAULT_PARTS


def test_part_recall_moneta_asks_the_probe_for_the_moneta_backend(tmp_path, monkeypatch):
    seen = {}

    def fake_child(cmd, out, timeout, env=None):
        seen["cmd"], seen["out"] = cmd, out
        return {"handler": {}}, ""
    monkeypatch.setattr(run, "run_child", fake_child)
    args = type("A", (), {"split": "evolve", "model": "m", "runs": 3, "no_model": False, "timeout": 60})()
    run.part_recall(args, "C:/tree", tmp_path, True, "", backend="moneta")
    cmd = seen["cmd"]
    assert cmd[cmd.index("--backend") + 1] == "moneta" and seen["out"].name == "recall_moneta.json"
    run.part_recall(args, "C:/tree", tmp_path, True, "")
    assert seen["cmd"][seen["cmd"].index("--backend") + 1] == "jsonl"


def _summary(hits, false_recall, empty=0, positives=5):
    return {"positives": positives, "hits": hits, "false_recall": false_recall, "empty_replies": empty}


def test_the_card_reports_the_moneta_headlines_from_recall_moneta():
    card = {"parts": {
        "recall": {"handler": {"summary": _summary(5, 0)}, "model": {"per_run": [_summary(4, 1)]}},
        "recall_moneta": {"handler": {"summary": _summary(4, 1)},
                          "model": {"per_run": [_summary(3, 0), _summary(2, 2, empty=1)]}}}}
    hl = run.headline(card)
    assert hl["recall_first_try_rate"] == 0.8 and hl["false_recall"] == 1
    assert hl["recall_first_try_rate_moneta"] == 0.4  # the worse run
    assert hl["false_recall_moneta"] == 2 and hl["empty_replies_moneta"] == 1
    assert hl["recall_roundtrip_rate_moneta"] == 0.8 and hl["roundtrip_false_recall_moneta"] == 1


def test_a_card_without_recall_moneta_has_no_moneta_headline():
    card = {"parts": {"recall": {"model": {"per_run": [_summary(4, 1)]}}}}
    assert not [k for k in run.headline(card) if k.endswith("_moneta")]
