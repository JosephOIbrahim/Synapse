"""A light's new Exposure counts as stated when the line also says why, and only that number may be written."""
from types import SimpleNamespace

import pytest

from synapse.panel import exposure_hold


def written(line, light, value):
    worker = SimpleNamespace()
    exposure_hold.bind(worker, line, SimpleNamespace())
    return not exposure_hold.blocks(worker, "houdini_set_parm", {"node": "/stage/" + light, "parm": "xn__inputsexposure_vya", "value": value})


@pytest.mark.parametrize("line,light,value", [
    ("take the rim up to 7 so its the strongest thing", "rim", 7), ("crank the fill up to 5 so it really reads from that side", "fill", 5),
    ("key up half a stop to 6", "key", 6), ("the rim feels weak, bump it to 6", "rim", 6), ("to separate him from the wall set the rim to 6", "rim", 6),
    ("take the rim from 4 to 5.5 for a cleaner edge", "rim", 5.5), ("set the key exposure to 6.5 so the robot isn't lost", "key", 6.5),
    ("can you drop the sky to 0.2 so it doesn't wash out?", "sky", 0.2), ("rim 6 so the shape pops", "rim", 6)])
def test_a_reason_does_not_hide_the_value(line, light, value):
    assert written(line, light, value) and not written(line, light, value + 1)
    assert not exposure_hold.refuse_request(SimpleNamespace(), line)


@pytest.mark.parametrize("line", [
    "blast the rim, 8 stops, i want it glowing", "rim at 7 is too hot so take it down", "i set the key to 7 so it pops", "push the key 2 stops so it reads",
    "leave the key at 7 because lookdev signed off", "rim to 7 so it pops, actually no", "should the key be 7 so it reads?", "key at 7 so it clips",
    "key to 7 or maybe 6 so it's strong", "don't take the key to 7 because it clips", "rim down 1 so it calms down", "raise the key by 7 so it reads"])
def test_no_final_value_stays_no_value(line):
    assert not any(written(line, light, v) for light in ("key", "rim") for v in (1, 2, 6, 7, 8))
