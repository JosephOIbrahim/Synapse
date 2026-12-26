"""Asks a trace the way a user does and checks what every answer must keep: the scene is the same
afterwards, and nothing cooked without a yes."""
from synapse.dive import facts, trace

FOUND = (facts.CREATED, facts.CHANGED, facts.REBUILT, facts.OPAQUE)


def ask(scene, node, what, **limits):
    before, cooked = scene.fingerprint(), len(scene.cooks)
    with scene.read_only():
        answer = trace.trace(node, what, budget=facts.Budget(**limits), hou=scene.hou)
    assert scene.fingerprint() == before
    if not scene.world.upstream_recooks:
        assert len(scene.cooks) == cooked, "it cooked"
    return answer


def told(answer):
    """[(node name, what it did)] from the origin on, without the "can't tell" steps."""
    return [(s.path.rsplit("/", 1)[-1], s.did) for s in answer.steps if s.did in FOUND]


def maker(answer):
    """The path of the origin, or None when the answer names none."""
    return answer.origin.path if answer.origin and answer.origin.did == facts.CREATED else None


def refused(answer):
    """It says it can't tell (or asks to cook) and names no maker."""
    return answer.state in (facts.PARTLY, facts.UNKNOWN, facts.NEEDS_COOK) and maker(answer) is None
