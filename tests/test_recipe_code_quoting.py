"""Recipe and planner values never become Python.

Recipe parameters come from the artist's text (named groups in a trigger
regex) and are filled into ``execute_python`` code with ``str.format``. Every
such placeholder carries the ``!r`` conversion, so a value is always a Python
string literal. The planner's parent line is built the same way.

The payload tests build each code step twice, with a plain value and with a
crafted one, and compare the two parse trees with every constant masked: if a
value could close its quote, the crafted tree would hold extra statements.
"""

import ast
import string
import sys
from pathlib import Path

import pytest

_PY = Path(__file__).resolve().parent.parent / "python"
if str(_PY) not in sys.path:
    sys.path.insert(0, str(_PY))

from synapse.routing.recipes.base import RecipeRegistry  # noqa: E402
from synapse.routing import planner as _planner  # noqa: E402

CRAFTED = "x')\n__import__('os').system('echo x')\n#\"\"\"'''"
PLAIN = "abc"


def _code_steps():
    for recipe in RecipeRegistry().recipes:
        for index, step in enumerate(recipe.steps):
            code = step.payload_template.get("code")
            if step.action == "execute_python" and isinstance(code, str):
                yield recipe, index, step, code


def _fields(code):
    """(name, conversion) of each substitutable placeholder. A field whose
    name is not an identifier is a literal brace the template forgot to
    double; format() raises on it, so no value can reach it."""
    return [(name, conv) for _, name, _, conv in string.Formatter().parse(code)
            if name and name.isidentifier()]


_PARAM_CODE_STEPS = [(r, i, s, c) for r, i, s, c in _code_steps() if _fields(c)]


def _masked(code):
    tree = ast.parse(code)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant):
            node.value = None
    return ast.dump(tree)


def test_there_are_parameterised_code_steps():
    # A guard on the tests below: they must have something to check.
    assert len(_PARAM_CODE_STEPS) >= 20


@pytest.mark.parametrize("recipe,index,step,code", _PARAM_CODE_STEPS,
                         ids=[f"{r.name}[{i}]" for r, i, _, _ in _PARAM_CODE_STEPS])
def test_every_code_placeholder_is_repr(recipe, index, step, code):
    bare = [name for name, conv in _fields(code) if conv != "r"]
    assert not bare, f"{recipe.name} step {index}: {bare} not written with !r"


@pytest.mark.parametrize("recipe,index,step,code", _PARAM_CODE_STEPS,
                         ids=[f"{r.name}[{i}]" for r, i, _, _ in _PARAM_CODE_STEPS])
def test_crafted_value_stays_a_string(recipe, index, step, code):
    names = {name for name, _ in _fields(code)}
    plain = step.instantiate({n: PLAIN for n in names}).payload["code"]
    crafted = step.instantiate({n: CRAFTED for n in names}).payload["code"]
    assert _masked(crafted) == _masked(plain)
    constants = [n.value for n in ast.walk(ast.parse(crafted))
                 if isinstance(n, ast.Constant)]
    assert CRAFTED in constants


def test_planner_parent_line_quotes_the_parent():
    plain = _planner._generate_parent_line({"parent": "/obj/geo1"})
    crafted = _planner._generate_parent_line({"parent": "/obj/" + CRAFTED})
    assert _masked(crafted) == _masked(plain)
    assert "/obj/" + CRAFTED in [n.value for n in ast.walk(ast.parse(crafted))
                                 if isinstance(n, ast.Constant)]


def test_planner_parent_line_unchanged_for_ordinary_paths():
    line = _planner._generate_parent_line({"parent": "/obj/geo1"})
    assert line == "parent = hou.node('/obj/geo1') or hou.node('/obj')"


# --- instantiate_with_vars (Recipe.execute's path) --------------------------

def _output_vars(recipe):
    return {"$" + s.output_var + "." for s in recipe.steps if s.output_var}


@pytest.mark.parametrize("recipe,index,step,code", _PARAM_CODE_STEPS,
                         ids=[f"{r.name}[{i}]" for r, i, _, _ in _PARAM_CODE_STEPS])
def test_crafted_value_stays_a_string_through_execute_path(recipe, index, step, code):
    """Recipe.execute fills steps with instantiate_with_vars. A plain
    parameter goes through its !r placeholder only, not a text search that
    would paste it raw over every occurrence of its name in the code."""
    names = {name for name, _ in _fields(code)}
    plain = step.instantiate_with_vars({n: PLAIN for n in names}).payload["code"]
    crafted = step.instantiate_with_vars({n: CRAFTED for n in names}).payload["code"]
    assert plain == step.instantiate({n: PLAIN for n in names}).payload["code"]
    assert _masked(crafted) == _masked(plain)
    assert CRAFTED in [n.value for n in ast.walk(ast.parse(crafted))
                       if isinstance(n, ast.Constant)]


def test_no_code_template_reads_a_step_output_variable():
    """$var.field values are pasted as text; none may land in Python code."""
    for recipe in RecipeRegistry().recipes:
        refs = _output_vars(recipe)
        for step in recipe.steps:
            code = step.payload_template.get("code")
            if step.action == "execute_python" and isinstance(code, str):
                assert not [r for r in refs if r in code], recipe.name


def test_step_output_variables_still_fill_non_code_fields():
    from synapse.routing.recipes.base import RecipeStep
    step = RecipeStep("set_parm", {"node": "$lookdev.dome", "parm": "{parm}"})
    cmd = step.instantiate_with_vars({"$lookdev.dome": "/stage/dome", "parm": "x"})
    assert cmd.payload == {"node": "/stage/dome", "parm": "x"}
