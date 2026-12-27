"""Scene recipes: values, plans and tool text. Building them is test_scene_recipe_engine.py."""
from __future__ import annotations

import json
import math

import pytest

from synapse.scene_recipes import surface
from synapse.scene_recipes.appending import cannot_append
from synapse.scene_recipes.contract import NodeFact, PrimFact, Recipe, Refusal, SceneFacts
from synapse.scene_recipes.library import FOR_MODEL, RECIPES, get
from synapse.scene_recipes.values import validate


def facts(**changes):
    base = dict(parent="/stage", parent_exists=True, category="Lop", editable=True, display="/stage/ball",
                display_known=True, nodes=(NodeFact("/stage/ball", "sphere", display=True),),
                prims=(PrimFact("/world", "Xform"), PrimFact("/world/chair", "Mesh")),
                bounds=((-1, -1, -1), (1, 1, 1)), prim_bounds={"/world/chair": ((4, 0, 4), (6, 2, 6))},
                sources={"/obj/geo1": {"exists": True, "category": "Object", "has_geometry": True}}, up_axis="Y")
    return SceneFacts(**{**base, **changes})


NEEDED = {"one_light": {"role": "rim"}, "material": {"target": "/world/chair"}, "sop_import": {"source": "/obj/geo1"},
          "karma_settings": {"camera": "/cameras/a"},
          "scatter_copies": {"object": "/world/chair", "surface": "/floor"}}
WITH_CAMERA = facts().prims + (PrimFact("/cameras/a", "Camera"), PrimFact("/floor", "Mesh"))


def prepare(recipe_id, scene=None, **raw):
    values = validate(get(recipe_id), raw)
    assert not isinstance(values, Refusal), values
    return get(recipe_id).prepare(scene or facts(), values)


def spec(plan, name):
    return next(n for n in plan.nodes if n["id"] == name)


# values

@pytest.mark.parametrize("recipe_id, raw, name, expected", [
    ("camera", {"focal_length": "35"}, "focal_length", 35.0),
    ("karma_settings", {"resolution": "1280 x 720"}, "resolution", (1280, 720)),
    ("karma_settings", {"resolution": [1280, "720"]}, "resolution", (1280, 720)),
    ("karma_settings", {"engine": "XPU"}, "engine", "xpu"),
    ("material", {"target": "/a", "base_color": [1, "0.5", 0]}, "base_color", (1.0, 0.5, 0.0)),
    ("light_rig", {"rim": "true", "subject": ""}, "rim", True),
])
def test_harmless_model_shapes_are_accepted(recipe_id, raw, name, expected):
    assert validate(get(recipe_id), raw)[name] == expected


@pytest.mark.parametrize("recipe_id, raw", [
    ("camera", {"focal_length": True}), ("camera", {"focal_length": float("nan")}),
    ("camera", {"focal_length": "inf"}), ("camera", {"focal_length": 10 ** 400}),
    ("camera", {"focal_length": 0}), ("camera", {"focal_length": "ch('../a')"}),
    ("camera", {"name": "../cam"}), ("camera", {"name": "cam\n"}), ("camera", {"name": "`x`"}),
    ("camera", {"look_at": "/world/*"}), ("camera", {"look_at": "/world/../x"}),
    ("camera", {"look_at": "world"}), ("camera", {"look_at": "/"}), ("camera", {"look_at": "/a/"}),
    ("camera", {"look_at": ["/a"]}),
    ("sop_import", {"source": "/obj/../stage"}), ("sop_import", {"source": "/obj/`x`"}),
    ("sop_import", {"source": "/obj/$X"}), ("sop_import", {}), ("sop_import", {"source": None}),
    ("material", {"target": "/a", "base_color": "teal"}), ("material", {"target": "/a", "base_color": [255, 0, 0]}),
    ("material", {"target": "/a", "base_color": [True, 0, 0]}), ("material", {"target": "/a", "roughness": 1.1}),
    ("light_rig", {"rim": 1}), ("light_rig", {"key_intensity": 5}), ("light_rig", ["rim"]),
    ("karma_settings", {"engine": "gpu"}), ("karma_settings", {"resolution": "1920"}),
    ("karma_settings", {"resolution": [1920.5, 1080]}), ("karma_settings", {"resolution": [0, 1080]}),
])
def test_bad_values_are_refused(recipe_id, raw):
    assert isinstance(validate(get(recipe_id), raw), Refusal)


# where a recipe may build

@pytest.mark.parametrize("changes, code", [
    ({"parent_exists": False}, "scene.no_parent"), ({"category": "Object"}, "scene.not_lop"),
    ({"category": None}, "scene.unread"), ({"editable": False}, "scene.locked"),
    ({"editable": None}, "scene.unread"), ({"display_known": False}, "scene.unread"),
    ({"display": None}, "scene.no_display"), ({"display": "/stage/gone"}, "scene.unread"),
    ({"nodes": (NodeFact("/stage/ball", "usdrender_rop"),)}, "scene.display_rop"),
    ({"prims": None}, "scene.unread"),
])
@pytest.mark.parametrize("recipe_id", list(RECIPES))
def test_unsafe_or_unreadable_scenes_are_refused(recipe_id, changes, code):
    result = prepare(recipe_id, facts(**changes), **NEEDED.get(recipe_id, {}))
    assert isinstance(result, Refusal) and result.code == code


@pytest.mark.parametrize("recipe_id", list(RECIPES))
def test_every_plan_only_adds(recipe_id):
    assert isinstance(get(recipe_id), Recipe)
    plan = prepare(recipe_id, facts(prims=WITH_CAMERA), **NEEDED.get(recipe_id, {}))
    old = [n for n in plan.nodes if n.get("existing")]
    assert old == [{"id": "/stage/ball", "existing": True, "path": "/stage/ball"}]
    assert all(w["to"] != "/stage/ball" for w in plan.connections)
    assert {w["to"] for w in plan.connections} == {n["id"] for n in plan.nodes} - {"/stage/ball"}
    assert plan.display != "/stage/ball" and spec(plan, plan.display)["type"] != "usdrender_rop"
    kinds = {c.kind for c in plan.checks}
    assert {"node", "wire", "display", "no_errors", "kept", "parm"} <= kinds
    assert plan.still_open and None not in [plan.values[k] for k in NEEDED.get(recipe_id, {})]
    assert "\u2014" not in json.dumps([plan.still_open, plan.chosen, [c.says for c in plan.checks]],
                                      ensure_ascii=False)


# light rig and camera

def looks_at(parms):
    """Where -Z and +Y point after rotateX, then rotateY, then rotateZ, by USD's own matrices."""
    Gf = pytest.importorskip("pxr.Gf")
    m = Gf.Matrix4d(1.0)
    for axis, parm in (((1, 0, 0), "rx"), ((0, 1, 0), "ry"), ((0, 0, 1), "rz")):
        m *= Gf.Matrix4d().SetRotate(Gf.Rotation(Gf.Vec3d(*axis), parms[parm]))
    m *= Gf.Matrix4d().SetTranslate(Gf.Vec3d(*(parms["t" + a] for a in "xyz")))
    return m.TransformDir(Gf.Vec3d(0, 0, -1)), m.TransformDir(Gf.Vec3d(0, 1, 0))


@pytest.mark.parametrize("up", ["Y", "Z"])
@pytest.mark.parametrize("recipe_id, slot, names", [
    ("light_rig", "subject", ["key_light", "fill_light", "rim_light"]), ("camera", "look_at", ["camera"])])
def test_lights_and_camera_point_at_the_subject_and_are_level(up, recipe_id, slot, names):
    extra = {"rim": True} if recipe_id == "light_rig" else {}
    plan = prepare(recipe_id, facts(up_axis=up), **{slot: "/world/chair"}, **extra)
    seen = set()
    for name in names:
        p = spec(plan, name)["parms"]
        here = [p["t" + a] for a in "xyz"]
        to_centre = [c - h for c, h in zip((5, 1, 5), here)]
        length = math.hypot(*to_centre)
        forward, upward = looks_at(p)
        assert list(forward) == pytest.approx([v / length for v in to_centre], abs=1e-6)
        assert upward["XYZ".index(up)] > 0                      # not upside down
        side = [forward[1] * upward[2] - forward[2] * upward[1], forward[2] * upward[0] - forward[0] * upward[2],
                forward[0] * upward[1] - forward[1] * upward[0]]
        assert side["XYZ".index(up)] == pytest.approx(0, abs=1e-6)   # no roll
        assert here["XYZ".index(up)] > (1, 5)[up == "Z"]        # above the subject's centre
        seen.add(tuple(here))
    assert len(seen) == len(names)


def test_light_exposure_does_not_depend_on_scene_scale():
    def lights(scale):
        plan = prepare("light_rig", facts(bounds=((-scale,) * 3, (scale,) * 3)))
        p = spec(plan, "key_light")["parms"]
        distance = math.hypot(p["tx"], p["ty"], p["tz"])
        return distance, p["xn__inputswidth_zta"] / distance, p["xn__inputsexposure_vya"]
    small, large = lights(0.01), lights(1000.0)
    assert large[0] == pytest.approx(small[0] * 1e5)
    assert small[1:] == pytest.approx(large[1:])


@pytest.mark.parametrize("bounds", [None, ((1, 1, 1), (-1, -1, -1)), ((0, 0, 0), (0, 0, 0)),
                                    ((float("-inf"),) * 3, (float("inf"),) * 3)])
def test_unmeasured_stage_is_said_out_loud(bounds):
    rig = prepare("light_rig", facts(bounds=bounds))
    p = spec(rig, "key_light")["parms"]
    assert math.hypot(p["tx"], p["ty"], p["tz"]) == pytest.approx(3.0)
    assert any("not fitted" in line for line in rig.still_open)
    camera = prepare("camera", facts(bounds=bounds))
    assert "tx" not in spec(camera, "camera")["parms"]
    assert any("frames nothing" in line for line in camera.still_open)


@pytest.mark.parametrize("recipe_id, slot", [("light_rig", "subject"), ("camera", "look_at")])
def test_a_named_subject_that_is_missing_or_has_no_size_is_refused(recipe_id, slot):
    assert prepare(recipe_id, **{slot: "/world/lamp"}).code == "scene.no_prim"
    assert prepare(recipe_id, facts(prim_bounds={}), **{slot: "/world/chair"}).code == "scene.no_size"
    assert "/world/chair" in prepare(recipe_id, **{slot: "/World/Chair"}).next_step


def test_camera_fits_the_subject_in_both_directions():
    for focal in (18, 200):
        p = spec(prepare("camera", focal_length=focal), "camera")["parms"]
        distance = math.hypot(p["tx"], p["ty"], p["tz"])
        half = math.asin(math.sqrt(3) / distance)
        assert half < math.atan(p["horizontalAperture"] * 9 / 16 / 2 / p["focalLength"])
        assert 0 < p["clippingRange1"] < distance - math.sqrt(3) < distance + math.sqrt(3) < p["clippingRange2"]


def test_a_second_rig_is_refused_but_other_lights_are_only_mentioned():
    for name, kind in (("key_light1", "RectLight"), ("env_light", "DomeLight_1")):
        prims = facts().prims + (PrimFact("/lights/" + name, kind),)
        assert prepare("light_rig", facts(prims=prims)).code == "light_rig.exists"
    plan = prepare("light_rig", facts(prims=facts().prims + (PrimFact("/lights/sun", "DistantLight"),)))
    assert any("1 other light." in line for line in plan.still_open)


# names

def test_default_names_step_aside_and_given_names_are_refused():
    taken = facts(nodes=facts().nodes + (NodeFact("/stage/camera", "camera"), NodeFact("/stage/OUTPUT", "null")),
                  prims=facts().prims + (PrimFact("/cameras/camera1", "Camera"),
                                         PrimFact("/materials/oak", "Material")))
    assert prepare("camera", taken).display == "camera2"
    assert prepare("light_rig", taken).display == "OUTPUT1"
    assert prepare("camera", taken, name="camera").code == "scene.name_taken"
    assert prepare("camera", taken, name="camera1").code == "scene.name_taken"      # only the prim exists
    assert prepare("material", taken, target="/world/chair", name="oak").code == "scene.name_taken"


# karma, material, SOP import

def test_karma_asks_for_a_camera_unless_there_is_exactly_one():
    assert prepare("karma_settings").code == "karma.no_camera"
    two = facts(prims=WITH_CAMERA + (PrimFact("/cameras/b", "Camera"),))
    refusal = prepare("karma_settings", two)
    assert refusal.code == "karma.which_camera" and "/cameras/a, /cameras/b" in refusal.why
    assert prepare("karma_settings", two, camera="/world/chair").code == "karma.not_camera"
    plan = prepare("karma_settings", facts(prims=WITH_CAMERA))
    assert plan.values["camera"] == "/cameras/a" and any("/cameras/a" in line for line in plan.chosen)
    again = facts(prims=WITH_CAMERA + (PrimFact("/Render/rendersettings", "RenderSettings"),))
    assert prepare("karma_settings", again).code == "karma.exists"


def test_only_values_the_artist_left_out_are_listed_as_chosen():
    plan = prepare("karma_settings", facts(prims=WITH_CAMERA), camera="/cameras/a", engine="cpu",
                   resolution="1920x1080")
    assert plan.chosen == ()


def test_material_needs_geometry_at_or_under_the_target():
    prims = facts().prims + (PrimFact("/lights/key", "RectLight"), PrimFact("/worldly", "Xform"))
    assert prepare("material", facts(prims=prims), target="/lights/key").code == "material.no_geometry"
    assert prepare("material", facts(prims=prims), target="/worldly").code == "material.no_geometry"
    assert prepare("material", facts(prims=prims), target="/world").recipe == "material"


@pytest.mark.parametrize("source, code", [
    (None, "sop_import.unread"), ({"exists": None}, "sop_import.unread"), ({"exists": False}, "sop_import.no_source"),
    ({"exists": True, "category": "Lop"}, "sop_import.not_sop"),
    ({"exists": True, "category": "Object", "has_geometry": None}, "sop_import.not_sop"),
    ({"exists": True, "category": "Sop", "has_geometry": False}, "sop_import.empty")])
def test_sop_import_refuses_an_unusable_source(source, code):
    scene = facts(sources={} if source is None else {"/obj/geo1": source})
    assert prepare("sop_import", scene, source="/obj/geo1").code == code


def test_sop_import_names_its_prim_after_the_source_and_refuses_a_repeat():
    found = {"exists": True, "category": "Sop", "has_geometry": True}
    scene = facts(sources={"/obj/geo1/OUT": found, "/obj/geo1": found})
    assert prepare("sop_import", scene, source="/obj/geo1/OUT").values["prim_path"] == "/geo1"
    imported = facts(sources=scene.sources, prims=facts().prims + (PrimFact("/geo1", "Xform"),),
                     nodes=facts().nodes + (NodeFact("/stage/import_geo1", "sopimport"),))
    assert prepare("sop_import", imported, source="/obj/geo1").code == "sop_import.again"
    assert prepare("sop_import", imported, source="/obj/geo1", prim_path="/geo1").code == "sop_import.prim_taken"
    second = prepare("sop_import", imported, source="/obj/geo1", prim_path="/world/copy")
    assert second.display == "import_geo2"


def test_a_geometry_object_is_imported_by_the_sop_it_displays():
    row = {"exists": True, "category": "Sop", "has_geometry": True, "sop": "/obj/geo1/OUT"}
    plan = prepare("sop_import", facts(sources={"/obj/geo1": row}), source="/obj/geo1")
    assert spec(plan, "import_geo1")["parms"]["soppath"] == "/obj/geo1/OUT"
    assert any("/obj/geo1/OUT" in line for line in plan.chosen)


FLOOR = facts().prims + (PrimFact("/set", "Xform"), PrimFact("/set/floor", "Mesh"), PrimFact("/ball", "Sphere"),
                         PrimFact("/empty", "Xform"))


@pytest.mark.parametrize("raw, code", [
    ({"object": "/nope", "surface": "/set"}, "scene.no_prim"), ({"object": "/ball", "surface": "/nope"}, "scene.no_prim"),
    ({"object": "/set/floor", "surface": "/set"}, "scatter.same"), ({"object": "/set", "surface": "/set/floor"}, "scatter.same"),
    ({"object": "/ball", "surface": "/ball"}, "scatter.same"), ({"object": "/empty", "surface": "/set"}, "scatter.no_object"),
    ({"object": "/world/chair", "surface": "/ball"}, "scatter.no_mesh"),      # a USD sphere has no faces to land on
])
def test_scatter_refuses_what_it_cannot_copy_or_land_on(raw, code):
    assert prepare("scatter_copies", facts(prims=FLOOR), **raw).code == code


@pytest.mark.parametrize("up, menu", [("Y", 1), ("Z", 2)])
def test_scatter_leaves_the_original_alone_and_follows_the_stage_axis(up, menu):
    plan = prepare("scatter_copies", facts(prims=FLOOR, up_axis=up), object="/ball", surface="/set", count=12)
    node = plan.nodes[-2]
    assert node["parms"]["hideprotosourceprims"] == 0 and node["parms"]["upaxis"] == menu
    assert node["parms"]["scattertargetgeometry"] == "/set/**" and node["parms"]["orient"] == 1.0
    assert plan.chosen == () and "/ball stays" in plan.still_open[0]
    mesh = prepare("scatter_copies", facts(prims=FLOOR), object="/ball", surface="/set/floor", upright=True)
    node = mesh.nodes[-2]
    assert node["parms"]["scattertargetgeometry"] == "/set/floor" and node["parms"]["orient"] == 0.0
    assert mesh.chosen == ("200 copies",)
    assert prepare("scatter_copies", facts(prims=FLOOR, up_axis=None), object="/ball", surface="/set").code == "scene.unread"


@pytest.mark.parametrize("up, axis", [("Y", 1), ("Z", 2)])
def test_scatter_stands_its_copies_with_a_wrangle_on_its_own_instancer(up, axis):
    plan = prepare("scatter_copies", facts(prims=FLOOR, up_axis=up), object="/ball", surface="/set")
    node, stand = plan.nodes[-2:]
    assert (node["type"], stand["type"]) == ("scatterinstances", "attribwrangle") and plan.display == stand["id"]
    assert stand["parms"]["primpattern"] == node["parms"]["primpath"] + "/pointinstancer"
    code = stand["parms"]["snippet"]
    assert 'chs("../%s/protogroupprims0")' % node["name"] in code and "int u = %d;" % axis in code
    assert "%" not in code and code.count("{") == code.count("}") and code.count("(") == code.count(")")


def test_render_nodes_that_will_not_see_the_new_nodes_are_named():
    nodes = (NodeFact("/stage/up", "null"), NodeFact("/stage/ball", "sphere", ((0, "/stage/up", 0),), True),
             NodeFact("/stage/side", "null", ((0, "/stage/up", 0),)),
             NodeFact("/stage/beauty", "usdrender_rop", ((0, "/stage/side", 0),)),
             NodeFact("/stage/unrelated", "usdrender_rop"))
    lines = " ".join(prepare("camera", facts(nodes=nodes)).still_open)
    assert "beauty renders from before" in lines and "unrelated" not in lines


# tool text

@pytest.fixture(params=[None, 16384], ids=["full roster", "16k window"])
def build_tool(request):
    from synapse.panel.tool_bridge import get_anthropic_tools_for_worker
    from synapse.panel.worker_policy import fit_roster_to_window
    tools = fit_roster_to_window(get_anthropic_tools_for_worker(), request.param)
    return next(t for t in tools if t["name"] == surface.BUILD_TOOL)


def test_both_tool_shapes_offer_every_recipe_and_slot(build_tool):
    before = json.dumps(build_tool)
    wide, own = surface.extend_build_tool(build_tool), surface.recipe_tool_def()
    assert json.dumps(build_tool) == before
    assert surface.extend_build_tool(wide) == wide
    assert wide["input_schema"]["properties"]["recipe"]["enum"] == ["scatter_instances", *FOR_MODEL]
    assert own["input_schema"]["properties"]["recipe"]["enum"] == list(FOR_MODEL)
    for text in (wide["input_schema"]["properties"]["recipe_values"]["description"],
                 own["input_schema"]["properties"]["values"]["description"]):
        assert all(r.id in text and all(s.name in text for s in r.slots) for r in FOR_MODEL.values())
        assert "scatter_copies" not in text
    assert len(json.dumps(wide)) - len(before) < 1500 and len(json.dumps(own)) < 1700


@pytest.mark.parametrize("own_tool", [False, True])
def test_older_tools_point_to_the_recipe_once(build_tool, own_tool):
    older = [{"name": n, "description": "Old text."} for n in ("houdini_create_material", "synapse_light_by_role")]
    tools = [*older, build_tool]
    before = json.dumps(tools)
    once = surface.offer(tools, own_tool)
    assert json.dumps(tools) == before and surface.offer(once, own_tool) == once
    where = surface.RECIPE_TOOL if own_tool else surface.BUILD_TOOL
    for tool, recipe in zip(once, ("material", "light_rig")):
        assert tool["description"].startswith("Old text. ") and recipe in RECIPES
        assert tool["description"].endswith("use %s (recipe %s)." % (where, recipe))


@pytest.mark.parametrize("tool, call, expected", [
    (surface.BUILD_TOOL, {"nodes": [], "connections": []}, None),
    (surface.BUILD_TOOL, {"recipe": "scatter_instances", "dry_run": True}, None),
    ("houdini_create_node", {"recipe": "camera"}, None),
    (surface.BUILD_TOOL, {"recipe": "camera", "recipe_values": {"name": "a"}, "nodes": [], "dry_run": False,
                          "display_node": None, "_synapse_request_scope": "t"}, ("camera", {"name": "a"}, "/stage")),
    (surface.RECIPE_TOOL, {"recipe": "camera", "values": "{\"name\": \"a\"}", "parent": "/obj/lop"},
     ("camera", {"name": "a"}, "/obj/lop")),
])
def test_recipe_calls_are_recognised(tool, call, expected):
    assert surface.parse_call(tool, call) == expected


@pytest.mark.parametrize("extra", [
    {"nodes": [{"id": "a", "type": "null"}]}, {"connections": [{"from": "a", "to": "b"}]}, {"display_node": "a"},
    {"template": "lighting_rig"}, {"template_params": {"a": 1}}, {"dry_run": True}, {"relayout": True},
    {"parms": {"tx": 1}}, {"badge_check": 0}, {"parent": "/stage/../obj"}, {"parent": 3}, {"recipe": "nope"},
    {"recipe": ["camera"]}, {"recipe": None, "recipe_values": {"name": "a"}}, {"recipe_values": ["a"]},
    {"recipe_values": "name=a"}])
def test_side_doors_are_closed(extra):
    assert isinstance(surface.parse_call(surface.BUILD_TOOL, {"recipe": "camera", **extra}), Refusal)


def test_recipes_are_on_from_the_first_start_and_a_model_still_cannot_start_one(monkeypatch):
    monkeypatch.delenv(surface.ENV_VAR, raising=False)
    monkeypatch.delenv(surface.MODEL_ENV_VAR, raising=False)
    assert surface.enabled() and not surface.by_model()
    assert not surface.admitted({"recipe": "camera"})
    for value, on in (("", True), ("1", True), ("on", True), ("0", False), ("Off", False), ("false", False),
                      ("no", False)):
        monkeypatch.setenv(surface.ENV_VAR, value)
        assert surface.enabled() is on


def test_an_empty_network_is_built_without_an_anchor():
    empty = facts(display=None, nodes=(), prims=None, bounds=None, up_axis=None)
    assert cannot_append(empty) is None
    plan = prepare("light_rig", empty)
    assert not any(n.get("existing") for n in plan.nodes)
    assert not any("up axis" in line for line in plan.still_open)
