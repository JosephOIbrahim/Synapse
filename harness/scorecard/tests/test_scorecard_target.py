"""A card that scores a substrate proves which one it imported (D1, 2026-12-07).
Pure python and git: no Ollama, no Houdini, no synapse import.

    python -m pytest harness/scorecard/tests -q
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
os.environ["SCORECARD_FIXTURES"] = "public"

import run  # noqa: E402


def sh(cwd, *args):
    return subprocess.run(list(args), cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def substrate(tmp_path):
    """A git repo with src/fakesub, committed."""
    repo = tmp_path / "Fakesub"
    (repo / "src" / "fakesub").mkdir(parents=True)
    (repo / "src" / "fakesub" / "__init__.py").write_text("X = 1\n")
    sh(repo, "git", "init", "-q")
    sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    return repo


def test_a_target_that_resolves_inside_the_repo_is_recorded(substrate, monkeypatch):
    monkeypatch.setattr(run, "TARGET_PYTHONPATH", [str(substrate / "src")])
    t = run.resolve_target("fakesub", str(substrate), "fakesub", cwd=str(HERE))
    assert t["head"] == sh(substrate, "git", "rev-parse", "HEAD")
    assert Path(t["module_file"]).is_relative_to(substrate.resolve())
    assert Path(t["git_common_dir"]) == (substrate / ".git").resolve()


def test_a_worktree_shares_its_repos_common_dir(substrate, tmp_path, monkeypatch):
    wt = tmp_path / "wt"
    sh(substrate, "git", "worktree", "add", "-q", "-b", "loop", str(wt))
    monkeypatch.setattr(run, "TARGET_PYTHONPATH", [str(wt / "src")])
    t = run.resolve_target("fakesub", str(wt), "fakesub", cwd=str(HERE))
    assert Path(t["module_file"]).is_relative_to(wt.resolve())
    assert Path(t["git_common_dir"]) == (substrate / ".git").resolve()


def test_a_target_imported_from_somewhere_else_stops_the_run(substrate, tmp_path, monkeypatch):
    elsewhere = tmp_path / "installed"
    (elsewhere / "fakesub").mkdir(parents=True)
    (elsewhere / "fakesub" / "__init__.py").write_text("X = 0\n")
    monkeypatch.setattr(run, "TARGET_PYTHONPATH", [str(elsewhere)])
    with pytest.raises(SystemExit, match="not inside"):
        run.resolve_target("fakesub", str(substrate), "fakesub", cwd=str(HERE))


def test_a_target_that_does_not_import_stops_the_run(substrate, monkeypatch):
    monkeypatch.setattr(run, "TARGET_PYTHONPATH", [str(substrate / "nowhere")])
    with pytest.raises(SystemExit, match="resolves to nothing"):
        run.resolve_target("fakesub", str(substrate), "fakesub", cwd=str(HERE))


def test_the_target_path_goes_first_for_every_probe(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "C:/somewhere/else")
    monkeypatch.setattr(run, "TARGET_PYTHONPATH", ["C:/candidate/src"])
    assert run.child_env()["PYTHONPATH"] == "C:/candidate/src"
    monkeypatch.setattr(run, "TARGET_PYTHONPATH", [])
    assert "PYTHONPATH" not in run.child_env()


def test_half_a_target_is_refused(tmp_path):
    with pytest.raises(SystemExit):
        run.main(["--split", "evolve", "--out", str(tmp_path), "--no-model", "--target-name", "moneta"])
