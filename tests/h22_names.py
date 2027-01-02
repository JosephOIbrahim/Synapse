"""Reads node types and settings out of code and pages, and holds them against Houdini 22.0.508's own list.

A type without a version means its newest version, as createNode takes it. A name in a variable, or built
from pieces, isn't read. No hou, no synapse.
"""
from __future__ import annotations

import ast
import json
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "rag" / "catalog" / "h22.0.508"
PAGES = ROOT / "rag" / "skills" / "houdini21-reference"
_VERSION = re.compile(r"::(\d[\d.]*)$")
_ENDS = "[xyzwrgba1234]?"
_MAKES = ("createNode", "createOutputNode", "createInputNode")
_READS = ("parm", "parmTuple", "evalParm", "evalParmTuple")


def _version(name):
    said = _VERSION.search(name)
    return tuple(int(part) for part in said[1].split(".")) if said else (0,)


@lru_cache(None)
def types():
    """{type: [record per context]}, under the full name and, for the newest version, the bare one."""
    out = defaultdict(list)
    for path in sorted(CATALOG.glob("[A-Z]*.json")):
        newest = {}
        for name, spec in json.loads(path.read_text(encoding="utf-8")).get("types", {}).items():
            bare = _VERSION.sub("", name)
            if bare != name:
                out[name].append(spec)
            newest[bare] = max(newest.get(bare, ((), None)), (_version(name), spec), key=lambda pair: pair[0])
        for bare, (_, spec) in newest.items():
            out[bare].append(spec)
    return dict(out)


def _reads_as(name, parm):
    return re.fullmatch(re.escape(parm["name"]).replace(r"\#", r"\d+") + _ENDS, name)


@lru_cache(None)
def setting(node_type, name):
    """The setting's record by its name, a component's (tx) or one entry's (objpath1), or None."""
    found = [p for spec in types().get(node_type, ()) for p in spec.get("parms", ()) if p["name"] == name]
    found = found or [p for spec in types().get(node_type, ()) for p in spec.get("parms", ()) if _reads_as(name, p)]
    return found[0] if found else None


@lru_cache(None)
def _all_settings():
    names = {p["name"] for specs in types().values() for spec in specs for p in spec.get("parms", ())}
    return names, re.compile("|".join(sorted({re.escape(n).replace(r"\#", r"\d+") for n in names if "#" in n})))


@lru_cache(None)
def on_some_node(name):
    names, entries = _all_settings()
    return any(n in names or entries.fullmatch(n) for n in (name, name[:-1] if re.search("[xyzwrgba1234]$", name) else name))


def choice_fault(node_type, name, value):
    parm = setting(node_type, name)
    if parm and parm.get("menu_tokens") and isinstance(value, str) and "`" not in value and "$" not in value \
            and value not in parm["menu_tokens"]:
        return f"{node_type} {name} has no choice {value!r}"
    if parm and parm.get("type") == "Int" and isinstance(value, float) and value != int(value):
        return f"{node_type} {name} is a whole number, not {value!r}"
    return None


def _text(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def faults(tree):
    """What a piece of code names that 22.0.508 doesn't have, each as one line. A variable's type is read
    from the createNode call that filled it."""
    made, wrong = defaultdict(set), set()
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]

    def type_of(call):
        at = 1 if call.func.attr == "createInputNode" else 0
        return _text(call.args[at]) if call.func.attr in _MAKES and len(call.args) > at else None

    for call in calls:
        if type_of(call) and type_of(call) not in types():
            wrong.add(f"no node type {type_of(call)}")
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) \
                and isinstance(node.value.func, ast.Attribute) and type_of(node.value):
            for target in node.targets:
                made[ast.unparse(target)].add(type_of(node.value))

    def names(call):
        return (ast.unparse(call.func.value), _text(call.args[0])) if call.args else ("", None)

    for call in calls:
        on, name = names(call)
        known = [t for t in made[on] if t in types()]
        if call.func.attr in _READS and name and known and not any(setting(t, name) for t in known):
            wrong.add(f"{'/'.join(sorted(known))} has no setting {name}")
        inner = call.func.value
        if call.func.attr == "set" and call.args and isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute) \
                and inner.func.attr == "parm":
            on, name = names(inner)
            told = [choice_fault(t, name or "", _text(call.args[0])) for t in made[on] if t in types()]
            if told and all(told):
                wrong.add(told[0])
    return wrong


def _parse(text):
    """Code that a string holds, also when it is a template with doubled braces, or None."""
    template = re.sub(r"\{\w*(![rsa])?(:[^{}]*)?\}", "''", text.replace("{{", "\1").replace("}}", "\2"))
    for said in (text, template.replace("\1", "{").replace("\2", "}")):
        try:
            return ast.parse(said)
        except (SyntaxError, ValueError):
            continue
    return None


def file_faults(path):
    """A module's own code, and the code that its strings hold."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    wrong = faults(tree)
    for node in ast.walk(tree):
        wrong |= string_faults(_text(node) or "")
    return wrong


def string_faults(text):
    """The same for code in a string. A string that isn't whole code names nothing here."""
    held = _parse(text) if "createNode(" in text or "NodeType(" in text else None
    return faults(held) if held else set()


def page_names(text):
    """The types and settings that a page's code uses and no node in 22.0.508 has. A setting the page makes
    itself with a ParmTemplate, or spells in Houdini's encoded form (xn__), isn't one."""
    own = set(re.findall(r"ParmTemplate\(\s*['\"](\w+)['\"]", text))
    made = set(re.findall(r"create(?:Output)?Node\(\s*['\"]([\w:.]+)['\"]", text))
    used = set(re.findall(r"\.(?:parm|parmTuple|evalParm|evalParmTuple)\(\s*['\"]([\w:.]+)['\"]", text))
    return sorted({t for t in made if t not in types()}
                  | {n for n in used - own if not n.startswith("xn__") and not on_some_node(n)})
