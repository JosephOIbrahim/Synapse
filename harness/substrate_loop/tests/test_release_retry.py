"""The release step is resumable (fix c): a failure at any stage can be retried,
done stages are skipped, an existing tag or GitHub release is detected and
checked, and nothing is ever re-tagged or forced.

    python -m pytest harness/substrate_loop/tests -q
"""
import json
from datetime import timedelta

import pytest

from test_release_and_caps import (GIT, NOW, _plan, _runner, evidence, release, remote,  # noqa: F401
                                   sh)


def _go(tmp_path, p, ev, calls, releases, fail=None, now=NOW):
    return release.execute(p, gates_ok=lambda wt: (True, ""), evidence_path=ev, runs_dir=tmp_path / "runs",
                           run=_runner(calls, releases, fail), today="20261205", now=now)


def _once(match):
    """Fail the first command containing `match`, then let it through."""
    seen = []

    def fail(cmd):
        if match in " ".join(cmd) and not seen:
            seen.append(cmd)
            return True
        return False
    return fail


def _no_force(calls):
    pushes = [c for c in calls if c[:1] == ["git"] and "push" in c]
    assert not any("--force" in c or "-f" in c or any(a.startswith("+") for a in c) for c in pushes)


def _state(tmp_path, p):
    return json.loads((tmp_path / "runs" / p["state"]["run_dir"] / "release_state.json").read_text())


@pytest.mark.parametrize("stage,match", [
    ("pre_tag", "refs/tags/pre-selfimprove"),
    ("push", "HEAD:refs/heads/main"),
    ("tag", "refs/tags/v1.3.1"),
    ("release", "release create"),
])
def test_a_failed_stage_resumes_without_redoing_the_others(tmp_path, remote, stage, match):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p)
    calls, releases = [], set()
    with pytest.raises(release.ReleaseRefused, match="simulated"):
        _go(tmp_path, p, ev, calls, releases, fail=_once(match))
    before = _state(tmp_path, p)["stages"]
    assert not before.get(stage)

    retry = []
    res = _go(tmp_path, p, ev, retry, releases)
    assert res["tag"] == "v1.3.1" and res["pre_tag"] == "pre-selfimprove-20261205-1"
    assert all(res["stages"][s] for s in release.STAGES)
    assert not any("worktree" in c and "add" in c for c in retry), "the prepared worktree is reused"
    for done_stage, cmd in (("pre_tag", "refs/tags/pre-selfimprove"), ("push", "HEAD:refs/heads/main"),
                            ("tag", "refs/tags/v1.3.1")):
        if before.get(done_stage):
            assert not any("push" in c and cmd in " ".join(c) for c in retry), f"{done_stage} was redone"
    assert sh(origin, "git", "rev-parse", "main") == res["release_commit"]
    assert sh(origin, "git", "tag", "--list", "pre-selfimprove-*").split() == ["pre-selfimprove-20261205-1"]
    assert releases == {"v1.3.1"}
    _no_force(calls + retry)
    rows = (tmp_path / "runs" / "review_log.tsv").read_text(encoding="utf-8").splitlines()
    assert len(rows) == 2, "the review log is written once"


def test_a_finished_release_retried_does_nothing(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p)
    releases = set()
    first = _go(tmp_path, p, ev, [], releases)
    again = []
    second = _go(tmp_path, p, ev, again, releases)
    assert second["release_commit"] == first["release_commit"] and second["release_url"] == first["release_url"]
    assert not [c for c in again if "push" in c or (c[0] == "gh" and "create" in c)]


def test_a_release_already_on_github_is_detected_not_recreated(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    calls, releases = [], set()
    with pytest.raises(release.ReleaseRefused, match="simulated"):
        _go(tmp_path, p, evidence(tmp_path, repo, p), calls, releases, fail=_once("release view"))
    releases.add("v1.3.1")  # someone made it by hand meanwhile
    retry = []
    res = _go(tmp_path, p, evidence(tmp_path, repo, p), retry, releases)
    assert res["release_url"].endswith("v1.3.1")
    assert not [c for c in retry if c[0] == "gh" and "create" in c]


def test_a_tag_moved_elsewhere_stops_the_retry(tmp_path, remote):
    """v1.3.1 appears on origin on another commit between attempts: never re-tagged."""
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p)
    with pytest.raises(release.ReleaseRefused, match="simulated"):
        _go(tmp_path, p, ev, [], set(), fail=_once("push origin refs/tags/v1.3.1"))
    other = tmp_path / "other"
    sh(tmp_path, "git", "clone", "-q", str(origin), str(other))
    sh(other, *GIT, "tag", "-a", "v1.3.1", "-m", "not ours", base)
    sh(other, "git", "push", "-q", "origin", "refs/tags/v1.3.1")
    sh(repo, "git", "tag", "-d", "v1.3.1")  # the local tag from the failed attempt is gone too
    with pytest.raises(release.ReleaseRefused, match="never re-tagged"):
        _go(tmp_path, p, ev, [], set())
    assert sh(origin, "git", "rev-parse", "v1.3.1^{commit}") == base


def test_main_moving_to_a_stranger_stops_the_retry(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p)
    with pytest.raises(release.ReleaseRefused, match="simulated"):
        _go(tmp_path, p, ev, [], set(), fail=_once("HEAD:refs/heads/main"))
    other = tmp_path / "other"
    sh(tmp_path, "git", "clone", "-q", str(origin), str(other))
    (other / "late.txt").write_text("x\n")
    sh(other, *GIT, "add", "-A")
    sh(other, *GIT, "commit", "-qm", "someone else")
    sh(other, "git", "push", "-q", "origin", "main")
    calls = []
    with pytest.raises(release.ReleaseRefused, match="main moved"):
        _go(tmp_path, p, ev, calls, set())
    assert not [c for c in calls if "push" in c]


def test_after_the_push_a_retry_does_not_need_fresh_evidence(tmp_path, remote):
    """The branch is already public: finishing the tag and release must not be blocked
    by evidence going stale, but nothing before the push ever skips the gate."""
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p)
    releases = set()
    with pytest.raises(release.ReleaseRefused, match="simulated"):
        _go(tmp_path, p, ev, [], releases, fail=_once("release create"))
    res = _go(tmp_path, p, ev, [], releases, now=NOW + timedelta(days=3))
    assert res["stages"]["release"]


def test_before_the_push_a_retry_needs_evidence_that_is_valid_now(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p)
    with pytest.raises(release.ReleaseRefused, match="simulated"):
        _go(tmp_path, p, ev, [], set(), fail=_once("refs/tags/pre-selfimprove"))
    with pytest.raises(release.ReleaseRefused, match="stale"):
        _go(tmp_path, p, ev, [], set(), now=NOW + timedelta(days=3))


def test_a_stray_worktree_without_state_is_not_adopted(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    (tmp_path / "runs" / "release_moneta_20261205").mkdir(parents=True)
    with pytest.raises(release.ReleaseRefused, match="stranger"):
        _go(tmp_path, p, evidence(tmp_path, repo, p), [], set())


# ---------------------------------------------------------------- races between the step's own commands

def _clone(tmp_path, origin, name="racer"):
    other = tmp_path / name
    sh(tmp_path, "git", "clone", "-q", str(origin), str(other))
    return other


def _after(match, action):
    """Run `action` once, just before the first command containing `match` (a race)."""
    seen = []

    def hook(cmd):
        if match in " ".join(cmd) and not seen:
            seen.append(cmd)
            action()
        return False
    return hook


def test_a_local_tag_on_another_commit_is_never_moved(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    calls = []
    # The tag appears locally, on the old main, just before the tag stage looks.
    with pytest.raises(release.ReleaseRefused, match="exists on .* not the release commit: never re-tagged"):
        _go(tmp_path, p, evidence(tmp_path, repo, p), calls, set(),
            fail=_after("refs/tags/v1.3.1^{commit}",
                        lambda: sh(repo, *GIT, "tag", "-a", "v1.3.1", "-m", "local only", base)))
    assert sh(repo, "git", "rev-parse", "v1.3.1^{commit}") == base
    assert "v1.3.1" not in sh(origin, "git", "tag", "--list").split()


def test_a_remote_tag_that_appears_mid_release_is_never_overwritten(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)

    def race():
        other = _clone(tmp_path, origin)
        sh(other, *GIT, "tag", "-a", "v1.3.1", "-m", "someone else", base)
        sh(other, "git", "push", "-q", "origin", "refs/tags/v1.3.1")
    with pytest.raises(release.ReleaseRefused, match="origin has v1.3.1 on .* never re-tagged"):
        _go(tmp_path, p, evidence(tmp_path, repo, p), [], set(), fail=_after("tag -a v1.3.1", race))
    assert sh(origin, "git", "rev-parse", "v1.3.1^{commit}") == base


def test_main_moving_mid_release_stops_the_push(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)

    def race():
        other = _clone(tmp_path, origin)
        (other / "late.txt").write_text("x\n")
        sh(other, *GIT, "add", "-A")
        sh(other, *GIT, "commit", "-qm", "someone else")
        sh(other, "git", "push", "-q", "origin", "main")
    calls = []
    with pytest.raises(release.ReleaseRefused, match="neither the base nor the release commit"):
        _go(tmp_path, p, evidence(tmp_path, repo, p), calls, set(),
            fail=_after("ls-remote origin refs/heads/main", race))
    assert not [c for c in calls if "HEAD:refs/heads/main" in " ".join(c)]
