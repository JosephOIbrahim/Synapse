"""Only an order to change exposure waits for a value. "Leave it" goes on, with the exposure shut to the model."""
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from synapse.panel import exposure_hold as hold

DATA = Path(__file__).resolve().parent / "data/prompts/exposure_lines.jsonl"
LINES = [pytest.param(row["line"], row["want"], id=row["line"])
         for row in map(json.loads, DATA.read_text(encoding="utf-8").splitlines())]
KEY = {"node": "/stage/key", "parm": "xn__inputsexposure_vya", "value": 3}
KEY_INTENSITY = {"node": "/stage/key", "parm": "xn__inputsintensity_i0a", "value": 3}
OTHER_WORK = {"node": "/stage/ground", "parm": "sx", "value": 3}


def exposure_route(line):
    """What happens to the line, and then what the model may do in that turn."""
    if hold.refuse_request(SimpleNamespace(), line):
        return "hold"
    worker = SimpleNamespace()
    hold.bind(worker, line, SimpleNamespace())
    number = re.search(r"-?\d+(?:\.\d+)?", line)          # a value turn takes only the numbers in the line
    value = float(number.group()) if number else 3
    exposure, intensity, other = (hold.blocks(worker, "houdini_set_parm", dict(given, value=value))
                                  for given in (KEY, KEY_INTENSITY, OTHER_WORK))
    return {(True, True, True): "read", (False, False, False): "value", (True, True, False): "leave"}.get(
        (exposure, intensity, other), "exposure %s, intensity %s, other %s" % (exposure, intensity, other))


@pytest.mark.parametrize("line, want", LINES)
def test_exposure(line, want):
    assert exposure_route(line) == want


@pytest.mark.parametrize("line", ["don't touch the exposure, make the ground bigger", "don't set the exposure to 5"])
def test_a_leave_it_line_keeps_every_way_to_the_brightness_shut(line):
    worker = SimpleNamespace(_request_scope=SimpleNamespace(covers=lambda node: node == "/stage/new"))
    hold.bind(worker, line, SimpleNamespace())
    graph = {"nodes": [{"type": "light", "parms": {"exposure": 2}}]}
    script = {"code": "hou.node('/stage/key').parm('xn__inputsintensity_i0a').set(0.2)"}
    assert hold.blocks(worker, "synapse_solaris_build_graph", graph) and hold.blocks(worker, "houdini_execute_python", script)
    assert not hold.blocks(worker, "houdini_create_node", {"parent": "/stage", "type": "grid"})
    assert not hold.blocks(worker, "houdini_set_parm", dict(KEY, node="/stage/new"))       # a light made now has none to keep
    assert "says to leave the exposure" in hold.refusal(worker) and hold.reason(worker) == "exposure_left_alone"


def test_an_intensity_with_its_number_is_still_set():
    worker = SimpleNamespace()
    hold.bind(worker, "don't touch the exposure, set the key intensity to 4", SimpleNamespace())
    assert hold.blocks(worker, "houdini_set_parm", KEY) and not hold.blocks(worker, "houdini_set_parm", dict(KEY_INTENSITY, value=4))
    assert hold.blocks(worker, "houdini_set_parm", KEY_INTENSITY)       # 3 is nobody's number


def test_a_leave_it_line_puts_nothing_on_hold_for_the_next_one():
    panel = SimpleNamespace(_exposure_deferred=True)
    hold.accepted(panel, "leave the exposure, make the ground bigger")
    assert panel._exposure_deferred is False and not hold.refuse_request(panel, "do that again")


@pytest.mark.parametrize("line", ["exposure on the rims got a nod in dailies", "anything lit at the factory exposure?",
                                  "the rim exposure sits nicely", "would opening up exposure cost render time"])
def test_a_line_that_orders_nothing_goes_on_with_the_exposure_shut(line):
    """Taking such a line wrong costs a sentence, never a light."""
    assert exposure_route(line) in ("read", "leave")


@pytest.mark.parametrize("line", ["nudge the key exposure upwards", "incraese the exposure", "key exposure to two", "exposure up please", "one more stop on key light",
                                  "make the new light dimmer", "add half a stop on the rim"])
def test_an_order_without_a_value_still_waits(line):
    assert exposure_route(line) == "hold"


def test_an_unclear_line_is_not_told_that_it_said_to_leave_the_exposure():
    worker = SimpleNamespace()
    hold.bind(worker, "the rim exposure sits nicely", SimpleNamespace())
    assert hold.blocks(worker, "houdini_set_parm", KEY) and hold.refusal(worker) == hold.UNCLEAR_STOP


@pytest.mark.parametrize("line", [
    "set the roughness to 0.4 with the exposure unchanged", "set samples to 64 and avoid touching the exposure",
    "rotate the key to 45, ignore exposure", "the exposure should not be set to 5", "set ground to 5 (exposure as is)"])
def test_a_number_for_something_else_opens_no_exposure(line):
    assert exposure_route(line) != "value"
    worker = SimpleNamespace()
    hold.bind(worker, line, SimpleNamespace())
    assert all(hold.blocks(worker, "houdini_set_parm", dict(KEY, value=v)) for v in (0.4, 3, 5, 45, 64))


def test_a_stated_value_is_the_only_one_written():
    worker = SimpleNamespace()
    hold.bind(worker, "set the key exposure to 2 and the fill exposure to -1.5", SimpleNamespace())
    writes = [{"node": "/stage/key", "parms": {KEY["parm"]: v}} for v in (2, 2.0, -1.5, 3)]
    assert [hold.blocks(worker, "houdini_set_parm", w) for w in writes] == [False, False, False, True]


@pytest.mark.parametrize("line, value, held", [
    ("set the key exposure to 3", 3.0, False), ("set the key exposure to 3", "3", False), ("set the key exposure to 3", "9", True),
    ("set the key exposure to 3", [9.0], True), ("set the key exposure to -2", -2, False), ("set the key exposure to -2", 2, True),
    ("set the key exposure to minus 2", -2, False)])
def test_only_the_stated_number_is_written_in_any_spelling(line, value, held):
    worker = SimpleNamespace()
    hold.bind(worker, line, SimpleNamespace())
    write = {"node": "/stage/key", "parm": "xn__inputsexposure_vya", "value": value}
    assert bool(hold.blocks(worker, "houdini_set_parm", write)) is held


def test_a_new_light_set_against_one_that_is_there_leaves_that_one_shut():
    worker = SimpleNamespace(_request_scope=SimpleNamespace(covers=lambda path: path == "/stage/light2"))
    hold.bind(worker, "add one more light, a bit dimmer than the key", SimpleNamespace())
    on = lambda node, parm: hold.blocks(worker, "houdini_set_parm", {"node": node, "parm": parm, "value": 1.0})
    for parm in ("xn__inputsexposure_vya", "xn__inputsintensity_i0a"):
        assert on("/stage/key", parm) and not on("/stage/light2", parm)
    assert not hold.blocks(worker, "houdini_create_node", {"parent": "/stage", "type": "light"})
