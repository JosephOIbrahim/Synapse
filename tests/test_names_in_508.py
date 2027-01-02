"""Every node type and setting that SYNAPSE's code and reference pages name exists in Houdini 22.0.508.

Recipes have no exceptions. Other code and the pages have a list that may only get shorter: the pages' list
(rag/documentation/_metadata/missing_names.json) is also what the lookup reads, so that a passage says which of
its names are old. After repairing a page, run this file with SYNAPSE_WRITE_NAMES=1 to shorten that list.
"""
from __future__ import annotations

import ast
import json
import os

import pytest

import h22_names as names
from synapse.panel.prompt_to_hda import HDA_RECIPES as PANEL_RECIPES
from synapse.panel.recipe_book import RECIPES as BOOK
from synapse.routing.hda_recipes import CONTEXT_TO_CATEGORY, HDA_RECIPES
from synapse.routing.knowledge import KnowledgeIndex
from synapse.routing.recipes import RecipeRegistry

CODE = names.ROOT / "python" / "synapse"
MISSING = names.ROOT / "rag" / "documentation" / "_metadata" / "missing_names.json"

# Tried on purpose, each beside a name that does exist or only when the node has it.
TRIED = {
    "mcp/tool_impls/solaris/component_builder.py": {"no node type componentbuilder"},  # asked for before it's used
    "server/handlers_usd.py": {"reference/sublayer has no setting loppath"},           # a render node's, by category
    "validation/solaris/verify_set_purpose.py": {"componentgeometry has no setting purpose"},  # proves it's absent
    "worldlabs/importer.py": {"gltf has no setting file", "gltf has no setting filename"},     # after gltffile
    "server/handlers_cops.py": {
        "bright/colorcorrect has no setting gain", "file has no setting channel", "file has no setting plane",
        *("edge/edgedetect/limit/quantize has no setting " + n for n in ("data_type", "depth", "kernelcode", "kernelname")),
    },
}
# The node gets its Karma settings when it's made, so Houdini's list doesn't hold them: not known to be wrong.
UNKNOWN = {"character_cloth_setup": {"rendergeometrysettings has no setting " + n for n in
                                     ("xn__karmasubdivisionmesh_control_kfb", "xn__karmasubdivisionmesh_beb")}}
# Wrong, not repaired yet.
OPEN = {
    # Protected code: only reported.
    "server/handlers_tops/render_sequence.py": {
        "genericgenerator has no setting pythonscript", "partitionbyattribute has no setting partitionattribute",
        *("ropfetch has no setting " + n for n in ("f1", "f2", "f3", "pdg_framerange")),
    },
}


def _recipe_faults(recipe):
    if "node_graph" in recipe:
        nodes, promoted = recipe["node_graph"], recipe.get("promote_parameters", [])
    else:
        nodes, promoted = recipe["nodes"], recipe.get("promoted_parms", [])
    category = recipe.get("category") or CONTEXT_TO_CATEGORY[recipe["context"]]
    held = json.loads((names.CATALOG / f"{category}.json").read_text(encoding="utf-8"))["types"]
    kinds = {n["name"]: n["type"] for n in nodes}
    set_here = [(n["type"], parm, value) for n in nodes for parm, value in n.get("parms", {}).items()]
    asked = [(kinds.get(p["node"]), p["parm"], None) for p in promoted]
    presets = [(t, parm, value) for tier in recipe.get("quality_presets", {}).values() for parm, value in tier.items()
               for t in kinds.values() if t != "null"]
    wrong = [f"no {category} type {t}" for t in kinds.values() if t not in held and t not in names.types()]
    for node_type, parm, value in set_here + asked + presets:
        if node_type is None or names.setting(node_type, parm) is None:
            wrong.append(f"{node_type} has no setting {parm}")
        elif names.choice_fault(node_type, parm, value):
            wrong.append(names.choice_fault(node_type, parm, value))
    ends = {end for a, b, _ in recipe.get("connections", []) for end in (a, b) if not end.startswith("__input")}
    return wrong + [f"wire to a node that isn't made: {end}" for end in ends - set(kinds)]


@pytest.mark.parametrize("recipe", [pytest.param(r, id=f"{where}-{key}") for where, book in
                                    (("hda", HDA_RECIPES), ("panel", PANEL_RECIPES)) for key, r in book.items()])
def test_an_asset_recipe_sets_only_what_its_nodes_have(recipe):
    assert not _recipe_faults(recipe)


def test_the_recipe_book_names_only_what_houdini_has():
    code = [text for shelf in BOOK.values() for recipe in shelf.values() for text in recipe.values()
            if isinstance(text, str)]
    assert code and not {n for text in code for n in names.page_names(text)}


@pytest.mark.parametrize("recipe", [pytest.param(r, id=r.name) for r in RecipeRegistry().recipes])
def test_a_saved_recipes_code_names_only_what_houdini_has(recipe):
    wrong = {n for step in recipe.steps for text in step.payload_template.values() if isinstance(text, str)
             for n in names.string_faults(text)}
    assert wrong == UNKNOWN.get(recipe.name, set())


def test_code_names_only_what_houdini_has():
    allowed, wrong, gone = {**TRIED, **OPEN}, {}, {}
    for path in sorted(CODE.rglob("*.py")):
        at = path.relative_to(CODE).as_posix()
        if at.startswith("_vendor/"):
            continue
        found = names.file_faults(path)
        if found - allowed.get(at, set()):
            wrong[at] = sorted(found - allowed.get(at, set()))
        if allowed.get(at, set()) - found:
            gone[at] = sorted(allowed[at] - found)
    assert not wrong, f"names Houdini 22.0.508 doesn't have: {wrong}"
    assert not gone, f"repaired, so take them off the list in this file: {gone}"


def test_the_pages_old_names_are_listed_and_no_new_ones_come_in():
    found = {p.stem: names.page_names(p.read_text(encoding="utf-8")) for p in sorted(names.PAGES.glob("*.md"))}
    found = {page: old for page, old in found.items() if old}
    if os.environ.get("SYNAPSE_WRITE_NAMES"):
        MISSING.write_text(json.dumps({"build": "22.0.508", "pages": found}, indent=1) + "\n", encoding="utf-8")
    listed = json.loads(MISSING.read_text(encoding="utf-8"))["pages"]
    new = {page: sorted(set(old) - set(listed.get(page, ()))) for page, old in found.items()}
    assert not any(new.values()), f"names Houdini 22.0.508 doesn't have: { {p: n for p, n in new.items() if n} }"
    assert listed == found, "repaired names are still listed: run this test with SYNAPSE_WRITE_NAMES=1"


@pytest.fixture(scope="module")
def index():
    return KnowledgeIndex(str(names.ROOT / "rag"))


def test_a_passage_says_which_of_its_names_are_old(index):
    page = names.PAGES / "crowds.md"
    said = index._not_here("crowds", page.read_text(encoding="utf-8"))
    assert "22.0.508" in said and "avoidanceforce" in said and len(said) < 300
    assert index._not_here("crowds", "agent.setInput(0, source)") == ""
    assert index._not_here("lighting", "nothing old here") == ""


@pytest.mark.parametrize("code, wrong", [
    ("k = s.createNode('karmarendersettings')\nk.parm('karma:global:pathtracedsamples').set(64)",
     {"karmarendersettings has no setting karma:global:pathtracedsamples"}),
    ("k = s.createNode('karmarendersettings')\nk.parm('engine').set('XPU')", {"karmarendersettings engine has no choice 'XPU'"}),
    ("m = s.createNode('mountain')\nm.parm('freq').set(2)", {"mountain has no setting freq"}),  # the older version had it
    ("m = s.createNode('mountain::2.0')\nm.parm('elementsize').set(2)", set()),
    ("e = s.createNode('editproperties::2.0')", {"no node type editproperties::2.0"}),
    ("k = s.createNode('karmarendersettings')\nk.parm('resolutionx').set(1920)", set()),
])
def test_the_check_reads_code_as_createnode_would(code, wrong):
    assert names.faults(ast.parse(code)) == wrong
