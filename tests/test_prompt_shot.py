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
    ("what changed", D, ""), ("what changed?", D, ""), ("what has changed", D, ""), ("what's changed?", D, ""),
    ("what changed since v012", D, "v012"), ("What changed since v012?", D, "v012"),
    ("what's changed since v3", D, "v3"), ("what has changed since lgt_v02", D, "lgt_v02"),
    ("what changed in this shot since v012", D, "v012"), ("what changed in the shot", D, ""),
    ("what changed since the last mark", D, ""), ("what changed since my mark", D, ""),
    ("what changed since i marked it", D, ""), ("what changed since the mark called hero", D, "hero"),
    ("what changed since i marked hero", D, "hero"), ("what is different since v012", D, "v012"),
    ("what's new since v012", D, "v012"), ("show me what changed since v012", D, "v012"),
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


def test_there_are_enough_of_both():
    assert len(OURS) >= 60 and len(NOT_OURS) >= 60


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
