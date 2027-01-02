"""Which tools a small local model is shown for a request."""
import json
import re

import pytest

from palette_rows import load_rows
from test_panel_faces import _HAVE_QT

from synapse.panel import turn_tools as tt, worker_policy as wp
from synapse.panel.tool_bridge import get_anthropic_tools_for_worker


@pytest.fixture()
def full(monkeypatch):
    for name in ("SYNAPSE_WORKER_TOOL_ALLOWLIST", "SYNAPSE_WORKER_TOOL_MODE", "SYNAPSE_WORKER_TOOL_GATEWAY", "SYNAPSE_TURN_TOOLS"):
        monkeypatch.delenv(name, raising=False)
    return get_anthropic_tools_for_worker()


def shown(full, *lines):
    messages = [{"role": "user", "content": line} for line in lines]
    return [t["name"] for t in tt.fit(full, wp.fit_roster_to_window(full, 16384), messages)]


@pytest.mark.parametrize("line, tool", [
    ("why did my TOP network fail?", "tops_diagnose"), ("which work items failed in topnet1", "tops_get_work_items"),
    ("connect these two COPs", "cops_connect"), ("build a copernicus noise texture", "cops_procedural_texture"),
    ("keyframe the lamp at frame 10", "houdini_set_keyframe"), ("add a variant set to the chair", "houdini_manage_variant_set"),
    ("reference /assets/chair.usd into the stage", "houdini_reference_usd"),
    ("link the rim light only to the chair with light linking", "houdini_configure_light_linking"),
    ("find all mesh prims", "houdini_query_prims"), ("use wood_albedo.exr on the table", "houdini_create_textured_material"),
    ("is this ready to render?", "synapse_assess_render_ready"), ("add an explode control to the rig", "synapse_add_explode_control"),
    ("what should I cache here?", "synapse_assess_cache"),
])
def test_a_topic_brings_its_tools_inside_the_budget(full, line, tool):
    names = shown(full, line)
    assert tool in names
    tools = tt.fit(full, wp.fit_roster_to_window(full, 16384), [{"role": "user", "content": line}])
    assert len(json.dumps(tools)) <= tt.BUDGET
    assert {"synapse_inspect_scene", "synapse_inspect_node", "houdini_set_parm", "houdini_create_node", "houdini_connect_nodes",
            "synapse_knowledge_lookup", "synapse_recall"} <= set(names)


@pytest.mark.parametrize("line", ["add a sphere", "why is the chair dark?", "make it red", "raise the top light a little"])
def test_a_request_with_no_topic_gets_the_light_tool_in_the_layout_tools_place(full, line):
    short = wp.fit_roster_to_window(full, 16384)
    had, now = ([t["name"] for t in tools] for tools in (short, tt.fit(full, short, [{"role": "user", "content": line}])))
    assert now == ["synapse_place_light" if name == "houdini_layout_network" else name for name in had]


def test_a_request_to_tidy_gets_the_same_list(full):
    short = wp.fit_roster_to_window(full, 16384)
    assert tt.fit(full, short, [{"role": "user", "content": "tidy this up"}]) is short


@pytest.mark.parametrize("line", ["put a light on top of the table", "a top light please"])
def test_a_top_light_is_no_tops_question(full, line):
    extra = {t["name"] for t in tt.fit(full, wp.fit_roster_to_window(full, 16384), [{"role": "user", "content": line}])} - set(wp.COMPACT_WORKER_TOOLS)
    assert extra == {"synapse_place_light"}


def test_every_topic_tool_is_one_the_panel_allows(full):
    names = {t["name"] for t in full}
    assert {n for _, tools in tt._TOPICS for n in tools} <= names
    assert set(tt._ROOM) <= set(wp.COMPACT_WORKER_TOOLS)


def test_all_topics_at_once_still_fit(full):
    line = "tops cops keyframe variants payload light linking prims with a primvar on the stage textured render-ready viewport note hda"
    tools = tt.fit(full, wp.fit_roster_to_window(full, 16384), [{"role": "user", "content": line}])
    assert len(json.dumps(tools)) <= tt.BUDGET and "synapse_inspect_scene" in {t["name"] for t in tools}


def test_a_follow_up_keeps_the_topic_and_tool_results_are_not_read(full):
    short = wp.fit_roster_to_window(full, 16384)
    messages = [{"role": "user", "content": "keyframe the lamp at frame 10"},
                {"role": "user", "content": [{"type": "tool_result", "content": "a copernicus topnet"}]},
                {"role": "assistant", "content": "Done. pdg"}, {"role": "user", "content": "same again at 48"}]
    names = {t["name"] for t in tt.fit(full, short, messages)}
    assert "houdini_set_keyframe" in names and not {n for n in names if n.startswith(("cops", "tops"))}


def test_the_switch_and_the_attached_file_note(full, monkeypatch):
    assert tt.artist_lines([{"role": "user", "content": "[Context: /tmp/tops.usd]\nmake it red"}]) == ["make it red"]
    monkeypatch.setenv("SYNAPSE_TURN_TOOLS", "0")
    assert "tops_diagnose" not in shown(full, "why did my TOP network fail?")


@pytest.mark.skipif(not _HAVE_QT, reason="PySide unavailable")
def test_large_and_tiny_windows_are_left_alone(full):
    from synapse.panel.claude_worker import ClaudeWorker

    class Turn:
        _messages = [{"role": "user", "content": "why did my TOP network fail?"}]
    pick = ClaudeWorker.__dict__["_turn_tools"]
    for window in (None, 200_000, 8192):
        short = wp.fit_roster_to_window(full, window)
        assert pick(Turn(), full, short) is short
    assert "tops_diagnose" in {t["name"] for t in pick(Turn(), full, wp.fit_roster_to_window(full, 16384))}


def _rows():
    return [row["send"] for row in load_rows()]


def test_every_command_row_that_names_a_tool_shows_the_model_that_tool(full):
    """5.111: 73 of these rows named a tool that a small model wasn't shown."""
    named = [(line, re.match(r"Use the `(\w+)` tool", line)) for line in _rows()]
    named = [(line, found[1]) for line, found in named if found]
    assert len(named) > 80
    assert [tool for line, tool in named if tool not in shown(full, line)] == []
    for line, _tool in named:
        tools = tt.fit(full, wp.fit_roster_to_window(full, 16384), [{"role": "user", "content": line}])
        assert len(json.dumps(tools)) <= tt.BUDGET and "synapse_inspect_scene" in {t["name"] for t in tools}


@pytest.mark.parametrize("words, tool", [
    ("growth propagation", "cops_growth_propagation"), ("noise texture", "cops_procedural_texture"),
    ("stamp images", "cops_stamp_scatter"), ("stylization", "cops_stylize"), ("wetmap", "cops_wetmap"),
])
def test_each_copernicus_row_shows_synapses_own_build_and_a_network_for_it(full, words, tool):
    line = next(line for line in _rows() if words in line and "Copernicus" in line)
    names = shown(full, line)
    assert tool in names and "cops_create_node" in names
    assert "cops_create_network" in names


@pytest.mark.parametrize("line", ["stylize the cop's uniform material", "a cop badge with a noise bump", "stamp the cop badge"])
def test_a_police_cop_is_not_a_copernicus_build(full, line):
    assert "cops_create_network" not in shown(full, line)


@pytest.mark.parametrize("line, tool", [
    ("stylize it in a cop network", "cops_stylize"), ("a toon look in a COP net", "cops_stylize"),
    ("a wetmap with cop nodes", "cops_wetmap"), ("stamp these in cops", "cops_stamp_scatter"),
])
def test_an_artists_words_for_copernicus_still_get_the_build(full, line, tool):
    assert {tool, "cops_create_network"} <= set(shown(full, line))


def test_a_refused_tool_is_never_shown_by_naming_it(full):
    names = shown(full, "Use the `houdini_execute_python` tool and synapse_safe_render")
    assert not {"houdini_execute_python", "synapse_safe_render"} & set(names)


def test_a_tool_name_in_a_follow_up_gives_way_to_the_newer_line(full):
    names = shown(full, "Use the `tops_dirty_node` tool.", "keyframe the lamp at frame 10")
    assert "houdini_set_keyframe" in names and "tops_dirty_node" not in names
