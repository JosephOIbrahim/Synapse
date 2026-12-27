"""Another scene merged in. Houdini puts that scene's stamp in place of this one's (measured in 22.0.508), so
the scene, the node and the log can agree about the wrong scene."""
import json

import pytest

from synapse.touched import back, capture, ledger, read, record
from stand_in import Scene
from tests.touched.made import NOW, changed, opened, saved, step

KEY = "/stage/key"
WARM = "xn__inputsexposure_vya"


def placed(scene):
    """What the recorder leaves behind after an edit."""
    here = record.scene(scene.hou)["id"]
    log, count = ledger.extent(here)
    with scene.building():
        record.tally(scene.hou, log, count)
    ledger.place(scene.hip_path, here, count)


def another_day(scene, monkeypatch):
    """Houdini was closed and the scene is opened again, by a SYNAPSE that wasn't there for what came before."""
    monkeypatch.setattr(capture, "RUN", record.new_id())
    monkeypatch.setattr(capture, "_trusted", ())
    for key in scene._session_ids:
        scene._session_ids[key] += 5000


def other_scene(monkeypatch, name="key", stamped=True, path="/proj/other/other.hip"):
    """A scene of its own, with one light that SYNAPSE set there. The scene under test stays the installed one."""
    other = Scene()
    other.hip_path = path
    light = other.node("/stage", "light::2.0", name)
    if stamped:
        changed(other, light, {WARM: 7.0}, run="another day")
        placed(other)
    return other


def ask(scene, path, name=WARM):
    return read.who(scene.hou.node(path), name, scene.hou, NOW)


@pytest.fixture
def light(scene):
    return scene.node("/stage", "light::2.0", "key")


def recorded(scene, light, value=3.0):
    changed(scene, light, {WARM: value})
    placed(scene)


@pytest.mark.parametrize("noticed", [True, False])
def test_a_recorded_scene_merged_into_a_recorded_one(scene, light, monkeypatch, noticed):
    recorded(scene, light)
    mine, other = record.scene(scene.hou)["id"], other_scene(monkeypatch, "rim")
    free = scene.node("/stage", "light::2.0", "fill")
    if noticed:
        capture.watch(scene.hou)
    scene.hou.hipFile.merge(other)
    assert (record.scene(scene.hou)["id"] == mine) is noticed
    came = ask(scene, "/stage/rim")
    assert came.verdict == (read.UNCHECKED_RECORD if noticed else read.CANNOT_TELL)
    assert not came.says.startswith("SYNAPSE") and ("another scene" in came.says)
    stayed = ask(scene, KEY)
    assert stayed.verdict == (read.SYNAPSE_HOLDS if noticed else read.UNCHECKED_RECORD)
    nothing = ask(scene, free.path())
    assert nothing.verdict == read.NOT_RECORDED_WITH_CAVEAT and "another scene was merged into this one" in nothing.says


@pytest.mark.parametrize("noticed", [True, False])
def test_the_same_name_in_both(scene, light, monkeypatch, noticed):
    """The node that came in gets another name, and this scene's own keeps the path that both logs know."""
    recorded(scene, light)
    if noticed:
        capture.watch(scene.hou)
    scene.hou.hipFile.merge(other_scene(monkeypatch))
    assert "to 7" not in ask(scene, KEY).says
    assert ask(scene, "/stage/key1").verdict in (read.CANNOT_TELL, read.UNCHECKED_RECORD)


def test_a_recorded_scene_merged_into_one_without_records(scene, light, monkeypatch):
    capture.watch(scene.hou)
    other = other_scene(monkeypatch, "rim")
    theirs = record.scene(other.hou)["id"]
    scene.hou.hipFile.merge(other)
    assert record.scene(scene.hou)["id"] != theirs
    assert ask(scene, "/stage/rim").verdict == read.UNCHECKED_RECORD
    assert ask(scene, KEY).verdict == read.NOT_RECORDED_WITH_CAVEAT


def test_a_scene_without_records_merged_into_a_recorded_one(scene, light, monkeypatch):
    recorded(scene, light)
    capture.watch(scene.hou)
    scene.hou.hipFile.merge(other_scene(monkeypatch, "rim", stamped=False))
    assert ask(scene, KEY).verdict == read.SYNAPSE_HOLDS
    assert ask(scene, "/stage/rim").verdict == read.NOT_RECORDED_WITH_CAVEAT


def test_two_scenes_without_records_get_no_stamp(scene, light, monkeypatch):
    capture.watch(scene.hou)
    scene.hou.hipFile.merge(other_scene(monkeypatch, "rim", stamped=False))
    assert record.scene(scene.hou) is None


def test_an_edit_after_an_unnoticed_merge_goes_in_no_other_scenes_log(scene, run, light, monkeypatch):
    recorded(scene, light)
    other = other_scene(monkeypatch, "rim")
    theirs = record.scene(other.hou)["id"]
    before = len(ledger.lines(theirs))
    scene.hou.hipFile.merge(other)
    fill = scene.node("/stage", "light::2.0", "fill")
    assert run("set_parm", node=fill.path(), parm=WARM, value=2.0).success
    assert len(ledger.lines(theirs)) == before and record.scene(scene.hou)["id"] != theirs
    assert ask(scene, fill.path()).verdict == read.SYNAPSE_HOLDS
    assert ask(scene, "/stage/rim").verdict == read.UNCHECKED_RECORD
    assert ask(scene, KEY).verdict == read.UNCHECKED_RECORD


@pytest.mark.parametrize("noticed", [True, False])
def test_take_back_leaves_what_came_in(scene, light, monkeypatch, noticed):
    recorded(scene, light)
    if noticed:
        capture.watch(scene.hou)
    scene.hou.hipFile.merge(other_scene(monkeypatch, "rim"))
    scene.hou.nodeBySessionId = lambda n: next((x for x in scene._all_nodes() if x.sessionId() == n), None)
    for window in back.WINDOWS:
        plan = back.plan(scene.hou, None, window, NOW)
        assert [i.path for i in plan.items] == ([KEY] if noticed else [])
    assert "/stage/rim/" + WARM in dict(plan.left)


def test_the_mark_of_a_merge_outlives_the_next_edit_and_keeps_what_the_log_said(scene, run, light, monkeypatch):
    recorded(scene, light)
    logs = record.scene(scene.hou)["logs"]
    capture.watch(scene.hou)
    scene.hou.hipFile.merge(other_scene(monkeypatch, "rim"))
    assert record.scene(scene.hou)["logs"] == logs
    assert run("set_parm", node=KEY, parm=WARM, value=2.0).success
    assert record.scene(scene.hou)["merged"] is True


def older_version(scene, monkeypatch, work):
    """A "Save As" copy of ``scene`` in which SYNAPSE then set a light of its own."""
    other = Scene()
    other.hip_path = "/proj/shot/scene_v002.hip"
    with other.building():
        for node in scene.stage.children():
            other.bring_in(node, other.stage)
        other.root._user.update(scene.root._user)
    rim = other.node("/stage", "light::2.0", "rim")
    if work:
        changed(other, rim, {WARM: 7.0}, run="another day")
        placed(other)
    return other


@pytest.mark.parametrize("noticed", [True, False])
@pytest.mark.parametrize("work", [True, False])
def test_another_version_of_the_same_scene(scene, light, monkeypatch, tmp_path, noticed, work):
    recorded(scene, light)
    other = older_version(scene, monkeypatch, work)
    if noticed:
        capture.watch(scene.hou)
    scene.hou.hipFile.merge(other)
    saved(scene, tmp_path / "shot.hip")
    opened(scene)
    assert not ask(scene, "/stage/key1").says.startswith("SYNAPSE")
    assert not ask(scene, "/stage/rim").says.startswith("SYNAPSE")
    if noticed:
        assert ask(scene, KEY).verdict == read.SYNAPSE_HOLDS
    assert {i.path for i in back.plan(scene.hou, None, back.ALL, NOW).items} <= {KEY}


def test_saved_over_another_file_with_synapse_there(scene, run, light, tmp_path):
    """The file was another scene's before. Nothing was merged, so nothing is in doubt, also on another day."""
    ledger.folder().mkdir()
    old = tmp_path / "old.hip"
    old.write_text("another scene")
    ledger.place(str(old), "c" * 32, 4)
    assert run("set_parm", node=KEY, parm=WARM, value=2.0).success
    saved(scene, old)
    opened(scene)
    assert ask(scene, KEY).verdict == read.SYNAPSE_HOLDS


def test_closed_without_saving_is_no_merge(scene, run, light, monkeypatch):
    assert run("set_parm", node=KEY, parm=WARM, value=2.0).success
    saved, node = dict(scene.root._user), dict(light._user)
    assert run("set_parm", node=KEY, parm=WARM, value=3.0).success
    with scene.building():
        light.parm(WARM).set(2.0)
    scene.root._user.update(saved), light._user.update(node)
    another_day(scene, monkeypatch)
    assert not capture.doubtful(scene.hou)


def test_a_copy_of_the_file_and_a_new_scene_are_not_taken_for_a_merge(scene, light):
    recorded(scene, light)
    scene.hip_path = "/proj/shot/scene_v002.hip"
    assert not capture.doubtful(scene.hou)
    scene.new_file, scene.hip_path = True, "/proj/shot/scene.hip"
    with scene.building():
        scene.hou.node("/").setUserData(record.SCENE_KEY, json.dumps({"id": "b" * 32}))
    assert not capture.doubtful(scene.hou)


def test_an_unnoticed_session_never_rests_on_the_session_id(scene, run, light, monkeypatch):
    """With no events to go by, a number from before the scene was opened again could be another node's now."""
    monkeypatch.setattr(type(scene.hou.hipFile), "addEventCallback", None)
    assert run("set_parm", node=KEY, parm=WARM, value=2.0).success
    [line] = ledger.lines(record.scene(scene.hou)["id"], "change")
    assert line["run"] == ""
    with scene.building():
        light.setName("other")
    assert ask(scene, "/stage/other").verdict == read.CANNOT_TELL


@pytest.mark.parametrize("noticed", [True, False])
def test_take_back_after_a_merge(scene, run, light, monkeypatch, noticed):
    """Only what SYNAPSE set after the merge, and only where it still holds."""
    recorded(scene, light)
    other = other_scene(monkeypatch, "rim")
    if noticed:
        capture.watch(scene.hou)
    scene.hou.hipFile.merge(other)
    if not noticed:
        another_day(scene, monkeypatch)
    rim = scene.hou.node("/stage/rim")
    plan = back.plan(scene.hou, rim, back.ALL, NOW)
    assert not plan.items and plan.left
    assert run("set_parm", node="/stage/rim", parm=WARM, value=9.0).success
    [item] = back.plan(scene.hou, rim, back.ALL, NOW).items
    back.do(back.plan(scene.hou, rim, back.ALL, NOW), scene.hou)
    assert rim.parm(WARM).eval() == 7.0             # what it had when it came, not what it had before that
    assert run("set_parm", node="/stage/rim", parm=WARM, value=9.0).success
    with scene.building():
        rim.parm(WARM).set(9.5)
    plan = back.plan(scene.hou, rim, back.ALL, NOW)
    assert not plan.items and "changed since" in " ".join(why for _, why in plan.left)
