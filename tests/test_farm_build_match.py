"""A render install must be the qualified build, and so must the scene."""
import types

import pytest

from synapse.farm import backend as module
from synapse.farm.backend import NativeTopsBackend
from synapse.farm.models import canonical_plan
from synapse.farm.package import QUALIFIED_BUILD, scene_build

OTHER_BUILD = "22.0.1"  # never the qualified one, whichever that is


@pytest.fixture
def install(monkeypatch, tmp_path):
    hfs = tmp_path / "Houdini custom"
    for name in ("bin/hython.exe", "bin/houdini.exe", "bin/husk.exe", "python313/python.exe",
                 "houdini/python3.13libs/pdgjob/topcook.py"):
        (hfs / name).parent.mkdir(parents=True, exist_ok=True)
        (hfs / name).write_bytes(b"x")
    monkeypatch.setattr(module, "_WINDOWS", True)
    return hfs


def _profiles(hfs):
    result = NativeTopsBackend(hfs).capabilities()
    return result, [p for p in result["profiles"] if p["id"] != "hqueue"]


@pytest.mark.parametrize("found", [OTHER_BUILD, None])
def test_files_alone_do_not_make_an_install_available(monkeypatch, install, found):
    monkeypatch.setattr(module, "_file_version", lambda path: found)
    result, profiles = _profiles(install)
    assert not any(p["available"] for p in profiles)
    assert all(QUALIFIED_BUILD in p["reason"] for p in profiles)
    assert all((found or "could not be read") in p["reason"] for p in profiles)
    assert result["installed_build"] == found


def test_qualified_install_is_available(monkeypatch, install):
    monkeypatch.setattr(module, "_file_version", lambda path: QUALIFIED_BUILD)
    assert all(p["available"] for p in _profiles(install)[1])


def test_folder_name_is_only_a_fallback(monkeypatch, tmp_path):
    hfs = tmp_path / "Houdini 22.0.400"
    monkeypatch.setattr(module, "_file_version", lambda path: None)
    assert module.install_build(hfs) == "22.0.400"
    monkeypatch.setattr(module, "_file_version", lambda path: "22.0.508")
    assert module.install_build(hfs) == "22.0.508"


def _scene(path, build):
    path.write_bytes(b"0707070.variables\0set -g _HIP_SAVEVERSION = '" + build.encode() + b"'\n")
    return path


def test_scene_build_is_read_from_the_saved_file(tmp_path):
    assert scene_build(_scene(tmp_path / "a.hip", "22.0.508")) == "22.0.508"
    (tmp_path / "b.hip").write_bytes(b"no version here")
    assert scene_build(tmp_path / "b.hip") is None
    assert scene_build(tmp_path / "missing.hip") is None


def test_scene_from_another_build_never_reaches_a_worker(monkeypatch, tmp_path):
    source = _scene(tmp_path / "shot.hip", OTHER_BUILD)
    plan = canonical_plan({"request_id": "build", "source_hip": str(source), "source_node": "/stage/OUT",
                           "frames": [1], "output_root": str(tmp_path / "out")})
    backend = NativeTopsBackend(tmp_path)
    monkeypatch.setattr(backend, "capabilities", lambda: {"profiles": [{"available": True}]})
    monkeypatch.setattr(module.subprocess, "Popen", lambda *a, **k: pytest.fail("must not launch"))
    result = backend.prepare(plan, tmp_path / "job")
    assert result["state"] == "failed"
    assert OTHER_BUILD in result["note"] and QUALIFIED_BUILD in result["note"]


def test_handler_uses_the_session_build_when_the_file_does_not_say(monkeypatch, tmp_path):
    from synapse.server import handlers_farm
    source = tmp_path / "shot.hip"
    source.write_bytes(b"unreadable")
    monkeypatch.setattr(handlers_farm, "_inspect_saved_source", lambda: {
        "source_hip": str(source), "unsaved": False, "houdini_build": OTHER_BUILD})
    monkeypatch.setattr(handlers_farm, "_service", lambda **k: types.SimpleNamespace(prepare=lambda p: "prepared"))
    handler = handlers_farm.FarmHandlerMixin()
    with pytest.raises(ValueError, match=OTHER_BUILD):
        handler._handle_farm_prepare({"source_hip": str(source)})
    _scene(source, QUALIFIED_BUILD)  # the file's own word wins
    assert handler._handle_farm_prepare({"source_hip": str(source), "width": 640, "height": 360, "samples": 16}) == "prepared"
