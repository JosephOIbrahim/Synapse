"""Contract for the fewer-rounds mission: if set_parm offers `parms`, the handler honours it.

The probe proves only what the model writes and what the payload builder
carries. This proves the other end, on the CANDIDATE tree (cwd is the
worktree): a `parms` call, built by the tree's own builder, reaches
SynapseHandler._handle_set_parm and every named parm is written with its value,
under a fake hou (no Houdini, no hython).

The multi-parm half runs whenever the tree's payload builder carries `parms`
through, whatever the schema says: a builder that passes it on is a promise the
handler must keep. Frozen: harness/** is out of every
worker's reach, and the mission runs this as a gate on every candidate.

The accepted multi shape, and the only one: {"node": n, "parms": {name: value, ...}}.
"""
import os
import sys
from contextlib import contextmanager
from types import SimpleNamespace

TREE = os.path.abspath(os.getcwd())
sys.path.insert(0, os.path.join(TREE, "python"))

from synapse.mcp._tool_registry import TOOL_DEFS  # noqa: E402
from synapse.server import handlers, parm_authored  # noqa: E402

SET = next(e for e in TOOL_DEFS if e[0] == "houdini_set_parm")


def _offers_parms():
    return bool(SET[2]({"node": "/stage/light1", "parms": {"exposure": 1.0}}).get("parms"))


def test_the_handler_under_test_is_the_candidates():
    assert os.path.abspath(handlers.__file__).startswith(os.path.join(TREE, "python"))


class _Parm:
    """The smallest plain, unreferenced numeric parm author_parm_write accepts.

    ``keys`` > 0 makes it animated: the default mode must refuse it unwritten.
    """

    def __init__(self, name, keys=0):
        self._name, self._value, self.writes, self._keys = name, 0.0, [], keys

    def name(self):
        return self._name

    def node(self):
        return SimpleNamespace(path=lambda: "/stage/light1")

    def keyframes(self):
        return tuple(object() for _ in range(self._keys))

    def getReferencedParm(self):
        return self

    def eval(self):
        return self._value

    def evalAtFrame(self, frame):
        return self._value

    def unexpandedString(self):
        raise parm_authored._OPERATION_FAILED("Only string parms have unexpanded strings")

    def keyframeExtrapolation(self, before):
        raise parm_authored._OPERATION_FAILED("no animation channel")

    def set(self, value, follow_parm_reference=True):
        self.writes.append(value)
        self._value = value


@contextmanager
def _group(_name):
    yield


class _Tuple:
    """A parm tuple over component parms, as node.parmTuple returns it."""

    def __init__(self, parms):
        self._parms = parms

    def __len__(self):
        return len(self._parms)

    def __iter__(self):
        return iter(self._parms)

    def set(self, values):
        for parm, value in zip(self._parms, values):
            parm.set(value)


def _fake(monkeypatch, names, animated=(), tuples=None):
    """``tuples`` maps a tuple name to its component names; only the components are parms."""
    tuples = tuples or {}
    parms = {n: _Parm(n, keys=2 if n in animated else 0) for n in names}
    for comps in tuples.values():
        parms.update({c: _Parm(c) for c in comps})
    tuple_objs = {t: _Tuple([parms[c] for c in comps]) for t, comps in tuples.items()}
    node = SimpleNamespace(parm=lambda n: parms.get(n), parmTuple=lambda n: tuple_objs.get(n),
                           type=lambda: SimpleNamespace(name=lambda: "light::2.0"))
    monkeypatch.setattr(handlers, "HOU_AVAILABLE", True, raising=False)
    monkeypatch.setattr(handlers, "hou", SimpleNamespace(node=lambda p: node,
                                                         undos=SimpleNamespace(group=_group),
                                                         frame=lambda: 1.0), raising=False)
    return parms


def _call(payload):
    return handlers.SynapseHandler._handle_set_parm(handlers.SynapseHandler.__new__(handlers.SynapseHandler),
                                                    payload)


def test_the_existing_single_parm_form_still_writes(monkeypatch):
    parms = _fake(monkeypatch, ["exposure"])
    _call(SET[2]({"node": "/stage/light1", "parm": "exposure", "value": 1.5}))
    assert parms["exposure"].writes == [1.5]


def test_a_parms_call_writes_every_parm_it_names(monkeypatch):
    if not _offers_parms():
        return  # the builder drops `parms`: the tree offers no multi form, nothing more to prove
    parms = _fake(monkeypatch, ["exposure", "xn__inputsintensity_i0a", "tx"])
    payload = SET[2]({"node": "/stage/light1",
                      "parms": {"exposure": 1.5, "xn__inputsintensity_i0a": 0.8, "tx": -2.0}})
    assert payload.get("parms"), "the payload builder dropped `parms`"
    _call(payload)
    assert parms["exposure"].writes == [1.5]
    assert parms["xn__inputsintensity_i0a"].writes == [0.8]
    assert parms["tx"].writes == [-2.0]


def test_a_parms_call_with_an_unknown_parm_is_refused_whole_or_reported(monkeypatch):
    if not _offers_parms():
        return
    parms = _fake(monkeypatch, ["exposure"])
    payload = SET[2]({"node": "/stage/light1", "parms": {"exposure": 1.5, "nosuchparm": 1.0}})
    try:
        out = _call(payload)
    except Exception:
        # Refusing is honest only when nothing landed: a half-written call that
        # raises leaves the scene changed with no receipt for it.
        assert parms["exposure"].writes == [], "the call raised after writing exposure"
        return
    # Not refused: the reply must say which parm did not land.
    assert "nosuchparm" in repr(out)


# --- The single form and the parms form must agree (M6). --------------------
# Each case runs the existing single-parm form on one fake and the parms form on
# a fresh one, and compares what landed. The single-form half always runs, so
# the fakes are proven to work on every tree, base included.

ALIAS = "xn__inputsintensity_i0a"


def _writes(parms):
    return {n: list(p.writes) for n, p in parms.items() if p.writes}


def test_an_alias_name_lands_on_the_encoded_parm_in_both_forms(monkeypatch):
    single = _fake(monkeypatch, [ALIAS])
    _call(SET[2]({"node": "/stage/light1", "parm": "intensity", "value": 0.8}))
    assert _writes(single) == {ALIAS: [0.8]}
    if not _offers_parms():
        return
    multi = _fake(monkeypatch, [ALIAS, "exposure"])
    _call(SET[2]({"node": "/stage/light1", "parms": {"intensity": 0.8, "exposure": 1.5}}))
    assert _writes(multi) == {ALIAS: [0.8], "exposure": [1.5]}


def test_a_tuple_name_writes_every_component_in_both_forms(monkeypatch):
    comps = {"t": ["tx", "ty", "tz"]}
    single = _fake(monkeypatch, [], tuples=comps)
    _call(SET[2]({"node": "/stage/light1", "parm": "t", "value": [1.0, 2.0, 3.0]}))
    assert _writes(single) == {"tx": [1.0], "ty": [2.0], "tz": [3.0]}
    if not _offers_parms():
        return
    multi = _fake(monkeypatch, ["exposure"], tuples=comps)
    _call(SET[2]({"node": "/stage/light1",
                  "parms": {"t": [1.0, 2.0, 3.0], "exposure": 1.5}}))
    assert _writes(multi) == {"tx": [1.0], "ty": [2.0], "tz": [3.0], "exposure": [1.5]}


def test_an_animated_parm_is_refused_unwritten_in_both_forms(monkeypatch):
    single = _fake(monkeypatch, ["tx"], animated=("tx",))
    try:
        _call(SET[2]({"node": "/stage/light1", "parm": "tx", "value": 2.0}))
    except Exception:
        pass
    else:
        raise AssertionError("the single form wrote over an animated parm by default")
    assert _writes(single) == {}
    if not _offers_parms():
        return
    multi = _fake(monkeypatch, ["exposure", "tx"], animated=("tx",))
    try:
        out = _call(SET[2]({"node": "/stage/light1", "parms": {"exposure": 1.5, "tx": 2.0}}))
    except Exception:
        # Refused whole: honest only when nothing landed.
        assert _writes(multi) == {}, "the call raised after writing part of it"
        return
    # Not refused whole: the animated parm stays unwritten and the reply names it.
    assert "tx" not in _writes(multi), "the parms form wrote over an animated parm"
    assert "tx" in repr(out)
