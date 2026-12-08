"""base_runs: the timing-window runner (2026-12-08). Nothing runs a probe here:
Popen and the process list are stand-ins."""
import argparse
import datetime as dt
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "probes"))
import base_runs as br  # noqa: E402

T0 = dt.datetime(2026, 12, 8, 3, 0, tzinfo=dt.timezone.utc)


class FakeProbe:
    def __init__(self, started, hang=False):
        self.hang, self.returncode, self.killed = hang, 0, False
        started.append(self)

    def wait(self, timeout=None):
        if self.hang and not self.killed:
            raise subprocess.TimeoutExpired("probe", timeout)
        return self.returncode

    def kill(self):
        self.killed = True


def _run(tmp_path, *extra, procs=("explorer",), hang=False, now=T0):
    started, cmds = [], []

    def popen(cmd, **kw):
        cmds.append((cmd, kw))
        return FakeProbe(started, hang)
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    argv = ["--stop-at", "2026-12-08T03:30Z", "--repo", str(repo), "--out-dir", str(tmp_path / "out"), *extra]
    code = br.main(argv, lister=lambda: list(procs), now=lambda: now, popen=popen)
    return code, started, cmds


def test_stop_at_is_required_and_must_be_utc():
    with pytest.raises(SystemExit):
        br.main(["--repo", ".", "--out-dir", "x"])
    assert br.parse_utc("2026-12-08T03:30Z") == dt.datetime(2026, 12, 8, 3, 30, tzinfo=dt.timezone.utc)
    with pytest.raises(argparse.ArgumentTypeError):
        br.parse_utc("2026-12-08T03:30")
    with pytest.raises(argparse.ArgumentTypeError):
        br.parse_utc("2026-12-08T03:30-05:00")


@pytest.mark.parametrize("name", ["houdini", "houdinifx", "hython3.13", "hython", "houdinicore", "husk"])
def test_it_refuses_while_houdini_runs(tmp_path, name):
    code, started, _ = _run(tmp_path, procs=("explorer", name))
    assert code == 3 and started == []


def test_an_unreadable_process_list_is_never_clear(tmp_path):
    def broken():
        raise RuntimeError("tasklist failed")
    assert br.houdini_running(broken).startswith("could not read")


def test_three_knobs_off_scored_runs_with_wide_gates(tmp_path, monkeypatch):
    monkeypatch.setenv("SYNAPSE_END_TURN_ON_BUILD", "1")
    monkeypatch.setenv("SYNAPSE_CUSTOM_MAX_TOKENS", "512")
    code, started, cmds = _run(tmp_path)
    assert code == 0 and len(started) == 3
    for i, (cmd, kw) in enumerate(cmds, 1):
        assert "--score" in cmd and cmd[cmd.index("--out-dir") + 1] == str(tmp_path / "out")
        assert f"base{i}" in cmd and cmd[cmd.index("--reps") + 1] == "2"
        assert not any(k in kw["env"] for k in br.KNOBS)
    gates = [cmd[cmd.index(g) + 1] for g in ("--min-correct", "--max-p90")]
    assert gates == ["0", "1e9"], "wide gates: the base runs set the gates, they are not held to them"


def test_a_run_still_going_at_stop_at_is_killed_and_no_more_start(tmp_path):
    code, started, _ = _run(tmp_path, hang=True)
    assert code == 0 and len(started) == 1 and started[0].killed


def test_nothing_starts_with_under_a_minute_left(tmp_path):
    code, started, _ = _run(tmp_path, now=T0 + dt.timedelta(minutes=29, seconds=30))
    assert code == 4 and started == []


def test_output_inside_the_repo_is_refused(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    code = br.main(["--stop-at", "2026-12-08T03:30Z", "--repo", str(repo), "--out-dir", str(repo / "out")],
                   lister=lambda: [], now=lambda: T0, popen=lambda *a, **k: pytest.fail("started"))
    assert code == 2


def test_the_probe_accepts_the_runners_command():
    sys.path.insert(0, str(Path(br.PROBE).parent))
    import probe_loop as pl
    cmd = br.probe_cmd("http://127.0.0.1:18442", "C:/tree", "C:/out", "base1", 2)
    a = pl.build_parser().parse_args(cmd[3:])
    assert a.score and all(getattr(a, g) is not None for g in pl.GATES)
