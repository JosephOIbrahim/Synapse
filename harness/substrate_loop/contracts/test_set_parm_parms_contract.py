"""Contract for the fewer-rounds mission: if set_parm offers `parms`, the handler honours it.

The probe proves only what the model writes and what the payload builder
carries. This proves the other end, on the CANDIDATE tree (cwd is the
worktree): a `parms` call, built by the tree's own builder, reaches
SynapseHandler._handle_set_parm and every named parm is written with its value,
under a fake hou (no Houdini, no hython).

When the schema does not offer `parms`, the existing form is checked and the
multi-parm half has nothing to prove. Frozen: harness/** is out of every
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
from synapse.server import handlers  # noqa: E402

SET = next(e for e in TOOL_DEFS if e[0] == "houdini_set_parm")


class _Parm:
    """The smallest plain, unanimated, unreferenced numeric parm author_parm_write accepts."""

    def __init__(self, name):
        self._name, self._value, self.writes = name, 0.0, []

    def name(self):
        return self._name

    def node(self):
        return SimpleNamespace(path=lambda: "/stage/light1")

    def keyframes(self):
        return ()

    def getReferencedParm(self):
        return self

    def eval(self):
        return self._value

    def evalAtFrame(self, frame):
        return self._value

    def unexpandedString(self):
        raise RuntimeError("Only string parms have unexpanded strings")

    def keyframeExtrapolation(self, before):
        raise RuntimeError("no animation channel")

    def set(self, value, follow_parm_reference=True):
        self.writes.append(value)
        self._value = value


@contextmanager
def _group(_name):
    yield


def _fake(monkeypatch, names):
    parms = {n: _Parm(n) for n in names}
    node = SimpleNamespace(parm=lambda n: parms.get(n), parmTuple=lambda n: None,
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
    props = SET[4].get("properties", {})
    if "parms" not in props:
        return  # the tree offers no multi form: nothing more to prove
    parms = _fake(monkeypatch, ["exposure", "xn__inputsintensity_i0a", "tx"])
    payload = SET[2]({"node": "/stage/light1",
                      "parms": {"exposure": 1.5, "xn__inputsintensity_i0a": 0.8, "tx": -2.0}})
    assert payload.get("parms"), "the payload builder dropped `parms`"
    _call(payload)
    assert parms["exposure"].writes == [1.5]
    assert parms["xn__inputsintensity_i0a"].writes == [0.8]
    assert parms["tx"].writes == [-2.0]


def test_a_parms_call_with_an_unknown_parm_writes_nothing_silently(monkeypatch):
    props = SET[4].get("properties", {})
    if "parms" not in props:
        return
    parms = _fake(monkeypatch, ["exposure"])
    payload = SET[2]({"node": "/stage/light1", "parms": {"exposure": 1.5, "nosuchparm": 1.0}})
    try:
        out = _call(payload)
    except Exception:
        return  # refusing the call is honest
    # Not refused: the reply must say which parm did not land.
    assert "nosuchparm" in repr(out)
