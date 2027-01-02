"""The setting that the artist confirmed stands beside a decision wherever a model is given it.

"The key stays at 5.5" names no setting, and a model that got only those words once wrote the 5.5 of an
Exposure into the Intensity.
"""
import json

import pytest

from synapse.panel import decision_action, prompt_drive, restore
from test_decisions_said import EXPOSURE, INTENSITY, moved, standing, studio  # noqa: F401 -- fixtures
from test_prompt_panel import panel  # noqa: F401 -- fixture

KEY = "/stage/key"


def _about(p):
    return [d["about"] for d in p.bridge.handle_decisions_standing({"about": True})["decisions"]]


def _recalled(p, query="what did we decide about the key"):
    return p.bridge.handle_memory_recall({"query": query})


@pytest.mark.parametrize("answer,key,other", [("exposure", "exposure", "intensity"), ("intensity", "intensity", "exposure")])
def test_the_answer_to_which_setting_goes_along(moved, answer, key, other):    # noqa: F811
    moved._send("The key stays at 5.5, the client signed it off")
    moved._send(answer)
    (told,) = _about(moved)
    assert told.startswith("It is about the %s of /stage/key, 5.5." % key)
    assert "It says nothing about the %s of /stage/key: leave that as it is" % other in told
    assert told in _recalled(moved)["answer_rule"]


def test_a_recall_keeps_its_matches_as_they_were(moved):    # noqa: F811
    moved._send("The key stays at 5.5, the client signed it off")
    moved._send("exposure")
    found = _recalled(moved)
    assert found["found"] and set(found["matches"][0]) == {"id", "summary", "content", "date"}
    assert "about the exposure" not in json.dumps(found["matches"])


def test_without_an_answer_the_model_is_told_that_it_is_open(moved):    # noqa: F811
    moved._send("The key stays at 5.5, the client signed it off")
    (told,) = _about(moved)
    assert told == "The artist hasn't said which setting its number is for. Ask, and set nothing from it."
    assert told in _recalled(moved)["answer_rule"]


def test_words_without_such_a_number_are_left_alone(moved):    # noqa: F811
    moved._send("we use ACEScg for the whole show, that's decided")
    assert _about(moved) == [""]


def test_what_the_model_saved_itself_was_confirmed_by_nobody(moved):    # noqa: F811
    moved.bridge.handle_memory_decide({"decision": "key exposure stays at 5.5", "reasoning": "", "source": "ai"})
    assert _about(moved) == [""] and "It is about" not in _recalled(moved)["answer_rule"]


def test_a_level_with_both_halves_decided_leaves_none_out(moved):    # noqa: F811
    row = {"typed": True, "decision": "x", "guards": [{"node": KEY, "parm": EXPOSURE, "value": 5.5}, {"node": KEY, "parm": INTENSITY, "value": 1}]}
    (told,) = moved.bridge._about([{**row, "id": "a"}]).values()
    assert "says nothing" not in told and "exposure of /stage/key, 5.5; the intensity of /stage/key, 1" in told


def test_not_settled_means_neither_value(moved):    # noqa: F811
    row = {"id": "a", "typed": True, "decision": "x", "guards": [{"node": KEY, "parm": EXPOSURE, "value": 5.5}]}
    assert not any(moved.bridge._about([{**row, "unsettled": [{"decision": "y", "newer": True}]}]).values())


def test_a_scene_that_cant_be_read_costs_only_these_words(moved, monkeypatch):    # noqa: F811
    from synapse.server import decided_settings
    moved._send("the key exposure stays at 5.5")
    monkeypatch.setattr(decided_settings, "about", lambda *a: 1 / 0)
    assert _about(moved) == [""] and _recalled(moved)["found"]


def test_the_trial_hands_it_over_with_an_order(moved, monkeypatch):    # noqa: F811
    monkeypatch.setattr(decision_action, "NEARBY", "all")
    monkeypatch.setattr(restore, "take", lambda panel, line: None)
    moved._send("the key stays at 5.5, client signed it off")
    moved._send("exposure")
    prompt_drive.start_over(moved)
    hints = []
    real = decision_action._about_nearby
    monkeypatch.setattr(decision_action, "_about_nearby", lambda p, line: (real(p, line), hints.append(p._decision_hint))[0])
    moved._send("put the approved level back on the key")
    assert hints and "It is about the exposure of /stage/key, 5.5" in hints[-1] and "nothing about the intensity" in hints[-1]


def test_two_decisions_on_one_light_dont_contradict_each_other(moved):    # noqa: F811
    """One of them told the model to leave the intensity, and the other to leave the exposure."""
    moved._send("the key exposure stays at 5.5")
    moved._send("the key intensity stays at 1")
    told = _about(moved)
    assert len(told) == 2 and not any("says nothing" in one for one in told)


def test_another_node_with_the_name_isnt_given_as_the_decided_one(moved, monkeypatch):    # noqa: F811
    from synapse.server import decided_nodes
    moved._send("the key exposure stays at 5.5")
    assert "carries no mark" not in _about(moved)[0]
    monkeypatch.setattr(decided_nodes, "_names", lambda node: [])
    assert _about(moved)[0].endswith("/stage/key carries no mark of that decision, so it may be another node that has the name now. Ask before you set it.")


def test_nor_when_the_light_was_renamed_between_them(monkeypatch):
    """Each decision keeps the path that it was typed for, and both are about one node."""
    from synapse.server import decided_settings
    light = type("Light", (), {"path": lambda self: "/stage/hero"})()
    monkeypatch.setattr("synapse.panel.prompt_world._nodes", lambda hou: ([light], False))
    monkeypatch.setattr(decided_settings, "_marked", lambda hou, listed: [(light, ["/stage/key", "/stage/hero"])])
    rows = [{"id": one, "typed": True, "decision": "it stays", "guards": [{"node": at, "parm": parm, "value": value}]}
            for one, at, parm, value in (("a", "/stage/key", EXPOSURE, 2.0), ("b", "/stage/hero", INTENSITY, 5.0))]
    told = decided_settings.about(type("Hou", (), {"node": lambda self, path: light if path == "/stage/hero" else None})(), rows, lambda words: False)
    assert told["a"] == "It is about the exposure of /stage/hero, 2." and told["b"] == "It is about the intensity of /stage/hero, 5."
