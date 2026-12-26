"""Asking "why" in a test: the scene must be the same after every question, and nothing may cook."""
from synapse.dive import facts
from synapse.dive.why import why


def ask_why(scene, source, output=None, **more):
    before = scene.fingerprint()
    with scene.read_only():
        answer = why(source, output=output, hou=scene.hou, **more)
    assert scene.fingerprint() == before
    said = " ".join([c.says + c.fix + c.proof for c in answer.checks] + list(answer.notes))
    assert "\u2014" not in said and "no problem" not in said.lower()
    assert {c.name for c in answer.checks} >= ({"upstream", "updates"} if answer.checks else set())
    return answer


def names(answer):
    return {c.name for c in answer.found}


def state(answer, name):
    states = {c.state for c in answer.checks if c.name == name}
    return facts.FOUND if facts.FOUND in states else facts.NOT_CHECKED if facts.NOT_CHECKED in states \
        else facts.RULED_OUT if states else ""


def said_as(answer, name, state):
    return " ".join(c.says for c in answer.checks if (c.name, c.state) == (name, state))


def cleared(answer, *found):
    """Nothing is named except ``found``."""
    assert names(answer) == set(found), [c for c in answer.found]
    assert (answer.state == facts.PROVEN) == bool(found), answer.state
    return answer
