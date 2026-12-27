"""The reason of a shot setup, and the note of a light setup: request words of older releases outside the tidy note."""
import pytest

from synapse.core.parm_code import parm_code, parm_code_args
from synapse.panel import record_action
from synapse.server import handlers_light_role, solaris_compose_tools as shots
from synapse.touched import request_code, request_notes, strip

WORDS = "warm key for the Harbour spot, it's \"v2\""
OLD = '''
_p = _stage.DefinePrim("/SYNAPSE/shotsetup", "Scope")
_p.CreateAttribute("synapse:delegate", Sdf.ValueTypeNames.String).Set('XPU')
_p.CreateAttribute("synapse:reason", Sdf.ValueTypeNames.String).Set(%r)
_p.CreateAttribute("synapse:layer_order", Sdf.ValueTypeNames.StringArray).Set(['anim'])
'''


def now(reason=WORDS):
    return parm_code(shots._PROVENANCE_CODE, {"delegate": "CPU", "reason": reason, "order": ["anim", "fx"]})


def put(scene, code):
    return scene.node("/stage", "pythonscript", "sh010_provenance", python=code)


def test_the_reason_goes_and_the_rest_stays(scene):
    node = put(scene, now())
    [found] = request_code.find(scene.hou)[0]
    assert found.words == WORDS
    out = strip.strip(scene.hou)
    assert out == {"cleared": [node.path()], "left": []}
    assert node.parm("python").unexpandedString() == now(request_code.CLEAN % "CPU")
    assert parm_code_args(node.parm("python").unexpandedString())["order"] == ["anim", "fx"]
    assert request_code.find(scene.hou) == ([], [])


def test_the_oldest_form(scene):
    node = put(scene, OLD % WORDS)
    strip.strip(scene.hou)
    assert node.parm("python").unexpandedString() == OLD % (request_code.CLEAN % "XPU")
    compile(node.parm("python").unexpandedString(), "p", "exec")


@pytest.mark.parametrize("code", [now(request_code.CLEAN % "XPU"), "print('mine')", OLD % (request_code.CLEAN % "XPU")])
def test_nothing_to_take_out(scene, code):
    node = put(scene, code)
    assert request_code.find(scene.hou) == ([], [])
    strip.strip(scene.hou)
    assert node.parm("python").unexpandedString() == code


def test_code_that_was_changed_is_named_and_left(scene):
    code = (OLD % WORDS).replace(".Set(%r)" % WORDS, ".Set(my_reason)")
    node = put(scene, code)
    assert strip.strip(scene.hou)["left"][0][0] == node.path() and node.parm("python").unexpandedString() == code


def test_the_question_shows_it(scene):
    put(scene, now())
    said, _, why = record_action._plan_strip({}, scene.hou)
    assert not why and "Harbour" in said and "No setting changes" not in said and "/stage/sh010_provenance" in said


def test_the_light_note_needs_a_yes_of_its_own(scene):
    net = scene.hou.node("/stage")
    clean = "Set lights skip hero; hero lights light only hero"
    links = scene.node("/stage", "pythonscript", handlers_light_role.LINKS_NODE)
    with scene.building():
        links.setComment(clean)
        net.createStickyNote(handlers_light_role.STICKY_NAME).setText(WORDS)
    strip.strip(scene.hou)
    assert net.stickyNotes()[0].text() == WORDS
    said, values, _ = record_action._plan_strip({}, scene.hou)
    assert "Harbour" in said and clean in said
    record_action._strip(values, scene.hou)
    assert net.stickyNotes()[0].text() == clean and not request_notes.find(scene.hou).edited
