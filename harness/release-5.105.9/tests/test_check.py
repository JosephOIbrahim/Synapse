"""The PC checks fail when they should."""
import importlib.util
import json
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "check_5_105_9", Path(__file__).resolve().parents[1] / "check.py")
c = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(c)


def junit(path, **tests):
    body = "".join('<testcase classname="t" name="%s">%s</testcase>'
                   % (n, "" if s == "passed" else "<%s/>" % s) for n, s in tests.items())
    path.write_text("<testsuites><testsuite>%s</testsuite></testsuites>" % body, encoding="utf-8")
    return path


def test_suite_reports_new_failures_lost_tests_and_an_empty_run(tmp_path):
    base = junit(tmp_path / "a.xml", ok="passed", known="failure", gone="passed", quiet="passed")
    now = junit(tmp_path / "b.xml", ok="error", known="failure", quiet="skipped", new="passed")
    faults = c.suite(base, now)
    assert len(faults) == 3 and not any("known" in f for f in faults)
    assert c.suite(base, base) == []
    assert c.suite(base, junit(tmp_path / "c.xml", ok="skipped"))


def test_data_needs_every_file_stamped_with_that_build_only(tmp_path, monkeypatch):
    monkeypatch.setattr(c, "REPO", tmp_path)
    monkeypatch.setattr(c, "DATA", tmp_path)
    assert len(c.data("22.0.508")) == 4
    names = ("h22.0.508_symbol_table.json", "connectivity_22.0.508.json",
             "lop_solaris_knowledge_22.0.508.json", "rag/catalog/h22.0.508/_manifest.json")
    for name in names:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(json.dumps({"houdini_version": "22.0.508"}), encoding="utf-8")
    assert c.data("22.0.508") == []
    (tmp_path / names[1]).write_text(json.dumps({"houdini_version": "22.0.400"}), encoding="utf-8")
    assert len(c.data("22.0.508")) == 1


def test_support_reads_setup_and_refuses_builds_it_does_not_name():
    assert c.support("22.0.1")


def test_files_must_exist_and_hold_something(tmp_path):
    (tmp_path / "a.png").write_bytes(b"x")
    (tmp_path / "b.png").write_bytes(b"")
    assert c.files(tmp_path, "a.png") == []
    assert len(c.files(tmp_path, "b.png", "c.png")) == 2


def test_a_capture_with_open_steps_needs_a_written_review(tmp_path):
    assert c.captured(tmp_path, "22.0.508")
    receipt = {"houdini": "22.0.508", "status": "needs_review",
               "steps": [{"name": "node_catalog", "ok": False, "problems": ["2 probe errors"]}]}
    (tmp_path / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    assert "node_catalog: 2 probe errors" in c.captured(tmp_path, "22.0.508")
    (tmp_path / "review.md").write_text("both are known", encoding="utf-8")
    assert c.captured(tmp_path, "22.0.508") == []
    assert c.captured(tmp_path, "22.0.429")
