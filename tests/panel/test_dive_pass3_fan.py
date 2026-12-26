"""A node with many readers is not drawn as one line, and the count of the rest is true."""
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


def test_readers_side_by_side_are_not_a_chain(panel, monkeypatch):
    open_scene(monkeypatch, lambda s: fan(s, 200))
    panel._send("/reach tint")
    card = cards(panel)[-1]
    view = card.view
    assert "and on to" not in view.more and view.more == "201 of them take it straight from tint."
    second = card.rows[2]
    assert view.rows[2].apart and view.rows[2].hop == "from tint"
    assert second.above is None and card.rows[1].below is False
    assert "from tint" in dive_words.text(view)


def test_more_it_reaches_counts_all_of_them(panel, monkeypatch):
    open_scene(monkeypatch, lambda s: fan(s, 200))
    panel._send("/reach tint")
    view = cards(panel)[-1].view
    rest = next(x for x in view.sections if x.title == "More it reaches")
    assert rest.total + len(view.rows) - 1 == 202 and view.headline == "tint reaches 202 nodes."
    assert rest.items[-1].text == "%d more are not listed here." % (rest.total - dive_words.MOST_ITEMS)
    from synapse.panel.dive_card import _Fold
    fold = next(f for f in cards(panel)[-1].findChildren(_Fold))
    assert str(rest.total) in fold.accessibleName() + fold.text()


def test_one_line_of_nodes_is_still_said_as_one(panel, monkeypatch):
    open_scene(monkeypatch, lambda s: chain(s, 2))
    panel._send("/reach tint")
    view = cards(panel)[-1].view
    assert view.more == "It goes into xform0 first, and on to geo1."
    assert not any(r.apart for r in view.rows)

