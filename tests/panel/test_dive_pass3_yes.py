"""A yes that was waiting never goes without a sentence, whatever comes after it."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pxr")
from synapse.panel import dive_action, dive_card, prompt_drive  # noqa: E402,F401
from synapse.prompts import dive  # noqa: E402,F401
from tests.panel import dive_scenes as S  # noqa: E402
from tests.panel.test_dive_action import TO_MODEL, cards, open_scene, panel  # noqa: E402,F401
from synapse.prompts.conversation import Question  # noqa: E402

ASIDE = "Set aside: This needs a cook."


def cook_wanted(panel, monkeypatch):
    s = open_scene(monkeypatch, S.look_asset)
    s.hou.node("/obj/geo1/body").parm("sizex").set(3)
    panel._send("where does Cd come from on OUT")
    assert prompt_drive.talk(panel).waiting.action == dive.COOK
    panel.said.clear()
    return s


def aside(panel):
    return [said for said in panel.said if said.startswith(ASIDE)]


@pytest.mark.parametrize("line", ["why did nothing change on nope", "what does pipeline drive",
                                  "/reach dim", "/why nope", "why did nothing change on dim"])
def test_whatever_the_next_question_ends_in(panel, monkeypatch, line):
    cook_wanted(panel, monkeypatch)
    panel._send(line)
    assert len(aside(panel)) == 1, panel.said
    panel.said.clear()
    panel._send("who sets Cd on dim")
    assert len(aside(panel)) == (line == "why did nothing change on dim")       # that one asks for a cook of its own


def test_when_the_next_read_fails(panel, monkeypatch):
    cook_wanted(panel, monkeypatch)

    def broken(*_, **__):
        raise RuntimeError("boom")
    monkeypatch.setattr(dive_action.dive_read, "read", broken)
    panel._send("who sets Cd on dim")
    assert len(aside(panel)) == 1 and any("boom" in said for said in panel.said)


@pytest.mark.parametrize("new", ["_new_conversation", "_restore_previous_session"])
def test_a_new_conversation_says_it_once_and_nothing_more(panel, monkeypatch, new):
    cook_wanted(panel, monkeypatch)
    from synapse.server import session_store
    monkeypatch.setattr(session_store, "park_current_conversation", lambda **_: True)
    monkeypatch.setattr(session_store, "has_previous_conversation", lambda **_: True)
    monkeypatch.setattr(session_store, "restore_previous_conversation", lambda **_: [{"role": "user", "content": "a"}])
    getattr(panel, new)()
    assert panel.said[-1].endswith(prompt_drive.UNASKED), panel.said
    panel.said.clear()
    panel._send("who sets Cd on dim")
    assert not any("set aside" in said.lower() for said in panel.said), panel.said


def test_a_read_that_ends_while_another_yes_waits_says_so(panel, monkeypatch):
    s = open_scene(monkeypatch, S.look_asset)
    s.hou.node("/obj/geo1/body").parm("sizex").set(3)
    later = []
    panel._spatial_launch = later.append
    panel._send("where does Cd come from on OUT")
    prompt_drive.ask(panel, Question("local_only", {"on": False}), "Turn it off?")
    panel.said.clear()
    later.pop()()
    assert prompt_drive.talk(panel).waiting.action == dive.COOK
    assert [s for s in panel.said if s.startswith("Set aside:")], panel.said


def test_a_plan_that_cannot_be_made_leaves_another_yes_waiting(panel, monkeypatch):
    open_scene(monkeypatch, S.look_asset)
    prompt_drive.ask(panel, Question("local_only", {"on": False}), "Turn it off?")
    monkeypatch.setattr(dive_action, "_plan", lambda *_: (None, "Not possible."))
    dive_action.show(panel, Question(dive.LEARN, {"node": "/obj/geo1/dim", "mode": "learn"}))
    assert prompt_drive.talk(panel).waiting.action == "local_only"


def test_no_new_conversation_while_a_node_is_being_measured(panel, monkeypatch):
    open_scene(monkeypatch, S.look_asset)
    panel._messages.append({"role": "user", "content": "a"})
    panel._dive_job = object()
    panel._new_conversation()
    assert panel._messages and "Still working" in panel.said[-1]
    panel._dive_job = None


def test_a_measurement_that_ends_in_another_scene_offers_nothing(panel, monkeypatch):
    open_scene(monkeypatch, S.look_asset)
    job = type("Job", (), {"poll": lambda self: {"state": "done"}, "folder": "/shots/ml/x"})()
    panel._dive_job, panel._dive_timer = job, type("Timer", (), {"stop": lambda self: None})()
    dive_action._polled(panel, {"mode": "learn", "node": "/obj/geo1/dim"}, "learn dim", "/shots/other.hip")
    assert "nothing is offered" in panel.said[-1] and prompt_drive.talk(panel).waiting is None

