"""What people say to a person is not the name of an attribute."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pxr")
from synapse.panel import dive_action, dive_card, prompt_drive  # noqa: E402,F401
from synapse.prompts import dive  # noqa: E402,F401
from tests.panel import dive_scenes as S  # noqa: E402
from tests.panel.test_dive_action import TO_MODEL, cards, open_scene, panel  # noqa: E402,F401


@pytest.mark.parametrize("word", ["never mind", "cool", "great", "what?", "wait", "stop", "forget it", "thanks",
                                  "not now", "hi", "please", "continue", "sure thing", "hang on", "no idea"])
def test_a_chat_word_is_not_followed(panel, monkeypatch, word):
    open_scene(monkeypatch, S.look_asset)
    panel._send("/trace OUT")
    panel._send(word)
    assert not cards(panel), cards(panel)[-1].view.headline


@pytest.mark.parametrize("word", ["Cd", "rest", "id", "mask", "@heat", "point color", "point Cd", "group top"])
def test_a_name_still_is(panel, monkeypatch, word):
    open_scene(monkeypatch, S.look_asset)
    panel._send("/trace OUT")
    panel._send(word)
    assert cards(panel)

