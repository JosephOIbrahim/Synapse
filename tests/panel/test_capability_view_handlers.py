"""The r2 read-back handlers, narrowed (r2-fix, 2026-12-12).

hou says "no value here" by raising hou.OperationFailed (no expression on a
parm, not a string parm). Those reads stay quiet fall-throughs, now narrowed to
that signal; a read-back entry that cannot be read is still "not compared",
never "differs"; anything else is no longer swallowed and reaches the panel,
whose receipt falls back to the calls-only line. Hou-free, Qt-free."""
import sys
import types

import pytest

from synapse.panel import capability_view as cv


class OperationFailed(Exception):
    pass


class HouError(Exception):
    pass


class ObjectWasDeleted(HouError):
    pass


@pytest.fixture
def fake_hou(monkeypatch):
    mod = types.ModuleType("hou")
    mod.OperationFailed = OperationFailed
    mod.Error = HouError
    monkeypatch.setitem(sys.modules, "hou", mod)
    return mod


class _Parm:
    def __init__(self, value, expression_error=OperationFailed, unexpanded_error=None, eval_error=None):
        self.value = value
        self.expression_error = expression_error
        self.unexpanded_error = unexpanded_error
        self.eval_error = eval_error

    def isLocked(self):
        return False

    def expression(self):
        raise self.expression_error("no expression")

    def menuItems(self):
        return ()

    def menuLabels(self):
        return ()

    def evalAsString(self):
        return str(self.value)

    def unexpandedString(self):
        if self.unexpanded_error is not None:
            raise self.unexpanded_error("not a string parm")
        return str(self.value)

    def eval(self):
        if self.eval_error is not None:
            raise self.eval_error("gone")
        return self.value


class _Node:
    def __init__(self, parms):
        self.parms = parms

    def parm(self, name):
        return self.parms.get(name)

    def parmTuple(self, name):
        return None


def _readback(hou_mod, parm, want):
    hou_mod.node = lambda path: _Node({"p": parm}) if path == "/n" else None
    record = {"set": [{"node": "/n", "parm": "p", "value": want}]}
    return cv.scene_readback(record, hou_mod)


def test_no_expression_is_hous_normal_answer_and_falls_through(fake_hou):
    assert cv._read_parm(_Node({"p": _Parm(2.0)}), "p", 2.0) == 2.0


def test_the_test_fakes_runtimeerror_still_means_no_expression(fake_hou):
    assert cv._read_parm(_Node({"p": _Parm(2.0, expression_error=RuntimeError)}), "p", 2.0) == 2.0


def test_not_a_string_parm_falls_back_to_the_evaluated_string(fake_hou):
    parm = _Parm("abc", unexpanded_error=OperationFailed)
    assert cv._read_parm(_Node({"p": parm}), "p", "abc") == "abc"


def test_an_unreadable_entry_is_not_compared_never_differs(fake_hou):
    out = _readback(fake_hou, _Parm(1.0, eval_error=ObjectWasDeleted), 1.0)
    assert out["not_compared"] == 1 and out["differs"] == [] and out["missing"] == []


@pytest.mark.parametrize("error", [TypeError, ValueError, KeyError, AttributeError])
def test_a_value_the_comparison_cannot_handle_is_not_compared(fake_hou, error):
    out = _readback(fake_hou, _Parm(1.0, eval_error=error), 1.0)
    assert out["not_compared"] == 1 and out["differs"] == []


def test_an_unexpected_error_is_no_longer_swallowed(fake_hou):
    # The panel's _fill_turn_receipt catches it and shows the calls-only line.
    with pytest.raises(ZeroDivisionError):
        _readback(fake_hou, _Parm(1.0, eval_error=ZeroDivisionError), 1.0)


def test_without_hou_the_no_value_signal_is_runtimeerror(monkeypatch):
    monkeypatch.setitem(sys.modules, "hou", types.ModuleType("hou"))
    assert cv._no_value_errors() == (RuntimeError,)


def test_an_unreadable_policy_verdict_never_dims_a_row():
    def broken(name):
        raise LookupError(name)
    assert cv.row_availability(("houdini_create_node",), roster=None, allowed=broken) is None
