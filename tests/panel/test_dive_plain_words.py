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


def _around(s):
    """Two nodes with names that an artist drops in passing, and one that is selected."""
    g = s.geo()
    mask = s.node(g, "color", "flat_mask", s.node(g, "box", "kettle"), color=(1, 0, 0))
    paint = s.node(g, "color", "board_paint", mask, color=(0, 1, 0))
    s.display(s.node(g, "null", "OUT", paint))
    s.cook_all()
    s._unsaved = False


@pytest.mark.parametrize("line, picked, about", [
    ("hey where is OUT getting its Cd from flat_mask is bypassed so i'm lost", "flat_mask", "OUT"),
    ("board_paint colour not showing on the kettle", "OUT", "board_paint"),
    ("im changing Color on this node and the kettle doesnt change at all, why", "board_paint", "board_paint"),
    ("Cd on OUT - origin", "kettle", "OUT"),
])
def test_the_node_the_line_is_about_is_not_one_named_in_passing(panel, monkeypatch, line, picked, about):   # noqa: F811
    from synapse.panel import dive_action
    open_scene(monkeypatch, _around, ["/obj/geo1/" + picked])
    asked = []
    monkeypatch.setattr(dive_action, "run", lambda _p, action, values, _line, cook=False: asked.append((action, dict(values))) or True)
    panel._send(line)
    assert asked and asked[0][1]["node"] == "/obj/geo1/" + about, asked


@pytest.mark.parametrize("line, options, said", [
    ("the rim is too dim on OUT, where is its exposure from", ("/lights/rim", "/lights/spill"), "/lights/rim"),
    ("where is the exposure from", ("/lights/rim", "/lights/spill"), ""),
    ("rim or spill, where is the exposure from", ("/lights/rim", "/lights/spill"), ""),
])
def test_an_option_the_line_names_is_not_asked_about(line, options, said):
    from synapse.panel.dive_action import _named_already
    from synapse.server.dive_read import Reply
    assert _named_already(line, Reply("trace", stage=True, choose="node", options=options)) == said


class _Group(tuple):
    """A parameter tuple as far as its name, label, kind and whether it was changed."""
    def __new__(cls, name, label, kind="Float", parts=1, moved=False):
        from types import SimpleNamespace as N
        self = super().__new__(cls, [N(name=lambda: name, isAtDefault=lambda: not moved)] * parts)
        self.name = lambda: name
        self.parmTemplate = lambda: N(label=lambda: label, type=lambda: "parmTemplateType." + kind)
        return self


@pytest.mark.parametrize("groups, said, fits", [
    ([("s", "Scale"), ("scale", "Uniform Scale")], "scale", ["scale", "s"]),            # by name and by label: ask
    ([("s", "Scale", "Float", 3, True), ("scale", "Uniform Scale")], "scale", ["s"]),   # the one that was changed
    ([("forcetotal", "Force Total Count", "Toggle", 1, True), ("npts", "Force Total Count", "Int")], "Force Total Count", ["npts"]),
    ([("scale", "Uniform Scale")], "scale", ["scale"]),
    ([("a", "Mode", "Toggle")], "mode", ["a"]),
])
def test_a_name_that_two_settings_share(groups, said, fits):
    from types import SimpleNamespace as N
    from synapse.server import dive_read
    groups = [_Group(*g) for g in groups]
    assert [g.name() for g in dive_read.settings(N(parmTuples=lambda: groups), said)] == fits


@pytest.mark.parametrize("line", ["where does the exposure come from on OUT, not the key", "who sets the exposure on OUT besides key",
                                  "where does the exposure come from on OUT, the key is fine, the other one"])
def test_an_option_the_line_sets_apart_is_not_taken(line):
    from synapse.panel.dive_action import _named_already
    from synapse.server.dive_read import Reply
    assert _named_already(line, Reply("trace", stage=True, choose="node", options=("/lights/key", "/lights/fill"))) == ""
