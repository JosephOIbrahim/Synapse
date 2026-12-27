"""Nothing exists here that Houdini 22.0.508 does not have.

Every public name on a stand-in class is checked against the captured symbol table when the class
is made, and asking for any other name raises. So a test cannot go green on a call that would
fail in the real program.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TABLE = ROOT / "python/synapse/cognitive/tools/data/h22.0.508_symbol_table.json"
SYMBOLS = frozenset(json.loads(TABLE.read_text(encoding="utf-8"))["symbols"])


def missing(owner: str, name: str) -> AttributeError:
    full = f"{owner}.{name}"
    if full in SYMBOLS:
        return AttributeError(f"{full} is real in Houdini 22.0.508 but the stand-in does not "
                              "provide it yet (tests/dive/stand_in)")
    return AttributeError(f"{full} is not in the Houdini 22.0.508 symbol table")


class Strict:
    """Base of every stand-in object. ``_hou`` is the Houdini name it stands for."""
    _hou = "hou"

    def __getattr__(self, name):
        if name.startswith("__") or name.startswith("_"):
            raise AttributeError(f"{type(self).__name__} has no {name}")
        raise missing(self._hou, name)


def hou_class(hou_name: str):
    """Mark a stand-in class as ``hou_name`` and refuse any public name Houdini lacks."""
    def mark(cls):
        cls._hou = hou_name
        for name in vars(cls):
            if not name.startswith("_") and f"{hou_name}.{name}" not in SYMBOLS:
                raise AssertionError(f"stand-in bug: {hou_name}.{name} is not a Houdini name")
        return cls
    return mark


class Namespace(Strict):
    """An enum or a sub-module of hou, such as hou.attribType or hou.undos."""

    def __init__(self, hou_name: str, **members):
        object.__setattr__(self, "_hou", hou_name)
        for name, value in members.items():
            if f"{hou_name}.{name}" not in SYMBOLS:
                raise AssertionError(f"stand-in bug: {hou_name}.{name} is not a Houdini name")
            object.__setattr__(self, name, value)


class EnumValue:
    def __init__(self, enum: str, name: str):
        self._full = f"hou.{enum}.{name}"
        self._name = name

    def name(self):
        return self._name

    def __repr__(self):
        return self._full


def enum(enum_name: str, *names: str) -> Namespace:
    return Namespace(f"hou.{enum_name}", **{n: EnumValue(enum_name, n) for n in names})


attribType = enum("attribType", "Point", "Prim", "Vertex", "Global")
attribData = enum("attribData", "Float", "Int", "String", "Dict")
exprLanguage = enum("exprLanguage", "Hscript", "Python")
parmTemplateType = enum("parmTemplateType", "Button", "Data", "Float", "Folder", "Int", "Label",
                        "Menu", "Ramp", "Separator", "String", "Toggle")
parmData = enum("parmData", "Data", "Float", "Int", "Ramp", "String")
numericData = enum("numericData", "Float16", "Float32", "Float64", "Int8", "Int16", "Int32", "Int64")
parmCondType = enum("parmCondType", "DisableWhen", "HideWhen")
updateMode = enum("updateMode", "AutoUpdate", "Manual", "OnMouseUp")
hipFileEventType = enum("hipFileEventType", "BeforeLoad", "BeforeClear", "AfterClear", "AfterLoad", "BeforeMerge", "AfterMerge", "BeforeSave", "AfterSave")


@hou_class("hou.Error")
class Error(Exception):
    def instanceMessage(self):
        return str(self)


class OperationFailed(Error):
    _hou = "hou.OperationFailed"


class ObjectWasDeleted(Error):
    _hou = "hou.ObjectWasDeleted"


class PermissionError(Error):  # noqa: A001 - Houdini's own name
    _hou = "hou.PermissionError"


class LoadWarning(Error):
    _hou = "hou.LoadWarning"
