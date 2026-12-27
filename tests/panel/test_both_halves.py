"""The whole turn: a two-part question reaches the model with both things said (panel/both_halves.py)."""
from synapse.panel import both_halves
from tests.panel.test_read_first import scene, turn  # noqa: F401 -- fixtures


def test_a_two_part_question_reaches_the_model_marked(turn, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SYNAPSE_READ_FIRST", "0")
    ran = turn("what size does it render at and through which camera?", ["1280 x 720."], "/stage")
    assert both_halves.HELD in ran.first and "would use: " in ran.first


def test_an_order_gets_neither(turn, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SYNAPSE_READ_FIRST", "0")
    ran = turn("add a box and a grid", ["Done."], "/stage")
    assert both_halves.HELD not in ran.first and both_halves.TWO not in ran.first and "would use: " not in ran.first
