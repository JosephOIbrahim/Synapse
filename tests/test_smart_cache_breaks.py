"""Breaker tests for the smart file cache. Each asserts the CORRECT behaviour; a failure is a bug."""
import os
import time
from pathlib import Path

import pytest
from synapse.sims import cache_control as C
from synapse.sims import smart_cache as S

from test_sim_cache import PATH, _finish, _write, scene  # noqa: F401
from test_smart_cache import G, Key, _files, fp, g  # noqa: F401


@pytest.fixture(autouse=True)
def _readable_source(monkeypatch):
    """test_sim_cache's Source has no HOM identity, so every fingerprint of it fails and is
    "blind". Give it one so the upstream can be read."""
    from test_sim_cache import Named, Source
    kind = Named("box", category=lambda: Named("Sop"))
    for name, fn in (("path", lambda self: "/obj/crate/box"), ("type", lambda self: kind),
                     ("parms", lambda self: []), ("inputs", lambda self: []),
                     ("isBypassed", lambda self: False)):
        monkeypatch.setattr(Source, name, fn, raising=False)


def _frames(hou, folder, version, frames, size=1000, unversioned=False):
    """Write frames as the background job would, with mtimes after 'now'."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    t = time.time()
    for i, f in enumerate(frames):
        stem = "shot.fall_cache" if unversioned else f"shot.fall_cache_v{version}"
        p = folder / f"{stem}.{f:04d}.bgeo.sc"
        p.write_bytes(b"n" * size)
        os.utime(p, (t + 1 + i, t + 1 + i))


def _v(hou, n=1):
    return Path(hou.folder, "geo", "shot.fall_cache", f"v{n}")


# 1 ---------------------------------------------------------------- precook replaces files unasked
def test_precook_never_replaces_files_without_a_question_that_says_so(scene):
    hou, cache = scene
    cache.parms["enableversion"].value = 0
    cache.tuples["f"].values = [1.0, 10.0, 1.0]
    folder = Path(hou.folder, "geo", "shot.fall_cache")
    folder.mkdir(parents=True)
    for f in range(1, 11):
        (folder / f"shot.fall_cache.{f:04d}.bgeo.sc").write_text("old")
    out = C.precook(PATH, True, hou_module=hou)       # no question was ever on screen
    assert out["state"] == "needs_yes" and hou.cooks == [], out
    assert "replace" in out["says"], out["says"]


# 2 ---------------------------------------------------------------- frame step > 1
def test_a_complete_cache_with_a_frame_step_is_up_to_date(scene):
    hou, cache = scene
    cache.tuples["f"].values = [1.0, 9.0, 2.0]
    C.start(PATH, hou_module=hou)
    C.start(PATH, True, hou_module=hou)
    _frames(hou, _v(hou), 1, [1, 3, 5, 7, 9])
    _finish(hou)
    assert C.status(PATH)["state"] == "complete"
    out = C.check(PATH, hou_module=hou)
    assert out["state"] == "up_to_date", out["says"]


# 3 ---------------------------------------------------------------- old files measured as progress
def test_old_files_being_replaced_are_not_measured(scene):
    hou, cache = scene
    cache.parms["enableversion"].value = 0
    folder = Path(hou.folder, "geo", "shot.fall_cache")
    folder.mkdir(parents=True)
    for f in range(1, 5):
        p = folder / f"shot.fall_cache.{f:04d}.bgeo.sc"
        p.write_text("old")
        os.utime(p, (1000, 1000))
    C.start(PATH, hou_module=hou)
    C.start(PATH, True, hou_module=hou)
    out = C.status(PATH)
    assert out["frames_written"] == 0
    assert out["forecast"]["frames_measured"] == 0, out["says"]


# 4 ---------------------------------------------------------------- stopped over old files
def test_stopped_rewrite_over_old_files_is_not_up_to_date(scene):
    hou, cache = scene
    cache.parms["enableversion"].value = 0
    folder = Path(hou.folder, "geo", "shot.fall_cache")
    folder.mkdir(parents=True)
    for f in range(1, 5):
        p = folder / f"shot.fall_cache.{f:04d}.bgeo.sc"
        p.write_text("old scene")
        os.utime(p, (1000, 1000))
    C.start(PATH, hou_module=hou)
    C.start(PATH, True, hou_module=hou)
    _frames(hou, folder, None, [1], unversioned=True)   # one new frame, then stop
    assert C.stop(PATH)["state"] == "stopped"
    out = C.check(PATH, hou_module=hou)
    assert out["state"] != "up_to_date" and "Up to date" not in out["says"], out["says"]


# 5 ---------------------------------------------------------------- record only if someone asks
def test_a_finished_precook_is_reused_without_asking_how_it_went(scene):
    hou, cache = scene
    cache.tuples["f"].values = [1.0, 10.0, 1.0]
    C.precook(PATH, hou_module=hou)
    C.precook(PATH, True, hou_module=hou)
    _frames(hou, _v(hou), 1, [1, 2, 3])
    _finish(hou)
    out = C.start(PATH, hou_module=hou)           # "cache the sim", no status in between
    assert out["version"] == 1 and out["frames"] == 7, out


# 6 ---------------------------------------------------------------- check after precook
def test_check_after_a_precook_does_not_deny_having_a_record(scene):
    hou, cache = scene
    cache.tuples["f"].values = [1.0, 10.0, 1.0]
    C.precook(PATH, hou_module=hou)
    C.precook(PATH, True, hou_module=hou)
    _frames(hou, _v(hou), 1, [1, 2, 3])
    _finish(hou)
    C.status(PATH)
    out = C.check(PATH, hou_module=hou)
    assert "no record" not in out["says"], out["says"]


# 7 ---------------------------------------------------------------- panel path after precook
def test_the_panel_yes_after_a_precook_is_not_asked_twice(scene):
    hou, cache = scene
    cache.tuples["f"].values = [1.0, 10.0, 1.0]
    C.precook(PATH, hou_module=hou)
    C.precook(PATH, True, hou_module=hou)
    _frames(hou, _v(hou), 1, [1, 2, 3])
    _finish(hou)
    C.status(PATH)
    q = C.run_automatic(PATH, hou_module=hou)         # prompt_drive._show
    assert q["state"] == "needs_yes"
    out = C.start(PATH, True, hou_module=hou)          # prompt_drive._cache after "yes"
    assert out["state"] == "running", (q["says"], out["says"])


# 8 ---------------------------------------------------------------- explicit paths
def test_check_finds_an_explicit_path_cache(scene):
    hou, cache = scene
    cache.parms["filemethod"].value = 1
    cache.parms["file"].value = "$HIP/out/crate.$F4.bgeo.sc"
    C.start(PATH, hou_module=hou)
    C.start(PATH, True, hou_module=hou)
    out_dir = Path(hou.folder, "out")
    out_dir.mkdir()
    for f in range(1, 5):
        (out_dir / f"crate.{f:04d}.bgeo.sc").write_bytes(b"x" * 10)
    _finish(hou)
    assert C.status(PATH)["state"] == "complete"
    out = C.check(PATH, hou_module=hou)
    assert out["state"] == "up_to_date", out["says"]


# 9 ---------------------------------------------------------------- disk warning double count
def test_disk_warning_does_not_count_bytes_already_on_disk():
    m = [{"frame": f, "seconds": 1.0, "bytes": 1_000_000, "startup": f == 1} for f in range(1, 91)]
    fc = S.forecast(m, list(range(1, 101)))
    # 90 MB are written; 10 MB remain; 50 MB are free.
    assert S.warnings(fc, free_bytes=50_000_000) == []


# 10 --------------------------------------------------------------- keyframe tangent edit
def test_a_keyframe_tangent_edit_is_a_change(g):
    class K(Key):
        s = 0.0

        def slope(self):
            return self.s

        def inSlope(self):
            return self.s

        def accel(self):
            return 1.0

        inAccel = accel

    keys = [K(1, 0.0, "bezier()"), K(30, 1.0, "bezier()")]
    g.solver.ps["gravity"].keys = keys
    before = fp(g)
    keys[0].s = 5.0                                    # drag a handle in the Animation Editor
    assert S.compare(before, fp(g))["changed"]


# 11 --------------------------------------------------------------- single-frame (static) cache
def test_a_static_cache_is_found(scene):
    hou, cache = scene
    cache.parms["timedependent"].value = 0
    C.start(PATH, hou_module=hou)
    C.start(PATH, True, hou_module=hou)
    d = _v(hou)
    d.mkdir(parents=True)
    (d / "shot.fall_cache_v1.bgeo.sc").write_bytes(b"x")
    _finish(hou)
    assert C.status(PATH)["state"] == "complete"
    out = C.check(PATH, hou_module=hou)
    assert out["state"] == "up_to_date", out["says"]


# 12 --------------------------------------------------------------- precook files replaced
def test_precook_frames_replaced_by_hand_are_not_reused(scene):
    hou, cache = scene
    cache.tuples["f"].values = [1.0, 10.0, 1.0]
    C.precook(PATH, hou_module=hou)
    C.precook(PATH, True, hou_module=hou)
    _frames(hou, _v(hou), 1, [1, 2, 3])
    _finish(hou)
    C.status(PATH)
    (_v(hou) / "shot.fall_cache_v1.0002.bgeo.sc").write_bytes(b"other" * 7)
    out = C.start(PATH, hou_module=hou)
    assert out["frames"] == 10, out["says"]


# 13 --------------------------------------------------------------- middle frame of an input sequence
def test_a_changed_middle_frame_of_an_input_sequence_is_caught(g):
    for f in range(1, 25):
        Path(g.folder, f"in.{f:04d}.bgeo").write_bytes(b"a" * 10)
    g.src.ps["geo"].value = g.folder + "/in.$F4.bgeo"
    before = fp(g)
    Path(g.folder, "in.0012.bgeo").write_bytes(b"b" * 99)
    assert S.compare(before, fp(g))["changed"]


# 14 --------------------------------------------------------------- linked nodes, read twice
def test_two_linked_nodes_read_the_same_twice(g):
    from test_smart_cache import Node, refer
    a = Node(g, "/obj/ctrl/a", "null", {"k": 1})
    b = Node(g, "/obj/ctrl/b", "null", {"k": 2})
    refer(g.src, b, "k", "rb")
    refer(g.src, a, "k", "ra")
    before = fp(g)
    assert {"/obj/ctrl/a", "/obj/ctrl/b"} <= {e["path"] for e in before["nodes"].values()}
    out = S.compare(before, fp(g))
    assert not out["changed"], out["reasons"]
    a.ps["k"].value = 5
    assert S.compare(before, fp(g))["changed"]
