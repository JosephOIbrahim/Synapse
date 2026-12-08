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
    tasks = tmp_path / "holdout.json"
    tasks.write_text("{}")
    argv = ["--stop-at", "2026-12-08T05:00Z", "--repo", str(repo), "--out-dir", str(tmp_path / "out"),
            "--holdout-tasks", str(tasks), *extra]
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


def test_three_scored_then_three_holdout_runs_knobs_off_at_8_reps(tmp_path, monkeypatch):
    monkeypatch.setenv("SYNAPSE_END_TURN_ON_BUILD", "1")
    monkeypatch.setenv("SYNAPSE_CUSTOM_MAX_TOKENS", "512")
    code, started, cmds = _run(tmp_path)
    assert code == 0 and len(started) == 6
    for i, (cmd, kw) in enumerate(cmds[:3], 1):
        assert "--score" in cmd and cmd[cmd.index("--out-dir") + 1] == str(tmp_path / "out")
        assert f"base{i}" in cmd and cmd[cmd.index("--reps") + 1] == "8"
        assert not any(k in kw["env"] for k in br.KNOBS)
    for i, (cmd, kw) in enumerate(cmds[3:], 1):
        assert "--holdout-score" in cmd and "--score" not in cmd and f"hbase{i}" in cmd
        assert cmd[cmd.index("--tasks") + 1] == str(tmp_path / "holdout.json")
        assert cmd[cmd.index("--reps") + 1] == "8" and not any(k in kw["env"] for k in br.KNOBS)
    gates = [cmds[0][0][cmds[0][0].index(g) + 1] for g in ("--min-correct", "--max-p90")]
    assert gates == ["0", "1e9"], "wide gates: the base runs set the gates, they are not held to them"
    assert (tmp_path / "out" / "summary.json").exists()


def test_a_run_still_going_at_stop_at_is_killed_and_no_more_start(tmp_path):
    code, started, _ = _run(tmp_path, hang=True)
    assert code == 0 and len(started) == 1 and started[0].killed


def test_a_window_shorter_than_the_estimate_is_refused_unless_partial(tmp_path):
    late = T0 + dt.timedelta(minutes=90)  # 30 minutes to 05:00, the estimate is about 47
    code, started, _ = _run(tmp_path, now=late)
    assert code == 6 and started == []
    code, started, _ = _run(tmp_path, "--allow-partial", now=late)
    assert code == 0 and len(started) == 6


def test_the_estimate_for_one_slot(tmp_path):
    assert 40 * 60 < br.estimate_s(3, 3, 8) < 55 * 60


def test_nothing_starts_with_under_a_minute_left(tmp_path):
    code, started, _ = _run(tmp_path, "--allow-partial", now=T0 + dt.timedelta(minutes=119, seconds=30))
    assert code == 4 and started == []


def test_missing_holdout_tasks_are_refused(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    code = br.main(["--stop-at", "2026-12-08T05:00Z", "--repo", str(repo), "--out-dir", str(tmp_path / "o"),
                    "--holdout-tasks", str(tmp_path / "gone.json")],
                   lister=lambda: [], now=lambda: T0, popen=lambda *a, **k: pytest.fail("started"))
    assert code == 5


# ---------------------------------------------------------------- the fill rules

def _score(charged, failed=10, bad=12, p90=8.0, rig=20.0, completed=26, correct=21):
    return {"charged_rounds": charged, "failed_creates": failed, "bad_parms": bad, "p90_done_s": p90,
            "rig_s": rig, "completed": completed, "correct": correct}


def _hold(mean, correct=10, completed=11, failed=2, charged=40):
    return {"charged_rounds": charged, "mean_s": mean, "correct": correct, "completed": completed,
            "failed_creates": failed}


def test_read_line_takes_the_last_score_line():
    text = ("noise\nLOOP_SCORE charged_rounds=1e9 correct=1/28\n"
            "LOOP_SCORE charged_rounds=424 multi_mean_s=9.3 p90_done_s=8.4 rig_s=21.5 failed_creates=10 "
            "completed=26/28 correct=24/28 rounds=102 bad_parms=14 multi_set_pairs=43\n")
    got = br.read_line(text, "LOOP_SCORE")
    assert got["charged_rounds"] == 424 and got["correct"] == 24 and got["completed"] == 26
    assert br.read_line("nothing", "LOOP_SCORE") is None


def test_the_fill_rules_on_the_2026_12_08_numbers():
    """The three 2-rep runs (charged 106/103/111): every rule, and the weak gates fixed."""
    scored = [_score(106, 10, 14, 9.35, 21.54, 26, 24), _score(103, 8, 10, 6.33, 16.68, 27, 21),
              _score(111, 17, 12, 8.37, 25.21, 25, 19)]
    p = br.propose_fill(scored, [_hold(3.0, charged=40), _hold(3.5, 9, 10, 3, charged=46),
                                 _hold(3.2, 11, 11, 2, charged=43)])
    assert p["gates"] == {"GATE_FAILED_CREATES": 26, "GATE_BAD_PARMS": 18, "GATE_P90_S": 12.37,
                          "GATE_RIG_S": 33.74, "GATE_COMPLETED": 23, "GATE_CORRECT": 18}
    assert p["min_delta"] == 24 and p["base_median"] == 106 and p["keep_needs_at_most"] == 82
    assert p["stop"] is False
    assert p["holdout"] == {"HOLDOUT_SLACK_ROUNDS": 6, "HOLDOUT_SLACK_S": 1.5, "HOLDOUT_SLACK_COUNT": 2}


def test_correct_drops_at_most_one_task_and_nothing_goes_below_zero():
    p = br.propose_fill([_score(100, correct=0, completed=0), _score(101, correct=1, completed=1),
                         _score(102, correct=9, completed=1)], [])
    assert p["gates"]["GATE_CORRECT"] == 0 and p["gates"]["GATE_COMPLETED"] == 0


def test_the_stop_condition_fires_on_a_wide_spread():
    p = br.propose_fill([_score(100), _score(80), _score(110)], [])
    assert p["min_delta"] == 90 and p["stop"] is True
    assert any("widen the task set" in x for x in p["problems"])


def test_no_fill_from_a_gated_or_short_base():
    assert "gates" not in br.propose_fill([_score(100), _score(1e9), _score(101)], [])
    assert "gates" not in br.propose_fill([_score(100), _score(101)], [])
    assert "holdout" not in br.propose_fill([], [_hold(3.0), _hold(1e9), _hold(3.1)])
    assert "holdout" not in br.propose_fill([], [_hold(3.0), _hold(3.2, charged=1e9), _hold(3.1)])


def test_output_inside_the_repo_is_refused(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    code = br.main(["--stop-at", "2026-12-08T03:30Z", "--repo", str(repo), "--out-dir", str(repo / "out")],
                   lister=lambda: [], now=lambda: T0, popen=lambda *a, **k: pytest.fail("started"))
    assert code == 2


def test_the_probe_accepts_the_runners_command():
    sys.path.insert(0, str(Path(br.PROBE).parent))
    import probe_loop as pl
    cmd = br.probe_cmd("http://127.0.0.1:18442", "C:/tree", "C:/out", "base1", 8)
    a = pl.build_parser().parse_args(cmd[3:])
    assert a.score and all(getattr(a, g) is not None for g in pl.GATES)
    h = pl.build_parser().parse_args(br.holdout_cmd("http://x", "C:/tree", "C:/out", "hbase1", 8, "h.json")[3:])
    assert h.holdout_score and h.tasks == ["h.json"] and not h.score
