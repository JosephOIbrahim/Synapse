"""Words of a request that older releases wrote into SYNAPSE's sticky notes, taken out again."""
import json

import pytest

from synapse.server.network_organise import METADATA_KEY
from synapse.touched import request_notes, strip

WORDS = "warm key for the Harbour spot"
NOTE = "synapse_note_lighting"


def written(words=WORDS):
    """The text as releases up to 5.111 wrote it. Today's note holds no request."""
    return "SYNAPSE · Lighting · made 1 node · request: " + words


def put(scene, path="/stage", text=None, kept=None, name=NOTE):
    """A note and the copy its network keeps, as saved by an older release."""
    net = scene.hou.node(path)
    with scene.building():
        text = written() if text is None else text
        if text:
            net.createStickyNote(name).setText(text)
        kept = written() if kept is None else kept
        if kept:
            net.setUserData(METADATA_KEY, json.dumps({"boxes": {"b": "Lighting"}, "notes": {name: kept}, "deleted_notes": ["old"]}))
    return net


def words_left(scene):
    root = scene.hou.node("/")
    held = [str(n.userDataDict()) + "".join(s.text() for s in n.stickyNotes()) for n in (root, *root.allSubChildren())]
    return [h for h in held if "Harbour" in h]


def test_todays_note_has_no_words_to_take_out(scene):
    from synapse.server.network_organise import _note_text
    put(scene, text=_note_text("Lighting", 3), kept=_note_text("Lighting", 3))
    found = request_notes.find(scene.hou)
    assert (found.ours, found.edited, found.left) == ([], [], [])


def test_the_words_go_from_the_note_and_its_copy_and_the_rest_stays(scene):
    net = put(scene)
    out = strip.strip(scene.hou)
    assert not words_left(scene) and out == {"cleared": ["/stage/" + NOTE], "left": []}
    assert net.stickyNotes()[0].text() == "SYNAPSE · Lighting · made 1 node"
    kept = json.loads(net.userData(METADATA_KEY))
    assert kept == {"boxes": {"b": "Lighting"}, "notes": {NOTE: net.stickyNotes()[0].text()}, "deleted_notes": ["old"]}


def test_a_network_deep_inside_is_reached(scene):
    net = scene.node(scene.geo(), "subnet", "deep")
    put(scene, net.path())
    strip.strip(scene.hou)
    assert not words_left(scene)


def test_a_deleted_note_still_has_its_copy_cleared(scene):
    put(scene, text="")
    [gone] = request_notes.find(scene.hou).ours
    assert gone.text == ""
    strip.strip(scene.hou)
    assert not words_left(scene)


@pytest.mark.parametrize("text, then", [
    (written() + "\nmy own line", "SYNAPSE · Lighting · made 1 node\nmy own line"),
    ("Ask Sam about: " + WORDS + ", then render", "Ask Sam about: , then render"),
    ("SYNAPSE · Lighting · request: warm key, Harbour, v2", "SYNAPSE · Lighting"),
])
def test_an_edited_note_waits_for_its_own_yes(scene, text, then):
    net = put(scene, text=text)
    [note] = request_notes.find(scene.hou).edited
    strip.strip(scene.hou)
    assert net.stickyNotes()[0].text() == text and "Harbour" not in net.userData(METADATA_KEY)
    assert request_notes.cut(scene.hou, [note]) == (["/stage/" + NOTE], [])
    assert net.stickyNotes()[0].text() == then and not words_left(scene)


def test_a_pasted_or_renamed_note_counts_as_edited(scene):
    put(scene, kept="", name=NOTE + "1")
    put(scene, scene.geo().path(), kept="", name="my_note")
    found = request_notes.find(scene.hou)
    assert not found.ours and {n.name for n in found.edited} == {NOTE + "1", "my_note"}


def test_an_artists_own_notes_are_never_listed(scene):
    put(scene, text="client request: warmer", kept="", name="todo")
    put(scene, scene.geo().path(), text="plain", kept="", name="other")
    found = request_notes.find(scene.hou)
    assert (found.ours, found.edited, found.left) == ([], [], [])


def test_an_edited_note_changed_again_while_the_question_waits_is_kept(scene):
    net = put(scene, text=written() + "\nmine")
    notes = request_notes.find(scene.hou).edited
    net.stickyNotes()[0].setText("all mine now")
    done, [(path, why)] = request_notes.cut(scene.hou, notes)
    assert done == [] and "changed after" in why and net.stickyNotes()[0].text() == "all mine now"


@pytest.mark.parametrize("raw", ["not json", "[]", '{"notes": 4}', '{"notes": {"a": 1}}', "[" * 5000])
def test_a_list_that_cannot_be_read_is_named_and_left(scene, raw):
    net = put(scene, kept="")
    with scene.building():
        net.setUserData(METADATA_KEY, raw)
    found = request_notes.find(scene.hou)
    assert [n.name for n in found.edited] == [NOTE] and found.left[0][0] == "/stage"
    out = strip.strip(scene.hou)
    assert net.userData(METADATA_KEY) == raw and ("/stage", found.left[0][1]) in out["left"]


def test_one_undo_step_each_and_reading_changes_nothing(scene):
    put(scene), put(scene, scene.geo().path(), text=written() + "\nmine")
    scene.loose.clear()
    before = scene.fingerprint()
    notes = request_notes.find(scene.hou).edited
    assert scene.fingerprint() == before
    strip.strip(scene.hou), request_notes.cut(scene.hou, notes)
    assert not scene.loose and not words_left(scene)


def test_a_note_in_a_locked_asset_is_named_and_never_called_cleared(scene):
    def inside(asset):
        asset.createStickyNote(NOTE).setText(written())
    tool = scene.asset(scene.geo(), "tool", "studio::tool::1.0", inside)
    with scene.building():
        tool.setUserData(METADATA_KEY, json.dumps({"boxes": {}, "notes": {NOTE: written()}, "deleted_notes": []}))
    found = request_notes.find(scene.hou)
    assert not found.ours and not found.edited and found.left[0][0] == tool.path() + "/" + NOTE
    out = strip.strip(scene.hou)
    assert out["cleared"] == [] and [path for path, _ in out["left"]] == [tool.path() + "/" + NOTE]
    assert tool.stickyNotes()[0].text() == written()
    assert "Harbour" not in tool.userData(METADATA_KEY)         # on the asset itself, so it can go
