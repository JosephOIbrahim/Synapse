"""About 2,700 decided lines, held against the guard that 5.115.0 sets for them.

``decided_lines/lines.json``: the line, an order that asks for its value, node names it needs, the numbers that are right
for that order (null where nobody judged it), and 5.115.0's guard. A guard may be the same as 5.115.0's, or missing, or one
of ``decided_lines/repaired.json``, a list made by hand. A value handed on is a right one and stands in the guard, or there
is none.
"""
import json
from pathlib import Path

import pytest

from synapse.prompts import decision_uses as U
from synapse.server import decision_guard
from test_decisions_said import EXPOSURE, INTENSITY, Node

_HERE = Path(__file__).parent / "decided_lines"
LINES = json.loads((_HERE / "lines.json").read_text(encoding="utf-8"))
REPAIRED = json.loads((_HERE / "repaired.json").read_text(encoding="utf-8"))


def _node(name):
    if name.startswith("cam") or name.endswith("cam"):
        return Node("/stage/" + name, "camera", focalLength=50.0, fStop=5.6, focusDistance=5.0)
    if name.startswith("karma"):
        return Node("/stage/" + name, "karmarendersettings", samplesperpixel=64, engine="xpu", resolutionx=2048, resolutiony=858)
    return Node("/stage/" + name, "domelight::3.0" if name.startswith("dome") else "light::2.0",
                **{EXPOSURE: 0.0, INTENSITY: 1.0, "xn__inputscolorTemperature_abc": 6500.0})


def _scene(extra):
    usual = ["key", "fill", "rim", "shotcam"] + ["karma"] * (not any(n.startswith("karma") for n in extra))
    return [_node(name) for name in dict.fromkeys([*extra, *usual])]


def _amounts(target):
    return {k: target[k] for k in ("value", "low", "high") if k in target}


def _guard(there, said):
    return {"%s.%s" % (t["node"].rsplit("/", 1)[-1], (t.get("parm") or "whole").replace("xn__inputs", "").split("_")[0]): _amounts(t)
            for t in decision_guard.find(there, said).targets}


def test_every_guard_is_the_published_one_or_none_or_a_listed_repair():
    wrong = []
    for said, _order, extra, _right, published in LINES:
        for slot, amounts in _guard(_scene(extra), said).items():
            if amounts not in (published.get(slot), REPAIRED.get(said, {}).get(slot)):
                wrong.append((said, slot, amounts, published.get(slot)))
    assert not wrong


def test_a_value_handed_on_is_a_right_one_from_the_guard():
    wrong, given = [], 0
    for said, order, extra, right, _published in LINES:
        there = _scene(extra)
        nodes = [U.Node(n.path(), n.kind.split("::")[0], tuple(n.values)) for n in there]
        row = {"id": "0", "decision": said, "scope": "scene", "typed": True, "guards": list(decision_guard.find(there, said).targets)}
        held = {(t["node"], t.get("parm")): _amounts(t) for t in row["guards"]}
        for use in U.pick(order, [row], nodes):
            given += bool(use.want)
            if use.want and (use.want != held.get((use.node, use.parm)) or right is not None and any(v not in right for v in use.want.values())):
                wrong.append((said, order, use.node, use.want))
        if any(use.want for use in U.pick(order, [{**row, "guards": []}], nodes)):
            wrong.append((said, order, "without a guard"))
    assert not wrong
    assert given > 600


@pytest.mark.parametrize("newest,older,node,value", [
    ("the key, fill and rim exposure stay at 4", "the key exposure stays at 1", "key", 4.0),
    ("exposure 4 on the key and fill", "the key exposure stays at 1", "key", 4.0),
    ("the key exposure stays at 1", "the key, fill and rim exposure stay at 4", "fill", 4.0),
    ("exposure 3 on the key and fill", "all lights stay at exposure 1", "rim", 1.0),
    ("the key on the fill side stays at exposure 4", "the key exposure stays at 1", "key", None),
    ("the key, not the fill, stays at exposure 4", "the key exposure stays at 1", "key", None),
    ("key exposure 3, fill exposure 2", "the key exposure stays at 1", "key", None),
    ("the key exposure stays at 3, 2 above the fill", "the key exposure stays at 1", "key", None),
    ("the key exposure \u2014 2", "the key exposure stays at 1", "key", None),
    ("the key exposure is no longer locked at 3", "the key exposure stays at 3", "key", None),
    ("the fill is free, the key stays at exposure 3", "the fill exposure stays at 1", "fill", None)])
@pytest.mark.parametrize("guarded", [True, False])
def test_an_older_value_stays_out_where_the_newer_one_is_unclear(newest, older, node, value, guarded):
    there = _scene([])
    rows = [{"id": str(i), "decision": said, "scope": "scene", "typed": True, "guards": list(decision_guard.find(there, said).targets) if guarded else []}
            for i, said in enumerate((newest, older))]
    nodes = [U.Node(n.path(), n.kind.split("::")[0], tuple(n.values)) for n in there]
    for order in ("set the %s back to the approved level" % node, "set all lights back to the approved level"):
        got = [u.want for u in U.pick(order, rows, nodes) if u.want and u.node == "/stage/" + node]
        assert got in ([], [{"value": value}]) and (value is None or got or not guarded), order


def test_the_lists_hold_what_they_say():
    lines = {row[0]: row for row in LINES}
    assert len(LINES) > 1300 and set(REPAIRED) <= set(lines)
    assert not [said for said, held in REPAIRED.items() for slot, amounts in held.items() if lines[said][4].get(slot) == amounts]
