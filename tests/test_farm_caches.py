"""Which caches a final counts, asked of the real smart cache on its own stand-in nodes."""
from pathlib import Path

import pytest

from synapse.farm import caches
from synapse.sims import cache_control as C
from test_sim_cache import PATH, Hou, Node, _finish, _write, scene, smart  # noqa: F401 -- fixtures


@pytest.fixture()
def used(smart, monkeypatch):  # noqa: F811
    """A cached simulation that the picture reads from disk."""
    hou, cache, up = smart
    C.start(PATH, hou_module=hou)
    C.start(PATH, confirmed=True, hou_module=hou)
    _write(hou, 1, range(1, 11))
    _finish(hou)
    C.status(PATH, hou_module=hou)
    monkeypatch.setattr(Node, "cookCount", lambda self: getattr(self, "cooked", 0), raising=False)
    monkeypatch.setattr(Node, "allSubChildren", lambda self: self.kids, raising=False)
    monkeypatch.setattr(Node, "isBypassed", lambda self: False, raising=False)
    root = type("Root", (), {"allSubChildren": lambda self: list(hou.nodes.values())})()
    monkeypatch.setattr(Hou, "node", lambda self, path: root if path == "/" else self.nodes.get(path))
    cache.cooked, cache.parms["loadfromdisk"].value = 1, 1
    return hou, cache, up


def _state(hou, frames=range(1, 11)):
    (found,) = caches.read(hou, frames)
    assert found["path"] == PATH
    return found["state"], found["refused"]


def test_a_changed_scene_refuses_and_names_the_change(used):
    hou, _cache, up = used
    assert _state(hou) == ("up_to_date", False)
    up["value"] = 5
    assert _state(hou) == ("out_of_date", True)
    said = caches.refusal(caches.read(hou, [1]))
    assert PATH + ": Out of date:" in said and "a cache that does not match" in said


def test_a_lost_frame_only_counts_when_this_render_needs_it(used):
    hou, _cache, _up = used
    next(Path(hou.folder).rglob("*.0005.*")).rename(Path(hou.folder) / "away")
    assert _state(hou) == ("incomplete", True)
    assert _state(hou, [1, 2]) == ("incomplete", False)


def test_a_cache_without_a_record_is_named_not_refused(used):
    hou, cache, _up = used
    cache.setUserData(C.S.USER_DATA_KEY, "")
    assert _state(hou) == ("unknown", False)
    assert any(PATH in line and "no record" in line for line in caches.lines(caches.read(hou, [1])))


def test_no_files_at_all_is_refused(used):
    hou, cache, _up = used
    cache.setUserData(C.S.USER_DATA_KEY, "")
    for path in list(Path(hou.folder).rglob("*.bgeo.sc")):
        path.unlink()
    assert _state(hou) == ("not_cached", True)


@pytest.mark.parametrize("unused", ["not cooked", "simulates live"])
def test_a_cache_the_picture_does_not_read_is_never_asked_about(used, monkeypatch, unused):
    hou, cache, _up = used
    if unused == "not cooked":
        cache.cooked = 0
    else:
        cache.parms["loadfromdisk"].value = 0
    monkeypatch.setattr(C, "check", lambda *a, **k: pytest.fail("asked"))
    assert caches.read(hou, [1]) == [] and "none were used" in caches.lines([])[0]
