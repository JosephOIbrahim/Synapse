"""Node and parameter names must come from the running build, or say otherwise.

Fixture directories stand in for builds; no claim about a real 22.0.508.
"""
import json
import sys
import types

import pytest

from synapse.routing import knowledge as K
from synapse.routing import knowledge_compact as kc
from synapse.validation import catalog as cat
from synapse.validation.parm_gate import ParmGateError, gated_set


def _hou(monkeypatch, build):
    monkeypatch.delenv("HOUDINI_VERSION", raising=False)
    mod = None
    if build:
        mod = types.ModuleType("hou")
        mod.applicationVersion = lambda: tuple(int(x) for x in build.split("."))
        mod.applicationVersionString = lambda: build
    monkeypatch.setitem(sys.modules, "hou", mod)


def _catalog(rag, build, *parms):
    root = rag / "catalog" / ("h" + build)
    root.mkdir(parents=True)
    (root / "_manifest.json").write_text(json.dumps({"build": build}))
    rows = [{"name": p, "label": p.title(), "type": "String"} for p in parms]
    (root / "Cop.json").write_text(json.dumps({"build": build, "types": {"opencl": {"label": "OpenCL", "parms": rows}}},
                                              indent=1))
    return root


@pytest.fixture
def rag(monkeypatch, tmp_path):
    for name in (cat._ENV_ROOT, cat._ENV_BUILD):
        monkeypatch.delenv(name, raising=False)
    rag = tmp_path / "rag"
    _catalog(rag, "22.0.400", "kernelcode")
    monkeypatch.setattr(cat, "_repo_rag_catalog", lambda: rag / "catalog")
    cat.reset_default()
    yield rag
    cat.reset_default()


class _Parm:
    def __init__(self, sink, name):
        self.sink, self.name = sink, name

    def set(self, value):
        self.sink[self.name] = value


class _Node:
    def __init__(self, *live):
        self.live, self.values = live, {}

    def type(self):
        T = types.SimpleNamespace
        return T(name=lambda: "opencl", category=lambda: T(name=lambda: "Cop"))

    def parm(self, name):
        return _Parm(self.values, name) if name in self.live else None

    def parmTuple(self, name):
        return None


def test_running_build_is_chosen_and_cache_follows_it(monkeypatch, rag):
    _catalog(rag, "22.0.508", "newcode")
    _hou(monkeypatch, "22.0.508")
    assert cat.default_catalog().build == "22.0.508"
    _hou(monkeypatch, "22.0.400")
    assert cat.default_catalog().build == "22.0.400"
    _hou(monkeypatch, None)
    assert cat.default_catalog().root.name == cat.DEFAULT_BUILD


def test_gate_does_not_reject_a_live_parm_on_another_builds_word(monkeypatch, rag):
    _hou(monkeypatch, "22.0.508")
    node = _Node("newcode")
    result = gated_set(node, {"newcode": "x", "missing": 1})
    assert node.values == {"newcode": "x"}
    assert result["skipped"] == ["missing"] and result["authority"] == "none" and not result["gated"]
    assert "22.0.400" in result["note"] and "22.0.508" in result["note"]


def test_gate_still_rejects_on_its_own_builds_word(monkeypatch, rag):
    _catalog(rag, "22.0.508", "newcode")
    _hou(monkeypatch, "22.0.508")
    with pytest.raises(ParmGateError):
        gated_set(_Node("newcode", "kernelcode"), {"kernelcode": "x"})


def test_gate_says_so_when_no_catalogue_exists(monkeypatch, rag):
    _hou(monkeypatch, "22.0.508")
    monkeypatch.setattr(cat, "_repo_rag_catalog", lambda: None)
    result = gated_set(_Node("kernelcode"), {"kernelcode": "x"})
    assert result["set"] == ["kernelcode"] and "22.0.508" in result["note"]


def test_compact_reply_names_the_other_build_and_stays_short(monkeypatch, rag):
    _hou(monkeypatch, "22.0.508")
    index = types.SimpleNamespace(_rag_root=rag, _corpus_build="22.0.400", _h22_nodes={})
    reply = kc.compact_lookup(index, "opencl")["answer"]
    head = reply.splitlines()[0]
    assert "22.0.400" in head and "22.0.508" in head and "verified" not in head
    assert len(head) < 130
    assert "22.0.400" in kc.compact_lookup(types.SimpleNamespace(
        _rag_root=rag, _corpus_build="22.0.400", _h22_nodes={}, lookup=lambda q: None), "brandnewnode")["answer"]


@pytest.mark.parametrize("name", ["labs::align_and_distribute::1.0", "studio::fx_cache"])
@pytest.mark.parametrize("listed", ["22.0.400", "22.0.508"])
def test_an_add_on_node_is_never_said_not_to_exist(monkeypatch, rag, name, listed):
    if listed != "22.0.400":
        _catalog(rag, listed, "newcode")
    _hou(monkeypatch, "22.0.508")
    index = types.SimpleNamespace(_rag_root=rag, _corpus_build="22.0.400", _h22_nodes={}, lookup=lambda q: None)
    reply = kc.compact_lookup(index, name)
    answer = reply["answer"]
    assert reply["found"] is False and len(json.dumps(reply)) <= kc.COMPACT_CAP
    assert name in answer and "It may still exist: check it in the open scene" in answer
    assert "SideFX Labs" in answer and "from memory and unverified" in answer
    assert "is not a node type" not in answer and "Not found" not in answer
    assert ("from Houdini 22.0.400; this is 22.0.508" in answer) == (listed == "22.0.400")


def test_compact_uses_the_running_catalogue_although_the_corpus_is_older(monkeypatch, rag):
    _catalog(rag, "22.0.508", "newcode")
    _hou(monkeypatch, "22.0.508")
    index = types.SimpleNamespace(_rag_root=rag, _corpus_build="22.0.400", _h22_nodes={})
    reply = kc.compact_lookup(index, "opencl")["answer"]
    assert "newcode" in reply and "Houdini 22.0.508, verified names" in reply


def test_compact_survives_the_400_catalogue_being_removed(monkeypatch, tmp_path):
    rag = tmp_path / "rag"
    _catalog(rag, "22.0.508", "newcode")
    _hou(monkeypatch, "22.0.429")
    index = types.SimpleNamespace(_rag_root=rag, _corpus_build="22.0.400", _h22_nodes={})
    head = kc.compact_lookup(index, "opencl")["answer"].splitlines()[0]
    assert "22.0.508" in head and "22.0.429" in head


def test_datasheet_hint_names_a_different_running_build(monkeypatch, tmp_path):
    (tmp_path / "corpus").mkdir()
    (tmp_path / "corpus" / "h22_nodes.json").write_text(json.dumps({"build": "22.0.400", "entries": [
        {"type": "opencl", "context": "cop", "label": "OpenCL", "summary": "s", "parameters": []}]}))
    _hou(monkeypatch, "22.0.508")
    index = K.KnowledgeIndex(rag_root=str(tmp_path))
    hint = index.lookup("opencl", context="cop").agent_hint
    assert hint.startswith("VERIFIED-DOC, Houdini 22.0.400") and "22.0.508" in hint and len(hint) < 130
    _hou(monkeypatch, "22.0.400")
    assert index.lookup("opencl", context="cop").agent_hint == "VERIFIED-DOC, Houdini 22.0.400, cop context"
