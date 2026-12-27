"""Take back and strip, typed in the panel: the list, the yes, and what is left alone."""
import pytest

pytest.importorskip("PySide6.QtGui")        # another test may have left a stand-in named PySide6
pytest.importorskip("pxr")
from synapse.core import undo_record  # noqa: E402
from synapse.prompts import reader, records  # noqa: E402
from synapse.prompts.world import World  # noqa: E402
from synapse.scene_recipes.names import NODE as NODE_KIND  # noqa: E402
from synapse.scene_recipes.names import Known  # noqa: E402
from synapse.touched import record  # noqa: E402
from tests.panel import dive_scenes as S  # noqa: E402
from tests.panel.test_dive_action import TO_MODEL, open_scene, panel  # noqa: E402,F401
from tests.touched.made import changed  # noqa: E402

NODE = "/stage/shot_fix"


@pytest.fixture(autouse=True)
def no_request():
    """A request another test left would be what "take back your last change" means."""
    undo_record.forget()
    yield
    undo_record.forget()


@pytest.fixture
def shot(panel, monkeypatch):
    s = open_scene(monkeypatch, S.lighting, [NODE])
    s.was = s.hou.node(NODE).parm(S.EXPOSURE).eval()
    changed(s, s.hou.node(NODE), {S.EXPOSURE: 6.0})
    s.value = lambda: s.hou.node(NODE).parm(S.EXPOSURE).eval()
    return s


@pytest.mark.parametrize("line", ["/take-back", "/take-back shot_fix", "/take-back all", "take back synapse's changes",
                                  "take back what synapse did to this", "please take back everything you changed on shot_fix",
                                  "take back your last change"])
def test_it_shows_the_list_and_waits_for_a_yes(panel, shot, line):
    before = shot.fingerprint()
    assert panel._send(line) is True
    assert "goes from 6 back to" in panel.asked[-1] and NODE in panel.asked[-1] and "yes or no" in panel.asked[-1]
    assert shot.fingerprint() == before and TO_MODEL not in panel.said
    panel._send("yes")
    assert shot.value() == shot.was and "Took back 1 setting" in panel.said[-1]


def test_a_no_changes_nothing(panel, shot):
    panel._send("/take-back")
    before = shot.fingerprint()
    panel._send("no")
    assert shot.fingerprint() == before and shot.value() == 6.0


def test_a_value_typed_while_the_question_waits_is_kept(panel, shot):
    panel._send("/take-back")
    shot.hou.node(NODE).parm(S.EXPOSURE).set(2.0)
    panel._send("yes")
    assert shot.value() == 2.0 and "Nothing was taken back" in panel.said[-1]


def test_a_value_typed_since_is_named_and_not_asked_about(panel, shot):
    shot.hou.node(NODE).parm(S.EXPOSURE).set(2.0)
    panel._send("/take-back")
    assert "nothing SYNAPSE set" in panel.said[-1] and "it was changed since" in panel.said[-1]
    assert panel._prompt_talk.waiting is None and shot.value() == 2.0


def test_nothing_selected_asks_which(panel, shot, monkeypatch):
    monkeypatch.setattr(shot.hou, "selectedNodes", lambda: (), raising=False)
    panel._send("/take-back")
    assert "Which node?" in panel.asked[-1]
    panel._send("shot_fix")
    assert "goes from 6 back to" in panel.asked[-1]


@pytest.mark.parametrize("line", ["/strip-records", "strip synapse's records", "remove the synapse history from this scene"])
def test_strip_asks_then_leaves_no_record(panel, shot, line):
    assert panel._send(line) is True
    assert "1 node holds them" in panel.asked[-1] and shot.hou.node(NODE).userData(record.KEY)
    panel._send("yes")
    assert not [n for n in (shot.hou.node("/"), *shot.hou.node("/").allSubChildren())
                if n.userData(record.KEY) or n.userData(record.SCENE_KEY)]
    assert shot.value() == 6.0 and "Removed SYNAPSE's records" in panel.said[-1]
    panel._send(line)
    assert "no records" in panel.said[-1]


def test_strip_says_that_the_note_of_a_decision_stays(panel, shot):
    from synapse.server import decided_nodes
    decided_nodes.mark(shot.hou, [{"node": NODE, "parm": S.EXPOSURE}])
    panel._send("/strip-records")
    assert "1 node holds a note for a saved decision, with the node's path at that time. This doesn't remove it." in panel.asked[-1]
    panel._send("yes")
    assert shot.hou.node(NODE).userData(decided_nodes.KEY)
    panel._send("/strip-records")
    assert "no records of its changes" in panel.said[-1] and "1 node holds a note for a saved decision" in panel.said[-1]


@pytest.mark.parametrize("line", [
    "take it back", "take that back", "take this back", "undo your changes", "revert what you did", "take back session permissions",
    "take back the model permissions", "remove the history", "strip the records", "delete the history node", "take back the light",
    "take back what synapse did and make it brighter", "how do i take back synapse's changes", "clear the chat history",
    "don't take back your changes", "why did you take back your changes"])
def test_other_lines_are_not_these(line):
    assert not records.might(line)


def noted(shot, edit=""):
    """A sticky note an older release left, with the request in it."""
    import json
    from synapse.server.network_organise import METADATA_KEY
    text, net = "SYNAPSE · Lighting · made 1 node · request: warm key for Harbour", shot.hou.node("/stage")
    note = net.createStickyNote("synapse_note_lighting")
    note.setText(text + edit)
    net.setUserData(METADATA_KEY, json.dumps({"boxes": {}, "notes": {note.name(): text}, "deleted_notes": []}))
    return note


def test_strip_lists_the_words_and_takes_them_out(panel, shot):
    note = noted(shot)
    panel._send("/strip-records")
    assert "synapse_note_lighting" in panel.asked[-1] and "Harbour" in panel.asked[-1] and "Harbour" in note.text()
    panel._send("yes")
    assert note.text() == "SYNAPSE · Lighting · made 1 node" and panel._prompt_talk.waiting is None


@pytest.mark.parametrize("answer, kept", [("no", True), ("yes", False)])
def test_an_edited_note_gets_a_question_of_its_own(panel, shot, answer, kept):
    note = noted(shot, "\nSam's line")
    panel._send("/strip-records")
    assert "I'll ask about it after" in panel.asked[-1]
    panel._send("yes")
    assert "Harbour" in note.text() and "Sam's line" in panel.asked[-1] and "yes or no" in panel.asked[-1]
    panel._send(answer)
    assert ("Harbour" in note.text()) is kept and "Sam's line" in note.text()


# -- the history in the USD, and SYNAPSE's own layer -----------------------------------------------

@pytest.mark.parametrize("line, node", [
    ("/usd-history", "SYNAPSE_HISTORY"), ("keep the history in the usd", "SYNAPSE_HISTORY"),
    ("/own-layer", "SYNAPSE_LAYER"), ("keep synapse's work on its own layer", "SYNAPSE_LAYER"),
    ("put your work on its own usd layer", "SYNAPSE_LAYER")])
def test_these_ask_first(panel, shot, line, node):
    before = shot.fingerprint()
    assert panel._send(line) is True
    assert "yes or no" in panel.asked[-1] and node in panel.asked[-1]
    assert shot.fingerprint() == before and TO_MODEL not in panel.said
    panel._send("yes")
    assert shot.hou.node("/stage/" + node) is not None or shot.hou.node(NODE.rsplit("/", 1)[0] + "/" + node) is not None


def test_off_and_on_need_no_question(panel, shot):
    panel._send("/own-layer off")
    assert "isn't on a layer" in panel.said[-1]
    panel._send("/own-layer")
    panel._send("yes")
    panel._send("hide synapse's work")
    assert "layer is off" in panel.said[-1] and "render" in panel.said[-1]
    panel._send("/own-layer on")
    assert "in the picture again" in panel.said[-1]
    panel._send("/usd-history off")
    assert "No history goes into the USD" in panel.said[-1]


def test_strip_names_the_history_node(panel, shot):
    panel._send("/usd-history")
    panel._send("yes")
    panel._send("/strip-records")
    assert "SYNAPSE_HISTORY" in panel.asked[-1]
    panel._send("yes")
    assert not [n for n in shot.hou.node("/").allSubChildren() if n.name() == "SYNAPSE_HISTORY"]


@pytest.mark.parametrize("line", ["hide the light", "turn off the layer", "turn your lights off", "keep the history",
                                  "write the history to usd and render", "what is synapse's layer", "/own-layer blue"])
def test_other_lines_are_not_a_switch(line):
    assert not records.might(line) and not records.slash(line)


# ---- beside "undo that" -----------------------------------------------------------------
@pytest.fixture
def listed(shot, monkeypatch):
    """The scene with an undo list, and one request of the panel's in it."""
    from synapse.panel import undo_request
    from tests.undo_list import UndoList
    undos = shot.hou.undos = UndoList()
    monkeypatch.setattr(undo_request, "_hou", lambda: shot.hou)
    return undos


def test_undo_that_after_a_take_back_undoes_the_take_back(panel, shot, listed, monkeypatch):
    from synapse.panel import undo_request
    from synapse.touched import back
    put = back._put

    def typed(parm, state, hou):
        old = record.typed(parm, hou)
        listed.write("set", lambda: put(parm, state, hou), lambda: put(parm, old, hou))
    monkeypatch.setattr(back, "_put", typed)
    panel._send("/take-back")
    panel._send("yes")
    assert shot.value() == shot.was and listed.undoLabels()[0].startswith(back.UNDO_LABEL + " (request ")
    assert undo_request.take(panel, "undo that") is True
    assert shot.value() == 6.0


def test_with_a_request_in_the_undo_list_the_line_means_that_request(panel, shot, listed):
    undo_record.begin("make it brighter")
    with undo_record.build("SYNAPSE: set", listed):
        listed.write("set", lambda: None, lambda: None)
    assert panel._send("take back your last change") is True
    assert panel.asked[-1].startswith('Took back "make it brighter"') and shot.value() == 6.0


@pytest.mark.parametrize("line", ["take back what you did to the shot fix", "take back what synapse did to shot-fix",
                                  "take back what you changed on the Shot Fix node"])
def test_a_name_said_with_a_space_finds_its_node(panel, shot, line):
    before = shot.fingerprint()
    panel._send(line)
    assert "goes from 6 back to" in panel.asked[-1] and "yes or no" in panel.asked[-1] and shot.fingerprint() == before


def test_another_name_only_offers_what_is_selected(panel, shot):
    before = shot.fingerprint()
    panel._send("take back what you did to the hero lamp")
    assert "Which node?\n1. " + NODE in panel.asked[-1] and shot.fingerprint() == before
    panel._send("1")
    assert "goes from 6 back to" in panel.asked[-1] and shot.fingerprint() == before


def _world(*names):
    things = tuple(Known("/stage/" + name, "light", NODE_KIND) for name in names)
    return World(things=things, selection=("/stage/" + names[0],))


@pytest.mark.parametrize("names, fits", [
    (("key_light", "fill_light"), "/stage/key_light"), (("keyLight",), "/stage/keyLight"),
    (("key_light", "key"), None), (("key_light", "keylight"), None), (("rim", "key"), "/stage/key")])
def test_two_nodes_that_fit_are_asked_about(names, fits):
    _, values, asks, options = records.read("take back what you did to the key light", _world(*names))
    if fits:
        assert values["node"] == fits and asks is None
    else:
        assert asks == "node" and set(options) == {"/stage/" + n for n in names} and "node" not in values


def test_an_open_which_node_is_not_shown_under_the_next_answer(panel, shot, monkeypatch):
    monkeypatch.setattr(shot.hou, "selectedNodes", lambda: (), raising=False)
    panel._send("/take-back")
    assert "Which node?" in panel.asked[-1]
    monkeypatch.setattr(shot.hou, "selectedNodes", lambda: (shot.hou.node(NODE),), raising=False)
    panel._send("who touched this?")
    assert "Which node?" not in panel.asked[-1]
    panel._send("yes")
    assert shot.value() == 6.0


@pytest.mark.parametrize("line", ["who touched the key light?", "who changed the key light", "who touched key_light"])
def test_the_question_finds_the_same_name(line):
    got = reader.read(line, _world("fill", "key_light"))
    assert (got.action, dict(got.values)) == ("dive_who", {"node": "/stage/key_light"})
