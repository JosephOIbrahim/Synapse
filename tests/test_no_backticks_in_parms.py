"""Houdini runs what stands between two backticks in a string parameter, a docstring's double ones too.

Code goes through core.parm_code, a command's values through server.expansion_guard. This file covers the ways
round both, and makes a new place that writes code stop here until somebody has decided how it is guarded.
"""
import ast
import types
from pathlib import Path

import pytest

from synapse.core.parm_code import refuse_backticks

ROOT = Path(__file__).resolve().parents[1] / "python" / "synapse"
CODE_PARMS = {"python", "snippet", "kernelcode", "pythonscript", "code", "script", "vexpression"}

WRITES_CODE = {
    "server/handlers.py": "execute_vex: a command's value",
    "server/handlers_apex.py": "parm_code",
    "server/handlers_cops.py": "a command's value, or check_unexpanded",
    "server/handlers_light_role.py": "parm_code",
    "server/handlers_render.py": "parm_code",
    "server/handlers_spatial.py": "parm_code",
    "server/handlers_tops/render_sequence.py": "its own text; the shots are checked in expansion_guard",
    "server/handlers_usd.py": "parm_code",
    "server/solaris_compose.py": "check_unexpanded",
    "touched/request_code.py": "a fixed text, in code an older release wrote",
}


def writes_code(path):
    """Whether a function in the file both names a code parameter in .parm("...") and calls .set(...)."""
    for function in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        calls = [n for n in ast.walk(function) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
        texts = {n.value for n in ast.walk(function) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        if any(c.func.attr == "parm" for c in calls) and texts & CODE_PARMS and any(
                c.func.attr == "set" and c.args for c in calls):
            return True
    return False


def test_every_place_that_writes_code_is_guarded():
    found = {p.relative_to(ROOT).as_posix() for p in ROOT.rglob("*.py") if "_vendor" not in p.parts and writes_code(p)}
    assert found == set(WRITES_CODE)


@pytest.mark.parametrize("value", ["/tex/`date`.exr", {"file": "a`b"}, [1, {"x": ("`",)}]])
def test_a_backtick_is_refused_at_any_depth(value):
    with pytest.raises(ValueError, match="backtick"):
        refuse_backticks(value, "The path")


def test_the_words_houdini_should_fill_in_are_left_alone():
    value = {"file": "$HIP/render/beauty.$F4.exr", "windows": "C:\\tex\\a.exr", "n": 3, "none": None}
    assert refuse_backticks(value, "The path") is value


def test_a_setup_refuses_before_it_makes_a_node():
    from synapse.scene_recipes import contract, engine
    plan = contract.BuildPlan(
        recipe="r", title="t", parent="/stage", values={}, connections=(), display="a", checks=(),
        nodes=({"id": "a", "type": "materiallibrary", "name": "a"},),
        inner=(contract.InnerNode("a", "mtlximage", "image", {"file": "/tex/`date`.exr"}),))
    handler = types.SimpleNamespace(_handle_solaris_build_graph=lambda payload: pytest.fail("it built"))
    with pytest.raises(ValueError, match="file holds a backtick"):
        engine._make(None, handler, plan, None)


def test_a_python_node_is_not_made_for_code_houdini_would_change(monkeypatch):
    from synapse.server import solaris_compose as compose
    monkeypatch.setattr(compose, "_require_hou", lambda: None)
    monkeypatch.setattr(compose, "create_lop", lambda *a: pytest.fail("it made a node"))
    with pytest.raises(ValueError, match="line 1"):
        compose.make_pythonscript_lop(None, "history", '"""What ``this`` does."""\n')


def test_a_splat_in_a_folder_with_a_backtick_is_refused_in_words(tmp_path):
    from synapse.worldlabs import importer
    with pytest.raises(importer.ImportValidationError, match="Rename the folder or file"):
        importer.inspect_ply(tmp_path / "a`b" / "world.ply")
