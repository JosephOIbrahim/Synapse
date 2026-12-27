"""A "why" that ends without a reason goes to the chat model with what was read, and one with a reason stays a card."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pxr")
from synapse.panel import dive_action, read_first  # noqa: E402
from tests.panel import dive_scenes as S  # noqa: E402
from tests.panel.test_dive_action import TO_MODEL, cards, open_scene, panel  # noqa: E402,F401

NAMELESS = "i changed it and the render looks exactly the same, why"


@pytest.fixture
def sent(panel, monkeypatch):   # noqa: F811
    """What reaches the chat model: the line, and what the panel says beside it."""
    got, real = [], panel._send

    def send(line, to_model=False):
        if not to_model:
            return real(line)
        got.append((line, panel._scene_read, list(panel._pending_context)))
        return True
    monkeypatch.setattr(panel, "_send", send)
    return got


def test_no_reason_found_goes_to_the_model_with_what_was_read(panel, monkeypatch, sent):   # noqa: F811
    s = open_scene(monkeypatch, S.look_asset, ["/obj/geo1/dim"])
    before = s.fingerprint()
    assert panel._send(NAMELESS) is True
    (line, read, files), = sent
    assert line == NAMELESS and not files and not cards(panel) and s.fingerprint() == before
    assert "/obj/geo1/dim" in read and "another node than the artist means" in read and "Change nothing" in read
    assert len(read) < 1700 and not any(c in read for c in "[]\n")          # it stands in the one line before the request
    assert "found no reason" in panel.said[-1] and "/obj/geo1/dim" in panel.said[-1]
    assert not panel._scene_read and panel._line_shown is None and not panel._messages


def test_a_reason_is_answered_as_before(panel, monkeypatch, sent):   # noqa: F811
    open_scene(monkeypatch, S.stopped, ["/obj/geo1/ripple"])
    panel._send(NAMELESS)
    assert not sent and cards(panel)[-1].view.stop is not None


def test_the_command_and_a_send_that_fails_get_the_card(panel, monkeypatch):   # noqa: F811
    open_scene(monkeypatch, S.look_asset, ["/obj/geo1/dim"])
    panel._send("/why dim")
    assert cards(panel)[-1].view.headline.startswith("None of the reasons")
    panel._pending_context = []
    panel._send(NAMELESS)                                   # no chat worker here
    assert TO_MODEL in panel.said and len(cards(panel)) == 2 and not any("looks further" in s for s in panel.said)


def test_a_named_node_that_has_not_cooked_is_asked_about_first(panel, monkeypatch, sent):   # noqa: F811
    s = open_scene(monkeypatch, S.look_asset, ["/obj/geo1/dim"])
    s.hou.node("/obj/geo1/body").parm("sizex").set(3)
    panel._send("I changed dim and nothing happened")
    assert not sent and "Cook now?" in panel.asked[-1]
    panel._send("yes")
    assert len(sent) == 1 and sent[0][0] == "I changed dim and nothing happened"
    s.hou.node("/obj/geo1/body").parm("sizex").set(4)
    panel._send(NAMELESS)                                   # it only guessed the node: no cook for that
    assert len(sent) == 2 and panel._prompt_talk.waiting is None


def test_the_model_only_looks_in_such_a_turn():
    class Worker:
        _asks_why = True

        def _asked(self):
            return "I moved it and nothing happened"
    worker = Worker()
    read_first.begin(worker)
    assert read_first.refuses(worker, "houdini_set_parm") and not read_first.refuses(worker, "houdini_get_node_info")
    worker._asks_why = False
    read_first.begin(worker)
    assert not read_first.refuses(worker, "houdini_set_parm")
