"""5.111 "No dead ends", part A: what the panel offers either works or isn't there."""
import pytest

from palette_rows import load_rows
from test_panel_faces import _HAVE_QT, _make_panel
from test_prompt_panel import panel  # noqa: F401 -- the typed-line fixture

from synapse.panel import command_palette as palette
from synapse.panel import worker_policy
from synapse.routing.recipes import RecipeRegistry

qt = pytest.mark.skipif(not _HAVE_QT, reason="PySide unavailable")

SAVED = ("pyro_source_setup", "pyro_fire_sim", "vellum_cloth_sim", "vellum_wire_sim", "dop_network_setup")
TITLES = ("Pyro source", "Pyro fire simulation", "Vellum cloth simulation", "Vellum wire simulation",
          "DOP network", "Basic Pyro Simulation")
EVERY_OTHER_MODE = [None, "standard", "proposal", "strict", "nonsense"]


def _mode(monkeypatch, mode):
    monkeypatch.delenv("SYNAPSE_WORKER_PROFILE", raising=False)
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_MODE", raising=False)
    if mode:
        monkeypatch.setenv("SYNAPSE_WORKER_TOOL_MODE", mode)


def _hda_menu_item(p):
    return [a for a in p._build_overflow_menu().actions() if a.text().startswith("Build HDA")]


# --------------------------------------------------------------------- A1
@qt
@pytest.mark.parametrize("mode", EVERY_OTHER_MODE)
def test_no_build_hda_where_the_tool_is_refused(panel, monkeypatch, mode):
    from synapse.panel import prompt_drive
    _mode(monkeypatch, mode)
    assert not worker_policy.is_tool_advertised_for_worker("houdini_hda_package")
    assert not _hda_menu_item(panel)
    for line in ("build hda", "open hda"):
        del panel.said[:]
        panel._send(line)
        assert panel.said == [prompt_drive.NO_HDA], line
        assert panel._converse_stack.currentIndex() == 0, line


@qt
def test_build_hda_stays_in_unrestricted_mode(panel, monkeypatch):
    from synapse.panel import prompt_drive
    _mode(monkeypatch, "unrestricted")
    [item] = _hda_menu_item(panel)
    item.trigger()
    assert panel._converse_stack.currentIndex() == 1
    panel._converse_stack.setCurrentIndex(0)
    panel._send("build hda")
    assert panel._converse_stack.currentIndex() == 1
    assert prompt_drive.NO_HDA not in panel.said


# --------------------------------------------------------------------- A2
@qt
def test_commands_search_finds_no_untested_simulation():
    from synapse.panel.tool_palette import ToolPalette
    pal = ToolPalette()

    def found(word):
        pal._search.setText(word)
        return {pal._list.item(i).text() for i in range(pal._list.count())}

    try:
        for word in ("pyro", "vellum", "fire", "cloth", "wire", "dop"):
            shown = found(word)
            for title in TITLES:
                assert not any(title in row for row in shown), (word, title)
        for title in ("Sand pile", "Soft-body drop"):
            assert any(title.lower() in row.lower() for row in found(title)), title
    finally:
        pal.deleteLater()


def test_the_command_rows_drop_the_six_and_keep_the_two():
    labels = {e.label for e in palette.build_palette_entries(force_rebuild=True)}
    assert not labels & set(TITLES)
    assert {"Sand pile", "Soft-body drop"} <= labels


# --------------------------------------------------------------------- A3
def test_each_hidden_saved_recipe_is_left_out_with_a_reason():
    saved = {r.name for r in RecipeRegistry().recipes}
    for name in SAVED:
        assert name in saved, name                      # the recipe itself stays
        assert name not in palette.RECIPE_TITLES, name
        assert palette.DROPPED_RECIPES.get(name), name


def test_basic_pyro_is_left_out_with_a_reason():
    from synapse.panel.recipe_book import RECIPES
    assert "pyro_basic" in RECIPES["volumes"]           # the recipe data stays
    assert palette.DROPPED_BOOK_RECIPES.get("volumes/pyro_basic")
    books = {"%s/%s" % (c, n) for c, rs in RECIPES.items() for n in rs}
    assert set(palette.DROPPED_BOOK_RECIPES) <= books


# --------------------------------------------------------------------- the walk
WALKED = {"Copernicus pixel sort", "Copernicus reaction-diffusion", "Cops Pixel Sort", "Cops Reaction Diffusion",
          "Render: Draft", "Render: Preview", "Render: Production",
          "FK Chain", "IK Chain", "FK/IK Blend", "Autorig Biped", "Custom APEX Deformer", "Control Shape Setup",
          "Constraint Setup", "KineFX to APEX Migration"}


def test_the_fifteen_rows_the_walk_found_are_gone_and_their_neighbours_stay():
    palette.build_palette_entries(force_rebuild=True)
    titles = {row["title"] for row in load_rows()}
    assert not titles & WALKED
    assert {"Open the render workspace", "Copernicus growth", "Copernicus noise texture", "Copernicus wet map",
            "Copernicus stylized look", "Copernicus stamp scatter", "Explain this APEX graph",
            "Trace APEX evaluation order", "How APEX rigging works", "Move a KineFX rig to APEX",
            "Find out why a TOP node failed", "Material: Glass"} <= titles


@qt
def test_the_rows_read_without_qt_are_the_rows_the_panel_shows():
    from synapse.panel.tool_palette import _load_entries
    assert load_rows() == _load_entries() and any(row["group"] == "ASK" for row in load_rows())


def test_every_apex_recipe_is_listed_or_left_out_with_a_reason():
    from synapse.panel.apex_recipes import APEX_RECIPES
    assert set(palette.DROPPED_APEX_RECIPES) == set(APEX_RECIPES)      # the recipe data stays
    assert all(palette.DROPPED_APEX_RECIPES.values())


def test_a_tool_left_out_of_commands_is_still_the_models():
    from synapse.panel.worker_policy import is_tool_advertised_for_worker
    assert all(palette.DROPPED_TOOL_ROWS.values()) and all(palette.DROPPED_RENDER_TIERS.values())
    assert all(is_tool_advertised_for_worker(name) for name in palette.DROPPED_TOOL_ROWS)
