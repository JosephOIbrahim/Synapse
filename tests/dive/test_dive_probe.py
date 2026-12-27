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


@pytest.fixture(autouse=True)
def new_file(monkeypatch):
    """The probe runs in a scene that has no file."""
    from stand_in.scene import _HipFile
    monkeypatch.setattr(_HipFile, "isNewFile", lambda self: True)
    monkeypatch.setattr(probe, "ROCKS", 2)          # the stand-in takes minutes for the 56 of the real run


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


@pytest.mark.parametrize("why", ["has a window", "file is open", "already holds 1 nodes"])
def test_it_refuses_a_houdini_somebody_works_in(scene, tmp_path, monkeypatch, capsys, why):
    from stand_in.scene import _HipFile
    if "window" in why:
        monkeypatch.setitem(scene.hou.__dict__, "isUIAvailable", lambda: True)
    elif "open" in why:
        monkeypatch.setattr(_HipFile, "isNewFile", lambda self: False)
    else:
        scene.geo()
    before = scene.fingerprint()
    assert run(tmp_path, "--any-build") == (2, None)
    assert why in capsys.readouterr().out and scene.fingerprint() == before


def test_all_it_saves_goes_into_one_folder_that_is_gone_afterwards(scene, tmp_path, monkeypatch):
    seen = {}

    def look(hou, kit):
        seen.update(folder=probe.FOLDER[0], backups=hou.getenv("HOUDINI_BACKUP_DIR"), temp=probe.tempfile.mkdtemp())
        return "looked", probe.os.path.isdir(seen["backups"])
    scene.hou.putenv("HOUDINI_BACKUP_DIR", "/shows/backup")
    monkeypatch.setattr(probe, "CHECKS", [(["A01"], "a", look)])
    _, report = run(tmp_path)
    assert report["items"][0]["matches"] is True and report["ended"] == "finished"
    assert all(Path(seen["folder"]) in Path(seen[which]).parents for which in ("backups", "temp"))
    assert not Path(seen["folder"]).exists() and scene.hou.getenv("HOUDINI_BACKUP_DIR") == "/shows/backup"
    assert Path(seen["folder"]) not in (Path(probe.tempfile.gettempdir()), *Path(probe.tempfile.gettempdir()).parents)


HANGS = """import ctypes, importlib.util, sys, time
sys.path.insert(0, sys.argv[1])
from stand_in import Scene, World
from stand_in.scene import _HipFile
import stand_in, types
scene = Scene(World())
sys.modules["hou"] = scene.hou
_HipFile.isNewFile = lambda self: True
spec = importlib.util.spec_from_file_location("probe", sys.argv[2])
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)
probe.HARD_LIMIT, probe.LAST_RESORT = 1.0, 1.0
def hang(hou, kit):
    print("in", probe.FOLDER[0], flush=True)
    if sys.argv[4] == "holds":          # a call into C that lets no other thread run
        ctypes.PyDLL("kernel32").Sleep(60000) if sys.platform == "win32" else ctypes.PyDLL(None).sleep(60)
    probe.run_program([sys.executable, "-c", "import time; time.sleep(60)"], timeout=60)
probe.CHECKS = [(["A01"], "a", lambda hou, kit: ("seen", True)), (["A02"], "b", hang)]
probe.main(["--out", sys.argv[3]])
"""


@pytest.mark.parametrize("how", ["waits", "holds"])
def test_it_can_not_hang(tmp_path, how):
    """A process of its own: the watchdog ends the whole of it."""
    import subprocess
    import sys
    out, begun = tmp_path / "probe.json", probe.time.monotonic()
    done = subprocess.run([sys.executable, "-c", HANGS, str(Path(__file__).parent), str(PATH), str(out), how],
                          capture_output=True, text=True, timeout=50)
    assert done.returncode != 0 and probe.time.monotonic() - begun < 30, done.stderr
    report = json.loads(out.read_text())
    assert [i["matches"] for i in report["items"]] == [True, None]
    assert report["items"][1]["seen"] == "started and not finished"
    if how == "waits":
        assert done.returncode == 3 and report["ended"] == "stopped at the limit of 1 seconds"
        assert not Path(done.stdout.split("in ")[1].split()[0]).exists()
    else:
        assert report["ended"] == "still running"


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


@pytest.mark.parametrize("name", ["disabled_unused", "conditionals"])
def test_greyed_out_settings_are_looked_at_after_houdini_was_asked_to_work_them_out(scene, name):
    """Without a pane nobody has, and every answer would be the one from when the node was made."""
    from stand_in.parms import Parm
    asked = []

    class Kit(probe.Kit):
        def node(self, parent, kind, *inputs, **parms):
            node = super().node(parent, kind, *inputs, **parms)
            if kind == "color":
                node._pstate("colorr").disabled = True
                asked.append(node)
            return node

    kit = Kit(scene.hou)
    seen, _matches = getattr(probe, name)(scene.hou, kit)
    assert asked and asked[-1].parm("colorr").isDisabled() and isinstance(asked[-1].parm("colorr"), Parm)
    assert seen.get("isDisabled() answers that updateParmStates() changed", 1) == 1


def test_asking_for_the_states_is_measured_and_not_only_assumed(scene, tmp_path, monkeypatch):
    """A Houdini where the call marks the scene as changed has to come out as a difference."""
    from stand_in.node import OpNodeBase
    monkeypatch.setattr(probe, "FOLDER", [str(tmp_path)])
    look = {i: f for ids, _expected, f in probe.CHECKS for i in ids}["W29-states-asked"]
    assert look(scene.hou, probe.Kit(scene.hou))[1] is True
    asked = OpNodeBase.updateParmStates

    def marks(node):
        asked(node)
        scene._unsaved = True
    monkeypatch.setattr(OpNodeBase, "updateParmStates", marks)
    assert look(scene.hou, probe.Kit(scene.hou))[1] is False


def test_the_throwaway_save_stays_out_of_the_recent_files():
    import importlib.util
    from pathlib import Path
    from types import SimpleNamespace
    spec = importlib.util.spec_from_file_location("probe_keep", Path(__file__).resolve().parents[2] / "scripts/dive_probe.py")
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    said = []
    probe.keep(SimpleNamespace(hipFile=SimpleNamespace(save=lambda path, **more: said.append((path, more)))), "a.hip")
    probe.keep(SimpleNamespace(hipFile=SimpleNamespace(save=lambda path: said.append(path))), "b.hip")
    assert said == [("a.hip", {"save_to_recent_files": False}), "b.hip"]


def test_the_stage_line_names_the_call_that_cooked_and_who_asked(scene, tmp_path, monkeypatch):
    from stand_in.parms import Parm
    from synapse.dive import walk
    plain = Parm.keyframes

    def keyframes(self):
        if self._node._category == "Lop" and self._name == "resolutiony":
            self._node._cooks += 1
        return plain(self)
    monkeypatch.setattr(Parm, "keyframes", keyframes)
    monkeypatch.setattr(walk, "_keys_are_plain", lambda parm: True)     # as before the repair
    code, report = run(tmp_path, "--only", "W33")
    probe.ONLY[:] = []
    item, = report["items"]
    assert code == 0 and item["ids"] == ["W33-stage-asked"] and item["matches"] is False
    assert "keyframes() of resolutiony" in str(item["seen"]["cook an uncooked stage"])
    by = item["seen"]["why, about a box"]["by"][0]
    assert by["call"] == "keyframes" and by["of"].endswith("/resolutiony") and "walk.py" in str(by["asked by"])


def test_the_big_scene_is_made_in_an_empty_scene_only(scene, monkeypatch):
    assert probe.big_scene(scene.hou) == len(scene.obj.allSubChildren()) == 178
    with pytest.raises(RuntimeError, match="not new and empty"):
        probe.big_scene(scene.hou)
