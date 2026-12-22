"""The pre-push run is GitHub's own: same commands, same Pythons, nothing extra."""
import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("yaml")
HERE = Path(__file__).resolve()
SPEC = importlib.util.spec_from_file_location("ci_run_5_105_9", HERE.parents[1] / "ci_run.py")
ci = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ci)
TEXT = (ci.REPO / ci.WORKFLOW).read_text(encoding="utf-8")


def test_every_test_step_of_the_workflow_is_run():
    versions, steps, left_out = ci.plan(TEXT)
    assert versions == ["3.11", "3.14"]
    assert steps[0][0][:2] == ["pip", "install"]
    assert steps[1][0] == ["python", "-m", "pytest", "tests/", "-m", "not needs_houdini", "-v", "-rs", "--tb=short"]
    in_file = [line for line in TEXT.splitlines()
               if "run: python -m pytest" in line and not line.lstrip().startswith("#")]
    assert sum("pytest" in argv for argv, _ in steps) == len(in_file)
    assert steps[-1][1] == {"SYNAPSE_MEMORY_BACKEND": "moneta"}
    assert left_out == ["Install Moneta backend (zero-dep, pxr-free; when key is configured)"]


def test_a_workflow_without_tests_is_refused():
    with pytest.raises(ValueError):
        ci.plan("jobs: {test: {strategy: {matrix: {python-version: ['3.11']}}, steps: [{run: pip install x}]}}")


def test_settings_of_this_machine_do_not_leak_in(monkeypatch, tmp_path):
    monkeypatch.setenv("SYNAPSE_MEMORY_BACKEND", "moneta")
    monkeypatch.setenv("PYTEST_ADDOPTS", "-n 4")
    env = ci.clean_environment(tmp_path)
    assert "SYNAPSE_MEMORY_BACKEND" not in env and "PYTEST_ADDOPTS" not in env
    assert env["HOME"] == str(tmp_path)


def test_other_pythons_are_refused(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ci, "_version", lambda python: python)
    assert ci.main([str(tmp_path), "3.11", "3.13"]) == 1
    assert "3.14" in capsys.readouterr().out


def test_a_copy_with_cut_off_history_is_refused(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ci, "_version", lambda python: python)
    monkeypatch.setattr(ci, "_git", lambda *args: "true")
    assert ci.main([str(tmp_path / "logs"), "3.11", "3.14"]) == 1
    assert "unshallow" in capsys.readouterr().out and not (tmp_path / "logs").exists()


def test_push_waits_for_it():
    import json
    jobs = {j["id"]: j for j in json.loads((HERE.parents[1] / "graph.json").read_text(encoding="utf-8"))["nodes"]}
    assert jobs["push"]["needs"] == ["ci"] and jobs["ci"]["group"] == "core"
