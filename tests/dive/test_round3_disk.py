"""Where the walk ends: a node that leaves its input alone in the state it is in now."""
import pytest

from synapse.dive import facts, walk
from test_attack_sop import out, scripted
from test_trace_lop import EXP, end, light, put
from test_attack_lop import kind
from tracing import ask, maker, told
from why_help import ask_why, names


def says(a):
    return " ".join([x.proof for x in a.steps] + list(a.notes))


@pytest.fixture
def tint(scene):
    g = scene.geo()
    return scene.node(g, "color", "tint", scene.node(g, "box", "box1"), color=(1, 0, 0))


def saved(s, path, node):
    """The file holds exactly what the branch gives now: the hardest case, as the values agree."""
    s.cook_all()
    s.add_file(path, node.geometry()._geo.copy())


@pytest.mark.parametrize("what", ["Cd", "P"])
def test_a_file_cache_that_loads_is_where_it_comes_from(scene, tint, what):
    saved(scene, "/cache/a.bgeo.sc", tint)
    cache = scene.node(tint.parent(), "filecache", "cache", tint, file="/cache/a.bgeo.sc", loadfromdisk=1,
                       filemethod="explicit")
    a = ask(scene, out(scene, cache), what)
    assert told(a) == [("cache", "created")] and maker(a) == cache.path()
    assert a.steps[0].setting == "/obj/geo1/cache/file" and "/cache/a.bgeo.sc" in says(a)
    assert "/obj/geo1/tint is wired into" in says(a) and "won't show" in says(a)


def test_a_cache_that_builds_its_own_file_name(scene, tint):
    saved(scene, "shot_smoke", tint)
    cache = scene.node(tint.parent(), "filecache::2.0", "cache", tint, basename="shot_smoke", loadfromdisk=1)
    a = ask(scene, out(scene, cache), "Cd")
    assert maker(a) == cache.path() and a.steps[0].setting == "/obj/geo1/cache/basename"
    scene.set(cache, loadfromdisk=0)
    scene.cook_all()
    assert maker(ask(scene, scene.hou.node("/obj/geo1/OUT"), "Cd")) == tint.path()


@pytest.mark.parametrize("version", ["rbdio::2.0", "vellumio::2.0", "kinefx::characterio::2.0", "dopio"])
def test_other_caches(scene, tint, version):
    cache = scripted(scene, tint.parent(), version, "cache", tint, loadfromdisk=1, run=lambda geo, _c: None)
    a = ask(scene, out(scene, cache), "Cd")
    assert maker(a) == cache.path() and "tint" not in dict(told(a))


def test_a_bypassed_cache_lets_the_branch_through(scene, tint):
    saved(scene, "/cache/a.bgeo.sc", tint)
    cache = scene.node(tint.parent(), "filecache", "cache", tint, file="/cache/a.bgeo.sc", loadfromdisk=1,
                       filemethod="explicit")
    with scene.building():
        cache.bypass(True)
    assert maker(ask(scene, out(scene, cache), "Cd")) == tint.path()


@pytest.mark.parametrize("mode, first", [("read", "load"), ("write", "tint"), ("none", "tint"), ("auto", None)])
def test_a_file_sop_in_each_mode(scene, tint, mode, first):
    saved(scene, "/cache/a.bgeo.sc", tint)
    load = scene.node(tint.parent(), "file", "load", tint, file="/cache/a.bgeo.sc", filemode=mode)
    a = ask(scene, out(scene, load), "Cd")
    assert (maker(a) or "").rsplit("/", 1)[-1] == (first or "")
    if mode == "auto":
        assert a.state != facts.PROVEN and not told(a)


def test_a_rop_in_the_chain_lets_the_branch_through(scene, tint):
    rop = scripted(scene, tint.parent(), "rop_geometry", "write", tint, run=lambda geo, _c: None)
    assert maker(ask(scene, out(scene, rop), "Cd")) == tint.path()


def test_a_stored_copy_ends_it_even_when_it_matches(scene, tint):
    keep = scripted(scene, tint.parent(), "stash", "keep", tint, run=lambda geo, _c: None)
    a = ask(scene, out(scene, keep), "Cd")
    assert told(a) == [("keep", "opaque")] and "may have been stored from there" in says(a)
    scene.set(keep, useinputwhenempty=1)
    scene.cook_all()
    a = ask(scene, scene.hou.node("/obj/geo1/OUT"), "Cd")
    assert not told(a) and a.state != facts.PROVEN


def test_a_locked_node_ends_it_even_when_it_matches(scene, tint):
    held = scene.node(tint.parent(), "null", "held", tint)
    last = out(scene, held)
    scene.cook_all()
    with scene.building():
        held.setHardLocked(True)
    scene.cook_all()
    a = ask(scene, last, "Cd")
    assert told(a) == [("held", "opaque")] and "won't show" in says(a)


def test_a_node_that_loads_only_a_part(scene, tint):
    part = scripted(scene, tint.parent(), "vellumdrape", "part", tint, loadfromdisk=1, run=lambda geo, _c: None)
    a = ask(scene, out(scene, part), "Cd")
    assert not told(a) and a.state != facts.PROVEN


def test_a_solaris_cache(worlds):
    s = worlds
    key = light(s, "key", **{EXP: 3.0})
    cache = kind(s, "filecache", "cache", key, run=lambda a, _c: None, loadfromdisk=1, filemethod="explicit",
                 file="/cache/key.usd")
    last = end(s, cache)
    a = ask(s, last, "/lights/key exposure")
    assert told(a) == [("cache", "created")] and "/cache/key.usd" in says(a)
    assert "disk" in names(ask_why(s, key, output=last))
    s.set(cache, loadfromdisk=0)
    s.cook_all()
    assert told(ask(s, last, "/lights/key exposure")) == [("key", "created")]


def test_a_solaris_node_that_loads_a_part(worlds):
    s = worlds
    key = light(s, "key", **{EXP: 3.0})
    proxy = kind(s, "simulationproxy", "proxy", key, run=lambda a, _c: None, loadfromdisk=1)
    a = ask(s, end(s, proxy), "/lights/key exposure")
    assert told(a) == [("key", "created")]
    assert (a.state == facts.PROVEN) == (not s.world.active_layer_accumulates)
    over = kind(s, "simulationproxy", "proxy2", key, run=put("/lights/key", "inputs:exposure", 5.0), loadfromdisk=1)
    a = ask(s, end(s, over, name="END2"), "/lights/key exposure")
    assert not told(a) and a.state != facts.PROVEN


def test_what_counts_as_reading_from_disk(scene, tint):
    assert walk.disk(tint).on is False
    drape = scene.node(tint.parent(), "vellumdrape", "drape", tint, loadfromdisk=1, file="/cache/d.bgeo.sc")
    assert walk.disk(drape).on is None and walk.disk(drape).file == "/cache/d.bgeo.sc"
