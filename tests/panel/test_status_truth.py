"""Status surfaces say what they measured (capability audit, 2026-12-13).

Covers: the integrity readout's line and colour when the tracker counted ops
whose change could not be observed. Cannot cover: painting.
"""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")


def test_unobservable_ops_are_not_reported_as_verified():
    from synapse.panel import integrity_readout as ir
    summary = {"has_data": True, "total": 5, "verified": 5, "violations": 0,
               "fidelity": 1.0, "unobservable_deltas": 2}
    assert ir._fidelity_text(summary) == "fidelity 100% · 3 verified · 2 not observable"
    assert ir._fidelity_color(summary) != ir.t.CONIFEROUS
    clean = dict(summary, unobservable_deltas=0)
    assert ir._fidelity_text(clean) == "fidelity 100% · 5 verified"
    assert ir._fidelity_color(clean) == ir.t.CONIFEROUS
