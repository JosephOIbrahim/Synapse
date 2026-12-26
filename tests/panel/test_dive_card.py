"""The card: what it says, that it fits, and that it can be used without a mouse or without eyes."""
import re

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pxr")
from PySide6 import QtCore, QtWidgets  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from synapse.dive import facts as F  # noqa: E402
from synapse.panel import dive_words as W  # noqa: E402
from synapse.panel.dive_card import MOST_CARDS, DiveCard, StepRow, Swatch, shelf  # noqa: E402
from synapse.server import dive_read  # noqa: E402
from tests.panel import dive_scenes as S  # noqa: E402


@pytest.fixture(scope="module")
def app():
    yield QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def ask(s, *args, **more):
    r = dive_read.read(s.hou, *args, **more)
    return W.story(r.kind, r.answer, r.stage, r.setting_of)


@pytest.fixture
def views(monkeypatch):
    out = {}
    s = S.scene(monkeypatch)
    S.look_asset(s)
    out["color"], out["reach"], out["none"] = (ask(s, "trace", "/obj/geo1/OUT", "Cd"), ask(s, "reach", "/obj/geo1/body"),
                                               ask(s, "trace", "/obj/geo1/OUT", "pscale"))
    s = S.scene(monkeypatch)
    S.lighting(s)
    out["light"], out["late"], out["whole"] = (ask(s, "trace", "/stage/key", "exposure"), ask(s, "why", "/stage/key", "exposure"),
                                               ask(s, "why", "/stage/key"))
    s = S.scene(monkeypatch)
    S.stopped(s)
    out["stopped"] = ask(s, "why", "/obj/geo1/ripple")
    return out


def step(path, did=F.CREATED, **more):
    return F.Step(path, "x", "Thing", did, more.pop("proof", "seen"), **more)


def odd():
    """What the scenes above don't hold: a step nobody could tell, a place not read, very long names."""
    long = "/obj/geo1/a_very_long_asset_name_from_the_show_v012/inner_network_with_a_long_name/colorCorrectionForTheHero"
    answer = F.Answer("Cd on /obj/geo1/OUT", "/obj/geo1/OUT", F.PARTLY, (
        step("/obj/geo1/solver1", F.CANNOT_TELL, proof="it is a loop that has not been cooked"),
        step(long, F.CHANGED, before="r 0 to 1, g 0.5, b 0.5", value="r 0 to 1, g 0.2, b 0.1", locked=True)), 1, 12.0,
        (F.Unread("/obj/geo1/solver1", "stopped at the limit"),), (), ("The geometry changes over time.",), 4)
    return W.story("trace", answer)


def test_the_sentences(views):
    said = {k: v.headline for k, v in views.items()}
    assert said["color"] == "Cd on OUT comes from hero_look."
    assert views["color"].more == "tint does it, 3 levels down inside hero_look. dim changes it after that."
    assert said["none"] == "There is no pscale on OUT."
    assert said["light"] == "Exposure on /lights/key is set by shot_fix."
    assert said["late"].startswith("key sets exposure on /lights/key to 3, but 5.5 is what counts")
    assert views["whole"].more.startswith("That isn't everything key does")      # and it is not called the reason
    assert said["stopped"] == "pick_version shows its first input. This comes in on its second input."
    assert views["stopped"].move.text == "Set Select Input on pick_version to 1 to see this branch. 1 picks the second input."
    assert said["reach"] == "body reaches 8 nodes."
    for view in [*views.values(), odd()]:
        words = W.text(view)
        assert "\u2014" not in words and "no problem" not in words.lower() and "xn__" not in view.headline


def test_the_line_goes_down_and_the_answer_is_the_one_that_shines(views):
    rows = views["color"].rows
    assert [(r.name, r.level, r.origin) for r in rows] == [("OUT", 0, False), ("dim", 0, False), ("tint", 3, True)]
    assert rows[-1].hop == "inside hero_look \u203a shade \u203a paint" and rows[-1].locked
    assert [r.name for r in views["light"].rows if r.origin] == ["shot_fix"]
    for view in (*views.values(), odd()):
        assert sum(r.origin for r in view.rows) <= 1


def test_what_was_not_read_is_named_and_what_is_not_known_is_hollow():
    view = odd()
    assert view.headline == "Where Cd on OUT comes from can't be told in full."
    hollow = [r for r in view.rows if r.hollow]
    assert [r.name for r in hollow] == ["solver1"] and "not been cooked" in hollow[0].proof
    assert "/obj/geo1/solver1: stopped at the limit." in W.text(view) and not any(r.origin for r in view.rows)
    assert view.rows[1].colors[1].high == (1.0, 0.2, 0.1) and "Frame 12" in view.foot


def test_the_way_breaks_where_it_stops(app, views):
    view = views["stopped"]
    assert [r.name for r in view.rows] == ["ripple", "soften", "pick_version", "OUT"] and view.stop == 2
    card = DiveCard(view)
    assert card.rows[2].cut and card.rows[3].after_cut
    titles = {s.title: s.open for s in view.sections}
    assert titles["Ruled out"] is False and titles["Not checked"] is False


@pytest.mark.parametrize("scale", [1.0, 1.4, 2.25])
@pytest.mark.parametrize("width", [260, 340, 640, 1000])
def test_nothing_is_cut_off(app, views, width, scale):
    for name, view in [*views.items(), ("odd", odd())]:
        card = DiveCard(view, scale)
        for fold in card.findChildren(QtWidgets.QAbstractButton):
            if fold.isCheckable():
                fold.setChecked(True)
        card.set_width(width)
        card.show()
        app.processEvents()
        for label in card.findChildren(QtWidgets.QLabel):
            if not label.isVisible():
                continue
            corner = label.mapTo(card, QtCore.QPoint(0, 0))
            assert corner.x() >= 0 and corner.x() + label.width() <= width, (name, label.text())
            assert label.height() >= label.heightForWidth(label.width()) - 1, (name, label.text())
            assert label.font().pixelSize() >= 11
            if width >= 180 * scale:
                words = re.sub(r"<[^>]+>", "", label.text()).replace("&nbsp;", " ")
                widest = max(label.fontMetrics().horizontalAdvance(w) for w in re.split(r"[\s\u200b]+", words) or [""])
                assert widest <= label.width() + 2, (name, words)
        rows = [r.geometry() for r in card.rows]
        assert all(a.bottom() < b.top() + 1 for a, b in zip(rows, rows[1:]))
        assert card.height() == card.height_at(width)
        card.deleteLater()


def test_by_keyboard(app, views):
    card = DiveCard(views["color"])
    card.set_width(400)
    went = []
    card.node_clicked.connect(went.append)
    card.show()
    assert all(r.focusPolicy() == QtCore.Qt.FocusPolicy.StrongFocus for r in card.rows)
    card.rows[0].setFocus()
    QTest.keyClick(card.rows[0], QtCore.Qt.Key.Key_Down)
    QTest.keyClick(card.rows[1], QtCore.Qt.Key.Key_Return)
    QTest.keyClick(card.rows[2], QtCore.Qt.Key.Key_Space)
    QTest.mouseClick(card.rows[0], QtCore.Qt.MouseButton.LeftButton)
    assert went == ["/obj/geo1/dim", "/obj/geo1/hero_look/shade/paint/tint", "/obj/geo1/OUT"]


def test_for_a_screen_reader(views, app):
    card = DiveCard(views["color"])
    assert card.accessibleName() == views["color"].headline
    said = card.rows[2].accessibleName()
    assert said.startswith("tint. Color. inside hero_look")
    assert "Made here" in said and "1, 0.42, 0.12" in said and "inside a locked asset" in said
    assert card.rows[1].accessibleDescription() == "Go to /obj/geo1/dim"
    folds = [b for b in DiveCard(views["stopped"]).findChildren(QtWidgets.QAbstractButton) if b.isCheckable()]
    assert folds and folds[0].accessibleName().endswith("Closed")
    folds[0].click()
    assert folds[0].accessibleName().endswith("Open")


def test_copy_gives_the_whole_answer_with_paths(app, views):
    card = DiveCard(views["late"])
    card.copy.click()
    text = QtWidgets.QApplication.clipboard().text()
    assert text == W.text(views["late"]) and "/stage/shot_fix/xn__inputsexposure_vya" in text and "Ruled out:" in text


CONE = "xn__inputsshapingconeangle_wcbhe"


def test_a_setting_goes_by_its_label_and_never_by_an_encoded_name(app, monkeypatch, views):
    s = S.scene(monkeypatch)
    S.lighting(s)
    with s.building():
        s.hou.node("/stage/key").parm(CONE).setExpression("$F * 2")
        s.add_spare(s.node("/stage", "null", "ctrl"), "wide", 1.0)
        s.hou.node("/stage/fill" if s.hou.node("/stage/fill") else "/stage/shot_fix").parm(CONE).setExpression('ch("../ctrl/wide")')
    cone = ask(s, "why", "/stage/key/" + CONE)
    reads = ask(s, "reach", "/stage/ctrl/wide")
    assert cone.headline.startswith("Angle on key is driven by an expression") and cone.move.text.endswith("from Angle on key.")
    # what is clicked, copied and read by the model is still the real one
    assert "/stage/key" in cone.move.path and any(CONE in r.setting for r in reads.rows)
    assert "setting Angle (/stage/" in W.text(reads) and CONE in W.text(reads)
    for view in (cone, reads, *views.values()):
        card = DiveCard(view)
        shown = [w.text() for w in card.findChildren(QtWidgets.QLabel)] + [i.text for sec in view.sections for i in sec.items]
        assert not [t for t in shown if "xn__" in t.replace("\u200b", "")]


def test_a_color_is_shown_as_a_color_and_only_then(app, views):
    assert len(DiveCard(views["color"]).findChildren(Swatch)) == 3          # before, after, and at the origin
    assert not DiveCard(views["light"]).findChildren(Swatch)
    assert W.color("Cd", "0.5, 0.2") is None and W.color("P", "1, 2, 3") is None and W.color("Cd", "some values are not numbers") is None


# -- in the chat -----------------------------------------------------------------------------

@pytest.fixture
def chat(app):
    from synapse.panel.chat_display import ChatDisplay
    c = ChatDisplay()
    c.resize(500, 600)
    c.show()
    yield c
    c.deleteLater()


def settle(app):
    for _ in range(6):
        app.processEvents()


def test_a_card_keeps_its_place_between_messages(app, chat, views):
    chat.append_user_message("one")
    card = shelf(chat).add(views["color"], W.SIGNED)
    chat.append_user_message("two")
    settle(app)
    at = shelf(chat)._places()
    box = shelf(chat)._box(next(iter(at.values())))
    assert card.isVisible() and card.y() == int(box.y() - chat.verticalScrollBar().value() - card.height())
    before = card.y()
    chat.verticalScrollBar().setValue(chat.verticalScrollBar().value() - 40)
    assert card.y() - before in range(0, 41) and card.width() <= chat.viewport().width()


def test_a_card_follows_the_width_the_text_size_and_what_is_opened(app, chat, views):
    card = shelf(chat).add(views["stopped"], W.SIGNED)
    settle(app)
    wide, tall = card.width(), card.height()
    chat.resize(300, 600)
    settle(app)
    assert card.width() < wide and card.x() + card.width() <= chat.viewport().width()
    size = chat.document().size().height()
    next(b for b in card.findChildren(QtWidgets.QAbstractButton) if b.isCheckable()).click()
    settle(app)
    assert card.height() > tall and chat.document().size().height() > size
    chat.font_scale = 1.6
    shelf(chat).settle()
    again = list(shelf(chat).cards.values())[0]
    assert again.scale == 1.6 and again.view == card.view


def test_a_cleared_chat_has_no_cards_and_old_ones_become_text(app, chat, views):
    for _ in range(MOST_CARDS + 2):
        shelf(chat).add(views["none"], W.SIGNED)
    settle(app)
    assert len(shelf(chat).cards) == MOST_CARDS and chat.toPlainText().count("There is no pscale on OUT.") == 2
    chat.clear()
    settle(app)
    assert not shelf(chat).cards and not [c for c in chat.viewport().findChildren(DiveCard) if c.isVisible()]


def test_a_step_clicked_in_the_chat_goes_to_the_node(app, chat, views):
    went = []
    chat.node_clicked.connect(went.append)
    card = shelf(chat).add(views["color"], W.SIGNED)
    card.findChildren(StepRow)[1].click()
    assert went == ["/obj/geo1/dim"]
