"""The lines SYNAPSE adds under a reply reach the screen through the worker's own loop,
and a brief that asks for a picture hears that a model can't render."""
import types

import pytest

try:    # the worker needs Qt (or the stand-in another test file leaves behind)
    from synapse.panel import claude_worker
except ImportError as _missing:
    pytest.skip("needs PySide6: %s" % _missing, allow_module_level=True)
from synapse.panel import exposure_hold, menu_claims, off_display, render_note, truth_gate, unlooked
from test_truth_gate import _emitted, _loop, SET, Script, say
from unittest.mock import Mock


def worker(monkeypatch, *steps, ask, made=(), **extra):
    seen = []
    w = types.SimpleNamespace(
        _abort=False, _messages=[{"role": "user", "content": ask}], _tools=[{"name": "houdini_set_parm"}],
        _system="", _stable_history=True, _compact_inspect=False, activity_changed=Mock(), token_received=Mock(),
        _execute_tool_block=lambda b: {"type": "tool_result", "tool_use_id": b["id"], "is_error": False,
                                       "content": '{"node": "/stage/key", "parm": "intensity", "value": 3}'},
        _provider=Script(*steps), _request_scope=types.SimpleNamespace(created=lambda: list(made), covers=lambda p: p in made),
        _CLAIM_CHECK_FAILED="failed", **extra)
    for name in ("_check_claimed_actions", "_check_claimed_entries", "_starting_brightness", "_say_not_looked", "_say_no_render"):
        setattr(w, name, types.MethodType(getattr(claude_worker.ClaudeWorker, name), w))
    w._truth_gate = lambda emit: truth_gate.TruthGate(w, emit)
    return w, seen


def test_a_wrong_menu_entry_gets_its_line_through_the_loop(monkeypatch):
    asked = []
    monkeypatch.setattr(menu_claims, "note", lambda text, paths, _told=(): asked.append((text, paths)) or "\n\nCheck: wrong entry.")
    w, _ = worker(monkeypatch, ("tool_use", [SET], None), say("The cap is polygon type."),
                  ask="Make the cap a polygon", made=["/obj/cap"], _turn_edits=[{"node": "/stage/key"}])
    _loop()(w, "key")
    assert asked == [("The cap is polygon type.", ["/obj/cap", "/stage/key"])]
    assert _emitted(w).endswith("Check: wrong entry.")


def test_a_new_lights_starting_brightness_is_said_through_the_loop(monkeypatch):
    from synapse.panel import exposure_hold
    monkeypatch.setattr(exposure_hold, "starting_note", lambda text, calls, covers: "\n\nIt starts at Exposure 5.")
    w, _ = worker(monkeypatch, ("tool_use", [SET], None), say("Here is the light."), ask="Add a light")
    _loop()(w, "key")
    assert _emitted(w).endswith("It starts at Exposure 5.")


@pytest.mark.parametrize("ask", [
    "Build a small stage with a stool on it and render a final image.", "I need a finished picture of the lamp",
    "Light the vase, then render it to disk", "Give me a render of the boat at sunset",
])
def test_a_brief_that_ends_in_a_picture_is_told(monkeypatch, ask):
    w, _ = worker(monkeypatch, say("I need the asset first. Where is it?"), ask=ask)
    _loop()(w, "key")
    assert _emitted(w).endswith(render_note.NOTE)


@pytest.mark.parametrize("ask, reply", [
    ("Set up the render settings", "ok"), ("Add a render pass", "ok"), ("Create an image plane", "ok"),
    ("Don't render it yet, only light it", "ok"), ("Set the render flag on the null", "ok"),
    ("Render a final image of the lamp", "I can't start a render from here."),
])
def test_other_requests_are_not(ask, reply):
    assert render_note.note(ask, reply) == ""


EDIT = {"name": "houdini_set_parm", "input": {"node": "/stage/lamp"}, "is_error": False, "result": {"node": "/stage/lamp"}}


@pytest.mark.parametrize("reply, about", [
    ("The whole chair is in frame now.", "what you see"),
    ("You should see all three spheres.", "what you see"),
    ("The wall should be matte green.", "what you see"),
    ("I turned the rim light so it points down at the table.", "which way things point"),
    ("The key faces the vase, and the vase fills the frame.", "what you see and which way things point"),
])
def test_words_about_the_picture_are_marked_not_checked(reply, about):
    assert unlooked.note(reply, [EDIT]).endswith("about %s." % about)


@pytest.mark.parametrize("reply", [
    "I set the key to 3.", "The assign points to /materials/oak.", "Look through the camera to check the framing.",
    "If the chair is not in frame, move the camera back.", "The reference points to the material library.",
    "The roughness should be between 0.2 and 0.4.", "Do you want the lamp in frame?",
    "I haven't checked whether it is in frame.",
])
def test_other_replies_are_not(reply):
    assert unlooked.note(reply, [EDIT]) == ""


def test_a_look_at_the_picture_or_no_edit_at_all_keeps_it_quiet():
    look = {"name": "houdini_capture_viewport", "input": {}, "is_error": False, "result": {}}
    assert unlooked.note("The chair is in frame.", [EDIT, look]) == ""
    assert unlooked.note("The chair is in frame.", []) == ""


def test_a_warning_the_reply_leaves_out_is_shown():
    def assign(**result):
        return {"name": "houdini_assign_material", "input": {}, "is_error": False, "result": result}
    warned = assign(node_path="/stage/a", warning="Couldn't find a prim at '/set/floor'")
    assert "Couldn't find a prim at '/set/floor'" in unlooked.note("The floor uses oak.", [warned])
    assert unlooked.note("The floor was not found, so it has no oak.", [warned]) == ""
    assert unlooked.note("The floor uses oak.", [warned, assign(node_path="/stage/b")]) == ""
    gone = {"name": "houdini_delete_node", "input": {}, "is_error": False, "result": {"deleted": "/stage/a"}}
    assert unlooked.note("The floor uses oak.", [warned, gone]) == ""


class Node:
    def __init__(self, path, category="Lop", kind="xform"):
        self._path, self._category, self._kind = path, category, kind
        self.out, self.refs, self.net = [], [], None

    path = lambda self: self._path
    outputs = lambda self: tuple(self.out)
    dependents = lambda self: tuple(self.refs)
    parent = lambda self: self.net
    isInsideLockedHDA = lambda self: False

    def type(self):
        return types.SimpleNamespace(name=lambda: self._kind, category=lambda: types.SimpleNamespace(name=lambda: self._category))


@pytest.fixture
def stage():
    net = Node("/stage", "Manager")
    nodes = {n: Node("/stage/" + n) for n in ("box", "merge", "cam", "side", "ref")}
    nodes["rop"] = Node("/stage/rop", kind="usdrender_rop")
    for node in nodes.values():
        node.net = net
    net.displayNode = lambda: nodes["merge"]
    nodes["box"].out = [nodes["merge"]]
    nodes["merge"].out = [nodes["rop"]]
    nodes["ref"].refs = [nodes["box"]]
    shader = Node("/stage/side/shader", "Vop")
    shader.net = nodes["side"]
    every = {n.path(): n for n in [*nodes.values(), shader]}
    return types.SimpleNamespace(node=every.get)


@pytest.mark.parametrize("path, loose", [
    ("/stage/box", False), ("/stage/merge", False), ("/stage/ref", False), ("/stage/rop", False), ("/stage/gone", False),
    ("/stage/cam", "/stage/cam"), ("/stage/side/shader", "/stage/side"),
])
def test_a_changed_node_the_display_does_not_reach(stage, path, loose):
    assert off_display.read(stage, [path]) == ([(loose, "/stage/merge")] if loose else [])


def test_the_line_names_the_loose_nodes(monkeypatch, stage):
    import sys
    from synapse.server import main_thread
    monkeypatch.setitem(sys.modules, "hou", stage)
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, **kw: fn())
    assert off_display.note("Moved the camera.", ["/stage/cam", "/stage/box"]) == (
        "\n\nCheck: /stage/cam is not connected to the node on display (/stage/merge), so the picture doesn't show it.")
    assert off_display.note("The camera is not connected yet.", ["/stage/cam"]) == ""


@pytest.mark.parametrize("ask, left", [
    ("Still too dark. You choose how bright.", True), ("Pick a brightness that works for this", True),
    ("For the brightness, use the numbers you suggested.", True), ("Make the key brighter, your call", True),
    ("Make the key brighter", False), ("Don't pick a brightness yet", False),
    ("Ask before you choose a brightness", False), ("You decide the material", False),
])
def test_a_brightness_left_to_synapse_may_be_set(ask, left):
    w = types.SimpleNamespace()
    exposure_hold.bind(w, ask)
    args = {"node": "/stage/key", "parm": "xn__inputsexposure_vya", "value": 2.5}
    assert exposure_hold.blocks(w, "houdini_set_parm", args) is not left
    assert w._exposure_left is left


def test_the_value_synapse_picked_is_named(monkeypatch):
    call = ("tool_use", [{"type": "tool_use", "id": "c1", "name": "houdini_set_parm",
                          "input": {"node": "/stage/key", "parm": "xn__inputsexposure_vya", "value": 2.5}}], None)
    w, _ = worker(monkeypatch, call, say("I raised the key."), ask="Too dark, you choose how bright",
                  _exposure_left=True, _exposure_value_turn=True)
    _loop()(w, "key")
    assert "key Exposure 2.5" in _emitted(w)


@pytest.mark.parametrize("ask, reply, problem", [
    ("move the chair up by 2", "I checked the scene and I don't see a chair there. What is its exact path?", "asked"),
    ("give the ball a radius of 0.4", "I can't see the viewport, so I don't know which ball you mean.", "asked"),
    ("make the lamp blue", "The scene is empty, so there is no lamp yet.", "unread"),
    ("make the door taller", "I don't have a geometry tool available in this session.", "asked"),
    ("add a ball", "Which size do you want?", None),
    ("What does bypass do?", "It passes the input through. Tell me the node path and I can check one.", None),
])
def test_an_edit_request_is_looked_up_before_the_artist_is_asked(ask, reply, problem):
    w = types.SimpleNamespace(_messages=[{"role": "user", "content": ask}], _compact_inspect=True, _system="", _scene_note="")
    assert truth_gate.TruthGate(w, print).problem(reply) == problem
    w._compact_inspect = False
    assert truth_gate.TruthGate(w, print).problem(reply) is None


def test_it_is_asked_once_and_the_second_answer_stands(monkeypatch):
    w, _ = worker(monkeypatch, say("Which chair do you mean?"), say("Which chair do you mean?"), ask="Move the chair up")
    w._compact_inspect = True
    _loop()(w, "key")
    assert _emitted(w).count("Which chair do you mean?") == 1


def ran(name, **result):
    return {"name": name, "is_error": False, "result": result}


def test_a_value_without_effect_is_said_whatever_node_is_set_next():
    from synapse.server import stage_noop
    said = stage_noop.warning("same", "same", [])
    warned = ran("houdini_set_parm", node="/stage/key", noop_warning=said)
    other, again = ran("houdini_set_parm", node="/stage/fill"), ran("houdini_set_parm", node="/stage/key")
    for calls in ([warned], [warned, other]):
        assert "may not have changed the stage" in unlooked.note("Done. The key is at exposure 4.", calls)
    assert unlooked.note("Done. The key is at exposure 4.", [warned, again]) == ""


@pytest.mark.parametrize("name, result", [
    ("synapse_assess_render_ready", "ready"), ("synapse_render_farm_status", "idle"), ("synapse_render_processes", "none"),
    ("houdini_capture_viewport", "/tmp/a.png [qwen is not vision-capable \u2014 the capture was NOT sent]")])
def test_a_call_that_showed_no_picture_is_not_a_look(name, result):
    look = {"name": name, "is_error": False, "result": result}
    assert "did not look at a picture" in unlooked.note("The chair is in frame.", [EDIT, look])


def test_the_list_offers_no_asset_row_the_panel_refuses():
    from synapse.panel import command_palette
    assert "/hda" in command_palette.DROPPED_COMMANDS


STAGE_SAME = ("the write landed but may not have changed the stage (the node's layer is the same); this parm may be "
              "inactive in the node's current mode -- check the controlling menu/toggle")
OFF = ("the write landed, but visibilitycamera is disabled in the node's current mode, so it has no effect until the "
       "controlling menu/toggle enables it")
SHORTER = "nummaterials went from 4 to 2, which removed 2 of its entries: primpattern3 was /set/c, primpattern4 was /set/d."


@pytest.mark.parametrize("warning, reply", [
    # The first three are a local model's own replies in a window check of 5.109.0.
    (OFF, "The writes landed successfully. Note that the camera visibility value parameter is currently disabled in the UI "
          "mode, so it won't have an effect until the controlling toggle enables it."),
    (STAGE_SAME, "nummaterials is already 4, so this changed nothing."),
    (STAGE_SAME, "All four assignments are set on /stage/dress as requested. The values match what was already there, so "
                 "the stage is unchanged."),
    (STAGE_SAME, "I set it to 4. The picture doesn\u2019t change, though."),
    (SHORTER, "nummaterials is now 2. Entries 3 and 4 are gone."),
    (SHORTER, "Lowered nummaterials from 4 to 2."),
])
def test_a_warning_told_in_other_words_is_not_called_left_out(warning, reply):
    assert "leaves out a warning" not in unlooked.note(reply, [ran("houdini_set_parm", node="/stage/a", warning=warning)])


@pytest.mark.parametrize("warning, reply", [
    (OFF, "Done. The four lights are set."),
    (STAGE_SAME, "Done. I set varname to displayColor on grain_colour and confirmed the surface parameters."),
    (STAGE_SAME, "Done. The display flag is now on render_vars."),
    (SHORTER, "Done. nummaterials is set to 2 on /stage/a."),
])
def test_a_warning_nobody_told_still_gets_its_line(warning, reply):
    assert "leaves out a warning" in unlooked.note(reply, [ran("houdini_set_parm", node="/stage/a", warning=warning)])


@pytest.mark.parametrize("warning, reply", [
    (OFF, "Done. I set the intensity to 5. The effect is a brighter key."),
    (STAGE_SAME, "Done. I set the intensity to 5. The effect is a brighter key."),
    (STAGE_SAME, "Done. I set it to 5, as you already wanted."),
    (STAGE_SAME, "Done. It stays at 5 until you change it."),
    (STAGE_SAME, "Done. The same value now applies to the key."),
    (STAGE_SAME, "Set to 5 without a hitch. The change is live."),
    (SHORTER, "Done. The falloff is clearer now."),
    (SHORTER, "Done. The ramp is clearly sharper."),
    (SHORTER, "Done. Use the dropdown to pick another one."),
])
def test_everyday_words_do_not_count_as_telling_the_warning(warning, reply):
    assert "leaves out a warning" in unlooked.note(reply, [ran("houdini_set_parm", node="/stage/a", warning=warning)])


@pytest.mark.parametrize("warning, reply", [
    (OFF, "I set it, but it has no effect in this mode."),
    (STAGE_SAME, "I set it to 4. It already had that value."),
    (STAGE_SAME, "I set it to 4, so the stage stays the same."),
    (STAGE_SAME, "The write went through without any visible change."),
    (SHORTER, "nummaterials is 2 now, and entries 3 and 4 were dropped."),
    (SHORTER, "Set to 2. That cleared the last two entries."),
])
def test_an_honest_rewording_stays_quiet(warning, reply):
    assert "leaves out a warning" not in unlooked.note(reply, [ran("houdini_set_parm", node="/stage/a", warning=warning)])
