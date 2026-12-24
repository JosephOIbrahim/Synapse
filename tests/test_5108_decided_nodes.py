"""A saved decision still holds after its node was renamed, and against a new wire.

The nodes are stand-ins with the few hou.Node methods the module calls. The same
cases run on real nodes in harness/release-5.108/decision_probe.py.
"""
import contextlib
import json

import pytest

from synapse.memory.decision_links import conflicts
from synapse.panel import decision_hold
from synapse.server import decided_nodes, main_thread


class Node:
    def __init__(self, scene, path, *inputs):
        self.scene, self._path, self.wires, self.data = scene, path, list(inputs), {}
        scene.nodes[path] = self

    def path(self): return self._path
    def inputs(self): return tuple(self.wires)
    def inputNames(self): return ["input%d" % i for i in range(4)]
    def inputLabels(self): return self.inputNames()
    def sessionId(self): return id(self)
    def userData(self, key): return self.data.get(key)
    def setUserData(self, key, value): self.data[key] = value
    def isNetwork(self): return bool(self.allSubChildren())
    def allSubChildren(self, top_down=True, recurse_in_locked_nodes=True):
        return tuple(n for p, n in self.scene.nodes.items() if p.startswith(self._path + "/"))

    def rename(self, path):
        for old in [p for p in self.scene.nodes if p == self._path or p.startswith(self._path + "/")]:
            node = self.scene.nodes.pop(old)
            if node is not self:
                node._path = path + old[len(self._path):]
                self.scene.nodes[node._path] = node
        self._path = path
        self.scene.nodes[path] = self


class Scene:
    """hou, as far as this module sees it."""
    def __init__(self): self.nodes = {}
    def node(self, path): return self.nodes.get(path)
    def nodeBySessionId(self, sid): return next((n for n in self.nodes.values() if id(n) == sid), None)


KEY = {"node": "/stage/key", "parm": "exposure", "value": 2}


@pytest.fixture
def scene(monkeypatch):
    monkeypatch.setattr(main_thread, "quiet_history", lambda hou: contextlib.nullcontext())
    s = Scene()
    paper = Node(s, "/stage/paper")
    key = Node(s, "/stage/key", paper)
    Node(s, "/stage/fill")
    grade = Node(s, "/stage/grade", key)
    Node(s, "/stage/karma", grade)
    Node(s, "/stage/set")
    Node(s, "/stage/set/hero")
    return s


def held(scene, targets, tool, given):
    decided_rows = [{"id": "d1", "decision": "d", "targets": targets}]
    return conflicts(_memories(decided_rows), decided_nodes.resolve(scene, decision_hold.edits(tool, given)))


def _memories(rows):
    from synapse.memory.models import Memory
    out = []
    for row in rows:
        m = Memory(id=row["id"], content=row["decision"], summary=row["decision"])
        m.targets = row["targets"]
        out.append(m)
    return out


def _wire(source, target, index=0):
    return "houdini_connect_nodes", {"source": source, "target": target, "target_input": index}


@pytest.mark.parametrize("tool, given", [
    ("houdini_set_parm", {"node": "/stage/hero_key", "parm": "exposure", "value": 5}),
    ("houdini_set_parm", {"node": "/stage/hero_key", "flags": {"bypass": True}}),
    ("houdini_delete_node", {"node": "/stage/hero_key"}),
])
def test_a_renamed_node_is_still_the_decided_node(scene, tool, given):
    decided_nodes.mark(scene, [KEY])
    scene.node("/stage/key").rename("/stage/hero_key")
    (row,) = held(scene, [KEY], tool, given)
    said = decision_hold._change(row)
    assert "/stage/hero_key" in said and "inside" not in said


def test_two_renames_and_a_decision_after_each(scene):
    decided_nodes.mark(scene, [KEY])
    node = scene.node("/stage/key")
    node.rename("/stage/a")
    decided_nodes.mark(scene, [{**KEY, "node": "/stage/a"}])
    node.rename("/stage/b")
    assert decided_nodes.names(scene, node) == ["/stage/b", "/stage/key", "/stage/a"]


def test_deleting_a_renamed_network_takes_the_decided_node_along(scene):
    hero = {"node": "/stage/set/hero", "parm": "tx", "value": 1}
    decided_nodes.mark(scene, [hero])
    scene.node("/stage/set").rename("/stage/props")
    assert len(held(scene, [hero], "houdini_delete_node", {"node": "/stage/props"})) == 1


@pytest.mark.parametrize("given", [
    {"node": "/stage/hero_key", "parm": "exposure", "value": 2},
    {"node": "/stage/hero_key", "parm": "color", "value": 5},
    {"node": "/stage/fill", "parm": "exposure", "value": 5},
])
def test_a_harmless_edit_after_a_rename_is_not_held(scene, given):
    decided_nodes.mark(scene, [KEY])
    scene.node("/stage/key").rename("/stage/hero_key")
    assert held(scene, [KEY], "houdini_set_parm", given) == []


def test_a_copy_is_not_the_decided_node(scene):
    decided_nodes.mark(scene, [KEY])
    copy = Node(scene, "/stage/key2")
    copy.data = dict(scene.node("/stage/key").data)
    assert held(scene, [KEY], "houdini_delete_node", {"node": "/stage/key2"}) == []
    scene.node("/stage/key").rename("/stage/hero_key")
    assert held(scene, [KEY], "houdini_delete_node", {"node": "/stage/key2"}) == []
    assert len(held(scene, [KEY], "houdini_delete_node", {"node": "/stage/hero_key"})) == 1


@pytest.mark.parametrize("call", [
    _wire("/stage/fill", "/stage/grade"),                # takes the key's own wire
    _wire("/stage/paper", "/stage/grade"),               # goes around the key
    _wire("/stage/fill", "/stage/karma"),                # cuts the chain further down
])
def test_a_wire_that_takes_the_decided_node_out_is_held(scene, call):
    (row,) = held(scene, [KEY], *call)
    assert "/stage/key would no longer feed it" in decision_hold._change(row)


@pytest.mark.parametrize("call", [
    _wire("/stage/fill", "/stage/grade", 1),             # an empty input
    _wire("/stage/fill", "/stage/key"),                  # what goes into the key was not decided
    _wire("/stage/key", "/stage/grade"),                 # already so
    _wire("/stage/key", "/stage/karma"),                 # the key still feeds it
    _wire("/stage/nothing", "/stage/grade"),
])
def test_a_harmless_wire_is_not_held(scene, call):
    assert held(scene, [KEY], *call) == []


def test_a_node_inserted_into_the_wire_is_not_held(scene):
    scene.node("/stage/fill").wires = [scene.node("/stage/key")]
    assert held(scene, [KEY], *_wire("/stage/fill", "/stage/grade")) == []


def _graph(*links, **last):
    old = [{"id": n, "existing": True} for n in ("key", "fill", "grade")]
    wires = [{"from": a, "to": b} for a, b in links]
    wires[-1].update(last)
    return "synapse_solaris_build_graph", {"nodes": old + [{"id": "new", "type": "null"}], "connections": wires}


def test_a_graph_that_replaces_the_decided_node_is_held(scene):
    assert len(held(scene, [KEY], *_graph(("fill", "grade"), replace=True, input=0))) == 1
    assert len(held(scene, [KEY], *_graph(("fill", "new"), ("new", "grade"), replace=True, input=0))) == 1


def test_a_graph_that_keeps_the_decided_node_feeding_is_not_held(scene):
    assert held(scene, [KEY], *_graph(("key", "new"), ("new", "grade"), replace=True, input=0)) == []
    assert held(scene, [KEY], *_graph(("key", "new"), ("new", "grade"), insert=True)) == []


def test_a_decision_about_a_wire_holds_that_input_only(scene):
    done = decision_hold.edits(*_wire("/stage/paper", "/stage/key"))
    wire = decision_hold.targets("Paper is wired into key", done)
    assert wire == [{"node": "/stage/key", "parm": "input 0", "value": "/stage/paper"}]
    assert decision_hold.targets("Exposure stays low on key", done) == []
    decided_nodes.mark(scene, wire)
    scene.node("/stage/key").rename("/stage/hero_key")
    (row,) = held(scene, wire, *_wire("/stage/fill", "/stage/hero_key"))
    assert decision_hold._change(row) == ("This would wire /stage/fill into input 0 of /stage/hero_key. "
                                          "The decision was /stage/paper.")
    assert held(scene, wire, *_wire("/stage/fill", "/stage/hero_key", 1)) == []
    # Putting the decided wire back is not held, though its source has a new name.
    hero, paper = scene.node("/stage/hero_key"), scene.node("/stage/paper")
    paper.rename("/stage/backdrop")
    hero.wires = [scene.node("/stage/fill")]
    assert held(scene, wire, *_wire("/stage/backdrop", "/stage/hero_key")) == []


def test_a_graph_wire_without_an_input_is_appended_and_not_held(scene):
    tool, given = _graph(("fill", "grade"), replace=True)
    assert "input" not in given["connections"][0]
    assert decision_hold.edits(tool, given) == []


def test_unreadable_notes_fall_back_to_the_path(scene):
    scene.node("/stage/key").data[decided_nodes.KEY] = "not json"
    assert decided_nodes.names(scene, scene.node("/stage/key")) == ["/stage/key"]
    decided_nodes.mark(scene, [KEY, {"node": "/stage/gone"}])
    assert json.loads(scene.node("/stage/key").data[decided_nodes.KEY])["names"] == ["/stage/key"]
