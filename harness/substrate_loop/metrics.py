"""Metrics - the one number each mission may move.

Every metric returns (value, detail). `detail` is the raw tool output the
worker sees next iteration, so it knows *where* the number comes from.
Lower is better unless the mission says `"direction": "max"`.

Kinds:
    ruff           count of `ruff check` findings over `args` paths
    mypy           count of `error:` lines from mypy over `args` paths
    pytest_failed  failed + errored tests from a pytest run (`cmd`) - the target of a fix mission
    command        any command; `regex` captures one float from its output
    scorecard      one headline from harness/scorecard/run.py on the candidate
                   (`key`, default recall_first_try_rate; `parts`, default
                   recall); evolve split only, unmeasured -> MetricUnreadable

Unmeasured is not zero. A metric that cannot be read raises MetricUnreadable,
and the loop treats that candidate as discarded, never as an improvement.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import os
import tempfile
from pathlib import Path


class MetricUnreadable(RuntimeError):
    pass


def _run(cmd: list[str], cwd: str, env: dict | None, timeout: int) -> str:
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, check=False,
                           timeout=timeout)
    except FileNotFoundError as exc:
        raise MetricUnreadable(f"tool not found: {cmd[0]} ({exc})") from exc
    except subprocess.TimeoutExpired as exc:
        raise MetricUnreadable(f"metric timed out after {timeout}s") from exc
    return (p.stdout or "") + (p.stderr or "")


def _ruff(spec, cwd, env, timeout):
    out = _run([sys.executable, "-m", "ruff", "check", "--output-format", "concise",
                *spec.get("args", ["."])], cwd, env, timeout)
    if "No module named ruff" in out:
        raise MetricUnreadable("ruff is not installed in this interpreter")
    if "All checks passed" in out:
        return 0.0, out
    m = re.search(r"Found (\d+) error", out)
    if not m:
        raise MetricUnreadable("could not find ruff's summary line")
    return float(m.group(1)), out


def _mypy(spec, cwd, env, timeout):
    out = _run([sys.executable, "-m", "mypy", *spec.get("args", ["."])], cwd, env, timeout)
    if "No module named mypy" in out:
        raise MetricUnreadable("mypy is not installed in this interpreter")
    if not re.search(r"^(Success|Found \d+ error)", out, re.MULTILINE):
        raise MetricUnreadable("could not find mypy's summary line")
    return float(len(re.findall(r": error:", out))), out


def _pytest_failed(spec, cwd, env, timeout):
    out = _run(spec["cmd"], cwd, env, timeout)
    tail = out.strip().splitlines()[-1:] or [""]
    summary = tail[0]
    if not re.search(r"\b(passed|failed|error|errors|no tests ran)\b", summary):
        raise MetricUnreadable("could not find pytest's summary line")
    failed = sum(int(n) for n in re.findall(r"(\d+) (?:failed|errors?)\b", summary))
    return float(failed), out


def _command(spec, cwd, env, timeout):
    out = _run(spec["cmd"], cwd, env, timeout)
    m = None
    for m in re.finditer(spec["regex"], out):
        pass  # last match wins: the final summary line, not an early echo
    if m is None:
        raise MetricUnreadable(f"regex {spec['regex']!r} matched nothing")
    return float(m.group(1)), out


SCORECARD = Path(__file__).resolve().parents[1] / "scorecard" / "run.py"


def _scorecard(spec, cwd, env, timeout):
    """One headline number from harness/scorecard, on the candidate tree.

    The scorer is THIS checkout's frozen copy; the candidate (cwd) is what it
    scores. Always the evolve split: holdout items never reach a worker, and
    `detail` (which the worker reads) is the evolve summary only.
    """
    if spec.get("split", "evolve") != "evolve":
        raise MetricUnreadable("a scorecard metric scores the evolve split only; holdout never reaches a worker")
    key = spec.get("key", "recall_first_try_rate")
    with tempfile.TemporaryDirectory(prefix="scorecard_metric_") as td:
        cmd = [sys.executable, "-B", str(SCORECARD), "--split", "evolve", "--repo", cwd, "--out", td,
               "--parts", spec.get("parts", "recall")]
        cmd += [str(a) for a in spec.get("args", [])]
        if spec.get("build_provider") and "--build-provider" not in cmd:  # e.g. the seat's llama.cpp
            cmd += ["--build-provider", str(spec["build_provider"])]
            if spec.get("endpoint"):
                cmd += ["--endpoint", str(spec["endpoint"])]
        if "--model" not in cmd and "--no-model" not in cmd:
            model = spec.get("model") or (env or {}).get("SYNAPSE_SCORECARD_MODEL") or os.environ.get(
                "SYNAPSE_SCORECARD_MODEL")
            if not model:
                raise MetricUnreadable(
                    "a scorecard metric needs the local model: set \"model\" in the metric, "
                    "or SYNAPSE_SCORECARD_MODEL")
            cmd += ["--model", str(model)]
        out = _run(cmd, str(SCORECARD.parent), env, timeout)
        card_path = Path(td) / "scorecard_evolve.json"
        if not card_path.exists():
            raise MetricUnreadable(f"scorecard wrote no result:\n{out[-800:]}")
        card = json.loads(card_path.read_text(encoding="utf-8"))
    value = card.get("headline", {}).get(key)
    if value is None:
        raise MetricUnreadable(f"scorecard headline {key!r} is unmeasured:\n{out[-800:]}")
    return float(value), out


KINDS = {"ruff": _ruff, "mypy": _mypy, "pytest_failed": _pytest_failed, "command": _command,
         "scorecard": _scorecard}


def measure(spec: dict, cwd: str, env: dict | None = None) -> tuple[float, str]:
    kind = spec.get("kind")
    if kind not in KINDS:
        raise MetricUnreadable(f"unknown metric kind {kind!r}")
    return KINDS[kind](spec, cwd, env, int(spec.get("timeout_s", 900)))


def improved(before: float, after: float, direction: str, min_delta: float) -> bool:
    """Strictly better by at least min_delta. A tie is not progress."""
    gain = (before - after) if direction == "min" else (after - before)
    return gain >= min_delta and gain > 0
