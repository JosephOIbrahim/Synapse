"""Marks: their file beside the scene, and the two calls on the stand-in Houdini."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent / "dive"))
pytest.importorskip("numpy")
import shot_scenes  # noqa: E402, F401 -- skips these tests where there is no real USD

from shot_scenes import scene as usd_scene  # noqa: E402
from stand_in import Scene, World  # noqa: E402

from synapse.server import shot_marks, shot_read  # noqa: E402
from synapse.shot import compare, mark, mark_file, source  # noqa: E402

EXPOSURE = "xn__inputsexposure_vya"


@pytest.fixture
def shot(monkeypatch, tmp_path):
    made = Scene(World()).install(monkeypatch)
    made.set_frame(12)
    made.hip_path = (tmp_path / "shot_v011.hip").as_posix()
    cam = made.node("/stage", "camera", "cam", primpath="/cam")
    made.key = made.node("/stage", "light", "key", cam, primpath="/lights/key", **{EXPOSURE: 1.5})
    made.render = made.node("/stage", "usdrender_rop", "render", made.node("/stage", "null", "OUT", made.key))
    made.cook_all()
    return made


def files(shot):
    folder = mark_file.folder(shot.hip_path)
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def expose(shot, value):
    shot.set(shot.key, **{EXPOSURE: value})
    shot.cook_all()


def quiet(shot, call, *args, **more):
    """The call changes nothing in the scene and cooks nothing."""
    before = shot.fingerprint()
    with shot.read_only():
        answer = call(shot.hou, *args, **more)
    assert shot.fingerprint() == before
    return answer


def test_mark_then_ask_across_a_save_as(shot, tmp_path):
    made = quiet(shot, shot_read.mark, "v012")
    assert (made.finished, made.why, made.node, made.frame) == (True, "", shot.render.path(), 12)
    assert files(shot) == ["v012.json"] and Path(made.file).exists()
    same = quiet(shot, shot_read.compare, "V012")
    assert same.finished and same.changes == () and same.name == "v012" and same.why == ""
    shot.hip_path = (tmp_path / "shot_v012.hip").as_posix()
    expose(shot, .5)
    told = quiet(shot, shot_read.compare)
    assert [(c.kind, c.path, c.setting, c.before, c.after) for c in told.changes] == [("value", "/lights/key", "exposure", 1.5, .5)]
    assert (told.name, told.names, told.finished, told.marked_frame, told.frame) == ("v012", ("v012",), True, 12, 12)
    assert told.source == "/stage/OUT" and told.marked and told.not_compared


def test_no_mark_yet(shot):
    told = quiet(shot, shot_read.compare)
    assert told.why == "no mark" and not told.finished and told.names == ()


def test_an_existing_name_is_kept_unless_told_otherwise(shot):
    first = shot_read.mark(shot.hou, "v012")
    kept = Path(first.file).read_bytes()
    expose(shot, .5)
    again = shot_read.mark(shot.hou, " V012 ")
    assert not again.finished and "already" in again.why and "shot_v011.hip" in again.why
    assert (again.more["scene"], again.more["other_shot"]) == ("shot_v011.hip", False)
    assert Path(first.file).read_bytes() == kept
    third = shot_read.mark(shot.hou, "v012", replace=True)
    assert third.finished and third.replaced and files(shot) == ["v012.json"]
    assert shot_read.compare(shot.hou).changes == ()


def test_the_newest_mark_of_this_shot_and_never_another_shots(shot, tmp_path, monkeypatch):
    clock = iter(range(1_700_000_000, 1_700_001_000))        # Windows has no local time close to 1970
    monkeypatch.setattr(mark_file.time, "time", lambda: float(next(clock)))
    shot_read.mark(shot.hou, "first")
    shot_read.mark(shot.hou, "second")
    shot.hip_path = (tmp_path / "other_v001.hip").as_posix()
    told = shot_read.compare(shot.hou)
    assert told.why and "Pick one" in told.why and told.names == ("second", "first") and not told.finished
    shot_read.mark(shot.hou, "third")
    shot.hip_path = (tmp_path / "shot_v013_lookdev.hip").as_posix()
    assert shot_read.compare(shot.hou).name == "second"
    assert shot_read.compare(shot.hou, "third").name == "third"
    missing = shot_read.compare(shot.hou, "fourth")
    assert "fourth" in missing.why and missing.names == ("third", "second", "first")


def test_an_unsaved_scene_says_so(shot, monkeypatch):
    monkeypatch.setattr(type(shot.hou.hipFile), "isNewFile", lambda self: True)
    assert "Save the scene" in shot_read.mark(shot.hou, "v012").why and files(shot) == []
    assert shot_read.compare(shot.hou).why == "no mark"


def test_a_nameless_mark_is_refused(shot):
    assert shot_read.mark(shot.hou, "  ").why and files(shot) == []


def test_nothing_cooks_without_a_yes(shot):
    shot_read.mark(shot.hou, "v012")
    shot.set(shot.key, **{EXPOSURE: 3.0})
    made, told = quiet(shot, shot_read.mark, "v013"), quiet(shot, shot_read.compare)
    assert made.would_cook == told.would_cook == ("/stage/OUT",) and not made.finished and not told.finished
    assert files(shot) == ["v012.json"]
    assert len(shot_read.compare(shot.hou, cook=True).changes) == 1


def test_with_several_render_nodes_the_marked_one_is_compared(shot):
    shot_read.mark(shot.hou, "v012", shot.render.path())
    shot.node("/stage", "usdrender_rop", "other", shot.key)
    shot.cook_all()
    assert len(shot_read.mark(shot.hou, "v013").choose) == 2 and files(shot) == ["v012.json"]
    told = shot_read.compare(shot.hou)
    assert told.node == shot.render.path() and told.finished and not told.choose


def test_a_stopped_read_writes_nothing(shot):
    made = shot_read.mark(shot.hou, "v012", stopped=lambda: True)
    assert made.stopped and not made.finished and made.why and files(shot) == []
    shot_read.mark(shot.hou, "v012")
    told = shot_read.compare(shot.hou, stopped=lambda: True)
    assert told.stopped and not told.finished and not told.changes and told.why


def test_a_shot_that_isnt_all_loaded_is_not_marked(shot, monkeypatch, tmp_path):
    from pxr import Usd, UsdGeom
    part = Usd.Stage.CreateNew(str(tmp_path / "part.usda"))
    part.SetDefaultPrim(UsdGeom.Mesh.Define(part, "/part").GetPrim())
    part.GetRootLayer().Save()
    stage = usd_scene()
    stage.DefinePrim("/set/part").GetPayloads().AddPayload(str(tmp_path / "part.usda"))
    stage.Unload()
    monkeypatch.setattr(source, "stage", lambda *_, **__: (stage, ""))
    made = shot_read.mark(shot.hou, "v012")
    assert "/set/part" in made.why and not made.finished and files(shot) == []


def test_a_broken_write_leaves_the_old_mark(shot, monkeypatch):
    first = shot_read.mark(shot.hou, "v012")
    kept = Path(first.file).read_bytes()

    def full(*_):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(mark_file.os, "fsync", full)
    made = shot_read.mark(shot.hou, "v012", replace=True)
    assert not made.finished and not made.replaced and "No space" in made.why
    assert Path(first.file).read_bytes() == kept and files(shot) == ["v012.json"]


def test_a_mark_is_not_held_against_another_frame(shot, monkeypatch):
    shot_read.mark(shot.hou, "v012")
    shot.set_frame(13)
    monkeypatch.setattr(source, "stage", lambda *_: pytest.fail("cooked"))
    told = quiet(shot, shot_read.compare, cook=True)
    assert told.why == ("The mark v012 was made at frame 12 and the scene stands at frame 13, "
                        "so go to frame 12 and ask again.")
    assert (told.finished, told.changes, told.marked_frame, told.frame, told.would_cook) == (False, (), 12, 13, ())


def test_a_frame_that_is_off_by_float_noise_is_the_same(shot):
    made = shot_read.mark(shot.hou, "v012")
    rewrite(made.file, frame=12.000001)
    assert shot_read.compare(shot.hou).finished


def test_a_render_node_that_left_the_marked_frame_says_so(shot):
    shot_read.mark(shot.hou, "v012")
    shot.set(shot.render, trange=1, f=(100, 110, 1))
    shot.cook_all()
    told = shot_read.compare(shot.hou, cook=True)
    assert "reads the shot at frame 100" in told.why and "frame range" in told.why and not told.changes


def test_a_name_taken_by_another_shot(shot, tmp_path):
    shot_read.mark(shot.hou, "v012")
    assert shot_marks.free_name(shot.hou, "v012") == "v012"             # this shot's own
    assert shot_marks.free_name(shot.hou, "first") == "first"           # nobody's
    shot.hip_path = (tmp_path / "sh020_v012.hip").as_posix()
    again = shot_read.mark(shot.hou, "v012")
    assert (again.more["scene"], again.more["other_shot"]) == ("shot_v011.hip", True)
    assert shot_marks.free_name(shot.hou, "v012") == "sh020_v012"
    assert shot_read.mark(shot.hou, "sh020_v012").finished
    assert shot_marks.free_name(shot.hou, "v012") == "sh020_v012"       # its own by now
    shot.hip_path = (tmp_path / "shot_v020.hip").as_posix()
    shot_read.mark(shot.hou, "sh030_v001")                              # a name that says one shot, made in another
    shot.hip_path = (tmp_path / "sh030_v001.hip").as_posix()
    assert shot_marks.free_name(shot.hou, "v012") == "sh030_v001_2"


def test_free_name_never_raises(shot, monkeypatch):
    monkeypatch.setattr(mark_file, "heads", lambda *_: 1 / 0)
    assert shot_marks.free_name(shot.hou, "v012") == "v012"


def test_a_mark_of_the_older_form_is_refused_in_words(shot):
    made = shot_read.mark(shot.hou, "v012")
    rewrite(made.file, version=1)
    told = shot_read.compare(shot.hou)
    assert "older SYNAPSE" in told.why and "again" in told.why and not told.finished


def rewrite(file, **head):
    kept = json.loads(Path(file).read_text(encoding="utf-8"))
    kept["head"].update(head)
    Path(file).write_text(json.dumps(kept, indent=1), encoding="utf-8")


def test_a_newer_version_is_refused_in_words(shot):
    made = shot_read.mark(shot.hou, "v012")
    rewrite(made.file)
    assert shot_read.compare(shot.hou).finished                 # another tool's line breaks do no harm
    rewrite(made.file, version=mark_file.VERSION + 1)
    told = shot_read.compare(shot.hou)
    assert "newer SYNAPSE" in told.why and not told.finished and told.names == ("v012",)


def test_a_damaged_file_is_named(shot):
    made = shot_read.mark(shot.hou, "v012")
    Path(made.file).write_text(Path(made.file).read_text(encoding="utf-8")[:-40], encoding="utf-8")
    assert "v012.json" in shot_read.compare(shot.hou).why
    Path(made.file).write_text("{", encoding="utf-8")
    assert "v012.json" in shot_read.compare(shot.hou).why and "v012.json" in shot_read.compare(shot.hou, "v012").why
    assert not shot_read.mark(shot.hou, "v012").finished        # and it isn't written over unasked


def test_another_camera_on_the_render_node_counts(shot):
    shot_read.mark(shot.hou, "v012")
    shot.set(shot.render, override_camera="/lights/key")
    shot.cook_all()
    told = shot_read.compare(shot.hou)
    assert [(c.path, c.setting, c.before, c.after) for c in told.changes] == [(shot.render.path(), "camera", None, "/lights/key")]


@pytest.mark.parametrize("name", ["v012", "Key light / take 2", "CON", "..", "vor dem Umbau äöü", "x" * 300, "a:b", "a?b"])
def test_any_name_makes_a_file_and_comes_back(tmp_path, name):
    scene = str(tmp_path / "shot.hip")
    look = mark.read(usd_scene(), 1)
    head = mark_file.write(scene, name, look)
    assert head.file.parent == mark_file.folder(scene) and len(head.file.name) < 90
    found, broken = mark_file.heads(scene)
    assert [h.name for h in found] == [name] and not broken
    back, why = mark_file.load(found[0])
    assert not why and (back.prims, back.shaders, back.finished) == (look.prims, look.shaders, True)
    assert compare.compare(back, look).finished


def test_likes_in_names_stay_apart():
    names = ["a b", "a_b", "a/b", "a?b", "ä", "ö", "con", "con.x"]
    assert len({mark_file.file_name(n) for n in names}) == len(names)


@pytest.mark.parametrize("one, two, same", [
    ("shot_v011.hip", "shot_v012.hiplc", True), ("shot_v011.hip", "shot_v012_light.hip", True), ("sh010.hip", "sh020.hip", False),
    ("sh_010_v001.hip", "sh_020_v001.hip", False), ("sh_v2_010_v001.hip", "sh_v2_020_v001.hip", False), ("dev1.hip", "dev2.hip", False),
    ("v011.hip", "v012.hip", True)])
def test_which_scenes_are_one_shot(one, two, same):
    assert (mark_file.shot(one) == mark_file.shot(two)) is same


def test_a_scene_that_raises_is_put_into_words(shot, monkeypatch):
    def broken(*_):
        raise RuntimeError("x")
    monkeypatch.setattr(source, "find", broken)
    assert shot_read.mark(shot.hou, "v012").why and files(shot) == []


@pytest.mark.skipif(os.name == "nt" or not hasattr(os, "geteuid"), reason="a file in the folder's place")
def test_a_place_that_cant_be_written(shot, tmp_path):
    (tmp_path / mark_file.FOLDER).write_text("in the way")
    assert "could not be written" in shot_read.mark(shot.hou, "v012").why


def test_a_switched_off_part_with_a_payload_is_no_hindrance(tmp_path):
    stage = usd_scene()
    prim = stage.DefinePrim("/set/pruned")
    prim.GetPayloads().AddPayload(str(tmp_path / "part.usda"))
    prim.SetActive(False)
    look = mark.read(stage, 1)
    assert look.finished and not look.unread
