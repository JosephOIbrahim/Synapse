"""/models typed by hand does what its Commands row does."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pxr")
from synapse.panel import dive_action, dive_card, prompt_drive  # noqa: E402,F401
from synapse.prompts import dive  # noqa: E402,F401
from tests.panel import dive_scenes as S  # noqa: E402
from tests.panel.test_dive_action import TO_MODEL, cards, open_scene, panel  # noqa: E402,F401
from synapse.panel.command_palette import COMMAND_PROMPTS  # noqa: E402


def test_typed_and_picked_are_the_same_question(panel, monkeypatch):
    open_scene(monkeypatch, S.look_asset)
    assert panel._send("/models") is True
    typed = cards(panel)[-1].view
    assert panel._send(COMMAND_PROMPTS["/models"][1]) is True
    assert cards(panel)[-1].view == typed and TO_MODEL not in panel.said

