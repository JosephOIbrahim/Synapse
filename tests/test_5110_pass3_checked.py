"""5.110 refinement pass 3, after its checker: a copied File Cache node. No Houdini."""
import json
from pathlib import Path

from synapse.sims import cache_control as C, smart_cache as S

from test_sim_cache import Network, Node, PATH, scene, smart  # noqa: F401 -- fixtures
from test_5110_pass2 import _put, _shot


def _copy(hou, cache, own_folder=True):
    """Copying the node: its values and, with them, its records. $OS is the new name."""
    twin = Node(hou, "Sop", "filecache::2.0", "fall_cache1", Network(hou))
    for name, parm in cache.parms.items():
        twin.parms[name].value = parm.value
    twin.tuples["f"].values = list(cache.tuples["f"].values)
    twin.wires, twin.data = cache.wires, dict(cache.data)
    if not own_folder:
        twin.parms["basename"].value = "shot.fall_cache"
    return twin


def _says(hou):
    return C.check(PATH + "1", hou_module=hou)["says"]


def test_a_copy_is_not_told_to_use_the_first_ones_files(smart):
    hou, cache, _up = smart
    _shot(hou)
    _copy(hou, cache)
    assert _says(hou) == PATH + "1: Not cached yet."


def test_a_copy_that_reads_the_same_files_is_still_judged_by_them(smart):
    hou, cache, _up = smart
    _shot(hou)
    _copy(hou, cache, own_folder=False)
    assert "Up to date" in _says(hou), _says(hou)


def test_a_renamed_node_keeps_its_cache(smart):
    hou, cache, _up = smart
    _shot(hou)
    _copy(hou, cache)
    del hou.nodes[PATH]
    assert "a cache SYNAPSE wrote for it" in _says(hou), _says(hou)


def test_another_node_under_the_old_name_does_not_take_the_cache(smart):
    hou, cache, _up = smart
    _shot(hou)
    _copy(hou, cache)
    cache.data = {}
    assert "a cache SYNAPSE wrote for it" in _says(hou), _says(hou)


def test_a_copy_saved_by_hand_is_not_judged_by_the_first_ones_record(smart):
    hou, cache, up = smart
    _shot(hou)
    _copy(hou, cache)
    _put(Path(hou.folder, "geo", "shot.fall_cache1", "v1"), "shot.fall_cache1_v1")
    assert "SYNAPSE has no record of how they were made" in _says(hou), _says(hou)
    up["value"] = 2
    assert "SYNAPSE has no record of how they were made" in _says(hou), _says(hou)


def test_a_copy_with_a_cache_of_its_own_is_judged_by_it(smart):
    hou, cache, up = smart
    _shot(hou)
    twin = _copy(hou, cache)
    files = _put(Path(hou.folder, "geo", "shot.fall_cache1", "v1"), "shot.fall_cache1_v1")
    rec = dict(json.loads(twin.data[S.USER_DATA_KEY])[-1], id="its own", node=twin.path())
    rec["folder"] = str(files[0].parent)
    rec["files"] = {str(i): S._file_stamp(str(f)) for i, f in enumerate(files, 1)}
    rec["names"] = S.pack_names({i: f.name for i, f in enumerate(files, 1)})
    S.write_record(twin, rec)
    assert "Up to date" in _says(hou), _says(hou)


def test_a_copy_in_a_moved_project_still_shares_the_files(smart):
    hou, cache, _up = smart
    _shot(hou)
    twin = _copy(hou, cache, own_folder=False)
    for node in (cache, twin):
        old = json.loads(node.data[S.USER_DATA_KEY])
        for rec in old:
            rec["folder"] = "/somewhere/else/v1"
        node.data[S.USER_DATA_KEY] = json.dumps(old)
    assert "Up to date" in _says(hou), _says(hou)
