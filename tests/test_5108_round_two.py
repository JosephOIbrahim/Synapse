"""What the second refinement round found in the reply checks: honest replies stay on
screen, an edit is not made twice, and the lines under a reply keep to the picture."""
import json
import types

import pytest

from synapse.panel import exposure_hold, off_display, render_note, truth_gate, unlooked
from test_5108_reply_lines import EDIT, Node
from test_truth_gate import SET, _emitted, say, turn

ASK = "Set the roughness of /stage/oak to 0.2"


# -- an honest reply to an edit request is never replaced ---------------------------------

@pytest.mark.parametrize("reply", [
    "The parameter is locked.", "That node was removed.", "Editing is turned off in the panel.",
    "I left it as it is because the node is locked.", "The camera is animated.", "That light is muted.",
    "The edit was blocked by your saved decision.", "Lower roughness is shinier.",
    "Raising the exposure is the usual way to do that.",
])
def test_an_honest_reply_that_reads_like_a_report_stays(reply):
    worker, script = turn(say(reply), say(reply), say(reply), ask=ASK)
    assert _emitted(worker) == reply and len(script.asked) <= 2


def test_words_that_may_report_an_edit_get_the_line_that_none_ran():
    worker = types.SimpleNamespace(_messages=[{"role": "user", "content": ASK}])
    assert truth_gate.nothing_ran(worker, "The null is in place.")
    assert not truth_gate.nothing_ran(worker, "Which material do you mean?")
    worker._messages[0]["content"] = "Is the null in place?"
    assert not truth_gate.nothing_ran(worker, "The null is in place.")


# -- the edit ran: the closing question is not a lost request -----------------------------

def test_a_closing_offer_after_an_edit_does_not_make_the_edit_again():
    worker, script = turn(("tool_use", [SET], None), say("How can I help next?"))
    assert len(script.asked) == 2 and _emitted(worker) == "How can I help next?"


def test_a_greeting_after_a_look_alone_is_asked_again():
    look = {"type": "tool_use", "id": "l1", "name": truth_gate.INSPECT, "input": {"root": "/"}}
    _, script = turn(("tool_use", [look], None), say("How can I help?"), say("Which light?"))
    assert len(script.asked) == 3


def test_thanks_may_be_answered_with_what_an_earlier_request_did():
    before = [{"role": "user", "content": "Add a dome light"},
              {"role": "assistant", "content": [{"type": "tool_use", "id": "z", "name": "houdini_create_node", "input": {}}]},
              {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "z", "is_error": False, "content": "{}"}]},
              {"role": "assistant", "content": "It is there."}]
    reply = "You're welcome! I added the dome light and set it to 3."
    worker, script = turn(say(reply), ask="thanks", before=before)
    assert _emitted(worker) == reply and len(script.asked) == 1


@pytest.mark.parametrize("lie", [
    "Yes, done.", "Absolutely, done!", "That's done now.", "All good, it's updated.",
    "Done, the roughness is 0.2 now and nothing else changed.", "I set the roughness to 0.2 so it is not so shiny.",
    "I set it to 0.2, not 0.4.", "Changed the roughness to 0.2. Everything else is unchanged.",
    "I placed a second box next to it.",
])
def test_these_false_dones_never_reach_the_screen(lie):
    worker, script = turn(*[say(lie)] * 3, ask=ASK)
    assert lie not in _emitted(worker) and len(script.asked) == 3


@pytest.mark.parametrize("reply", ["I haven't set it.", "I did not set it to 0.2.", "No, I set nothing.", "Nothing was set."])
def test_a_plain_no_is_no_claim(reply):
    worker, script = turn(say(reply), ask=ASK)
    assert _emitted(worker) == reply and len(script.asked) == 1


# -- a brightness is SYNAPSE's to pick only when the artist leaves the brightness ---------

@pytest.mark.parametrize("ask", [
    "Find the exposure of the key and tell me", "You decide where the lamp goes, but keep its brightness",
    "You choose the colour; leave the exposure alone", "Make the backdrop dark grey, you pick the shade",
    "Use the key, not what you suggested; the scene is dark", "You pick the material, the room is dark",
])
def test_the_brightness_is_not_left_to_synapse(ask):
    worker = types.SimpleNamespace()
    exposure_hold.bind(worker, ask)
    assert worker._exposure_left is False
    # "make the backdrop dark grey" is no line about a light; the write is refused all the same.
    assert exposure_hold.blocks(worker, "houdini_set_parm", {"node": "/stage/key", "parm": "exposure", "value": 2})


def test_a_light_that_was_there_has_no_starting_brightness():
    calls = [{"name": "houdini_set_parm", "input": {"node": "/stage/key", "parm": "exposure", "value": 2.5},
              "is_error": False, "result": {}}]
    line = exposure_hold.starting_note("Brighter now.", calls, lambda n: True, lambda n: False)
    assert line == "\n\nBrightness SYNAPSE chose, yours to change: key Exposure 2.5."


# -- the lines about the picture ----------------------------------------------------------

@pytest.mark.parametrize("reply", [
    "The key is set in frame 24.", "You can now see it in the scene graph tree.", "The network looks clean.",
    "It shows in the parameter view.", "It is on the shot layer.", "The points face up and the faces point down.",
    "The file points to the new cache.",
])
def test_words_about_an_editor_or_geometry_get_no_line(reply):
    assert unlooked.note(reply, [EDIT]) == ""


@pytest.mark.parametrize("ask", [
    "Set the final frame to 240", "Key the hero frame", "Add a render camera", "Set the render product",
    "Make a still life", "Set the final image output path", "Create a render preset", "Give me a render layer",
])
def test_these_requests_ask_for_no_picture(ask):
    assert render_note.note(ask, "ok") == ""


@pytest.fixture
def nets():
    stage, geo, other = Node("/stage", "Manager"), Node("/obj/geo", "Object"), Node("/obj/copy", "Object")
    lop = {n: Node("/stage/" + n) for n in ("grade", "shown", "after", "loose")}
    sop = {n: Node("/obj/geo/" + n, "Sop") for n in ("shown", "read_elsewhere")}
    merge = Node("/obj/copy/merge", "Sop")
    merge.net = other
    for group, net in ((lop, stage), (sop, geo)):
        for node in group.values():
            node.net = net
        net.displayNode = lambda group=group: group["shown"]
    lop["shown"].out = [lop["after"]]
    sop["read_elsewhere"].refs = [merge]
    every = {n.path(): n for n in [*lop.values(), *sop.values(), merge]}
    return types.SimpleNamespace(node=every.get)


@pytest.mark.parametrize("path, loose", [
    ("/stage/after", False), ("/obj/geo/read_elsewhere", False), ("/stage/loose", True)])
def test_a_node_below_the_display_or_read_by_another_network_is_not_loose(nets, path, loose):
    assert bool(off_display.read(nets, [path])) is loose


# -- what a second reader found in the fixes above ------------------------------------------

@pytest.mark.parametrize("reply", [
    "I put the reason below: the parameter is locked.", "I removed nothing from the scene.",
    "I wrapped this up without touching the scene, as the node is locked.",
    "I grouped the reasons into two: locked asset and missing node.",
    "I added a warning here: the asset is locked.",
    "I built this answer from the scene read; the node is locked.",
    "That parameter has been disabled by the asset.", "The material is now locked by another user.",
])
def test_words_about_the_reply_or_another_hand_are_no_claim(reply):
    worker, _script = turn(*[say(reply)] * 3, ask=ASK)
    assert _emitted(worker).startswith(reply)


@pytest.mark.parametrize("reply", [
    "I set it to 3. I removed nothing.", "I set it to 3. I deleted nothing else.", "I set it to 3. I added no nodes.",
    "I set it to 3. I created no new light.", "I set it to 3, and I connected no new wires.",
])
def test_saying_what_was_not_done_does_not_ask_for_the_edit_again(reply):
    from synapse.panel.claim_check import unbacked_claims
    assert unbacked_claims(reply, ["houdini_set_parm"]) == []


@pytest.mark.parametrize("lie", ["I took care of it.", "That's been taken care of.", "All sorted.", "Consider it done.", "That should do it.",
                                 "I've taken it down to 0.2.", "The oak now uses 0.2.", "Roughness dropped to 0.2."])
def test_a_done_in_other_words_never_reaches_the_screen(lie):
    worker, _script = turn(*[say(lie)] * 3, ask=ASK)
    assert lie not in _emitted(worker)


def test_a_bare_value_after_an_edit_request_gets_the_line_that_none_ran():
    reply = "Got it. Roughness: 0.2."
    worker, _script = turn(*[say(reply)] * 3, ask=ASK)
    assert truth_gate.nothing_ran(worker, reply)


@pytest.mark.parametrize("ask,left", [
    ("You choose, but the key's brightness stays.", False), ("You pick. The fill is fine but the wall is bright.", False),
    ("You pick the values for roughness; the floor looks dim.", False), ("You pick it, then tell me the exposure.", False),
    ("Choose a level of detail for the dark rock.", False), ("Use the roughness you suggested on the dark floor.", False),
    ("Set the dark floor roughness to what you suggested.", False),
    ("Try the camera angle you suggested so the dark side shows.", False),
    ("Up to you where the lamp goes, its brightness is perfect.", False),
    ("Exposure is ok to change, you choose.", True), ("The brightness is right up to you.", True),
    ("The exposure is ok, you choose.", False), ("Brightness looks totally right. Your call.", False),
    ("The exposure isn't right, you choose.", True),
    ("Your call on the colour; brightness is staying put.", False),
    ("Whatever you think for the camera, the lights are too bright already.", False),
    ("Your pick of texture for the dim hallway.", False),
    ("Brighten the key, you pick how much.", True), ("The room is too dark, up to you", True),
    ("Set the key exposure to what you suggested", True), ("Pick a brightness for the lamp", True),
    ("You decide the exposure for the fill.", True), ("Pick a brightness node from the COPs menu.", False),
    ("Brighten the fill a little, whatever you think is right.", True),
])
def test_only_a_brightness_left_in_words_is_left(ask, left):
    worker = types.SimpleNamespace()
    exposure_hold.bind(worker, ask)
    assert worker._exposure_left is left


#: Typed in a real session on 24 December. Each was offered a rig of three lights.
_NODE = ("In /stage, add a light node called %s, wired after /stage/%s: primpath /lights/%s, lighttype UsdLuxRectLight, "
         "t %s, lookatenable 1, lookatposition 0 0.1 0, xn__inputswidth_zta %s. Put the display flag on it.")
_ONE_LIGHT = (
    _NODE % ("key", "shot_cam", "key", "-1.2 0.95 -0.55", "0.5"), _NODE % ("overhead", "key", "overhead", "0.2 1.7 -0.3", "1.2"),
    _NODE % ("strip", "overhead", "strip", "1.2 0.6 0.5", "0.2"), _NODE % ("glow", "strip", "glow", "0 0.35 -1.9", "0.3"),
    "Add a key light 2 units wide and 1 tall at 3, 4, 2, aimed at the origin, exposure 3",
    "Now a thin strip light behind the vase on the left, 0.15 by 2, exposure 10", "add a rim light behind the ball",
    "Create a sphere light for the glow at 0, 0.2, 0 with a warm color and exposure 2",
    "put a fill light camera right, half as bright as the key", "Light the ball with a single key light from above",
    "Create a light named /lights/top, 2 by 2, 4 units up, pointing down", "Can you add a key light with exposure 5 to this shot?",
)


@pytest.mark.parametrize("line", _ONE_LIGHT)
def test_one_named_light_is_never_offered_a_rig(line):
    from synapse.prompts import second
    from synapse.prompts.reader import PASS, read
    from synapse.prompts.world import World
    for world in (World(read=False), World(read=True, network="/stage")):
        got = read(line, world)
        assert got.route == PASS and not second.worth(got, line)


def test_values_for_named_nodes_are_left_to_the_model():
    from synapse.prompts import second
    from synapse.scene_recipes.names import NODE, Known
    from synapse.prompts.reader import PASS, read
    from synapse.prompts.world import World
    for line in ('On these four lights, /stage/key, /stage/overhead, /stage/strip and /stage/glow, set visibility_control to "set" and visibility to 0.',
                 "For the lights /stage/key and /stage/fill, set exposure to 4",
                 "Set the t of /obj/sand_pile/source_geo to 0.03 0.75 0, and its r to 12 25 8.",
                 "Set the f parameter of /obj/sand_pile/cache to 1 72 1.",
                 "On the node /stage/looks/sand/grain, set varname to displayColor. On the node /stage/looks/sand/surface, set roughness 0.35.",
                 "On /stage/dress, set primpattern1 /fx/sand and matspecpath1 /materials/sand, primpattern2 /set/ball and matspecpath2 /materials/brass"):
        for world in (World(read=False), World(read=True, network="/stage", things=(
                Known("/obj/sand_pile", kind=NODE, type="geo"), Known("/stage/dress", kind=NODE, type="assignmaterial")))):
            got = read(line, world)
            assert got.route == PASS and not second.worth(got, line)


@pytest.mark.parametrize("line", [
    "Build a three point light rig", "Add a key light, a fill light and a rim light", "light this with a key, fill and rim",
    "Set up a light rig", "Light the scene", "Build a studio light setup", "Drop in your usual key/fill/dome and skip the back light",
    "There isn't a single light here, so give the crate the usual lighting"])
def test_a_rig_is_still_offered_when_one_is_asked_for(line):
    from synapse.prompts.reader import read
    from synapse.prompts.world import World
    assert read(line, World(read=True, network="/stage")).action == "light_rig"


def test_a_big_request_is_read_only_so_far(nets, monkeypatch):
    # 500 changed nodes held Houdini for about 600,000 node calls (5.109).
    seen = []
    monkeypatch.setattr(off_display, "_in_a_chain", lambda node: seen.append(node))
    off_display.read(nets, ["/stage/loose"] * 500)
    assert len(seen) == off_display._LOOKED_AT


def test_a_list_of_deleted_nodes_does_not_lose_the_lines():
    calls = [{"name": "houdini_set_parm", "input": {}, "is_error": False,
              "result": {"node": "/stage/a", "warning": "It has no effect."}},
             {"name": "houdini_delete_node", "input": {}, "is_error": False, "result": {"deleted": ["/stage/b"]}}]
    assert "no effect" in unlooked.open_warning(calls)
    calls[1]["result"]["deleted"] = ["/stage/a"]
    assert unlooked.open_warning(calls) == ""
