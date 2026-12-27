"""A scene that was closed and opened again. SYNAPSE is only named when the file is the very one it saw being
saved, and then only on the node the record was made for."""
import os
import shutil

import pytest

from synapse.touched import back, capture, ledger, read, record

from .made import NOW, opened, saved

KEY = "/stage/key"
WARM = "xn__inputsintensity_i0a"
WITHOUT = "saved without SYNAPSE running, or it is an autosave"


@pytest.fixture
def shot(scene, run, tmp_path):
    """A shot on disk with one light that SYNAPSE set, saved with SYNAPSE there."""
    scene.hip_path = str(tmp_path / "shot.hip")
    scene.node("/stage", "light::2.0", "key")
    assert run("set_parm", node=KEY, parm=WARM, value=2.0).success
    saved(scene)
    return tmp_path / "shot.hip"


def ask(scene, path=KEY):
    return read.who(scene.hou.node(path), WARM, scene.hou, NOW)


def left(scene):
    plan = back.plan(scene.hou, None, back.ALL, NOW)
    return [i.path for i in plan.items], " ".join(why for _, why in plan.left)


def twin(scene, name, of=KEY):
    """Alt-drag: a copy has the values and the record, and an id of its own."""
    node = scene.hou.node(of)
    with scene.building():
        new = scene.node("/stage", "light::2.0", name)
        new.parm(WARM).set(node.parm(WARM).eval())
        new.setUserData(record.KEY, node.userData(record.KEY))
    return new


def refuses(scene, reason, path=KEY):
    answer = ask(scene, path)
    assert answer.verdict == read.CANNOT_TELL and reason in answer.says
    items, why = left(scene)
    assert path not in items and reason in why


def test_saved_and_opened_again(scene, shot):
    opened(scene)
    assert ask(scene).verdict == read.SYNAPSE_HOLDS and left(scene)[0] == [KEY]
    with scene.building():
        scene.hou.node(KEY).setName("sun")
    assert ask(scene, "/stage/sun").verdict == read.SYNAPSE_HOLDS
    saved(scene)
    opened(scene)
    assert ask(scene, "/stage/sun").verdict == read.SYNAPSE_HOLDS and left(scene)[0] == ["/stage/sun"]


def test_a_copy_that_took_the_name_before_the_save(scene, shot):
    twin(scene, "key1")
    with scene.building():
        scene.hou.node(KEY).destroy()
        scene.hou.node("/stage/key1").setName("key")
    saved(scene)
    for _ in range(2):
        opened(scene)
        refuses(scene, "copy of that node")
        saved(scene)


def test_a_copy_that_took_the_name_after_opening(scene, shot):
    opened(scene)
    twin(scene, "key1")
    with scene.building():
        scene.hou.node(KEY).destroy()
        scene.hou.node("/stage/key1").setName("key")
    refuses(scene, "copy of that node")


def test_two_nodes_that_swap_names(scene, run, shot):
    scene.node("/stage", "light::2.0", "rim")
    assert run("set_parm", node="/stage/rim", parm=WARM, value=7.0).success
    copy = twin(scene, "fill")
    with scene.building():
        key, rim = scene.hou.node(KEY), scene.hou.node("/stage/rim")
        key.setName("x"), rim.setName("key"), copy.setName("rim"), key.setName("fill")
    saved(scene)
    opened(scene)
    assert "to 7" in ask(scene, KEY).says and "to 2" in ask(scene, "/stage/fill").says
    assert ask(scene, "/stage/rim").verdict == read.CANNOT_TELL
    assert sorted(left(scene)[0]) == ["/stage/fill", KEY]


def test_a_save_without_synapse_after_a_logged_one(scene, shot):
    saved(scene, synapse=False)
    opened(scene)
    refuses(scene, WITHOUT)
    saved(scene)                    # with SYNAPSE there again, which proves nothing about before
    opened(scene)
    assert ask(scene).verdict == read.CANNOT_TELL and not left(scene)[0]


def test_an_edit_after_that_is_known(scene, run, shot):
    saved(scene, synapse=False)
    opened(scene)
    assert run("set_parm", node=KEY, parm=WARM, value=9.0).success
    assert ask(scene).verdict == read.SYNAPSE_HOLDS
    saved(scene)
    opened(scene)
    assert ask(scene).verdict == read.SYNAPSE_HOLDS
    [item] = back.plan(scene.hou, None, back.ALL, NOW).items
    assert len(item.ids) == 1       # to the value it had before that edit, not before the unknown save


@pytest.mark.parametrize("how", ["save as", "copied", "renamed"])
def test_the_same_file_under_another_name(scene, shot, how):
    new = shot.with_name("shot_v002.hip")
    if how == "save as":
        saved(scene, new)
    else:
        (shutil.copy if how == "copied" else os.replace)(shot, new)
    opened(scene, new)
    assert ask(scene).verdict == read.SYNAPSE_HOLDS and left(scene)[0] == [KEY]


def test_save_as_leaves_the_first_file_as_it_was(scene, shot):
    saved(scene, shot.with_name("shot_v002.hip"))
    opened(scene, shot)
    assert ask(scene).verdict == read.SYNAPSE_HOLDS


@pytest.mark.parametrize("told", [True, False])
def test_an_autosave_opened_in_place_of_the_file(scene, shot, told):
    """Whether or not Houdini tells of an autosave, the scene's own file didn't change, so nothing is logged."""
    kinds, tell = scene.hou.hipFileEventType, scene.hou.hipFile._tell
    before = ledger.lines(record.scene(scene.hou)["id"], "saved")
    auto = shot.with_name("shot_bak.hip")
    if told:
        tell(kinds.BeforeSave)
    auto.write_text("what the autosave wrote")
    if told:
        tell(kinds.AfterSave)
    assert ledger.lines(record.scene(scene.hou)["id"], "saved") == before
    opened(scene, auto)
    refuses(scene, WITHOUT)


def test_a_backup_is_the_file_that_was_saved_then(scene, run, shot):
    """Houdini's numbered backups are the file as it was before the next save, so byte for byte a logged one."""
    backup = shot.with_name("shot_bak1.hip")
    shutil.copy(shot, backup)
    held = dict(scene.hou.node(KEY)._user)
    assert run("set_parm", node=KEY, parm=WARM, value=9.0).success
    saved(scene)
    with scene.building():
        scene.hou.node(KEY).parm(WARM).set(2.0)
        scene.hou.node(KEY)._user.update(held)
    opened(scene, backup)
    assert ask(scene).verdict == read.SYNAPSE_HOLDS and "to 2" in ask(scene).says


def test_synapse_that_starts_after_the_scene(scene, shot):
    scene._unsaved = False
    opened(scene, early=False)
    assert ask(scene).verdict == read.SYNAPSE_HOLDS
    scene._unsaved = True           # nodes may have been copied and renamed by now
    opened(scene, early=False)
    refuses(scene, "opened before SYNAPSE started")


def test_a_file_that_is_gone_or_unreadable(scene, shot):
    os.remove(shot)
    opened(scene)
    refuses(scene, WITHOUT)


def test_a_new_scene_forgets_the_last_one(scene, shot):
    opened(scene)
    assert capture._homes
    scene.new_file = True
    with scene.building():
        scene.root._user.clear()
    scene.hou.hipFile._tell(scene.hou.hipFileEventType.AfterClear)
    assert not capture._homes


def test_a_scene_synapse_never_changed_is_not_logged(scene, tmp_path):
    scene.hip_path = str(tmp_path / "quiet.hip")
    capture.watch(scene.hou)
    saved(scene)
    assert not ledger.folder().exists() or not list(ledger.folder().glob("*.jsonl"))


def test_a_very_big_scene_goes_by_its_size_time_and_ends(shot, monkeypatch, tmp_path):
    monkeypatch.setattr(ledger, "MOST_READ", 10)
    big = tmp_path / "big.hip"
    big.write_bytes(b"a" * (3 << 20))
    first = ledger.fingerprint(str(big))
    assert first and first == ledger.fingerprint(str(big))
    was = os.stat(big).st_mtime_ns
    os.utime(big, ns=(was, was + 10**9))
    assert ledger.fingerprint(str(big)) != first
    assert ledger.fingerprint(str(tmp_path / "none.hip")) == ""
