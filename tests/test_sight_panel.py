"""Where the panel looks: before the first change, after the reply, never into the conversation."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

_HERE = Path(__file__).resolve().parent
for _p in (str(_HERE.parent), str(_HERE.parent / "python"), str(_HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from synapse.panel.history_view import split_scene  # noqa: E402
from synapse.panel.system_prompt import build_system_prompt  # noqa: E402
from synapse.scene_recipes.reader import Change  # noqa: E402
from synapse.sight.contract import CHANGED, SightNote  # noqa: E402
from test_worker_round_cap import _Script, _call, _emitted, _loop, _worker, claude_worker_module  # noqa: E402,F401

LINE = "In the viewport, not a render: brighter on /World/lamp, left of the picture (12% of it)."


class Sight:
    def __init__(self, note=SightNote(CHANGED, (LINE,))):
        self.note, self.calls = note, []

    def before(self):
        self.calls.append("before")

    def closing(self, **how):
        self.calls.append(how)
        return self.note


def _seen(module, sight, changes=(), abort=False):
    return module.ClaudeWorker._look_after(NS(_sight=sight, _abort=abort), changes)


def test_the_block_is_built_from_the_note_and_the_receipts_changes(claude_worker_module):  # noqa: F811
    sight = Sight()
    text = _seen(claude_worker_module, sight, [
        Change("added", "/stage/new", ""), Change("retyped", "/stage/other", ""),
        Change("removed", "/stage/old", ""), Change("parm", "/stage/lamp", "")])
    assert text == "### In the picture\n- " + LINE
    assert sight.calls == [{"cancelled": False, "added": ["/stage/new", "/stage/other"],
                            "removed": ["/stage/old"], "changed": ["/stage/lamp"]}]
    assert _seen(claude_worker_module, None) is None and _seen(claude_worker_module, Sight(None)) is None


def test_names_that_could_act_as_markup_are_quoted(claude_worker_module):  # noqa: F811
    note = SightNote(CHANGED, ("brighter on /World/<b>x</b>",))
    assert _seen(claude_worker_module, Sight(note)).endswith("- `brighter on /World/<b>x</b>`")


def _turn(steps, **over):
    script = _Script(steps)
    worker, _ = _worker(script)
    worker._sight = Sight()
    worker._look_after = lambda changes: "### In the picture\n- " + LINE
    worker.__dict__.update(over)
    return worker


def test_the_artist_sees_it_after_the_reply_and_no_model_is_sent_it():
    worker = _turn([("end_turn", [{"type": "text", "text": "Done."}], "Done.")])
    _loop()(worker, "key")
    assert _emitted(worker) == "Done.\n\n### In the picture\n- " + LINE
    # 5.109: stored under the reply, so a reopened chat shows it.
    from synapse.panel.history_view import lines_of, neutral_endings
    assert LINE in str(lines_of(worker._messages[-1]))
    assert LINE not in str(neutral_endings(worker._messages))


def test_what_the_shot_holds_is_stored_like_the_picture_line():
    from synapse.panel.history_view import lines_of, neutral_endings
    said = "### In the scene when this finished\n- 3 objects, all with a material."
    worker = _turn([("end_turn", [{"type": "text", "text": "Done."}], "Done.")], _shot_after=lambda watch: said)
    _loop()(worker, "key")
    assert _emitted(worker) == "Done.\n\n" + said + "\n\n### In the picture\n- " + LINE
    assert [line["text"] for line in lines_of(worker._messages[-1])] == [said, "### In the picture\n- " + LINE]
    assert "3 objects" not in str(neutral_endings(worker._messages))


def test_a_turn_that_fails_still_ends_the_look():
    worker = _turn([("tool_use", [_call(0)], None)], _execute_tool_block=Mock(side_effect=RuntimeError("gone")))
    with pytest.raises(RuntimeError):
        _loop()(worker, "key")
    assert worker._sight.calls == [{"cancelled": True}]


def test_the_look_comes_after_the_scene_read_and_before_the_call():
    source = Path(_HERE.parent, "python/synapse/panel/claude_worker.py").read_text(encoding="utf-8")
    assert source.index("turn_watch.before(tool_name") < source.index("self._look_before()") \
        < source.index("mcp_result = try_mcp_tool_call(tool_name, dispatch_args)")


def test_the_next_prompt_carries_the_line_and_a_small_model_gets_it_with_the_message():
    system = build_system_prompt({"network": "/stage", "picture": LINE})
    assert "- " + LINE in system
    rest, scene = split_scene(system)
    assert LINE in scene and LINE not in rest
    assert build_system_prompt({"network": "/stage", "picture": ""}) == build_system_prompt({"network": "/stage"})
