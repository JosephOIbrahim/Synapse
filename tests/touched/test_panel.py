"""Typed in the panel, all the way to the card."""
import pytest

pytest.importorskip("PySide6.QtGui")        # another test may have left a stand-in named PySide6
pytest.importorskip("pxr")
from tests.panel import dive_scenes as S  # noqa: E402
from tests.panel.test_dive_action import TO_MODEL, cards, open_scene, panel  # noqa: E402,F401
from tests.touched.made import changed  # noqa: E402


@pytest.mark.parametrize("line", ["/who", "who touched this light", "did synapse set this?", "did the ai do this"])
def test_the_answer_is_a_card(panel, monkeypatch, line):
    s = open_scene(monkeypatch, S.lighting, ["/stage/shot_fix"])
    changed(s, s.hou.node("/stage/shot_fix"), {S.EXPOSURE: 6.0})
    s.cook_all()
    before = s.fingerprint()
    assert panel._send(line) is True
    view = cards(panel)[-1].view
    assert view.kind == "who" and view.headline.startswith("SYNAPSE set ") and view.rows[0].value == "6"
    assert s.fingerprint() == before and TO_MODEL not in panel.said and not panel._dive_running
    assert "SYNAPSE set" in panel._messages[-1]["content"]
