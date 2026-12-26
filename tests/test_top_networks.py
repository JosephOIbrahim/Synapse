"""A TOP network works the same wherever it sits.

Stand-in for what Houdini 22.0.508 answered for a topnet in five places: its own category
follows the parent, what it holds is "Top" everywhere, and inside a geometry it is a SopNode
without getPDGGraphContext.
"""
import sys
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest

from test_tops import _handlers_hou, handler  # noqa: F401  (handler is a fixture)

FIVE = {"/obj/topnet1": "Object", "/tasks/topnet1": "TopNet", "/stage/topnet1": "Lop",
        "/out/topnet1": "Driver", "/obj/geo1/topnet1": "Sop"}


class Node:
    def __init__(self, path, category, kind, holds=None, children=(), parent=None, items=None):
        self._path, self._category, self._kind, self._holds = path, category, kind, holds
        self._children, self._parent, self._items = list(children), parent, items
        self.made = []

    def path(self): return self._path
    def name(self): return self._path.rsplit("/", 1)[-1]
    def parent(self): return self._parent
    def children(self): return tuple(self._children)
    def isNetwork(self): return self._holds is not None
    def inputConnections(self): return ()
    def type(self): return NS(name=lambda: self._kind, category=lambda: NS(name=lambda: self._category))

    def childTypeCategory(self):
        assert self._holds, "Houdini was asked what a node holds that can hold nothing"
        return NS(name=lambda: self._holds)

    def createNode(self, kind, name=None):
        node = TopNode(f"{self._path}/{name or kind}", "Top", kind, parent=self)
        node.parm = lambda _name: None
        self._children.append(node)
        self.made.append(kind)
        return node


class TopNode(Node):
    graph = None

    def getPDGGraphContext(self): return self.graph or self._parent.graph

    def getPDGNode(self):
        if "scheduler" in self._kind:
            return NS(name="a pdg.Scheduler has no workItems")
        return None if self._items is None else NS(workItems=self._items)


class Graph:
    cooking = True

    def __init__(self): self.calls = []
    def cancelCook(self): self.calls.append("cancel")
    def pauseCook(self): self.calls.append("pause")
    def resumeCook(self): self.calls.append("resume")


def network(path, scheduler=True):
    category = FIVE[path]
    net = (Node if category == "Sop" else TopNode)(path, category, "topnet", "Top",
                                                   parent=Node(path.rsplit("/", 1)[0], "Manager", "x", category))
    net.graph = Graph()
    item = NS(state=NS(name="CookedSuccess"), cookTime=2.0, id=1, name="one")
    if scheduler:
        net._children.append(TopNode(path + "/localscheduler", "Top", "localscheduler", parent=net))
        net._children[0].parm = lambda _name: None
    net._children.append(TopNode(path + "/wedge1", "Top", "wedge", parent=net, items=[item]))
    net._children[-1].cookWorkItems = lambda block: net.graph.calls.append("cook")
    return net


@pytest.fixture(params=sorted(FIVE))
def net(request):
    made = network(request.param)
    with patch.object(_handlers_hou, "node", return_value=made):
        yield made


def test_cancel_pause_and_resume_reach_the_networks_own_graph(handler, net):  # noqa: F811
    path = net.path()
    assert handler._handle_tops_cancel_cook({"node": path})["cancel_api"] == "pdg.GraphContext.cancelCook"
    assert handler._handle_tops_pause_cook({"node": path})["status"] == "paused"
    assert handler._handle_tops_resume_cook({"node": path})["status"] == "resumed"
    assert net.graph.calls == ["cancel", "pause", "resume"]


def test_reports_read_the_network_and_not_a_single_node(handler, net):  # noqa: F811
    path = net.path()
    stats = handler._handle_tops_get_cook_stats({"node": path})
    assert (stats["is_network"], stats["total_items"], stats["total_cook_time"]) == (True, 1, 2.0)
    graph = handler._handle_tops_get_dependency_graph({"topnet_path": path})
    assert [n["total_items"] for n in graph["nodes"]] == [0, 1]
    assert handler._handle_tops_pipeline_status({"topnet_path": path})["total_items"] == 1


def test_scheduler_and_wedge_are_found_inside(handler, net):  # noqa: F811
    path = net.path()
    done = handler._handle_tops_configure_scheduler({"topnet_path": path, "max_concurrent": 2})
    assert done["scheduler_node"] == path + "/localscheduler"
    wedge = sys.modules[type(handler)._handle_tops_setup_wedge.__module__]
    assert wedge._resolve_or_create_wedge_node(net, path).path() == path + "/wedge1"
    assert handler._handle_wedge({"node": path})["node"] == path + "/wedge1"
    assert net.made == []


@pytest.mark.parametrize("path", sorted(FIVE))
def test_a_network_without_a_scheduler_gets_one(path):
    common = sys.modules["synapse.server.handlers_tops._common"]
    net = network(path, scheduler=False)
    with patch.object(_handlers_hou, "node", return_value=net), \
            patch.object(common, "place_node"), patch.dict(common._tops_warm_standby_done, clear=True):
        assert common._ensure_tops_warm_standby(path)["scheduler_created"]
    assert net.made == ["localscheduler"]


def nested():
    """/obj/geo1/topnet1 with a network of its own listed first, as after deleting the scheduler."""
    outer = network("/obj/geo1/topnet1", scheduler=False)
    inner = TopNode(outer.path() + "/inner", "Top", "topnet", "Top", parent=outer)
    inner.graph = Graph()
    item = NS(state=NS(name="CookedSuccess"), cookTime=1.0)
    inner._children.append(TopNode(inner.path() + "/wedge1", "Top", "wedge", parent=inner, items=[item]))
    inner._children[0].cookWorkItems = lambda block: inner.graph.calls.append("cook")
    outer._children.insert(0, inner)
    return outer, inner


def test_a_nested_network_and_the_one_around_it_each_keep_their_own_graph(handler):  # noqa: F811
    outer, inner = nested()
    for asked, other in ((outer, inner), (inner, outer)):
        with patch.object(_handlers_hou, "node", return_value=asked):
            handler._handle_tops_cancel_cook({"node": asked.path()})
        assert asked.graph.calls.pop() == "cancel" and not other.graph.calls


def test_a_nested_network_is_read_and_wedged_as_a_network(handler):  # noqa: F811
    _outer, inner = nested()
    path = inner.path()
    wedge = sys.modules[type(handler)._handle_tops_setup_wedge.__module__]
    with patch.object(_handlers_hou, "node", return_value=inner):
        assert handler._handle_tops_get_cook_stats({"node": path})["is_network"]
        assert len(handler._handle_tops_get_dependency_graph({"topnet_path": path})["nodes"]) == 1
        assert wedge._resolve_or_create_wedge_node(inner, path).path() == path + "/wedge1"
        assert handler._handle_wedge({"node": path})["node"] == path + "/wedge1"


@pytest.mark.parametrize("path", sorted(FIVE))
def test_a_top_node_leads_to_the_network_around_it(path):
    common = sys.modules["synapse.server.handlers_tops._common"]
    net = network(path, scheduler=False)
    with patch.object(_handlers_hou, "node", return_value=net.children()[0]), \
            patch.object(common, "place_node"), patch.dict(common._tops_warm_standby_done, clear=True):
        assert common._ensure_tops_warm_standby(path + "/wedge1")["scheduler_path"] == path + "/localscheduler"


def test_a_network_in_a_geometry_gets_a_plain_answer_from_tools_for_one_node(handler):  # noqa: F811
    net = network("/obj/geo1/topnet1")
    with patch.object(_handlers_hou, "node", return_value=net):
        for ask in (handler._handle_tops_get_work_items, handler._handle_tops_dirty_node,
                    handler._handle_tops_generate_items, handler._handle_tops_cook_node):
            with pytest.raises(ValueError, match="isn't a TOP node"):
                ask({"node": net.path()})


def test_what_is_and_is_not_a_top_network():
    from synapse.core.top_networks import is_top_network
    assert all(is_top_network(network(path)) for path in FIVE)
    assert is_top_network(Node("/tasks/t/multi_shot_render", "Top", "topnet", "Top"))
    assert not is_top_network(Node("/tasks/t/subnet1", "Top", "subnet", "Top"))
    assert not is_top_network(Node("/tasks/t/wedge1", "Top", "wedge"))
    assert not is_top_network(Node("/obj/geo1", "Object", "geo", "Sop"))
    assert not is_top_network(Node("/obj/geo1/box1", "Sop", "box"))
    assert not is_top_network(Node("/tasks", "Manager", "tasks", "TopNet"))


def test_a_geometry_is_still_refused(handler):  # noqa: F811
    geo = Node("/obj/geo1", "Object", "geo", "Sop")
    with patch.object(_handlers_hou, "node", return_value=geo):
        for ask in (handler._handle_tops_pause_cook, handler._handle_tops_resume_cook):
            with pytest.raises(ValueError, match="requires a TOP network"):
                ask({"node": "/obj/geo1"})
        for ask in (handler._handle_tops_get_dependency_graph, handler._handle_tops_pipeline_status):
            with pytest.raises(ValueError, match="not a TOP network"):
                ask({"topnet_path": "/obj/geo1"})


@pytest.mark.parametrize("path", sorted(FIVE))
def test_the_panel_sees_the_network_cook(monkeypatch, path):
    from synapse.panel.direct_tool import is_cooking
    net = network(path)
    monkeypatch.setitem(sys.modules, "hou", NS(node=lambda p: net if p == path else None))
    assert is_cooking(path) and not is_cooking("/obj/gone")
    net.graph.cooking = False
    assert not is_cooking(path)
