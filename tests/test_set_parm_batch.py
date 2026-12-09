"""houdini_set_parm's `parms` form: several parameters on one node, one call (12-08).

All or nothing: every name resolves (name, USD alias, tuple, parm repair) and
every target passes the write checks before the first setter; one undo group,
one receipt; every refused name is named with its hint.
"""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_parm_write_receipt import _Parm  # noqa: E402
from test_parm_repair import _MenuTemplate  # noqa: E402

INT = "xn__inputsintensity_i0a"
LIGHTTYPE = ["UsdLuxCylinderLight", "UsdLuxDistantLight", "UsdLuxDiskLight", "point",
             "UsdLuxRectLight", "UsdLuxSphereLight"]


class _P(_Parm):
    def __init__(self, name, value=0.0, keys=(), tokens=None, label=None):
        super().__init__(value, keys=keys, name=name)
        self._tokens, self._label = tokens, label or name

    def parmTemplate(self):
        if self._tokens:
            return _MenuTemplate(self._tokens)
        return SimpleNamespace(label=lambda: self._label)


class _Tuple:
    def __init__(self, parms):
        self._parms = parms

    def __len__(self):
        return len(self._parms)

    def __iter__(self):
        return iter(self._parms)


def _install(monkeypatch, parms, tuples=None, node_type="light::2.0"):
    from synapse.server import handlers
    tuples = {k: _Tuple([parms[c] for c in v]) for k, v in (tuples or {}).items()}
    groups = []

    @contextmanager
    def group(name):
        groups.append(name)
        yield

    node = SimpleNamespace(parm=lambda n: parms.get(n), parmTuple=lambda n: tuples.get(n),
                           parms=lambda: list(parms.values()),
                           type=lambda: SimpleNamespace(name=lambda: node_type))
    fake = SimpleNamespace(node=lambda path: node, undos=SimpleNamespace(group=group),
                           frame=lambda: 1.0)
    monkeypatch.setattr(handlers, "HOU_AVAILABLE", True, raising=False)
    monkeypatch.setattr(handlers, "hou", fake, raising=False)
    return handlers, groups


def _light(**extra):
    parms = {"tx": _P("tx"), "ty": _P("ty"), "tz": _P("tz"), "rx": _P("rx"),
             INT: _P(INT, 1.0, label="Intensity"),
             "lighttype": _P("lighttype", "point", tokens=LIGHTTYPE)}
    parms.update(extra)
    return parms


def _set(handlers, **payload):
    return handlers.SynapseHandler._handle_set_parm(None, {"node": "/stage/light1", **payload})


def _writes(parms):
    return {n: list(p.writes) for n, p in parms.items() if p.writes}


def test_every_named_parm_is_written_in_one_undo_group(monkeypatch):
    parms = _light()
    handlers, groups = _install(monkeypatch, parms)
    out = _set(handlers, parms={"tx": 1.0, "ty": 2.0, "intensity": 0.5})
    assert _writes(parms) == {"tx": [1.0], "ty": [2.0], INT: [0.5]}
    assert groups == ["synapse_set_parm"], "one call, one undo group"
    assert out["parm"] == ["tx", "ty", INT] and "receipt" in out


def test_a_repaired_name_is_written_and_named(monkeypatch):
    parms = _light()
    handlers, _ = _install(monkeypatch, parms)
    out = _set(handlers, parms={"lightlight_intensity": 0.7, "tx": 3.0})
    assert _writes(parms) == {INT: [0.7], "tx": [3.0]}
    assert out["parm_requested"] == {INT: "lightlight_intensity"}
    assert "used '%s'" % INT in out["note"]


def test_unknown_names_refuse_the_whole_call_and_are_all_named(monkeypatch):
    from synapse.core.errors import ParameterError
    parms = _light()
    handlers, groups = _install(monkeypatch, parms)
    with pytest.raises(ParameterError) as err:
        _set(handlers, parms={"tx": 1.0, "nosuch": 1.0, "intensty": 2.0})
    msg = str(err.value)
    assert "nosuch" in msg and "intensty" in msg and INT in msg, msg
    assert "Nothing was written" in msg
    # one sentence: no single-parm "try '...' instead" wrapper around the list
    assert msg.startswith("Couldn't find parameters on ") and msg.endswith(". Nothing was written."), msg
    assert "instead" not in msg and "intensty (similar: " in msg, msg
    assert msg.count("Nothing was written") == 1
    assert _writes(parms) == {} and groups == []


def test_a_menu_rewrite_with_a_bad_value_refuses_the_whole_call(monkeypatch):
    from synapse.core.errors import ParameterError
    parms = _light()
    handlers, _ = _install(monkeypatch, parms)
    with pytest.raises(ParameterError):
        _set(handlers, parms={"tx": 1.0, "lightlighttype": "distant"})
    assert _writes(parms) == {}


def test_an_animated_parm_refuses_the_whole_call_unwritten(monkeypatch):
    parms = _light(rx=_P("rx", keys=[(1.0, 0.0), (10.0, 5.0)]))
    handlers, _ = _install(monkeypatch, parms)
    with pytest.raises(Exception):
        _set(handlers, parms={"tx": 1.0, "rx": 2.0})
    assert _writes(parms) == {}


def test_a_tuple_name_writes_its_components(monkeypatch):
    parms = _light()
    handlers, _ = _install(monkeypatch, parms, tuples={"t": ["tx", "ty", "tz"]})
    _set(handlers, parms={"t": [1.0, 2.0, 3.0], "intensity": 0.5})
    assert _writes(parms) == {"tx": [1.0], "ty": [2.0], "tz": [3.0], INT: [0.5]}


def test_parm_and_value_beside_parms_join_the_set(monkeypatch):
    parms = _light()
    handlers, groups = _install(monkeypatch, parms)
    _set(handlers, parm="tz", value=4.0, parms={"tx": 1.0})
    assert _writes(parms) == {"tz": [4.0], "tx": [1.0]} and len(groups) == 1


def test_the_same_name_twice_with_different_values_is_refused(monkeypatch):
    parms = _light()
    handlers, _ = _install(monkeypatch, parms)
    with pytest.raises(Exception):
        _set(handlers, parm="tx", value=4.0, parms={"tx": 1.0})
    assert _writes(parms) == {}


@pytest.mark.parametrize("extra", [{"queued": True}, {"expect": {"value": 0.0}}])
def test_a_queued_parms_call_is_refused(monkeypatch, extra):
    parms = _light()
    handlers, _ = _install(monkeypatch, parms)
    with pytest.raises(Exception, match="Nothing was written"):
        _set(handlers, parms={"tx": 1.0}, **extra)
    assert _writes(parms) == {}


@pytest.mark.parametrize("bad", [{}, [], "tx"])
def test_an_empty_or_malformed_parms_is_refused(monkeypatch, bad):
    parms = _light()
    handlers, _ = _install(monkeypatch, parms)
    with pytest.raises(Exception, match="Nothing was written"):
        _set(handlers, parms=bad)
    assert _writes(parms) == {}


def test_a_non_finite_value_is_refused_unwritten(monkeypatch):
    parms = _light()
    handlers, _ = _install(monkeypatch, parms)
    with pytest.raises(ValueError):
        _set(handlers, parms={"tx": 1.0, "ty": float("nan")})
    assert _writes(parms) == {}


def test_the_single_form_is_unchanged(monkeypatch):
    parms = _light()
    handlers, _ = _install(monkeypatch, parms)
    out = _set(handlers, parm="tx", value=2.0)
    assert out["parm"] == "tx" and _writes(parms) == {"tx": [2.0]}


def test_the_schema_offers_parms_and_requires_only_node():
    from synapse.mcp._tool_registry import TOOL_DEFS
    name, _cmd, build, desc, schema = next(e for e in TOOL_DEFS if e[0] == "houdini_set_parm")[:5]
    assert schema["properties"]["parms"]["type"] == "object"
    assert schema["required"] == ["node"]
    assert build({"node": "/n", "parms": {"a": 1}}) == {"node": "/n", "parms": {"a": 1}}
    for word in ("key light", "fill", "rim", "three-point"):
        assert word not in desc.lower()


# -- 2026-12-09 crux review -------------------------------------------------------
def test_two_names_for_one_parm_are_refused_unwritten(monkeypatch):
    parms = _light()
    handlers, _ = _install(monkeypatch, parms)
    with pytest.raises(Exception, match="both set"):
        _set(handlers, parms={"intensity": 0.5, "lightintensity": 2.0})
    assert _writes(parms) == {}


def test_a_tuple_and_its_component_are_refused_unwritten(monkeypatch):
    parms = _light()
    handlers, _ = _install(monkeypatch, parms, tuples={"t": ["tx", "ty", "tz"]})
    with pytest.raises(Exception, match="both set"):
        _set(handlers, parms={"t": [1.0, 2.0, 3.0], "tx": 5.0})
    assert _writes(parms) == {}


def test_each_tuple_needs_its_own_count_of_values(monkeypatch):
    parms = _light(rx=_P("rx"), ry=_P("ry"), rz=_P("rz"))
    handlers, _ = _install(monkeypatch, parms,
                           tuples={"t": ["tx", "ty", "tz"], "r": ["rx", "ry", "rz"]})
    with pytest.raises(Exception, match="component"):
        _set(handlers, parms={"t": [1.0, 2.0], "r": [3.0, 4.0, 5.0, 6.0]})
    assert _writes(parms) == {}


def test_a_nested_usd_name_is_refused_not_repaired(monkeypatch):
    col = {c: _P("xn__inputscolor_zta" + c) for c in "rgb"}
    parms = _light(**{p.name(): p for p in col.values()})
    handlers, _ = _install(monkeypatch, parms, tuples={"xn__inputscolor_zta": [
        "xn__inputscolor_ztar", "xn__inputscolor_ztag", "xn__inputscolor_ztab"]})
    with pytest.raises(Exception):
        _set(handlers, parms={"inputs:shadow:color": [0, 0, 0], "intensity": 0.5})
    assert _writes(parms) == {}


# -- 2026-12-09 crux review round 3 nits -------------------------------------------
def test_a_parm_without_a_value_beside_parms_is_refused_unwritten(monkeypatch):
    parms = _light()
    handlers, _ = _install(monkeypatch, parms)
    with pytest.raises(Exception, match="needs a 'value'"):
        _set(handlers, parm="tx", parms={"ty": 1.0})
    assert _writes(parms) == {}


@pytest.mark.parametrize("key,vkey", [("param", "value"), ("parameter", "val")])
def test_an_aliased_parm_key_beside_parms_joins_the_set(monkeypatch, key, vkey):
    parms = _light()
    handlers, _ = _install(monkeypatch, parms)
    _set(handlers, **{key: "tx", vkey: 3.0}, parms={"ty": 1.0})
    assert _writes(parms) == {"tx": [3.0], "ty": [1.0]}
