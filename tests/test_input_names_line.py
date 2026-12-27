"""Which input takes what, in the reply about a node type.

A model that asks about ``vellumsolver`` got its parameters and nothing about its three inputs, so it
guessed, and a guess swaps the constraints with the collider. The names come from the packaged list
that was read from real nodes in the same build. A build without such a list gets no line.
"""
import importlib.util
import json
import sys
import types
import warnings
from pathlib import Path

import pytest

from synapse.routing import knowledge_compact as kc

ROOT = Path(__file__).resolve().parent.parent
BUILD = "22.0.508"
MEASURED = ROOT / "python/synapse/cognitive/tools/data" / f"connectivity_{BUILD}.json"


@pytest.fixture
def ask(monkeypatch):
    from synapse.routing.knowledge import KnowledgeIndex
    monkeypatch.setitem(sys.modules, "hou", types.SimpleNamespace(
        applicationVersion=lambda: (22, 0, 508), applicationVersionString=lambda: BUILD))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        index = KnowledgeIndex(rag_root=str(ROOT / "rag"))

    def reply(query, words=None, context=None):
        got = kc.compact_lookup(index, query, context, words)
        assert len(json.dumps(got, ensure_ascii=False)) <= kc.COMPACT_CAP
        return got["answer"].splitlines()
    return reply


def wires(lines):
    return [line for line in lines if line.startswith(("Inputs: ", "Outputs: "))]


@pytest.mark.parametrize("query, words, said", [
    ("vellumsolver", "", "Inputs: 0 = Vellum Geometry, 1 = Constraint Geometry, 2 = Collision Geometry. Outputs: the same."),
    ("vellumsolver", "substeps", "Inputs: 0 = Vellum Geometry, 1 = Constraint Geometry, 2 = Collision Geometry. Outputs: the same."),
    ("mpmsolver", "", "Inputs: 0 = MPM Sources, 1 = MPM Colliders, 2 = MPM Container."),
    ("copytopoints", "", "Inputs: 0 = Geometry to Copy, 1 = Target Points to Copy to."),
])
def test_a_node_reply_says_which_input_takes_what(ask, query, words, said):
    lines = ask(query, words, "sop")
    assert wires(lines) == [said]
    assert f"sop/{query}" in lines[0] and any(" -> " in line for line in lines), "its parameters are still there"


def test_the_context_decides_whose_inputs_are_named(ask):
    assert wires(ask("vellumsolver", context="dop")) == ["Inputs: 0 = Objects to Solve, 1 = Particle Forces, 2 = Post-Solve."]


@pytest.mark.parametrize("query, context", [("box", "sop"), ("merge", "sop"), ("subnet", "sop"), ("null", "sop"), ("filecache", "sop")])
def test_a_node_with_nothing_to_mix_up_gets_no_line(ask, query, context):
    assert not wires(ask(query, context=context))


def test_every_reply_with_the_line_stays_under_the_cap(ask):
    names = {"Sop": "sop", "Dop": "dop", "Lop": "lop", "Cop": "cop"}
    seen = 0
    for key in json.loads(MEASURED.read_text(encoding="utf-8"))["entries"]:
        category, name = key.split("/", 1)
        if category in names:
            seen += bool(wires(ask(name, "constraint geometry", names[category])))
    assert seen > 100


def test_another_builds_list_is_never_used():
    assert kc._wires_line("Sop", "vellumsolver", BUILD)
    assert kc._wires_line("Sop", "vellumsolver", "22.0.400"), "the first build's list has the major's number only"
    assert kc._wires_line("Sop", "vellumsolver", "22.0.999") == ""


def test_a_damaged_list_gives_no_line(monkeypatch, tmp_path):
    from synapse.core import wiring
    data = json.loads(MEASURED.read_text(encoding="utf-8"))
    data["entries"]["Sop/vellumsolver"]["input_labels"].reverse()
    (tmp_path / MEASURED.name).write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(wiring, "_PKG_CATALOG", tmp_path / "connectivity_21.json")
    assert kc._wires_line("Sop", "vellumsolver", BUILD) == ""


@pytest.mark.parametrize("labels, most, said", [
    (["Sub-Network Input #1", "Input 2"], 2, ""),
    (["Geometry", "Input 2"], 2, ""),
    (["Same", "Same"], 2, ""),
    (["Object", "Unused", "Forces\n\nAny number"], 3, "0 = Object, 2 = Forces"),
    (["A", "B"], 0, ""),
    (None, 2, ""),
    (list("ABCDEFGH"), 8, "0 = A, 1 = B, 2 = C, 3 = D, 4 = E, 5 = F, and 2 more"),
])
def test_only_names_that_say_something_are_given(labels, most, said):
    assert kc._ends(labels, most) == said


# -- reading the ones that are missing, in Houdini -------------------------------------------

class Node:
    def __init__(self, inputs):
        self.inputs = inputs

    def inputLabels(self):
        return self.inputs

    def outputLabels(self):
        return ["Output"]

    def destroy(self):
        pass

    def path(self):
        return "/obj/u1_probe_sop"


class Type:
    def __init__(self, inputs):
        self.inputs = inputs

    def minNumInputs(self):
        return 1

    def maxNumInputs(self):
        return len(self.inputs)

    def maxNumOutputs(self):
        return 1


@pytest.fixture
def probe(monkeypatch):
    spec = importlib.util.spec_from_file_location("introspect_connectivity", ROOT / "host" / "introspect_connectivity.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sops = {"mpmsolver": Type(["Sources", "Colliders"]), "mpmcollider": Type(["Geometry", "Container"]), "box": Type(["Any"])}

    class Home(Node):
        def createNode(self, name, *_a, **_k):
            if name == "mpmbroken":
                raise RuntimeError("no license")
            return Node(sops[name].inputs) if name in sops else Home([])
    hou = types.SimpleNamespace(applicationVersionString=lambda: BUILD, node=lambda _path: Home([]),
                                nodeTypeCategories=lambda: {"Sop": types.SimpleNamespace(nodeTypes=lambda: sops)})
    monkeypatch.setitem(sys.modules, "hou", hou)
    module.sops = sops
    return module


def stored(probe, inputs):
    entry = {"category": "Sop", "type_name": "mpmsolver", "sources": ["emitted:mpmsolver"], "min_inputs": 1, "max_inputs": 2,
             "output_count": 1, "instantiated": True, "num_ordered_inputs": None, "input_labels": inputs, "output_labels": ["Output"]}
    entries = {"Sop/mpmsolver": entry, "Lop/cube": {"category": "Lop", "type_name": "cube"}}
    return {"schema": probe.SCHEMA, "houdini_version": BUILD, "entries": entries, "blake2b": probe._stamp(entries), "probe_errors": []}


def test_the_missing_simulation_nodes_are_added_and_the_list_still_loads(probe, tmp_path):
    from synapse.core import wiring
    source, out = tmp_path / "old.json", tmp_path / "new.json"
    source.write_text(json.dumps(stored(probe, ["Sources", "Colliders"])), encoding="utf-8")
    assert probe.main(["--add-sims-to", str(source), "--out", str(out)]) == 0
    got = wiring.load_connectivity_catalog(out)["entries"]
    assert set(got) == {"Sop/mpmsolver", "Sop/mpmcollider", "Lop/cube"}
    assert got["Sop/mpmcollider"]["input_labels"] == ["Geometry", "Container"]
    assert got["Sop/mpmsolver"]["sources"] == ["emitted:mpmsolver"], "what was there stays as it was"


def test_nothing_is_added_when_a_known_node_answers_differently(probe):
    got = probe.add_sims(stored(probe, ["Colliders", "Sources"]))
    assert set(got["entries"]) == {"Sop/mpmsolver", "Lop/cube"} and set(got["not_added"]) == {"Sop/mpmcollider"}
    assert "Sop/mpmsolver: input_labels is stored as" in got["probe_errors"][0]


def test_a_node_that_cannot_be_made_does_not_lose_the_others(probe):
    probe.sops["mpmbroken"] = Type(["Geometry"])
    got = probe.add_sims(stored(probe, ["Sources", "Colliders"]))
    assert not got["entries"]["Sop/mpmbroken"]["instantiated"] and "Sop/mpmcollider" in got["entries"]


def test_another_build_is_refused(probe):
    with pytest.raises(SystemExit, match="22.0.400, and this is 22.0.508"):
        probe.add_sims(dict(stored(probe, []), houdini_version="22.0.400"))
