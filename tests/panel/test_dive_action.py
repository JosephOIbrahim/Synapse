"""A typed question, all the way: the line, the scene, the card, and what the model reads next."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pxr")
from tests.panel import dive_scenes as S  # noqa: E402
from synapse.panel import dive_action, dive_card, prompt_drive  # noqa: E402
from synapse.prompts import dive  # noqa: E402
from tests.test_prompt_panel import _make_panel  # noqa: E402


@pytest.fixture
def panel(monkeypatch):
    from synapse.panel import synapse_panel
    monkeypatch.delenv("SYNAPSE_PROMPTS", raising=False)
    monkeypatch.delenv("SYNAPSE_LEARN", raising=False)
    monkeypatch.setattr(synapse_panel, "ClaudeWorker", None)        # a line for the model stops there
    monkeypatch.setattr("synapse.server.session_store.save_conversation_pinned", lambda *a, **k: None)
    p = _make_panel()
    p.resize(520, 800)
    p.said, p.asked = [], []
    monkeypatch.setattr(p._chat, "append_system_message", p.said.append)
    shown = p._chat.append_synapse_message
    monkeypatch.setattr(p._chat, "append_synapse_message",
                        lambda text, signed=None: (p.asked.append(str(text)), shown(text, signed=signed))[1])
    p._spatial_launch = lambda work: work()
    p._spatial_run_on_main = lambda fn: fn()
    p._messages[:] = []
    yield p
    p.deleteLater()


def open_scene(monkeypatch, build, selected=()):
    s = S.scene(monkeypatch)
    build(s)
    monkeypatch.setattr(prompt_drive, "_hou", lambda: s.hou)
    monkeypatch.setattr(prompt_drive, "_hip", lambda: "/shots/a.hip")
    monkeypatch.setattr(s.hou, "selectedNodes", lambda: tuple(s.hou.node(p) for p in selected), raising=False)
    return s


def cards(panel):
    return list(dive_card.shelf(panel._chat).cards.values())


TO_MODEL = "The chat worker is unavailable in this build."


def test_the_answer_is_a_card_and_the_model_can_read_it(panel, monkeypatch):
    s = open_scene(monkeypatch, S.look_asset)
    before = s.fingerprint()
    assert panel._send("where does Cd come from on OUT?") is True
    card = cards(panel)[-1]
    assert card.view.headline == "Cd on OUT comes from hero_look."
    assert card.view.more.startswith("tint does it, 3 levels down inside hero_look.")
    ask, answer = panel._messages[-2:]
    assert ask == {"role": "user", "content": "where does Cd come from on OUT?"}
    assert "/obj/geo1/hero_look/shade/paint/tint" in answer["content"] and "by the panel" in answer["content"]
    assert s.fingerprint() == before and TO_MODEL not in panel.said and not panel._dive_running


def test_this_is_the_selected_node(panel, monkeypatch):
    open_scene(monkeypatch, S.look_asset, ["/obj/geo1/dim"])
    panel._send("where does this color come from")
    assert cards(panel)[-1].view.headline.startswith("color on dim comes from hero_look")


def test_nothing_selected_asks_and_offers_what_is_on_screen(panel, monkeypatch):
    open_scene(monkeypatch, S.look_asset)
    monkeypatch.setattr(dive_action, "_network", lambda hou: "/obj/geo1")
    assert panel._send("trace Cd") is True
    assert not cards(panel) and "Which node?" in panel.asked[-1] and "1. /obj/geo1/OUT" in panel.asked[-1]
    panel._send("1")
    assert len(cards(panel)) == 1
    # A new question takes the place of one that waits, and a name answers it too.
    panel._send("what made @Cd")
    panel._send("dim")
    assert cards(panel)[-1].view.headline.startswith("Cd on dim")


def test_a_no_or_another_request_ends_the_question(panel, monkeypatch):
    open_scene(monkeypatch, S.look_asset)
    panel._send("trace Cd")
    panel._send("never mind")
    assert panel._prompt_talk.waiting is None and "Dropped" in panel.said[-1]
    panel._send("trace Cd")
    assert panel._send("why is my render noisy") is False
    assert panel.said[-1] == TO_MODEL and panel._prompt_talk.waiting is None and not cards(panel)


def test_the_light_that_did_not_change(panel, monkeypatch):
    open_scene(monkeypatch, S.lighting)
    panel._send("who sets the exposure on key")
    assert "is set by shot_fix" in cards(panel)[-1].view.headline
    # The panel's own exposure rule must not take this for an edit.
    assert panel._send("I changed the exposure on key and nothing happened") is True
    view = cards(panel)[-1].view
    assert "5.5 is what counts, set later at shot_fix" in view.headline and view.move.path.startswith("/stage/shot_fix")


def test_two_lights_have_it(panel, monkeypatch):
    open_scene(monkeypatch, S.lighting)
    panel._send("where does the exposure come from on OUT")
    assert "Which one on the stage?" in panel.asked[-1] and "2. /lights/fill" in panel.asked[-1]
    panel._send("the second one")
    assert cards(panel)[-1].view.headline == "Exposure on /lights/fill is set by fill."


def test_a_cook_is_asked_for_once_and_then_done(panel, monkeypatch):
    s = open_scene(monkeypatch, S.look_asset)
    s.hou.node("/obj/geo1/body").parm("sizex").set(3)
    cooks = lambda: s.fingerprint()        # noqa: E731
    before = cooks()
    panel._send("where does Cd come from on OUT")
    assert not cards(panel) and "would have to cook" in panel.asked[-1] and "/obj/geo1/" in panel.asked[-1]
    assert cooks() == before
    panel._send("yes")
    assert "comes from hero_look" in cards(panel)[-1].view.headline
    assert panel._messages[-2]["content"] == "where does Cd come from on OUT"


def test_no_cook_without_a_yes(panel, monkeypatch):
    s = open_scene(monkeypatch, S.look_asset)
    s.hou.node("/obj/geo1/body").parm("sizex").set(3)
    before = s.fingerprint()
    panel._send("/trace Cd on OUT")
    panel._send("no")
    assert not cards(panel) and s.fingerprint() == before


@pytest.mark.parametrize("line, start", [
    ("/trace Cd on OUT", "Cd on OUT comes from hero_look"), ("/reach body", "body reaches"), ("/why dim", "None of the reasons")])
def test_the_slash_commands(panel, monkeypatch, line, start):
    open_scene(monkeypatch, S.look_asset)
    assert panel._send(line) is True
    assert cards(panel)[-1].view.headline.startswith(start)


def test_slash_trace_alone_asks_what(panel, monkeypatch):
    open_scene(monkeypatch, S.look_asset, ["/obj/geo1/OUT"])
    panel._send("/trace")
    assert "What should be followed?" in panel.asked[-1]
    panel._send("Cd")
    assert "comes from hero_look" in cards(panel)[-1].view.headline


def test_a_read_says_esc_and_a_learning_run_says_stop():
    """A read holds Houdini's own thread, so a typed line waits until it is over. A run in a second Houdini doesn't."""
    assert "Press Esc in Houdini" in dive_action.RUNNING and "stop" not in dive_action.RUNNING.lower()
    assert "Type stop" in dive_action.LEARNING and "Type stop" in dive_action.STILL_LEARNING


def test_where_does_this_come_from_asks_for_the_value_and_goes_on(panel, monkeypatch):
    open_scene(monkeypatch, S.look_asset, ["/obj/geo1/OUT"])
    panel._send("where does this come from")
    assert "What should be followed?" in panel.asked[-1]
    panel._send("Cd")
    assert "comes from hero_look" in cards(panel)[-1].view.headline


def test_stop_ends_a_read(panel, monkeypatch):
    open_scene(monkeypatch, S.look_asset)
    held = []
    panel._spatial_launch = held.append
    panel._send("where does Cd come from on OUT")
    assert panel._dive_running and prompt_drive.answer_on_its_way(panel)
    panel._send("what does body reach")
    assert panel.said[-1] == dive_action.RUNNING
    assert panel._send("stop") is True and panel.said[-1] == dive_action.STOPPING
    held[0]()
    assert panel.said[-1] == dive_action.STOPPED and not cards(panel) and not panel._dive_running
    panel._spatial_launch = lambda work: work()
    panel._send("where does Cd come from on OUT")           # and the next one runs
    assert len(cards(panel)) == 1


def test_an_error_is_said_and_the_panel_is_free_again(panel, monkeypatch):
    open_scene(monkeypatch, S.look_asset)
    monkeypatch.setattr(dive_action.dive_read, "read", lambda *a, **k: 1 / 0)
    panel._send("where does Cd come from on OUT")
    assert "could not be read" in panel.said[-1] and "ZeroDivisionError" in panel.said[-1] and not panel._dive_running


def test_another_scene_opened_meanwhile_gets_no_answer_in_its_history(panel, monkeypatch):
    open_scene(monkeypatch, S.look_asset)
    held = []
    panel._spatial_launch = held.append
    panel._send("where does Cd come from on OUT")
    panel._messages = []
    held[0]()
    assert panel._messages == []


def test_reading_names_never_cooks_the_stage(panel, monkeypatch):
    s = open_scene(monkeypatch, S.lighting)
    assert dive_action.may_read_stage(panel, "who sets the exposure on key", s.hou) is True
    s.hou.node("/stage/key").parm(S.EXPOSURE).set(9)
    assert dive_action.may_read_stage(panel, "who sets the exposure on key", s.hou) is False
    assert dive_action.may_read_stage(panel, "add a light rig", s.hou) is True


# -- learning ------------------------------------------------------------------------------

class Run:
    folder = "/shots/ml/synapse/learn_1"

    def __init__(self, *states):
        self.states, self.stopped = list(states), False

    def poll(self):
        return self.states.pop(0) if len(self.states) > 1 else self.states[0]

    def stop(self):
        self.stopped = True


def learner(panel, monkeypatch, run):
    from synapse.dive.learn import job
    monkeypatch.setenv("SYNAPSE_LEARN", "1")
    s = open_scene(monkeypatch, S.look_asset, ["/obj/geo1/dim"])
    planned = {"sliders": [{"name": "amount"}], "notes": [], "text": "Cook it at 7 settings in a second Houdini.", "node": "/obj/geo1/dim"}
    monkeypatch.setattr(dive_action, "_free_sliders", lambda hou, node: [{"parm": "/obj/geo1/dim/amount"}])
    monkeypatch.setattr(job, "plan", lambda hou, path, rows, mode: {**planned, "mode": mode})
    started = []
    panel._dive_job_start = lambda hou, plan, yes: started.append((plan["mode"], yes)) or run
    return s, started


def test_learning_takes_a_plan_a_yes_a_result_and_a_second_yes(panel, monkeypatch):
    from synapse.dive.learn import network
    run = Run({"state": "running", "done": 4, "total": 8}, {"state": "done", "verdict": {"ok": True}, "claim": "Within 0.1 percent."})
    _s, started = learner(panel, monkeypatch, run)
    built = []
    monkeypatch.setattr(network, "build", lambda hou, folder: built.append(folder) or
                        {"node": "/obj/geo1/dim_fast", "claim": "Within 0.1 percent.", "source_check": "same"})
    panel._send("make a fast copy of this")
    assert "7 settings" in panel.asked[-1] and "Sliders: amount" in panel.asked[-1] and started == []
    panel._send("yes")
    assert started == [("learn", True)] and panel.said[-1] == dive_action.LEARNING
    panel._dive_timer.timeout.emit()
    assert panel.said[-1] == "4 of 8 settings measured."
    panel._dive_timer.timeout.emit()
    assert "Within 0.1 percent." in panel.asked[-2] and "Add the preview beside /obj/geo1/dim?" in panel.asked[-1] and built == []
    panel._send("yes")
    assert built == [Run.folder] and "Added /obj/geo1/dim_fast" in panel.asked[-1]


def test_what_the_sliders_do(panel, monkeypatch):
    run = Run({"state": "done", "report": {"lines": ["amount (0 to 1): points travel up to 2."]}})
    learner(panel, monkeypatch, run)
    panel._send("what do these sliders do")
    panel._send("yes")
    panel._dive_timer.timeout.emit()
    assert "points travel up to 2" in panel.asked[-1] and panel._prompt_talk.waiting is None


def test_a_no_starts_nothing_and_stop_ends_a_run(panel, monkeypatch):
    run = Run({"state": "stopped", "message": "Stopped. Measured settings are kept."})
    _s, started = learner(panel, monkeypatch, run)
    panel._send("learn this node")
    panel._send("no")
    assert started == []
    panel._send("learn this node")
    panel._send("yes")
    panel._send("stop")
    assert run.stopped
    panel._dive_timer.timeout.emit()
    assert "Measured settings are kept" in panel.said[-1] and panel._dive_job is None


def test_without_the_switch_the_line_is_the_models(panel, monkeypatch):
    open_scene(monkeypatch, S.look_asset, ["/obj/geo1/dim"])
    assert panel._send("learn this node") is False and panel.said[-1] == TO_MODEL
    assert dive.learning() is False


def test_a_stopped_server_leaves_the_request_in_the_prompt(panel, monkeypatch):
    from synapse.model_access import server_down_message
    down = server_down_message("http://127.0.0.1:18442/v1/chat/completions", "custom")
    panel._last_request_text, panel._last_request_files, panel._pending_context = "make it red", ["/obj/a"], []
    panel._input.clear()
    panel._on_error(down)
    assert panel._input.toPlainText() == "make it red" and panel._pending_context == ["/obj/a"]
    panel._input.clear()
    panel._conversation_rebind_pending = True               # File > Open during the turn: the prompt is another scene's now
    monkeypatch.setattr(panel, "_rebind_conversation", lambda: None)
    panel._on_error(down)
    assert panel._input.toPlainText() == ""
    panel._conversation_rebind_pending = False
    panel._input.setPlainText("typed since")
    panel._on_error(down)
    assert panel._input.toPlainText() == "typed since"


def test_why_before_a_cook_shows_the_likely_reason_then_asks_and_a_yes_settles_it(panel, monkeypatch):
    def scene(s):
        g = s.geo("m")
        s.display(s.node(g, "color", "base", s.node(g, "color", "tint", s.node(g, "box", "body"), color=(1.0, 0.0, 0.0))))
    s = open_scene(monkeypatch, scene)
    s.reset_counts()
    panel._send("/why /obj/m/tint")
    assert cards(panel)[-1].view.headline.startswith("base comes later") and "To be sure, Houdini has to cook" in panel.asked[-1] and not s.cooks
    panel._send("yes")
    assert len(cards(panel)) == 2 and "the change is gone there" in cards(panel)[-1].view.headline and s.cooks
