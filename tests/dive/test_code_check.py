"""A wrangle whose VEX doesn't compile says so in the reply to the write, and an inspection of a
node that hasn't cooked doesn't pass its empty error list off as a result."""
import contextlib
from types import SimpleNamespace

import pytest

from synapse.server import code_check, handlers, introspection, long_operation, parm_write

# Houdini 22.0.508's own words, with other names in them.
SYNTAX = ("Invalid source /obj/geo1/tint/attribvop1.\n(Error:       Syntax error, unexpected identifier, "
          "expecting ';'.\t (2,1)).")
NO_FUNCTION = ("Invalid source /obj/geo1/tint/attribvop1.\n(Error:       No matching function for blend(vector; float). "
               "Candidates are: " + "vector blend(vector; vector; float), " * 12 + "\t (1,7)).")
CODE = "float h = @P.y\nv@Cd = set(h, h, h);"


@pytest.fixture(autouse=True)
def no_window(monkeypatch):
    @contextlib.contextmanager
    def quiet(_title):
        yield SimpleNamespace(step=lambda *_a: None)
    monkeypatch.setattr(long_operation, "long_operation", quiet)


@pytest.fixture
def tint(scene, monkeypatch):
    g = scene.geo()
    node = scene.wrangle(g, "tint", scene.node(g, "box", "crate"), snippet="@P.y += 0;")
    scene.cook_all()
    monkeypatch.setattr(handlers, "HOU_AVAILABLE", True, raising=False)
    monkeypatch.setattr(handlers, "hou", scene.hou, raising=False)
    monkeypatch.setattr(introspection, "hou", scene.hou, raising=False)

    def plain(_node, parms, values, *_args, **_more):       # how a write is made and read back has tests of its own
        for parm, value in zip(parms, values):
            parm.set(value)
        return {"mismatch": False}
    monkeypatch.setattr(parm_write, "write", plain)
    return node


def fails_with(node, message):
    """Houdini finds out when the node cooks, not when it is written."""
    node.__dict__["_forced_error"] = message


def write(scene, **payload):
    with scene.building():
        return handlers.SynapseHandler()._handle_set_parm({"node": "/obj/geo1/tint", **payload})


@pytest.mark.parametrize("payload", [{"parm": "snippet", "value": CODE},
                                     {"parms": {"class": 2, "snippet": CODE}}])
def test_the_compilers_words_and_the_line_come_with_the_write(scene, tint, payload):
    fails_with(tint, SYNTAX)
    said = write(scene, **payload)
    assert said["compiles"] is False and "code_note" not in said
    assert "Syntax error, unexpected identifier, expecting ';', at line 2: v@Cd = set(h, h, h);" in said["warning"]
    assert "doesn't compile" in said["warning"] and "/obj/geo1/tint" in said["warning"]
    assert tint.parm("snippet").unexpandedString() == CODE         # written all the same


def test_a_long_list_of_candidates_is_cut_and_the_line_stays(scene, tint):
    fails_with(tint, NO_FUNCTION)
    said = write(scene, parm="snippet", value="v@Cd = blend(@Cd, 1);")
    assert "No matching function for blend" in said["warning"] and "at line 1: v@Cd = blend" in said["warning"]
    assert len(said["warning"]) < 500


def test_code_that_compiles_gets_no_warning(scene, tint):
    said = write(scene, parm="snippet", value="@P.y += 1;")
    assert said["compiles"] is True and "warning" not in said


def test_another_setting_cooks_nothing(scene, tint):
    scene.reset_counts()
    said = write(scene, parm="class", value=2)
    assert not {"compiles", "code_note", "warning"} & set(said) and not scene.cooks


def test_a_simulation_above_it_never_starts(scene, tint):
    fails_with(tint, SYNTAX)
    g = tint.parent()
    with scene.building():
        tint.setInput(0, scene.node(g, "solver", "splash", g.node("crate")))
    scene.reset_counts()
    said = write(scene, parm="snippet", value=CODE)
    assert "simulation" in said["code_note"] and "compiles" not in said and not scene.cooks


def test_an_onnx_node_that_crashes_houdini_above_it_never_starts(scene, tint):
    net = scene.node("/obj/geo1", "onnx", "net", scene.hou.node("/obj/geo1/crate"), output_data1="Cd:0")
    with scene.building():
        tint.setInput(0, net)
    scene.cooks.clear()
    note = write(scene, parm="snippet", value="v@Cd = 1;")["code_note"]
    assert "isn't known" in note and "output_data1 on /obj/geo1/net" in note and not scene.cooks


def test_on_manual_it_says_that_nobody_checked(scene, tint):
    with scene.building():
        scene.hou.setUpdateMode(scene.hou.updateMode.Manual)
    said = write(scene, parm="snippet", value=CODE)
    assert "Manual" in said["code_note"] and "compiles" not in said


def test_the_errors_of_older_code_are_not_told_as_new_ones(scene, tint):
    scene.set_error(tint, SYNTAX)
    with scene.building():
        scene.hou.setUpdateMode(scene.hou.updateMode.Manual)
    assert "warning" not in write(scene, parm="snippet", value="@P.y += 1;")


def test_an_error_above_it_is_not_blamed_on_the_code(scene, tint):
    fails_with(tint.parent().node("crate"), "Bad thing")
    scene._changed(tint.parent().node("crate"), "error", record=False)
    said = write(scene, parm="snippet", value="@P.y += 1;")
    assert "compiles" not in said and "/obj/geo1/crate above it has an error" in said["code_note"]


def test_an_error_that_is_not_the_compilers_is_passed_on(scene, tint):
    fails_with(tint, "Invalid attribute name.")
    said = write(scene, parm="snippet", value="@P.y += 1;")
    assert "Invalid attribute name" in said["code_note"] and "compiles" not in said


def test_a_check_that_breaks_leaves_the_write_standing(scene, tint, monkeypatch):
    monkeypatch.setattr(code_check, "_check", lambda *_a: 1 / 0)
    said = write(scene, parm="snippet", value="@P.y += 1;")
    assert "isn't known" in said["code_note"] and said["parm"] == "snippet"


def test_another_warning_stays_beside_it(tint, scene, monkeypatch):
    monkeypatch.setattr(code_check, "_check", lambda *_a: {"said": "Syntax error"})
    result = {"warning": "2 entries were removed."}
    code_check.after_write(result, tint, ["bindings", "snippet"], scene.hou)
    assert "doesn't compile" in result["warning"] and "2 entries were removed." in result["warning"]


def test_the_artist_hears_of_it_when_the_reply_leaves_it_out(scene, tint):
    from synapse.panel import unlooked
    fails_with(tint, SYNTAX)
    call = {"name": "houdini_set_parm", "is_error": False, "result": write(scene, parm="snippet", value=CODE)}
    assert "doesn't compile" in unlooked.open_warning([call])
    fails_with(tint, "")
    mended = {**call, "result": write(scene, parm="snippet", value="@P.y += 1;")}
    assert unlooked.open_warning([call, mended]) == ""


def test_an_inspection_says_that_the_node_has_not_cooked(scene, tint):
    with scene.read_only():
        assert "not_cooked" not in introspection.inspect_node_detail("/obj/geo1/tint")["issues"]
    with scene.building():
        tint.parm("snippet").set(CODE)
    with scene.read_only():
        issues = introspection.inspect_node_detail("/obj/geo1/tint")["issues"]
    assert issues["errors"] == [] and "isn't known yet" in issues["not_cooked"]


def test_a_small_model_still_gets_it_after_long_code(scene, tint):
    from synapse.panel import model_reply
    fails_with(tint, NO_FUNCTION)
    said = write(scene, parms={"class": 2, "snippet": "v@Cd = blend(@Cd, 1);\n" + "// a remark\n" * 400})
    shown = model_reply.budget_value(model_reply.strip_for_model(said), "houdini_set_parm")
    assert "doesn't compile" in str(shown) and "No matching function for blend" in str(shown)


def test_a_brace_left_open_is_told_at_the_end_of_the_code(scene, tint):
    # As Houdini 22.0.508 gave it for a snippet of two lines: the line is past the artist's code.
    fails_with(tint, "Invalid source /obj/geo1/tint/attribvop1.\n(Error:       Syntax error, unexpected end of file.\t (22,2)).")
    said = write(scene, parm="snippet", value="if (@P.y > 0) {\n    @P.y = 0;\n")
    assert "unexpected end of file, after the last line. A brace" in said["warning"] and "line 22" not in said["warning"]
