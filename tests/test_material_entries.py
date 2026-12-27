"""A shader and an entry that names it are no proof of a material on the stage (dive/material_entries.py)."""
import pytest

pytest.importorskip("pxr")

from synapse.panel import read_first
from synapse.dive import material_entries, walk
from synapse.server import dive_read, introspection, level_view
from tests.panel import dive_scenes as S


def library(monkeypatch, order, cooked=True):
    """``order``: the shaders as the entries name them. "nest/gold" sits inside a subnet."""
    s = S.scene(monkeypatch)
    s.display(s.node(s.geo("model"), "box", "shape"))
    ball = s.node("/stage", "sopimport", "ball", soppath="/obj/model/shape", pathprefix="/ball")
    mats = s.node("/stage", "materiallibrary", "looks", ball)
    nest = s.node(mats, "subnet", "nest")
    s.node(nest, "mtlxstandard_surface", "gold", base_color=(1.0, 0.8, 0.2))
    s.node(mats, "mtlxstandard_surface", "clay", base_color=(0.5, 0.4, 0.3))
    s.set(mats, materials=len(order), **{"matnode%d" % (i + 1): name for i, name in enumerate(order)})
    wear = s.node("/stage", "assignmaterial", "wear", mats, primpattern1="/ball", matspecpath1="/materials/gold")
    s.display(s.node("/stage", "null", "OUT", wear))
    if cooked:
        s.cook_all()
    return s, mats


def states(mats):
    return [(e.number, e.material, e.state) for e in material_entries.entries(mats)]


def test_the_stand_in_loses_what_houdini_loses(monkeypatch):
    s, mats = library(monkeypatch, ["nest/gold", "clay"])
    stage = mats.stage()
    assert not stage.GetPrimAtPath("/materials/gold") and stage.GetPrimAtPath("/materials/clay") and not mats.errors()


def test_the_lost_entry_is_named_and_the_others_are_not(monkeypatch):
    _s, mats = library(monkeypatch, ["nest/gold", "clay"])
    assert states(mats) == [(1, "/materials/gold", "lost"), (2, "/materials/clay", "there")]
    assert "entry 1 of /stage/looks" in material_entries.fact(mats) and "no material on the stage" in material_entries.fact(mats)


def test_a_later_entry_comes_through(monkeypatch):
    _s, mats = library(monkeypatch, ["clay", "nest/gold"])
    assert [x[2] for x in states(mats)] == ["there", "there"] and material_entries.fact(mats) is None


def test_a_library_that_has_not_cooked_is_not_known_and_is_not_cooked(monkeypatch):
    s, mats = library(monkeypatch, ["nest/gold"], cooked=False)
    s.reset_counts()
    assert [x[2] for x in states(mats)] == ["unknown"] and "not a confirmed one" in material_entries.fact(mats)
    line = "why does the ball have no material?"
    found = read_first.read(s.hou, line, "/stage")
    assert not s.cooks and "not a confirmed one" in read_first.line_for_model(found)
    assert "not a confirmed one" in read_first.note(found, line, "The material is fine, gold exists in looks.")


def test_a_scene_reading_reports_it(monkeypatch):
    s, _mats = library(monkeypatch, ["nest/gold"])
    s.reset_counts()
    _look, issues, _seen = level_view._read(s.hou, s.hou.node("/stage"), None, introspection._node_issues)
    assert "puts no material on the stage" in " ".join(issues["/stage/looks"]["warnings"]) and not s.cooks


@pytest.mark.parametrize("line", ["why does the ball have no material?", "why is the ball grey", "is the gold material assigned to the ball?", "whats wrong with the material on the ball"])
def test_the_question_gets_the_entry(monkeypatch, line):
    s, _mats = library(monkeypatch, ["nest/gold"])
    s.reset_counts()
    found = read_first.read(s.hou, line, "/stage")
    assert not s.cooks and "entry 1 of /stage/looks" in read_first.line_for_model(found)
    said = read_first.note(found, line, "The gold material exists in /stage/looks and wear assigns it, so it is fine.")
    assert "entry 1 of /stage/looks" in said and "puts no material on the stage" in said
    assert "entry 1" not in read_first.note(found, line, "Entry 1 of looks names gold inside nest and puts nothing on the stage, so wear has no gold to assign.")


def test_a_material_that_is_there_is_not_called_lost(monkeypatch):
    s, _mats = library(monkeypatch, ["clay", "nest/gold"])
    found = read_first.read(s.hou, "why is the ball grey", "/stage")
    given = read_first.line_for_model(found)
    assert "entry 2 of /stage/looks puts /materials/gold on the stage" in given and "no material on the stage" not in given


def why(s, path):
    answer = dive_read.read(s.hou, "why", path, "").answer
    return answer, [c for c in answer.checks if c.state == "found"]


@pytest.mark.parametrize("path", ["/stage/looks/nest/gold", "/stage/looks", "/stage/wear"])
def test_the_typed_why_names_the_entry(monkeypatch, path):
    s, _mats = library(monkeypatch, ["nest/gold"])
    s.reset_counts()
    _answer, found = why(s, path)
    assert "entry 1 of /stage/looks" in found[0].says.replace("Entry", "entry") and not s.cooks
    assert found[0].fix == "The Material flag of /stage/looks/nest/gold is off. Turning it on brings the material back."


@pytest.mark.parametrize("path", ["/stage/looks/nest/gold", "/stage/looks", "/stage/wear"])
def test_the_typed_why_finds_no_fault_where_the_material_came_through(monkeypatch, path):
    s, mats = library(monkeypatch, ["clay", "nest/gold"])
    assert not why(s, path)[1] and [x[2] for x in states(mats)] == ["there", "there"]


def test_where_the_material_comes_from_names_the_entry(monkeypatch):
    s, _mats = library(monkeypatch, ["nest/gold"])
    answer = dive_read.read(s.hou, "trace", "/ball", "material").answer
    assert answer.state == "not_found" and "Entry 1 of /stage/looks" in answer.notes[0]


def test_an_assignment_to_a_material_nobody_makes_is_told(monkeypatch):
    s, _mats = library(monkeypatch, ["clay"])
    _answer, found = why(s, "/stage/wear")
    assert "that material is not on the stage" in found[0].says and "ntry" not in found[0].says


def test_the_path_on_an_assignment_is_read_as_typed_text(monkeypatch):
    """eval() of it ended the Houdini process on a big scene (22.0.368)."""
    s, _mats = library(monkeypatch, ["clay"])
    parm = s.hou.node("/stage/wear").parm("matspecpath1")

    def dies(*_a):
        raise AssertionError("evaluated")
    monkeypatch.setattr(type(parm), "evalAsString", lambda self: dies() if self.name() == "matspecpath1" else str(self.eval()))
    assert walk.ask(parm, "evalAsString") == "/materials/gold" and walk.ask(parm, "eval", None) is None


def test_a_set_material_flag_brings_the_first_entry_through(monkeypatch):
    s, mats = library(monkeypatch, ["nest/gold"])
    assert "The Material flag of /stage/looks/nest/gold is off" in material_entries.fact(mats)
    mats.node("nest/gold").setMaterialFlag(True)
    s.cook_all()
    assert states(mats) == [(1, "/materials/gold", "there")] and material_entries.fact(mats) is None


# -- what an outside reader found ------------------------------------------------------------------

def test_a_material_of_that_name_from_above_does_not_hide_a_lost_entry(monkeypatch):
    s = S.scene(monkeypatch)
    other = s.node("/stage", "materiallibrary", "asset", matpathprefix="/asset/mtl/")
    s.node(other, "mtlxstandard_surface", "gold")
    s.set(other, materials=1, matnode1="gold")
    mats = s.node("/stage", "materiallibrary", "looks", other)
    s.node(s.node(mats, "subnet", "nest"), "mtlxstandard_surface", "gold")
    s.set(mats, materials=1, matnode1="nest/gold")
    s.display(s.node("/stage", "null", "OUT", mats))
    s.cook_all()
    assert states(other) == [(1, "/asset/mtl/gold", "there")] and states(mats) == [(1, "/materials/gold", "lost")]


def test_two_entries_for_one_path_are_not_told_apart(monkeypatch):
    s, mats = library(monkeypatch, ["nest/gold", "gold"])
    s.node(mats, "mtlxstandard_surface", "gold")
    s.cook_all()
    assert [x[2] for x in states(mats)] == ["unknown", "unknown"]


@pytest.mark.parametrize("name", ["looks", "wear"])
def test_a_bypassed_node_is_called_that_and_nothing_else(monkeypatch, name):
    s, mats = library(monkeypatch, ["nest/gold"])
    node = s.hou.node("/stage/" + name)
    node.bypass(True)
    s.cook_all()
    assert not (states(mats) if name == "looks" else material_entries.given(node))
    line = "why does the ball have no material?"
    assert "/stage/%s is bypassed" % name in read_first.note(read_first.read(s.hou, line, "/stage"), line, "It looks fine.")


def test_an_assignment_gets_no_help_from_another_lost_entry(monkeypatch):
    s, _mats = library(monkeypatch, ["nest/gold"])
    s.set(s.hou.node("/stage/wear"), matspecpath1="/materials/typo")
    s.cook_all()
    _answer, found = why(s, "/stage/wear")
    assert "/materials/typo" in found[0].says and "gold" not in found[0].says + found[0].fix


def test_a_stage_too_big_to_look_through_is_not_called_uncooked(monkeypatch):
    _s, mats = library(monkeypatch, ["clay"])
    monkeypatch.setattr(material_entries, "_PRIMS", 1)
    entry = material_entries.entries(mats)[0]
    assert entry.state == "unknown" and "too big" in material_entries.says(mats, entry)


def test_a_material_inside_an_instance_is_on_the_stage():
    from types import SimpleNamespace
    from pxr import Usd, UsdShade
    stage = Usd.Stage.CreateInMemory()
    UsdShade.Material.Define(stage, "/proto/mtl/gold")
    copy = stage.DefinePrim("/copy")
    copy.GetReferences().AddInternalReference("/proto")
    copy.SetInstanceable(True)
    node = SimpleNamespace(needsToCook=lambda: False, stage=lambda: stage, path=lambda: "/stage/n")
    assert "/copy/mtl/gold" in material_entries.on_stage(node)[0]


def test_a_path_that_was_there_before_is_not_credited_to_an_entry(monkeypatch):
    s, mats = library(monkeypatch, ["clay"])
    more = s.node("/stage", "materiallibrary", "more", mats)
    s.node(more, "mtlxstandard_surface", "top")
    s.node(s.node(more, "subnet", "nest"), "mtlxstandard_surface", "tin")
    s.set(more, materials=2, matnode1="nest/tin", matpath1="/materials/clay", matnode2="top")
    s.display(s.node("/stage", "null", "END", more))
    s.cook_all()
    assert [x[2] for x in states(more)] == ["unknown", "there"] and [x[2] for x in states(mats)] == ["there"]


def test_a_shader_of_that_name_is_no_proof_of_another_path(monkeypatch):
    s, mats = library(monkeypatch, ["nest/gold", "gold"])
    s.node(mats, "mtlxstandard_surface", "gold")
    s.set(mats, matpath1="/materials/brass")
    s.cook_all()
    assert states(mats) == [(1, "/materials/brass", "lost"), (2, "/materials/gold", "there")]


def test_an_entry_with_a_pattern_is_said_to_be_unchecked(monkeypatch):
    s, _mats = library(monkeypatch, ["*"])
    assert "by the pattern *" in read_first.line_for_model(read_first.read(s.hou, "why does the ball have no material?", "/stage"))


def test_the_flag_is_named_as_the_fix_under_the_reply(monkeypatch):
    s, _mats = library(monkeypatch, ["nest/gold"])
    line = "why does the ball have no material?"
    said = read_first.note(read_first.read(s.hou, line, "/stage"), line, "It has a material: gold is in the library.")
    assert "The Material flag of /stage/looks/nest/gold is off. Turning it on brings the material back" in said


@pytest.mark.parametrize("number, nested, flagged", [(2, True, False), (1, False, False), (1, True, None), (1, True, True)])
def test_the_flag_is_a_fix_only_for_the_case_that_was_measured(number, nested, flagged):
    entry = material_entries.Entry(number, "/stage/looks/a", "/materials/a", material_entries.LOST, nested, flagged)
    assert "flag" not in material_entries.helps(entry)


def test_no_recipe_or_page_makes_a_material_subnet_with_its_flag_off():
    """A new subnet has its Material flag off, and then what is in it never reaches the stage."""
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parents[1]
    files = [*root.glob("rag/skills/**/*.md"), *root.glob("python/synapse/routing/recipes/*.py")]
    made, bare = 0, []
    for path in files:
        text = path.read_text(encoding="utf-8")
        for m in re.finditer(r"""(\w+) = (?:matlib|mat_context)\.createNode\(["']subnet["']""", text):
            made += 1
            if m.group(1) + ".setMaterialFlag(True)" not in text[m.end():m.end() + 500]:
                bare.append("%s: %s" % (path.name, m.group(1)))
    assert made >= 11 and not bare


def test_an_assignment_to_a_place_where_nothing_is(monkeypatch):
    s, _mats = library(monkeypatch, ["clay", "nest/gold"])
    wear = s.hou.node("/stage/wear")
    s.set(wear, primpattern1="/bal_geo")
    s.cook_all()
    assert "nothing is on the stage at /bal_geo" in material_entries.tells(material_entries.given(wear)[0])
    for text in ("/bal*", "/ball", "%type:Mesh"):          # a pattern isn't worked out
        s.set(wear, primpattern1=text)
        s.cook_all()
        assert "nothing is on the stage" not in material_entries.tells(material_entries.given(wear)[0])


def test_a_material_that_nobody_assigns(monkeypatch):
    s, _mats = library(monkeypatch, ["clay", "nest/gold"])
    line = "is the clay shader doing anything"
    got = read_first.note(read_first.read(s.hou, line, "/stage"), line, "Yes, clay is set up in looks.")
    assert "no Assign Material node outside locked assets uses /materials/clay" in got
