"""The overnight render end to end: the real service, controller and worker on a fake Houdini.

What this can't show is Houdini's own behaviour; docs in the hand-over list those checks.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import sys
import time

import pytest

pytest.importorskip("pxr")
pytest.importorskip("numpy")
if os.name == "nt":
    pytest.skip("the fake installation is made of shell scripts", allow_module_level=True)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from synapse.farm import backend as backend_module, native_driver, package
from synapse.farm.backend import NativeTopsBackend
from synapse.farm.models import FarmError
from synapse.farm.service import FarmService

GB = 1024 ** 3
SCENE = '''#usda 1.0
(
    renderSettingsPrimPath = "/Render/settings"
    upAxis = "Y"
)
def Camera "cam" {{}}
def Scope "Render" {{
    def RenderSettings "settings" {{
        rel camera = </cam>
        rel products = </Render/product>
        int2 resolution = (64, 64)
    }}
    def RenderProduct "product" {{
        token productName = "scene.exr"
    }}
}}
def Xform "set" (kind = "group") {{
    {extra}
    def Sphere "ball" {{}}
}}
'''
BOX = '''def Xform "tree" (kind = "component"; prepend apiSchemas = ["GeomModelAPI"]) {
        uniform token model:drawMode = "bounds"
        def Sphere "leaves" {}
    }'''


class Farm:
    def __init__(self, tmp_path, monkeypatch):
        self.tmp = tmp_path
        self.hfs = tmp_path / "Houdini 22.0.508"
        for name in ("bin/hython.exe", "python313/python.exe"):
            path = self.hfs / name
            path.parent.mkdir(parents=True)
            path.write_text('#!/bin/sh\n[ "$1" = --pdg ] && shift\nFARM_FAKE_HOME="{}" PYTHONPATH="{}" exec "{}" "$@"\n'.format(
                self.hfs, ROOT / "tests/farm_fakes", sys.executable))
            path.chmod(0o755)
        (self.hfs / "bin/husk.exe").touch()
        libs = self.hfs / "houdini/python3.13libs/pdgjob"
        libs.mkdir(parents=True)
        (libs / "topcook.py").touch()
        monkeypatch.setattr(backend_module, "_WINDOWS", True)
        monkeypatch.setattr(package, "memory", lambda: (100 * GB, 128 * GB))
        self.service = FarmService(tmp_path / "journal", NativeTopsBackend(self.hfs))

    def control(self, **asked):
        (self.hfs / "control.json").write_text(json.dumps(asked))

    def cooks(self):
        path = self.hfs / "cooks.log"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []

    def scene(self, extra="", **facts):
        usd = self.tmp / "scene.usda"
        usd.write_text(SCENE.format(extra=extra))
        hip = self.tmp / "shot.hiplc"
        hip.write_text(json.dumps({"usd": str(usd), **facts}))
        return hip

    def settle(self, name, *until, seconds=40):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            record = self.service.refresh(name)
            if record["state"] in (until or ("prepared", "complete", "incomplete", "failed", "cancelled")):
                return record
            time.sleep(0.1)
        raise AssertionError(record)

    def prepare(self, name="night", frames="1-8", extra="", facts=None, **plan):
        self.service.prepare({"request_id": name, "source_hip": str(self.scene(extra, **(facts or {}))),
                              "source_node": "/stage/OUT", "frames": frames, "output_root": str(self.tmp / "out"),
                              "width": 64, "height": 64, **plan})
        return self.settle(name)

    def submit(self, record, attempt=None):
        return self.service.submit(record["request_id"], record["digest"], attempt)

    def pictures(self, record):
        return sorted(p.name for p in (Path(record["job_dir"]) / "outputs").glob("*"))


@pytest.fixture
def farm(tmp_path, monkeypatch):
    return Farm(tmp_path, monkeypatch)


def wait_for(check, seconds=30):
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end
        time.sleep(0.05)


def test_one_bad_frame_costs_one_frame_and_only_it_renders_again(farm):
    ready = farm.prepare()
    assert ready["state"] == "prepared", ready["note"]
    farm.control(fail=[5])
    farm.submit(ready)
    night = farm.settle("night")
    assert night["state"] == "incomplete" and night["verified"] is False
    assert night["verified_frames"] == [1, 2, 3, 4, 6, 7, 8]
    report = night["metadata"]["report"]
    assert (report["failed"], report["missing"], report["stop"]) == ([5], [], "finished")
    assert "7 of 8 frames are finished and checked." in night["metadata"]["report_text"]
    assert Path(night["metadata"]["report_file"]).read_text().startswith("FINAL RENDER")
    assert farm.pictures(night) == ["beauty.{:07d}.exr".format(f) for f in (1, 2, 3, 4, 6, 7, 8)]
    kept = {o["frame"]: o["sha256"] for o in night["outputs"]}

    assert [c["frame"] for c in farm.cooks()] == list(range(1, 9))
    assert farm.submit(night)["state"] == "incomplete"  # the first yes can't start a second run
    farm.control()
    farm.submit(night, attempt=2)
    farm.submit(night, attempt=2)  # nor can the second yes start a third
    done = farm.settle("night")
    assert done["state"] == "complete" and done["verified"] is True
    assert [c["frame"] for c in farm.cooks()][8:] == [5]
    assert {o["frame"]: o["sha256"] for o in done["outputs"] if o["frame"] != 5} == kept
    assert not any(c["overlap"] or c["existed"] for c in farm.cooks())


def test_a_picture_that_does_not_check_out_is_set_aside_not_kept(farm):
    ready = farm.prepare(frames="1-3")
    farm.control(wrong_size=[2])
    farm.submit(ready)
    night = farm.settle("night")
    assert night["verified_frames"] == [1, 3]
    assert "resolution" in night["metadata"]["report"]["notes"]["2"]
    assert len(list((Path(night["job_dir"]) / "set_aside").glob("*/beauty.0000002.exr"))) == 1


def test_a_picture_set_aside_never_replaces_another(tmp_path):
    from synapse.farm import native_driver
    for text in ("before the render", "the one that failed", "a third"):
        (tmp_path / "beauty.0000002.exr").write_text(text)
        native_driver._set_aside(tmp_path, tmp_path / "beauty.0000002.exr", "token")
    assert {p.read_text() for p in (tmp_path / "set_aside/token").iterdir()} == {"before the render", "the one that failed", "a third"}


def test_the_report_follows_the_files_after_the_render(farm):
    ready = farm.prepare(frames="1-3")
    farm.control(fail=[3])
    farm.submit(ready)
    night = farm.settle("night")
    (Path(night["job_dir"]) / "outputs/beauty.0000001.exr").unlink()
    morning = farm.service.refresh("night")
    assert morning["verified_frames"] == [2] and morning["metadata"]["report"]["missing"] == [1]
    assert "1 of 3 frames" in Path(morning["metadata"]["report_file"]).read_text()
    farm.control()
    before = len(farm.cooks())
    farm.submit(morning, attempt=2)
    assert farm.settle("night")["state"] == "complete"
    assert [c["frame"] for c in farm.cooks()][before:] == [1, 3]


def test_a_picture_deleted_before_anyone_looked_only_costs_itself(farm):
    ready = farm.prepare(frames="1-2")
    farm.submit(ready)
    job = Path(ready["job_dir"])
    wait_for(lambda: (job / "REPORT.txt").is_file() and
             any(p.parent.joinpath("status.json").is_file() for p in job.glob("native/*/render-started.json")))
    (job / "outputs/beauty.0000002.exr").unlink()
    assert farm.service.refresh("night")["verified_frames"] == [1]


def test_a_power_cut_keeps_what_was_finished(farm):
    ready = farm.prepare(frames="1-4")
    farm.control(slow={"3": 60})
    farm.submit(ready)
    job = Path(ready["job_dir"])
    wait_for(lambda: len(list(job.glob("native/*/frames/*.json"))) == 2 and len(farm.cooks()) == 3)
    supervisor = farm.service.get_job("night")["metadata"]["supervisor"]["pid"]
    worker = next(int(p.name) for p in Path("/proc").iterdir() if p.name.isdigit() and
                  _parent(p) == supervisor)
    os.kill(supervisor, signal.SIGKILL)
    os.killpg(worker, signal.SIGKILL)
    farm.service = FarmService(farm.tmp / "journal", NativeTopsBackend(farm.hfs))  # Houdini restarted too
    morning = farm.settle("night", "incomplete")
    assert morning["verified_frames"] == [1, 2]
    report = morning["metadata"]["report"]
    assert report["stop"] == "interrupted" and report["other_files"] == ["beauty.0000003.exr"]
    farm.control()
    farm.submit(morning, attempt=2)
    assert farm.settle("night")["state"] == "complete"
    assert [c["frame"] for c in farm.cooks()] == [1, 2, 3, 3, 4]


def _parent(folder):
    try:
        return int((folder / "stat").read_text().rsplit(")", 1)[1].split()[1])
    except (OSError, ValueError, IndexError):
        return None


def _supervise_here(farm, monkeypatch, ready, seconds=60):
    """The real controller in this process, so its readings can be set."""
    operation = Path(ready["job_dir"]) / "native" / "here"
    operation.mkdir()
    monkeypatch.setenv("PATH", os.environ["PATH"])
    package.atomic_json(operation / "config.json", {
        "phase": "render", "plan": ready["plan"], "token": "here", "job_dir": ready["job_dir"], "hfs": str(farm.hfs),
        "timeout_seconds": seconds, "attempt": 1, "manifest_digest": ready["metadata"]["package_digest"]})
    assert native_driver.supervise(operation / "config.json") == 0
    return package.read_json(operation / "status.json")


def test_the_time_limit_keeps_finished_frames(farm, monkeypatch):
    ready = farm.prepare(frames="1-4", time_limit_minutes=1)
    farm.control(slow={"3": 60})
    status = _supervise_here(farm, monkeypatch, ready, seconds=4)
    assert (status["state"], status["verified_frames"]) == ("incomplete", [1, 2])
    assert status["metadata"]["report"]["stop"] == "time"


@pytest.mark.parametrize("stop", ["memory", "drive_full", "disk"])
def test_running_out_of_room_stops_the_render_and_says_so(farm, monkeypatch, stop):
    ready = farm.prepare(frames="1-3", disk_limit_gb=1)
    farm.control(slow={"2": 60})
    job = Path(ready["job_dir"])
    started = lambda: len(farm.cooks()) == 2
    if stop == "memory":
        monkeypatch.setattr(package, "memory", lambda: ((17 if started() else 90) * GB, 128 * GB))
    elif stop == "drive_full":
        monkeypatch.setattr(native_driver.shutil, "disk_usage",
                            lambda path: type("U", (), {"free": (5 if started() else 90) * GB})())
    else:
        monkeypatch.setattr(package, "folder_bytes", lambda path: GB if started() else 1000)
    status = _supervise_here(farm, monkeypatch, ready)
    assert (status["state"], status["verified_frames"]) == ("incomplete", [1])
    assert status["metadata"]["report"]["stop"] == stop
    assert job.joinpath("REPORT.txt").is_file()


def test_only_one_render_runs_and_the_second_yes_is_not_used_up(farm):
    first, second = farm.prepare("first", "1-2"), farm.prepare("second", "1")
    farm.control(slow={"2": 3})
    farm.submit(first)
    waiting = farm.submit(second)
    assert waiting["state"] == "prepared" and "first" in waiting["not_started"]
    assert farm.service.get_job("second")["submission_attempted"] is False
    farm.settle("first", "complete")
    assert farm.submit(second)["state"] == "rendering"
    assert farm.settle("second")["state"] == "complete"


def test_a_render_does_not_start_on_a_full_computer(farm, monkeypatch):
    ready = farm.prepare(frames="1")
    monkeypatch.setattr(package, "memory", lambda: (20 * GB, 128 * GB))
    refused = farm.submit(ready)
    assert refused["state"] == "prepared" and "memory" in refused["note"]
    assert farm.cooks() == []


def test_cancelling_reports_the_frames_that_stay_on_disk(farm):
    ready = farm.prepare(frames="1-3")
    farm.control(slow={"2": 60})
    farm.submit(ready)
    wait_for(lambda: len(farm.cooks()) == 2)
    farm.service.cancel("night")
    record = farm.settle("night", "cancelled")
    assert record["metadata"]["report"]["done"] == [1]
    with pytest.raises(FarmError):
        farm.submit(record, attempt=2)


@pytest.mark.parametrize("extra, facts, named", [
    (BOX, {}, "/set/tree (drawn as a box)"),
    ("", {"mask": ["/set", "/cam", "/Render"]}, "only part of the scene"),
])
def test_a_final_with_stand_ins_is_never_prepared(farm, extra, facts, named):
    refused = farm.prepare(frames="1", extra=extra, facts=facts)
    assert refused["state"] == "failed" and named in refused["note"]
    with pytest.raises(FarmError):
        farm.submit(refused)
    assert farm.cooks() == []


def test_a_preview_may_hold_them_and_says_so_everywhere(farm):
    ready = farm.prepare(frames="1", extra=BOX, purpose="preview")
    assert ready["metadata"]["stand_ins"] == [{"path": "/set/tree", "why": "drawn as a box"}]
    farm.submit(ready)
    done = farm.settle("night")
    assert done["state"] == "complete" and farm.pictures(done) == ["PREVIEW.0000001.exr"]
    text = done["metadata"]["report_text"]
    assert text.startswith("PREVIEW RENDER, not a final") and "/set/tree (drawn as a box)" in text


OLD = {"state": "out_of_date", "says": "/obj/sand/cache: Out of date: /obj/sand/solver substeps 2 is now 4."}


@pytest.mark.parametrize("told, refused", [
    (OLD, True),
    ({"state": "moved", "says": "/obj/sand/cache: The files are under another name."}, True),
    ({"state": "not_cached", "says": "/obj/sand/cache: Not cached yet."}, True),
    ({"state": "incomplete", "says": "/obj/sand/cache: Frame 2 is missing.", "missing": [2]}, True),
    ({"state": "incomplete", "says": "/obj/sand/cache: Frame 90 is missing.", "missing": [90]}, False),
    ({"state": "unknown", "says": "/obj/sand/cache: 3 files are there, but SYNAPSE has no record."}, False),
    ({**OLD, "used": 0}, False),   # in the scene, but not in this picture
    ({**OLD, "loads": 0}, False),  # simulates live, so its files aren't read
    ({}, False),
])
def test_a_final_with_an_outdated_cache_is_never_prepared(farm, told, refused):
    ready = farm.prepare(frames="1-3", facts={"caches": {"/obj/sand/cache": told}})
    if refused:
        assert ready["state"] == "failed" and "/obj/sand/cache: " + told["says"].split(": ", 1)[1] in ready["note"]
        assert "Cache again, save the scene" in ready["note"]
        with pytest.raises(FarmError):
            farm.submit(ready)
        assert farm.cooks() == []
        return
    assert ready["state"] == "prepared", ready["note"]
    listed = {c["path"]: c["state"] for c in ready["metadata"]["caches"]}
    if told.get("used", 1) and told.get("loads", 1):
        assert listed == {"/obj/sand/cache": told.get("state", "up_to_date")}
    else:
        assert listed == {} and "none were used" in ready["metadata"]["cache_text"]
    named = told.get("says", "")
    assert (named in ready["metadata"]["cache_text"]) == bool(listed) or not named


def test_a_preview_may_use_an_outdated_cache_and_the_report_names_it(farm):
    ready = farm.prepare(frames="1", purpose="preview", facts={"caches": {"/obj/sand/cache": OLD, "/obj/sand/dust": {}}})
    farm.submit(ready)
    text = farm.settle("night", "complete")["metadata"]["report_text"]
    assert "1 of 2 matches the scene" in text and OLD["says"] in text and "/obj/sand/dust" not in text


def test_a_long_night_cut_off_halfway_resumes_without_redoing_a_good_frame(farm):
    ready = farm.prepare(frames="1-120")
    farm.control(slow={"61": 120})
    farm.submit(ready)
    job = Path(ready["job_dir"])
    wait_for(lambda: len(farm.cooks()) == 61, 240)
    supervisor = farm.service.get_job("night")["metadata"]["supervisor"]["pid"]
    worker = next(int(p.name) for p in Path("/proc").iterdir() if p.name.isdigit() and _parent(p) == supervisor)
    os.kill(supervisor, signal.SIGKILL)
    os.killpg(worker, signal.SIGKILL)
    farm.service = FarmService(farm.tmp / "journal", NativeTopsBackend(farm.hfs))
    morning = farm.settle("night", "incomplete")
    assert morning["verified_frames"] == list(range(1, 61)) == _good_on_disk(job, morning)
    assert "60 of 120 frames" in (job / "REPORT.txt").read_text()
    stamps = {p.name: p.stat().st_mtime_ns for p in (job / "outputs").glob("*") if p.name < "beauty.0000061"}
    farm.control()
    farm.submit(morning, attempt=2)
    done = farm.settle("night", "complete", seconds=240)
    assert [c["frame"] for c in farm.cooks()] == [*range(1, 62), *range(61, 121)]
    assert {n: (job / "outputs" / n).stat().st_mtime_ns for n in stamps} == stamps
    assert done["verified_frames"] == list(range(1, 121)) == _good_on_disk(job, done)
    assert "120 of 120 frames" in (job / "REPORT.txt").read_text()


def _good_on_disk(job, record):
    """The frames whose file has the checksum the record gives, read here and not by the farm."""
    import hashlib
    told = {o["frame"]: o["sha256"] for o in record["outputs"]}
    return sorted(f for f, digest in told.items() if hashlib.sha256(
        (job / "outputs" / "beauty.{:07d}.exr".format(f)).read_bytes()).hexdigest() == digest)


def test_a_running_render_counts_what_is_written_and_what_is_checked(farm):
    """The window said "0 of 20 frames verified" with frames on disk."""
    from synapse.farm import report
    record = farm.prepare("counts", "1-4")
    plan, job = record["plan"], Path(record["job_dir"])
    manifest = json.loads((job / "package.json").read_text())
    assert report.progress(job, plan, manifest) == {"written": 0, "checked": 0, "total": 4}
    for output in manifest["outputs"][:3]:
        path = job / output["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"picture")
    operation = job / "native" / ("a" * 32)
    (operation / "frames").mkdir(parents=True)
    for frame, size in ((1, 7), (2, 99)):                   # 2 changed after it was checked
        report.write_frame(operation, plan, frame, state="done", sha256="b" * 64, size=size)
    assert report.progress(job, plan, manifest) == {"written": 3, "checked": 1, "total": 4}
    meta = NativeTopsBackend._with_progress(plan, job, {"native_phase": "render"})
    assert meta["progress"]["written"] == 3
    assert NativeTopsBackend._with_progress(plan, job / "gone", {})["progress"] is None      # unknown, never "0 written"
