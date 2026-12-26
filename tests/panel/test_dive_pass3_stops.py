"""A question's shape opens no door: a line about Undo gets no reading of the scene, and one the model gets is stopped as ever."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pxr")
from synapse.panel import dive_action, dive_card, prompt_drive  # noqa: E402,F401
from synapse.prompts import dive  # noqa: E402,F401
from tests.panel import dive_scenes as S  # noqa: E402
from tests.panel.test_dive_action import TO_MODEL, cards, open_scene, panel  # noqa: E402,F401
from synapse.panel import exposure_hold, move_recovery  # noqa: E402


@pytest.mark.parametrize("line", [
    "why does undo do nothing", "why did undo not change anything", "why does undo do nothing on this",
    "why does the revert do nothing", "why didn't the undo do anything"])
def test_a_question_about_undo_is_the_models_and_gets_no_card(panel, monkeypatch, line):
    """It is no order to undo, so it isn't refused. "Why did nothing change on dim" isn't what it asks either."""
    open_scene(monkeypatch, S.look_asset, ["/obj/geo1/dim"])
    assert panel._send(line) is False
    assert panel.said == [TO_MODEL] and not cards(panel)


@pytest.mark.parametrize("module, name", [(exposure_hold, "refuse_request"), (move_recovery, "stop_retry")])
def test_only_a_question_the_panel_answers_passes_a_hold(panel, monkeypatch, module, name):
    open_scene(monkeypatch, S.look_asset, ["/obj/geo1/dim"])
    monkeypatch.setattr(module, name, lambda *_: True)
    assert panel._send("i moved the chair and nothing happened") is False
    assert panel.said == [module.STOP]
    panel.said.clear()
    assert panel._send("why did nothing change on dim") is True
    assert module.STOP not in panel.said and cards(panel)

