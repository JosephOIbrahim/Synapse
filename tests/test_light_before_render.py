"""A new light that the artist gave no place goes where the render gets it: before the render settings.

In a window a local model hung the light beside the chain or put it after the settings, three times of three."""
from types import SimpleNamespace

import pytest

from synapse.server import handlers_solaris_graph as graph
from synapse.server.graph_reading import place

VASE, KEY, FILL, RENDER = ("/stage/" + name for name in ("vase", "key", "fill", "render"))
RIM = {"id": "rim", "type": "light"}
BETWEEN = [(FILL, "rim"), ("rim", RENDER)]


def _place(connections, new=(RIM,), any_place=True, end=(FILL, RENDER), shown=RENDER, chain=(RENDER, FILL, KEY, VASE), listed=()):
    refs = {conn[side] for conn in connections for side in ("from", "to")} | set(listed)
    nodes = list(new) + [{"id": ref, "existing": True, "path": ref} for ref in sorted(refs) if ref.startswith("/")]
    look = {"held": {}, "shown": shown, "end": end, "chain": chain, "names": [VASE, KEY, FILL, RENDER]}
    got, wires, notes = place(nodes, connections, None, "/stage", lambda _t, types: dict(look, takes={t: t != "source" for t in types}),
                              any_place)
    assert {conn[side] for conn in wires for side in ("from", "to")} <= {spec["id"] for spec in got}
    return [(conn["from"], conn["to"]) for conn in wires], notes


def _wire(*pairs, **more):
    return [dict({"from": a, "to": b}, **more) for a, b in pairs]


@pytest.mark.parametrize("sent, why", [
    ([], "sent without a wire"),
    (_wire((VASE, "rim")), "beside the chain"), (_wire((KEY, "rim")), "beside the chain"), (_wire((FILL, "rim")), "beside the chain"),
    (_wire((RENDER, "rim")), "after the render settings"),
    (_wire((FILL, "rim"), replace=True), "beside the chain"), (_wire(("rim", RENDER), replace=True), "without the rest of the scene"),
    (_wire(("rim", RENDER)), "without the rest of the scene"), (_wire(("rim", RENDER), input=1), "without the rest of the scene"),
    (_wire((KEY, "rim"), ("rim", RENDER)), "without the rest of the scene")])
def test_a_light_without_a_place_goes_before_the_render_settings(sent, why):
    wires, notes = _place(sent)
    assert wires == BETWEEN and len(notes) == 1 and why in notes[0] and "between %s and %s" % (FILL, RENDER) in notes[0]


def test_a_node_listed_only_to_name_it_does_not_hold_the_light_back():
    assert _place([], listed=[KEY])[0] == BETWEEN


def test_a_light_and_a_camera_go_in_one_after_the_other():
    lens = {"id": "lens", "type": "camera"}
    assert _place([], [RIM, lens])[0] == [(FILL, "rim"), ("rim", "lens"), ("lens", RENDER)]
    assert _place(_wire(("lens", "rim"), (KEY, "lens")), [RIM, lens])[0] == [(FILL, "lens"), ("lens", "rim"), ("rim", RENDER)]


def test_with_no_render_settings_it_goes_after_the_node_on_display():
    more = dict(end=None, shown=FILL, chain=(FILL, KEY, VASE))
    assert _place([], **more)[0] == [(FILL, "rim")] == _place(_wire((KEY, "rim")), **more)[0]
    assert _place(_wire((FILL, "rim")), **more) == ([(FILL, "rim")], [])


@pytest.mark.parametrize("sent", [_wire((KEY, "rim")), _wire((RENDER, "rim")), _wire((KEY, "rim"), ("rim", RENDER)), []])
def test_a_place_the_artist_named_is_kept(sent):
    assert _place(sent, any_place=False) == ([(c["from"], c["to"]) for c in sent], [])


def test_before_the_render_settings_is_a_place_too_and_needs_the_scene_above_it():
    assert _place(_wire(("rim", RENDER)), any_place=False)[0] == BETWEEN


@pytest.mark.parametrize("sent, more", [
    (_wire((FILL, "rim"), ("rim", RENDER)), {}),                             # right as it is
    (_wire((VASE, "rim"), ("rim", RENDER), replace=True), {}), (_wire((KEY, "rim"), output=1), {}),
    (_wire(("/stage/other_scene", "rim")), {}),                              # another chain than the one on display
    (_wire((KEY, "rim")), {"new": [dict(RIM, type="xform")]}), (_wire((KEY, "rim")), {"new": [dict(RIM, type="source")]}),
    (_wire((KEY, "rim")), {"new": [dict(RIM, id="fill")], "end": (FILL, RENDER)}),
    (_wire((KEY, "rim"), (FILL, "rim2")), {"new": [RIM, dict(RIM, id="rim2")]}),
    (_wire((KEY, "rim")), {"shown": None, "end": None, "chain": ()})])
def test_everything_else_stays_as_it_was_sent(sent, more):
    if more.get("new", [{}])[0].get("id") == "fill":
        sent = _wire((KEY, "fill"))
    assert _place(sent, **more) == ([(c["from"], c["to"]) for c in sent], [])


class _Node:
    def __init__(self, parent, name, kind, above=None, at=0):
        self._parent, self._name, self._kind, self._above, self._at = parent, name, kind, above, at

    def path(self):
        return "/stage/" + self._name

    def parent(self):
        return self._parent

    def type(self):
        return SimpleNamespace(name=lambda: self._kind)

    def inputConnections(self):
        return [SimpleNamespace(inputNode=lambda: self._above, inputIndex=lambda: self._at, outputIndex=lambda: 0)] if self._above else []


@pytest.mark.parametrize("tail, end", [
    (["karmarendersettings"], ("fill", "n0")), (["rendersettings::2.0", "usdrender_rop"], ("fill", "n1", "n0")),
    (["karmarendersettings", "null"], ("fill", "n1", "n0")), (["null"], None), ([], None), (["null", "karmarendersettings"], ("n0", "n1")),
    (["karmarendersettings", "xform"], None)])
def test_the_render_nodes_at_the_end_are_found(monkeypatch, tail, end):
    parent = object()
    chain = [_Node(parent, "vase", "cube")]
    chain.append(_Node(parent, "fill", "light::2.0", chain[-1]))
    for at, kind in enumerate(tail):
        chain.append(_Node(parent, "n%d" % at, kind, chain[-1]))
    monkeypatch.setattr(graph, "hou", SimpleNamespace(node={node.path(): node for node in chain}.get), raising=False)
    found = graph._render_end(parent, chain[-1])
    assert found == (tuple("/stage/" + name for name in end) if end else None)


def test_settings_with_nothing_or_only_their_second_input_wired_are_no_end(monkeypatch):
    parent = object()
    vase = _Node(parent, "vase", "cube")
    monkeypatch.setattr(graph, "hou", SimpleNamespace(node=lambda path: vase), raising=False)
    assert graph._render_end(parent, _Node(parent, "render", "karmarendersettings")) is None
    assert graph._render_end(parent, _Node(parent, "render", "karmarendersettings", vase, at=1)) is None
