"""Real-hou attribute integrity: a test module must leave Houdini's `hou` as it found it.

tests/conftest.py already pins WHICH object is ``sys.modules['hou']``. Under
hython that object is real Houdini, and a test can still damage it in place:
rebind ``hou.OperationFailed`` to a stand-in class (every later
``except hou.OperationFailed`` misses the real error), or leave a MagicMock on
``hou.undos`` (every later ``hou.undos.undoLabels()`` answers a mock). The test
that does it passes; a test fifteen minutes later fails with no trace back.

``HouAttrSnapshot`` records, once, before any test module is imported:

  * every top-level attribute of ``hou`` by object identity;
  * the instance ``__dict__`` of hou's singleton namespaces (``hou.undos``,
    ``hou.hipFile``, ... -- instances of a class defined in ``hou``), which is
    where ``monkeypatch.setattr(hou.undos, ...)`` lands.

``offences()`` lists what differs: a rebound or deleted top-level name, a mock
in a namespace's instance dict, and a swapped ``sys.modules['hou']``.

Not flagged: a NEW top-level name. Headless hython has no ``hou.ui``, and
about a dozen handler test files add a ``hou.ui`` MagicMock at import ("enrich
the resident fake"). That reaches real hou too, but it shadows nothing real;
it is a known follow-up, not something this guard fails a run for. ``restore()`` puts the snapshot back, so one leak is
reported where it happened and does not cascade into later victims.

Real hou only. On stock Python ``hou`` is the conftest's canonical stand-in,
which tests are allowed to extend; the conftest never builds a snapshot there.
"""
from __future__ import annotations

import sys
from unittest import mock

_MISSING = object()

# Import machinery, not Houdini API: the re-import guard's own exerciser
# (tests/test_hou_reimport_guard.py, the one sanctioned re-importer) makes
# importlib hand back the existing module, which re-stamps these two.
_IMPORT_DUNDERS = frozenset({"__loader__", "__spec__"})


def _is_mock(value) -> bool:
    return isinstance(value, mock.NonCallableMock)


def _namespaces(hou):
    """Singleton instances of classes hou defines: hou.undos, hou.hipFile, ..."""
    out = {}
    for name, value in vars(hou).items():
        if isinstance(value, type) or name.startswith("_"):
            continue
        if getattr(type(value), "__module__", None) == "hou":
            out[name] = value
    return out


class HouAttrSnapshot:
    def __init__(self, hou):
        self.hou = hou
        self.top = dict(vars(hou))
        self.ns = {}
        for name, obj in _namespaces(hou).items():
            try:
                self.ns[name] = (obj, dict(vars(obj)))
            except TypeError:           # no instance dict: nothing can land there
                continue

    def offences(self) -> list[str]:
        found = []
        resident = sys.modules.get("hou", _MISSING)
        if resident is not self.hou:
            found.append("sys.modules['hou'] is %r, not real Houdini"
                         % (None if resident is _MISSING else resident))
        now = vars(self.hou)
        for name, value in self.top.items():
            if name in _IMPORT_DUNDERS:
                continue
            got = now.get(name, _MISSING)
            if got is _MISSING:
                found.append("hou.%s was deleted" % name)
            elif got is not value:
                found.append("hou.%s was rebound to %r" % (name, got))
        for name, (obj, before) in self.ns.items():
            try:
                after = vars(obj)
            except TypeError:
                continue
            for key, value in after.items():
                if _is_mock(value) and before.get(key, _MISSING) is not value:
                    found.append("hou.%s.%s is %r" % (name, key, value))
        return found

    def restore(self) -> None:
        sys.modules["hou"] = self.hou
        now = vars(self.hou)
        for name, value in self.top.items():
            if name not in _IMPORT_DUNDERS and now.get(name, _MISSING) is not value:
                setattr(self.hou, name, value)
        for _name, (obj, before) in self.ns.items():
            try:
                after = vars(obj)
            except TypeError:
                continue
            for key in [k for k, v in after.items() if _is_mock(v)]:
                if key in before:
                    setattr(obj, key, before[key])
                else:
                    delattr(obj, key)


def message(where: str, found: list[str]) -> str:
    lines = "\n".join("  - " + f for f in found)
    return ("REAL_HOU_ATTR_GUARD: %s left real Houdini's `hou` changed:\n%s\n"
            "Restore what you replace (monkeypatch, or try/finally), and put a "
            "stand-in hou in sys.modules only around your own import, restoring the "
            "original object. The guard put the snapshot back so later tests run "
            "against real hou." % (where, lines))
