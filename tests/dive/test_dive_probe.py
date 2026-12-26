"""The probe's control flow, against the stand-in. It measures nothing here."""
import importlib.util
import json
from pathlib import Path

import pytest

from stand_in import SYMBOLS

PATH = Path(__file__).resolve().parents[2] / "scripts/dive_probe.py"
_spec = importlib.util.spec_from_file_location("dive_probe", PATH)
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)


def run(tmp_path, *extra):
    out = tmp_path / "probe.json"
    code = probe.main(["--out", str(out), *extra])
    return code, json.loads(out.read_text()) if out.exists() else None


def test_it_answers_every_line_and_leaves_nothing_behind(scene, tmp_path):
    code, report = run(tmp_path)
    assert code == 0
    answered = {i for item in report["items"] for i in item["ids"]}
    assert answered >= set(probe.assumption_lines())
    # learning needs parts of Houdini the stand-in does not have (files, spare parameter
    # templates); those items record an error and the run goes on
    errors = {item["ids"][0]: item["seen"] for item in report["items"]
              if str(item["seen"]).startswith("error") and not item["ids"][0].startswith("L")}
    assert not errors
    assert scene.obj.children() == () and scene.stage.children() == ()
    # what the stand-in doesn't act out: grey-out rules (the catalog keeps none), the outputs a Subnet
    # Connector adds, the code of a wrangle, and the writing of files
    assert report["summary"]["differ"] == ["W04-conditionals", "T25-connector-settings", "W22-export-list",
                                           "L15-file-auto"]
    assert "compile_block" in str(report["items"][0]["seen"])
    assert set(report["summary"]) == {"match", "differ", "not measured"}


def test_the_lines_that_had_no_measurement_have_one_now():
    checked = {i for ids, _expected, _function in probe.CHECKS for i in ids}
    ours = {i for i in probe.assumption_lines() if i[0] in "ATWP"}
    assert not ours - checked and {f"L{n}" for n in range(15, 19)} <= {i[:3] for i in checked}


def test_one_failing_item_does_not_stop_the_rest(scene, tmp_path, monkeypatch):
    def boom(hou, kit):
        kit.geo()
        raise RuntimeError("no")

    monkeypatch.setattr(probe, "CHECKS", [(["X1"], "a", boom), *probe.CHECKS[:2]])
    _, report = run(tmp_path)
    assert report["items"][0]["matches"] is None and "no" in report["items"][0]["seen"]
    assert report["items"][1]["matches"] is True
    assert scene.obj.children() == ()


def test_it_refuses_another_build(scene, tmp_path, monkeypatch):
    monkeypatch.setitem(scene.hou.__dict__, "applicationVersionString", lambda: "21.0.1")
    assert run(tmp_path) == (2, None)
    assert run(tmp_path, "--any-build")[0] == 0


def test_it_says_so_when_it_runs_out_of_time(scene, tmp_path, monkeypatch):
    monkeypatch.setattr(probe, "TIME_LIMIT", -1.0)
    _, report = run(tmp_path)
    assert report["items"][0]["seen"] == "skipped: out of time"


def test_it_only_names_real_houdini_calls():
    import re
    names = set(re.findall(r"\bhou\.([A-Za-z]+)", PATH.read_text()))
    assert not {n for n in names if f"hou.{n}" not in SYMBOLS}


def test_the_script_for_the_second_houdini_is_python():
    compile(probe.CHILD, "child.py", "exec")
