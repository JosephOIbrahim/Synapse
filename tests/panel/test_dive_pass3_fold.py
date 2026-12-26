"""A line of hundreds of nodes is folded: its ends and what was found stay, and the counts add up."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pxr")
from synapse.panel import dive_action, dive_card, prompt_drive  # noqa: E402,F401
from synapse.prompts import dive  # noqa: E402,F401
from tests.panel import dive_scenes as S  # noqa: E402
from tests.panel.test_dive_action import TO_MODEL, cards, open_scene, panel  # noqa: E402,F401
from synapse.panel import dive_words  # noqa: E402
from synapse.server import dive_read  # noqa: E402


def fan(s, n):
    g = s.geo()
    tint = s.node(g, "color", "tint", s.node(g, "box", "body"), color=(1, 0, 0))
    for i in range(n):
        s.node(g, "null", "n%d" % i, tint)
    s.display(s.node(g, "null", "OUT", tint))
    s.cook_all()


def chain(s, n):
    g = s.geo()
    prev = s.node(g, "color", "tint", s.node(g, "box", "body"), color=(1, 0, 0))
    for i in range(n):
        prev = s.node(g, "xform", "xform%d" % i, prev)
    s.display(s.node(g, "null", "OUT", prev))
    s.cook_all()


@pytest.mark.parametrize("stopper", [None, "pick"])
def test_a_long_why_is_folded(monkeypatch, stopper):
    s = S.scene(monkeypatch)
    if stopper:                                 # a switch halfway takes the other branch
        g = s.geo()
        body = s.node(g, "box", "body")
        prev = s.node(g, "color", "tint", body, color=(1, 0, 0))
        for i in range(200):
            prev = (s.node(g, "switch", "pick", body, prev, input=0) if i == 100
                    else s.node(g, "xform", "xform%d" % i, prev))
        s.display(s.node(g, "null", "OUT", prev))
        s.cook_all()
    else:
        chain(s, 200)
    reply = dive_read.read(s.hou, "why", "/obj/geo1/tint")
    view = dive_words.story("why", reply.answer)
    assert len(view.rows) <= dive_words.MOST_ROWS + 3
    names = [r.name for r in view.rows]
    assert names[0] == "tint" and names[-1] == "OUT"
    rest = next(x for x in view.sections if x.title == "More on the way")
    total = rest.total or len(rest.items)
    skipped = sum(int(r.hop.split()[0]) for r in view.rows if "not drawn here" in r.hop)
    assert skipped == total
    if stopper:
        assert stopper in names and view.rows[view.stop].name == stopper and view.stop_says
    else:
        assert total + len(view.rows) == 202


def test_a_long_trace_is_folded(monkeypatch):
    def scene(s):
        g = s.geo()
        prev = s.node(g, "color", "tint", s.node(g, "box", "body"), color=(1, 0, 0))
        for i in range(60):
            prev = s.wrangle(g, "dim%d" % i, prev, snippet="@Cd *= 0.9;",
                             run=lambda geo, c: geo.set("point", "Cd", geo.get("point", "Cd") * 0.9))
        s.display(s.node(g, "null", "OUT", prev))
        s.cook_all()
    s = S.scene(monkeypatch)
    scene(s)
    view = dive_words.story("trace", dive_read.read(s.hou, "trace", "/obj/geo1/OUT", "Cd").answer)
    assert len(view.rows) <= dive_words.MOST_ROWS + 3
    assert any(r.origin and r.name == "tint" for r in view.rows)
    assert any(x.title == "More on the way" for x in view.sections)

