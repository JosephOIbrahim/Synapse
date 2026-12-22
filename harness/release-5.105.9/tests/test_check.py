"""The PC checks fail when they should."""
import importlib.util
import json
from pathlib import Path

import pytest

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
    faults = c.compare(base, now)
    assert len(faults) == 3 and not any("known" in f for f in faults)
    assert c.compare(base, base) == []
    assert c.compare(base, junit(tmp_path / "c.xml", ok="skipped"))
    assert "not named after this commit" in c.suite(base, base)[0]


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


def test_live_never_falls_back_to_another_houdini(tmp_path):
    """The pinned one has no pytest. That is a failure, not a reason to look elsewhere."""
    fake = tmp_path / "hython"
    fake.write_text('#!/bin/sh\n[ "$1" = -c ] && echo "BUILD 22.0.508" && exit 0\nexit 1\n', encoding="utf-8")
    fake.chmod(0o755)
    if c.os.name == "nt":
        pytest.skip("uses a shell script as a stand-in")
    assert c.live(str(fake), "22.0.508", tmp_path / "r.xml") == ["the test run wrote no report (exit 1)"]
    assert c.live(str(fake), "22.0.429", tmp_path / "r.xml") == ["that hython is not 22.0.429"]
