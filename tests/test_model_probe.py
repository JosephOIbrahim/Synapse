"""The model probe's own rules: real Houdini names, node types and parms, and lines the reader knows."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_fur_probe import ROOT, TABLE, _hou_names

import model_probe as probe  # noqa: E402 -- test_fur_probe puts scripts/ on the path

from synapse.model import mesh_check
from synapse.prompts import reader
from synapse.prompts.world import World


@pytest.fixture(scope="module")
def sops():
    return json.loads((ROOT / "rag/catalog/h22.0.508/Sop.json").read_text(encoding="utf-8"))["types"]


@pytest.mark.parametrize("path", ["scripts/model_probe.py", "python/synapse/model/mesh_check.py",
                                  "python/synapse/model/selected.py"])
def test_every_hou_name_is_in_22_0_508(path):
    names = _hou_names((ROOT / path).read_text(encoding="utf-8"))
    assert names and not names - set(json.loads(TABLE.read_text(encoding="utf-8"))["symbols"])


def test_every_node_and_parm_is_in_22_0_508(sops):
    chains = list(probe.SHAPES.values()) + [(fault,) for fault, _ in probe.FAULTS.values()]
    chains += [((kind, {}),) for kind in probe.CHARACTERS + ("unpack",)]
    chains += [(probe.BODY,), (probe.CUTTER,), (probe.SHEET,), probe.WITH_UVS]
    chains += [(("attribpromote", dict(mesh_check.PROMOTE, inname="", inclass=2)), ("sort", mesh_check.ORDER),
                ("normal", mesh_check.NORMAL))]                                             # the bulk read's own
    chains += [chain for chain, _ in probe.ORDERS.values()]
    for kind, parms in (step for chain in chains for step in chain):
        assert kind in sops, kind
        have = {p["name"]: p for p in sops[kind]["parms"]}
        for p in sops[kind]["parms"]:                   # Houdini's names for the parts: sizex, rad1
            for n in range(p["num_components"] if p["num_components"] > 1 else 0):
                have[p["name"] + "xyzw"[n]] = have[p["name"] + str(n + 1)] = p
        for parm, value in parms.items():
            assert parm in have, (kind, parm)
            if isinstance(value, str) and "menu_tokens" in have[parm]:
                assert value in have[parm]["menu_tokens"], (kind, parm, value)


def test_every_line_is_read_as_the_probe_expects():
    assert {line: reader.read(line, World()).action for line in probe.LINES} == probe.LINES


def test_it_refuses_an_open_houdini(monkeypatch, tmp_path):
    cleared = []
    monkeypatch.setitem(sys.modules, "hou", SimpleNamespace(
        isUIAvailable=lambda: True, hipFile=SimpleNamespace(clear=lambda **_k: cleared.append(1))))
    with pytest.raises(SystemExit, match="hython"):
        probe.main(["--out", str(tmp_path / "x.json")])
    assert not cleared and Path(tmp_path / "x.json").exists() is False


def test_a_failing_verb_reaches_the_slow_read_and_is_named():
    from test_model_mesh_check import CUBE, OUT, Geo
    from test_model_panel import houdini
    hou = probe.without(houdini(), sopNodeTypeCategory=lambda: SimpleNamespace(nodeVerb=lambda _n: probe.Stops()))
    mesh = mesh_check.read_houdini(Geo(CUBE, OUT), hou=hou)
    assert mesh.faces == OUT and mesh.way == "face by face: RuntimeError: stopped by the probe"
