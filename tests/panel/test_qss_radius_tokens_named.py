"""Hour3 design M5 (2026-10-06): radius literals that already equal a token
name the token. Zero-pixel by construction: ``{t.RADIUS_LG}`` is 12 and
``{t.RADIUS_SM}`` is 4, so the generated sheet is byte-identical.

Landed sites: #DsAuthor (bc-wave ruled block), the SWEEP_A gate_body rule,
and the editorial-tail #DsStop. NOT landed, because an existing pin holds
their literal text (probe log: hour3 design_proof/m5_pin_probe.log):
the first #DsStop rule and #DsChip padding (test_panel_sweep_a.py
test_qss_is_append_only_..., amendment text at :416/:430/:450 and :260-262),
and the context_action / dot-label paddings (test_pnl_l2_..., PNL tuple
:385-390).

Two pins here:
- golden sha256 of qss.stylesheet(s) at six scales, taken on b4a5fe3a before
  the edit, so any byte drift reddens;
- a census ratchet on raw ``border-*radius: <int>px`` literals in qss.py, so a
  new raw literal reddens (lower it when a pinned site is later freed).
"""
import hashlib
import os
import re
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
for _p in (_ROOT, os.path.join(_ROOT, "python")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_QSS = os.path.join(_ROOT, "python", "synapse", "panel", "designsystem", "qss.py")

# Produced by design_proof.py on b4a5fe3a (log: design_proof/base_a.log).
# Re-taken Dec 2026 for the header hairline, caption tracking and turn receipt,
# for the footer's focus outline and its quiet line (that one rule is the only difference).
GOLDEN = {
    1.0: "57afe21439344ab123742c6eaabac733680515ba01bc13892570be9e951eb9db",
    1.15: "1efc6ab8a0e57cac423b5921401e6020f3252b1b04c5812b5e7af9af6a4e493f",
    1.25: "f4748db403ff7656208f49a1f94dcee1ef6b22dbc56b4957201b3ea3bc39a029",
    1.4: "3f3a90e5f544f97b9e434d09e0732a43df5582a3cf8332304b6c2b9a72a8b2fc",
    1.6: "aa221dadc193bc9d069861763028abd22fd5159c57b341dd7fc33500d5a68c88",
    2.25: "01d729732afd2f7435238563e49d65771922d6feaef56ff77254eae2741af8b9",
}
RAW_RADIUS_LITERALS_MAX = 30  # 33 on b4a5fe3a; M5 named three


@pytest.mark.parametrize("scale", sorted(GOLDEN))
def test_composed_sheet_is_byte_identical_to_the_pre_m5_golden(scale):
    from synapse.panel.designsystem import qss
    got = hashlib.sha256(qss.stylesheet(scale).encode("utf-8")).hexdigest()
    assert got == GOLDEN[scale]


def test_raw_radius_literal_census_only_ratchets_down():
    src = open(_QSS, encoding="utf-8").read()
    raw = re.findall(r"border-(?:[a-z]+-)*radius: \d+px", src)
    assert len(raw) <= RAW_RADIUS_LITERALS_MAX, len(raw)


def test_the_three_landed_sites_name_their_tokens():
    src = open(_QSS, encoding="utf-8").read()
    named = "border-radius: {t.RADIUS_LG}px; border-bottom-right-radius: {t.RADIUS_SM}px;"
    author = src[src.index("QPushButton#DsAuthor {{"):]
    assert author[:author.index("}}")].count(named) == 1
    step = src[src.index("QPushButton#DsSend, QPushButton#DsStop, QPushButton#DsNextStep {{"):]
    assert "border-radius: {s(t.RADIUS_SM)}px;" in step[:step.index("}}")]
    assert ("border: 1px solid {t.GRAPHITE}; border-radius: {t.RADIUS_SM}px;"
            in src[src.index('"gate_body"'):src.index('"gate_integrity"')])


def test_the_tokens_still_carry_the_values_the_sheet_relied_on():
    from synapse.panel.designsystem import tokens as t
    assert (t.RADIUS_LG, t.RADIUS_SM) == (12, 4)
