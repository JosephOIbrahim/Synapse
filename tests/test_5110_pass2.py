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


# -- only the files SYNAPSE wrote are called its cache -------------------------------------------

def test_another_nodes_files_are_not_called_synapses_when_ours_were_deleted(smart):
    hou, cache, _up = smart
    _explicit(hou, cache)
    for file in _cache(hou, Path(hou.folder, "geo"), "chair"):
        file.unlink()
    _put(Path(hou.folder, "geo"), "crate", data=b"z" * 7)
    said = _said(hou)
    assert "a cache SYNAPSE wrote" not in said and "not on disk any more" in said


def test_a_job_that_wrote_nothing_claims_no_files(smart):
    hou, cache, _up = smart
    _explicit(hou, cache)
    _cache(hou, Path(hou.folder, "geo"), "chair", state="CookedFail", data=None)
    _put(Path(hou.folder, "geo"), "crate", data=b"z" * 7)
    cache.parms["file"].value = "$HIP/geo/table.$F4.bgeo.sc"
    assert "a cache SYNAPSE wrote" not in _said(hou)


def test_pointing_at_other_files_is_not_called_replaced(smart):
    hou, cache, _up = smart
    _explicit(hou, cache)
    _cache(hou, Path(hou.folder, "geo"), "chair")
    _put(Path(hou.folder, "geo"), "table", data=b"z" * 7)
    cache.parms["file"].value = "$HIP/geo/table.$F4.bgeo.sc"
    said = _said(hou)
    assert "replaced" not in said and "10 of 10 frames were not written by it" in said


def test_overwritten_files_are_still_called_replaced(smart):
    hou, cache, _up = smart
    _explicit(hou, cache)
    _cache(hou, Path(hou.folder, "geo"), "chair")
    _put(Path(hou.folder, "geo"), "chair", data=b"z" * 7)
    assert "10 cache files were replaced" in _said(hou)


def test_our_files_are_found_after_their_times_change(smart):
    hou, cache, _up = smart
    for file in _cache(hou, Path(hou.folder, "geo", "shot.fall_cache", "v1"), "shot.fall_cache_v1"):
        os.utime(file, (1, 1))
    cache.parms["version"].value = 2
    said = _said(hou)
    assert "a cache SYNAPSE wrote for it (version 1, 10 files)" in said


# -- the line under a finished cache -------------------------------------------------------------

def test_a_finished_cache_whose_range_was_moved_is_not_offered_for_playback(smart):
    hou, cache, _up = smart
    _cache(hou, Path(hou.folder, "geo", "shot.fall_cache", "v1"), "shot.fall_cache_v1")
    cache.tuples["f"].values = [100.0, 104.0, 1.0]
    said = C.status(PATH, hou_module=hou)["says"]
    assert "Load from Disk" not in said and "asks for frames 100 to 104" in said


# -- found by the pass's checker: frames that were never cached ----------------------------------

def _shot(hou):
    return _cache(hou, Path(hou.folder, "geo", "shot.fall_cache", "v1"), "shot.fall_cache_v1")


def test_a_longer_range_than_the_cache_is_not_up_to_date(smart):
    hou, cache, _up = smart
    _shot(hou)
    for first, last in ((1, 240), (1, 11), (5, 15), (0, 10)):
        cache.tuples["f"].values = [float(first), float(last), 1.0]
        said = _said(hou)
        assert "Up to date" not in said, said
        assert "SYNAPSE wrote frames 1 to 10, and the node asks for frames %d to %d" % (first, last) in said


def test_a_shorter_range_inside_the_cache_is_up_to_date(smart):
    hou, cache, _up = smart
    _shot(hou)
    cache.tuples["f"].values = [3.0, 8.0, 1.0]
    assert "Up to date" in _said(hou)


def test_a_range_made_longer_while_it_caches_is_told_at_the_end(smart):
    hou, cache, _up = smart
    _start(hou)
    _put(Path(hou.folder, "geo", "shot.fall_cache", "v1"), "shot.fall_cache_v1")
    cache.tuples["f"].values = [1.0, 20.0, 1.0]
    _finish(hou)
    said = C.status(PATH, hou_module=hou)["says"]
    assert "Load from Disk" not in said and "asks for frames 1 to 20" in said


def test_frames_a_step_left_out_are_not_called_gone(smart):
    hou, cache, _up = smart
    cache.tuples["f"].values = [1.0, 9.0, 2.0]
    _start(hou)
    _put(Path(hou.folder, "geo", "shot.fall_cache", "v1"), "shot.fall_cache_v1", range(1, 10, 2))
    _finish(hou)
    C.status(PATH, hou_module=hou)
    assert "Up to date" in _said(hou)
    cache.tuples["f"].values = [1.0, 9.0, 1.0]
    said = _said(hou)
    assert "4 of 9 frames were not written by it" in said and "not on disk" not in said


def test_the_same_names_in_another_folder_are_not_called_replaced(smart):
    hou, cache, _up = smart
    _explicit(hou, cache)
    cache.parms["file"].value = "$HIP/geo/a/chair.$F4.bgeo.sc"
    _cache(hou, Path(hou.folder, "geo", "a"), "chair")
    _put(Path(hou.folder, "geo", "b"), "chair", data=b"q" * 9)
    cache.parms["file"].value = "$HIP/geo/b/chair.$F4.bgeo.sc"
    said = _said(hou)
    assert "replaced" not in said and "were not written by it" in said


def test_the_record_keeps_the_names_in_little_room():
    from synapse.sims import smart_cache as S
    names = {f: "chair_v3.%04d.bgeo.sc" % f for f in range(1, 12001)}
    kept = S.pack_names(names)
    assert len(str(kept)) < 100
    assert S.names_of({"names": kept, "files": {str(f): [1, 1] for f in names}}) == names
    for odd in ({7: "chair.bgeo.sc"}, {1: "a.1.bgeo", 2: "b.2.bgeo"}, {1: "chair_v1.bgeo.sc"},
                {f: "c.%05d.bgeo" % f for f in (9, 10, 99999, 100000)}, {}):
        kept = S.pack_names(odd)
        assert S.names_of({"names": kept, "files": {str(f): [1, 1] for f in odd}}) == odd
