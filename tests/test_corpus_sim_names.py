"""The simulation pages may only name nodes, parameters, menu choices and wires that 22.0.508 has.

The chat model builds from these pages, so a name that doesn't exist becomes a failed build. Each
page is checked against the node list dumped from that build (rag/catalog). Behavior and advice
can't be checked here, only names. What a page has to look like for that:

- Python in ```python blocks. A node is made with createNode, or named in a comment such as
  ``# solver: vellumsolver`` (variable, then type), so that every ``x.parm("name")`` has a type.
- A table or list of parameters stands under a line ``Node: `type` ``, one parameter in backticks
  at the start of each row.
"""
import ast
import json
import re
from functools import lru_cache
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "rag" / "catalog" / "h22.0.508"
SKILLS = ROOT / "rag" / "skills" / "houdini21-reference"
TOPICS = ROOT / "rag" / "documentation" / "_metadata" / "semantic_index.json"
PAGES = ("vellum_simulation", "wire_dynamics", "pyro_fx", "flip_simulation", "ocean_fx", "rbd_simulation", "mpm_solver",
         "mpm_production_workflows", "rag_dop_checkpoint", "rag_dop_common_errors", "rag_dop_data_tree",
         "rag_dop_python_pattern", "rag_dop_rbd_setup", "rag_dop_simulation_guard", "rag_dop_solver_creation",
         "rag_dop_wiring_order")
CONTEXTS = ("Sop", "Dop", "Object", "Lop", "Top", "Driver", "Vop", "TopNet")
_TYPE_NOTE = re.compile(r"(\w+): ([a-z][\w:.]*)")
_NODE = re.compile(r"^Node: `([\w:.]+)`")
_ROW = re.compile(r"^(?:\| *|[-*] +)`([\w#]+)`")
_ENDS = ("", *"xyzwrgba1234")


@lru_cache(None)
def _types():
    out = {}
    for context in CONTEXTS:
        for name, spec in json.loads((CATALOG / f"{context}.json").read_text(encoding="utf-8"))["types"].items():
            for key in {name, re.sub(r"::\d[\d.]*$", "", name)}:
                out.setdefault(key, []).append(spec)
    return out


def _parm(type_name, name):
    """The parameter's record, by its name, a component's (tx) or one entry's (objpath1). None when there is none."""
    for spec in _types().get(type_name, ()):
        for parm in spec.get("parms", ()):
            said = re.escape(parm["name"]).replace(r"\#", r"\d+")
            if name == parm["name"] or re.fullmatch(said + "[%s]?" % "".join(_ENDS), name):
                return parm
    return None


def _code_faults(text):
    for block in re.finditer(r"```python\n(.*?)```", text, re.S):
        first = text[:block.start(1)].count("\n")
        try:
            tree = ast.parse(block[1])
        except SyntaxError as error:
            yield first + (error.lineno or 0), f"Python that doesn't parse: {error.msg}"
            continue
        types = {v: t for line in block[1].splitlines() if "#" in line
                 for v, t in _TYPE_NOTE.findall(line.split("#", 1)[1]) if t in _types()}
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and node.value in calls and node.value.func.attr == "createNode":
                made = node.value.args[0]
                if isinstance(made, ast.Constant):
                    types.update({ast.unparse(t): made.value for t in node.targets})
        for call in calls:
            line, what, on = first + call.lineno, call.func.attr, ast.unparse(call.func.value)
            said = call.args[0].value if call.args and isinstance(call.args[0], ast.Constant) else None
            if what == "createNode" and said is not None and said not in _types():
                yield line, f"no node type {said}"
            elif what in ("parm", "parmTuple") and isinstance(said, str):
                if on not in types:
                    yield line, f"{on}.{what}({said!r}): say which node type {on} is, as in '# {on}: vellumsolver'"
                elif types[on] in _types() and _parm(types[on], said) is None:
                    yield line, f"{types[on]} has no parameter {said}"
            elif what == "setInput" and types.get(on) in _types():
                most = max(s["max_inputs"] for s in _types()[types[on]])
                if isinstance(said, int) and said >= most:
                    yield line, f"{types[on]} has {most} inputs, not {said + 1}"
                if len(call.args) == 3 and isinstance(call.args[2], ast.Constant):
                    source = types.get(ast.unparse(call.args[1]))
                    if source in _types() and call.args[2].value >= max(s["max_outputs"] for s in _types()[source]):
                        yield line, f"{source} has no output {call.args[2].value + 1}"
                    if types[on] == "vellumsolver" and (source or "").startswith("vellum") and said != call.args[2].value:
                        yield line, "the Vellum streams go straight across: output 1 to input 1, 2 to 2, 3 to 3"
            elif what == "set" and isinstance(call.func.value, ast.Call) and isinstance(said, str):
                inner = call.func.value
                on = ast.unparse(inner.func.value) if isinstance(inner.func, ast.Attribute) else ""
                name = inner.args[0].value if inner.args and isinstance(inner.args[0], ast.Constant) else ""
                parm = _parm(types.get(on, ""), name) if name else None
                if parm and parm["type"] == "Menu" and parm.get("menu_tokens") and said not in parm["menu_tokens"]:
                    yield line, f"{types[on]} {name} has no choice {said!r}"


def _table_faults(text):
    node = None
    for number, line in enumerate(text.splitlines(), 1):
        if line.startswith("#"):
            node = None
        said = _NODE.match(line)
        if said:
            node = said[1]
            if node not in _types():
                yield number, f"no node type {node}"
        row = _ROW.match(line)
        if row and node in _types() and _parm(node, row[1]) is None:
            yield number, f"{node} has no parameter {row[1]}"


@pytest.mark.parametrize("page", PAGES)
def test_a_simulation_page_names_only_what_houdini_has(page):
    text = (SKILLS / f"{page}.md").read_text(encoding="utf-8")
    faults = sorted({*_code_faults(text), *_table_faults(text)})
    assert not faults, "\n".join(f"{page}.md:{line}: {what}" for line, what in faults)


def _topics():
    index = json.loads(TOPICS.read_text(encoding="utf-8"))
    return {name: topic for name, topic in index.items()
            if isinstance(topic, dict) and topic.get("reference_file", name) in PAGES}


def test_topic_texts_name_only_what_houdini_has():
    """The short text the chat model gets first: every node in a chain, and every word with an underscore."""
    parms = {p["name"].rstrip("#") for specs in _types().values() for s in specs for p in s.get("parms", ())}
    faults = []
    for name, topic in _topics().items():
        said = topic.get("description", "")
        chain = {end for pair in re.findall(r"\b([a-z]\w+)(?: \([^)]*\))? -> ([a-z]\w+)", said) for end in pair
                 if end not in ("mesh", "volumes")}
        faults += [f"{name}: no node type {w}" for w in chain if w not in _types()]
        faults += [f"{name}: {w} is no node or parameter" for w in re.findall(r"\b[a-z]+_[a-z_]+\b", said)
                   if w not in _types() and w not in parms]
    assert not faults, "\n".join(faults)


def test_a_page_opens_with_something_to_use():
    """The lookup hands over a page's first 500 characters, so a list of search words there is all the model reads."""
    lists = [page for page in PAGES
             if "## Triggers" in (SKILLS / f"{page}.md").read_text(encoding="utf-8")[:500]]
    assert not lists


def test_the_test_finds_each_kind_of_fault():
    code = """```python
a = geo.createNode("vellumcollider")
c = geo.createNode("vellumconstraints")
c.parm("selfcollisions").set(1)
c.parm("constrainttype").set("silk")
s = geo.createNode("vellumsolver")
s.setInput(2, c, 1)
s.setInput(9, c)
other.parm("niter").set(3)
s.parm("niter").set(3)
```
Node: `vellumsolver`
| `constraintiterations` | |
| `niter` | |
"""
    said = [what for _line, what in (*_code_faults(code), *_table_faults(code))]
    assert len(said) == 7, said
