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
# Re-taken Dec 2026 for the header hairline, caption tracking and turn receipt.
GOLDEN = {
    1.0: "a0ccd46e066e99b33b65caf907cbae62a7a7e4eeef2106460bef5274cba51360",
    1.15: "600f1853b905d0d05d7281ecdbe68718e98dc826e0e35ec4e679d87770f004dc",
    1.25: "4833e75a0b084d91c377fdce42cf44e762e8acfe700a23e766e25a4f6e5f73e3",
    1.4: "fc785183664e4eb80bbe4f03b09652c5d48165458029b18ced3532c2b45481ac",
    1.6: "8f4034c71b62c2be792a008fcba8117a267cde4095e07450f721ac4b45966fe2",
    2.25: "d57e4437c079c33be0f5966397a0120f82e7c1a30ffa79679bc7ae3e555eaed9",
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
    tail_stop = src[src.rindex("QPushButton#DsStop {{"):]
    assert tail_stop[:tail_stop.index("}}")].count(named) == 1
    assert ("border: 1px solid {t.GRAPHITE}; border-radius: {t.RADIUS_SM}px;"
            in src[src.index('"gate_body"'):src.index('"gate_integrity"')])


def test_the_tokens_still_carry_the_values_the_sheet_relied_on():
    from synapse.panel.designsystem import tokens as t
    assert (t.RADIUS_LG, t.RADIUS_SM) == (12, 4)
