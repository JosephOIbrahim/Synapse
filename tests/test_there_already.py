"""A change to a thing the scene has goes to the model. A new one still gets its setup."""
import json
import pathlib

import pytest

from synapse.prompts import reader
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, PRIM, Known

DATA = pathlib.Path(__file__).resolve().parent / "data" / "prompts"
_PRIMS = {"/world/chair": "Mesh", "/world/table": "Mesh", "/world/floor": "Mesh", "/world/crate": "Mesh", "/world/creature": "Mesh",
          "/world/flag": "Mesh", "/world/ground": "Mesh", "/world/rocks": "PointInstancer", "/materials/red_paint": "Material",
          "/materials/brushed_steel": "Material", "/lights/key": "SphereLight", "/lights/fill": "RectLight", "/lights/rim": "RectLight",
          "/lights/dome": "DomeLight", "/cameras/shotcam": "Camera"}


def _known(prims, nodes=()):
    return tuple(Known(path, kind, PRIM) for path, kind in prims.items()) + tuple(Known(p, t, NODE) for p, t in nodes)


SCENE = World(_known(_PRIMS), network="/stage", cameras=("/cameras/shotcam",),
              lights=("/lights/key", "/lights/fill", "/lights/rim", "/lights/dome"),
              bound={"/world/chair": "/materials/red_paint", "/world/table": "/materials/brushed_steel"}, render_settings=True)
BARE = World(_known({p: t for p, t in _PRIMS.items() if t == "Mesh"}), network="/stage")


def _setup(line, world):
    got = reader.read(line, world)
    return got.action if got.route != reader.PASS and got.action in reader._SETUPS else None


@pytest.mark.parametrize("line, action", (
    ("make the chair blue", "material"),
    ("paint the chair green", "material"),
    ("chair blue pls", "material"),
    ("recolour the chair to blue", "material"),
    ("make the lights three point", "light_rig"),
    ("make the lighting a three point rig", "light_rig"),
    ("make the camera look at the table", "camera"),
    ("aim the camera at the chair, 50mm", "camera"),
    ("rocks on the ground should be 500", "scatter_copies"),
    ("scatter 200 more rocks on the ground", "scatter_copies"),
))
def test_a_change_goes_to_the_model_only_when_the_thing_is_there(line, action):
    assert _setup(line, SCENE) is None
    if "more" not in line and "rocks" not in line:
        assert _setup(line, BARE) == action         # nothing to change yet: the setup is still the answer


@pytest.mark.parametrize("line, action", (
    ("make the crate red", "material"),
    ("make a new gold material for the chair", "material"),
    ("add a three point rig", "light_rig"),
    ("set up lights for the chair", "light_rig"),
    ("add a camera looking at the chair", "camera"),
    ("stage only has the one cam. second one please, 100mm on the crate", "camera"),
    ("one flag on that table would look lonely. give me a crowd of 25 instead", "scatter_copies"),
    ("the table has no material on it. give it a white one, roughness 0.5", "material"),
    ("i want to see the crate through a 105. name that camera cam_product", "camera"),
    ("scatter 40 crates on the ground", "scatter_copies"),
))
def test_a_new_one_keeps_its_setup(line, action):
    assert _setup(line, SCENE) == action


def test_a_group_has_a_material_when_all_its_parts_do():
    prims = {"/world/chair": "Xform", "/world/chair/seat": "Mesh", "/world/chair/legs": "Mesh"}
    one = World(_known(prims), network="/stage", bound={"/world/chair/seat": "/m/a"})
    both = World(_known(prims), network="/stage", bound={"/world/chair/seat": "/m/a", "/world/chair/legs": "/m/b"})
    assert _setup("make the chair blue", one) == "material"
    assert _setup("make the chair blue", both) is None


def _rows(name):
    return [json.loads(row) for row in (DATA / name).read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("name", ("there_already_a.jsonl", "there_already_b.jsonl"))
def test_no_change_by_another_writer_opens_a_setup(name):
    assert [r["text"] for r in _rows(name) if r["kind"] == "change" and _setup(r["text"], SCENE)] == []


def test_the_new_things_by_another_writer_keep_their_cards():
    """The rest name a look no setup makes, such as "rusty", and went to the model before too."""
    kept = [r for r in _rows("there_already_b.jsonl") if r["kind"] == "new" and _setup(r["text"], SCENE)]
    assert len(kept) >= 33
