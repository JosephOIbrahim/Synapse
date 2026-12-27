"""An MPM solver with Houdini's own Kernel Options comes out wrong on the processor (22.0.508).

SYNAPSE's setups leave the options blank. About anybody else's solver it speaks, and only when it read both."""
from unittest.mock import MagicMock

import pytest

from synapse.sims import cache_control as C
from synapse.sims import mpm_device as D
from synapse.sims import setups
from test_5108_sim_setups import hou  # noqa: F401 -- fixture
from test_node_undo_grouping import _MockNode, env  # noqa: F401 -- fixture
from test_sim_cache import PATH, Node, scene  # noqa: F401 -- fixture
from test_solaris_evolution_regressions import _request, scene as stage  # noqa: F401 -- fixture

SAYS = "on the processor, with Kernel Options at -cl-opt-disable"


def _device(h, kind):
    def ask(line):
        assert line == 'ocldeviceinfo("CL_DEVICE_TYPE")'
        if isinstance(kind, Exception):
            raise kind
        return kind
    h.hscriptExpression = ask


@pytest.mark.parametrize("kind, answer", [
    (2, True), ("2", True), (2.0, True), (4, False), ("4", False),
    ("", None), (0, None), (8, None), ("GPU", None), (None, None), (RuntimeError("no OpenCL"), None),
])
def test_the_device_is_read_and_never_guessed(hou, monkeypatch, kind, answer):  # noqa: F811
    monkeypatch.setenv("HOUDINI_OCL_DEVICETYPE", "CPU")         # a setting is not a reading
    _device(hou, kind)
    assert D.on_processor(hou) is answer
    assert D.on_processor(object()) is None


@pytest.mark.parametrize("which", list(setups.SETUPS))
def test_synapses_own_setups_leave_the_options_blank(hou, which):  # noqa: F811
    _device(hou, 2)
    made = setups.make(which, hou)
    solvers = [n for n in hou.node(made["home"]).children() if D.is_mpm_solver(n)]
    if which in ("sand_pile", "jello_drop"):
        assert len(solvers) == 1
    for solver in solvers:
        assert solver.parm("kerneloptions").eval() == " "
        assert D.note_for([solver], hou) == ""


def _options(solver, text):
    """The stand-ins don't work out Houdini's expression, so the option it gives is put in."""
    solver.parms["kerneloptions"].value = text


def _under(cache, *types):
    """Puts a chain of nodes above the cache, the nearest first."""
    below, made = cache, []
    for i, name in enumerate(types):
        node = Node(cache.hou, "Sop", name, "up%d" % i, cache._parent)
        node.isBypassed = lambda: False
        node.inputs = lambda n=node: tuple(n.wires)
        if name == "mpmsolver":
            _options(node, "-cl-opt-disable")
        below.wires, below = [node], node
        made.append(node)
    return made


def test_a_cache_of_an_mpm_simulation_says_it_before_it_writes(scene):  # noqa: F811
    h, cache = scene
    _under(cache, "null", "mpmsolver")
    _device(h, 2)
    assert D.solver_above(cache).path().endswith("up1")
    note = D.note_above(cache, h)
    assert SAYS in note and D.solver_above(cache).path() in note and "clear Kernel Options" in note
    _device(h, 4)
    assert D.note_above(cache, h) == ""


@pytest.mark.parametrize("text", [" ", "", "-cl-fast-relaxed-math"])
def test_another_option_is_not_the_one_at_fault(scene, text):  # noqa: F811
    h, cache = scene
    _device(h, 2)
    near, far = _under(cache, "mpmsolver", "mpmsolver")
    _options(near, text)
    assert D.solver_above(cache) is far                         # a repaired solver doesn't hide the next one
    _options(far, text)
    assert D.note_above(cache, h) == "" and D.note_for([near, far], h) == ""


def test_the_solvers_own_default_is_the_one_at_fault():
    """The option comes from the catalogue, not from this file."""
    from test_sims_h22 import _catalog
    spec, = [p for p in _catalog("Sop")["mpmsolver"]["parms"] if p["name"] == "kerneloptions"]
    assert '==2, "-cl-opt-disable"' in spec["default"][0]


def test_a_bypassed_solver_and_a_loaded_cache_are_no_simulation(scene):  # noqa: F811
    h, cache = scene
    _device(h, 2)
    solver, = _under(cache, "mpmsolver")
    solver.isBypassed = lambda: True
    assert D.note_above(cache, h) == ""
    earlier, _ = _under(cache, "filecache::2.0", "mpmsolver")
    assert SAYS in D.note_above(cache, h)
    earlier.parms["loadfromdisk"].value = 1
    assert D.note_above(cache, h) == ""
    _under(cache, "vellumsolver")
    assert D.note_above(cache, h) == ""


def test_every_question_before_a_write_carries_it(scene, monkeypatch):  # noqa: F811
    h, _cache = scene
    monkeypatch.setattr(D, "note_above", lambda node, hou: "NOTE.")
    said = [C.estimate(PATH, hou_module=h), C.start(PATH, hou_module=h),
            C.precook(PATH, frames=2, hou_module=h), C.run_automatic(PATH, hou_module=h)]
    assert [s["says"].count("NOTE.") for s in said] == [1, 1, 1, 1]
    assert said[1]["says"].rstrip().endswith("Start it?") and said[2]["says"].rstrip().endswith("Start it?")
    monkeypatch.setattr(D, "note_above", lambda node, hou: "")
    assert "NOTE" not in C.start(PATH, hou_module=h)["says"]


@pytest.mark.parametrize("kind, says", [(2, True), (4, False)])
def test_a_solver_the_model_makes_carries_it(env, monkeypatch, kind, says):  # noqa: F811
    handler, h, rec = env
    parent = _MockNode(rec, "/obj/geo1", "geo1", "geo")
    h.node = lambda path: parent
    _device(h, kind)
    options = MagicMock(**{"evalAsString.return_value": "-cl-opt-disable"})
    monkeypatch.setattr(_MockNode, "parm", lambda self, name: options if name == "kerneloptions" else None, raising=False)
    made = handler._handle_create_node({"parent": "/obj/geo1", "type": "mpmsolver", "name": "fall"})
    assert (SAYS in made.get("simulation_warning", "")) is says
    made = handler._handle_create_node({"parent": "/obj/geo1", "type": "null", "name": "n1"})
    assert "simulation_warning" not in made


def test_a_built_graph_carries_it(stage, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(D, "note_for", lambda nodes, hou: asked.append(list(nodes)) or "NOTE.")
    built = stage.run(_request())
    assert "NOTE." in built["warnings"] and asked[0]
