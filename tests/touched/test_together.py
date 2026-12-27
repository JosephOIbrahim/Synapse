"""The recorder and the reader on one scene: what one writes, the other has to understand."""
import json
from types import SimpleNamespace

import pytest

from synapse.touched import capture, read, record


@pytest.fixture
def light(scene):
    return scene.node(scene.node("/obj", "geo", "geo1").path(), "box", "box1")


def set_it(run, node, value):
    reply = run("set_parm", node=node.path(), parm="sizex", value=value)
    assert reply.success, reply.error


def test_an_edit_through_the_tool_is_read_back(scene, run, light):
    set_it(run, light, 5.0)
    answer = read.who(light, "sizex", scene.hou)
    assert answer.verdict == read.SYNAPSE_HOLDS and "from 1 to 5" in answer.says


def test_an_edit_by_hand_afterwards_is_not_credited(scene, run, light):
    set_it(run, light, 5.0)
    with scene.building():
        light.parm("sizex").set(8.0)
    assert read.who(light, "sizex", scene.hou).verdict == read.CHANGED_SINCE


def test_a_step_that_waits_in_memory_is_a_caveat(scene, light, monkeypatch):
    monkeypatch.setattr(type(scene.hou.hipFile), "hasUnsavedChanges", lambda self: False)
    capture.step("execute_python", [], scene.hou)
    assert record.scene(scene.hou) is None
    answer = read.who(light, "sizex", scene.hou)
    assert answer.verdict == read.NOT_RECORDED_WITH_CAVEAT and answer.steps == 1


def test_a_keyed_setting_is_never_worked_out(scene, light, monkeypatch):
    parm = light.parm("sizex")
    with scene.building():
        parm.setExpression("$F")
    monkeypatch.setattr(type(parm), "eval", lambda self: pytest.fail("worked out"))
    assert record.typed(parm, scene.hou)["raw"] is None


def test_a_count_no_number_can_hold_is_not_a_record(scene, light):
    with scene.building():
        light.setUserData(record.KEY, json.dumps({"v": 1, "dropped": 0, "changes": []}).replace('"dropped": 0', '"dropped": 1e999'))
    assert record.load(light)["unreadable"]


def test_writing_the_value_that_was_there_doesnt_name_an_author(scene, run, light):
    set_it(run, light, 1.0)                     # the default
    answer = read.who(light, "sizex", scene.hou)
    assert answer.verdict == read.CANNOT_TELL and "already had that value" in answer.says
    assert "changed no value" in read.who(light, "", scene.hou).says
    set_it(run, light, 5.0)
    set_it(run, light, 5.0)
    assert read.who(light, "sizex", scene.hou).verdict == read.SYNAPSE_HOLDS
    with scene.building():
        light.parm("sizex").set(8.0)
    set_it(run, light, 8.0)
    answer = read.who(light, "sizex", scene.hou)
    assert answer.verdict == read.CANNOT_TELL and "wrote it again" in answer.says
    with scene.building():
        light.parm("sizex").set(9.0)
    assert read.who(light, "sizex", scene.hou).verdict == read.CHANGED_SINCE


def test_a_setting_linked_after_synapse_set_it_was_changed_since(scene, run, light):
    set_it(run, light, 5.0)
    with scene.building():
        light.parm("sizey").set(5.0)
        light.parm("sizex").setExpression('ch("sizey")')
    answer = read.who(light, "sizex", scene.hou)
    assert answer.verdict == read.CHANGED_SINCE and "takes its value from" in answer.says
