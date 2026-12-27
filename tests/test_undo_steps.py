"""How many times an artist presses Ctrl+Z to take a request back.

The road is the panel's own, on a scene with an undo list like Houdini's: each tool call
through the bridge and the real handler, then the tidy pass that runs when the turn ends."""
import importlib.util
from pathlib import Path

import pytest

from undo_list import Hou

import shared.bridge as bridge_module
from synapse.core import request_scope, undo_record
from synapse.core.protocol import SynapseCommand
from synapse.panel import bridge_adapter as adapter
from synapse.panel import organise_hook, turn_revert
from synapse.server import handlers, handlers_node, node_placement
from synapse.server import network_organise as org

TIDY = "SYNAPSE: Organise network"


class Request:
    """One request in the panel, from its first tool call to its receipt."""

    def __init__(self, hou, handler):
        self.hou, self.handler, self.made = hou, handler, []
        self.before = turn_revert.snapshot(hou.undos)

    def call(self, tool, kind, **payload):
        got = adapter.execute_through_bridge(
            tool, self.handler, SynapseCommand(id="t", type=kind, payload=payload))
        assert got.success, got.error
        self.made += request_scope.created_paths_from_result(tool, got.data)
        return got.data

    def make(self, parent, kind, name=None):
        given = {"parent": parent, "type": kind, **({"name": name} if name else {})}
        return self.call("houdini_create_node", "create_node", **given)["path"]

    def wire(self, source, target):
        self.call("houdini_connect_nodes", "connect_nodes", source=source, target=target)

    def end(self):
        self.tidied = organise_hook.organise_after_turn(
            {"made": self.made}, self.hou, enabled=True, studio_map=org.default_studio_map(),
            direction="vertical")
        self.after = turn_revert.snapshot(self.hou.undos)
        return self.steps()

    def steps(self):
        """The turn's own steps, the oldest first, in short."""
        said = turn_revert.turn_entries(self.before, self.after)
        return ["tidy" if label == TIDY else label.split(":")[1].strip().replace("houdini_", "")
                if turn_revert.is_synapse_label(label) else "artist" for label in reversed(said)]


@pytest.fixture
def hou(monkeypatch):
    undo_record.forget()                        # a request another file left open would mark these steps
    fake = Hou()
    monkeypatch.setattr(bridge_module, "_HOU_AVAILABLE", True)
    monkeypatch.setattr(bridge_module, "_GATES_AVAILABLE", False)
    monkeypatch.setattr(bridge_module, "hou", fake, raising=False)
    for module in (handlers, handlers_node):
        monkeypatch.setattr(module, "HOU_AVAILABLE", True)
        monkeypatch.setattr(module, "hou", fake, raising=False)
    node_placement._placed.clear()
    return fake


@pytest.fixture
def request_(hou, monkeypatch):
    bridge = bridge_module.LosslessExecutionBridge()
    monkeypatch.setattr(adapter, "get_bridge", lambda: bridge)
    handler = handlers.SynapseHandler()
    monkeypatch.setattr(handler, "_submit_logs", lambda *a, **kw: None)
    return lambda: Request(hou, handler)


def back(hou, times):
    for _ in range(times):
        hou.undos.performUndo()


def dots(parent, count, turn):
    """A chain of nodes of one department, made and wired one call at a time."""
    made = [turn.make(parent, "null", "n%d" % i) for i in range(count)]
    for source, target in zip(made, made[1:]):
        turn.wire(source, target)
    return made


def test_make_a_box_takes_two_presses_and_leaves_nothing(hou, request_):
    empty = hou.picture()
    turn = request_()
    box = turn.make(turn.make("/obj", "geo"), "box")
    built = hou.node(box).color().rgb()
    assert turn.end() == ["create_node", "create_node"]
    assert [r["status"] for r in turn.tidied] == ["updated", "updated"]
    assert hou.node(box).color().rgb() != built             # it was tidied all the same
    back(hou, 1)
    assert hou.node(box) is None and hou.node("/obj/geo1")
    back(hou, 1)
    assert hou.picture() == empty and hou.undos.undoLabels() == ()


def test_a_redo_brings_the_nodes_back(hou, request_):
    turn = request_()
    box = turn.make(turn.make("/obj", "geo"), "box")
    turn.end()
    back(hou, 2)
    assert len(hou.undos.redoLabels()) == 2
    hou.undos.performRedo()
    hou.undos.performRedo()
    assert hou.node(box) and turn_revert.snapshot(hou.undos) == turn.after
    back(hou, 2)
    assert not hou.node("/obj").children()


def test_a_box_in_a_geo_that_was_there_is_one_press(hou, request_):
    geo = hou.node("/obj").createNode("geo", "mine")
    before = hou.picture()
    turn = request_()
    turn.make(geo.path(), "box")
    assert turn.end() == ["create_node"]
    back(hou, 1)
    assert hou.picture() == before


def test_a_build_that_gets_a_box_and_a_note_keeps_one_tidy_step(hou, request_):
    empty = hou.picture()
    turn = request_()
    geo = turn.make("/obj", "geo")
    dots(geo, 5, turn)
    # The geo's own place and color, in /obj, add nothing. The box and the note inside it do.
    assert turn.end() == ["create_node"] * 6 + ["connect_nodes"] * 4 + ["tidy"]
    net = hou.node(geo)
    assert net.networkBoxes() and net.stickyNotes()
    back(hou, 1)
    assert not net.networkBoxes() and not net.stickyNotes() and len(net.children()) == 5
    back(hou, 10)
    assert hou.picture() == empty


def test_a_wired_pair_goes_back_through_its_wire(hou, request_):
    empty = hou.picture()
    turn = request_()
    dots("/stage", 2, turn)
    assert turn.end() == ["create_node", "create_node", "connect_nodes"]
    back(hou, 3)
    assert hou.picture() == empty


def test_another_node_beside_our_box_joins_it_in_one_step(hou, request_):
    first = request_()
    dots("/stage", 3, first)
    assert first.end()[-1] == "tidy"
    boxed = hou.picture()
    turn = request_()
    turn.make("/stage", "null", "late")
    assert turn.end() == ["create_node", "tidy"]
    assert "4 nodes" in hou.node("/stage").stickyNotes()[0].text()
    back(hou, 2)
    assert hou.picture() == boxed


def test_a_node_of_another_kind_beside_our_box_adds_no_step(hou, request_):
    first = request_()
    dots("/stage", 3, first)
    first.end()
    boxed = hou.picture()
    turn = request_()
    turn.make("/stage", "camera")
    assert turn.end() == ["create_node"]
    back(hou, 1)
    assert hou.picture() == boxed


@pytest.mark.parametrize("change", ["emptied", "fewer"])
def test_a_box_or_note_of_ours_that_changes_is_a_step(hou, request_, change):
    """The new node touches neither, but the pass also puts our older box right."""
    first = request_()
    made = dots("/stage", 3, first)
    first.end()
    for path in made if change == "emptied" else made[:1]:
        hou.node(path).destroy()
    before = hou.picture()
    turn = request_()
    turn.make("/stage", "camera")
    assert turn.end() == ["create_node", "tidy"]
    assert hou.picture()["stage"]["notes"] != before["stage"]["notes"]
    back(hou, 2)
    assert hou.picture() == before


def test_a_note_the_artist_deleted_stays_away_without_a_step(hou, request_):
    first = request_()
    dots("/stage", 3, first)
    first.end()
    hou.node("/stage").stickyNotes()[0].destroy()
    before = hou.picture()
    turn = request_()
    turn.make("/stage", "camera")
    assert turn.end() == ["create_node"]
    back(hou, 1)
    assert hou.picture() == before
    again = request_()
    again.make("/stage", "null", "late")
    assert again.end() == ["create_node", "tidy"] and not hou.node("/stage").stickyNotes()


def tidy(hou, paths, made):
    return org.apply_organise(hou, "/stage", paths, "vertical", org.default_studio_map(), {"made": made})


def test_a_node_the_request_did_not_make_is_never_touched_without_a_step(hou):
    for name in ("mine", "new"):
        hou.node("/stage").createNode("null", name)
    before, steps = hou.picture(), len(hou.undos.undoLabels())
    tidy(hou, ["/stage/mine", "/stage/new"], ["/stage/new"])
    assert hou.undos.undoLabels()[0] == TIDY and len(hou.undos.undoLabels()) == steps + 1
    back(hou, 1)
    assert hou.picture() == before


def test_a_node_of_the_artists_under_the_same_name_is_not_the_requests(hou, request_):
    turn = request_()
    path = turn.make("/stage", "null", "n0")
    hou.node(path).destroy()
    hou.node("/stage").createNode("null", "n0")
    before = hou.picture()
    assert turn.end()[-1] == "tidy"
    back(hou, 1)
    assert hou.picture() == before


def test_a_houdini_that_cannot_stay_quiet_gets_one_step(hou, request_, monkeypatch):
    monkeypatch.setattr(hou.undos, "disabler", None)
    turn = request_()
    turn.make("/stage", "null")
    assert turn.end() == ["create_node", "tidy"]


def test_undo_turned_off_by_the_artist_still_refuses(hou, request_):
    turn = request_()
    path = turn.make("/stage", "null")
    before = hou.picture()
    hou.undos.on = False
    with pytest.raises(org.SynapseUserError, match="Undo is disabled"):
        tidy(hou, [path], [path])
    assert hou.picture() == before


def test_a_write_that_fails_halfway_leaves_nothing_after_the_undo(hou, request_, monkeypatch):
    empty = hou.picture()
    turn = request_()
    turn.make("/stage", "null")
    turn.make("/stage", "camera")

    def refuse(color):
        raise RuntimeError("no color today")
    monkeypatch.setattr(hou.node("/stage/camera1"), "setColor", refuse, raising=False)
    monkeypatch.setattr(hou, "Error", RuntimeError)
    assert turn.end() == ["create_node", "create_node"]
    assert [(r["status"], r["undo_step"]) for r in turn.tidied] == [("failed", False)]
    assert hou.undos.areEnabled()                           # and undo is on again
    back(hou, 2)
    assert hou.picture() == empty


def test_an_edit_by_the_artist_before_the_tidy_goes_back_first(hou, request_):
    turn = request_()
    path = turn.make("/stage", "null")
    made_at = hou.node(path).position()
    hou.node(path).setPosition((40.0, 40.0))
    turn.end()
    back(hou, 1)
    assert hou.node(path).position() == made_at
    back(hou, 1)
    assert not hou.node("/stage").children()


def test_the_receipt_goes_when_the_steps_go(hou, request_):
    turn = request_()
    turn.make(turn.make("/obj", "geo"), "box")
    turn.end()
    gone = lambda: turn_revert.turn_gone(turn.before, turn.after, turn_revert.snapshot(hou.undos))  # noqa: E731
    assert not gone()
    back(hou, 1)
    assert gone()


def test_the_bridge_still_finds_its_undo_step(hou, request_):
    """The tidy pass switches undo off for a moment. A later call must not read that as its own."""
    first = request_()
    first.make("/stage", "null")
    first.end()
    seen = request_().call("houdini_create_node", "create_node", parent="/stage", type="camera")["_integrity"]
    assert seen["undo"] is True and seen["success"] and not seen["external_change_detected"]


# ---- the probe for real Houdini, tried on the stand-in ------------------------
@pytest.mark.parametrize("item", ["make_a_box", "five_nodes"])
def test_the_probe_can_tell(hou, monkeypatch, tmp_path, item):
    spec = importlib.util.spec_from_file_location(
        "first_five_probe", Path(__file__).resolve().parents[1] / "scripts/first_five_probe.py")
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    seen, right = getattr(probe, item)(hou, tmp_path)
    assert right is True, seen
    monkeypatch.setattr(org, "_touches_boxes_or_notes", lambda *a: item == "make_a_box")
    seen, right = getattr(probe, item)(hou, tmp_path)
    assert right is False, seen                 # each way of getting the steps wrong shows


# ---- the undo list itself ----------------------------------------------------
def test_groups_merge_empty_ones_add_nothing_and_loose_writes_are_steps(hou):
    stage, undos = hou.node("/stage"), hou.undos
    with undos.group("outer"):
        with undos.group("inner"):
            node = stage.createNode("null")
        node.setPosition((1, 1))
    with undos.group("empty"):
        pass
    node.setPosition((2, 2))
    with undos.disabler():
        assert not undos.areEnabled()
        node.setPosition((3, 3))
    assert undos.undoLabels() == ("Change", "outer") and node.position() == (3, 3)
    with undos.group("open"), pytest.raises(RuntimeError):
        undos.performUndo()
    undos.performUndo()
    assert node.position() == (1, 1) and undos.redoLabels() == ("Change",)
    undos.performUndo()
    assert not stage.children()
