"""A reply that names a menu entry the node isn't on gets a line saying so."""
import pytest

from synapse.panel.menu_claims import wrong

KIND = [("prim", "Primitive"), ("poly", "Polygon"), ("mesh", "Mesh"), ("polysoup", "Polygon Soup")]
AXIS = [("x", "X Axis"), ("y", "Y Axis"), ("z", "Z Axis")]
PLANE = [("xy", "XY Plane"), ("yz", "YZ Plane"), ("zx", "ZX Plane")]


def tube(name, held="prim"):
    return [{"node": "/obj/prop/" + name, "label": "Primitive Type", "entries": KIND, "held": held},
            {"node": "/obj/prop/" + name, "label": "Orientation", "entries": AXIS, "held": "y"}]


BACKDROP = {"node": "/obj/set/backdrop", "label": "Orientation", "entries": PLANE, "held": "yz"}
SCENE = [*tube("cap"), *tube("collar"), BACKDROP]


@pytest.mark.parametrize("reply, lines", [
    ("The cap and collar are tubes, polygon type, with 48 columns.", 2),
    ("- **cap**: Primitive Type is Polygon", 1),
    ("The backdrop is a grid in the XY plane, 10 by 6.", 1),
    ("I added a grid on the XY plane behind it.", 1),          # only one node has planes
])
def test_a_wrong_entry_is_named(reply, lines):
    found = wrong(reply, SCENE)
    assert len(found) == lines and all(" is " in f and ", not " in f for f in found)


def test_the_line_says_what_the_scene_has():
    assert wrong("The backdrop lies in the XY plane.", SCENE) == [
        "Orientation on /obj/set/backdrop is YZ Plane, not XY Plane"]


@pytest.mark.parametrize("reply", [
    "The backdrop is a grid in the YZ plane.",
    "The cap is primitive type.",
    "The cap turns around the X axis.",
    "The cap is a polygon with 48 columns.",                     # not about the menu
    "I added two tubes, polygon type.",                          # which node isn't said
    "Should the backdrop be in the XY plane?",
    "The backdrop is not in the XY plane.",
    "The backdrop could go in the XY plane.",
    "I moved the backdrop from the XY plane.",
    "",
])
def test_a_true_or_unclear_sentence_is_left_alone(reply):
    assert wrong(reply, SCENE) == []


def test_the_longer_name_wins():
    assert wrong("The cap is polygon soup type.", tube("cap", "polysoup")) == []
    assert wrong("The cap is polygon soup type.", tube("cap", "poly")) == [
        "Primitive Type on /obj/prop/cap is Polygon, not Polygon Soup"]


def test_a_sentence_about_one_kind_of_node_is_not_held_against_another():
    # 5.109: "The sphere is polygon type." got a line about the tube.
    ball = [("poly", "Polygon"), ("prim", "Primitive"), ("bez", "Bezier")]
    scene = [*tube("tube1"), {"node": "/obj/prop/sphere1", "label": "Primitive Type", "entries": ball, "held": "poly"}]
    assert wrong("The sphere is polygon type.", scene) == []
    assert wrong("It is polygon type.", scene) == []
    assert len(wrong("The tube is polygon type.", scene)) == 1
    assert len(wrong("The sphere is bezier type.", scene)) == 1
