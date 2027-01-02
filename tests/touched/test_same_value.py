"""The same write again: the model hears that the setting holds the value, and the artist's undo list gets no step."""
import pytest

from synapse.server import stage_noop
from synapse.touched import read


@pytest.fixture
def size(scene, run):
    geo = scene.geo()
    with scene.building():
        node = scene.node(geo, "box", "a")
    return node


def set_size(run, node, value):
    reply = run("set_parm", node=node.path(), parm="sizex", value=value)
    assert reply.success, reply.error
    return reply.data


def test_the_second_one_writes_nothing(scene, run, size):
    first = set_size(run, size, 3.0)
    assert "unchanged" not in first and first["undo"]
    writes = []
    parm = size.parm("sizex")
    parm.__class__, real = type("Counted", (parm.__class__,), {"set": lambda self, *a, **k: writes.append(a)}), parm.__class__
    try:
        again = set_size(run, size, 3.0)
    finally:
        parm.__class__ = real
    assert not writes and again["unchanged"].startswith("It held this value already") and "undo" not in again
    assert again["observed"] == 3.0 and parm.eval() == 3.0


def test_a_near_value_is_written(scene, run, size):
    set_size(run, size, 3.0)
    assert "unchanged" not in set_size(run, size, 3.0001) and size.parm("sizex").eval() == 3.0001


def test_what_the_artist_had_set_stays_theirs(scene, run, size):
    with scene.building():
        size.parm("sizex").set(3.0)
    set_size(run, size, 3.0)
    assert read.who(size, hou=scene.hou).verdict != read.SYNAPSE_HOLDS


def test_an_inactive_setting_is_still_named(scene, run, size, monkeypatch):
    monkeypatch.setattr(stage_noop, "inactive_parms", lambda node, names: [{"parm": "sizex", "state": "disabled"}])
    set_size(run, size, 3.0)
    again = set_size(run, size, 3.0)
    assert again["unchanged"] and "sizex" in str(again["noop_warning"])


def test_it_leaves_no_step_and_no_record(scene, run, size):
    """Houdini's own undo list: the record on the node was a step of its own although the setting wasn't written."""
    set_size(run, size, 3.0)
    del scene.loose[:]
    held = dict(size.userDataDict())
    assert set_size(run, size, 3.0)["unchanged"]
    assert scene.loose == [] and dict(size.userDataDict()) == held
