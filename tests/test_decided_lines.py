"""About 1,400 decided lines, held against the guard that 5.115.0 sets for them.

``decided_lines/lines.json``: the line, an order that asks for its value, node names it needs, the numbers that are right
for that order (null where nobody judged it), and 5.115.0's guard. A guard may be the same as 5.115.0's, or missing, or one
of ``decided_lines/repaired.json``, a list made by hand. A value handed on is a right one, or there is none.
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


@pytest.mark.parametrize("guarded", [True, False])
def test_a_value_handed_on_is_right_or_there_is_none(guarded):
    wrong, given = [], 0
    for said, order, extra, right, _published in LINES:
        if right is None:
            continue
        there = _scene(extra)
        row = {"id": "0", "decision": said, "scope": "scene", "typed": True, "guards": list(decision_guard.find(there, said).targets) if guarded else []}
        for use in U.pick(order, [row], [U.Node(n.path(), n.kind.split("::")[0], tuple(n.values)) for n in there]):
            given += bool(use.want)
            if any(v not in right for v in use.want.values()):
                wrong.append((said, order, use.node, use.want))
    assert not wrong
    assert given > (600 if guarded else 200)


def test_the_lists_hold_what_they_say():
    lines = {row[0]: row for row in LINES}
    assert len(LINES) > 1300 and set(REPAIRED) <= set(lines)
    assert not [said for said, held in REPAIRED.items() for slot, amounts in held.items() if lines[said][4].get(slot) == amounts]
