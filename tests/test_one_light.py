"""One plain light, made without the model: which lines ask for it, and where the light lands.

"Add a rim light" often came back from the local model as a rig, or with the key light changed.
The lines in data/prompts/one_light_lines.jsonl are by two writers who hadn't seen the code; COUNTS
holds what was heard when each set was counted for the first time, and what is heard now.
"""
import json
from pathlib import Path

import pytest

import scene_recipe_stand_in as stand_in
from synapse.prompts import one_light, reader as typed
from synapse.prompts.conversation import MODEL, RUN, Conversation
from synapse.prompts.world import World
from synapse.scene_recipes import engine
from synapse.scene_recipes.contract import BuildPlan, Refusal
from synapse.scene_recipes.library import FOR_MODEL, get
from synapse.scene_recipes.names import NODE, PRIM, Known
from synapse.scene_recipes.values import validate

STAGE = World(things=(Known("/world/vase", "Mesh", PRIM), Known("/world/table", "Mesh", PRIM), Known("/lights/key", "RectLight", PRIM),
                      Known("/cameras/cam", "Camera", PRIM), Known("/stage/key", "light", NODE), Known("/stage/vase", "cube", NODE)),
              lights=("/lights/key",), cameras=("/cameras/cam",), render_settings=True)


def heard(line, world=STAGE):
    got = typed.read(line, world)
    return dict(got.values) if got.action == "one_light" else None


LINES = [json.loads(line) for line in (Path(__file__).resolve().parent / "data/prompts/one_light_lines.jsonl").read_text(encoding="utf-8").splitlines()]
#: Of 36 plain lines a set. "fresh" was then read and used for repairs; "fresh2" was counted once, after those.
COUNTS = {"fresh": {"first": 15, "now": 33}, "fresh2": {"first": 31, "now": 31}}
PRIMS = {"vase": "/world/vase", "table": "/world/table"}


@pytest.mark.parametrize("writer", COUNTS)
def test_the_outside_lines_read_as_when_they_were_scored(writer):
    """No line that wants more gets a light, and none that is heard loses a part of what it asked for."""
    mine = [row for row in LINES if row["writer"] == writer]
    assert [row["line"] for row in mine if not row["plain"] and heard(row["line"])] == []
    got = [(row, heard(row["line"])) for row in mine if row["plain"]]
    for row, values in got:
        want = {"role": row["role"], "side": row["side"], "subject": PRIMS.get(row["about"]), "name": row["name"]}
        assert values is None or values == {slot: value for slot, value in want.items() if value}, row["line"]
    assert sum(values is not None for _row, values in got) >= COUNTS[writer]["now"]


@pytest.mark.parametrize("line, values", [
    ("add a rim light", {"role": "rim"}), ("add rim light", {"role": "rim"}), ("add a rim light please", {"role": "rim"}),
    ("can you add a rim light?", {"role": "rim"}), ("give me a key light", {"role": "key"}), ("add a fill light", {"role": "fill"}),
    ("put in a dome light", {"role": "dome"}), ("I need one more light", {"role": "light"}),
    ("Rim light", {"role": "rim"}), ("add a rim ligth", {"role": "rim"}), ("put a light up top", {"role": "top"}),
    ("Drop a backlight behind the vase", {"role": "rim", "subject": "/world/vase"}),
    ("throw in a light called Bounce_A", {"role": "light", "name": "Bounce_A"}),
    ("could we get a fill light on the right side of the frame?", {"role": "fill", "side": "right"}),
    ("the vase is getting lost in the background, can you add a rim light to it", {"role": "rim", "subject": "/world/vase"})])
def test_one_plain_light_is_heard_with_all_that_was_said(line, values):
    assert heard(line) == values


@pytest.mark.parametrize("line", [
    "add a warm rim light", "add a rim light at 5500k", "add a rim light dimmer than the key", "add a big soft fill light",     # a look
    "add a rim light and a camera", "add a rim light, then render", "add a rim light after the grade node", "add rim lights",   # more
    "make the rim light brighter", "make the key light a rim", "put the key light on the left", "use the key light",            # the one there
    "place the sun behind the vase", "add a rim light to the key", "fill light too",
    "should i add a rim light?", "do we need a rim light?", "what does a rim light do?", "i added a rim light",                 # no order
    "don't add a rim light", "add a rim light later", "the client wants a rim light", "the rim light", "add light",
    "add a rim light on the lamp", "add a rim light behind the vase and the table"])                                            # nothing by that name
def test_a_line_with_any_other_wish_goes_on_whole(line):
    assert heard(line) is None


def test_the_kind_alone_may_be_the_answer_to_the_models_question():
    assert Conversation().take("key light", STAGE).kind == RUN
    assert Conversation().take("key light", STAGE, model_asked=True).kind == MODEL
    assert Conversation().take("add a key light", STAGE, model_asked=True).kind == RUN


def test_the_model_is_not_offered_it():
    assert "one_light" not in FOR_MODEL
    assert not one_light.read("add a rim light", World(recipes=False))


# -- the light in the scene -------------------------------------------------------------------------------------------

@pytest.fixture()
def hou(monkeypatch):
    pytest.importorskip("pxr")
    hou = stand_in.scene()
    stand_in.install(monkeypatch, hou)
    for child in hou.node("/stage").children():
        child.destroy()
    hou._undo.clear()
    return hou


def chain(hou, *nodes, shown=None):
    before = None
    for kind, name, parms in nodes:
        node = hou.node("/stage").createNode(kind, name)
        for parm, value in parms.items():
            node.parm(parm).set(value)
        if before:
            node.setInput(0, before)
        before = node
    if before:
        hou.node("/stage/" + (shown or before.name())).setDisplayFlag(True)
    hou._undo.clear()


VASE, SETTINGS, OUT = ("cube", "vase", {}), ("karmarendersettings", "render", {}), ("null", "OUT", {})
KEY = ("light", "key", {"primpath": "/lights/key", "lighttype": "UsdLuxRectLight"})
CAM = ("camera", "cam", {"primpath": "/cameras/cam", "tx": 12.0})
SCENES = {
    "settings on display": ((VASE, KEY, SETTINGS), "key", "render"),
    "a null after the settings": ((VASE, KEY, SETTINGS, OUT), "key", "render"),
    "no settings": ((VASE, KEY), "key", None),
    "no light": ((VASE, SETTINGS), "vase", "render"),
    "empty": ((), None, None),
    "a camera from the side": ((VASE, CAM, KEY, SETTINGS), "key", "render"),
}


def planned(hou, **raw):
    from synapse.scene_recipes.reader import scene_facts
    values = validate(get("one_light"), raw)
    return get("one_light").prepare(scene_facts(hou, "/stage", tuple(v for v in (values["subject"],) if v)), values)


def build(hou, plan):
    from synapse.server.handlers_solaris_graph import SolarisGraphMixin
    assert isinstance(plan, BuildPlan), plan
    return engine.build(hou, SolarisGraphMixin(), plan)


def values_of(hou):
    return {n.name(): dict(n._values) for n in hou.node("/stage").children()}


@pytest.mark.parametrize("role", ("rim", "dome", "sun"))
@pytest.mark.parametrize("case", SCENES)
def test_it_is_one_node_in_the_picture_and_one_undo_step(hou, case, role):
    nodes, above, below = SCENES[case]
    chain(hou, *nodes)
    before, values, shown = hou.state(), values_of(hou), hou.node("/stage").displayNode()
    assert build(hou, planned(hou, role=role))["ok"]
    new = {n.name() for n in hou.node("/stage").children()} - set(values)
    assert len(new) == 1
    light = hou.node("/stage/" + new.pop())
    assert [n.name() for n in light.inputs()] == ([above] if above else [])
    assert [n.name() for n in light.outputs()] == ([below] if below else [])
    assert hou.node("/stage").displayNode() == (shown if below else light)
    assert {name: held for name, held in values_of(hou).items() if name in values} == values
    assert "/lights/" + light.name() in [str(p.GetPath()) for p in hou.node("/stage").displayNode().stage().Traverse()]
    hou._perform_undo()
    assert hou.state() == before


def test_a_rim_stands_behind_the_subject_as_the_only_camera_sees_it(hou):
    chain(hou, VASE, CAM, SETTINGS)                       # the camera looks along -x
    build(hou, planned(hou, role="rim"))
    assert hou.node("/stage/rim_light").parm("tx").eval() < 0
    build(hou, planned(hou, role="rim"))                  # and a second one on the other side
    first, second = (hou.node("/stage/" + name).parm("tz").eval() for name in ("rim_light", "rim_light1"))
    assert first * second < 0


def test_a_name_that_is_taken_is_refused_and_a_dome_has_no_side(hou):
    chain(hou, VASE, KEY)
    assert isinstance(planned(hou, role="rim", name="key"), Refusal)
    assert planned(hou, role="dome", side="left").code == "one_light.no_side"


def test_a_failure_closes_the_wire_again(hou, monkeypatch):
    chain(hou, VASE, KEY, SETTINGS)
    plan, before = planned(hou, role="rim"), hou.state()
    monkeypatch.setattr(stand_in._Parm, "set", lambda self, value: (_ for _ in ()).throw(stand_in.OperationFailed("no")))
    result = build(hou, plan)
    monkeypatch.undo()
    assert not result["ok"] and hou.state() == before


def test_a_wire_that_changed_after_the_reading_stops_it(hou):
    chain(hou, VASE, KEY, SETTINGS)
    plan = planned(hou, role="rim")
    hou.node("/stage/render").setInput(0, hou.node("/stage/vase"))
    before = hou.state()
    assert not build(hou, plan)["ok"] and hou.state() == before
