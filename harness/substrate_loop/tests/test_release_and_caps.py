"""Self-tests for the Mile 1 additions to the substrate loop: the release step
(Joe 2026-12-05: tags, mermaid, ADHD README, GitHub release, push - Moneta,
Hanish and Octavius only), the $20 run cap, and the synapse target.

    python -m pytest harness/substrate_loop/tests -q

execute() runs against a real bare git remote in tmp_path; only `gh` is
stubbed. Nothing here touches a real repository or the network.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import loop  # noqa: E402
import metrics  # noqa: E402
import release  # noqa: E402

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]


def sh(cwd, *args):
    return subprocess.run(list(args), cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


# ---------------------------------------------------------------- versions and docs

def test_next_version():
    pyp = '[project]\nname = "m"\nversion = "1.3.0"\n'
    assert release.next_version(["v1.2.9", "v1.3.0"], pyp, "pyproject", "patch") == "1.3.1"
    assert release.next_version(["v0.4.2", "v0.4.10", "v0.5.0rc1"], None, "tag", "patch") == "0.4.11"
    with pytest.raises(release.ReleaseRefused, match="newer"):
        release.next_version(["v1.4.0"], pyp, "pyproject", "patch")
    with pytest.raises(release.ReleaseRefused, match="no vX.Y.Z tag"):
        release.next_version([], None, "tag", "patch")
    assert release.set_pyproject_version(pyp, "1.3.1").count('version = "1.3.1"') == 1


def test_upsert_block_is_idempotent_and_keeps_human_text():
    text = "# Moneta\n\nHuman intro.\n"
    once = release.upsert_block(text, "head", "v1 block")
    twice = release.upsert_block(once, "head", "v2 block")
    assert "Human intro." in twice and "v2 block" in twice and "v1 block" not in twice
    assert twice.count("<!-- selfimprove:head:start -->") == 1
    assert twice.index("v2 block") < twice.index("Human intro.")  # right under the title


# ---------------------------------------------------------------- plan refusals

def _run_dir(tmp_path, **state):
    d = tmp_path / "runs" / "moneta-x-20261205"
    d.mkdir(parents=True)
    (d / "state.json").write_text(json.dumps({"status": "DONE", "kept": 1, **state}), encoding="utf-8")
    return d


def test_plan_refuses_synapse_and_branch_only_targets(tmp_path):
    d = _run_dir(tmp_path)
    targets = json.loads((HERE / "targets.json").read_text())["targets"]
    with pytest.raises(release.ReleaseRefused, match="Gate C"):
        release.plan("synapse", targets["synapse"], d)
    for name in ("salus", "salus-moneta-shim"):
        with pytest.raises(release.ReleaseRefused, match="branch-only"):
            release.plan(name, targets[name], d)
    assert {n for n, t in targets.items() if "release" in t} == {"moneta", "hanish", "octavius"}


@pytest.mark.parametrize("state,why", [({"status": "STOPPED"}, "not DONE"), ({"kept": 0}, "kept nothing")])
def test_plan_refuses_runs_that_kept_nothing(tmp_path, state, why):
    d = _run_dir(tmp_path, **state)
    with pytest.raises(release.ReleaseRefused, match=why):
        release.plan("moneta", {"repo": "C:/repos/Moneta", "release": {"branch": "main"}}, d)


# ---------------------------------------------------------------- execute, end to end

@pytest.fixture
def remote(tmp_path):
    """origin (bare) + a clone with main and a run branch one commit ahead."""
    origin = tmp_path / "origin.git"
    sh(tmp_path, "git", "init", "-q", "--bare", "-b", "main", str(origin))
    repo = tmp_path / "moneta"
    sh(tmp_path, "git", "clone", "-q", str(origin), str(repo))
    sh(repo, "git", "checkout", "-q", "-b", "main")
    sh(repo, "git", "config", "user.name", "t")  # no global identity is assumed
    sh(repo, "git", "config", "user.email", "t@example.invalid")
    (repo / "src" / "moneta").mkdir(parents=True)
    (repo / "src" / "moneta" / "__init__.py").write_text("from . import api\n")
    (repo / "src" / "moneta" / "api.py").write_text("X = 1\n")
    (repo / "pyproject.toml").write_text('[project]\nname = "moneta"\nversion = "1.3.0"\n'
                                         'description = "Memory substrate"\n')
    (repo / "README.md").write_text("# Moneta\n\nHuman text.\n")
    sh(repo, *GIT, "add", "-A")
    sh(repo, *GIT, "commit", "-qm", "init")
    sh(repo, *GIT, "tag", "v1.3.0")
    sh(repo, "git", "push", "-q", "origin", "main", "--tags")
    base = sh(repo, "git", "rev-parse", "HEAD")
    sh(repo, "git", "checkout", "-q", "-b", "substrate-loop/moneta-x/1")
    (repo / "src" / "moneta" / "api.py").write_text("X = 2\n")
    sh(repo, *GIT, "commit", "-qam", "loop: faster recall")
    sh(repo, "git", "checkout", "-q", "main")
    return origin, repo, base


def _plan(tmp_path, repo, base):
    branch = "substrate-loop/moneta-x/1"
    d = _run_dir(tmp_path, mission="moneta-x", target="moneta", base=base,
                 branch=branch, baseline=0.5, best=0.6, metric_kind="scorecard",
                 last_kept=sh(repo, "git", "rev-parse", branch))
    return release.plan("moneta", {"repo": str(repo), "import_name": "moneta",
                                   "release": {"branch": "main", "version": "pyproject", "package": "moneta"}}, d)


from datetime import datetime, timedelta, timezone  # noqa: E402

NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=timezone.utc)
HEADLINE = {"recall_first_try_rate": 0.8, "false_recall": 1, "rig_wired_s_small": 10.0, "recall_first_try": "4/5"}


PARTS = {"recall": {"model": {"per_run": [{}, {}, {}]}}, "utility": {}}


SYNAPSE_HEAD = "5" * 40


def tgt(repo, head, name="moneta"):
    """The "target" block harness/scorecard/run.py writes: which substrate the card imported."""
    return {"name": name, "repo": str(repo), "head": head, "import_name": name,
            "module_file": str(Path(repo) / "src" / name / "__init__.py"),
            "git_common_dir": str((Path(repo) / ".git").resolve())}


def exercised(target, calls=40, recall=12, module_file=None):
    """The record probe_recall --backend moneta leaves: calls that reached the target module."""
    return {"module": target["name"], "module_file": module_file or target["module_file"],
            "calls": calls, "calls_by_phase": {"store": calls - recall, "recall": recall},
            "distinct_functions": 7}


def card(path, at="2026-12-05T10:00:00Z", target=None, synapse_head=SYNAPSE_HEAD, ex="auto", **headline):
    """A scorecard card as harness/scorecard/run.py writes one: the SYNAPSE tree that scored
    (repo/head), the substrate it imported (target), the scorer files, fixtures and parts.
    With a target, the exercising part (recall, in these tests) records calls into it,
    unless ex says otherwise (None: no record)."""
    parts = json.loads(json.dumps(PARTS))
    if ex == "auto":
        ex = exercised(target) if target is not None else None
    if ex is not None:
        parts["recall"]["exercised"] = ex
    data = {"schema": "synapse-scorecard/v1", "split": "evolve", "model": "m",
            "repo": "C:/synapse-build/scorer", "head": synapse_head, "gpu_gate": "clear",
            "scorer": {"sha256": {"run.py": "aa"}, "fixtures": {"private": "ff"}},
            "parts": parts, "at": at, "headline": {**HEADLINE, **headline}}
    if target is not None:
        data["target"] = target
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def store_baseline(tmp_path, repo, p, at="2026-12-05T09:00:00Z", target=None, **headline):
    """What the loop does at run start (D4): score the base and record the card's sha256."""
    run_dir = tmp_path / "runs" / p["state"]["run_dir"]
    stored = run_dir / release.BASELINE_CARD
    stored.parent.mkdir(exist_ok=True)
    card(stored, at=at, target=target or tgt(repo, p["state"]["base"]), **headline)
    state = json.loads((run_dir / "state.json").read_text())
    state["baseline_card_sha256"] = release.sha256_file(stored)
    (run_dir / "state.json").write_text(json.dumps(state))
    return stored


def evidence(tmp_path, repo, p, **candidate_headline):
    """Stamp release evidence the way `loop.py evidence` does, for the plan's run:
    the stored baseline scored the run's base, the candidate card its last kept commit."""
    head = sh(repo, "git", "rev-parse", p["state"]["branch"])
    store_baseline(tmp_path, repo, p)
    cand = card(tmp_path / "cand_card.json", target=tgt(repo, head), **candidate_headline)
    return release.write_evidence(tmp_path / "runs" / p["state"]["run_dir"], head, cand,
                                  now=NOW - timedelta(hours=1), repo=repo)


def _runner(calls, releases=None, fail=None):
    """git runs for real against the bare origin; gh is a stub that remembers what it made.
    fail(cmd) -> True raises once for that command, like a dropped connection."""
    releases = set() if releases is None else releases

    def run(cmd, cwd=None, check=True):
        calls.append(cmd)
        if fail is not None and fail(cmd):
            raise release.ReleaseRefused(f"simulated failure: {' '.join(cmd[:4])}")
        if cmd[0] == "gh":
            tag = cmd[3]
            if cmd[2] == "view":
                return f"https://github.example/moneta/releases/tag/{tag}" if tag in releases else ""
            releases.add(tag)
            return f"https://github.example/moneta/releases/tag/{tag}"
        return release.default_run(cmd, cwd=cwd, check=check)
    return run


def test_execute_ships_straight_to_main(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    calls = []
    res = release.execute(p, gates_ok=lambda wt: (True, ""), evidence_path=evidence(tmp_path, repo, p),
                          runs_dir=tmp_path / "runs", run=_runner(calls), today="20261205", now=NOW)
    assert res["version"] == "1.3.1" and res["pre_tag"] == "pre-selfimprove-20261205-1"
    tags = sh(origin, "git", "tag", "--list").split()
    assert {"v1.3.0", "v1.3.1", "pre-selfimprove-20261205-1"} <= set(tags)
    assert sh(origin, "git", "rev-parse", "pre-selfimprove-20261205-1") == base  # the tag marks the old main
    log = sh(origin, "git", "log", "--format=%s", "main").splitlines()
    assert log[:2] == ["release: v1.3.1", "loop: faster recall"]  # one commit per change, then the release
    readme = sh(origin, "git", "show", "main:README.md")
    assert "Human text." in readme and "```mermaid" in readme and "1.3.1" in readme
    assert 'version = "1.3.1"' in sh(origin, "git", "show", "main:pyproject.toml")
    assert "RELEASE_NOTES.md" in sh(origin, "git", "ls-tree", "--name-only", "main")
    pushes = [c for c in calls if c[:1] == ["git"] and "push" in c]
    assert not any("--force" in c or "-f" in c or any(a.startswith("+") for a in c) for c in pushes)
    assert any(c[0] == "gh" and "--verify-tag" in c for c in calls)
    rows = (tmp_path / "runs" / "review_log.tsv").read_text(encoding="utf-8").splitlines()
    assert len(rows) == 2 and "recall_first_try_rate 0.8->0.8" in rows[1]  # header + one line per change


def test_execute_refuses_without_evidence(tmp_path, remote):
    _, repo, base = remote
    with pytest.raises(release.ReleaseRefused, match="no release evidence"):
        release.execute(_plan(tmp_path, repo, base), gates_ok=lambda wt: (True, ""), evidence_path=None,
                        runs_dir=tmp_path / "runs", run=_runner([]), today="20261205", now=NOW)


def test_execute_refuses_when_main_moved(tmp_path, remote):
    origin, repo, base = remote
    other = tmp_path / "other"
    sh(tmp_path, "git", "clone", "-q", str(origin), str(other))
    (other / "late.txt").write_text("x\n")
    sh(other, *GIT, "add", "-A")
    sh(other, *GIT, "commit", "-qm", "someone else")
    sh(other, "git", "push", "-q", "origin", "main")
    p = _plan(tmp_path, repo, base)
    with pytest.raises(release.ReleaseRefused, match="main moved"):
        release.execute(p, gates_ok=lambda wt: (True, ""), evidence_path=evidence(tmp_path, repo, p),
                        runs_dir=tmp_path / "runs", run=_runner([]), today="20261205", now=NOW)
    assert "v1.3.1" not in sh(origin, "git", "tag", "--list").split()


def test_execute_refuses_on_red_gates_before_any_push(tmp_path, remote):
    origin, repo, base = remote
    calls = []
    p = _plan(tmp_path, repo, base)
    with pytest.raises(release.ReleaseRefused, match="gates fail"):
        release.execute(p, gates_ok=lambda wt: (False, "pytest: 1 failed"),
                        evidence_path=evidence(tmp_path, repo, p), runs_dir=tmp_path / "runs",
                        run=_runner(calls), today="20261205", now=NOW)
    assert not [c for c in calls if "push" in c]
    assert sh(origin, "git", "rev-parse", "main") == base


# ---------------------------------------------------------------- caps and the synapse target

def _mission(tmp_path, **extra):
    m = {"id": "cap", "target": "moneta", "objective": "o", "focus": ["src/**"],
         "metric": {"kind": "ruff"}, **extra}
    f = tmp_path / "m.json"
    f.write_text(json.dumps(m), encoding="utf-8")
    return str(f)


def test_run_cap_defaults_to_twenty_dollars(tmp_path):
    mission, *_ = loop.load_config(_mission(tmp_path))
    assert mission["budget_usd"] == 20.0
    mission, *_ = loop.load_config(_mission(tmp_path, budget_usd=5))
    assert mission["budget_usd"] == 5.0
    mission, *_ = loop.load_config(_mission(tmp_path, reviewer_budget_usd=1.5))
    assert mission["budget_usd"] == 1.5


def test_claude_tiers_carry_per_try_caps():
    tiers = json.loads((HERE / "tiers.json").read_text())
    assert tiers["_defaults"]["run_cap_usd"] == 20.0
    for name in ("worker_opus", "worker_sonnet"):
        args = tiers[name]["extra_args"]
        assert "--max-budget-usd" in args, name
    assert tiers["worker_opus"]["model"] == "claude-opus-5-5"
    assert tiers["worker_sonnet"]["model"] == "claude-sonnet-5-5"


def test_synapse_target_freezes_its_own_measure():
    t = json.loads((HERE / "targets.json").read_text())["targets"]["synapse"]
    assert {"tests/**", "harness/**", "VERSION", "docs/**"} <= set(t["frozen"])
    assert "release" not in t and not t.get("downstream")
    assert "scorecard" in metrics.KINDS
