"""5.108: every row on the panel's "/" list asks for something that can work.

The rows for saved recipes used to be titled from their trigger patterns, and
to send a description cut at 80 characters. Some rested on recipes that set
nodes or parameters Houdini 22.0.508 doesn't have. The node list these tests
read (rag/catalog/h22.0.508) was written by that build.
"""
import json
import re
from pathlib import Path

import pytest

from qt_stub_window import need_real_qt
from synapse.panel import command_palette as palette
from synapse.routing.recipes import RecipeRegistry

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def node_types():
    """{short type name: [(full name, node record)]} for every context."""
    found = {}
    for path in (ROOT / "rag/catalog/h22.0.508").glob("[A-Za-z]*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        nodes = data.get("types") or {}
        rows = nodes.items() if isinstance(nodes, dict) else ((n["name"], n) for n in nodes)
        for name, node in rows:
            if isinstance(node, dict):
                parts = name.split("::")
                for key in {name, parts[0], parts[1] if len(parts) > 1 else name, "::".join(parts[:2])}:
                    found.setdefault(key, []).append((name, node))
    return found


def _parms(node):
    names = set()
    for parm in node.get("parms", []):
        name, count = parm["name"], parm.get("num_components", 1)
        names.add(name)
        if count > 1:
            names |= {name + end for end in "xyzwrgba"} | {name + str(i) for i in range(1, count + 1)}
    return names


def _missing(node_types, made, parms):
    """Node types and parameters in ``made``/``parms`` that this build lacks."""
    wrong = [t for t in made if t not in node_types]
    for kind, parm in parms:
        numbered = re.sub(r"\d+$", "#", parm)
        if kind in node_types and not any({parm, numbered} & _parms(n) for _name, n in node_types[kind]):
            wrong.append("%s.%s" % (kind, parm))
    return wrong


#: These two set the /obj name in the branch for an /obj camera, after checking the context.
_EITHER = {"cam.focal"}


def _recipe_problems(recipe, node_types):
    made, parms = [], []
    for step in recipe.steps:
        payload = step.payload_template
        if step.action == "create_node" and payload.get("type"):
            made.append(payload["type"])
        code = payload.get("content") or payload.get("code") or ""
        if step.action != "execute_python" or not isinstance(code, str):
            continue
        seen = {}
        events = [(m.start(), "make", m[1], m[2]) for m in
                  re.finditer(r"(\w+)\s*=\s*[^\n]*?createNode\(\s*['\"]([^'\"{]+)", code)]
        events += [(m.start(), "parm", m[1], m[2]) for m in
                   re.finditer(r"(\w+)\.parm\(\s*['\"]([^'\"{]+)['\"]\s*\)", code)]
        for _at, what, var, name in sorted(events):
            if what == "make":
                seen[var] = name
                made.append(name)
            elif var in seen:
                parms.append((seen[var], name))
    return [w for w in _missing(node_types, made, parms) if w not in _EITHER]


def test_every_saved_recipe_is_listed_or_dropped_with_a_reason():
    names = {r.name for r in RecipeRegistry().recipes}
    assert not set(palette.RECIPE_TITLES) & set(palette.DROPPED_RECIPES)
    assert names == set(palette.RECIPE_TITLES) | set(palette.DROPPED_RECIPES)
    assert all(palette.DROPPED_RECIPES.values())


def test_no_listed_recipe_uses_a_node_or_parameter_this_build_lacks(node_types):
    wrong = {r.name: bad for r in RecipeRegistry().recipes if r.name in palette.RECIPE_TITLES
             for bad in [_recipe_problems(r, node_types)] if bad}
    assert not wrong, wrong


def test_the_check_does_find_a_stale_one(node_types):
    from types import SimpleNamespace as Made
    code = "sea = p.createNode('oceanspectrum')\nsea.parm('speed').set(15)\nsea.parm('windspeed').set(15)"
    stale = Made(steps=[Made(action="execute_python", payload_template={"code": code})])
    assert _recipe_problems(stale, node_types) == ["oceanspectrum.speed"]


def test_the_recipe_books_use_nodes_this_build_has(node_types):
    from synapse.panel.apex_recipes import APEX_RECIPES
    from synapse.panel.recipe_book import RECIPES
    books = {"%s/%s" % (c, n): r for c, rs in RECIPES.items() for n, r in rs.items()}
    books.update(APEX_RECIPES)
    wrong = {}
    for name, recipe in books.items():
        nodes = [n for n in recipe.get("nodes", []) if "type" in n]
        bad = _missing(node_types, [n["type"] for n in nodes],
                       [(n["type"], p) for n in nodes for p in n.get("parms", {})])
        if bad:
            wrong[name] = bad
    assert not wrong, wrong


@pytest.fixture(scope="module")
def rows():
    return [e for e in palette.build_palette_entries(force_rebuild=True) if e.category != "command"]


def test_rows_read_as_words_and_send_whole_requests(rows):
    titles = [e.label for e in rows if e.category != "vex"]
    assert len(titles) == len(set(titles)) and len(rows) > 80
    for entry in rows:
        assert not entry.label.startswith("/"), entry.label
        assert not set("<>\\[]{}|?") & set(entry.label), entry.label
        assert entry.request and not entry.request.startswith("/"), entry.label
        assert not entry.request.endswith("..."), entry.request


def test_a_row_that_needs_a_value_says_to_ask_for_it(rows):
    sends = {e.label: e.request for e in rows}
    assert "ask me for anything missing" in sends["Find out why a TOP node failed"]
    assert "ask me" not in sends["Lookdev scene"]


def test_the_panel_sends_the_whole_request(monkeypatch):
    need_real_qt()
    from synapse.panel import tool_palette
    sends = {row["title"]: row["send"] for row in tool_palette._load_entries()}
    assert "Quick preview render" not in sends      # the panel lets no model render
    assert sends["Lookdev scene"].endswith(".") and len(sends["Lookdev scene"]) > 30
    assert sends["VEX fit"] == "Explain fit in VEX, with a short example."


def test_only_the_light_rig_the_simulations_the_groom_and_modeling_rows_are_typed_actions(rows):
    """Typed by hand, SYNAPSE builds or reads these itself. Picked from the list, only the
    simulations, the groom rows and the modeling rows are; the light rig row goes to the model, as the others do."""
    from synapse.prompts import reader
    from synapse.prompts.world import World
    taken = [(e.label, got.action) for e in rows
             for got in [reader.read(e.request, World())] if got.route in (reader.ACT, reader.ASK)]
    assert taken == [("3-Point Light Rig", "light_rig"), ("Sand pile", "sim_setup"), ("Soft-body drop", "sim_setup"),
                     ("Fur on mesh", "fur_setup"), ("Groom check", "groom_check"),
                     ("Glass, bottle or bowl", "vessel"), ("Cut and bevel", "cut_and_bevel"), ("Model check", "model_check"),
                     ("Vellum cloth", "cloth_make"), ("Smoke", "smoke_make"), ("Fire", "fire_make")]
