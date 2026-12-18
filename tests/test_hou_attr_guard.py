"""Pins tests/hou_attr_guard.py, the real-hou attribute guard tests/conftest.py
runs under hython. Stock Python: the snapshot is taken of a stand-in module
built here, never of the session's hou."""
import sys
import types
from unittest.mock import MagicMock

import pytest

from hou_attr_guard import HouAttrSnapshot, message


def _fake_hou():
    hou = types.ModuleType("hou")
    undos_cls = type("undos", (), {"__module__": "hou", "group": lambda self, label: label})
    hou.undos = undos_cls()
    hou.OperationFailed = type("OperationFailed", (Exception,), {})
    hou.node = lambda path: None
    return hou


@pytest.fixture
def snap(monkeypatch):
    hou = _fake_hou()
    monkeypatch.setitem(sys.modules, "hou", hou)
    return hou, HouAttrSnapshot(hou)


def test_untouched_is_clean(snap):
    _, s = snap
    assert s.offences() == []


def test_a_rebound_exception_class_is_named_and_restored(snap):
    hou, s = snap
    real = hou.OperationFailed
    hou.OperationFailed = type("OperationFailed", (Exception,), {})
    found = s.offences()
    assert len(found) == 1 and found[0].startswith("hou.OperationFailed was rebound")
    s.restore()
    assert hou.OperationFailed is real and s.offences() == []


def test_a_mock_namespace_is_named_and_restored(snap):
    hou, s = snap
    real = hou.undos
    hou.undos = MagicMock()
    assert [f.split(" ")[0] for f in s.offences()] == ["hou.undos"]
    s.restore()
    assert hou.undos is real


def test_a_mock_method_on_a_namespace_is_named_and_restored(snap):
    hou, s = snap
    hou.undos.group = MagicMock()
    assert [f.split(" ")[0] for f in s.offences()] == ["hou.undos.group"]
    s.restore()
    assert "group" not in vars(hou.undos) and hou.undos.group("x") == "x"


def test_a_deleted_name_and_a_swapped_resident_are_named(snap, monkeypatch):
    hou, s = snap
    del hou.node
    monkeypatch.setitem(sys.modules, "hou", types.ModuleType("hou"))
    found = s.offences()
    assert any(f.startswith("sys.modules['hou']") for f in found)
    assert "hou.node was deleted" in found
    s.restore()
    assert sys.modules["hou"] is hou and hou.node("/x") is None


def test_a_monkeypatch_undo_on_a_namespace_is_not_an_offence(snap, monkeypatch):
    hou, s = snap
    with monkeypatch.context() as m:
        m.setattr(hou.undos, "group", MagicMock())
        assert s.offences()
    assert s.offences() == []      # the bound method monkeypatch puts back is fine


def test_new_names_and_import_dunders_are_not_offences(snap):
    hou, s = snap
    hou.ui = MagicMock()           # headless hython has no hou.ui; known follow-up
    hou.__spec__ = object()
    assert s.offences() == []


def test_the_message_names_the_place_and_each_change():
    text = message("module tests/test_x.py", ["hou.undos was rebound to <m>"])
    assert "REAL_HOU_ATTR_GUARD" in text and "tests/test_x.py" in text
    assert "  - hou.undos was rebound to <m>" in text


def test_the_guard_is_armed_whenever_hou_is_real_houdini():
    """The conftest loads the helper by path so an isolated copy of the conftest
    still imports; this keeps that from switching the guard off in the tree."""
    import conftest
    resident = sys.modules.get("hou")
    real = (resident is not None and isinstance(getattr(resident, "__file__", None), str)
            and not getattr(resident, "__synapse_canonical__", False))
    if real:
        assert conftest.HOU_ATTR_SNAPSHOT is not None, "real hou, guard not armed"
        assert conftest.HOU_ATTR_SNAPSHOT.hou is resident
    else:
        assert conftest.HOU_ATTR_SNAPSHOT is None
