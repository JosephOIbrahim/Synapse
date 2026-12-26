"""Words about the job never become a name in the scene. A name the artist gives still does."""
import pytest

from synapse.prompts import reader, second
from synapse.prompts.world import World
from synapse.scene_recipes.names import PRIM, Known

WORLD = World(things=(Known("/world/car", "Mesh", PRIM), Known("/world/table", "Mesh", PRIM)))


@pytest.mark.parametrize("line", [
    "add a 35mm camera, this is acme_launch",
    "acme_launch: add a 35mm camera",
    "acme_launch job - make a red material on the car",
    "make a red material on the car, client name is Acme",
    "the brand is called Acme. make a red material on the car",
    "add a 35mm camera. the drink is called Acme",
    "add a 35mm camera for the spot named Acme",
    "add a 35mm camera, project name: Acme",
    "make an hda that scatters rocks, acme_launch",
    "make a 35mm camera for the guys at a place called Acme",
    "add a 35mm camera for a startup called Acme",
    "make a red material on the car for a fragrance called Acme",
])
def test_words_about_the_job_name_nothing(line):
    assert "name" not in reader.read(line, WORLD).values


@pytest.mark.parametrize("line, name", [
    ("add a 35mm camera called Hero", "Hero"),
    ("for the spot named Acme, make a camera called Hero", "Hero"),
    ("add a 35mm camera, it is called Hero", "Hero"),
    ("add a 35mm camera, cam_wide", "cam_wide"),
    ("add a 35mm camera for the table called cam_table", "cam_table"),
    ("make a red material on the table, table_red", "table_red"),
    ("make an hda, a bowl with a rim slider, bowl_maker", "bowl_maker"),
])
def test_a_name_for_the_work_is_kept_as_typed(line, name):
    assert reader.read(line, WORLD).values["name"] == name


def test_the_local_model_gives_no_name():
    answer = {"job": "camera", "thing": None, "place": None, "values": {"focal_length": 35, "name": "acme_launch"}}
    assert second.reading(answer, "a 35mm view please, acme_launch", WORLD).values == {"focal_length": 35.0}
