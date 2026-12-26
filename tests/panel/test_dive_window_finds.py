"""Six finds from a round in a Houdini window, asked the way an artist types."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pxr")
from tests.panel import dive_scenes as S  # noqa: E402
from tests.panel.test_dive_action import TO_MODEL, cards, open_scene, panel  # noqa: E402,F401
from synapse.panel import dive_action  # noqa: E402

BOX, COLOR = "/obj/geo1/box1", "/obj/geo1/color1"


def keyed_box(s):
    from stand_in.parms import Keyframe, type_by_hand
    g = s.geo()
    box = s.node(g, "box", "box1")
    s.display(s.node(g, "null", "OUT", s.node(g, "color", "color1", box, color=(1, 0, 0))))
    with s.building():
        for frame, value in ((1, 1.0), (10, 2.0)):
            key = Keyframe()
            key.setFrame(frame)
            key.setValue(value)
            box.parm("sizex").setKeyframe(key)
        s.set_frame(5)
        type_by_hand(box.parm("sizex"), 7.0)
        s.set_frame(6)
        s.set_frame(5)
    s.cook_all()
    s._unsaved = False
    return box


@pytest.mark.parametrize("line", [
    "/why sizex", "why did nothing change on sizex", "why did nothing change on Size X", "why does Size X do nothing",
    "why doesn't sizex do anything", "I changed Size X and nothing happened", "why did nothing change when I changed size x",
    "I changed the x size and nothing changed, why?", "sizex does nothing, why?"])
def test_the_lost_value_is_reached_in_plain_words(panel, monkeypatch, line):   # noqa: F811
    open_scene(monkeypatch, keyed_box, [BOX])
    assert panel._send(line) is True
    assert TO_MODEL not in panel.said, "went to the chat model"
    view = cards(panel)[-1].view
    assert "no key" in view.headline + view.more + str(view.move) + str(view.sections), view


@pytest.mark.parametrize("line", ["why did nothing change on the internet", "why does Tuesday do nothing", "why did nothing change on Monday"])
def test_a_name_the_selection_does_not_hold_goes_on_as_before(panel, monkeypatch, line):   # noqa: F811
    open_scene(monkeypatch, keyed_box, [BOX])
    panel._send(line)
    assert not cards(panel)


def test_the_placed_node_is_named_first(panel, monkeypatch):   # noqa: F811
    open_scene(monkeypatch, S.look_asset)
    panel._send("where does Cd come from on OUT")
    view = cards(panel)[-1].view
    assert view.headline == "Cd on OUT comes from hero_look." and view.more.startswith("tint does it, 3 levels down inside hero_look.")


def test_asking_on_the_placed_node_itself(panel, monkeypatch):   # noqa: F811
    open_scene(monkeypatch, S.look_asset, ["/obj/geo1/hero_look"])
    panel._send("where does Cd come from")
    view = cards(panel)[-1].view
    assert "hero_look" in view.headline and "tint" in view.headline + view.more


@pytest.mark.parametrize("line", ["why did nothing change", "why did nothing change on sizex", "/why", "/why sizex",
                                  "why did nothing change on the walls"])
def test_a_stage_that_was_never_cooked_leaves_the_scene_saved(panel, monkeypatch, line):   # noqa: F811
    def build(s):
        keyed_box(s)
        with s.building():
            light = S.light(s, "key")
            s.display(s.node("/stage", "karmarendersettings", "settings", light))
        s._unsaved = False
    s = open_scene(monkeypatch, build, [BOX])
    panel._send(line)
    assert s.hou.hipFile.hasUnsavedChanges() is False
    assert s.hou.node("/stage/settings").cookCount() == 0
    for card in cards(panel):
        assert dive_action.MARKED not in str(card.view)


def test_a_scene_that_got_marked_anyway_is_told(panel, monkeypatch):   # noqa: F811
    from synapse.server import dive_read
    s = open_scene(monkeypatch, S.look_asset)
    s._unsaved = False
    read = dive_read.read

    def marks(*args, **more):
        try:
            return read(*args, **more)
        finally:
            s._unsaved = True
    monkeypatch.setattr(dive_read, "read", marks)
    panel._send("where does Cd come from on OUT")
    from synapse.panel import dive_words
    said = dive_words.text(cards(panel)[-1].view)
    assert dive_action.MARKED in said and "nothing was changed" not in said


def test_esc_during_the_cook_is_said(panel, monkeypatch):   # noqa: F811
    from stand_in import sops
    s = open_scene(monkeypatch, S.look_asset)
    s.hou.node("/obj/geo1/body").parm("sizex").set(3)
    panel._send("where does Cd come from on OUT")
    assert "would have to cook" in panel.asked[-1]
    monkeypatch.setattr(sops.SopNode, "geometry", lambda self, output_index=0: None)
    panel._send("yes")
    assert not cards(panel) and "was stopped at /obj/geo1/" in panel.said[-1] and "error" not in panel.said[-1]
