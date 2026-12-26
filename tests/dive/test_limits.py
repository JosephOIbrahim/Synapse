"""Every loop over something a scene can hold a hundred thousand of looks at the clock and at Esc.

``Ends`` is a question somebody ends after so many looks. A loop that never looks runs to its end and
fails here, however fast the machine is.
"""
import pytest

import tracing
from synapse.dive import facts, model, model_file, reach, trace_lop, trace_shader, trace_values, walk, why, why_data, why_usd
from synapse.dive.scene_code import SceneCode
from synapse.server.dive_read import Limit
from why_help import ask_why


class Ends(Limit):
    """Ended by Esc at the ``after``-th look."""

    def __init__(self, after, **more):
        self.looks = 0

        def stopped():
            self.looks += 1
            return self.looks > after
        super().__init__(stopped, **more)


def ended(after=2):
    return walk.Meter(Ends(after))


class Counted:
    """A list of ``total`` things that counts how many were taken."""

    def __init__(self, make, total=60_000):
        self.make, self.total, self.taken = make, total, 0

    def __iter__(self):
        for i in range(self.total):
            self.taken += 1
            yield self.make(i)


def big_stage(count, **has):
    pytest.importorskip("pxr", exc_type=ImportError)
    from pxr import Sdf, Usd
    stage = Usd.Stage.CreateInMemory()
    layer = stage.GetRootLayer()
    with Sdf.ChangeBlock():
        for i in range(count):
            spec = Sdf.CreatePrimInLayer(layer, f"/world/m{i}")
            spec.specifier, spec.typeName = Sdf.SpecifierDef, "Mesh"
        Sdf.CreatePrimInLayer(layer, "/world").specifier = Sdf.SpecifierDef
        for path, name in has.items():
            light = Sdf.CreatePrimInLayer(layer, "/world/" + path)
            light.specifier, light.typeName = Sdf.SpecifierDef, "SphereLight"
            Sdf.AttributeSpec(light, "inputs:exposure", Sdf.ValueTypeNames.Float).default = name
    return stage


# -- the stage ------------------------------------------------------------------------------------------------


def test_esc_ends_the_search_for_a_primitive():
    meter = ended()
    with pytest.raises(trace_lop.TooBig, match="Name the primitive, as /lights/key exposure"):
        trace_lop.settle(big_stage(3000), "exposure", meter)
    assert meter.budget.looks < 6


def test_a_stage_with_too_many_primitives_is_not_called_empty(monkeypatch):
    monkeypatch.setattr(trace_lop, "_MOST", 500)
    with pytest.raises(trace_lop.TooBig) as said:
        trace_lop.settle(big_stage(600, akey=2.0), "exposure", walk.Meter())
    assert "more than 500 primitives" in str(said.value) and "No prim" not in str(said.value)
    ask, notes = trace_lop.settle(big_stage(400, akey=2.0), "exposure", walk.Meter())
    assert ask.prim == "/world/akey" and notes == ["Only /world/akey has inputs:exposure."]


def test_the_trace_says_it_did_not_look_everywhere(scene, monkeypatch):
    key = scene.node("/stage", "light", "key", primpath="/lights/key", xn__inputsexposure_vya=3.0)
    end = scene.display(scene.node("/stage", "null", "OUT", key))
    scene.cook_all()
    assert tracing.told(tracing.ask(scene, end, "exposure")) == [("key", "created")]
    monkeypatch.setattr(trace_lop, "_MOST", 0)
    answer = tracing.ask(scene, end, "exposure")
    assert answer.state == facts.UNKNOWN and "not looked through to the end" in answer.notes[0] and answer.unread
    assert tracing.told(tracing.ask(scene, end, "/lights/key exposure")) == [("key", "created")]


def test_a_shader_value_is_looked_for_below_its_material_only():
    pytest.importorskip("pxr", exc_type=ImportError)
    from pxr import Sdf, UsdShade
    stage = big_stage(3000)
    UsdShade.Material.Define(stage, "/mats/red")
    shader = UsdShade.Shader.Define(stage, "/mats/red/surface")
    shader.CreateInput("base_color", Sdf.ValueTypeNames.Color3f).Set((1, 0, 0))
    ask, _ = trace_lop.settle(stage, "/mats/red base_color", ended(3))
    assert ask.prim == "/mats/red/surface"


def test_esc_ends_the_look_at_bindings_below():
    stage, meter = big_stage(3000), ended()
    said = trace_lop._remarks(stage, trace_lop.Ask("/world", trace_lop.MATERIAL), meter)
    assert any("Not every prim below it was looked at" in n for n in said) and meter.budget.looks < 6


def test_esc_ends_the_search_for_who_wears_a_material(scene, monkeypatch):
    pytest.importorskip("pxr", exc_type=ImportError)
    from pxr import UsdShade
    stage = big_stage(3000)
    UsdShade.Material.Define(stage, "/materials/red")
    key = scene.node("/stage", "light", "key", primpath="/lights/key")
    scene.cook_all()
    monkeypatch.setattr(why_usd, "_stage", lambda _node: stage)
    looks = 16                          # enough for the first pass over the stage, not for the second
    stages = why_usd.Stages({}, None, ended(looks), None)
    with pytest.raises(walk.OverBudget):
        why_usd.check_material("red", key, stages, key, why.Reasons())
    assert looks < stages.meter.budget.looks < looks + 4


# -- geometry ---------------------------------------------------------------------------------------------------


class Point:
    def __init__(self, number):
        self._number = number

    def number(self):
        return self._number


class Group:
    def __init__(self, total):
        self.listed = Counted(Point, total)

    def pointCount(self):
        return self.listed.total

    def points(self):
        return self.listed


def test_esc_ends_the_reading_of_a_group():
    group = Group(60_000)
    with pytest.raises(walk.OverBudget):
        why_data._members(group, "point", ended())
    assert group.listed.taken < 20_000


def test_a_group_too_big_to_list_is_not_asked_for_its_members():
    group = Group(5_000_000)
    assert why_data._members(group, "point", walk.Meter()) is None and not group.listed.taken
    out = trace_values.Out(None, 0, totals=(5_000_000, 0, 0))
    want = trace_values.Want("top", "point", True)
    with pytest.raises(trace_values.Unreadable, match="too many to compare"):
        trace_values.Reader(walk.Meter(), None)._members(out, want, group, None)
    assert not group.listed.taken
    small = Group(60_000)
    with pytest.raises(walk.OverBudget):
        trace_values.Reader(ended(), None)._members(trace_values.Out(None, 0, totals=(60_000, 0, 0)), want, small, None)
    assert small.listed.taken < 20_000


# -- nodes --------------------------------------------------------------------------------------------------------


def chain(scene, length):
    g = scene.geo()
    first = node = scene.node(g, "box", "box1")
    for i in range(length):
        node = scene.node(g, "null", f"n{i}", node)
    scene.display(node)
    scene.cook_all()
    return first, node


def test_the_loop_around_a_node_is_looked_for_within_the_time(scene):
    first, _last = chain(scene, 60)
    meter = ended(5)
    with pytest.raises(walk.OverBudget):
        walk.block_around(first, meter=meter)
    assert meter.budget.looks < 9
    end = scene.node(scene.hou.node("/obj/geo1"), "block_end", "end", _last)
    assert not walk.span(end, meter=ended(5)).whole


def test_what_would_cook_is_listed_within_the_time(scene):
    from synapse.dive import trace
    _first, last = chain(scene, 30)
    with scene.building():
        scene.hou.node("/obj/geo1/box1").parm("sizex").set(3)
    assert len(trace.would_cook(last, walk.Meter())) == 31
    assert len(trace.would_cook(last, ended(5))) == 5


def test_the_end_of_a_branch_is_looked_for_within_the_time(scene):
    first, _last = chain(scene, 60)
    one = why._Question(scene.hou, ended(5))
    one._ends(first)
    assert one.meter.budget.looks < 9
    assert why._Question(scene.hou, ended(5))._only_passes(first, "/obj/geo1/n59") is False
    assert why._Question(scene.hou, walk.Meter())._only_passes(first, "/obj/geo1/n59") is True


def test_a_switch_with_many_inputs_looks_at_the_clock(scene):
    from synapse.dive.why_graph import Reader
    g = scene.geo()
    pick = scene.node(g, "switch", "pick", *[scene.node(g, "null", f"n{i}") for i in range(80)])
    scene.cook_all()
    reader = Reader(scene.hou, ended(3), pick.path())
    reader.read(pick)
    assert reader.ways.cut_short == "it was ended early" and reader.meter.budget.looks < 7


def test_code_that_builds_paths_is_taken_apart_within_the_time(scene):
    g = scene.geo()
    knob = scene.node(g, "box", "knob")
    for i in range(80):
        scene.wrangle(g, f"w{i}", snippet=f'string p = "../kn"; f@a = ch(p + "ob/sizex") + {i};')
    scene.cook_all()
    code = SceneCode(scene.hou, walk.Meter())
    code.read_all()
    assert len(code.may_read((), (), True)) == 80
    code.meter = ended(1)
    with pytest.raises(walk.OverBudget):
        code.may_read((), (), True)
    search = reach._Search(ended(1), scene.hou, 6)
    search.code._dynamic = code._dynamic
    search.left_open(walk.find(knob, scene.hou))
    assert search.cut and "not all looked at" in search.meter.budget.unread[-1].why


def test_the_materials_of_a_library_are_read_within_the_time(scene):
    lib = scene.node("/stage", "materiallibrary", "mats", materials=60)
    scene.cook_all()
    with pytest.raises(walk.OverBudget):
        trace_shader._materials(lib, lib, ended(1))


def test_why_still_answers_when_it_is_ended(scene):
    first, _last = chain(scene, 60)
    for after in (3, 20, 70, 100, 140):
        answer = ask_why(scene, first, budget=Ends(after))
        assert answer.state != facts.PROVEN


# -- files -----------------------------------------------------------------------------------------------------------


def test_esc_ends_the_reading_of_a_model_file(tmp_path):
    path = tmp_path / "m.onnx"
    path.write_bytes(b"\x08\x08" * 60_000)
    asked = []
    got = model_file.read(str(path), 60.0, lambda: bool(asked.append(1)) or True)
    assert asked and got.says == "It takes too long to read."


def test_files_beside_a_model_are_looked_at_within_the_time(tmp_path):
    looked = []

    def late():
        looked.append(1)
        return len(looked) > 3
    found = model_file._external(str(tmp_path), {f"w{i:03}": 10 for i in range(100)}, late)
    assert [e.exists for e in found].count(False) == 3 and "time for this model" in found[-1].why


def test_each_model_of_a_scene_has_the_clock_and_the_stop_of_the_question():
    whole = walk.Meter(Ends(0))
    assert model._Share(whole).seconds == -1.0
    calm = model._Share(walk.Meter(facts.Budget(seconds=5.0)))
    assert 4.0 < calm.seconds <= 5.0 and calm.nodes == 4000


@pytest.mark.parametrize("kind", ["trace", "why", "reach", "model"])
def test_a_question_ended_at_any_moment_still_gives_an_answer(scene, kind):
    from synapse.server import dive_read
    first, last = chain(scene, 12)
    key = scene.node("/stage", "light", "key", primpath="/lights/key", xn__inputsexposure_vya=3.0)
    scene.display(scene.node("/stage", "null", "OUT", key))
    lib = scene.node("/stage", "materiallibrary", "mats", key)
    red = scene.node(lib, "mtlxstandard_surface", "red")
    scene.cook_all()
    asks = {"trace": [(last.path(), "P"), (last.path(), "Cd"), (key.path(), "exposure"), ("/stage", "exposure"),
                      ("/stage", "/lights/gone exposure"), (red.path(), "base")],
            "why": [(first.path(), ""), (first.path() + "/sizex", ""), (key.path(), "exposure"), (red.path(), "base")],
            "reach": [(first.path(), ""), (first.path() + "/sizex", ""), (key.path(), ""), (red.path(), "")],
            "model": [("/", "scene"), (first.path(), "")]}[kind]
    for path, what in asks:
        for after in range(45):
            assert dive_read.read(scene.hou, kind, path, what, budget=Ends(after)) is not None
