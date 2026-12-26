"""5.110 refinement pass 2: the reply follows from the files. Plain stand-ins, no Houdini."""
import os
from pathlib import Path

from synapse.sims import cache_control as C

from test_sim_cache import PATH, _finish, scene, smart  # noqa: F401 -- fixtures

EXPLICIT = "$HIP/geo/chair.$F4.bgeo.sc"


def _said(hou):
    return C.check(PATH, hou_module=hou)["says"]


def _start(hou):
    C.start(PATH, hou_module=hou)
    assert C.start(PATH, confirmed=True, hou_module=hou)["state"] == "running"


def _put(folder, stem, frames=range(1, 11), data=b"x" * 100):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    files = [folder / f"{stem}.{f:04d}.bgeo.sc" for f in frames]
    for file in files:
        file.write_bytes(data)
    return files


def _cache(hou, folder, stem, state="CookedSuccess", data=b"x" * 100):
    _start(hou)
    files = _put(folder, stem, data=data) if data else []
    _finish(hou, state)
    C.status(PATH, hou_module=hou)
    return files


def _named(hou, cache, name="chair_fall"):
    cache.parms["basename"].value = name
    _cache(hou, Path(hou.folder, "geo", name, "v1"), f"{name}_v1")


def _save_as(hou, name):
    old = hou.text.expandString
    hou.expand = lambda raw: old(raw.replace("$HIPNAME", name))
    hou.text.expandString = hou.expand


def _explicit(hou, cache):
    cache.parms["filemethod"].value = cache.parms["filemethod"].menu.index("explicit")
    cache.parms["file"].value = EXPLICIT


# -- a new scene name is said only when the scene name did change --------------------------------

def test_a_new_version_with_a_typed_base_name_is_not_called_a_new_scene_name(smart):
    hou, cache, _up = smart
    _named(hou, cache)
    cache.parms["version"].value = 2
    said = _said(hou)
    assert "saved under a new name" not in said and "set to version 2" in said


def test_a_new_base_folder_is_not_called_a_new_scene_name(smart):
    hou, cache, _up = smart
    _named(hou, cache)
    cache.parms["basedir"].value = "$HIP/sim"
    said = _said(hou)
    assert "saved under a new name" not in said and "HIPNAME" not in said
    assert "now points at" in said


def test_a_typed_name_changed_to_the_scene_name_is_not_a_save_as(smart):
    hou, cache, _up = smart
    _named(hou, cache)
    cache.parms["basename"].value = "$HIPNAME.$OS"
    assert "saved under a new name" not in _said(hou)


def test_a_real_save_as_is_still_said(smart):
    hou, cache, _up = smart
    _cache(hou, Path(hou.folder, "geo", "shot.fall_cache", "v1"), "shot.fall_cache_v1")
    _save_as(hou, "crate_v2")
    assert "saved under a new name" in _said(hou)


def test_a_save_as_to_a_shorter_scene_name_is_said(smart):
    hou, cache, _up = smart
    _save_as(hou, "shot2")
    _cache(hou, Path(hou.folder, "geo", "shot2.fall_cache", "v1"), "shot2.fall_cache_v1")
    _save_as(hou, "shot2")           # no change
    hou.text.expandString = lambda raw: raw.replace("$HIPNAME", "shot").replace("$HIP", hou.folder)
    hou.expand = hou.text.expandString
    assert "saved under a new name" in _said(hou)
