"""A question about a model file, from the typed line and from the tool, to the card and the copied text."""
import json
import re

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pxr")
pytest.importorskip("onnx")
from PySide6 import QtCore, QtWidgets  # noqa: E402
from synapse.panel import dive_card, dive_model_card, dive_words as W, prompt_drive  # noqa: E402
from synapse.panel.dive_card import ORANGE, DiveCard  # noqa: E402
from synapse.server import dive_read, handlers_dive  # noqa: E402
from tests.panel import model_scenes as S  # noqa: E402
from tests.panel.test_dive_action import panel  # noqa: E402,F401


@pytest.fixture(scope="module")
def app():
    yield QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def view(st, path, what=""):
    r = dive_read.read(st.scene.hou, "model", path, what)
    return W.story(r.kind, r.answer)


@pytest.fixture
def views(tmp_path, monkeypatch):
    out = {}
    for name, what in (("one_too_many", ""), ("one_too_many", "expects"), ("two_inputs", ""), ("fits", ""), ("whole_scene", "scene")):
        folder = tmp_path / (name + what)
        folder.mkdir()
        st = S.studio(folder, monkeypatch)
        out[name + what] = view(st, getattr(S, name)(st).path(), what)
    return out


def _words(label):
    return re.sub(r"<[^>]+>|\u200b", "", label.text()).replace("&nbsp;", " ")


def test_the_sentence_the_table_and_the_next_move_in_that_order(app, views):
    card = DiveCard(views["one_too_many"])
    card.set_width(500)
    text = [_words(w) for w in card.findChildren(QtWidgets.QLabel)]
    assert card.view.headline == "The model wants 3 numbers per point. The node sends 4."
    assert card.view.move.text == "Take pscale out of Data 1 on wrinkles. Set Input Tensor Shape 1 on wrinkles to -1, 3."
    assert "any × 3 float32" in text and "any × 4 float32" in text
    card.show()
    app.processEvents()
    table = card.findChildren(dive_model_card.TensorTable)[0]
    move = card.findChildren(dive_card._Move)[0]
    assert table.geometry().bottom() < move.geometry().top()


def test_only_what_does_not_fit_is_orange(app, views):
    marked = lambda v: [re.sub(r"\u200b", "", w) for label in [x for table in DiveCard(v).findChildren(dive_model_card.TensorTable) for x in table.findChildren(QtWidgets.QLabel)]
                        for w in re.findall(r"color:%s[^>]*>([^<]+)<" % ORANGE, label.text()) + ([label.text()] if "color: %s" % ORANGE in label.styleSheet() else [])]
    assert marked(views["one_too_many"]) == ["any × 4", "2,500 points × 4: P and pscale"]
    assert marked(views["two_inputs"]) == ["rest is missing", "float32"]
    assert marked(views["fits"]) == []


@pytest.mark.parametrize("scale", [1.0, 1.4, 2.25])
@pytest.mark.parametrize("width", [260, 340, 640])
def test_nothing_is_cut_off(app, views, width, scale):
    for name, v in views.items():
        card = DiveCard(v, scale)
        for fold in card.findChildren(QtWidgets.QAbstractButton):
            if fold.isCheckable():
                fold.setChecked(True)
        card.set_width(width)
        card.show()
        app.processEvents()
        for label in card.findChildren(QtWidgets.QLabel):
            if label.isVisible():
                corner = label.mapTo(card, QtCore.QPoint(0, 0))
                assert corner.x() >= 0 and corner.x() + label.width() <= width, (name, label.text())
                assert label.height() >= label.heightForWidth(label.width()) - 1, (name, label.text())
        card.deleteLater()


def test_the_copied_text_and_a_screen_reader_get_the_table(app, views):
    text = W.text(views["one_too_many"])
    assert "Input 1 · x. The model wants any × 3 float32. wrinkles sends any × 4 float32 (2,500 points × 4: P and pscale), which doesn't fit." in text
    assert "Input 1 · x" in DiveCard(views["one_too_many"]).findChildren(dive_model_card.TensorTable)[0].accessibleName()
    for v in views.values():
        assert "—" not in W.text(v) and "no problem" not in W.text(v).lower()


def test_a_node_of_the_scene_is_one_click_away(app, views):
    card, went = DiveCard(views["whole_scenescene"]), []
    card.node_clicked.connect(went.append)
    rows = card.findChildren(dive_model_card.UseRow)
    assert card.view.headline == "3 nodes in this scene use a model." and len(rows) == 3
    rows[-1].click()
    assert went == ["/obj/ml/face_rig/wrinkle_pass/ml_deform1"]


# -- typed ------------------------------------------------------------------------------


def _open(st, monkeypatch, selected=()):
    hou = st.scene.hou
    monkeypatch.setattr(prompt_drive, "_hou", lambda: hou)
    monkeypatch.setattr(prompt_drive, "_hip", lambda: "/shots/a.hip")
    monkeypatch.setattr(hou, "selectedNodes", lambda: tuple(hou.node(p) for p in selected), raising=False)


def _cards(panel):  # noqa: F811
    return list(dive_card.shelf(panel._chat).cards.values())


@pytest.mark.parametrize("line, selected, says", [
    ("why doesn't this ONNX node work?", ["/obj/ml/wrinkles"], "The model wants 3 numbers per point. The node sends 4."),
    ("why does my onnx node fail", [], "The model wants 3 numbers per point. The node sends 4."),
    ("why does my onnx node fail", ["/obj/ml/cloud"], "The model wants 3 numbers per point. The node sends 4."),
    ("what does this model expect", ["/obj/ml/wrinkles"], "The model wants 3 numbers in each row, as float32."),
    ("what does the model on wrinkles expect", [], "The model wants 3 numbers in each row, as float32."),
    ("what models does this scene use", ["/obj/ml/cloud"], "One node in this scene uses a model, and it doesn't fit."),
])
def test_a_typed_line_gives_a_card(panel, tmp_path, monkeypatch, line, selected, says):  # noqa: F811
    st = S.studio(tmp_path, monkeypatch)
    S.one_too_many(st)
    _open(st, monkeypatch, selected)
    before = st.scene.fingerprint()
    st.scene.reset_counts()
    assert panel._send(line) is True
    assert _cards(panel)[-1].view.headline == says
    assert "no model call" in panel._messages[-1]["content"]
    assert st.scene.fingerprint() == before and not st.scene.cooks
    if selected == ["/obj/ml/cloud"] and "scene" not in line:
        assert "cloud uses no model file. The only node in the scene that does is /obj/ml/wrinkles." in _cards(panel)[-1].view.more


def test_several_nodes_are_asked_about(panel, tmp_path, monkeypatch):  # noqa: F811
    st = S.studio(tmp_path, monkeypatch)
    S.whole_scene(st)
    _open(st, monkeypatch)
    panel._send("why doesn't my onnx node work")
    assert "Which node?" in panel.asked[-1] and "/obj/comp/find_people" in panel.asked[-1] and not _cards(panel)
    panel._send("2")
    assert _cards(panel)[-1].view.headline.startswith("The model wants a picture of 640 × 640. It gets 1920 × 1080. SYNAPSE hasn't seen that rule")


def test_a_scene_without_a_model_says_so(panel, tmp_path, monkeypatch):  # noqa: F811
    st = S.studio(tmp_path, monkeypatch)
    st.points()
    _open(st, monkeypatch)
    panel._send("why doesn't my onnx node work")
    assert panel.said[-1] == "No node in this scene uses a model file."


# -- the tool ---------------------------------------------------------------------------


@pytest.fixture
def tool(tmp_path, monkeypatch):
    st = S.studio(tmp_path, monkeypatch)
    S.whole_scene(st)
    monkeypatch.setattr(handlers_dive, "hou", st.scene.hou)
    monkeypatch.setattr(handlers_dive, "HOU_AVAILABLE", True)
    monkeypatch.setattr("synapse.server.main_thread.run_on_main", lambda fn, **_: fn())

    def ask(**payload):
        with st.scene.read_only():
            out = handlers_dive.DiveHandlerMixin()._handle_dive({"ask": "model", **payload})
        json.dumps(out)
        return out
    return ask


def test_the_tool_answers_about_a_node_and_about_the_scene(tool):
    one = tool(node="/obj/ml/wrinkles")
    assert one["state"] == "proven" and one["text"].startswith("The model wants 3 numbers per point.")
    assert one["answer"]["pairs"][0]["wrong"] == ["arrives", "shape"]
    assert len(tool()["answer"]["uses"]) == 3
    assert tool(node="/", what="")["options"][0] == "/obj/ml/wrinkles"
    assert tool(node="/obj/nothing")["state"] == "no_answer"
    with pytest.raises(handlers_dive.SynapseUserError):
        tool(node="/obj/ml/wrinkles", what="fix it")
