"""Pure-Python tests for python/synapse/sims (recipes, QC maths, receipt helpers).

No Houdini here. Two kinds of fake ``hou``:

* a minimal one for ``resolve_type`` (type names and deprecation only);
* a catalogue-driven one: node types and parms come from the live 22.0.508 dump in
  ``rag/catalog/h22.0.508``. Parms carry their real names, component counts, data types
  and menu tokens, so building a recipe against it proves every parm the recipe writes
  exists on that build with the right shape. It does not prove anything cooks: that is
  ``tests/assay_h22_sims_cook.py`` (hython).
"""
from __future__ import annotations

import functools
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from synapse.sims import h22_recipes as R
from synapse.sims import qc as Q
from synapse.sims import receipt as RC

REPO = Path(__file__).resolve().parents[1]
CATALOG = REPO / "rag" / "catalog" / "h22.0.508"


# =========================================================================== type names

@pytest.mark.parametrize("name,expected", [
    ("filecache::2.0", ("", "filecache", (2, 0))),
    ("labs::filecache::2.0", ("labs", "filecache", (2, 0))),
    ("filecache", ("", "filecache", ())),
    ("Labs::polyscalpel::1.0", ("Labs", "polyscalpel", (1, 0))),
    ("rbdmaterialfracture::4.0", ("", "rbdmaterialfracture", (4, 0))),
    ("popsolver::2.0", ("", "popsolver", (2, 0))),
])
def test_split_type_name(name, expected):
    assert R.split_type_name(name) == expected


def test_pick_highest_type_prefers_highest_unnamespaced_version():
    names = ["filecache", "filecache::2.0", "labs::filecache::1.0", "labs::filecache::2.0",
             "labs::zibravdb_filecache::1.0", "file"]
    assert R.pick_highest_type(names, "filecache") == "filecache::2.0"


def test_pick_highest_type_puts_deprecated_last_and_handles_absent():
    names = ["pyrosolver", "pyrosolver::2.0"]
    assert R.pick_highest_type(names, "pyrosolver", deprecated=["pyrosolver::2.0"]) == "pyrosolver"
    assert R.pick_highest_type(names, "flipsolver") is None
    # unversioned counts as 1; an explicit ::1.0 wins the tie
    assert R.pick_highest_type(["foo", "foo::1.0"], "foo") == "foo::1.0"
    assert R.pick_highest_type(["foo::1.5", "foo::10.0", "foo::2.0"], "foo") == "foo::10.0"


class _MiniType:
    def __init__(self, name, deprecated=False):
        self._n, self._d = name, deprecated

    def name(self):
        return self._n

    def deprecated(self):
        return self._d


class _MiniCat:
    def __init__(self, name, types):
        self._name = name
        self._types = {t.name(): t for t in types}

    def name(self):
        return self._name

    def nodeTypes(self):
        return dict(self._types)


class _MiniHou:
    def __init__(self, cats):
        self._cats = {c.name(): c for c in cats}

    def nodeTypeCategories(self):
        return dict(self._cats)

    def nodeType(self, cat, name):
        return cat.nodeTypes().get(name)


def _mini_hou():
    return _MiniHou([_MiniCat("Sop", [_MiniType("filecache"), _MiniType("filecache::2.0"),
                                      _MiniType("labs::filecache::2.0"),
                                      _MiniType("thing::3.0", deprecated=True),
                                      _MiniType("thing::2.0")])])


def test_resolve_type_with_fake_hou():
    h = _mini_hou()
    assert R.resolve_type("Sop", "filecache", hou_module=h) == "filecache::2.0"
    sop = h.nodeTypeCategories()["Sop"]
    assert R.resolve_type(sop, "filecache", hou_module=h) == "filecache::2.0"
    assert R.resolve_type("Sop", "thing", hou_module=h) == "thing::2.0"   # deprecated 3.0 loses
    assert R.installed_versions("Sop", "filecache", hou_module=h) == ["filecache", "filecache::2.0"]


def test_resolve_type_raises_when_absent():
    h = _mini_hou()
    with pytest.raises(R.TypeNotInstalledError):
        R.resolve_type("Sop", "mpmsolver", hou_module=h)
    with pytest.raises(R.TypeNotInstalledError):
        R.resolve_type("Dop", "filecache", hou_module=h)


# =========================================================================== versions / names

def test_next_free_version():
    assert R.next_free_version([]) == 1
    assert R.next_free_version(["v1", "v2", "notes.txt", "v10", "vx", "V3"]) == 11
    assert R.next_free_version(["v3"]) == 4         # never reuses, even below the max


def test_next_free_version_multi():
    listing = {"scene.c.w0": ["v1", "v2"], "scene.c.w1": ["v4"], "scene.c.w2": []}
    assert R.next_free_version_multi(listing) == 5
    assert R.next_free_version_multi({}) == 1


def test_names():
    assert R.safe_node_name("sand pile/cache!") == "sand_pile_cache"
    assert R.safe_node_name("1st") == "n_1st"
    assert R.wedge_attribute_name("/obj/geo1/src/sandfrictionangle") == "sandfrictionangle"
    assert R.wedge_basename() == "$HIPNAME.$OS.w`@wedgeindex`"


# =========================================================================== catalogue fake hou

@functools.lru_cache(maxsize=None)
def _catalog(cat):
    path = CATALOG / f"{cat}.json"
    if not path.is_file():
        pytest.skip(f"catalogue {path.name} not present")
    return json.loads(path.read_text(encoding="utf-8"))["types"]


class _Enum:
    def __init__(self, n):
        self._n = n

    def name(self):
        return self._n


_SUFFIX = {3: "xyz", 4: "xyzw"}


class FakeParm:
    def __init__(self, node, name, spec, value):
        self.node, self._name, self.spec, self.value = node, name, spec, value

    def name(self):
        return self._name

    def path(self):
        return f"{self.node.path()}/{self._name}"

    def menuItems(self):
        return tuple(self.spec.get("menu_tokens") or ())

    def menuLabels(self):
        return tuple(self.spec.get("menu_labels") or ())

    def parmTemplate(self):
        spec = self.spec
        return type("T", (), {"type": lambda s: _Enum(spec["type"])})()

    # A new ROP Fetch's range holds $FSTART/$FEND keyframes; set() leaves them in place
    # until they are deleted (measured on 22.0.508).
    keyed = False

    def keyframes(self):
        return ("$FSTART/$FEND",) if self.keyed else ()

    def deleteAllKeyframes(self):
        self.keyed = False

    def isLocked(self):
        return False

    def set(self, v):
        t = self.spec["type"]
        if self.keyed:
            return                                    # what Houdini does: the keys win
        if t == "Menu":
            # 22.0.508 rule the recipes follow: menus are set by token string, never int.
            if not isinstance(v, str) or v not in self.menuItems():
                raise TypeError(f"{self.path()}: menu token expected, got {v!r}")
            self.value = self.menuItems().index(v)
            return
        elif t == "Toggle":
            if v not in (0, 1, True, False):
                raise TypeError(f"{self.path()}: toggle expects 0/1, got {v!r}")
        elif t in ("Float",):
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                raise TypeError(f"{self.path()}: float expected, got {v!r}")
        elif t in ("Int", "Folder"):
            if not isinstance(v, int) or isinstance(v, bool):
                raise TypeError(f"{self.path()}: int expected, got {v!r}")
        elif t == "String":
            if not isinstance(v, str):
                raise TypeError(f"{self.path()}: string expected, got {v!r}")
        else:
            raise TypeError(f"{self.path()}: cannot set a {t} parm")
        self.value = v

    def eval(self):
        return self.value

    def unexpandedString(self):
        return str(self.value)

    def evalAsString(self):
        if self.spec["type"] == "Menu":
            items = self.menuItems()
            return items[self.value] if items else str(self.value)
        return self.node.hou.expand(self.node, self._name, str(self.value))


class FakeParmTuple:
    def __init__(self, name, parms):
        self._name, self.parms = name, parms

    def name(self):
        return self._name

    def __len__(self):
        return len(self.parms)

    def __iter__(self):
        return iter(self.parms)

    def set(self, values):
        if len(values) != len(self.parms):
            raise ValueError("component count mismatch")
        for p, v in zip(self.parms, values):
            p.set(v)


class _Conn:
    def __init__(self, out_node, index):
        self._o, self._i = out_node, index

    def outputNode(self):
        return self._o

    def inputIndex(self):
        return self._i


class FakeNode:
    def __init__(self, hou, cat, type_name, name, parent, spec):
        self.hou, self.cat, self.type_name, self._name, self._parent = hou, cat, type_name, name, parent
        self._inputs, self._children = {}, []
        self.parms, self.tuples, self.multi = {}, {}, []
        for ps in (spec or {}).get("parms", []):
            pname, nc = ps["name"], int(ps.get("num_components") or 1)
            default = ps.get("default")
            if "#" in pname:
                self.multi.append((re.compile("^" + re.escape(pname).replace("\\#", r"\d+") + "$"), ps))
                continue
            if nc == 1:
                val = default[0] if isinstance(default, list) and default else default
                p = FakeParm(self, pname, ps, val if val is not None else 0)
                self.parms[pname] = p
                self.tuples[pname] = FakeParmTuple(pname, [p])
            else:
                suffix = _SUFFIX.get(nc, "".join(str(i + 1) for i in range(nc)))
                comps = []
                for i in range(nc):
                    cname = pname + suffix[i]
                    val = default[i] if isinstance(default, list) and len(default) > i else 0
                    comps.append(FakeParm(self, cname, dict(ps, num_components=1), val))
                self.tuples[pname] = FakeParmTuple(pname, comps)
        base = R.split_type_name(type_name)[1]
        keyed = {"ropfetch": "range", "filecache": "f"}.get(base)
        if keyed in self.tuples:
            for comp in self.tuples[keyed].parms:
                comp.keyed = True
        hou.registry[self.path()] = self

    # identity
    def path(self):
        return (self._parent.path().rstrip("/") + "/" + self._name) if self._parent else "/" + self._name

    def name(self):
        return self._name

    def type(self):
        cat = self.cat
        return type("NT", (), {"name": lambda s, n=self.type_name: n,
                               "category": lambda s: cat})()

    def parent(self):
        return self._parent

    def children(self):
        return list(self._children)

    def childTypeCategory(self):
        base = R.split_type_name(self.type_name)[1]
        if base == "topnet":
            return self.hou.cats["Top"]
        if base == "geo":
            return self.hou.cats["Sop"]
        if base in ("subnet", "obj"):
            return self.hou.cats["Object"]
        return self.cat

    # building
    def createNode(self, type_name, name):
        cat = self.childTypeCategory()
        if type_name not in cat.nodeTypes():
            raise RuntimeError(f"invalid node type {type_name!r} in {cat.name()}")
        node = FakeNode(self.hou, cat, type_name, name, self, cat.spec(type_name))
        self._children.append(node)
        return node

    def setInput(self, index, node):
        self._inputs[index] = node

    def inputs(self):
        return [self._inputs[i] for i in sorted(self._inputs)]

    def outputConnections(self):
        out = []
        for sib in (self._parent.children() if self._parent else []):
            for i, n in sib._inputs.items():
                if n is self:
                    out.append(_Conn(sib, i))
        return out

    def setDisplayFlag(self, on):
        self.display = on

    def setRenderFlag(self, on):
        self.render = on

    # parms
    def parm(self, name):
        if name in self.parms:
            return self.parms[name]
        for t in self.tuples.values():
            for p in t.parms:
                if p.name() == name:
                    return p
        for rx, ps in self.multi:
            if rx.match(name) and int(ps.get("num_components") or 1) == 1:
                p = FakeParm(self, name, ps, (ps.get("default") or [0])[0]
                             if isinstance(ps.get("default"), list) else ps.get("default", 0))
                self.parms[name] = p
                return p
        return None

    def parmTuple(self, name):
        if name in self.tuples:
            return self.tuples[name]
        p = self.parm(name)
        return FakeParmTuple(name, [p]) if p is not None else None


class FakeCat:
    def __init__(self, name, types):
        self._name, self._types = name, types

    def name(self):
        return self._name

    def nodeTypes(self):
        return {n: _MiniType(n, bool(s.get("deprecated"))) for n, s in self._types.items()}

    def spec(self, type_name):
        return self._types[type_name]


class CatalogHou:
    """Enough of ``hou`` for the recipes, driven by the 22.0.508 catalogue."""

    def __init__(self, hip="/fakehip"):
        self.cats = {c: FakeCat(c, _catalog(c)) for c in ("Sop", "Top", "Object")}
        self.registry = {}
        self.hip = hip
        self.obj = FakeNode(self, self.cats["Object"], "subnet", "obj", None, {"parms": []})

    def nodeTypeCategories(self):
        return dict(self.cats)

    def nodeType(self, cat, name):
        return cat.nodeTypes().get(name)

    def parm(self, path):
        node_path, _, pname = path.rpartition("/")
        node = self.registry.get(node_path)
        return node.parm(pname) if node is not None else None

    def expand(self, node, pname, raw):
        if pname == "cachedir":
            d = node.parm("basedir").evalAsString()
            b = node.parm("basename").evalAsString()
            v = f"/v{node.parm('version').eval()}" if node.parm("enableversion").eval() else ""
            return f"{d}/{b}{v}"
        return (raw.replace("$HIPNAME", "scene").replace("$HIP", self.hip)
                .replace("$OS", node.name()))


@pytest.fixture()
def fh():
    h = CatalogHou()
    geo = h.obj.createNode("geo", "sim_test")
    return h, geo


def _parm_names_ok(result):
    assert result["parms"], "recipe recorded no parm sets"
    for rec in result["parms"]:
        assert set(rec) == {"node", "parm", "value"}


def test_mpm_sand_pile_builds_against_h22_catalogue(fh):
    h, geo = fh
    res = R.mpm_sand_pile(geo, hou_module=h)
    assert res["types"]["solver"] == "mpmsolver"
    assert res["types"]["source"] == "mpmsource"
    assert res["types"]["collider"] == "mpmcollider"
    assert res["types"]["container"] == "mpmcontainer"
    solver = h.registry[res["nodes"]["solver"]]
    assert [n.name() for n in solver.inputs()] == ["sand_pile_source", "sand_pile_ground",
                                                   "sand_pile_container"]
    src = h.registry[res["nodes"]["source"]]
    assert src.parm("materialtype").evalAsString() == "sandy"
    assert src.parm("emissiontype").evalAsString() == "once"
    assert solver.parm("groundactive").eval() == 0
    assert solver.parm("kerneloptions").eval() == R.MPM_KERNEL_OPTIONS == " "
    assert solver.parmTuple("substeprange").parms[1].eval() == 200
    assert res["sim_node"].endswith("/OUT_sand_pile")
    assert res["qc"]["required_point_attribs"] == ["P", "v", "id"]
    assert res["qc"]["floor_y"] < 0.0 < res["qc"]["box_max"][1]
    _parm_names_ok(res)


def test_mpm_jello_drop_builds_against_h22_catalogue(fh):
    h, geo = fh
    res = R.mpm_jello_drop(geo, hou_module=h)
    src = h.registry[res["nodes"]["source"]]
    assert src.parm("materialtype").evalAsString() == "elastic"
    assert src.parm("eexp").evalAsString() == "4"
    solver = h.registry[res["nodes"]["solver"]]
    assert solver.parm("groundactive").eval() == 1
    assert solver.parm("kerneloptions").eval() == " "
    assert "collider" not in res["nodes"]
    _parm_names_ok(res)


def test_mpm_recipe_refuses_non_sop_parent():
    h = CatalogHou()
    with pytest.raises(R.RecipeError):
        R.mpm_sand_pile(h.obj, hou_module=h)


def test_cache_sim_versioned_builds_a_versioned_file_cache_and_rewires(fh):
    h, geo = fh
    res = R.mpm_sand_pile(geo, hou_module=h)
    sim = h.registry[res["sim_node"]]
    consumer = geo.createNode("null", "consumer")
    consumer.setInput(0, sim)
    c = R.cache_sim_versioned(sim, name="sand_cache", frame_range=(1, 12), hou_module=h)
    cache = h.registry[c["cache_node"]]
    assert c["types"]["cache"] == "filecache::2.0"
    assert "version" not in c                   # cache_control plans it at write time
    assert not any(r["parm"] == "version" for r in c["parms"])
    assert cache.parm("enableversion").eval() == 1
    assert cache.parm("filemethod").evalAsString() == "constructed"
    assert cache.parm("trange").evalAsString() == "normal"
    assert cache.parm("missingframe").evalAsString() == "error"
    assert cache.parm("filetype").evalAsString() == ".bgeo.sc"
    assert cache.parm("cachesim").eval() == 1 and cache.parm("initsim").eval() == 1
    assert [p.eval() for p in cache.parmTuple("f").parms] == [1.0, 12.0, 1.0]
    assert consumer.inputs()[0] is cache and cache.inputs()[0] is sim
    assert c["rewired"] == [consumer.path()]
    _parm_names_ok(c)


def test_cache_sim_versioned_node_is_one_cache_control_accepts(fh):
    """The recipe's cache is a node the one write path (cache_job) will take."""
    from synapse.sims import cache_job as J
    h, geo = fh
    res = R.mpm_sand_pile(geo, hou_module=h)
    c = R.cache_sim_versioned(h.registry[res["sim_node"]], name="c", hou_module=h)
    assert J.is_file_cache(h.registry[c["cache_node"]])


def test_recipes_hold_no_second_write_path():
    """Writes go through cache_control only: no Save to Disk press, no cook, no save."""
    src = (REPO / "python" / "synapse" / "sims" / "h22_recipes.py").read_text(encoding="utf-8")
    for banned in ("pressButton", "cookWorkItems", "hipFile", ".cook(", "bump_to_next"):
        assert banned not in src, banned


def test_menus_are_set_by_token_string(fh):
    h, geo = fh
    solver = geo.createNode("mpmsolver", "s")
    with pytest.raises(TypeError):
        solver.parm("moveoutsidecolliders").set(0)      # the fake refuses an int, as the rule does
    R.set_menu(solver, "moveoutsidecolliders", "pos")
    assert solver.parm("moveoutsidecolliders").evalAsString() == "pos"


def test_wedge_sim_cache_builds_against_h22_catalogue(fh):
    h, geo = fh
    res = R.mpm_sand_pile(geo, hou_module=h)
    sim = h.registry[res["sim_node"]]
    c = R.cache_sim_versioned(sim, name="sand_wedge_cache", hou_module=h)
    cache = h.registry[c["cache_node"]]
    sim_parm = h.registry[res["nodes"]["source"]].parm("sandfrictionangle").path()
    listing = {"/fakehip/geo": ["scene.sand_wedge_cache.w0", "unrelated"],
               "/fakehip/geo/scene.sand_wedge_cache.w0": ["v1", "v2"]}
    w = R.wedge_sim_cache(geo, cache, sim_parm=sim_parm, values=[20, 45, 60],
                          frame_range=(1, 8), listdir=lambda p: listing.get(p, []),
                          hou_module=h)
    assert w["version"] == 3
    assert cache.parm("basename").unexpandedString() == "$HIPNAME.$OS.w`@wedgeindex`"
    assert cache.parm("hardenbasename").eval() == 0
    wedge = h.registry[w["nodes"]["wedge"]]
    assert wedge.parm("wedgecount").eval() == 3
    assert wedge.parm("wedgetype1").evalAsString() == "2"          # Value List
    assert wedge.parm("valuetype1").evalAsString() == "1"          # Parameter Value
    assert wedge.parm("channel1").eval() == sim_parm
    assert [wedge.parm(f"floatvalue1_{j}").eval() for j in (1, 2, 3)] == [20.0, 45.0, 60.0]
    fetch = h.registry[w["nodes"]["ropfetch"]]
    assert fetch.parm("batchall").eval() == 1
    assert fetch.parm("framegeneration").evalAsString() == "1"
    assert [p.eval() for p in fetch.parmTuple("range").parms] == [1.0, 8.0, 1.0]   # keys cleared
    assert fetch.parm("roppath").eval() == cache.path()
    assert fetch.inputs()[0] is wedge
    sched = h.registry[w["nodes"]["scheduler"]]
    assert sched.parm("maxprocsmenu").evalAsString() == "1"
    assert h.registry[w["nodes"]["topnet"]].parm("topscheduler").eval() == sched.path()
    assert w["types"]["topnet"] == "topnet"
    _parm_names_ok(w)


def test_wedge_sim_cache_refusals(fh):
    h, geo = fh
    res = R.mpm_sand_pile(geo, hou_module=h)
    sim = h.registry[res["sim_node"]]
    c = R.cache_sim_versioned(sim, name="cw", hou_module=h)
    cache = h.registry[c["cache_node"]]
    good = h.registry[res["nodes"]["source"]].parm("sandfrictionangle").path()
    with pytest.raises(R.ParmMissingError):
        R.wedge_sim_cache(geo, cache, sim_parm=good + "_nope", values=[1.0], hou_module=h)
    with pytest.raises(R.RecipeError):
        R.wedge_sim_cache(geo, cache, sim_parm=good, values=[], hou_module=h)
    cache.parm("cachesim").set(0)
    with pytest.raises(R.RecipeError):
        R.wedge_sim_cache(geo, cache, sim_parm=good, values=[1.0], hou_module=h)
    with pytest.raises(R.RecipeError):
        R.wedge_sim_cache(geo, sim, sim_parm=good, values=[1.0], hou_module=h)


def test_set_parm_and_set_menu_raise_instead_of_skipping(fh):
    h, geo = fh
    solver = geo.createNode("mpmsolver", "s")
    log = []
    with pytest.raises(R.ParmMissingError):
        R.set_parm(solver, "no_such_parm", 1, log)
    with pytest.raises(R.ParmMissingError, match="tuple"):
        R.set_parm(solver, "gravity", 1.0, log)                 # 3-tuple given a scalar
    with pytest.raises(R.ParmMissingError, match="components"):
        R.set_parm(solver, "gravity", [0.0, -9.8], log)         # wrong count
    with pytest.raises(R.MenuTokenError):
        R.set_menu(solver, "moveoutsidecolliders", "sideways", log)
    with pytest.raises(R.ParmMissingError):
        R.set_menu(solver, "no_menu", "x", log)
    assert log == []                                            # nothing recorded on failure
    R.set_parm(solver, "gravity", [0.0, -1.0, 0.0], log)
    R.set_menu(solver, "moveoutsidecolliders", "pos", log)
    assert solver.parm("moveoutsidecolliders").evalAsString() == "pos"
    assert log == [{"node": solver.path(), "parm": "gravity", "value": [0.0, -1.0, 0.0]},
                   {"node": solver.path(), "parm": "moveoutsidecolliders", "value": "pos"}]


def test_expected_parms_exist_in_h22_catalogue():
    """Every parm a recipe writes exists on 22.0.508 (multiparm '#' names expanded)."""
    cats = {"Sop": _catalog("Sop"), "Top": _catalog("Top"), "Object": _catalog("Object")}
    for category, base in R.RECIPE_TYPES:
        tname = R.pick_highest_type(cats[category].keys(), base)
        assert tname, f"{category}/{base} not in the catalogue"
        names = [p["name"] for p in cats[category][tname]["parms"]]
        for want in R.EXPECTED_PARMS.get(base, ()):
            ok = want in names or any(
                re.fullmatch(re.escape(n).replace("\\#", r"\d+"), want) for n in names if "#" in n)
            assert ok, f"{tname}.{want} missing from the 22.0.508 catalogue"


def test_probe_targets_are_well_formed():
    kinds = {"menu", "preset_apply", "bare_name", "filecache_layout", "wedgeindex_eval",
             "topnet_children", "ocl_device", "cook"}
    for key, spec in R.PROBE_TARGETS.items():
        assert spec["kind"] in kinds, key
        assert spec["question"] and spec["recipe_use"], key
        if spec["kind"] in ("menu", "preset_apply"):
            assert {"category", "type", "parm"} <= set(spec), key


# =========================================================================== QC maths

def _flat(pts):
    return [c for p in pts for c in p]


def test_vectors_and_bbox():
    pts = Q.vectors_from_flat([0, 0, 0, 1, 2, 3, -1, 5, 0.5])
    assert pts == [(0, 0, 0), (1, 2, 3), (-1, 5, 0.5)]
    assert Q.bbox(pts) == ([-1, 0, 0], [1, 5, 3])
    assert Q.bbox([]) is None
    assert Q.bbox([(math.nan, 0, 0), (1, 1, 1)]) == ([1, 1, 1], [1, 1, 1])
    with pytest.raises(ValueError):
        Q.vectors_from_flat([1, 2])


def test_point_count_and_finite():
    assert Q.check_point_count(10)["ok"] and not Q.check_point_count(0)["ok"]
    assert Q.check_finite("P", [0.0, 1.0])["ok"]
    assert not Q.check_finite("P", [0.0, math.nan])["ok"]
    assert not Q.check_finite("v", [math.inf])["ok"]
    assert Q.non_finite_count([1, math.nan, -math.inf]) == 2


def test_bounds_floor_speed():
    pts = [(0, 0.1, 0), (0.5, 1.0, -0.5)]
    assert Q.check_bounds_within(pts, (-1, 0, -1), (1, 2, 1))["ok"]
    assert not Q.check_bounds_within(pts, (-1, 0.2, -1), (1, 2, 1))["ok"]
    assert not Q.check_bounds_within([], (-1, -1, -1), (1, 1, 1))["ok"]
    assert Q.check_floor(pts, 0.0)["ok"] and not Q.check_floor(pts, 0.2)["ok"]
    assert Q.check_max_speed([(3, 4, 0)], 5.1)["ok"]
    assert not Q.check_max_speed([(3, 4, 0)], 5.0)["ok"]
    assert not Q.check_max_speed([(math.nan, 0, 0)], 1e9)["ok"]
    assert Q.max_magnitude([]) == 0.0


def test_attributes_and_stuck():
    assert Q.check_attributes_present(["P", "v", "id", "Jp"], ["P", "v", "id"])["ok"]
    r = Q.check_attributes_present(["P"], ["P", "v"])
    assert not r["ok"] and "'v'" in r["detail"]
    a = [(0, 0, 0), (1, 1, 1)]
    assert not Q.check_not_stuck(a, list(a))["ok"]
    assert Q.check_not_stuck(a, [(0, -0.1, 0), (1, 1, 1)])["ok"]
    assert Q.check_not_stuck(a, a[:1])["ok"]                   # count changed: not stuck
    assert not Q.check_not_stuck([], [])["ok"]
    with pytest.raises(ValueError):
        Q.max_displacement(a, a[:1])


def test_frame_tokens_and_disk():
    assert Q.expand_frame_tokens("a.$F4.bgeo.sc", 7) == "a.0007.bgeo.sc"
    assert Q.expand_frame_tokens("a.${F3}.$F.x", 12) == "a.012.12.x"
    paths = Q.frame_paths("c.$F4.bgeo.sc", [1, 2, 3])
    assert paths == {1: "c.0001.bgeo.sc", 2: "c.0002.bgeo.sc", 3: "c.0003.bgeo.sc"}
    sizes = {"c.0001.bgeo.sc": 10, "c.0002.bgeo.sc": 0}
    exists = lambda p: p in sizes  # noqa: E731
    size = lambda p: sizes[p]  # noqa: E731
    assert Q.missing_frames(paths, exists, size) == [2, 3]
    r = Q.check_frames_on_disk(paths, exists, size)
    assert not r["ok"] and "1/3" in r["detail"]
    assert Q.check_frames_on_disk({1: "c.0001.bgeo.sc"}, exists, size)["ok"]
    assert not Q.check_frames_on_disk({}, exists, size)["ok"]


def test_frames_on_disk_real_files(tmp_path):
    for f in (1, 2):
        (tmp_path / f"c.{f:04d}.bgeo.sc").write_bytes(b"x")
    (tmp_path / "c.0003.bgeo.sc").write_bytes(b"")
    paths = Q.frame_paths(str(tmp_path / "c.$F4.bgeo.sc"), [1, 2, 3, 4])
    assert Q.missing_frames(paths) == [3, 4]


def test_unique_paths_and_budget():
    assert Q.check_unique_paths(["a", "b"])["ok"]
    assert not Q.check_unique_paths(["a", "a"])["ok"]
    assert not Q.check_unique_paths([])["ok"]
    assert Q.check_within_budget(1.0, 2.0)["ok"] and not Q.check_within_budget(3.0, 2.0)["ok"]


def test_run_frame_qc_end_to_end():
    limits = {"box_min": [-1, -0.1, -1], "box_max": [1, 2, 1], "floor_y": -0.08,
              "max_speed": 20.0, "required_point_attribs": ["P", "v", "id"]}
    good = {"npoints": 2, "P": _flat([(0, 0.5, 0), (0.1, 0.0, 0)]),
            "v": _flat([(0, -1, 0), (0, 0, 0)]), "point_attribs": ["P", "v", "id"]}
    checks = Q.run_frame_qc(good, limits)
    assert Q.all_ok(checks) and not Q.failed(checks)
    bad = dict(good, P=_flat([(0, math.nan, 0), (0, -5, 0)]), v=_flat([(0, -99, 0), (0, 0, 0)]),
               point_attribs=["P"])
    names = {c["check"] for c in Q.failed(Q.run_frame_qc(bad, limits))}
    assert {"finite_P", "bounds_within", "above_floor", "max_speed",
            "point_attributes"} <= names
    assert not Q.all_ok([])


class _A:
    def __init__(self, n):
        self._n = n

    def name(self):
        return self._n


class _Geo:
    def __init__(self, p, v=None, detail=None):
        self._p, self._v, self._d = p, v, detail or {}

    def pointAttribs(self):
        return [_A("P")] + ([_A("v")] if self._v is not None else [])

    def globalAttribs(self):
        return [_A(k) for k in self._d]

    def pointFloatAttribValues(self, n):
        return tuple(self._p if n == "P" else self._v)

    def attribValue(self, n):
        return self._d[n]


def test_geometry_sample_duck_typed():
    s = Q.geometry_sample(_Geo([0, 1, 2, 3, 4, 5], [0, 0, 0, 1, 1, 1], {"substepcount": 7}))
    assert s["npoints"] == 2 and s["v"] == [0, 0, 0, 1, 1, 1]
    assert s["detail"] == {"substepcount": 7} and s["point_attribs"] == ["P", "v"]
    assert "v" not in Q.geometry_sample(_Geo([0, 0, 0]))


# =========================================================================== receipts

def test_redaction_and_absolute_path_detection():
    roots = {"<WORK>": r"C:\Users\someone\AppData\Local\Temp\synapse_sims_x\cook\work",
             "<HOME>": r"C:\Users\someone", "<SHORT>": "C:"}
    doc = {"a": r"C:\Users\someone\AppData\Local\Temp\synapse_sims_x\cook\work\geo\c.0001.bgeo.sc",
           "b": "c:/users/someone/AppData/Local/Temp/synapse_sims_x/cook/work/x",
           "c": r"C:\Users\someone\Documents\file.hip", "d": "$HIP/geo/$OS", "e": "C: drive"}
    red = RC.redact(doc, roots)
    assert red["a"] == r"<WORK>\geo\c.0001.bgeo.sc"
    assert red["b"] == "<WORK>/x"
    assert red["c"] == r"<HOME>\Documents\file.hip"
    assert red["d"] == "$HIP/geo/$OS" and red["e"] == "C: drive"   # short root ignored
    assert RC.find_absolute_paths(red) == []
    assert RC.find_absolute_paths({"k": "D:/elsewhere/x", "l": ["/home/u/x"]}) == [
        "D:/elsewhere/x", "/home/u/x"]
    assert RC.find_absolute_paths("https://example.invalid/a $HIP/x <TMP>/y") == []
    assert RC.scrub_absolute_paths("see D:\\x\\y now") == "see <REDACTED_PATH> now"


def test_finalize_digest_status_and_hygiene():
    ok = RC.AssayItem(1, "one").passed("C:\\Users\\someone\\x")
    doc = {"schema": "s", "exit_status": "fail", "items": [ok.to_dict()]}
    hyg = RC.AssayItem(2, "hygiene")
    out = RC.finalize(doc, {"<HOME>": "C:\\Users\\someone"}, hyg)
    assert out["items"][0]["detail"] == "<HOME>\\x"
    assert out["items"][1]["status"] == "pass" and out["exit_status"] == "pass"
    assert out["blake2b"] == RC.items_digest(out["items"])
    doc2 = {"schema": "s", "exit_status": "fail",
            "items": [RC.AssayItem(1, "one").passed("E:\\leak\\x").to_dict()]}
    out2 = RC.finalize(doc2, {}, RC.AssayItem(2, "hygiene"))
    assert out2["items"][1]["status"] == "fail" and out2["exit_status"] == "fail"
    assert "<REDACTED_PATH>" in out2["items"][0]["detail"]
    nr = RC.finalize({"exit_status": "not_run", "items": []}, {})
    assert nr["exit_status"] == "not_run"
    assert RC.exit_status([]) == "fail"
    assert RC.exit_status([{"status": "not_run"}]) == "fail"
    assert RC.exit_status([{"status": "pass"}], hou_available=False) == "not_run"


def test_sanitize_command_and_is_under():
    cmd = RC.sanitize_command([r"C:\H22\bin\hython.exe", "tests/assay_h22_sims_cook.py",
                               "--tmp", r"C:\Temp\x\cook", "--frames", "24"])
    assert cmd == "hython.exe assay_h22_sims_cook.py --tmp cook --frames 24"
    assert RC.is_under("/tmp/a/b", "/tmp/a") and RC.is_under("/tmp/a", "/tmp/a/")
    assert not RC.is_under("/tmp/ab", "/tmp/a") and not RC.is_under("/x", "")


# =========================================================================== packaging

def test_sims_package_imports_without_hou():
    code = ("import sys; import synapse.sims.h22_recipes, synapse.sims.qc, "
            "synapse.sims.receipt; print('hou' in sys.modules)")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       cwd=str(REPO), env=dict(os.environ, PYTHONPATH=str(REPO / "python")),
                       timeout=120)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip().splitlines()[-1] == "False"


@pytest.mark.parametrize("script", ["assay_h22_sims_probe.py", "assay_h22_sims_cook.py"])
def test_assays_report_not_run_without_hou(tmp_path, script):
    """Outside hython the assays must say not_run (never pass) and leak no path."""
    out = tmp_path / "receipt.json"
    r = subprocess.run([sys.executable, str(REPO / "tests" / script), "--out", str(out)],
                       capture_output=True, text=True, cwd=str(tmp_path), timeout=120)
    assert r.returncode == 1, r.stdout + r.stderr
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["exit_status"] == "not_run" and doc["items"] == []
    assert doc["blake2b"] == RC.items_digest([])
    assert RC.find_absolute_paths(doc) == []
    assert str(tmp_path) not in out.read_text(encoding="utf-8")


def test_assays_are_not_collected_by_pytest():
    for name in ("assay_h22_sims_probe.py", "assay_h22_sims_cook.py"):
        assert (REPO / "tests" / name).is_file()
        assert not name.startswith("test_")
