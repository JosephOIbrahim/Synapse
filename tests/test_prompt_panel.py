"""A typed line through the real panel: what runs, what asks, and what the model gets."""
import pytest

from test_panel_faces import _HAVE_QT, _make_panel
from test_render_workspace import record

if not _HAVE_QT:
    pytestmark = pytest.mark.skip(reason="PySide unavailable")

from synapse.prompts.world import World  # noqa: E402
from synapse.scene_recipes.names import NODE, PRIM, Known  # noqa: E402

STAGE = World((Known("/world/chair", "Mesh", PRIM), Known("/world/lamp", "Mesh", PRIM),
               Known("/obj/sim/filecache1", "filecache::2.0", NODE)), caches=("/obj/sim/filecache1",))


class Worker:
    def __init__(self):
        self.aborted = False

    def isRunning(self):
        return True

    def abort(self):
        self.aborted = True


@pytest.fixture
def panel(monkeypatch):
    if not _HAVE_QT:        # two other files borrow this fixture without this file's skip
        pytest.skip("PySide unavailable")
    from synapse.panel import prompt_drive, synapse_panel
    monkeypatch.setenv("SYNAPSE_SCENE_RECIPES", "1")
    monkeypatch.delenv("SYNAPSE_PROMPTS", raising=False)
    p = _make_panel()
    p.world, p.to_model, p.said, p.built, p.local = STAGE, [], [], [], []
    monkeypatch.setattr(prompt_drive, "_world", lambda panel, line: panel.world)
    monkeypatch.setattr(synapse_panel, "ClaudeWorker", None)        # the ordinary turn stops there
    monkeypatch.setattr(p._chat, "append_system_message", p.said.append)
    monkeypatch.setattr(p._chat, "append_synapse_message", lambda text, signed=None: p.said.append(text))
    monkeypatch.setattr(p, "_run_recipe", lambda rid, given, parent, prompted=False:
                        p.built.append((rid, given, parent, prompted)) or True)
    monkeypatch.setattr(p, "_set_local_only", p.local.append)
    monkeypatch.setattr(p, "_local_only_state", lambda: (True, True, ""))
    p._messages[:] = []
    yield p
    p.deleteLater()


NO_MODEL = "The chat worker is unavailable in this build."


def test_a_clear_request_builds_without_the_model(panel):
    assert panel._send("add a 35mm camera on the chair") is True
    assert panel.built == [("camera", {"focal_length": 35.0, "look_at": "/world/chair"}, "/stage", True)]
    assert NO_MODEL not in panel.said


def test_an_ordinary_line_still_goes_to_the_model(panel):
    assert panel._send("why is my chair so dark?") is False
    assert panel.said == [NO_MODEL] and not panel.built


def test_a_change_to_what_the_scene_has_opens_no_card_and_saves_no_decision(panel):
    from dataclasses import replace
    from synapse.panel import decision_action
    assert panel._send("make the chair blue") is True               # nothing on it yet: the setup makes one
    assert [b[0] for b in panel.built] == ["material"] and NO_MODEL not in panel.said
    panel.said[:], panel.built[:] = [], []
    panel.world = replace(STAGE, bound={"/world/chair": "/materials/red"})
    assert decision_action._a_request(panel, "make the chair blue")  # so a guess at a decision isn't offered
    assert panel._send("make the chair blue") is False
    assert panel.said == [NO_MODEL] and not panel.built


def test_local_only_off_needs_the_yes_that_was_asked_for(panel):
    panel._send("turn off local only")
    assert panel.local == [] and "Turn Local only off?" in panel.said[-1]
    panel._send("why is my chair so dark?")
    assert any(s.startswith("Set aside: Local only") for s in panel.said)
    panel._send("yes")
    assert panel.local == []
    panel._send("turn off local only")
    panel._send("yes")
    assert panel.local == [False]


def test_a_look_keeps_the_question_and_shows_it_again(panel, monkeypatch):
    monkeypatch.setattr(panel, "_open_doctor", lambda: panel.said.append("doctor"))
    panel._send("turn off local only")
    asked = panel.said[-1]
    panel._send("open doctor")
    assert "doctor" in panel.said and panel.said[-1] == asked
    panel._send("yes")
    assert panel.local == [False]


def test_a_new_scene_file_drops_the_question(panel, monkeypatch):
    from synapse.panel import prompt_drive
    panel._send("turn off local only")
    monkeypatch.setattr(prompt_drive, "_hip", lambda: "/shots/other.hip")
    panel._send("yes")
    assert panel.local == [] and prompt_drive.MOVED in panel.said


def test_stop_and_sending_less_work_while_a_task_runs(panel, monkeypatch):
    from synapse.panel import synapse_panel
    worker = panel._worker = Worker()
    monkeypatch.setattr(synapse_panel, "_ACTIVE_PANEL_WORKERS", {worker})
    monkeypatch.setattr(panel, "_local_only_state", lambda: (False, True, ""))
    assert panel._send("turn on local only") is True and panel.local == [True]
    assert panel._send("add a 35mm camera") is False and not panel.built
    assert panel._send("turn off local only") is False and panel.local == [True]
    assert panel._send("stop") is True and worker.aborted
    panel._worker = None


def test_stop_with_nothing_running_says_so(panel):
    assert panel._send("stop") is True and panel.said[-1] == "Nothing is running."


def test_a_key_is_neither_sent_nor_shown_nor_kept(panel):
    key = "sk-" + "a1B2" * 8
    assert panel._send("use " + key) is False
    assert not any(key in s for s in panel.said) and panel._messages == []


def test_the_switch_turns_prompts_off(panel, monkeypatch):
    monkeypatch.setenv("SYNAPSE_PROMPTS", "0")
    assert panel._send("add a 35mm camera") is False and panel.said == [NO_MODEL]


def test_a_cache_is_written_only_after_yes_and_asks_again_if_it_changed(panel, monkeypatch):
    from synapse.sims import cache_control
    started, state = [], ["needs_yes", "running"]
    monkeypatch.setattr(cache_control, "run_automatic", lambda node: {"state": "needs_yes", "says": "Cache it? PLAN"})
    monkeypatch.setattr(cache_control, "start", lambda node, confirmed: started.append(confirmed) or
                        {"state": state[len(started) - 1], "says": "says %d" % len(started)})
    panel._send("cache the sim")
    assert started == [] and "PLAN" in panel.said[-1]
    panel._send("yes")
    assert started == [True] and "says 1" in panel.said[-1]          # the plan changed: asked again
    panel._send("yes")
    assert started == [True, True] and panel.said[-1] == "says 2"
    panel._send("yes")
    assert len(started) == 2


def test_a_shader_repair_runs_the_button_free_tool_once(panel):
    from dataclasses import replace
    panel.world = replace(STAGE, faults={"/stage/mat/rough_map": "read as color"},
                          things=(*STAGE.things, Known("/stage/mat/rough_map", "mtlximage", NODE)))
    calls = []
    panel._spatial_launch = lambda work: work()
    panel._spatial_run_on_main = lambda fn: fn()
    panel._repair_call = lambda node: calls.append(node) or ({"fault": "read as color", "repair_note": "Checked again."}, None)
    assert panel._send("fix the rough_map") is True
    assert calls == ["/stage/mat/rough_map"] and "Checked again." in panel.said[-1]
    assert panel._messages[-2]["content"] == "fix the rough_map" and panel._spatial_running is False


def test_a_prompted_build_is_answered_in_the_chat_without_the_list(monkeypatch):
    p = _make_panel()
    said = []
    monkeypatch.setattr(p._chat, "append_synapse_message", lambda text, signed=None: said.append(text))
    p._recipe_launch, p._recipe_run_on_main = (lambda work: work()), (lambda fn: fn())
    refused = {"receipt_text": "Not built: no stage.", "receipt": {"outcome": "refused", "why": "no stage"}}
    p._recipe_call = lambda *a: (refused, None)
    assert p._run_recipe("camera", {}, "/stage", prompted=True) is True
    assert said == ["Not built: no stage."] and p._recipe_picker is None and p._recipe_running is False


def test_the_hda_form_text_is_not_read_as_a_prompt(panel):
    panel._hda_prompt.setPlainText("a scatter tool with density control")
    panel._on_build_hda()
    assert panel.said == [NO_MODEL]


# -- renders -------------------------------------------------------------------------------

class Farm:
    """Answers the Render window's requests at once, like the service would."""

    def __init__(self):
        self.calls, self.job, self.unsaved = [], None, False

    def __call__(self, tool, arguments):
        self.calls.append((tool, arguments))
        return Call(self.answer(tool.rpartition("_")[2], arguments))

    def answer(self, kind, given):
        if kind == "capabilities":
            return {"profiles": [{"id": "local", "available": True}]}
        if kind == "inspect":
            from synapse.panel.prompt_drive import _hip
            return {"status": "ready", "source_hip": _hip() or "C:/shots/scene.hiplc", "source_node": "/stage/OUT", "note": "Save it.",
                    "source_nodes": [{"path": "/stage/OUT"}], "frames": [1001, 1005, 2], "unsaved": self.unsaved}
        if kind == "jobs":
            return {"jobs": [self.job] if self.job else []}
        state = {"prepare": "prepared", "submit": "rendering", "cancel": "cancelled"}.get(kind)
        if state:
            self.job = record(given["request_id"], state, (self.job or {"revision": 1})["revision"] + 1)
        return self.job


class Call:
    def __init__(self, answer):
        class Signal:
            def __init__(self):
                self.to = []

            def connect(self, fn):
                self.to.append(fn)
        self.succeeded, self.failed, self.finished, self._answer = Signal(), Signal(), Signal(), answer

    def setParent(self, _parent):
        pass

    def deleteLater(self):
        pass

    def start(self):
        for fn in self.succeeded.to + self.finished.to:
            fn(*([self._answer] if fn in self.succeeded.to else []))


@pytest.fixture
def farm(panel):
    from synapse.panel.render_workspace import RenderWorkspaceDialog
    made = Farm()
    panel._render_workspace_dialog = RenderWorkspaceDialog(panel, transport_factory=made)
    return made


def ran(farm):
    return [tool.rpartition("_")[2] for tool, _ in farm.calls if tool.endswith(("prepare", "submit", "cancel"))]


def test_a_render_takes_two_yeses(panel, farm):
    panel._send("render frames 1001-1005 at 640x360 with 16 samples")
    assert ran(farm) == [] and "640x360" in panel.said[-1]
    panel._send("yes")
    assert ran(farm) == ["prepare"]
    sent = next(a for t, a in farm.calls if t.endswith("prepare"))
    assert (sent["frames"], sent["width"], sent["height"], sent["samples"]) == ("1001-1005", 640, 360, 16)
    assert "Start rendering?" in panel.said[-1] and "3 frames" in panel.said[-1]
    panel._send("yes")
    assert ran(farm) == ["prepare", "submit"]
    panel._send("yes")
    assert ran(farm) == ["prepare", "submit"]


def test_a_render_prepared_before_the_panel_was_opened_can_be_started(panel, farm):
    farm.job = record("abc123def", "prepared", 3)
    for line in ("render status", "start the render", "yes"):
        panel._send(line)
    assert ran(farm) == ["submit"]


def test_a_start_or_a_stop_that_cannot_be_sent_says_why_and_leaves_the_next_line_free(panel, farm, monkeypatch):
    real = farm.answer
    monkeypatch.setattr(farm, "answer", lambda kind, given: {"profiles": [
        {"id": "local", "available": False, "reason": "No husk here."}]} if kind == "capabilities" else real(kind, given))
    farm.job = record("abc123def", "prepared", 3)
    for line in ("render status", "start the render", "yes"):
        panel._send(line)
    assert ran(farm) == [] and panel.said[-1] == "The render was not started. No husk here."
    monkeypatch.setattr(panel._render_workspace_dialog, "_cancel", lambda: None)
    panel._send("cancel the render")
    assert panel.said[-1].startswith("The render was not cancelled.")
    panel._send("render status")
    assert "still being answered" not in panel.said[-1]


def test_a_yes_to_start_never_prepares_again(panel, farm):
    """The plan stops matching while what the PC can render is read again."""
    farm.job = record("abc123def", "prepared", 3)
    for line in ("render status", "start the render"):
        panel._send(line)
    window, real = panel._render_workspace_dialog, farm.answer

    def answer(kind, given):
        if kind == "capabilities":
            window._unsaved = False
            window._model.edit({"samples": 99})
        return real(kind, given)
    farm.answer = answer
    panel._send("yes")
    assert ran(farm) == [] and panel.said[-1].startswith("The render was not started.")
    panel._send("render status")
    assert "still being answered" not in panel.said[-1]


def test_no_to_the_second_question_starts_nothing(panel, farm):
    for line in ("render this", "yes", "no", "yes"):
        panel._send(line)
    assert ran(farm) == ["prepare"]
    panel._send("start the render")
    assert "Start rendering?" in panel.said[-1]
    panel._send("yes")
    assert ran(farm) == ["prepare", "submit"]


def test_a_plan_edited_after_the_question_is_not_started(panel, farm):
    panel._send("render this")
    panel._send("yes")
    panel._render_workspace_dialog.samples.setValue(512)
    panel._send("yes")
    assert ran(farm) == ["prepare"] and "changed after you were asked" in panel.said[-1]


def test_the_second_question_does_not_land_under_a_line_being_typed(panel, farm):
    panel._send("render this")
    panel._input.setPlainText("yes, the chair")
    panel._send("yes")
    assert "start the render" in panel.said[-1]
    panel._send("yes")
    assert ran(farm) == ["prepare"]


def test_an_unsaved_scene_is_not_prepared(panel, farm):
    farm.unsaved = True
    panel._send("render this")
    panel._send("yes")
    assert ran(farm) == [] and "not prepared" in panel.said[-1]


def test_cancel_stops_the_one_render_and_says_when_there_is_none(panel, farm):
    panel._send("cancel the render")
    assert ran(farm) == [] and "don't see a render" in panel.said[-1]
    for line in ("render this", "yes", "yes", "cancel the render"):
        panel._send(line)
    assert ran(farm)[-1] == "cancel" and "cancelled" in panel.said[-1].lower()


def test_is_the_cache_up_to_date_is_answered_without_the_model(panel, monkeypatch):
    from dataclasses import replace
    from synapse.sims import cache_control
    asked = []
    monkeypatch.setattr(cache_control, "check_each", lambda nodes: asked.append(nodes) or {"says": "/obj/a/fc: Up to date."})
    panel.world = replace(panel.world, caches=("/obj/a/fc", "/obj/b/fc"))
    assert panel._send("is the cache up to date?") is True
    assert asked == [("/obj/a/fc", "/obj/b/fc")] and panel.said[-1] == "/obj/a/fc: Up to date."
    panel.world = replace(panel.world, read=False)
    panel._send("is the cache up to date?")
    assert "did not read the whole scene" in panel.said[-1]
    panel._send("why is the cache out of date?")
    assert len(asked) == 2 and NO_MODEL in panel.said


# -- every action has somewhere to go --------------------------------------------------------

def test_every_action_is_wired(panel):
    from synapse.panel import prompt_drive
    from synapse.prompts.actions import ACTIONS
    elsewhere = {"scene_report", "spatial_read", "local_only", "pick_model", "repair_shader", "build_hda",
                 "cache_none", "cache_add", "cache_start", "cache_stop", "cache_mode", "cache_status", "cache_check",
                 "render", "render_start", "render_cancel", "render_status",
                 "scene_save", "network_find", "network_save", "network_insert", "held_edit", "light_exposure", "sight_on", "subnet", "sim_setup", "sim_untested", "fur_setup", "vessel", "cut_and_bevel",
                 "cloth_make", "cloth_check", "cloth_explain", "smoke_make", "smoke_step", "smoke_check", "smoke_explain",
                 "fire_make", "fire_step", "fire_check", "fire_explain",
                 "dive_trace", "dive_why", "dive_reach", "dive_model", "dive_cook", "dive_learn", "dive_build",
                 "decisions_along", "decisions_merged", "decision_apply", "decision_replaces", "decision_setting",
                 "shot_check", "shot_mark", "shot_compare", "shot_cook", "shot_replace", "shot_offer", "decision_save",
                 "dive_who", "restore_approved", "undo_all", "take_back_mine",
                 "take_back", "records_strip", "usd_history", "usd_history_off", "own_layer", "own_layer_on", "own_layer_off"}
    recipes = {a.id for a in ACTIONS.values() if a.recipe}
    assert set(ACTIONS) == elsewhere | recipes | set(prompt_drive._DO)


def test_the_scene_is_read_for_a_prompt_and_left_as_it_was(monkeypatch):
    import scene_recipe_stand_in as stand_in
    from synapse.panel import prompt_world
    from synapse.prompts import reader
    hou = stand_in.scene()
    stand_in.install(monkeypatch, hou)
    hou.selectedNodes = lambda: ()
    before = hou.state()
    world = prompt_world.gather(hou, "light the ball")
    assert hou.state() == before
    assert "/ball" in {k.path for k in world.things} and world.network == "/stage"
    got = reader.read("light the ball", world)
    assert (got.action, got.values["subject"]) == ("light_rig", "/ball")
    assert world.read, "a part of the stand-in scene could not be read"


def test_no_houdini_means_every_setup_asks(monkeypatch):
    from synapse.panel import prompt_world
    from synapse.prompts import reader
    got = reader.read("add a 35mm camera", prompt_world.gather(None, "add a 35mm camera"))
    assert (got.route, got.action) == (reader.ASK, "camera")


class Library:
    """The saved-network service, without Houdini."""
    def __init__(self):
        self.kept, self.inserted = [], []
        self.picked = ((1, "/stage/key"), (2, "/stage/fill"))

    def search(self, query=""):
        return [r for r in self.kept if query.lower() in r["name"].lower()], []

    def inspect(self, recipe_id, version):
        return next(r for r in self.kept if (r["recipe_id"], r["version"]) == (recipe_id, version))

    def selection_identity(self):
        return self.picked

    def scene_path(self):
        return "/shots/a.hip"

    def save_identity(self, *, name, tags, notes, recipe_id, identities, source_scene, reason):
        self.kept.insert(0, {"name": name, "tags": tags, "notes": notes, "recipe_id": recipe_id or "r1", "version": len(self.kept) + 1,
                             "snapshot": {"houdini": "22.0.508", "nodes": [1, 2], "dependencies": [
                                 {"kind": "file", "status": "present", "value": "/tex/wood.exr"}]}})
        self.kept[:] = self.kept[:1]
        return self.kept[0]

    def record_notice(self, result):
        pass

    def restore(self, recipe_id, version, *, dependencies_reviewed):
        assert dependencies_reviewed
        self.inserted.append((recipe_id, version))
        return {"message": "Inserted.", "path": "/stage/recipe_r1"}


@pytest.fixture
def library(panel, monkeypatch):
    from dataclasses import replace
    from synapse.host import saved_networks
    lib = panel._prompt_saved = Library()
    monkeypatch.setattr(saved_networks, "SavedNetworkService", lambda: lib)
    panel.world = replace(STAGE, selection=("/stage/key", "/stage/fill"), saved={"Soft Key": ("r1", 1)})
    return lib


def test_a_network_is_saved_and_inserted_by_prompt(panel, library):
    panel._send("save the selection as Soft Key")
    assert library.kept == [] and "Save 2 selected nodes to your library as Soft Key? key, fill" in panel.said[-1]
    panel._send("yes")
    assert library.kept[0]["name"] == "Soft Key" and panel.said[-1] == "Saved Soft Key, version 1, to your library."
    panel._send("insert soft key")
    assert library.inserted == [] and "/tex/wood.exr" in panel.said[-1]
    panel._send("yes")
    assert library.inserted == [("r1", 1)] and panel.said[-1] == "Inserted. /stage/recipe_r1"
    panel._send("find my saved networks with soft")
    assert panel.said[-1].startswith("Soft Key, version 1, 2 nodes")


def test_a_yes_covers_only_what_the_question_showed(panel, library):
    panel._send("save the selection as Soft Key")
    library.picked = ((3, "/stage/other"),)
    panel._send("yes")
    assert library.kept == [] and "Nothing was saved" in panel.said[-1] or "nothing was saved" in panel.said[-1]
    library.picked = ((1, "/stage/key"), (2, "/stage/fill"))
    panel._send("save the selection as Soft Key"), panel._send("yes")
    panel._send("insert soft key")
    library.kept[0]["version"] = 7
    panel._send("yes")
    assert library.inserted == [] and "changed since the question" in panel.said[-1]


class Flow:
    """The button's controller, with a set result."""
    def __init__(self, got):
        self.got, self.asked = got, []

    def click(self):
        self.asked.append("click")
        return self.got

    def compact(self):
        self.asked.append("compact")
        return self.got

    def wires(self, smooth):
        self.asked.append(smooth)
        return self.got

    def choose(self, way):
        self.asked.append(way)
        return self.got


@pytest.mark.parametrize("line, asked, words", [
    ("tidy this network", "click", "5 nodes moved, as one undo step."),
    ("lay out the network compact", "compact", "closer together: 5 nodes moved"),
    ("lay out the network across", "horizontal", "From now on Flow lays out"),
])
def test_a_typed_layout_says_what_moved(panel, line, asked, words):
    panel._flow = Flow({"status": "updated", "moved": ["/obj/n%d" % i for i in range(5)]})
    assert panel._send(line) is True
    assert panel._flow.asked == [asked] and words in panel.said[-1]


def test_a_typed_layout_that_moves_nothing_says_so(panel):
    panel._flow = Flow({"status": "unchanged", "moved": []})
    panel._send("tidy this network")
    assert panel.said[-1].startswith("Nothing moved")


def test_a_typed_layout_says_when_only_the_wires_changed(panel):
    panel._flow = Flow({"status": "updated", "moved": [], "smoothed": True})
    panel._send("tidy this network")
    assert "Nothing moved" in panel.said[-1] and "wires are now smooth" in panel.said[-1]


@pytest.mark.parametrize("line,asked,status,words", [
    ("smooth wires", True, "updated", "The wires in /obj are now smooth. From now on Flow draws smooth wires."),
    ("smooth wires", True, "unchanged", "The wires in /obj are already smooth."),
    ("straight wires", False, "updated", "The wires in /obj are now straight. From now on Flow leaves wires as they are."),
])
def test_the_wire_style_by_prompt(panel, line, asked, status, words):
    panel._flow = Flow({"status": status, "network": "/obj"})
    assert panel._send(line) is True
    assert panel._flow.asked == [asked] and words in panel.said[-1]


def test_a_layout_that_stops_leaves_the_words_to_flow(panel):
    panel._flow, before = Flow(None), list(panel.said)
    panel._send("tidy this network")
    assert panel.said == before


@pytest.mark.parametrize("line", ["tidy this network", "stop", "turn off local only"])
def test_the_last_turns_receipt_does_not_stay_under_a_new_line(panel, line):
    panel._flow = Flow({"status": "updated", "moved": ["/obj/a"]})
    panel._fill_turn_receipt([])
    assert "no changes this turn" in panel._receipt_stamp.text() and not panel._turn_receipt.isHidden()
    panel._send(line)
    assert panel._turn_receipt.isHidden() and not panel._receipt_stamp.text()


# -- nodes into a subnet -------------------------------------------------------------------

@pytest.fixture
def props(panel, monkeypatch):
    from dataclasses import replace
    panel.world = replace(STAGE, network="/obj/props", selection=("/obj/props/a", "/obj/props/b"))
    panel.calls, panel.result = [], ({"subnet": "/obj/props/legs", "contains": ["a", "b"], "wires_checked": 3}, None)
    panel._subnet_call = lambda given: panel.calls.append(given) or panel.result
    panel._spatial_launch = lambda work: work()
    panel._spatial_run_on_main = lambda fn: fn()
    monkeypatch.setattr(panel, "_show_turn_receipt", lambda *a, **k: None)
    return panel


def test_the_selected_nodes_go_into_a_subnet_without_the_model(props):
    assert props._send("put these in a subnet called legs") is True
    assert props.calls == [{"parent": "/obj/props", "type": "subnet", "name": "legs",
                            "contents": ["/obj/props/a", "/obj/props/b"]}]
    assert "Put 2 nodes in /obj/props/legs, as one undo step: a, b. Every wire" in props.said[-1]
    assert [m["role"] for m in props._messages] == ["user", "assistant"]        # the model hears of it


def test_a_subnet_with_nothing_selected_a_refusal_and_a_lost_wire_all_say_so(props):
    from dataclasses import replace
    from synapse.panel import prompt_drive
    props.result = (None, "Nothing was changed. The name 'legs' is taken in /obj/props; pick another.")
    props._send("put these in a subnet called legs")
    assert props.said[-1].startswith("The subnet was not made.") and "is taken" in props.said[-1]
    props.result = ({"subnet": "/obj/props/s", "contains": ["a"], "wire_errors": ["/obj/props/a to /obj/props/c input 0"]}, None)
    props._send("put these in a subnet")
    assert "no longer arrive: /obj/props/a to /obj/props/c input 0" in props.said[-1]
    props.world = replace(props.world, selection=())
    props._send("put these in a subnet")
    assert props.said[-1] == prompt_drive.NO_SELECTION and len(props.calls) == 2


def test_a_yes_to_an_offer_is_for_the_model(panel):
    panel._messages[:] = [{"role": "user", "content": "x"},
                          {"role": "assistant", "content": "I can lower it. Let me know if you want that."}]
    panel._send("yes")
    assert panel.said == [NO_MODEL]


def test_a_half_done_subnet_is_not_called_not_made(props):
    from synapse.server.collapse import PARTLY
    props.result = (None, "Bridge: %s: Houdini reported an error." % PARTLY)
    props._send("put these in a subnet")
    assert props.said[-1] == PARTLY + ": Houdini reported an error."


# -- which render, and what is said when the service can't tell ------------------------

def _two(panel, farm):
    farm.jobs = [record("a" * 32, "rendering", 2), record("b" * 32, "rendering", 2)]
    real = farm.answer

    def answer(kind, given):
        if kind == "jobs":
            return {"jobs": farm.jobs}
        if kind == "job":
            return next(job for job in farm.jobs if job["request_id"] == given["request_id"])
        return real(kind, given)
    farm.answer = answer
    panel._send("cancel the render")


@pytest.mark.parametrize("now,cancelled", [("complete", []), ("verifying", ["cancel"])])
def test_the_render_that_was_picked_is_cancelled_or_none(panel, farm, now, cancelled):
    from synapse.panel import prompt_drive
    _two(panel, farm)
    first = prompt_drive.talk(panel).waiting.options[0].rpartition(", ")[2]
    at = next(i for i, job in enumerate(farm.jobs) if job["request_id"].startswith(first))
    farm.jobs[at] = record(farm.jobs[at]["request_id"], now, 3)
    panel._send("1")
    assert ran(farm) == cancelled
    if cancelled:
        assert next(a for t, a in farm.calls if t.endswith("cancel"))["request_id"] == farm.jobs[at]["request_id"]
    else:
        assert panel.said[-1] == "That render has ended, so nothing was cancelled."


def _failing(farm, kinds):
    class Failed(Call):
        def start(self):
            for fn in self.failed.to:
                fn("service down")
            for fn in self.finished.to:
                fn()
    real = farm.answer
    farm.answer = lambda kind, given: Failed(None) if kind in kinds else real(kind, given)
    made = farm.__class__.__call__

    def call(self, tool, arguments):
        got = made(self, tool, arguments)
        return got._answer if isinstance(got._answer, Failed) else got
    farm.__class__ = type("FailingFarm", (farm.__class__,), {"__call__": call})


@pytest.mark.parametrize("line", ["render status", "cancel the render"])
def test_a_list_that_cannot_be_read_is_not_no_render(panel, farm, line):
    _failing(farm, ("jobs",))
    panel._send(line)
    assert panel.said[-1] == "The list of renders could not be read. service down"


def test_a_status_error_is_not_a_changed_render(panel, farm):
    panel._send("render this")
    panel._send("yes")
    _failing(farm, ("job",))
    panel._send("render status")
    panel._send("yes")
    assert ran(farm) == ["prepare"] and panel.said[-1] == "The render was not started. service down"


def test_a_cancel_the_window_refused_leaves_no_wait(panel, farm):
    """A click in the Render window came first, so the typed cancel is never sent."""
    from synapse.panel import prompt_render
    panel._send("render this")
    panel._send("yes")
    panel._send("yes")
    window, render = panel._render_workspace_dialog, panel._prompt_render
    window._model.pending = "submit"
    render._stop()
    window._model.pending = None
    panel._send("render status")
    assert panel.said[-1] != prompt_render.WAIT


class Held:
    """A service that answers when told to, and fails where told to."""

    def __init__(self, farm):
        self.farm, self.queue = farm, []
        farm.__class__ = type("HeldFarm", (farm.__class__,), {"__call__": lambda _farm, tool, given: self.call(tool, given)})

    def call(self, tool, given):
        self.farm.calls.append((tool, given))
        call = Call(None)
        call.start = lambda: self.queue.append((tool.rpartition("_")[2], given, call))
        return call

    def answer(self, kind, error=None):
        at = next(i for i, (k, _g, _c) in enumerate(self.queue) if k == kind)
        kind, given, call = self.queue.pop(at)
        for fn in call.failed.to if error else call.succeeded.to:
            fn(error or self.farm.answer(kind, given))
        for fn in call.finished.to:
            fn()


def test_a_scene_that_could_not_be_read_is_not_prepared_from_an_older_reading(panel, farm):
    panel._send("render this")
    panel._send("yes")
    farm.calls.clear()
    held = Held(farm)
    panel._send("render frames 1-2")
    panel._send("yes")
    held.answer("capabilities")
    held.answer("inspect", error="Houdini is busy")
    assert ran(farm) == [] and "could not be read" in panel.said[-1]


def test_prepare_in_the_render_window_meanwhile_is_not_started_by_the_first_yes(panel, farm):
    held = Held(farm)
    panel._send("render this")
    panel._send("yes")
    held.answer("capabilities")
    model = panel._render_workspace_dialog._model
    model.job = record("c" * 32, "prepared", 3)
    held.answer("inspect")
    assert ran(farm) == [] and "Render window was used meanwhile" in panel.said[-1]


def test_a_render_chosen_in_recent_is_not_cancelled_for_the_picked_one(panel, farm):
    _two(panel, farm)
    held = Held(farm)
    panel._send("1")
    held.answer("jobs")
    model = panel._render_workspace_dialog._model
    model.select_job(next(i for i in ("a" * 32, "b" * 32) if i != model.job["request_id"]))
    held.answer("job")
    assert ran(farm) == [] and "nothing was done" in panel.said[-1]


@pytest.mark.parametrize("note", ["", "timed out"])
def test_a_render_started_in_the_window_is_not_called_not_started(panel, farm, note):
    panel._send("render this")
    panel._send("yes")
    model = panel._render_workspace_dialog._model
    model.job = dict(model.job, state="rendering")      # what the closed window last heard
    model.observation_note = note
    farm.job = record(model.job["request_id"], "failed", model.job["revision"] + 1)
    panel._send("yes")
    assert ran(farm) == ["prepare"] and "not started" not in panel.said[-1]
    assert "Rendering" not in panel.said[-1] and "needs attention" in panel.said[-1]


def test_a_scene_never_saved_is_told_to_save_not_to_try_again(panel, farm):
    real = farm.answer
    farm.answer = lambda kind, given: dict(real(kind, given), source_hip="", note="Save the scene first.") if (
        kind == "inspect") else real(kind, given)
    panel._send("render this")
    panel._send("yes")
    assert ran(farm) == [] and panel.said[-1] == "The render was not prepared. Save the scene first."


def test_the_scenes_own_frames_are_not_those_of_the_render_before(panel, farm):
    panel._send("render this")
    panel._send("yes")
    panel._send("no")
    real = farm.answer
    farm.answer = lambda kind, given: dict(real(kind, given), frames=[1, 100, 1]) if kind == "inspect" else real(kind, given)
    panel._render_workspace_dialog._model.new_render()
    panel._send("render this")
    assert "own frame range" in panel.said[-1]
    panel._send("yes")
    assert [a["frames"] for t, a in farm.calls if t.endswith("prepare")][-1] == "1-100"


def test_a_recipe_the_panel_does_not_list_says_so_to_the_model():
    from synapse.panel.command_palette import DROPPED_RECIPES
    from synapse.server.handlers import SynapseHandler
    listed = {r["name"]: r.get("not_offered") for r in SynapseHandler()._handle_list_recipes({})["recipes"]}
    assert listed["pyro_fire_sim"] and {n for n, why in listed.items() if why} == set(DROPPED_RECIPES) & set(listed)


def test_a_yes_to_a_render_already_going_says_how_it_is_going(panel, farm):
    panel._send("render this")
    panel._send("yes")
    model = panel._render_workspace_dialog._model
    model.job = farm.job = record(model.job["request_id"], "rendering", model.job["revision"] + 1)
    panel._send("yes")
    assert ran(farm) == ["prepare"] and panel.said[-1].startswith("Rendering")


def test_a_render_that_is_prepared_after_all_is_asked_about_again(panel, farm):
    panel._send("render this")
    panel._send("yes")
    model = panel._render_workspace_dialog._model
    model.job = dict(model.job, state="submitting")     # a click in the window whose answer never came
    panel._send("yes")
    assert ran(farm) == ["prepare"] and "Start rendering?" in panel.said[-1]


def test_render_this_prepares_afresh_and_start_the_render_says_when_it_was_prepared(panel, farm):
    from datetime import datetime
    panel._send("render this")
    panel._send("yes")
    panel._new_conversation()
    job = panel._render_workspace_dialog._model.job
    job["created_at"] = "2026-12-26T05:00:00+00:00"
    panel._send("start the render")
    when = datetime.fromisoformat(job["created_at"]).astimezone().strftime("%Y-%m-%d %H:%M")
    assert "Prepared: %s, from the scene as it was saved then" % when in panel.said[-1] and "Start rendering?" in panel.said[-1]
    panel._send("render this")
    assert "Prepare a render?" in panel.said[-1]
    panel._send("yes")
    assert ran(farm) == ["prepare", "prepare"]


def test_a_scene_open_only_for_a_moment_is_not_prepared_for_the_one_that_asked(panel, farm):
    real = farm.answer
    farm.answer = lambda kind, given: dict(real(kind, given), source_hip="C:/shots/other.hiplc") if (
        kind == "inspect") else real(kind, given)
    panel._send("render this")
    panel._send("yes")
    assert ran(farm) == [] and panel.said[-1].startswith("The scene file changed, so the render was not prepared.")


# -- the render a yes starts is the one whose text is on screen --------------------------

class Many(Farm):
    """Keeps every render. Each has a source of its own, so its text can be told from another's."""

    def __init__(self):
        super().__init__()
        self.kept, self.slow = {}, False

    def answer(self, kind, given):
        if kind == "jobs":
            return {"jobs": [dict(job) for job in self.kept.values()]}
        if kind in ("capabilities", "inspect"):
            return super().answer(kind, given)
        rid = given["request_id"]
        job = self.kept.get(rid) or record(rid, "preparing", 0)
        if kind == "prepare":
            job["plan"] = dict(job["plan"], source_node="/stage/OUT_%d" % (len(self.kept) + 1))
            job["digest"] = "%064d" % (len(self.kept) + 1)
        state = {"prepare": "preparing" if self.slow else "prepared", "submit": "rendering", "cancel": "cancelled"}.get(kind)
        if state:
            job = dict(job, state=state, revision=job["revision"] + 1, updated_at="%04d" % len(self.calls))
        self.kept[rid] = job
        return dict(job)


@pytest.fixture
def many(panel):
    from synapse.panel.render_workspace import RenderWorkspaceDialog
    made = Many()
    panel._render_workspace_dialog = RenderWorkspaceDialog(panel, transport_factory=made)
    return made


def _pick(panel, many, node):
    """A click on that render in the Render window's Recent list."""
    window = panel._render_workspace_dialog
    window._model.jobs.update({rid: dict(job) for rid, job in many.kept.items()})
    window._update_recent()
    window.recent.setCurrentIndex(window.recent.findData(
        next(rid for rid, job in many.kept.items() if job["plan"]["source_node"].endswith(node))))


def _prepared_late(panel, many):
    many.slow = True
    panel._send("render this")
    panel._send("yes")
    many.slow = False
    for job in many.kept.values():
        if job["state"] == "preparing":
            job.update(state="prepared", revision=job["revision"] + 1)
    panel._prompt_render._look()
    panel._prompt_render._look()


def _lost_click(panel, many):
    panel._render_workspace_dialog._model.job = dict(panel._render_workspace_dialog._model.job, state="submitting")
    panel._send("yes")


ROUTES = {
    "prepared just now": lambda panel, many: (panel._send("render this"), panel._send("yes")),
    "prepared later": _prepared_late,
    "asked by name": lambda panel, many: (panel._send("no"), panel._send("start the render")),
    "after render status": lambda panel, many: panel._send("render status"),
    "after another look": lambda panel, many: panel._send("open doctor"),
    "after a changed value": lambda panel, many: panel._send("make it 32 samples"),
    "after a click that got lost": _lost_click,
}


@pytest.mark.parametrize("picked,then", [(None, None), ("OUT_1", None), ("OUT_2", None), ("OUT_1", "back"), ("OUT_2", "back")])
@pytest.mark.parametrize("again", [None, "after render status", "after another look", "after a changed value"])
@pytest.mark.parametrize("route", ROUTES)
def test_a_yes_starts_only_the_render_whose_question_is_on_screen(panel, many, route, again, picked, then):
    for _ in range(2):
        panel._send("render this")
        panel._send("yes")
    ROUTES[route](panel, many)
    asked_about = panel._render_workspace_dialog._model.job["plan"]["source_node"]
    if picked:
        _pick(panel, many, picked)
    if again:
        ROUTES[again](panel, many)
    if then:
        _pick(panel, many, asked_about)
    asked = [said for said in panel.said if "Start rendering?" in said and "Type \u201cstart" not in said][-1]
    before = len(panel.said)
    panel._send("yes")
    started = [many.kept[a["request_id"]]["plan"]["source_node"] for t, a in many.calls if t.endswith("submit")]
    assert len(started) <= 1 and all("Source: %s\n" % node in asked for node in started)
    assert started or len(panel.said) > before
    if not picked and not again and route != "after a changed value":
        assert started


def test_a_question_whose_render_is_no_longer_selected_is_dropped(panel, many):
    from synapse.panel import prompt_drive
    for _ in range(2):
        panel._send("render this")
        panel._send("yes")
    _pick(panel, many, "OUT_1")
    panel._send("open doctor")
    assert panel.said[-1] == prompt_drive.OTHER_RENDER and prompt_drive.talk(panel).waiting is None
    panel._send("yes")
    assert "submit" not in ran(many)


# -- what Windows sends, and a no from the service ------------------------------------

class Failed(Call):
    def start(self):
        for fn in self.failed.to + self.finished.to:
            fn(*([self._answer] if fn in self.failed.to else []))


class GuardedFarm(Farm):
    """Checks a prepare with the real expansion guard first, as the service does, and answers in its words.
    Its plans hold the paths as ``plan_path`` writes them."""

    hip, plan_path, lost = "", staticmethod(lambda path: path), False

    def __call__(self, tool, given):
        from synapse.panel.render_presenter import failure_text
        from synapse.server.expansion_guard import check_command
        if not tool.endswith("prepare"):
            return super().__call__(tool, given)
        self.calls.append((tool, given))
        exc = None
        if self.lost:
            exc = RuntimeError("unknown_outcome: The answer did not arrive.")
            exc.outcome = {"outcome": "unknown_outcome"}
        else:
            try:
                check_command("farm_prepare", given, frozenset())
            except ValueError as refusal:
                exc = RuntimeError("failed: %s Next: Read the error; it names what failed." % refusal)
                exc.outcome = {"outcome": "failed"}
        if exc is not None:
            return Failed(failure_text(exc))
        answer = self.answer("prepare", given)
        answer["plan"].update({key: self.plan_path(given[key]) for key in ("source_hip", "output_root")})
        return Call(answer)

    def answer(self, kind, given):
        out = super().answer(kind, given)
        if kind == "inspect":
            out = dict(out, source_hip="" if self.unsaved else self.hip)
        return out


@pytest.fixture
def windows(panel, monkeypatch):
    from synapse.panel import prompt_drive
    from synapse.panel.render_workspace import RenderWorkspaceDialog
    made = GuardedFarm()
    panel._render_workspace_dialog = RenderWorkspaceDialog(panel, transport_factory=made)
    monkeypatch.setattr(prompt_drive, "_hip", lambda: made.hip)
    return made


@pytest.mark.parametrize("hip,folder", [
    ("E:/shows/shot/shot_v001.hiplc", "E:/shows/shot/renders/synapse"),
    ("Z:/my show/shot 010/shot.hip", "Z:/my show/shot 010/renders/synapse"),
    ("//server/share/shot/shot.hip", "//server/share/shot/renders/synapse"),
])
def test_a_render_asked_for_on_windows_is_prepared_and_so_is_the_next_one(panel, windows, hip, folder):
    windows.hip = hip
    windows.plan_path = lambda path: path.replace("/", "\\")        # what plans held before
    for number in (1, 2):
        panel._send("render this")
        panel._send("yes")
        assert ran(windows) == ["prepare"] * number and "Start rendering?" in panel.said[-1]
        assert windows.calls[-1][1]["output_root"] == folder
        panel._send("no")
    window = panel._render_workspace_dialog
    window._new_render()
    window._primary_action()                        # New render, then Prepare, in the Render window
    assert ran(windows) == ["prepare"] * 3 and window._model.can_submit


def test_a_folder_pasted_from_explorer_is_accepted_and_a_new_scene_gets_its_own(panel, windows):
    windows.hip = "E:/a/one.hip"
    window = panel._render_workspace_dialog
    panel._send("render this")
    panel._send("yes")
    panel._send("no")
    windows.hip = "E:/b/two.hip"
    panel._send("render this")
    panel._send("yes")
    assert windows.calls[-1][1]["output_root"] == "E:/b/renders/synapse"
    panel._send("no")
    window._new_render()
    window.destination.setText('"E:\\my renders"')          # Explorer's "Copy as path" adds the quotes
    window._primary_action()
    assert windows.calls[-1][1]["output_root"] == "E:/my renders" and window._model.can_submit


def test_a_refused_render_is_told_in_plain_words_and_can_be_asked_for_again(panel, windows):
    windows.hip = "E:/a/odd`name/one.hip"
    panel._send("render this")
    panel._send("yes")
    window = panel._render_workspace_dialog
    assert ran(windows) == ["prepare"] and panel.said[-1].startswith("The render was not prepared. Backtick in the ")
    assert "failed:" not in panel.said[-1] and "Next:" not in panel.said[-1]
    assert not panel._prompt_render._timer.isActive() and window._model.job is None
    assert panel.said[-1] == window._model.observation_note
    panel._send("render status")
    assert panel.said[-1] == "I don't see a render that is running or prepared."
    windows.hip = "E:/a/one.hip"
    panel._send("render this")
    panel._send("yes")
    assert "Start rendering?" in panel.said[-1]


def test_an_unsaved_scene_is_told_and_nothing_is_sent(panel, windows):
    windows.unsaved = True
    panel._send("render this")
    panel._send("yes")
    assert ran(windows) == [] and panel.said[-1] == "The render was not prepared. Save it."


def test_a_lost_answer_is_told_once_and_followed(panel, windows):
    windows.hip, windows.lost = "E:/a/one.hip", True
    panel._send("render this")
    panel._send("yes")
    told = [line for line in panel.said if "has not confirmed" in line]
    assert len(told) == 1 and "The answer did not arrive." in told[0] and "{" not in told[0]
    render, model = panel._prompt_render, panel._render_workspace_dialog._model
    assert render._timer.isActive() and model.job["state"] == "status_unavailable"
    windows.job = record(model.job["request_id"], "prepared", 2)
    render._look()                                  # the answer is read
    render._look()                                  # and told
    assert "Start rendering?" in panel.said[-1] and len([s for s in panel.said if "has not confirmed" in s]) == 1


def test_a_render_nobody_confirms_is_given_up_once_and_not_followed_for_ever(panel, windows):
    windows.hip, windows.lost = "E:/a/one.hip", True
    windows.job = {"status": "error", "error": "No render history exists here yet."}
    panel._send("render this")
    panel._send("yes")
    render = panel._prompt_render
    for _ in range(render.UNCONFIRMED_LOOKS + 5):
        render._look()
    assert len([line for line in panel.said if "could not confirm" in line]) == 1
    assert "could not confirm" in panel.said[-1] and render._following is None
    windows.jobs = []
    panel._send("render status")
    assert panel.said[-1] == "I don't see a render that is running or prepared."


def test_a_question_that_lands_while_the_model_answers_cannot_take_the_models_yes(panel, farm, monkeypatch):
    from synapse.panel import synapse_panel
    prepared = farm.answer

    def slow(kind, given):
        out = prepared(kind, given)
        if kind == "prepare":
            out = farm.job = record(given["request_id"], "preparing", 1)
        return out
    farm.answer = slow
    panel._send("render this")
    panel._send("yes")
    worker = panel._worker = Worker()
    worker.isRunning = lambda: False                # it has ended, but its last words are not on screen yet
    monkeypatch.setattr(synapse_panel, "_ACTIVE_PANEL_WORKERS", {worker})
    farm.job = record(panel._render_workspace_dialog._model.job["request_id"], "prepared", 2)
    panel._prompt_render._look()
    panel._prompt_render._look()
    assert "start the render" in panel.said[-1]
    panel._worker = None
    synapse_panel._ACTIVE_PANEL_WORKERS.clear()
    panel._send("yes")                              # to the model's own question
    assert ran(farm) == ["prepare"]
    panel._send("start the render")
    assert "Start rendering?" in panel.said[-1]


def test_the_reason_for_a_refusal_stands_after_the_windows_own_checks(panel, windows):
    windows.hip = "E:/a/one.hip"
    window = panel._render_workspace_dialog
    panel._send("render this")
    panel._send("yes")
    panel._send("no")
    window._new_render()
    window.destination.setText("E:/odd`name")
    window.show()
    window._primary_action()
    said = window._model.observation_note
    assert said.startswith("The render was not prepared. Backtick in the destination folder.")
    windows.answer = lambda kind, given, real=windows.answer: (
        {"status": "error", "error": "failed: This render request is not in the farm journal."} if kind == "job" else real(kind, given))
    for _ in range(3):
        window._poll()
        window.refresh()
        panel._prompt_render._look()
    window._take_response([{"kind": "job", "request_id": "a" * 32}, False, "failed: This render request is not in the farm journal."])
    assert window._model.observation_note == said and window._model.job is None
    assert "may still be running" not in window.status.text() and window._model.form["output_root"] == "E:/odd`name"
    window.close()


def test_an_answer_that_is_no_yes_keeps_the_request_it_answers(panel):
    from synapse.panel import prompt_drive
    from synapse.prompts.conversation import Question
    asked = Question("material", {"target": "/world/chair"}, line='make the "hero" chair [v2] metal')
    prompt_drive.ask(panel, asked)
    answer = "why is my chair so dark?"
    assert panel._send(answer) is False and any(s.startswith("Set aside: Material") for s in panel.said)
    left = prompt_drive.left_waiting(panel, answer)
    assert "make the hero chair v2 metal" in left and "nothing was built" in left
    assert prompt_drive.left_waiting(panel, answer) == left             # sent again after a connection failed
    assert prompt_drive.left_waiting(panel, "and what about the lamp?") == ""


def test_a_consent_that_was_set_aside_is_not_passed_on(panel):
    from synapse.panel import prompt_drive
    panel._send("turn off local only")
    panel._send("why is my chair so dark?")
    assert prompt_drive.left_waiting(panel, "why is my chair so dark?") == ""
