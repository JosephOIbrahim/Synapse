"""The literal node types and parm names SYNAPSE writes, checked against one build's catalogue.

One extractor for two readers: tests/test_harden_catalog_conformance.py (the
ratchet on the recording build) and scripts/capture_houdini_build.py (what a new
build lost). Pure Python: no hou, no import of synapse.*.
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRODUCT = ROOT / "python" / "synapse"
_CREATE = {"createNode", "createOutputNode", "createInputNode"}
_PARM = {"parm", "parmTuple", "evalParm", "evalParmTuple"}


def load_catalog(catalog):
    """(all type names, all parm names, {type name: its parm names across categories and versions})."""
    types, parms, by_type = set(), set(), {}
    for path in sorted(Path(catalog).glob("*.json")):
        if path.name.startswith("_") or path.name == "apex_callbacks.json":
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        for name, record in (data.get("types") or {}).items():
            parts = name.split("::")
            # "light::2.0" -> "light"; "Labs::thing::1.0" -> "thing", "Labs::thing"
            core = [p for p in parts if not re.fullmatch(r"[\d.]+", p)]
            names = {name, core[-1], "::".join(core)}
            types |= names
            own = {p["name"] for p in record.get("parms") or []
                   if isinstance(p, dict) and isinstance(p.get("name"), str)}
            parms |= own
            for alias in names:
                by_type.setdefault(alias, set()).update(own)
    return types, parms, by_type


def scan_product():
    """Yield (kind, relative_path, literal) for every literal node type and parm name."""
    found = set()
    for path in sorted(PRODUCT.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if "/_vendor/" in rel or "/tests/" in rel:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args):
                continue
            first = node.args[0]
            if not (isinstance(first, ast.Constant) and isinstance(first.value, str) and first.value):
                continue
            if node.func.attr in _CREATE:
                found.add(("type", rel, first.value))
            elif node.func.attr in _PARM:
                found.add(("parm", rel, first.value))
        # Typed pass: inside one function, ``x = parent.createNode("t")`` followed
        # by ``x.parm("p")`` ties the parm name to that node type.
        for func in ast.walk(tree):
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            created = {}
            for node in ast.walk(func):
                if (isinstance(node, ast.Assign) and len(node.targets) == 1
                        and isinstance(node.targets[0], ast.Name)
                        and isinstance(node.value, ast.Call)
                        and isinstance(node.value.func, ast.Attribute)
                        and node.value.func.attr in _CREATE and node.value.args
                        and isinstance(node.value.args[0], ast.Constant)
                        and isinstance(node.value.args[0].value, str)):
                    created.setdefault(node.targets[0].id, set()).add(node.value.args[0].value)
            for node in ast.walk(func):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr in _PARM and node.args
                        and isinstance(node.func.value, ast.Name)
                        and len(created.get(node.func.value.id, ())) == 1
                        and isinstance(node.args[0], ast.Constant)
                        and isinstance(node.args[0].value, str)):
                    node_type = next(iter(created[node.func.value.id]))
                    found.add(("typed", rel, f"{node_type}.{node.args[0].value}"))
    return found


def parm_known(name, parms):
    if name in parms:
        return True
    # multiparm instances: "protogroupprims0" is catalogued as "protogroupprims#"
    templated = re.sub(r"\d+", "#", name)
    return templated in parms or re.sub(r"\d+$", "#", name) in parms


def current_misses(catalog, found=None):
    """The scanned names that ``catalog`` (one build's folder) does not hold."""
    types, parms, by_type = load_catalog(catalog)
    misses = set()
    for kind, rel, literal in (scan_product() if found is None else found):
        if kind == "type":
            known = literal in types
        elif kind == "parm":
            known = parm_known(literal, parms)
        else:  # typed: "<node type>.<parm>"; an unknown type is the "type" miss, not this one
            node_type, parm = literal.split(".", 1)
            known = node_type not in by_type or parm_known(parm, by_type[node_type])
        if not known:
            misses.add(f"{kind}|{rel}|{literal}")
    return misses
