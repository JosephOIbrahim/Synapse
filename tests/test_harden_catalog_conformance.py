"""Goalpost: node types and parm names the product writes exist on the recording build.

Born from the 2026-10-04 SideFX cross-reference: several tools wrote parm names
that do not exist (``soppath``, ``resx``, ``pdg_framerange`` ...), each guarded
by ``if parm:``, so the write was skipped and the tool still reported success.

The oracle is the parm catalog dumped from the recording build,
``rag/catalog/h22.0.400/*.json``. This is a RATCHET, like test_except_ratchet:

  * a literal ``createNode("x")`` type that is in no catalog category, or a
    literal ``parm("x")`` / ``parmTuple("x")`` / ``evalParm("x")`` name that is
    on no node type in any category, is a MISS;
  * today's misses are recorded in ``fixtures/catalog_conformance_baseline.json``;
  * a NEW miss fails. A baseline entry that no longer misses also fails, so the
    list can only shrink.

What it cannot see: names built at run time, names inside code sent as strings,
and a real parm name used on the wrong node type (a name passes if ANY node type
has it). A baseline entry is not proof of a bug: HDA and spare parms the product
creates itself are not in the catalog either. It is the list to work through.

Pure Python: no hou, no import of synapse.*.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "rag" / "catalog" / "h22.0.400"
BASELINE = Path(__file__).resolve().parent / "fixtures" / "catalog_conformance_baseline.json"

# The extractor is shared with scripts/capture_houdini_build.py.
_SPEC = importlib.util.spec_from_file_location(
    "catalog_conformance", ROOT / "scripts" / "catalog_conformance.py")
scan = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(scan)


@pytest.fixture(scope="module")
def misses():
    return scan.current_misses(CATALOG)


@pytest.fixture(scope="module")
def baseline():
    return set(json.loads(BASELINE.read_text(encoding="utf-8"))["misses"])


def test_catalog_is_present_and_large():
    types, parms, by_type = scan.load_catalog(CATALOG)
    assert len(types) > 3000 and len(parms) > 10000, (len(types), len(parms))
    assert "maxangle" in by_type["scatterinstances"]
    assert "xn__lightfilters_lva" in by_type["light"]


def test_no_new_name_is_missing_from_the_recording_build(misses, baseline):
    new = sorted(misses - baseline)
    assert not new, (
        "Node types or parm names not found in rag/catalog/h22.0.400 (the recording build). "
        "Fix the name, or check the write and report it when it is missed. Add to the "
        "baseline only for a parm the product creates itself:\n  " + "\n  ".join(new))


def test_baseline_only_shrinks(misses, baseline):
    fixed = sorted(baseline - misses)
    assert not fixed, (
        "These baseline entries no longer miss. Remove them from "
        "tests/fixtures/catalog_conformance_baseline.json:\n  " + "\n  ".join(fixed))


def test_the_scanner_bites(misses):
    """The misses the 2026-10-04 review confirmed by hand must be in the scan."""
    found = {entry.split("|", 1)[0] + "|" + entry.rsplit("|", 1)[1] for entry in misses}
    for known in ("typed|componentgeometry.soppath", "typed|karmarendersettings.resx",
                  "parm|pdg_framerange", "type|componentbuilder"):
        assert known in found, f"scanner no longer sees the known miss {known}"
