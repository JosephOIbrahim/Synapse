"""One object or SOP on fire: what is built on the smoke's chain, what differs, and what is said.

The stand-in is the smoke tests'. It proves names and flow. scripts/fire_probe.py measures the fire.
"""
import pytest

from synapse.sims import fire, pyro
from test_pyro_smoke_build import hou  # noqa: F401 -- fixture
from test_vellum_cloth_build import box, names, value


def test_the_source_gives_off_flame_and_the_flame_makes_the_rest(hou):  # noqa: F811
    hou.add("crate", box(1.0, (0., .5, 0.)))
    made = fire.make(hou, "/obj/crate")
    assert made["home"] == "/obj/crate_fire" and made["check"] == "check the fire" and len(hou.steps) == 1
    solver = made["solver"]
    want = {"numsources": 1, "numfields": 4, "source_volume1": "burn", "source_vfield1": "flame", "source_voperator1": "max",
            "source_vnormalize1": 0, "addflamefield": 1, "flames_lifespan": 0.6, "temperature_doadd": 1, "temperature_mergemethod": "pull",
            "soot_doemit": 1, "soot_mergemethod": "max", "soot_amount": 1.0, "enable_shredding": 0,
            "enable_turbulence": 1, "turbulence": 0.5, "turbulence_swirlsize": 0.5, "temperature_pullstrength": 20.0, "buoyancylift": 0.4}
    assert {k: value(hou, solver, k) for k in want} == want
    assert [value(hou, solver, f"export_fieldname{n}") for n in (1, 2, 3, 4)] == ["density", "temperature", "vel", "flame"]
    assert hou.node(solver).parm("source_activate1").says == "$F < 49"
    assert value(hou, made["rasterize"], "attributes") == "density burn" and value(hou, made["rasterize"], "normalize") == 1
    assert [value(hou, made["points"], f"attribute{n}") for n in (1, 2)] == ["density", "burn"]
    noise = names(hou, made)["uneven_flame"].path()
    assert value(hou, noise, "attribs") == "burn" and value(hou, noise, "operation") == "sub" and value(hou, noise, "amplitude") < 1
    look = {k: value(hou, made["look"], k) for k in ("enablefire", "firek_volumename", "firecolor_volumename", "enablesmoke")}
    assert look == {"enablefire": 1, "firek_volumename": "flame", "firecolor_volumename": "flame", "enablesmoke": 1}


@pytest.mark.parametrize("size, seconds, says", [(0.25, 0.3, "flicker"), (1.0, 0.6, ""), (4.0, 1.2, "slowness")])
def test_the_lifespan_follows_the_size(hou, size, seconds, says):  # noqa: F811
    hou.add("crate", box(size, (0., size / 2, 0.)))
    made = fire.make(hou, "/obj/crate")
    assert value(hou, made["solver"], "flames_lifespan") == pytest.approx(seconds)
    said = fire.words(made)
    assert says in said and ("Flame Lifespan is set" in said) == bool(says) and "Rise" not in said


def test_the_reply_is_about_fire_and_gives_the_measured_time(hou):  # noqa: F811
    said = fire.words(fire.make(hou))
    assert said.startswith("Fire test: a small ring on the floor burns in /obj/fire_test, as one undo step.")
    assert "smoke" not in said.lower() and "\u2014" not in said and '"check the fire"' in said
    assert "isn't measured yet" not in said and "seconds" in said


def test_fire_and_smoke_are_not_sources_for_each_other(hou):  # noqa: F811
    hou.add("crate", box(1.0, (0., .5, 0.)))
    burning, smoking = fire.make(hou, "/obj/crate"), pyro.make(hou, "/obj/crate")
    for make, home, what in ((pyro.make, burning, "fire"), (fire.make, smoking, "smoke"), (fire.make, burning, "fire")):
        with pytest.raises(pyro.SmokeRefusal, match=f"already {what} that SYNAPSE made"):
            make(hou, home["points"])
    assert fire.find(hou).path() == burning["home"] and pyro.find(hou).path() == smoking["home"]
    assert not smoking["notes"], "a fire from the same source isn't a second smoke"


def test_a_refusal_speaks_of_fire(hou):  # noqa: F811
    hou.add("empty", box(1.0, (0., 0., 0.)))
    hou.add("rod", box(0.0, (0., 0., 0.)))
    with pytest.raises(pyro.SmokeRefusal) as err:
        fire.make(hou, "/obj/rod")
    assert "smoke" not in str(err.value).lower()
