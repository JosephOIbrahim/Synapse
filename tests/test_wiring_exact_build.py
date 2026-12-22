"""Wiring by label on a Houdini build whose connectivity was never measured.

A stand-in ``hou`` reports the build; this proves SYNAPSE's own branch, not
anything about what a real 22.0.508 contains.
"""
import hashlib
import json
import sys
import types

import pytest

from synapse.core import wiring
from synapse.core.wiring import WiringError, load_connectivity_catalog, wire_by_label
from synapse.server import solaris_graph_plan


def _hou(monkeypatch, build):
    mod = types.ModuleType("hou")
    mod.applicationVersion = lambda: tuple(int(x) for x in build.split("."))
    mod.applicationVersionString = lambda: build
    monkeypatch.setitem(sys.modules, "hou", mod)


def _stamp(value):
    return hashlib.blake2b(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8"),
                           digest_size=16).hexdigest()


def _connectivity(path, build, labels):
    entries = {"Sop/vellumsolver": {"category": "Sop", "type_name": "vellumsolver", "max_inputs": len(labels),
                                    "input_labels": labels, "instantiated": True, "num_ordered_inputs": 3}}
    path.write_text(json.dumps({"schema": wiring.CATALOG_SCHEMA, "houdini_version": build,
                                "blake2b": _stamp(entries), "entries": entries}), encoding="utf-8")


@pytest.fixture
def data_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(wiring, "_PKG_CATALOG", tmp_path / "connectivity_21.json")
    monkeypatch.setattr(wiring, "_CATALOG_CACHE", {})
    _connectivity(tmp_path / "connectivity_22.json", "22.0.400", ["Vellum Geometry", "Constraint Geometry"])
    return tmp_path


class _Named:
    def __init__(self, name, category=None):
        self._name, self._category = name, category

    def name(self):
        return self._name

    def category(self):
        return _Named(self._category)


class _Node:
    def __init__(self, labels=None):
        self.wired, self._labels = [], labels

    def type(self):
        return _Named("vellumsolver", "Sop")

    def setInput(self, index, source, output=0):
        self.wired.append((index, source, output))

    def inputLabels(self):
        if self._labels is None:
            raise RuntimeError("labels unavailable")
        return self._labels


def test_other_builds_index_is_refused_and_names_both_builds(monkeypatch, data_dir):
    _hou(monkeypatch, "22.0.508")
    node = _Node()
    with pytest.raises(WiringError) as err:
        wire_by_label(node, "Constraint Geometry", object())
    assert "22.0.400" in str(err.value) and "22.0.508" in str(err.value)
    assert node.wired == []
    assert load_connectivity_catalog(strict=False) is None


def test_live_labels_decide_when_inputs_moved(monkeypatch, data_dir):
    _hou(monkeypatch, "22.0.508")
    node = _Node(("Constraint Geometry", "Vellum Geometry"))
    assert wire_by_label(node, "Vellum Geometry", "src", source_output=1) == 1
    assert node.wired == [(1, "src", 1)]


def test_live_labels_outrank_a_matching_file(monkeypatch, data_dir):
    _hou(monkeypatch, "22.0.400")
    assert wire_by_label(_Node(("Extra", "Vellum Geometry")), "Vellum Geometry", "src") == 1


def test_label_missing_on_the_live_node_never_falls_back_to_the_file(monkeypatch, data_dir):
    _hou(monkeypatch, "22.0.400")
    node = _Node(("Renamed",))
    with pytest.raises(WiringError, match="Renamed"):
        wire_by_label(node, "Vellum Geometry", "src")
    assert node.wired == []


def test_label_on_two_live_inputs_is_refused(monkeypatch, data_dir):
    _hou(monkeypatch, "22.0.508")
    with pytest.raises(WiringError, match="more than one"):
        wire_by_label(_Node(("Geometry", "Geometry")), "Geometry", "src")


def test_explicit_index_escape_hatch_still_works(monkeypatch, data_dir):
    _hou(monkeypatch, "22.0.508")
    node = _Node()
    assert wire_by_label(node, "Anything", "src", index=2, allow_index=True) == 2
    assert node.wired == [(2, "src", 0)]


def test_exact_build_file_outranks_the_major_file(monkeypatch, data_dir):
    _connectivity(data_dir / "connectivity_22.0.508.json", "22.0.508", ["New", "Vellum Geometry"])
    _hou(monkeypatch, "22.0.508")
    assert load_connectivity_catalog()["houdini_version"] == "22.0.508"
    assert wire_by_label(_Node(), "Vellum Geometry", "src") == 1
    _hou(monkeypatch, "22.0.400")  # the cached files are judged per running build
    assert wire_by_label(_Node(), "Vellum Geometry", "src") == 0


def test_misnamed_exact_file_is_refused(monkeypatch, data_dir):
    _connectivity(data_dir / "connectivity_22.0.508.json", "22.0.400", ["Vellum Geometry"])
    _hou(monkeypatch, "22.0.508")
    with pytest.raises(WiringError, match="22.0.400"):
        load_connectivity_catalog()


def test_emitted_recipe_code_uses_live_labels(monkeypatch, data_dir):
    """Recipes send this import and call as text; it runs inside Houdini."""
    _hou(monkeypatch, "22.0.508")
    solver = _Node(("Constraint Geometry", "Vellum Geometry"))
    exec("from synapse.core.wiring import wire_by_label\n"
         "wire_by_label(solver, 'Vellum Geometry', cloth, source_output=0)\n", {"solver": solver, "cloth": "c"})
    assert solver.wired == [(1, "c", 0)]


def test_validator_skips_another_builds_slots(monkeypatch, data_dir):
    from synapse.cognitive.graph_validator import GraphValidator
    _hou(monkeypatch, "22.0.508")
    assert GraphValidator(object(), object())._catalog is None
    _hou(monkeypatch, "22.0.400")
    assert GraphValidator(object(), object())._catalog is not None


def test_validator_says_a_named_input_was_not_checked(monkeypatch, data_dir):
    from synapse.cognitive.graph_validator import GraphValidator

    class Oracle:
        input_arity = staticmethod(lambda t, c: (0, 3))
        output_count = staticmethod(lambda t, c: 1)
        input_labels = staticmethod(lambda t, c: [])
        is_typed_category = staticmethod(lambda c: False)

    from synapse.cognitive.graph_proposal import NodeKind
    N = types.SimpleNamespace
    nodes = [N(node_id=i, kind=NodeKind.NEW, node_type=t, node_category="Sop", scene_path=None)
             for i, t in (("a", "box"), ("b", "vellumsolver"))]
    edge = N(source_node_id="a", target_node_id="b", source_output_index=0, target_input_index=1,
             target_input_label="Vellum Geometry")
    proposal = N(nodes=nodes, edges=[edge], houdini_version_stamp="22.0.508")
    _hou(monkeypatch, "22.0.508")
    advisories = []
    assert GraphValidator(Oracle(), Oracle())._phase3_connections(proposal, advisories) == []
    assert "not checked" in advisories[0].message


def test_graph_plan_reads_the_exact_file_and_never_another_build(monkeypatch, data_dir):
    monkeypatch.setattr(solaris_graph_plan, "_CONNECTIVITY_DIR", data_dir)
    read = solaris_graph_plan._ordered_inputs_catalog
    read.cache_clear()
    assert read("22.0.508") == {}
    _connectivity(data_dir / "connectivity_22.0.508.json", "22.0.508", ["A"])
    read.cache_clear()
    assert read("22.0.508")["Sop/vellumsolver"]["num_ordered_inputs"] == 3
    assert "Sop/vellumsolver" in read("22.0.400")
    read.cache_clear()
