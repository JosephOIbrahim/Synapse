"""A menu parm written by token reads back its index, and that is not a miss.

On 22.0.400 (headless probe, 2026-12-13, light::2.0 and scatter::2.0) an
ordinal menu parm takes a token and ``eval()`` returns the index:
``lighttype`` set to "UsdLuxSphereLight" reads 5, ``generateby`` set to
"countperprimitive" reads 1. The read-back compared the token with the index,
called it a mismatch, and the panel told the model to name a miss that did not
happen (28 of the 50 recorded set_parm mismatches tonight).

The render-resolution presets (``resolutionMenu`` on karma, ``res_userMenu`` on
usdrender) are ButtonParmTemplate parms. ``menuItems()`` raises there ("non-menu
parm"), so no index or token can be resolved and those reads stay as they were.

The stand-ins below copy the probe's tables, not tonight's counter labels.
"""
import pytest

from synapse.core.tool_results import result_misses
from synapse.server import parm_authored
from synapse.server.parm_authored import author_parm_write
from test_parm_write_receipt import _Parm

_FAILED = parm_authored._OPERATION_FAILED

LIGHT_TOKENS = ["UsdLuxCylinderLight", "UsdLuxDistantLight", "UsdLuxDiskLight",
                "point", "UsdLuxRectLight", "UsdLuxSphereLight"]
LIGHT_LABELS = ["Cylinder", "Distant", "Disk", "Point", "Rectangle", "Sphere"]
SCATTER_TOKENS = ["bydensity", "countperprimitive", "texturespace"]
SCATTER_LABELS = ["By Density", "Count per Primitive", "In Texture Space"]


class _MenuParm(_Parm):
    """An ordinal menu parm as probed: a token or label sets the index, an
    index past the end clamps to the last entry, an unknown token raises."""

    def __init__(self, tokens, labels, value=0, name="lighttype", lands=None):
        super().__init__(value=value, name=name)
        self._tokens = list(tokens)
        self._labels = list(labels)
        self._lands = lands  # an index the parm lands on whatever was asked

    def menuItems(self):
        return tuple(self._tokens)

    def menuLabels(self):
        return tuple(self._labels)

    def set(self, value, follow_parm_reference=True):
        if isinstance(value, str):
            if value not in self._tokens:
                raise _FAILED("Invalid menu item")
            index = self._tokens.index(value)
        else:
            index = min(max(int(value), 0), len(self._tokens) - 1)
        if self._lands is not None:
            index = self._lands
        super().set(index, follow_parm_reference)


class _PresetButtonParm(_Parm):
    """A resolution preset as probed: a button whose eval() is a string and
    whose menuItems() raises."""

    def __init__(self, results, default="640 480 1", name="res_userMenu"):
        super().__init__(value=default, name=name)
        self._results = dict(results)

    def menuItems(self):
        raise _FAILED("Cannot get menu items for a non-menu parm")

    def menuLabels(self):
        raise _FAILED("Cannot get menu items for a non-menu parm")

    def set(self, value, follow_parm_reference=True):
        super().set(self._results.get(value, "640 480 1"), follow_parm_reference)


def _landed(out):
    assert out["receipt"]["readback"]["state"] == "match"
    assert out["mismatch"] is False
    assert "readback mismatch" not in result_misses(out)


def _missed(out):
    assert out["receipt"]["readback"]["state"] == "mismatch"
    assert out["mismatch"] is True
    assert "readback mismatch" in result_misses(out)


@pytest.mark.parametrize("token, index", [
    ("UsdLuxSphereLight", 5), ("UsdLuxDistantLight", 1),
    ("UsdLuxCylinderLight", 0), ("UsdLuxDiskLight", 2),
])
def test_light_type_token_reads_back_its_index(token, index):
    parm = _MenuParm(LIGHT_TOKENS, LIGHT_LABELS, value=3)
    out = author_parm_write([parm], [token])
    assert out["observed"] == index              # eval() still reported as is
    _landed(out)


def test_scatter_generate_by_token_reads_back_its_index():
    parm = _MenuParm(SCATTER_TOKENS, SCATTER_LABELS, name="generateby")
    out = author_parm_write([parm], ["countperprimitive"])
    assert out["observed"] == 1
    _landed(out)


def test_index_asked_on_a_menu_still_compares_as_a_number():
    parm = _MenuParm(LIGHT_TOKENS, LIGHT_LABELS, value=3)
    out = author_parm_write([parm], [5])
    _landed(out)
    assert out["receipt"]["readback"]["domain"] == "numeric"


def test_a_different_entry_than_the_token_asked_is_still_a_miss():
    parm = _MenuParm(LIGHT_TOKENS, LIGHT_LABELS, value=3, lands=1)
    _missed(author_parm_write([parm], ["UsdLuxSphereLight"]))


def test_an_index_past_the_end_is_still_a_miss_after_houdini_clamps_it():
    parm = _MenuParm(LIGHT_TOKENS, LIGHT_LABELS, value=3)
    out = author_parm_write([parm], [99])
    assert out["observed"] == 5
    _missed(out)


def test_a_label_names_its_entry():
    # The readback resolves a label to its token: Sphere is index 5.
    parm = _MenuParm(LIGHT_TOKENS, LIGHT_LABELS, value=5)
    out = parm_authored._readback([(parm, "set")], ["Sphere"])
    assert out["state"] == "match"
    out = parm_authored._readback([(parm, "set")], ["Distant"])
    assert out["state"] == "mismatch"


def test_numeric_string_tokens_resolve_by_token_not_by_position():
    tokens = ["2", "0", "1"]
    parm = _MenuParm(tokens, ["Two", "Zero", "One"], value=0)
    parm._value = 2                                  # entry "1" is index 2
    assert parm_authored._readback([(parm, "set")], ["1"])["state"] == "match"
    parm._value = 1                                  # index 1 is token "0"
    assert parm_authored._readback([(parm, "set")], ["1"])["state"] == "mismatch"


def test_a_bool_is_never_read_as_a_menu_index():
    parm = _MenuParm(LIGHT_TOKENS, LIGHT_LABELS, value=1)
    assert parm_authored._menu_match(parm, True, 1) is False
    assert parm_authored._menu_match(parm, "UsdLuxDistantLight", True) is False


def test_resolution_preset_index_stays_a_miss():
    # res_userMenu: set(1) read back "1280 720 1", set(0) "640 480 1".
    parm = _PresetButtonParm({0: "640 480 1", 1: "1280 720 1"})
    _missed(author_parm_write([parm], [1]))
    _missed(author_parm_write([parm], [0]))


def test_resolution_preset_string_that_did_not_take_stays_a_miss():
    # resolutionMenu on karma: "1600 900 1" read back "8192 8192 1".
    parm = _PresetButtonParm({"1600 900 1": "8192 8192 1"}, name="resolutionMenu")
    out = author_parm_write([parm], ["1600 900 1"])
    assert out["observed"] == "8192 8192 1"
    _missed(out)


def test_a_plain_number_parm_is_untouched_and_never_asked_for_a_menu():
    class _NoMenu(_Parm):
        def menuItems(self):
            raise AssertionError("menu consulted for a matching write")

    _landed(author_parm_write([_NoMenu(value=0.0)], [2.5]))
