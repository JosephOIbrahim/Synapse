"""5.110 refinement pass 3, after its checker: a copied File Cache node. No Houdini."""
from synapse.sims import cache_control as C

from test_sim_cache import Network, Node, PATH, scene, smart  # noqa: F401 -- fixtures
from test_5110_pass2 import _shot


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
