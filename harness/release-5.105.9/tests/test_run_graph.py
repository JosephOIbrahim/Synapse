"""The work graph: readiness, stop rule, drop-out rule, and checks that can fail."""
import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "run_graph_5_105_9", Path(__file__).resolve().parents[1] / "run_graph.py")
g = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(g)


def job(name, *needs, group="core", place="cloud", check="python -c pass"):
    return {"id": name, "title": name, "role": "R", "group": group, "place": place,
            "needs": list(needs), "check": check}


def test_shipped_graph_is_valid():
    assert g.load()


@pytest.mark.parametrize("jobs", [
    [job("a", "b"), job("b", "a")],
    [job("a", "missing")],
    [job("a"), job("a")],
    [job("a", check="")],
    [job("x", group="optional"), job("a", "x")],
])
def test_bad_graphs_are_refused(jobs):
    with pytest.raises(g.GraphError):
        g.validate(jobs)


def test_optional_failure_drops_its_branch_and_core_carries_on():
    jobs = g.validate([job("a"), job("x", "a", group="optional"),
                       job("y", "x", group="optional"), job("b", "a")])
    results = g.run(jobs, "cloud", {}, checker=lambda j: {"exit": int(j["id"] == "x")})
    assert g.states(jobs, results) == {"a": "passed", "x": "failed", "y": "dropped", "b": "passed"}


def test_core_failure_stops_everything_after_it():
    ran = []
    jobs = g.validate([job("a"), job("b", "a"), job("x", group="optional")])
    g.run(jobs, "cloud", {}, checker=lambda j: ran.append(j["id"]) or {"exit": 1})
    assert ran == ["a"]


def test_other_places_wait_and_the_owner_job_never_runs():
    jobs = g.validate([job("a"), job("p", "a", place="pc"), job("o", "p", place="owner", check="")])
    results = g.run(jobs, "cloud", {}, checker=lambda j: {"exit": 0})
    assert set(results) == {"a"}
    assert [j["id"] for j in g.ready(jobs, results, "pc")] == ["p"]
    results = g.run(jobs, "pc", results, checker=lambda j: {"exit": 0})
    assert g.states(jobs, results)["o"] == "waiting"


def test_checks_fail_on_exit_code_missing_value_and_missing_program():
    assert g.run_check(job("a", check='python -c "raise SystemExit(3)"'))["exit"] == 3
    assert g.run_check(job("a", check="python ${NOT_SET_509}"), {})["exit"] == 2
    assert g.run_check(job("a", check="no-such-program-509"))["exit"] == 127
    assert g.run_check(job("a"))["exit"] == 0


def test_a_run_where_every_test_was_skipped_is_not_a_pass(tmp_path):
    (tmp_path / "test_a.py").write_text("import pytest\n\ndef test_a():\n    pytest.skip('no Qt')\n",
                                        encoding="utf-8")
    check = "python -m pytest -q -p no:cacheprovider -o addopts= '%s'" % tmp_path.as_posix()
    assert g.run_check(job("a", check=check))["exit"] == 5
