"""An equal data id is no proof. A large attribute is compared on elements spread over it, and the answer says so."""
import numpy as np
import pytest

from stand_in import World
from synapse.dive import facts, trace_values
from synapse.panel import dive_words
from tracing import ask, told


@pytest.fixture
def small(monkeypatch):
    """The compare limit, low enough for a scene of a hundred points."""
    monkeypatch.setattr(trace_values, "SAMPLE_FROM", 30)
    monkeypatch.setattr(trace_values, "SAMPLE", 10)


def net(scene, change):
    """A tint on a hundred points, a wrangle that changes them as ``change`` says, two nodes that pass them on."""
    def run(geo, _cook):
        values = np.array(geo.get("point", "Cd"))
        change(values)
        geo.set("point", "Cd", values, "float")
    g = scene.geo()
    tint = scene.node(g, "color", "tint", scene.node(g, "grid", "grid1", rows=10, cols=10), color=(1, 0, 0))
    out = scene.node(g, "null", "OUT", scene.node(g, "null", "keep", scene.wrangle(g, "edit", tint, run=run)))
    scene.display(out)
    scene.cook_all()
    return out


def halve(values):
    values *= .5


def test_an_equal_id_on_changed_values_is_not_passed_on(make_scene, small):
    scene = make_scene(World(data_ids="stale"))
    assert ("edit", "changed") in told(ask(scene, net(scene, halve), "Cd"))


def one(values):
    values[37] = 0


def test_what_was_only_sampled_is_said_and_never_called_proven(make_scene, small):
    """One point in a hundred: a sample can miss it, so the answer has to say what it looked at."""
    scene = make_scene(World(data_ids="stale"))
    answer = ask(scene, net(scene, one), "Cd")
    assert answer.state == facts.PARTLY
    note = next(n for n in answer.notes if "were compared" in n)
    assert "Cd is large" in note and "10 of its 100 values" in note and "would be missed" in note
    said = [r.proof for r in dive_words.story("trace", answer).rows]
    assert any("No change was seen in the values compared" in t for t in said) and not any("unchanged" in t for t in said)


def test_every_value_is_compared_below_the_limit(make_scene):
    scene = make_scene(World(data_ids="stale"))
    answer = ask(scene, net(scene, one), "Cd")
    assert answer.state == facts.PROVEN and ("edit", "changed") in told(answer) and not any("were compared" in n for n in answer.notes)


def test_new_ids_mean_every_value_is_read(make_scene, small):
    scene = make_scene(World(data_ids="fresh"))
    answer = ask(scene, net(scene, one), "Cd")
    assert answer.state == facts.PROVEN and ("edit", "changed") in told(answer)
