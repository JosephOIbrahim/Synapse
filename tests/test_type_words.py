"""The node type an artist asks for by its Tab menu name is told to the model (panel/type_words.py)."""
import sys
from types import SimpleNamespace

import pytest

from synapse.panel import named_node, type_words
from test_named_node import SCENE, Node, scene  # noqa: F401 -- fixture

SOPS = {"mountain::2.0": "Mountain", "mountain": "Mountain", "smooth::2.0": "Smooth", "attribnoise": "Attribute Noise",
        "blast": "Blast", "labs::blast": "Blast", "polybevel::3.0": "PolyBevel", "null": "Null"}


@pytest.mark.parametrize("line, words", [
    ("add a mountain node between box1 and move1", ["mountain"]),
    ("Put an attribute noise sop after grid1", ["attribute noise"]),
    ("add another blast node and a new null node", ["blast"]),
    ("add a node after box1", []), ("add a new node", []), ("make the mountain bigger", []),
    ("delete the mountain node", []), ("what does the mountain node do?", [])])
def test_only_a_type_to_add_is_read(line, words):
    assert type_words.asked(line) == words


def test_only_an_exact_name_or_label_counts():
    assert type_words.known(["mountain", "Attribute noise", "poly bevel"], SOPS) == [
        ("mountain", "mountain", "Mountain"), ("Attribute noise", "attribnoise", "Attribute Noise"),
        ("poly bevel", "polybevel", "PolyBevel")]
    assert type_words.known(["hill", "bevel", "noise"], SOPS) == []


def geo(monkeypatch, scene):  # noqa: F811
    kind = lambda label: SimpleNamespace(hidden=lambda: False, deprecated=lambda: False, description=lambda: label)  # noqa: E731
    category = SimpleNamespace(name=lambda: "Sop", nodeTypes=lambda: {n: kind(label) for n, label in SOPS.items()})
    net = Node("/obj/geo1", "Object/geo")
    net.childTypeCategory = lambda: category
    scene.update({n.path(): n for n in (net, Node("/obj/geo1/box1", "Sop/box"), Node("/obj/geo1/move1", "Sop/xform"))})


def test_the_request_goes_out_with_the_type_and_the_nodes_it_names(monkeypatch, scene):  # noqa: F811
    """"There is no mountain node, and I don't see box1", with both there (a window, 22.0.508)."""
    geo(monkeypatch, scene)
    worker = SimpleNamespace(_system=SCENE.replace("Network: /stage", "Network: /obj/geo1"),
                             _asked=lambda: "add a mountain node between box1 and move1")
    named_node.name_what_is_there(worker)
    assert "/obj/geo1/box1 (box), /obj/geo1/move1 (xform)" in worker._system
    assert "Node types asked for, in this Houdini: mountain (Mountain)" in worker._system


def test_a_name_that_is_no_node_adds_nothing(monkeypatch, scene):  # noqa: F811
    from synapse.panel import prompt_world
    monkeypatch.setattr(prompt_world, "_nodes", lambda _hou: (list(scene.values()), True, False))
    assert named_node.in_scene("render frame24 in H22 at 1080p with v2.1", "/stage") == []


def test_a_busy_houdini_adds_nothing(monkeypatch):
    def busy(*_a, **_k):
        raise RuntimeError("busy")
    monkeypatch.setattr(named_node, "_look", busy)
    assert type_words.line("add a mountain node", "/obj/geo1") == ""
