"""A thing named without its node is asked of the scene only when it is in the scene."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pxr")
from synapse.panel import dive_action, dive_card, prompt_drive  # noqa: E402,F401
from synapse.prompts import dive  # noqa: E402,F401
from tests.panel import dive_scenes as S  # noqa: E402
from tests.panel.test_dive_action import TO_MODEL, cards, open_scene, panel  # noqa: E402,F401


@pytest.mark.parametrize("line", [
    "i moved the chair and nothing happened", "i moved the light but nothing changed",
    "i've just turned up the fan and nothing changed", "i changed the version and it did nothing",
    "why did nothing change when i moved the chair", "i moved the chair on the table and nothing happened",
    "i moved this chair and nothing happened"])
def test_a_thing_that_is_not_there_goes_to_the_model(panel, monkeypatch, line):
    open_scene(monkeypatch, S.look_asset, ["/obj/geo1/dim"])
    panel._send(line)
    assert not cards(panel) and panel.said == [TO_MODEL], (panel.said, panel.asked)


def test_nothing_selected_and_no_such_thing_goes_to_the_model(panel, monkeypatch):
    open_scene(monkeypatch, S.look_asset)
    panel._send("i moved the chair and nothing happened")
    assert panel.said == [TO_MODEL]


@pytest.mark.parametrize("line, selected", [
    ("i changed the size and nothing happened", "/obj/geo1/body"),
    ("i moved the body and nothing happened", "/obj/geo1/dim"),
    ("i moved the box and nothing happened", "/obj/geo1/body"),
    ("why did nothing change when i change the size", "/obj/geo1/body")])
def test_a_setting_or_node_that_is_there_is_answered(panel, monkeypatch, line, selected):
    open_scene(monkeypatch, S.look_asset, [selected])
    panel._send(line)
    assert cards(panel) and cards(panel)[-1].view.kind == "why", panel.said
    assert "no setting called" not in dive_card.W.text(cards(panel)[-1].view)



def test_a_primitive_of_that_name_is_not_asked_about_as_a_node():
    from synapse.prompts.world import World
    from synapse.scene_recipes.names import PRIM, Known
    world = World(things=(Known("/world/chair", "Mesh", PRIM),), selection=("/obj/geo1/dim",))
    assert dive.read("i moved the chair and nothing happened", world) is None
