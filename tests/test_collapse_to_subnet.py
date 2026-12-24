"""Existing nodes go into a subnet with every wire kept, and a lost wire is named.

Pure Python: no hou. The fake collapses the way HOM documents it; the real call
is checked by harness/probes/deep_look_probe.py.
"""
from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from synapse.core import request_scope
from synapse.server import collapse, handlers_node


class Net:
    def __init__(self, path, parent=None, display=False):
        self._path, self._parent, self.display = path, parent, display
        self.kids, self.ins, self.kind = {}, {}, "null"
        if parent is not None:
            parent.kids[self.name()] = self

    def path(self): return self._path
    def name(self): return self._path.rsplit("/", 1)[-1]
    def children(self): return tuple(self.kids.values())
    def type(self): return SimpleNamespace(name=lambda: self.kind, category=lambda: SimpleNamespace(name=lambda: "Sop"))
    def parent(self): return self._parent
    def node(self, name): return self.kids.get(name)
    def isDisplayFlagSet(self): return self.display
    def setDisplayFlag(self, on): self.display = on
    def isLockedHDA(self): return False
    def isInsideLockedHDA(self): return False
    def displayNode(self): return next((k for k in self.kids.values() if k.display), None)
    def subnetOutputs(self): return tuple(k for k in self.kids.values() if k.name().startswith("output"))

    def wire(self, index, source, output=0):
        self.ins[index] = (source, output)
        return self

    def inputConnections(self):
        return tuple(_conn(self, i, s, o) for i, (s, o) in sorted(self.ins.items()))

    def outputConnections(self):
        return tuple(_conn(n, i, s, o) for n in self._parent.kids.values()
                     for i, (s, o) in n.ins.items() if s is self)

    def collapseIntoSubnet(self, nodes, subnet_name=None):
        assert all(n.parent() is self for n in nodes)
        subnet = Net("%s/%s" % (self._path, subnet_name or "subnet1"), self)
        outside = [n for n in self.kids.values() if n not in nodes and n is not subnet]
        feeds = {}
        for node in nodes:
            for index, (source, output) in list(node.ins.items()):
                if source not in nodes:
                    slot = feeds.setdefault((source, output), len(feeds))
                    subnet.wire(slot, source, output)
                    node.ins[index] = (slot, None)       # one of the subnet's inputs
        ends = {}
        for target in outside:
            for index, (source, output) in list(target.ins.items()):
                if source in nodes:
                    if (source, output) not in ends:
                        ends[(source, output)] = len(ends)
                        Net("%s/output%d" % (subnet.path(), len(ends) - 1), subnet).wire(0, source, output)
                    target.ins[index] = (subnet, ends[(source, output)])
        for node in nodes:
            del self.kids[node.name()]
            node._path, node._parent = "%s/%s" % (subnet.path(), node.name()), subnet
            subnet.kids[node.name()] = node
        return subnet


def _conn(target, index, source, output):
    indirect = isinstance(source, int)
    return SimpleNamespace(
        inputNode=lambda: None if indirect else source, outputNode=lambda: target,
        inputIndex=lambda: index, outputIndex=lambda: 0 if indirect else output,
        subnetIndirectInput=lambda: SimpleNamespace(number=lambda: source) if indirect else None)


@pytest.fixture
def geo():
    root = Net("/obj/geo1")
    grid, noise = Net("/obj/geo1/grid", root), Net("/obj/geo1/noise", root)
    mask, merge = Net("/obj/geo1/mask", root), Net("/obj/geo1/merge", root, display=True)
    noise.wire(0, grid)
    mask.wire(0, noise).wire(1, grid)
    merge.wire(0, mask).wire(1, noise)
    return root


@pytest.fixture
def create(geo, monkeypatch):
    def find(path):
        node = SimpleNamespace(node=lambda _n: geo)
        if path == geo.path():
            return geo
        if not path.startswith(geo.path() + "/"):
            return None
        node = geo
        for part in path[len(geo.path()) + 1:].split("/"):
            node = node.node(part) if node is not None else None
        return node
    groups = []
    fake = SimpleNamespace(node=find, undos=SimpleNamespace(
        group=lambda label: groups.append(label) or nullcontext()))
    fake.selectedNodes = lambda: tuple(n for n in geo.kids.values() if getattr(n, "selected", False))
    monkeypatch.setattr(handlers_node, "hou", fake)
    monkeypatch.setattr(handlers_node, "HOU_AVAILABLE", True)
    import synapse.server.main_thread as main_thread
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, **_kw: fn())

    def _create(**payload):
        payload = {"parent": geo.path(), "type": "subnet", **payload}
        return handlers_node.NodeHandlerMixin()._handle_create_node(payload)
    _create.groups = groups
    return _create


def test_the_nodes_move_and_every_wire_still_arrives(geo, create):
    result = create(contents=["/obj/geo1/noise", "mask"], name="terrain")
    assert result["subnet"] == "/obj/geo1/terrain" and result["contains"] == ["noise", "mask"]
    assert result["wires_checked"] == 5
    assert "wire_errors" not in result and "note" not in result
    assert create.groups == ["synapse_collapse_to_subnet"]


def test_a_lost_wire_is_named_and_nothing_is_undone(geo, create, monkeypatch):
    real = Net.collapseIntoSubnet

    def drops_one(self, nodes, subnet_name=None):
        subnet = real(self, nodes, subnet_name)
        self.kids["merge"].ins.pop(1)
        return subnet
    monkeypatch.setattr(Net, "collapseIntoSubnet", drops_one)
    result = create(contents=["noise", "mask"])
    assert result["wire_errors"] == ["/obj/geo1/noise to /obj/geo1/merge input 1"]
    assert "one Ctrl+Z" in result["note"]


def _shader_style(geo, monkeypatch, helper):
    """A shader network's subnet: inputs and outputs run through helper nodes."""
    real = Net.collapseIntoSubnet

    def through_helpers(self, nodes, subnet_name=None):
        subnet = real(self, nodes, subnet_name)
        entry = Net(subnet.path() + "/entry", subnet)
        entry.type = lambda: SimpleNamespace(name=lambda: helper)
        for node in nodes:
            for index, (source, _out) in list(node.ins.items()):
                if isinstance(source, int):
                    node.ins[index] = (entry, source)
        ends = [subnet.kids.pop(name) for name in sorted(subnet.kids) if name.startswith("output")]
        one = Net(subnet.path() + "/suboutput1", subnet)
        one.kind = "suboutput"
        one.ins = {i: end.ins[0] for i, end in enumerate(ends)}
        subnet.subnetOutputs = lambda: tuple(source for source, _output in one.ins.values())      # as 22.0.508 answers
        return subnet
    monkeypatch.setattr(Net, "collapseIntoSubnet", through_helpers)


def test_wires_are_followed_through_a_shader_subnets_own_nodes(geo, create, monkeypatch):
    _shader_style(geo, monkeypatch, "subinput")
    result = create(contents=["noise", "mask"])
    assert result["wires_checked"] == 5 and "wire_errors" not in result and "note" not in result


@pytest.mark.parametrize("named, unread, wrong", [("mask", 0, 0), ("noise", 0, 1), ("_input1_obj_", 1, 0)])
def test_an_object_subnet_names_its_output_in_a_setting(geo, create, monkeypatch, named, unread, wrong):
    # Houdini 22.0.508: an object subnet has no output nodes and no display node.
    geo.node("merge").ins.pop(1)
    real = Net.collapseIntoSubnet

    def as_objects(self, nodes, subnet_name=None):
        subnet = real(self, nodes, subnet_name)
        del subnet.kids["output0"]
        subnet.type = lambda: SimpleNamespace(name=lambda: "subnet", category=lambda: SimpleNamespace(name=lambda: "Object"))
        subnet.parm = lambda name: SimpleNamespace(evalAsString=lambda: named) if name == "outputobj" else None
        return subnet
    monkeypatch.setattr(Net, "collapseIntoSubnet", as_objects)
    result = create(contents=["noise", "mask"], name="rig")
    assert result["wires_checked"] == 4 - unread
    assert len(result.get("wire_errors", ())) == wrong


def test_a_way_through_it_does_not_know_is_unconfirmed_not_lost(geo, create, monkeypatch):
    _shader_style(geo, monkeypatch, "subnetconnector")
    result = create(contents=["noise", "mask"])
    assert result["wires_checked"] == 3 and "wire_errors" not in result
    assert "not confirmed: 2" in result["note"]


def test_swapped_outputs_are_a_wire_error(geo, create, monkeypatch):
    real = Net.collapseIntoSubnet

    def swaps(self, nodes, subnet_name=None):
        subnet = real(self, nodes, subnet_name)
        ins = self.kids["merge"].ins
        ins[0], ins[1] = ins[1], ins[0]
        return subnet
    monkeypatch.setattr(Net, "collapseIntoSubnet", swaps)
    assert len(create(contents=["noise", "mask"])["wire_errors"]) == 2


def test_what_was_displayed_stays_displayed(geo, create):
    result = create(contents=["mask", "merge"])
    assert result["display_kept"] is True and geo.node("subnet1").display is True


def test_selection_takes_every_selected_node_not_the_five_the_model_was_shown(geo, create):
    for n in range(8):
        Net("/obj/geo1/sel%d" % n, geo).selected = True
    assert len(create(contents=["selection"])["contains"]) == 8


@pytest.mark.parametrize("payload, words", [
    ({"contents": ["selection"]}, "Nothing is selected"),
    ({"contents": ["noise", "ghost"]}, "No node at: ghost"),
    ({"contents": ["noise"], "name": "merge"}, "is taken"),
    ({"contents": ["noise"], "type": "merge"}, "only works with type 'subnet'"),
])
def test_a_bad_ask_changes_nothing(geo, create, payload, words):
    before = sorted(geo.kids)
    with pytest.raises(Exception, match=words):
        create(**payload)
    assert sorted(geo.kids) == before and create.groups == []


def test_nodes_from_two_networks_are_refused(geo):
    other = Net("/obj/geo2")
    box = Net("/obj/geo2/box", other)
    with pytest.raises(Exception, match="one network"):
        collapse.resolve(lambda _p: box, geo, ["noise", "/obj/geo2/box"])


def test_the_model_may_not_delete_the_subnet_that_holds_the_artists_nodes(create):
    result = create(contents=["noise", "mask"])
    assert request_scope.created_paths_from_result("houdini_create_node", result) == []


def test_without_contents_a_subnet_is_created_as_before(geo, create, monkeypatch):
    made = Net("/obj/geo1/empty", geo)
    monkeypatch.setattr(Net, "createNode", lambda self, kind, name=None: made, raising=False)
    monkeypatch.setattr(handlers_node, "place_node", lambda _n: None)
    monkeypatch.setattr(handlers_node.NodeHandlerMixin, "_get_bridge", lambda self: None, raising=False)
    assert create()["path"] == "/obj/geo1/empty"


def _as_vop(node, kind, flag):
    node.type = lambda: SimpleNamespace(name=lambda: kind, category=lambda: SimpleNamespace(name=lambda: "Vop"))
    node.isMaterialFlagSet = lambda: flag


@pytest.mark.parametrize("kind, flag", [
    ("mtlxstandard_surface", True), ("mtlxstandard_surface", False), ("mtlxsurfacematerial", False),
    ("mtlxdisplacement", False), ("subnet", True)])
def test_a_node_a_material_comes_from_stays_out(geo, create, kind, flag):
    _as_vop(geo.node("noise"), "mtlximage", False)
    _as_vop(geo.node("mask"), kind, flag)
    before = sorted(geo.kids)
    with pytest.raises(Exception, match="A material comes from mask"):
        create(contents=["noise", "mask"])
    assert sorted(geo.kids) == before and create.groups == []


def test_the_textures_that_feed_a_material_can_go_in(geo, create):
    _as_vop(geo.node("noise"), "mtlximage", False)
    _as_vop(geo.node("grid"), "mtlxmultiply", False)
    assert create(contents=["noise", "grid"])["contains"] == ["noise", "grid"]


def test_an_error_after_the_nodes_moved_is_not_called_nothing_done(geo, create, monkeypatch):
    real = Net.collapseIntoSubnet

    def halfway(self, nodes, subnet_name=None):
        real(self, nodes, subnet_name)
        raise RuntimeError("Paste error")
    monkeypatch.setattr(Net, "collapseIntoSubnet", halfway)
    with pytest.raises(Exception, match="partly done.*Paste error.*New: /obj/geo1/subnet1.*in place: /obj/geo1/noise"):
        create(contents=["noise"])

    def at_once(self, nodes, subnet_name=None):
        raise RuntimeError("Permission error")
    monkeypatch.setattr(Net, "collapseIntoSubnet", at_once)
    with pytest.raises(RuntimeError, match="^Permission error$"):
        create(contents=["mask"])
