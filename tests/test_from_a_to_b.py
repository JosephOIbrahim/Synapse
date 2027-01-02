"""A decision that names a span, "from A to B", guards that span or nothing, never a part of one of its numbers."""
import pytest

from test_decided_lines import _guard, _scene

KEY, LENS, STOP = "key.exposure", "shotcam.focalLength", "shotcam.fStop"
SAMPLES, WARM, LEVEL = "karma.samplesperpixel", "key.colorTemperature", "key.intensity"


def _span(low, high):
    return {"low": low, "high": high}


SETTINGS = [
    ("the lens", "35", "50", " mm", LENS, _span(35, 50)),
    ("the f-stop", "2.8", "11", "", STOP, _span(2.8, 11)),
    ("the f-stop", "f/4", "f/11", "", STOP, _span(4, 11)),
    ("samples", "64", "128", "", SAMPLES, _span(64, 128)),
    ("the key color temperature", "5600", "6500", "k", WARM, _span(5600, 6500)),
    ("the key exposure", "2", "3", "", KEY, _span(2, 3)),
    ("the key exposure", "10", "12", "", KEY, _span(10, 12)),
    ("the key exposure", "2.5", "4", "", KEY, _span(2.5, 4)),
    ("the key exposure", "minus 10", "10", "", KEY, _span(-10, 10)),
    ("the key exposure", "-10", "10", "", KEY, _span(-10, 10)),
    ("the key exposure", "negative 10", "minus 2", "", KEY, _span(-10, -2)),
    ("the key exposure", "-1", "+1", "", KEY, _span(-1, 1)),
    ("the key exposure", "+1", "+3", "", KEY, _span(1, 3)),
    ("the key exposure", "ten", "twelve", "", KEY, _span(10, 12)),
    ("the key intensity", "50", "80", "%", LEVEL, _span(.5, .8)),
    ("the lens", "minus 35", "50", " mm", LENS, None),          # no camera has that
    ("the f-stop", "minus 12", "16", "", STOP, None),
]
FORMS = ["{n} stays from {a} to {b}{u}", "{n} stays from {a}{u} to {b}{u}", "{n} can be anywhere from {a} to {b}{u}",
         "{n} is locked from {a} to {b}{u}, signed off", "keep {n} from {a}{u} to {b}{u}", "{n} ranges from {a} to {b}{u}, no exceptions",
         "{n} stays from {a}{u} through {b}{u}", "{n} stays from {a}{u} - {b}{u}", "{n} stays from {a}{u} all the way to {b}{u}",
         "{n} stays from about {a} to {b}{u}", "{n} stays from {a}{u} to about {b}{u}", "{n} stays between {a} and {b}{u}",
         "{n} stays {a} to {b}{u}", "{n} stays within {a} to {b}{u}"]


@pytest.mark.parametrize("form", FORMS)
def test_the_whole_span_is_guarded(form):
    wrong = []
    for name, a, b, unit, slot, span in SETTINGS:
        said = form.format(n=name, a=a, b=b, u=unit)
        if _guard(_scene([]), said) != ({slot: span} if span else {}):
            wrong.append((said, _guard(_scene([]), said)))
    assert not wrong


@pytest.mark.parametrize("said, guard", [
    ("the key exposure goes from 10 to 12", {KEY: {"value": 12}}),              # it went there
    ("the f-stop was brought from f/4 to f/11, locked", {STOP: {"value": 11}}),
    ("the key intensity goes from 50% to 80%", {LEVEL: {"value": .8}}),
    ("the key exposure stays at 12, up from 10", {KEY: {"value": 12}}),
    ("the key exposure stays at 3 from 1001 to 1100", {KEY: {"value": 3}}),     # those are frames
    ("the key exposure stays at 3 from 9 to 12", {KEY: {"value": 3}}),
    ("from 1001 to 1100 the key exposure is 3", {KEY: {"value": 3}}),
    ("from 10 to 12 am the key exposure is 3", {KEY: {"value": 3}}),
    ("the lens stays from 35 to 50 mm and the f-stop stays from 4 to 8", {LENS: _span(35, 50), STOP: _span(4, 8)}),
    ("the lens stays from 50 to 35 mm", {LENS: _span(35, 50)}),
    ("the key temperature stays from 3,200 to 5,600", {WARM: _span(3200, 5600)}),
    ("the key exposure stays from 10-12", {KEY: _span(10, 12)}),
    ("the key exposure stays from 10 to 12.", {KEY: _span(10, 12)}),
])
def test_what_else_the_line_says(said, guard):
    assert _guard(_scene([]), said) == guard


@pytest.mark.parametrize("said", [
    "the key exposure never goes from 2 to 3", "the key exposure from 10 to 12 is banned", "the key exposure was 10 to 12",
    "the key intensity stays from 0.2 to 40%", "the key intensity stays from 0.5 to 100%",
    "the lens was 35mm to 50mm", "the lens goes from 35 to minus 50 mm", "the lens is locked from 35 to 50 mm, approved 12/14",
    "client on 12/14: the lens stays from 35 to 50 mm", "the key exposure stays from 10 to 12, ideally 11",
    "the key exposure stays from 2 to 3, never above 4", "the key exposure stays from 10 to 12 or 14",
    "the key exposure stays from 10 to 12 frames", "samples stay from 1k to 2k", "the key color temperature stays from 5.6k to 6.5k",
    "focus distance stays from 50 cm to 2 m", "the lens stays from 35 to 35 mm"])
def test_nothing_is_guarded_when_the_span_cannot_be_told(said):
    assert _guard(_scene([]), said) == {}
