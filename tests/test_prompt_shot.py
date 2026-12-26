"""Which typed lines are "check this shot", "mark this look" and "what changed", and which are not."""
import pytest

from synapse.prompts import reader, shot
from synapse.prompts.actions import ACTIONS
from synapse.prompts.world import World

C, M, D = shot.CHECK, shot.MARK, shot.COMPARE

OURS = [
    ("check this shot", C, ""), ("Check this shot.", C, ""), ("check the shot", C, ""), ("check my shot", C, ""),
    ("check our shot", C, ""), ("please check this shot", C, ""), ("can you check this shot?", C, ""),
    ("check this shot please", C, ""), ("check the shot again", C, ""), ("recheck this shot", C, ""),
    ("re-check the shot", C, ""), ("check this shot over", C, ""), ("check this shot before i render", C, ""),
    ("check the shot before we render it", C, ""), ("check this shot before rendering", C, ""),
    ("shot check", C, ""), ("do a shot check", C, ""), ("run a check on this shot", C, ""),
    ("/check", C, ""), ("/check /stage/karma1", C, "/stage/karma1"),
    ("is anything wrong with this shot", C, ""), ("is anything wrong with this shot?", C, ""),
    ("is there anything wrong with the shot", C, ""), ("anything wrong with this shot?", C, ""),
    ("is something wrong in this shot", C, ""), ("what's wrong with this shot", C, ""),
    ("what is wrong with my shot?", C, ""), ("Hey Synapse, is anything wrong with this shot?", C, ""),
    ("mark this look", M, ""), ("mark the look", M, ""), ("mark this look as v012", M, "v012"),
    ("Mark this look as v012.", M, "v012"), ("mark the look as v3", M, "v3"), ("mark this look called hero", M, "hero"),
    ("mark my look as lgt_v02", M, "lgt_v02"), ("mark the current look as v012", M, "v012"),
    ("please mark this look as v012", M, "v012"), ("can you mark this look", M, ""), ("remember this look", M, ""),
    ("remember this look as warm_01", M, "warm_01"), ("save this look as v012", M, "v012"),
    ("mark this as v012", M, "v012"), ("mark this shot as v012", M, "v012"), ("mark this look named dusk", M, "dusk"),
    ("what changed since v012", D, "v012"), ("What changed since v012?", D, "v012"),
    ("what's changed since v3", D, "v3"), ("what has changed since lgt_v02", D, "lgt_v02"),
    ("what changed in this shot since v012", D, "v012"), ("what changed in this look since the mark", D, ""),
    ("what changed in the shot since the mark", D, ""), ("what has changed in the scene since v012", D, "v012"),
    ("what changed on the shot since i marked it", D, ""), ("what changed from the mark", D, ""),
    ("what changed after the last mark", D, ""), ("what's different from the mark", D, ""),
    ("what's new from mark v012", D, "v012"), ("what changed from my mark called hero", D, "hero"),
    ("what changed since mark v012", D, "v012"), ("what changed since mark lgt_02", D, "lgt_02"),
    ("what changed since mark hero", D, "hero"), ("what changed after i marked it", D, ""),
    ("what changed since sh010_v012", D, "sh010_v012"), ("what changed since lgt_v02_b", D, "lgt_v02_b"),
    ("compare this look with v011", D, "v011"), ("compare this shot with mark lgt_02", D, "lgt_02"),
    ("compare the shot against the mark called hero", D, "hero"),
    ("what changed since the last mark", D, ""), ("what changed since my mark", D, ""),
    ("what changed since i marked it", D, ""), ("what changed since the mark called hero", D, "hero"),
    ("what changed since i marked hero", D, "hero"), ("what is different since v012", D, "v012"),
    ("what's new since mark v012", D, "v012"), ("show me what changed since v012", D, "v012"),
    ("list the changes since v012", D, "v012"), ("compare this shot with v012", D, "v012"),
    ("compare the look to v3", D, "v3"), ("compare this shot with the last mark", D, ""),
    ("/changes", D, ""), ("/changes v012", D, "v012"), ("/changes hero", D, "hero"),
]

NOT_OURS = [
    "what changed in usd 25?", "what changed in houdini 22", "what changed since houdini 20",
    "what changed since yesterday", "what changed since lunch", "what changed since h22", "what changed since usd25",
    "what changed since 25.5", "what changed in the file", "what changed on this node", "what changed in karma",
    "what did you change", "what did you just change?", "did anything change?", "what changes should i make",
    "what changed and why is it darker", "what changed since v012 and put it back", "revert to v012",
    "go back to v012", "why did the shot change since v012", "check that exposure is 3", "check the exposure",
    "check this node", "check the scene", "check the scene for errors", "check this shot and fix the lights",
    "check this shot, then render it", "check this shot and render", "check this shot for noise",
    "can you fix whatever is wrong with this shot", "fix what's wrong with this shot", "is this shot too dark?",
    "is the shot ready?", "is this shot ready to render", "what's wrong with this node",
    "what's wrong with the lighting in this shot", "why is this shot so noisy", "is anything wrong with this render",
    "anything wrong with my vex?", "how should i check a shot before rendering", "what does check this shot do",
    "don't check this shot", "check this shot tomorrow", "check the shot list", "render this shot",
    "render check", "shot report", "mark this node", "mark this as done", "mark this as important",
    "mark this shot as approved", "mark all updates as read", "save this network as hero", "save this look",
    "save this shot as v012", "save the scene as v012", "mark this look as v012 and render it",
    "mark the look dev as done", "make this look warmer", "what does this look like", "compare these two nodes",
    "compare this shot with the reference", "what is different between sop and lop", "list the changes",
    "/why", "/check the lights", "/changelog", "check", "changes", "", "check this shot\nand fix it",
    'check "this shot"',
]


#: Lines artists type that must go to the model.
NOT_OURS += [
    # "what changed" with no "since when" is a question about anything
    "what changed", "what changed?", "What's changed?", "so what changed", "ok what changed", "what has changed",
    "what has changed in the scene", "what have changed", "what changed in this scene?", "what changed in this shot",
    "what changed in this look", "what changed in the shot", "what changed in the look", "what changed with my shot",
    "so what changed in the shot?", "show me the changes", "show me what changed", "list what changed",
    "compare this shot", "compare this look", "what's new", "what is different",
    # "from" and "after" are about two things unless they say mark
    "what's different from sphere1", "what's new from box1", "what changed from frame1", "what changed after step2",
    "what is different from karma1", "what changed from v012", "what changed after v3", "what's different from v2",
    "show me what changed after merge3", "list the changes from copy1",
    # a node's name, a year or a release is no mark
    "what changed since sphere1", "what changed since karma1", "what changed since box1", "what changed since frame12",
    "what changed since step2", "what changed since take2", "show me what changed since copy1", "what changed since 2024",
    "what changed since v22.0", "what changed since 22.0.508", "what changed since version 2", "what changed since rev3",
    "what changed since hero", "what changed since this morning", "what's new since solaris2", "what's new since v20",
    # a pronoun, an article or a day is no name
    "what changed since mark it", "since mark it", "what changed since marked done", "what changed since mark the",
    "what changed since the mark it", "what changed since mark yesterday", "what changed since i marked a light",
    "mark this look as it", "mark this look called that",
    # other things to compare, and other things to mark
    "compare this look to cam2", "compare the look to shot2", "compare this shot with sphere1",
    "mark the shot as final2", "mark this as rev1ewed", "mark this as p1", "remember this look as it is",
]


def test_there_are_enough_of_both():
    assert len(OURS) >= 60 and len(NOT_OURS) >= 120


@pytest.mark.parametrize("line, action, value", OURS)
def test_ours(line, action, value):
    got = shot.read(line)
    assert got is not None and got.action == action
    assert got.values.get("node" if action == C else "name", "") == value
    routed = reader.read(line, World(read=False))
    assert (routed.route, routed.action) == (reader.ACT, action)
    assert reader.might(line)


@pytest.mark.parametrize("line", NOT_OURS)
def test_not_ours(line):
    assert shot.read(line) is None
    assert reader.read(line, World(read=False)).action not in shot.ACTIONS


def test_no_line_starts_a_render_or_a_fix():
    assert {shot.read(line).action for line, _a, _v in OURS} == {C, M, D}
    assert all(ACTIONS[a].risk == "look" for a in (C, D))
    assert all(ACTIONS[a].risk == "consent" for a in (shot.COOK, shot.REPLACE, shot.OFFER))


@pytest.mark.parametrize("name", ["v012", "lgt_v02", "sh010_v012", "hero", "lgt_02", "keep1", "look_1226_1810", "v012_2",
                                  "v012.2"])
def test_the_line_a_reply_offers_asks_for_that_mark(name):
    said = shot.ask_since(name)
    assert shot.read(said).values == {"name": name}
    assert ("mark " in said) == (name not in ("v012", "lgt_v02", "sh010_v012", "v012_2"))


@pytest.mark.parametrize("name", ["it", "two words"])
def test_a_name_that_can_not_be_typed_is_not_offered(name):
    assert shot.ask_since(name) == "what changed since the mark"
    assert shot.read("what changed since the mark").action == D
