"""Check, mark, change and ask again, from the typed line to the card, with the real reading side."""
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("numpy")
sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "dive"), str(Path(__file__).resolve().parents[1])]
import shot_scenes  # noqa: E402, F401 -- skips these tests where there is no real USD
from PySide6 import QtWidgets  # noqa: E402
from stand_in import Scene, World  # noqa: E402

from synapse.panel import dive_card, dive_words, prompt_drive  # noqa: E402
from tests.test_prompt_panel import _make_panel  # noqa: E402

EXPOSURE = "xn__inputsexposure_vya"


@pytest.fixture(scope="module")
def app():
    yield QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def shot(monkeypatch, tmp_path):
    made = Scene(World()).install(monkeypatch)
    made.set_frame(12)
    made.hip_path = (tmp_path / "shot_v011.hip").as_posix()
    cam = made.node("/stage", "camera", "cam", primpath="/cam")
    made.key = made.node("/stage", "light", "key-light", cam, primpath="/lights/key", **{EXPOSURE: 1.5})
    made.render = made.node("/stage", "usdrender_rop", "render", made.node("/stage", "null", "OUT", made.key))
    made.cook_all()
    return made


@pytest.fixture
def panel(app, shot, monkeypatch):
    from synapse.panel import synapse_panel
    monkeypatch.delenv("SYNAPSE_PROMPTS", raising=False)
    monkeypatch.setattr(synapse_panel, "ClaudeWorker", None)
    monkeypatch.setattr("synapse.server.session_store.save_conversation_pinned", lambda *a, **k: None)
    monkeypatch.setattr(prompt_drive, "_hou", lambda: shot.hou)
    monkeypatch.setattr(prompt_drive, "_hip", lambda: shot.hip_path)
    p = _make_panel()
    p.heard = []
    monkeypatch.setattr(p._chat, "append_system_message", p.heard.append)
    shown = p._chat.append_synapse_message
    monkeypatch.setattr(p._chat, "append_synapse_message",
                        lambda text, signed=None: (p.heard.append(str(text)), shown(text, signed=signed))[1])
    p._spatial_launch = lambda work: work()
    p._spatial_run_on_main = lambda fn: fn()
    p._messages[:] = []
    yield p
    p.deleteLater()


def card(panel):
    return list(dive_card.shelf(panel._chat).cards.values())[-1].view


def test_check_offer_mark_change_ask_and_replace(panel, shot):
    panel._send("check this shot")
    assert "No object was found in the shot" in dive_words.text(card(panel))
    panel._send("what changed since the mark")
    assert "Nothing has been marked" in panel.heard[-1]
    panel._send("yes")
    assert panel.heard[-1].startswith("Marked this look as v011, at frame 12, read from /stage/render.")
    panel._send("what changed since the mark")
    assert card(panel).headline.startswith("No change found since v011")
    shot.set(shot.key, **{EXPOSURE: .5})
    shot.cook_all()
    panel._send("what changed since v011")
    got = card(panel)
    assert got.sections[0].items[0].text == "/lights/key: exposure 1.5, now 0.5"
    panel._send("mark this look as v011")
    assert "Replace it?" in panel.heard[-1]
    panel._send("yes")
    assert panel.heard[-1].startswith("Replaced the mark v011")
    panel._send("what changed since v011")
    assert card(panel).headline.startswith("No change found since v011")


def test_marks_of_another_scene_are_named(panel, shot, tmp_path):
    panel._send("mark this look as keep1")
    shot.hip_path = (tmp_path / "other_thing.hip").as_posix()
    panel._send("what changed since the mark")
    assert "keep1" in panel.heard[-1] and "Pick one" in panel.heard[-1]


def test_a_stage_that_has_to_cook_is_asked_about_first(panel, shot):
    shot.set(shot.key, **{EXPOSURE: 3.0})
    panel._send("check this shot")
    assert "yes or no" in panel.heard[-1]
    panel._send("no")
    assert "Nothing" in panel.heard[-1]


def test_esc_before_anything_was_read(panel, monkeypatch):
    from synapse.panel import dive_action
    from synapse.server import shot_read
    real = shot_read.check
    monkeypatch.setattr(shot_read, "check", lambda hou, node="", stopped=None, cook=False: real(hou, node, stopped=lambda: True, cook=cook))
    panel._send("check this shot")
    assert panel.heard[-1] == dive_action.STOPPED


def test_another_frame_and_another_shot_are_said(panel, shot, tmp_path):
    panel._send("mark this look as v012")
    shot.set_frame(13)
    shot.cook_all()
    panel._send("what changed since v012")
    assert "go to frame 12" in panel.heard[-1] and "marks beside" not in panel.heard[-1]
    shot.hip_path = (tmp_path / "elsewhere_v012.hip").as_posix()
    panel._send("mark this look")
    assert "as elsewhere_v012" in panel.heard[-1]
    panel._send("mark this look as v012")
    assert "shot_v011.hip" in panel.heard[-1] and "another shot" in panel.heard[-1]
