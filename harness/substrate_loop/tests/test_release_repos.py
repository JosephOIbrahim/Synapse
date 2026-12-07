"""Which repo a release acts on (refuter review 1): the folder must be its own
repo, named for the target, with origin pinned to the target's GitHub repo, and
nothing in the environment may point git or gh somewhere else.

    python -m pytest harness/substrate_loop/tests -q
"""
import json

import pytest

from test_release_and_caps import GIT, NOW, _plan, _runner, evidence, loop, release, remote, sh  # noqa: F401


def test_a_moneta_folder_inside_another_repo_is_refused(tmp_path):
    outer = tmp_path / "SALUS"
    outer.mkdir()
    sh(outer, "git", "init", "-q")
    inner = outer / "Moneta"
    inner.mkdir()
    with pytest.raises(release.ReleaseRefused, match="not a repo of its own"):
        release.verify_repo("moneta", str(inner), release.default_run)


def test_git_dir_in_the_environment_does_not_redirect(tmp_path, remote, monkeypatch):
    _, repo, _ = remote
    other = tmp_path / "SALUS"
    other.mkdir()
    sh(other, "git", "init", "-q")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    monkeypatch.setenv("GH_REPO", "JosephOIbrahim/SALUS")
    env = release.clean_env()
    assert not [k for k in env if k.upper().startswith("GIT_")] and "GH_REPO" not in env
    for top in (release.default_run(["git", "-C", str(repo), "rev-parse", "--show-toplevel"]),
                loop.git(repo, "rev-parse", "--show-toplevel")):
        assert release._same_path(top, repo)


def _github_origin(repo, push=None):
    sh(repo, "git", "remote", "set-url", "origin", "https://github.com/JosephOIbrahim/Moneta.git")
    if push:
        sh(repo, "git", "remote", "set-url", "--push", "origin", push)


def test_the_pinned_origin_passes(remote, real_origins):
    _, repo, _ = remote
    _github_origin(repo)
    assert release.verify_repo("moneta", str(repo), release.default_run, real_origins) == "JosephOIbrahim/Moneta"


@pytest.mark.parametrize("push", ["https://github.com/someone/Moneta.git", "https://github.com/JosephOIbrahim/SALUS.git"])
def test_a_push_url_somewhere_else_is_refused(remote, push, real_origins):
    _, repo, _ = remote
    _github_origin(repo, push)
    with pytest.raises(release.ReleaseRefused, match="origin of"):
        release.verify_repo("moneta", str(repo), release.default_run, real_origins)


def test_an_insteadof_rewrite_is_refused(remote, real_origins):
    _, repo, _ = remote
    _github_origin(repo)
    sh(repo, "git", "config", "url.https://evil.example/.insteadOf", "https://github.com/")
    with pytest.raises(release.ReleaseRefused, match="origin of"):
        release.verify_repo("moneta", str(repo), release.default_run, real_origins)


def test_every_gh_call_names_the_repo(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    calls = []
    release.execute(p, gates_ok=lambda wt: (True, ""), evidence_path=evidence(tmp_path, repo, p),
                    runs_dir=tmp_path / "runs", run=_runner(calls), today="20261205", now=NOW)
    gh = [c for c in calls if c[0] == "gh"]
    assert gh and all(c[-2:] == ["--repo", "JosephOIbrahim/Moneta"] for c in gh)


def test_a_release_block_that_is_not_an_object_is_refused(tmp_path):
    d = tmp_path / "runs" / "moneta-x"
    d.mkdir(parents=True)
    (d / "state.json").write_text(json.dumps({"status": "DONE", "kept": 1}))
    with pytest.raises(release.ReleaseRefused, match="not an object"):
        release.plan("moneta", {"repo": "C:/repos/Moneta", "release": "main"}, d)


def test_a_bad_release_date_is_refused(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    with pytest.raises(release.ReleaseRefused, match="not YYYYMMDD"):
        release.execute(p, gates_ok=lambda wt: (True, ""), evidence_path=evidence(tmp_path, repo, p),
                        runs_dir=tmp_path / "runs", run=_runner([]), today="../../x", now=NOW)
