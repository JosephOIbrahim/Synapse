"""Node types and parameters as Houdini 22.0.508 listed them (rag/catalog). Unknown ones raise."""
from __future__ import annotations

import functools
import json
import re

from ._strict import ROOT

CATALOG = ROOT / "rag/catalog/h22.0.508"


@functools.lru_cache(maxsize=None)
def types(category: str) -> dict:
    path = CATALOG / f"{category}.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))["types"]


def _version(name: str) -> tuple:
    last = name.split("::")[-1]
    try:
        return tuple(int(x) for x in last.split("."))
    except ValueError:
        return ()


def resolve(category: str, name: str) -> str:
    """The type createNode(name) makes. An unversioned name gives the newest version."""
    table = types(category)
    versions = [k for k in table if k.startswith(name + "::") and _version(k)
                and k.count("::") == name.count("::") + 1]
    if versions:
        return max(versions, key=_version)
    if name in table:
        return name
    raise KeyError(f"no {category} node type '{name}' in the 22.0.508 catalog")


def components(spec: dict, name: str) -> list:
    """Names of the parameters that make up one template, as size -> sizex, sizey, sizez."""
    count = spec.get("num_components", 1)
    if count == 1:
        return [name]
    label, raw = str(spec.get("label", "")).lower(), spec["name"]
    if raw.endswith("#v") or raw in ("value", "default", "divrate"):
        return [f"{name}{i + 1}" for i in range(count)]
    if count <= 4 and ("color" in label or raw.endswith("color")):
        return [name + c for c in "rgba"[:count]]
    if count <= 4:
        return [name + c for c in "xyzw"[:count]]
    return [f"{name}{i + 1}" for i in range(count)]


def instance_of(template_name: str, name: str):
    """If ``name`` is one entry of the multiparm template 'filepath#', its number."""
    if "#" not in template_name:
        return None
    pattern = re.escape(template_name).replace("\\#", "(\\d+)")
    found = re.fullmatch(pattern, name)
    return int(found.group(1)) if found else None
