"""Read aloud: what the answers say to an artist, on one scene with a bit of everything."""
import re

import pytest

from synapse.dive import facts
from synapse.dive.why import why
from test_attack_lop import graft, kind, primvar
from test_attack_sop import out, scripted
from test_trace_lop import EXP, author, end, light, put
from tracing import ask

# Words that belong to the code, not to an artist, and the marks of a sentence that was glued together.
_NOT_SAID = re.compile(r"\u2014|no problem|\bopinions?\b|\bspec\b|\barrays?\b|\bdict|\bNone\b|\bthis an? \b|"
                       r"\binside this (?:a|the)\b|\b(\w+) \1\b|\.\.(?!\.|/)| \.|  |\bprim Cd\b|\bpoint Cd\b|<|\bTrue\b|\bFalse\b")


def spoken(answer):
    for step in getattr(answer, "steps", ()) + tuple(getattr(answer, "loses", ())):
        yield step.proof
    for check in getattr(answer, "checks", ()):
        yield from (check.says, check.fix)
        if check.state == facts.FOUND:
            yield check.proof
    yield from answer.notes
    yield from (u.why for u in answer.unread)


@pytest.fixture
def answers(scene):
    s, g = scene, scene.geo()
    box = s.node(g, "box", "box1")
    red = s.node(g, "color", "red", box, color=(1, 0, 0))
    move = s.node(g, "xform", "move", red, t=(0, 1, 0))
    ball = s.node(g, "box", "ball")
    blue = s.node(g, "color", "blue", ball, color=(0, 0, 1))

    def grey(geo, _c):
        geo.set("point", "Cd", (.5, .5, .5), "float")
    ends = [move, s.node(g, "merge", "some", move, ball), s.node(g, "merge", "both", move, blue),
            scripted(s, g, "timeshift", "then", move, run=grey), scripted(s, g, "dopimport", "sim", move, run=grey),
            scripted(s, g, "remesh", "remesh", move, run=grey), scripted(s, g, "attribwrangle", "mix", move, blue, run=grey),
            scripted(s, g, "stash", "keep", move, run=grey), s.node(g, "switch", "pick", red, blue, input=1)]
    said = []
    for i, node in enumerate(ends):
        last = out(s, node, name=f"OUT{i}")
        said += [ask(s, last, "Cd"), ask(s, last, "P"), ask(s, last, "mask")]
        said += [why(red, output=last, hou=s.hou), why(red.path() + "/colorr", output=last, hou=s.hou)]
    key = light(s, "key", **{EXP: 3.0})
    boost = light(s, "boost", key, **{EXP: 5.0})
    stages = [boost, kind(s, "duplicate", "dup", boost, run=graft("/shot/key", "/lights/key")),
              kind(s, "sceneimport", "objs", boost, run=put("/lights/key", "inputs:exposure", 9.0)),
              author(s, "asset", boost, run=primvar("/chair", (1, 0, 0)))]
    for i, node in enumerate(stages):
        last = end(s, node, name=f"END{i}")
        said += [ask(s, last, w) for w in ("/lights/key exposure", "/lights/key", "/lights/key visibility",
                                          "/lights/key material", "/lights/key transform", "/shot/key exposure",
                                          "/chair/mesh Cd", "/lights/nope exposure")]
        said += [why(key.path() + "/" + EXP, output=last, hou=s.hou), why(key, output=last, hou=s.hou)]
    return said


def test_every_sentence_is_fit_to_be_read(answers):
    wrong = {t for a in answers for t in spoken(a) if t and _NOT_SAID.search(t)}
    assert not wrong, "\n".join(sorted(wrong))


def test_sentences_begin_with_a_capital_and_end_with_a_stop(answers):
    """Names keep their own spelling, so a sentence may start with one."""
    named = re.compile(r"/|[\w:]+ on (?:points|primitives|vertices|the detail)|\w+:\w|[\w:]+ was read")
    wrong = {s.proof for a in answers for s in getattr(a, "steps", ())
             if s.proof and not (s.proof[0].isupper() or s.proof[0].isdigit() or named.match(s.proof))}
    wrong |= {s.proof for a in answers for s in getattr(a, "steps", ()) if s.proof and s.proof[-1] not in ".!?"}
    assert not wrong, "\n".join(sorted(wrong))
