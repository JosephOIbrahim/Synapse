"""5.110 refinement pass 3: the cache reply against the files the node asks for. No Houdini."""
from pathlib import Path

from synapse.sims import cache_control as C

from test_sim_cache import PATH, _finish, scene, smart  # noqa: F401 -- fixtures
from test_5110_pass2 import _cache, _explicit, _put, _said, _shot, _start


def _folder(hou):
    return Path(hou.folder, "geo", "shot.fall_cache", "v1")


def _off(cache, name="timedependent"):
    cache.parms[name].value = 0


def test_numbered_frames_are_not_the_one_file_a_static_node_asks_for(smart):
    hou, cache, _up = smart
    _shot(hou)
    _off(cache)
    said = _said(hou)
    assert "Up to date" not in said and "other file names" in said, said


def test_a_static_cache_after_a_range_cache_in_one_folder_is_up_to_date(smart):
    hou, cache, _up = smart
    _off(cache, "enableversion")
    folder = Path(hou.folder, "geo", "shot.fall_cache")
    _cache(hou, folder, "shot.fall_cache")
    _off(cache)
    _start(hou)
    (folder / "shot.fall_cache.bgeo.sc").write_bytes(b"s" * 50)
    _finish(hou)
    C.status(PATH, hou_module=hou)
    assert "Up to date" in _said(hou), _said(hou)


def test_a_static_cache_of_a_dotted_base_name_is_still_found(smart):
    hou, cache, _up = smart
    cache.parms["basename"].value = "crate.01"
    _off(cache)
    _start(hou)
    folder = Path(hou.folder, "geo", "crate.01", "v1")
    folder.mkdir(parents=True)
    (folder / "crate.01_v1.bgeo.sc").write_bytes(b"s" * 50)
    _finish(hou)
    C.status(PATH, hou_module=hou)
    assert "Up to date" in _said(hou), _said(hou)


def test_a_replaced_file_the_node_no_longer_asks_for_does_not_matter(smart):
    hou, cache, _up = smart
    files = _shot(hou)
    files[0].write_bytes(b"y" * 7)
    cache.tuples["f"].values = [3.0, 8.0, 1.0]
    assert "Up to date" in _said(hou), _said(hou)
    cache.tuples["f"].values = [1.0, 8.0, 1.0]
    assert "1 cache file was replaced" in _said(hou)


def test_an_explicit_path_on_a_frame_never_cached_is_not_called_moved(smart):
    hou, cache, _up = smart
    _explicit(hou, cache)
    cache.parms["trange"].value = cache.parms["trange"].menu.index("off")
    _start(hou)
    _put(Path(hou.folder, "geo"), "chair", frames=(7,))
    _finish(hou)
    C.status(PATH, hou_module=hou)
    hou.now = 30
    said = _said(hou)
    assert "point the node there" not in said, said
    assert "wrote frame 7, and the node asks for frame 30" in said


def test_an_explicit_range_moved_apart_is_not_called_moved(smart):
    hou, cache, _up = smart
    _explicit(hou, cache)
    _cache(hou, Path(hou.folder, "geo"), "chair")
    cache.tuples["f"].values = [100.0, 104.0, 1.0]
    said = _said(hou)
    assert "point the node there" not in said and "asks for frames 100 to 104" in said, said
    cache.parms["file"].value = "$HIP/geo/table.$F4.bgeo.sc"     # a real move is still told
    assert "a cache SYNAPSE wrote" in _said(hou)
