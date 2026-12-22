"""Turning a build off must not turn a feature off without anyone saying so."""
import importlib.util
import json
from pathlib import Path

import pytest

HERE = Path(__file__).resolve()


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


c = load("check_5_105_9", HERE.parents[1] / "check.py")
farm = load("probe_render_farm_5_105_9", HERE.parents[3] / "scripts/live_probes/probe_render_farm.py")


@pytest.fixture
def tree(monkeypatch, tmp_path):
    builds = {"farm": "22.0.400", "lookdev": "22.0.400"}
    monkeypatch.setattr(c, "NOTES", tmp_path / "notes.md")
    monkeypatch.setattr(c, "_native_hosts", lambda: {"22.0.508"})
    monkeypatch.setattr(c, "_constant", lambda path, name: ("22.0.508", "22.0.429")
                        if name == "TESTED_BUILDS" else builds["farm" if "farm" in path else "lookdev"])
    return builds


def test_a_feature_left_on_a_dropped_build_is_named(tree):
    assert [f.split(" works")[0] for f in c.support("22.0.508", "22.0.429")] == [
        "Render Farm", "Copernicus lookdev"]


def test_it_passes_once_qualified_or_listed_as_off(tree):
    tree["farm"] = "22.0.508"
    c.NOTES.write_text("- Off in this release: Copernicus lookdev\n", encoding="utf-8")
    assert c.support("22.0.508", "22.0.429") == []


@pytest.mark.parametrize("status, faults", [("ok", 0), ("skipped", 1), ("fail", 1)])
def test_native_needs_the_doctor_to_have_seen_it_running(tree, tmp_path, status, faults):
    (tmp_path / "r.json").write_text(json.dumps({"houdini": "22.0.508", "status": "PASS"}), encoding="utf-8")
    (tmp_path / "houdini-doctor.json").write_text(json.dumps(
        {"checks": [{"name": "moneta_native", "status": status}]}), encoding="utf-8")
    assert len(c.native(tmp_path / "r.json", "22.0.508")) == faults


def test_the_tops_alarm_is_accepted_only_for_the_allowed_files(monkeypatch):
    class Done:
        returncode, stdout = 0, c.TOPS + "wedge.py\n"
    monkeypatch.setenv("SYNAPSE_RELEASE_BASE", "abc")
    monkeypatch.setattr(c, "_git", lambda *a: Done)
    assert c._tops_exception() == {c.TOPS_ALARM}
    Done.stdout += c.TOPS + "cook.py\n"
    assert c._tops_exception() == set()
    monkeypatch.delenv("SYNAPSE_RELEASE_BASE")
    assert c._tops_exception() == set()


def test_a_replaced_test_counts_only_while_its_successor_passes(monkeypatch):
    old, new = next(iter(c.REPLACED.items()))
    runs = {"base": {old: "passed"}, "good": {new: "passed"}, "bad": {new: "skipped", "x": "passed"}}
    monkeypatch.setattr(c, "outcomes", runs.get)
    assert c.compare("base", "good") == []
    assert c.compare("base", "bad") == ["passed before, now gone: " + old]


class Service:
    """Plays the states a real job goes through."""

    def __init__(self, *states):
        self.states, self.cancelled = list(states), False

    def job(self, state):
        return {"state": state, "digest": "d", "verified": state == "complete", "verified_frames": [1],
                "outputs": [{"frame": 1, "path": "a.exr"}]}

    def prepare(self, payload):
        return self.job("preparing")

    def submit(self, request_id, digest):
        assert digest == "d"

    def refresh(self, request_id):
        return self.job(self.states.pop(0) if len(self.states) > 1 else self.states[0])

    def cancel(self, request_id):
        self.cancelled = True


def go(service, brightness=1.0, **options):
    return farm.run_job(service, "s.hip", "/stage/out", "f", "local", [1], pause=0,
                        brightness=lambda path: brightness, **options)[0]


def test_farm_probe_tells_a_good_job_from_a_bad_one():
    assert go(Service("preparing", "prepared", "running", "complete")) == []
    assert "black" in go(Service("prepared", "complete"), brightness=0.0)[0]
    assert "failed" in go(Service("prepared", "failed"))[0]
    assert "not prepared" in go(Service("failed"))[0]
    assert go(Service("prepared", "cancelled"), cancel=True) == []
    assert "complete instead of cancelled" in go(Service("prepared", "complete"), cancel=True)[0]


def test_farm_probe_stops_a_render_it_gave_up_on():
    service = Service("prepared", "running")
    assert "running instead of complete" in go(service, seconds=0.01)[0]
    assert service.cancelled
