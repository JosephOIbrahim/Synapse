"""The value a setting had before a write reaches the model, now and in later turns.

"Not that one, the other": a model that isn't told what the first setting was puts it back to
a guess.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from synapse.panel import history_view as hv  # noqa: E402
from synapse.panel import value_before  # noqa: E402
from synapse.panel.model_reply import shape_tool_results  # noqa: E402
from test_set_parm_batch import LIGHTTYPE, _install, _light, _P, _set  # noqa: E402

RECEIPT = ("### Changes this turn in /stage and /obj\n%d changes read from the scene.\n\nChanged\n%s\n\n"
           "Ctrl+Z steps back through these changes. It may take more than one.")


@pytest.fixture(autouse=True)
def _fresh():
    hv.reset()
    yield
    hv.reset()


# -- what a write answers -----------------------------------------------------

def test_a_write_says_what_the_setting_was(monkeypatch):
    parms = _light(tx=_P("tx", 1.75))
    handlers, _ = _install(monkeypatch, parms, {"t": ["tx", "ty", "tz"]})
    assert _set(handlers, parm="tx", value=4.0)["value_before"] == 1.75
    assert _set(handlers, parms={"tx": 8.0, "ty": 9.0})["value_before"] == {"tx": 4.0, "ty": 0.0}
    from synapse.server import parm_write
    assert parm_write._value_before([parms["tx"], parms["ty"]], [1.0, 9.0], True) == {"value_before": [1.0, 9.0]}


def test_a_write_that_changes_nothing_says_nothing(monkeypatch):
    handlers, _ = _install(monkeypatch, _light(tx=_P("tx", 4.0)))
    assert "value_before" not in _set(handlers, parm="tx", value=4.0)


def test_a_menu_is_named_by_its_entry(monkeypatch):
    parms = _light()
    parms["lighttype"].parmTemplate = lambda: SimpleNamespace(
        type=lambda: SimpleNamespace(name=lambda: "Menu"), menuItems=lambda: LIGHTTYPE, menuLabels=lambda: LIGHTTYPE)
    parms["lighttype"].evalAsString = lambda: str(parms["lighttype"].eval())
    handlers, _ = _install(monkeypatch, parms)
    assert _set(handlers, parm="lighttype", value="UsdLuxDiskLight")["value_before"] == "point"


def test_a_link_and_an_unreadable_setting(monkeypatch):
    from synapse.server import parm_authored, parm_write
    linked = _P("a", 2.0)
    monkeypatch.setattr(parm_authored, "link_text", lambda parm: 'ch("../rig/key")')
    assert parm_write._held(linked) == 'linked: ch("../rig/key")'
    assert parm_write._value_before([linked], [parm_write._UNREAD], False) == {}


# -- what the model reads -----------------------------------------------------

def _turn(result, lines, ask="set the light to 4"):
    return [
        {"role": "user", "content": ask},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "houdini_set_parm",
                                           "input": {"node": "/stage/key", "parm": "exposure", "value": 4.0}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": json.dumps(result)}]},
        {"role": "assistant", "content": [{"type": "text", "text": "Done."},
                                          hv.receipt_block(RECEIPT % (len(lines), "\n".join(lines)), "turn")]},
    ]


WROTE = {"node": "/stage/key", "parm": "exposure", "observed": 4.0, "value_before": 1.75}
NEXT = {"role": "user", "content": "not that one, the other"}


def test_the_next_message_carries_the_values_from_before():
    messages = _turn(WROTE, ['- Parameter on /stage/key: exposure is "4.0", was "1.75"']) + [NEXT]
    assert value_before.line(messages) == (
        "Changed by the request before this one: /stage/key exposure is 4.0, before 1.75")


def test_a_default_is_given_as_its_number_when_the_write_read_it():
    listed = ["- Parameter on /stage/key: exposure is \"4.0\", was at its default",
              "- Parameter on /stage/fill: `_mine is \"2\", was at its default`"]
    said = value_before.line(_turn(WROTE, listed) + [NEXT])
    assert "/stage/key exposure is 4.0, before 1.75" in said
    assert "/stage/fill _mine is 2, before at its default" in said


def test_the_first_write_of_a_turn_counts_also_in_a_batch():
    twice = {"results": [WROTE, dict(WROTE, observed=5.0, value_before=4.0)]}
    said = value_before.line(_turn(twice, ['- Parameter on /stage/key: exposure is "5.0", was at its default']) + [NEXT])
    assert "is 5.0, before 1.75" in said


def test_only_the_request_right_before_counts_and_only_settings():
    turn = _turn(WROTE, ['- Parameter on /stage/key: exposure is "4.0", was "1.75"'])
    asked = [{"role": "user", "content": "what is in here?"}, {"role": "assistant", "content": "A light."}]
    assert value_before.line(turn + asked + [NEXT]) == ""
    assert value_before.line(_turn(WROTE, ["- Added /stage/glow: light"]) + [NEXT]) == ""
    assert value_before.line([NEXT]) == "" and value_before.line(None) == "" and value_before.line(turn) == ""


def test_a_long_list_is_cut():
    listed = ['- Parameter on /stage/n%d: tx is "1", was "2"' % i for i in range(9)]
    said = value_before.line(_turn(WROTE, listed) + [NEXT])
    assert said.count("tx is") == value_before.SHOWN and said.endswith("and 3 more")


def test_the_worker_puts_it_on_the_scene_line():
    from synapse.panel import named_node
    worker = SimpleNamespace(
        _system="You help.\n\n## Current Scene Context\n\n- Network: /stage\n- Frame: 1",
        _messages=_turn(WROTE, ['- Parameter on /stage/key: exposure is "4.0", was "1.75"']) + [NEXT],
        _asked=lambda: "not that one, the other")
    named_node.name_what_is_there(worker)
    _rest, scene = hv.split_scene(worker._system)
    assert "exposure is 4.0, before 1.75" in scene


def test_a_shortened_history_keeps_the_value():
    long = dict({"node": "/stage/key", "parm": "exposure", "note": "x" * 200}, value_before=1.75)
    lines = hv._note_lines(_turn(long, []), 0, 4)
    call = next(text for kind, text in lines if kind == "call")
    assert '"value_before": 1.75' in call
    assert hv._value_before('{"value_before": "a \\"b\\", c", "x": 1}') == '"value_before": "a \\"b\\", c"'
    assert hv._value_before('{"value_before": [1.0, 2.0], "x": 1}') == '"value_before": [1.0, 2.0]'


def test_the_small_model_reads_it_in_the_result():
    big = dict(WROTE, extra={"k%d" % i: "y" * 200 for i in range(40)})
    [block] = shape_tool_results([{"type": "tool_result", "tool_use_id": "a", "content": json.dumps(big)}],
                                 small_window=True)
    assert json.loads(block["content"])["value_before"] == 1.75
