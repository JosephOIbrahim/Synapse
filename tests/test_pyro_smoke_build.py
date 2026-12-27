"""One object or SOP into smoke: what is refused, built and said.

The stand-in Houdini is the cloth tests': node types, parameters and menus come from the 22.0.508
list, and it holds real points and faces. It proves the names and the flow, and nothing about how the
smoke behaves: no solver runs here. scripts/pyro_probe.py measures that in Houdini.
"""
import json
import math
from types import SimpleNamespace

import pytest

from synapse.sims import cache_job, cloth, h22_recipes, pyro
from test_sims_h22 import FakeParm
from test_vellum_cloth_build import Geo, Hou, Matrix, box, names, sheet, value


@pytest.fixture
def hou(monkeypatch):
    monkeypatch.setattr(FakeParm, "setExpression", lambda self, text, language: setattr(self, "says", text), raising=False)
    monkeypatch.setattr(Hou, "exprLanguage", SimpleNamespace(Hscript="hscript"), raising=False)
    return Hou()


def notes(hou, made):
    return json.loads(hou.node(made["home"]).userData("synapse_smoke"))


def refused(hou, path):
    before = len(hou.obj.children())
    with pytest.raises(pyro.SmokeRefusal) as err:
        pyro.make(hou, path)
    assert len(hou.obj.children()) == before and not hou.steps, "a refusal builds nothing"
    said = str(err.value)
    assert "—" not in said and said.endswith(".") and "cloth" not in said
    return said


def test_an_object_becomes_the_designs_chain_in_one_undo_step(hou):
    crate = hou.add("crate", box(2.0, (0., 1., 0.)))
    made = pyro.make(hou, "/obj/crate")
    assert made["home"] == "/obj/crate_smoke" and made["source"] == "/obj/crate/OUT" and len(hou.steps) == 1
    chain, node = [], hou.node(made["look"])
    while node is not None:
        chain.append(node.type().name())
        node = node.inputs()[0] if node.inputs() else None
    assert chain[::-1] == ["object_merge", "pyrosource", "attribnoise::2.0", "volumerasterizeattributes", "pyrosolver",
                           "filecache::2.0", "pyrobakevolume"]
    assert len(names(hou, made)) == 7, "nothing extra"
    merge = made["home"] + "/smoke_source"
    assert value(hou, merge, "objpath1") == "/obj/crate/OUT" and value(hou, merge, "xformtype") == "local"
    assert hou.node(made["look"]).display and hou.node(made["home"]).display and not made["hidden"]
    assert crate.display and made["hid_source"] is False, "the smoke comes off it, so it stays on show"
    assert cache_job.is_file_cache(hou.node(made["cache"]))
    assert made["frames"] == [1, 72] and value(hou, made["cache"], "f") == [1.0, 72.0, 1.0] and made["source_until"] == 48
    assert set(made) == {"home", "source", "points", "rasterize", "solver", "cache", "look", "frames", "source_until", "voxel",
                         "box", "floor", "notes", "hidden", "hid_source", "check"}


def test_one_size_goes_everywhere_and_every_source_entry_is_set(hou):
    hou.add("crate", box(2.0, (0., 1., 0.)))
    made = pyro.make(hou, "/obj/crate")
    assert made["voxel"] == pytest.approx(0.1)
    for role, name in (("points", "particlesep"), ("rasterize", "voxelsize"), ("solver", "divsize")):
        assert value(hou, made[role], name) == made["voxel"]
    assert value(hou, made["points"], "mode") == "0" and value(hou, made["points"], "attributes") == 2
    assert [value(hou, made["points"], f"attribute{n}") for n in (1, 2)] == ["density", "temperature"]
    solver = hou.node(made["solver"])
    want = {"numsources": 2, "numfields": 3, "solver": "sparse", "buoyancylift": 0.2, "dissipation": 0.05, "tempcooling": 0.5,
            "enable_turbulence": 1, "turbulence": 0.25, "turbulence_influencefield": "density", "dissipation_doclamp": 1, "startframe": 1}
    assert {k: value(hou, solver.path(), k) for k in want} == want
    for n, name in ((1, "density"), (2, "temperature")):
        got = {k: value(hou, solver.path(), f"source_{k}{n}") for k in ("volume", "vfield", "voperator", "rank", "vnormalize")}
        assert got == {"volume": name, "vfield": name, "voperator": "max", "rank": "scalar", "vnormalize": 0}
        assert solver.parm(f"source_activate{n}").says == "$F < 49"
    assert [value(hou, solver.path(), f"export_fieldname{n}") for n in (1, 2, 3)] == ["density", "temperature", "vel"]


def test_overlapping_points_dont_add_up_and_small_smoke_gets_more_padding(hou):
    hou.add("crate", box(2.0, (0., 1., 0.)))
    hou.add("kettle", box(0.25, (0., 0.125, 0.)))
    crate, kettle = pyro.make(hou, "/obj/crate"), pyro.make(hou, "/obj/kettle")
    assert value(hou, crate["rasterize"], "normalize") == 1
    room = [value(hou, made["solver"], "resize_padding") / made["voxel"] for made in (crate, kettle)]
    assert 6 < room[0] < room[1], "in voxels"


@pytest.mark.parametrize("size, above", [(0.05, 1.2), (0.25, 4.0), (1.0, 8.0), (4.0, 24.0)])
def test_the_column_grows_with_how_far_smoke_climbs_at_that_size(hou, size, above):
    hou.add("crate", box(size, (0., size / 2, 0.)))
    low, high = pyro.make(hou, "/obj/crate")["box"]
    assert high[1] - size == pytest.approx(above)
    assert high[0] - size / 2 >= 1.5 * size - 1e-9 and high[0] - size / 2 >= 0.2 * above - 1e-9


@pytest.mark.parametrize("size, says", [
    (0.25, ("quick for its size", "one meter across, set Rise to 0.05.")), (4.0, ("slow for its size", "set Rise to 0.8.")),
    (200.0, ("set Rise to 40.", "unusual size")), (1.0, ())])
def test_the_reply_says_how_size_changes_the_look_and_what_brings_it_back(hou, size, says):
    hou.add("crate", box(size, (0., size / 2, 0.)))
    said = pyro.words(pyro.make(hou, "/obj/crate"))
    assert all(s in said for s in says) and ("Rise to" in said) == bool(says)


def test_heat_stays_between_0_and_1(hou):
    noise = names(hou, pyro.make(hou))["uneven_heat"].path()
    assert value(hou, noise, "attribtype") == "float" and value(hou, noise, "attribs") == "temperature"
    assert value(hou, noise, "operation") == "sub" and 0 < value(hou, noise, "amplitude") < 1 and value(hou, noise, "animated") == 1


def test_the_limit_box_holds_the_source_and_starts_at_the_floor(hou):
    hou.add("kettle", box(1.0, (0., 0.5, 0.))).place = Matrix(0.25, (3.0, 0.1, 0.0))
    made = pyro.make(hou, "/obj/kettle")
    low, high = made["box"]
    assert made["voxel"] == pytest.approx(0.0125) and made["floor"] == 0.0 and low[1] == 0.0
    assert low[0] < 2.875 and high[0] > 3.125 and high[1] == pytest.approx(0.35 + 8 * 0.5), "a small source needs a taller column"
    size, middle = value(hou, made["solver"], "maxsize"), value(hou, made["solver"], "t")
    assert [m - s / 2 for m, s in zip(middle, size)] == pytest.approx(low)
    assert [m + s / 2 for m, s in zip(middle, size)] == pytest.approx(high)
    assert value(hou, made["solver"], "clampsize") == 1 and value(hou, made["solver"], "closeystatus") == "below"
    hou.add("sunk", box(1.0))
    made = pyro.make(hou, "/obj/sunk")
    assert made["floor"] is None and made["box"][0][1] == -1.0 and value(hou, made["solver"], "closeystatus") == "open"


def test_what_the_check_reads_is_written_down(hou):
    hou.add("crate", box(2.0, (0., 1., 0.)))
    made = pyro.make(hou, "/obj/crate")
    about = notes(hou, made)
    assert set(about) == {"points", "rasterize", "solver", "cache", "look", "start", "until", "voxel", "size", "box", "floor", "source"}
    assert all(hou.node(made["home"] + "/" + about[k]).path() == made[k] for k in ("points", "rasterize", "solver", "cache", "look"))
    assert (about["start"], about["until"], about["size"], about["floor"]) == (1, 48, 2.0, 0.0)


@pytest.mark.parametrize("geo, said", [
    (Geo([], [], {}), "is empty"), (Geo([(0., 0., 0.)], [], {}), "no surface"), (box(kinds={"PackedGeometry": 2}), "Unpack"),
    (box(kinds={"VDB": 1}), "volume"), (box(kinds={"NURBSCurve": 1}), "curves"), (sheet(2, closed=False), "curves"),
    (box(size=0.0), "no size"), (Geo([(math.nan, 0., 0.)] * 3, [[0, 1, 2]]), "valid position"), (None, "can't read"),
])
def test_what_cannot_give_off_smoke(hou, geo, said):
    hou.add("thing", geo)
    text = refused(hou, "/obj/thing")
    assert said in text and "/obj/thing" in text


def test_a_source_that_is_too_heavy_is_refused_before_its_points_are_read(hou, monkeypatch):
    hou.add("crate", box())
    monkeypatch.setattr(pyro, "READ_LIMIT", 7)
    monkeypatch.setattr(Geo, "pointFloatAttribValues", None)
    assert "8 points, which is too heavy" in refused(hou, "/obj/crate")


def test_names_that_lead_nowhere_and_smoke_of_smoke(hou):
    assert "can't find a node at /obj/gone" in refused(hou, "/obj/gone")
    hou.obj.createNode("geo", "bare")
    assert "is empty" in refused(hou, "/obj/bare")
    hou.add("crate", box())
    made = pyro.make(hou, "/obj/crate")
    assert any("overlap" in n for n in pyro.make(hou, "/obj/crate")["notes"])
    hou.steps.clear()
    said = refused(hou, made["cache"])
    assert "already smoke" in said and "/obj/crate/OUT" in said


def test_what_is_said_about_the_source(hou):
    def said(name, geo, moving=False):
        hou.add(name, geo).shown.moving = moving
        return " ".join(pyro.make(hou, "/obj/" + name)["notes"])
    assert said("crate", box()) == ""
    assert "The source moves" in said("cart", box(), moving=True)
    rod = Geo([(x * 0.02, y, z * 0.02) for x, y, z in box().at], box().faces)
    assert "about 0 voxels across" in said("rod", rod)
    assert said("doorway", sheet(4, standing=True)) == "", "flat, but its shape shows"
    ball = box(kinds={"Sphere": 1})
    assert "polygon copy" in said("ball", ball) and "source_polygons" in {n.name() for n in hou.node("/obj/ball_smoke").children()}
    assert "150 m across" in said("hill", box(150.0))


def test_the_test_ring_needs_nothing_in_the_scene(hou):
    hou.span, hou.now = ("1001", "1240"), 1001.0
    made = pyro.make(hou)
    assert made["home"] == "/obj/smoke_test" and made["source"] == "" and made["frames"] == [1001, 1072] and made["source_until"] == 1048
    ring = names(hou, made)["ring"].path()
    (big, small), middle = value(hou, ring, "rad"), value(hou, ring, "t")
    assert 2 * (big + small) == pytest.approx(1.0) == pytest.approx(notes(hou, made)["size"]) and middle[1] == small, "it lies on the floor"
    assert value(hou, made["solver"], "startframe") == 1001 and hou.node(made["solver"]).parm("source_activate1").says == "$F < 1049"


def test_past_the_start_frame_nothing_is_shown(hou):
    hou.now = 50.0
    hou.add("crate", box())
    made = pyro.make(hou, "/obj/crate")
    assert made["hidden"] and hou.node(made["home"]).display is False and hou.node("/obj/crate").display
    assert "turn on the display flag of /obj/crate_smoke" in pyro.words(made)
    assert set(hou.frames_read) == {1}


@pytest.mark.parametrize("where", ["cache_sim_versioned", "place"])
def test_a_failed_build_leaves_the_scene_as_it_was(hou, monkeypatch, where):
    crate = hou.add("crate", box())

    def broken(*a, **k):
        raise h22_recipes.ParmMissingError("no such parm")
    monkeypatch.setattr(*((pyro, "place_node") if where == "place" else (h22_recipes, where)), broken)
    with pytest.raises(h22_recipes.ParmMissingError):
        pyro.make(hou, "/obj/crate")
    assert hou.obj.children() == [crate]


def test_find_keeps_smoke_and_cloth_apart(hou):
    hou.add("flag", sheet(40))
    cloth.make(hou, "/obj/flag")
    assert pyro.find(hou) is None
    made = pyro.make(hou, "/obj/flag")
    assert pyro.find(hou).path() == made["home"] == pyro.find(hou, made["solver"]).path()
    assert cloth.find(hou).path() == "/obj/flag_cloth"


def test_the_reply_is_plain_and_says_what_is_not_known(hou, monkeypatch):
    hou.add("crate", box(2.0, (0., 1., 0.)))
    made = pyro.make(hou, "/obj/crate")
    said = pyro.words(made)
    assert "/obj/crate/OUT now gives off smoke" in said and "stops after frame 48" in said and "until frame 72" in said
    assert "workstation it was measured on, the test ring took about 3 seconds" in said and "Nothing was simulated or written yet" in said
    assert "—" not in said and " - " not in said and not any(w in said.lower() for w in ("good", "perfect", "realistic"))
    monkeypatch.setattr(pyro, "SECONDS_PER_FRAME", 0.5)
    assert "about 36 seconds" in pyro.words(made) and "small ring" in pyro.words(pyro.make(hou))
    assert pyro.PROVEN_IN_HOUDINI is False
