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
# Re-taken Dec 2026 for the header hairline, caption tracking and turn receipt,
# for the footer's focus outline and its quiet line.
GOLDEN = {
    1.0: "549210750c3fa28845ba04321b37a5469ea7bf21576a49e5213be2810b5b4feb",
    1.15: "7e7a7114e22ecf656aa4a05ef2038e26585ce0aeb0309f410d19c036904c577b",
    1.25: "5b4c876782c54c0bdbbefdaa0e16672a13299d57f55ba623541c82d063524fbf",
    1.4: "feddc5d62faa493274a92352086435285380f3f52ca48f987ff05a7db6e51f4c",
    1.6: "b981e27f16a8bbae13f95ae98c4ae02494dc0a8d99845a4fd26f2dcb89b13e3d",
    2.25: "0e413a4e9e26ad4c67bc373e0779def676c07b786d66513bd1a97c5398e26904",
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
