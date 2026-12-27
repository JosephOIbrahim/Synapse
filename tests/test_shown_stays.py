"""A new node beside the chain can't take the display and hide what the artist had."""
from __future__ import annotations

import contextlib
from types import SimpleNamespace

import pytest

from synapse.core import request_scope
from synapse.core.errors import SynapseUserError
from synapse.panel import view_words
from synapse.server import wiring

from test_5108_tool_fixes import Net, Node


def lops():
    net = Net("Lop")
    look = Node(net, "look")
    grade = Node(net, "grade", look)
    net.shown = Node(net, "out", grade)
    return net, look, grade, net.shown


def test_a_loose_lop_says_how_to_be_wired():
    net, _look, _grade, out = lops()
    said = wiring.hides(Node(net, "softbox"))
    assert "from %s to /obj/geo1/softbox" % out.path() in said and "isn't done" in said and len(said) <= 300


def test_a_side_branch_is_told_where_the_chain_goes_on():
    net, look, _grade, out = lops()
    said = wiring.hides(Node(net, "haze", look))
    assert look.path() in said and out.path() in said and len(said) <= 320


def test_a_node_already_in_the_chain_shows_there():
    _net, _look, grade, out = lops()
    assert "already feeds" in wiring.hides(grade)


def test_the_end_of_the_chain_may():
    net, _look, _grade, out = lops()
    assert wiring.hides(Node(net, "after", out)) is None and wiring.hides(out) is None


def test_the_first_node_may():
    assert wiring.hides(Node(Net("Lop"), "softbox")) is None


def test_a_sop_that_makes_its_own_may_and_says_what_is_gone():
    net = Net()
    net.shown = Node(net, "box1")
    ball = Node(net, "sphere1")
    assert wiring.hides(ball) is None and "merge" in wiring.no_longer_shown(ball)["display_note"]
    assert "bevel" in wiring.hides(Node(net, "bevel"))


@pytest.fixture
def flags(monkeypatch):
    from synapse.server import handlers_node as H
    net, *_ = lops()
    new = Node(net, "softbox")
    monkeypatch.setattr(H, "hou", SimpleNamespace(undos=SimpleNamespace(group=lambda _n: contextlib.nullcontext())), raising=False)
    monkeypatch.setattr(H, "HOU_AVAILABLE", True, raising=False)
    monkeypatch.setattr("synapse.server.main_thread.run_on_main", lambda fn, **_: fn())
    monkeypatch.setattr(H.deep_hands, "need", lambda _hou, _path: new)
    scope = request_scope.begin("test")

    def send(ours=True, may=False, **more):
        scope.forget(new.path())
        if ours:
            scope.record([new.path()])
        scope.view_may_move = may
        payload = request_scope.dispatch_input("houdini_set_parm", {"node": new.path(), "flags": {"display": True}, **more}, scope)
        H.NodeHandlerMixin()._handle_set_flags(payload)
        return net.shown is new
    yield send
    request_scope.end(scope)


def test_the_flag_call(flags):
    with pytest.raises(SynapseUserError, match="beside the chain"):
        flags()
    assert flags(may=True)              # "show me just the softbox"


def test_the_artists_own_node_is_theirs_to_show(flags):
    assert flags(ours=False)


@pytest.mark.parametrize("text", [
    "Show me just the new light", "Set the display flag on it", "Build a second version of the look on its own branch",
    "Replace the box with a sphere", "Make a separate null, don't wire it", "Use a torus instead",
    "Add a material library, leave it unconnected",
])
def test_words_that_move_the_view(text):
    assert view_words.may_move(text)


@pytest.mark.parametrize("text", [
    "Add a softbox on the left", "Put a null called OUT at the end", "Let me know when the camera is in",
    "Add haze after the grade", "Bevel the edges a little", "Darken the background and add a rim light",
    "[Context: display flag on /stage/out]\nAdd a fill light", "",
])
def test_words_that_do_not(text):
    assert not view_words.may_move(text)
