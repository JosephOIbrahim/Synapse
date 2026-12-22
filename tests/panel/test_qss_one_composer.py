"""Hour3 design M3 (2026-10-06): the stylesheet is composed in one place.

Before: nine ``def stylesheet`` in qss.py, eight of them wrapping the previous
binding through ``_X_base_stylesheet = stylesheet`` aliases, so the section
order lived only in file position. After: the core sheet at the top of the
module (unchanged - it sits in the append-only prefix that
test_panel_sweep_a.py:530-555 guards, so it keeps its name) plus ONE composer
at the bottom that walks an ordered ``_SECTIONS`` tuple.

Not 9 -> 1: renaming the core def would move that guarded prefix, which is an
existing pin. Two defs, one alias (``_sweep_a_base_stylesheet``, which test
:555 reads) is the floor without moving it.

The composed string is byte-identical to b4a5fe3a at six scales (goldens from
design_proof/base_a.log).
"""
import ast
import hashlib
import os
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
for _p in (_ROOT, os.path.join(_ROOT, "python")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_QSS = os.path.join(_ROOT, "python", "synapse", "panel", "designsystem", "qss.py")
# Re-taken Dec 2026 for the header hairline, caption tracking and turn receipt.
GOLDEN = {
    1.0: "a0ccd46e066e99b33b65caf907cbae62a7a7e4eeef2106460bef5274cba51360",
    1.15: "600f1853b905d0d05d7281ecdbe68718e98dc826e0e35ec4e679d87770f004dc",
    1.25: "4833e75a0b084d91c377fdce42cf44e762e8acfe700a23e766e25a4f6e5f73e3",
    1.4: "fc785183664e4eb80bbe4f03b09652c5d48165458029b18ced3532c2b45481ac",
    1.6: "8f4034c71b62c2be792a008fcba8117a267cde4095e07450f721ac4b45966fe2",
    2.25: "d57e4437c079c33be0f5966397a0120f82e7c1a30ffa79679bc7ae3e555eaed9",
}


def _tree():
    return ast.parse(open(_QSS, encoding="utf-8").read())


@pytest.mark.parametrize("scale", sorted(GOLDEN))
def test_composer_output_is_byte_identical_to_the_chain_it_replaced(scale):
    from synapse.panel.designsystem import qss
    assert hashlib.sha256(qss.stylesheet(scale).encode("utf-8")).hexdigest() == GOLDEN[scale]


def test_two_stylesheet_defs_and_one_alias_remain():
    tree = _tree()
    defs = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "stylesheet"]
    assert len(defs) == 2, [d.lineno for d in defs]
    aliases = [n for n in tree.body if isinstance(n, ast.Assign)
               and isinstance(n.value, ast.Name) and n.value.id == "stylesheet"]
    assert [a.targets[0].id for a in aliases] == ["_sweep_a_base_stylesheet"]
    # the composer follows every section it names (it sits inside the last
    # panel fence; submenu_stylesheet must stay the module's final statement)
    picker = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                  and n.name == "_model_picker_section")
    assert defs[-1].lineno > picker.lineno


def test_sections_are_ordered_in_one_tuple_and_all_resolve():
    from synapse.panel.designsystem import qss
    assert [sep for sep, _ in qss._SECTIONS] == ["\n", "", "\n", "\n", "", "", "", ""]
    assert all(callable(build) for _, build in qss._SECTIONS)
    sheet = qss.stylesheet(1.0)
    core = qss._sweep_a_base_stylesheet(1.0)
    assert sheet.startswith(core)
    assert sheet == core + "".join(sep + build(1.0) for sep, build in qss._SECTIONS)
