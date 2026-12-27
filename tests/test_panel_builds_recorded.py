"""What the panel builds without a tool call: every new node gets a record of its own.

"/who" and "take back" only know what capture was told. Tools are compared in
tests/touched/test_made_and_recorded.py; a new kind of panel build needs a row here.
"""
import ast
from pathlib import Path

import pytest

from synapse.groom import setups as groom
from synapse.model import setups as model
from synapse.sims import cloth, fire, first_cache, pyro, pyro_guide
from synapse.sims import setups as sims
from synapse.touched import capture, read
from test_5108_sim_setups import hou as sim_hou  # noqa: F401 -- fixture
from test_first_cache import hou as cache_hou  # noqa: F401 -- fixture
from test_groom_setups import FurHou
from test_model_setups import hou as model_hou  # noqa: F401 -- fixture
from test_model_setups import part
from test_pyro_smoke_build import hou as smoke_hou  # noqa: F401 -- fixture
from test_pyro_smoke_words import _values, home  # noqa: F401 -- fixture
from test_vellum_cloth_build import box, sheet
from test_vellum_cloth_build import hou as cloth_hou  # noqa: F401 -- fixture

SYNAPSE = Path(__file__).resolve().parents[1] / "python" / "synapse"


def _below(node, recurse_in_locked_nodes=True):
    return tuple(n for child in node.children() for n in (child, *_below(child)))


def _fur(_request):
    hou = FurHou()
    return hou, lambda: groom.make("fur_on_mesh", hou)


def _sim(which):
    def start(request):
        hou = request.getfixturevalue("sim_hou")
        return hou, lambda: sims.make(which, hou)
    return start


def _cloth(request):
    hou = request.getfixturevalue("cloth_hou")
    hou.add("flag", sheet(40, y=2.0))
    hou.add("table", box(center=(0., .5, 0.)))
    return hou, lambda: cloth.make(hou, "/obj/flag", "/obj/table")


def _cloth_test(request):
    hou = request.getfixturevalue("cloth_hou")
    return hou, lambda: cloth.make(hou)


def _pyro(source, make=pyro.make):
    def start(request):
        hou = request.getfixturevalue("smoke_hou")
        hou.add("crate", box())
        return hou, lambda: make(hou, source)
    return start


def _cache(request):
    hou = request.getfixturevalue("cache_hou")
    geo = hou.obj.createNode("geo", "plume")
    solver = geo.createNode("pyrosolver", "sim1")
    geo.createNode("null", "OUT").setInput(0, solver)
    solver.setDisplayFlag(True)
    return hou, lambda: first_cache.add(solver.path(), hou)


def _model(which):
    def start(request):
        hou = request.getfixturevalue("model_hou")
        hou.selection = part(hou) if which == "cut_and_bevel" else []
        return hou, lambda: model.make(which, hou)
    return start


BUILDS = {"fur": _fur, "cloth": _cloth, "cloth, test scene": _cloth_test,
          "smoke": _pyro("/obj/crate"), "smoke, test ring": _pyro(""),
          "fire": _pyro("/obj/crate", fire.make), "fire, test ring": _pyro("", fire.make),
          "a File Cache after a solver": _cache,
          **{"simulation %s" % which: _sim(which) for which in sims.SETUPS},
          **{"modeling %s" % which: _model(which) for which in model.SETUPS}}


@pytest.mark.parametrize("which", BUILDS)
def test_every_new_node_is_recorded(which, request, monkeypatch):
    told, made = [], []
    monkeypatch.setattr(capture, "made", lambda node, tool, hou, together="": made.append((node.path(), tool)))
    monkeypatch.setattr(capture, "step", lambda tool, paths, hou, busy=False: told.extend(paths))
    hou, make = BUILDS[which](request)
    monkeypatch.setattr(type(hou.node("/obj")), "allSubChildren", _below, raising=False)
    before = {path: getattr(node, "display", None) for path, node in hou.registry.items()}
    make()
    new = {p for p in set(hou.registry) - set(before) if hou.registry[p] in hou.registry[p].parent().children()}      # not a helper it removed
    assert new
    assert {p for p, shown in before.items() if getattr(hou.registry[p], "display", None) != shown} <= set(told)
    assert not [p for p in new if p not in dict(made)] and len(made) == len(dict(made))
    assert {tool for _, tool in made} <= {*read._SETUPS, "cache_add"}, "the answer has words for it"


@pytest.mark.parametrize("key", pyro_guide.CONTROLS)
def test_every_node_a_smoke_control_changes_is_recorded(home, key, monkeypatch):  # noqa: F811
    asked, closed = [], []
    monkeypatch.setattr(capture, "before", lambda parms, hou: asked.append(({p.path() for p in parms}, _values(home))) or "token")
    monkeypatch.setattr(capture, "after", lambda token, tool, hou: closed.append((token, tool, _values(home))))
    pyro_guide.step(home, home.hou, key, True)
    [(paths, before)], [(token, tool, after)] = asked, closed
    changed = {"%s/%s" % (home.made[role].path(), name) for role, name in after if after[role, name] != before[role, name]}
    assert changed and changed <= paths and (token, tool) == ("token", "smoke_step") and _values(home) == after


def test_every_panel_build_is_tried():
    """A build opens undo_record.build(); the files that do are the ones tried above."""
    opens = {p.relative_to(SYNAPSE).as_posix() for p in SYNAPSE.rglob("*.py")
             if not {"_vendor", "touched"} & set(p.parts) and any(         # touched/ writes the records itself
        isinstance(n, ast.Call) and ast.unparse(n.func) == "undo_record.build"
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))))}
    assert opens == {"groom/setups.py", "model/setups.py", "sims/cloth.py", "sims/pyro.py", "sims/setups.py", "sims/first_cache.py",
                     "sims/pyro_guide.py",          # one step of a smoke's control: the test above
                     "dive/learn/network.py"}       # listed in tests/touched/test_writers.py
