"""The whole turn: a question for a number reaches the model with the finished count, and a wrong reply is told (panel/counted.py)."""
from synapse.panel import counted
from tests.panel.test_read_first import scene, turn  # noqa: F401 -- fixtures


def test_the_count_goes_with_the_question(turn, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SYNAPSE_READ_FIRST", "0")
    ran = turn("how many points are there in the end?", ["There are 98765 points."], "/obj")
    assert "SYNAPSE counted the finished scene" in ran.first or counted.CANNOT in ran.first
    assert ran.shown.count("Check: ") == 1


def test_an_order_is_left_alone(turn, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SYNAPSE_READ_FIRST", "0")
    ran = turn("scatter 500 points on the grid", ["Done."], "/obj")
    assert "SYNAPSE counted" not in ran.first and "Check: SYNAPSE" not in ran.shown


def test_a_reply_with_the_counted_number_gets_no_line():
    from types import SimpleNamespace
    worker = SimpleNamespace(_asked=lambda: "how many are over 100?", _counted=SimpleNamespace(lines=["/obj/a/b2: 1,204 points, 9 primitives"], missing=[]))
    assert counted.note(worker, "Yes, over 100: **1204** points on /obj/a/b77.") == ""
    assert counted.note(worker, "Yes.") == "" and "1,204" in counted.note(worker, "It has 5,000 points.")
    worker._asked = lambda: "both lights still on at 7?"      # not surely a question for a number: no line
    assert counted.note(worker, "Try 3.") == ""
    worker._asked = lambda: "how many points?"
    worker._counted = SimpleNamespace(lines=[], missing=["/obj/a/b: it needs a simulation"])
    assert "is not read from it" in counted.note(worker, "About 400 points.")
