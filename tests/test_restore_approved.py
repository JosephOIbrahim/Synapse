"""Putting a setting back to what was decided: heard, shown, and written once after a yes.

The panel, the reader and the decision store are the real ones. The scene is the stand-in of
test_decisions_said.py, and ``tool`` writes into it the way the set-parameter tool does.
"""
from types import SimpleNamespace

import pytest

from synapse.panel import exposure_hold, restore
from synapse.prompts import restore_order as order
from synapse.server import decided_nodes
from test_decisions_said import EXPOSURE, INTENSITY, light, panel, studio, standing  # noqa: F401 -- fixtures

THINGS = [{"name": n, "path": "/stage/" + n} for n in ("key", "Key2", "fill", "rim_left", "rim_right", "dome", "shotcam")]


def heard(line):
    got = order.hear(line, THINGS)
    return got and ([[p[7:] for p in group] for group in got.nodes], sorted(got.keys), sorted(got.kinds), got.missing)


@pytest.mark.parametrize("line, want", [
    ("put the key back to the approved exposure", ([["key"]], ["exposure"], [], "")),
    ("can you bring Key2's exposure back to what the client signed off on?", ([["Key2"]], ["exposure"], [], "")),
    ("put key 2 back to approved", ([["Key2"]], [], [], "")),
    ("the fill's off. set it back to what we agreed", ([["fill"]], [], [], "")),
    ("rim back to the approved level please", ([["rim_left", "rim_right"]], ["exposure", "intensity"], [], "")),
    ("left rim back to the approved level", ([["rim_left"]], ["exposure", "intensity"], [], "")),
    ("put the key, fill and dome back to what we agreed", ([["key"], ["fill"], ["dome"]], [], [], "")),
    ("the camera should be back on the locked lens", ([], ["focal length"], ["camera"], "")),
    ("the key needs to go back to the exposure the team locked last week", ([["key"]], ["exposure"], [], "")),
    ("restore the approved look", ([], [], [], "")),
    ("put the lights back to approved", ([], [], ["light"], "")),
    ("put the kicker back to the approved exposure", ([], ["exposure"], [], "kicker")),
    ("put key3 back to approved", ([], [], [], "key3")),
    ("Key2 drifted since friday, restore the agreed exposure on it please", ([["Key2"]], ["exposure"], [], "")),
    ("dome got bumped up by a hdri swap. Return it to the approved level.", ([["dome"]], ["exposure", "intensity"], [], "")),
    ("fill back to the locked exposure from review. Don't touch key or rim.", ([["fill"]], ["exposure"], [], "")),
    ("roll the key back to what the client approved on tuesday, somebody pushed it", ([["key"]], [], [], "")),
    ("can you put the key back to approved? it drifted", ([["key"]], [], [], "")),
])
def test_an_order_to_go_back_is_heard(line, want):
    assert heard(line) == want


@pytest.mark.parametrize("line", """the key is back to the approved exposure
put the key back to its approved angle
put the key back to the approved rotation
put the key back to the approved size
put the key's cone angle back to approved
restore the key's approved spread
point the key back at the approved target
put the key shadows back to approved
put the key diffuse back to what we approved
is the key back to the approved exposure
key back to the approved exposure?
should the key go back to the approved exposure?
get the key approved
make the key exposure locked
set the key to locked
bring the key back from the approved exposure
undo the approved exposure on the key
reset the approved exposure
give me the approved exposure on the key
change the approved exposure on the key
the client approved the key
set the fill to the key's approved exposure
match the fill to the approved key
we put the key back to approved
the key should be approved
the key needs an approved exposure
switch to the approved camera
put the key back
put the key back to the approved exposure and render
put the key back to half the approved exposure
put the key back to approved, 5.5
bring the key a stop above the approved exposure
don't put the key back to the approved exposure
forget the approved exposure on the key
the key stays at the approved exposure
put the chair back to the approved color
put the key back to the old approved exposure
put the key back to approved, the fill too
put the key back to approved, a bit hotter
put the key back to approved, the client wants it softer
put the key back to approved, turn the rim off
put the key back to approved, lights off
put the key back to approved, a new light behind the car
put the key back to approved, i changed my mind
put the key back to approved, not really
is the key right? put the fill back to approved
put the key back to what the client approved and render
put the key back to approved, it's ready to render now render it
put the key back to approved, the render is failing, fix it
put the key back to approved before i ask you to delete the old cache
put the key back to approved and then the camera
put the key back to approved, the lens is wrong too
put the key back to approved, the client reversed it
put the key back to approved, the sup has it on his list
put the key back to approved, the approval was withdrawn
put the key back to approved, that decision is dead
put the key back to approved, i'm only asking
put the key back to approved, the exposure is fine
put the key back to approved after lunch
put the key back to approved, after the render
put the camera back to the key's approved value
put the key back to approved «n7»
go back to the approved version
move shotcam back to where we agreed""".split("\n"))
def test_anything_else_goes_where_it_went(line):
    assert heard(line) is None


# -- in the panel ---------------------------------------------------------------------------

class Tool:
    """The tool a yes runs. It keeps to ``expect`` as the real one does."""

    def __init__(self, scene):
        self.scene, self.calls, self.error = scene, [], None

    def __call__(self, name, given):
        self.calls.append((name, given))
        node = self.scene.node(given["node"])
        if self.error or given.get("expect", {}).get("value") != node.values[given["parm"]]:
            return None, self.error or "The precondition did not hold. Nothing was written."
        node.values[given["parm"]] = given["value"]
        return {"ok": True}, None


@pytest.fixture
def shot(studio, monkeypatch):  # noqa: F811
    scene = studio.scene
    scene.nodes.clear()
    for node in (light("Key", 5.5, 0.25), light("Fill", 1.0, 1.0)):
        scene.nodes[node.path()] = node
    studio.tool = studio._held_tool_call = Tool(scene)
    studio._spatial_launch, studio._spatial_run_on_main = (lambda work: work()), (lambda fn: fn())
    monkeypatch.setattr(restore, "_covered", lambda row, written=False: "")
    assert studio._send("the Key exposure stays at 5.5, the client signed it off") is True
    assert standing(studio)[0]["guards"] == [{"node": "/stage/Key", "parm": EXPOSURE, "value": 5.5}]
    scene.nodes["/stage/Key"].values[EXPOSURE] = 3.0
    scene.nodes["/stage/Key2"] = light("Key2", 2.0, 0.5)
    studio.said[:] = []
    return studio


def values(shot):
    return {(n.name(), p): v for n in shot.scene.nodes.values() for p, v in n.values.items()}


ASK = "put the key back to the approved exposure"


def test_it_shows_the_value_and_one_yes_writes_it_once(shot):
    before = values(shot)
    assert shot._send(ASK) is True
    assert "**Key · Exposure 3 → 5.5 stops · Intensity stays 0.25.**" in shot.said[-1]
    assert "The Key exposure stays at 5.5" in shot.said[-1].replace("the Key", "The Key") and shot.said[-1].endswith("Type yes or no.")
    assert not shot.tool.calls and values(shot) == before
    shot._send("yes")
    assert shot.tool.calls == [("houdini_set_parm", {"node": "/stage/Key", "parm": EXPOSURE, "value": 5.5, "expect": {"value": 3.0}})]
    assert values(shot) == {**before, ("Key", EXPOSURE): 5.5}
    assert "Key · Exposure is 5.5 again, as decided. It was 3. Intensity stayed 0.25." in shot.said
    shot._send("yes")
    assert len(shot.tool.calls) == 1


@pytest.mark.parametrize("answer", ["no", "nah leave it", "no thanks", "make the chair blue", "what is the key at now?", "yes but the fill too", "maybe"])
def test_without_a_plain_yes_nothing_is_written(shot, answer):
    shot._send(ASK)
    shot._send(answer)
    shot._send("yes")
    assert not [c for c in shot.tool.calls if c[1]["node"] == "/stage/Key"]
    assert shot.scene.nodes["/stage/Key"].values[EXPOSURE] == 3.0


def test_a_value_that_moved_after_the_question_is_shown_again(shot):
    shot._send(ASK)
    shot.scene.nodes["/stage/Key"].values[EXPOSURE] = 4.0
    shot._send("yes")
    assert not shot.tool.calls
    assert any("nothing was set" in s for s in shot.said) and "Exposure 4 → 5.5" in shot.said[-1]
    shot._send("yes")
    assert shot.scene.nodes["/stage/Key"].values[EXPOSURE] == 5.5 and len(shot.tool.calls) == 1


def test_an_intensity_that_moved_counts_too(shot):
    shot._send(ASK)
    shot.scene.nodes["/stage/Key"].values[INTENSITY] = 1.0
    shot._send("yes")
    assert not shot.tool.calls and "Intensity stays 1." in shot.said[-1]


def test_a_decision_that_changed_or_ended_after_the_question_writes_nothing(shot):
    shot._send(ASK)
    (old,) = standing(shot)
    shot.bridge.handle_decision_withdraw({"id": old["id"], "said": "no longer"})
    shot._send("yes")
    assert not shot.tool.calls and "no longer stands" in shot.said[-1]


def test_a_light_that_was_replaced_after_the_question_writes_nothing(shot):
    shot._send(ASK)
    shot.scene.nodes["/stage/Key"] = light("Key", 3.0, 0.25)
    shot._send("yes")
    assert not shot.tool.calls
    assert any("can't be told that it is the one" in s for s in shot.said)


def test_a_light_that_was_renamed_is_still_the_one(shot):
    node = shot.scene.nodes.pop("/stage/Key")
    node._path = "/stage/hero_key"
    shot.scene.nodes["/stage/hero_key"] = node
    shot._send("put the hero key back to the approved exposure")
    shot._send("yes")
    assert node.values[EXPOSURE] == 5.5


def test_another_light_under_the_decided_name_is_not_taken_for_it(shot):
    shot.scene.nodes["/stage/Key"] = light("Key", 3.0, 0.25)
    shot._send(ASK)
    shot._send("yes")
    assert not shot.tool.calls and "same path" in " ".join(shot.said)


def test_no_decision_is_said_and_nothing_is_written(shot):
    shot._send("put the fill back to the approved exposure")
    assert "No saved decision gives a value for the exposure of Fill" in shot.said[-1]
    shot._send("put the key back to the approved intensity")
    assert "No saved decision" in shot.said[-1] and "Key · Exposure 5.5" in shot.said[-1]
    shot._send("put key3 back to the approved exposure")
    assert "No light or camera here is called key3" in shot.said[-1]
    shot._send("yes")
    assert not shot.tool.calls


def test_a_decision_in_words_is_shown_when_there_is_no_value(shot):
    shot.bridge.handle_memory_decide({"decision": "Fill stays soft and warm", "source": "user"})
    shot._send("put the fill back to what we agreed")
    assert "No saved decision gives a value for Fill" in shot.said[-1] and "“Fill stays soft and warm”" in shot.said[-1]


def test_memory_that_cannot_be_read_writes_nothing(shot, monkeypatch):
    shot._send(ASK)
    monkeypatch.setattr(type(shot.bridge), "handle_decisions_standing", lambda self, payload: {"decisions": [], "damaged": "its file is damaged"})
    shot._send("yes")
    assert not shot.tool.calls and "could not be read" in shot.said[-1]
    shot._send(ASK)
    assert "could not be read" in shot.said[-1]
    shot._send("yes")
    assert not shot.tool.calls


def test_a_light_that_is_gone_is_said_when_only_its_kind_was_named(shot):
    del shot.scene.nodes["/stage/Key"]
    shot._send("put the lights back to approved")
    assert "is not in this scene any more" in shot.said[-1] and "Key" in shot.said[-1]


def test_a_remark_beside_the_order_is_named_as_one(shot):
    shot._send("somebody cranked it, put the key back to what we approved")
    assert "Exposure 3 → 5.5" in shot.said[-1] and "Not acted on: “somebody cranked it”" in shot.said[-1]
    shot._send("no")
    shot._send(ASK)
    assert "Not acted on" not in shot.said[-1]


def test_the_whole_line_can_go_to_the_model_instead(shot):
    line = "somebody cranked it, put the key back to what we approved"
    shot._send(line)
    sent = []
    shot._send, real = (lambda text, to_model=False: sent.append((text, to_model)) or True), shot._send
    assert real("send it") is True and sent == [(line, True)]
    shot._send = real
    shot._send("yes")
    assert not [c for c in shot.tool.calls]


@pytest.mark.parametrize("line", [
    "wind the key back to the approved exposure",
    "revert the key to what dailies were approved with",
    "key should be at the agreed value, bring it home"])
def test_freer_words_lead_to_the_same_question(shot, line):
    shot._send(line)
    assert "Exposure 3 → 5.5" in shot.said[-1] and "Type “send it”" in shot.said[-1]
    assert not shot.tool.calls


def test_freer_words_go_to_the_model_when_there_is_nothing_to_put_back(shot):
    shot.scene.nodes["/stage/Key"].values[EXPOSURE] = 5.5
    assert restore.take(shot, "wind the key back to the approved exposure") is None
    assert restore.take(shot, "wind the fill back to the approved exposure") is None


@pytest.mark.parametrize("tail", [
    "the scene is broken fix it", ", the render is failing, fix it", ", and all lights", ", but not yet", ", then render it",
    ", never", ", lights off", ", the sup is still deciding", " after lunch", ", make it warmer", ", and add a new light"])
@pytest.mark.parametrize("order", ["wind the key back to the approved exposure", "revert the key to what dailies were approved with"])
def test_freer_words_take_no_second_job(order, tail):
    assert heard(order) and heard(order + (tail if tail[0] in " ," else " " + tail)) is None


@pytest.mark.parametrize("line, left", [
    ("put the key back to approved, it drifted in the merge", ["it drifted in the merge"]),
    ("It's too hot now. Put the Key back to what we approved because the merge wrecked it", ["It's too hot now", "because the merge wrecked it"]),
    ("put the key back to approved", [])])
def test_what_is_not_acted_on_is_quoted_as_typed(line, left):
    assert list(order.hear(line, THINGS).aside) == left


def test_as_decided_already_asks_nothing(shot):
    shot.scene.nodes["/stage/Key"].values[EXPOSURE] = 5.5
    shot._send(ASK)
    assert "as decided" in shot.said[-1] and "Nothing was changed" in shot.said[-1]
    shot._send("yes")
    assert not shot.tool.calls


def test_the_approved_look_lists_what_differs_and_asks_which_first(shot):
    shot._send("the Fill exposure stays at 1, locked")
    shot.scene.nodes["/stage/Fill"].values[EXPOSURE] = 0.0
    shot._send("restore the approved look")
    asked = shot.said[-1]
    assert "Which one first?" in asked and "Fill · Exposure 0 → 1" in asked and "Key · Exposure 3 → 5.5" in asked
    shot._send("yes")
    assert not shot.tool.calls
    shot._send("restore the approved look")
    shot._send("the fill")
    assert "**Fill · Exposure 0 → 1 stops" in shot.said[-1] and not shot.tool.calls
    shot._send("yes")
    assert [c[1]["node"] for c in shot.tool.calls] == ["/stage/Fill"]


@pytest.mark.parametrize("kind, words", [("keyframes", "animated"), ("isLocked", "locked")])
def test_a_setting_that_would_not_hold_is_not_offered(shot, monkeypatch, kind, words):
    import test_decisions_said as T
    monkeypatch.setattr(T.Parm, kind, lambda self: True, raising=False)
    shot._send(ASK)
    assert words in shot.said[-1]
    shot._send("yes")
    assert not shot.tool.calls


def test_a_limit_gives_no_value_to_go_back_to(shot):
    shot._send("the Key2 exposure stays under 2, locked")
    if "Save this" in shot.said[-1]:
        shot._send("yes")
    shot.scene.nodes["/stage/Key2"].values[EXPOSURE] = 4.0
    shot._send("put key2 back to what we agreed")
    assert "at most 2" in shot.said[-1] and "Say which one you want" in shot.said[-1]
    shot._send("yes")
    assert not shot.tool.calls


def test_what_the_model_decided_itself_does_not_count(shot):
    shot.bridge.handle_memory_decide({"decision": "Fill exposure 4", "source": "ai", "targets": [{"node": "/stage/Fill", "parm": EXPOSURE, "value": 4.0}]})
    shot._send("put the fill back to the approved exposure")
    assert "No saved decision" in shot.said[-1]


def test_a_refused_write_is_said_and_not_tried_again(shot):
    shot.tool.error = "The parameter is locked."
    shot._send(ASK)
    shot._send("yes")
    assert len(shot.tool.calls) == 1 and "Nothing was set back. The parameter is locked." in shot.said


def test_a_stronger_value_on_the_stage_is_named(shot, monkeypatch):
    monkeypatch.setattr(restore, "_covered", lambda row, written=False: "It won't show in the picture yet: /stage/grade sets it to 2." if written else "")
    shot._send(ASK)
    shot._send("yes")
    assert "/stage/grade sets it to 2" in " ".join(shot.said)


def test_a_copy_of_the_decided_light_is_another_light(shot):
    copy = light("Key3", 3.0, 0.25)
    copy.data = dict(shot.scene.nodes["/stage/Key"].data)
    shot.scene.nodes["/stage/Key3"] = copy
    shot._send("restore the approved look")
    assert "**Key · Exposure" in shot.said[-1] and "Key3" not in shot.said[-1]
    assert decided_nodes.KEY in copy.data


# -- a line that reaches the model ----------------------------------------------------------

BACK = "get the key looking the way the client approved it again, exposure back to the locked value"


@pytest.mark.parametrize("line", ["put the key back to the approved exposure", "put the key back to the approved level and soften the fill", BACK,
                                  "put the key back to the approved 5.5", "put the key back to what the client approved and render",
                                  "put the key where the client liked it and render"])
@pytest.mark.parametrize("name, given", [
    ("houdini_set_parm", {"node": "/stage/Key", "parm": "intensity", "value": 5.5}),
    ("houdini_set_parm", {"node": "/stage/Key", "parm": INTENSITY, "value": 5.5}),
    ("houdini_set_parm", {"node": "/stage/Key", "parms": {"inputs:intensity": "5.5"}}),
    ("houdini_execute_python", {"code": "hou.parm('/stage/Key/%s').set(5.5)" % INTENSITY})])
def test_an_exposure_never_lands_on_intensity(line, name, given):
    worker = SimpleNamespace()
    exposure_hold.bind(worker, line)
    assert exposure_hold.blocks(worker, name, given) is True
    assert "not an Intensity" in exposure_hold.refusal(worker)


@pytest.mark.parametrize("line, value", [("set the key intensity to 5.5", 5.5), ("put the key exposure back to approved and set the intensity to 2", 2)])
def test_an_intensity_with_its_number_still_goes_through(line, value):
    worker = SimpleNamespace()
    exposure_hold.bind(worker, line)
    assert not exposure_hold._goes_on_intensity(worker, "houdini_set_parm", {"node": "/stage/Key", "parm": "intensity", "value": value})


def test_an_intensity_asked_for_in_its_own_words_is_not_touched():
    worker = SimpleNamespace()
    exposure_hold.bind(worker, "the client approved the key, lower the fill intensity a bit")
    assert not exposure_hold._goes_on_intensity(worker, "houdini_set_parm", {"node": "/stage/Fill", "parm": "intensity", "value": 0.8})


@pytest.mark.parametrize("line, node, same", [("put key2 back", "/stage/Key", False), ("put key2 back", "/stage/Key2", True), ("put key back", "/stage/Key", True),
                                              ("put key_2 back", "/stage/key_light_2", True), ("put key1 back", "/stage/Key12", False)])
def test_a_number_in_a_lights_name_counts(line, node, same):
    assert exposure_hold.names_this(line, node, "the exposure stays at 5.5") is same
