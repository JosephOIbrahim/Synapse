"""Plain words, from the prompt to the card, with the names read from the scene itself."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pxr")
from tests.panel import dive_scenes as S  # noqa: E402
from tests.panel.test_dive_action import TO_MODEL, cards, open_scene, panel  # noqa: E402,F401
from tests.panel.test_dive_window_finds import BOX, keyed_box  # noqa: E402


def driven(s):
    g = s.geo()
    ctrl = s.node(g, "null", "CTRL")
    box = s.node(g, "box", "box1")
    s.display(s.node(g, "null", "OUT", s.node(g, "color", "color1", box, color=(1, 0, 0))))
    with s.building():
        s.add_spare(ctrl, "gain", 2.0)
        box.parm("sizex").setExpression('ch("../CTRL/gain")')
    s.cook_all()
    s._unsaved = False


@pytest.mark.parametrize("line", ["what's driving Size X here", "where is the x size getting its value from", "what drives sizex on box1",
                                  "what sets box1's Size X?"])
def test_a_setting_is_traced_by_its_name_or_label(panel, monkeypatch, line):   # noqa: F811
    s = open_scene(monkeypatch, driven, [BOX])
    panel._send(line)
    assert TO_MODEL not in panel.said, "went to the chat model"
    view = cards(panel)[-1].view
    assert "CTRL" in view.headline + view.more, (view.headline, view.more, view.sections)
    assert not s._unsaved
    assert "no sizex on" not in view.headline.lower()


@pytest.mark.parametrize("line", ["what would break if I deleted CTRL", "who's listening to CTRL?", "is anything using CTRL"])
def test_what_a_node_reaches(panel, monkeypatch, line):   # noqa: F811
    open_scene(monkeypatch, driven, [BOX])
    panel._send(line)
    assert TO_MODEL not in panel.said, "went to the chat model"
    view = cards(panel)[-1].view
    assert "box1" in view.headline + view.more + str(view.rows), (view.headline, view.more, view.sections)


def test_a_value_on_something_the_scene_does_not_name_asks_which_node(panel, monkeypatch):   # noqa: F811
    open_scene(monkeypatch, driven, [BOX])
    panel._send("where is the Cd on the leaves coming from")
    assert not any("comes from" in card.view.headline for card in cards(panel))


@pytest.mark.parametrize("line", ["what's a good Size X for a crate", "set Size X to 3", "why is the render noisy", "where do I find Size X"])
def test_the_rest_goes_to_the_model(panel, monkeypatch, line):   # noqa: F811
    open_scene(monkeypatch, keyed_box, [BOX])
    panel._send(line)
    assert not cards(panel)


@pytest.mark.parametrize("line", ["I pull the red down and nothing moves", "why is the geo1 still red??", "I move it and nothing happens",
                                  "color1 isn't doing anything when I change its color"])
def test_a_change_that_does_not_show(panel, monkeypatch, line):   # noqa: F811
    def build(s):
        driven(s)
        with s.building():
            s.hou.node("/obj/geo1/color1").bypass(True)
        s.cook_all()
    open_scene(monkeypatch, build, ["/obj/geo1/color1"])
    panel._send(line)
    assert TO_MODEL not in panel.said, "went to the chat model"
    assert "color1 is bypassed" in cards(panel)[-1].view.headline


@pytest.mark.parametrize("line", ["I turned the key light up and nothing changed", "I tweaked the lighting and nothing looks right",
                                  "I changed it to ACES and nothing looks right"])
def test_a_change_to_something_else_is_not_the_selected_node(panel, monkeypatch, line):   # noqa: F811
    open_scene(monkeypatch, driven, ["/obj/geo1/color1"])
    panel._send(line)
    assert not cards(panel)
