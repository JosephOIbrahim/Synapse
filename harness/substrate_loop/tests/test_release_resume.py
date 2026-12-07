"""Resuming the release step (refuter review 3): a crash or a red gate during
prepare can be retried, a push that landed before a crash is recognised from
origin itself, a later push to main does not strand a pushed release, the
state file is never taken as proof, and two attempts never run at once.

    python -m pytest harness/substrate_loop/tests -q
"""
import json
from datetime import timedelta

import pytest

from test_release_and_caps import (GIT, NOW, _plan, _runner, evidence, release, remote,  # noqa: F401
                                   sh)
from test_release_retry import _go, _no_force, _once, _state


def _state_path(tmp_path, p):
    return tmp_path / "runs" / p["state"]["run_dir"] / "release_state.json"


@pytest.mark.parametrize("match", ["release: v1.3.1", "tag --list v*"])
def test_a_crash_during_prepare_can_be_retried(tmp_path, remote, match):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p)
    with pytest.raises(release.ReleaseRefused, match="simulated"):
        _go(tmp_path, p, ev, [], set(), fail=_once(match))
    assert _state(tmp_path, p)["worktree"].endswith("release_moneta-x-20261205")
    res = _go(tmp_path, p, ev, [], set())
    assert all(res["stages"][s] for s in release.STAGES)
    assert sh(origin, "git", "rev-parse", "main") == res["release_commit"]


def test_red_gates_then_green_gates_can_be_retried(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p)
    with pytest.raises(release.ReleaseRefused, match="gates fail"):
        release.execute(p, gates_ok=lambda wt: (False, "pytest: 1 failed"), evidence_path=ev,
                        runs_dir=tmp_path / "runs", run=_runner([]), today="20261205", now=NOW)
    res = _go(tmp_path, p, ev, [], set())
    assert sh(origin, "git", "rev-parse", "main") == res["release_commit"]


def test_a_forged_pushed_state_does_not_skip_the_gate(tmp_path, remote):
    """A hand-written release_state.json claiming the push is done: origin does not hold it."""
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    head = sh(repo, "git", "rev-parse", p["state"]["branch"])
    _state_path(tmp_path, p).write_text(json.dumps({
        "stages": {"prepared": True, "pre_tag": True, "push": True}, "today": "20261205",
        "candidate": head, "base": base, "release_commit": base, "version": "1.3.1",
        "pre_tag": "pre-selfimprove-20261205-1", "notes_file": "x"}))
    calls = []
    with pytest.raises(release.ReleaseRefused, match="not trusting the state file"):
        _go(tmp_path, p, None, calls, set())
    assert not [c for c in calls if "push" in c or c[0] == "gh"]
    assert "v1.3.1" not in sh(origin, "git", "tag", "--list").split()


def test_a_push_that_landed_before_a_crash_is_recognised(tmp_path, remote):
    """The push reached origin but the state was never saved: the retry sees it on origin
    and does not ask for evidence again (here three days stale)."""
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p)
    with pytest.raises(release.ReleaseRefused, match="simulated"):
        _go(tmp_path, p, ev, [], set(), fail=_once("push origin refs/tags/v1.3.1"))
    path = _state_path(tmp_path, p)
    rs = json.loads(path.read_text())
    rs["stages"]["push"] = False  # the crash before the save
    path.write_text(json.dumps(rs))
    retry = []
    res = _go(tmp_path, p, ev, retry, set(), now=NOW + timedelta(days=3))
    assert res["stages"]["release"]
    assert not [c for c in retry if ":refs/heads/main" in " ".join(c)], "main is not pushed twice"


def test_a_later_push_to_main_does_not_strand_a_pushed_release(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p)
    releases = set()
    with pytest.raises(release.ReleaseRefused, match="simulated"):
        _go(tmp_path, p, ev, [], releases, fail=_once("release create"))
    other = tmp_path / "other"
    sh(tmp_path, "git", "clone", "-q", str(origin), str(other))
    (other / "later.txt").write_text("x\n")
    sh(other, *GIT, "add", "-A")
    sh(other, *GIT, "commit", "-qm", "someone, after our release")
    sh(other, "git", "push", "-q", "origin", "main")
    retry = []
    res = _go(tmp_path, p, ev, retry, releases)
    assert res["stages"]["release"] and releases == {"v1.3.1"}
    assert not [c for c in retry if ":refs/heads/main" in " ".join(c)]
    _no_force(retry)


HELD = json.dumps({"pid": 4242, "started": "2026-12-05T11:00:00Z"})


def _lock(tmp_path, p, text=HELD):
    lock = tmp_path / "runs" / p["state"]["run_dir"] / "release.lock"
    lock.write_text(text)
    return lock


def _go_breaking(tmp_path, p, ev, calls, alive):
    return release.execute(p, gates_ok=lambda wt: (True, ""), evidence_path=ev, runs_dir=tmp_path / "runs",
                           run=_runner(calls), today="20261205", now=NOW, break_lock=True, alive=alive)


def test_a_second_attempt_while_one_runs_is_refused(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    lock = _lock(tmp_path, p)
    calls = []
    with pytest.raises(release.ReleaseRefused, match="pid 4242, since 2026-12-05T11:00:00Z"):
        _go(tmp_path, p, evidence(tmp_path, repo, p), calls, set())
    assert lock.read_text() == HELD, "the other attempt's lock is left alone"
    assert not [c for c in calls if "fetch" in c or "push" in c]


def test_break_lock_never_breaks_a_live_attempt(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    lock = _lock(tmp_path, p)
    with pytest.raises(release.ReleaseRefused, match="still running"):
        _go_breaking(tmp_path, p, evidence(tmp_path, repo, p), [], alive=lambda pid: True)
    assert lock.read_text() == HELD


def test_break_lock_clears_a_crashed_attempt(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    lock = _lock(tmp_path, p)
    checked = []
    res = _go_breaking(tmp_path, p, evidence(tmp_path, repo, p), [], alive=lambda pid: checked.append(pid))
    assert checked == [4242] and res["stages"]["log"] and not lock.exists()
    assert sh(origin, "git", "rev-parse", "main") == res["release_commit"]


def test_an_unreadable_lock_is_never_broken(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    lock = _lock(tmp_path, p, "4242")
    with pytest.raises(release.ReleaseRefused, match="unreadable"):
        _go_breaking(tmp_path, p, evidence(tmp_path, repo, p), [], alive=lambda pid: False)
    assert lock.read_text() == "4242"


def test_the_lock_records_who_holds_it(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    lock = tmp_path / "runs" / p["state"]["run_dir"] / "release.lock"
    seen = {}

    def gates(wt):
        seen.update(json.loads(lock.read_text()))
        return True, ""
    release.execute(p, gates_ok=gates, evidence_path=evidence(tmp_path, repo, p), runs_dir=tmp_path / "runs",
                    run=_runner([]), today="20261205", now=NOW)
    assert seen["pid"] == __import__("os").getpid() and seen["started"].endswith("Z")


def test_the_lock_is_released_after_a_refusal(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    with pytest.raises(release.ReleaseRefused, match="no release evidence"):
        _go(tmp_path, p, None, [], set())
    assert not (tmp_path / "runs" / p["state"]["run_dir"] / "release.lock").exists()


def test_a_corrupt_state_file_is_refused_cleanly(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    _state_path(tmp_path, p).write_text("{not json")
    with pytest.raises(release.ReleaseRefused, match="unreadable"):
        _go(tmp_path, p, evidence(tmp_path, repo, p), [], set())


def test_the_review_log_is_never_written_twice(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p)
    releases = set()
    _go(tmp_path, p, ev, [], releases)
    path = _state_path(tmp_path, p)
    rs = json.loads(path.read_text())
    rs["stages"]["log"] = False  # a crash after the rows were written, before the save
    path.write_text(json.dumps(rs))
    _go(tmp_path, p, ev, [], releases)
    rows = (tmp_path / "runs" / "review_log.tsv").read_text(encoding="utf-8").splitlines()
    assert len(rows) == 2


def test_pre_tag_numbering_takes_the_next_free_number(tmp_path, remote):
    origin, repo, base = remote
    for n in (1, 3):
        sh(repo, "git", "tag", f"pre-selfimprove-20261205-{n}", base)
    p = _plan(tmp_path, repo, base)
    res = _go(tmp_path, p, evidence(tmp_path, repo, p), [], set())
    assert res["pre_tag"] == "pre-selfimprove-20261205-4"


def test_the_exact_release_commit_is_pushed_and_tagged(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    calls = []
    res = _go(tmp_path, p, evidence(tmp_path, repo, p), calls, set())
    pushes = [" ".join(c) for c in calls if ":refs/heads/main" in " ".join(c)]
    assert pushes and all(f"{res['release_commit']}:refs/heads/main" in c for c in pushes)
    assert any(c[-4:-2] == ["v1.3.1", res["release_commit"]] for c in calls if "tag" in c and "-a" in c)
