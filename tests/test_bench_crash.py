"""The competence bench: a crash counts against the score, a missing model does not."""
import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "run_bench_under_test", Path(__file__).resolve().parents[1] / "harness/bench/run_bench.py")
bench = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bench)
TASK = {"id": "t1", "category": "basic", "weight": 1, "prompt": "make a box", "structure": ["True"]}


def _raise(exc):
    def run(*_):
        raise exc
    return run


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(bench, "_reset", lambda: None)
    monkeypatch.setattr(bench, "_run_prompt", lambda *_: None)
    monkeypatch.setattr(bench, "_check_structure", lambda lines: (bench.PASS, ""))


@pytest.mark.parametrize("exc", [ValueError("bad tool reply"), TimeoutError("over budget"), AttributeError("x"), RuntimeError("boom")])
def test_a_crash_in_the_turn_is_a_failure(monkeypatch, exc):
    monkeypatch.setattr(bench, "_run_prompt", _raise(exc))
    row = bench.score_task(TASK, 1)
    assert row["verdict"] == "fail" and row["note"].startswith("crash: ")


@pytest.mark.parametrize("exc", [RuntimeError("headless turn: No API key"), ImportError("no provider"), ConnectionRefusedError("server down")])
def test_no_model_is_no_measurement(monkeypatch, exc):
    monkeypatch.setattr(bench, "_run_prompt", _raise(exc))
    assert bench.score_task(TASK, 1)["verdict"] == "inconclusive"


def test_checks_that_find_nothing_built_fail_and_broken_tasks_do_not(monkeypatch):
    monkeypatch.setattr(bench, "_check_structure", _raise(AttributeError("'NoneType' object has no attribute 'geometry'")))
    assert bench.score_task(TASK, 1)["verdict"] == "fail"
    monkeypatch.setattr(bench, "_check_structure", _raise(bench.BrokenTask("unknown metric")))
    assert bench.score_task(TASK, 1)["verdict"] == "inconclusive"
    monkeypatch.setattr(bench, "_reset", _raise(ImportError("hou")))
    assert bench.score_task(TASK, 1)["verdict"] == "inconclusive"


def test_a_crash_no_longer_raises_the_score(monkeypatch, capsys):
    import argparse
    import json
    good = bench.score_task(TASK, 1)
    monkeypatch.setattr(bench, "_run_prompt", _raise(ValueError("x")))
    bench._report([good, bench.score_task(TASK, 1)], argparse.Namespace(json=True, baseline=False))
    assert json.loads(capsys.readouterr().out)["competence"] == 0.5
