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
    1.0: "549210750c3fa28845ba04321b37a5469ea7bf21576a49e5213be2810b5b4feb",
    1.15: "7e7a7114e22ecf656aa4a05ef2038e26585ce0aeb0309f410d19c036904c577b",
    1.25: "5b4c876782c54c0bdbbefdaa0e16672a13299d57f55ba623541c82d063524fbf",
    1.4: "feddc5d62faa493274a92352086435285380f3f52ca48f987ff05a7db6e51f4c",
    1.6: "b981e27f16a8bbae13f95ae98c4ae02494dc0a8d99845a4fd26f2dcb89b13e3d",
    2.25: "0e413a4e9e26ad4c67bc373e0779def676c07b786d66513bd1a97c5398e26904",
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
