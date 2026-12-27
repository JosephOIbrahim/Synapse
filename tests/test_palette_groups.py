"""Commands in the order a CG supervisor works (2026-12-27): every row has one place, and none is lost."""
import json
from types import SimpleNamespace

import pytest

import palette_rows
from synapse.panel import palette_groups as groups
from synapse.panel.command_palette import rank_rows


@pytest.fixture(scope="module")
def rows():
    # Without Qt the three Ask rows are missing; they live in the panel's own module.
    ask = [dict(domain="Commands", title=t, desc="", send=t + " it.", destructive=False, group="ASK", head="Ask", order=i)
           for i, t in enumerate(("Explain", "Fix", "Optimize"))]
    return [r for r in palette_rows.load_rows() if r["title"] not in ("Explain", "Fix", "Optimize")] + ask


@pytest.fixture(scope="module")
def placed(rows):
    return groups.arrange(rows)


def test_every_row_has_exactly_one_place(rows, placed):
    old = sorted(r["send"] for r in rows)
    assert sorted(r["send"] for r in placed if r["send"] not in groups.LINES) == old
    assert sorted(r["send"] for r in placed if r["send"] in groups.LINES) == sorted(groups.LINES)
    by_group = [r for g in range(len(groups.GROUPS)) for r in groups.browse(placed, g)]
    assert by_group == placed, "the groups follow each other and hold everything"


def test_every_front_row_and_every_named_tool_is_there(rows, placed):
    assert [r["key"] for r in placed if r["front"]] == [key for _g, key, _t, _w in groups.FRONT]
    tools = {groups.tool_of(r) for r in rows} - {""}
    known = set(groups._TOOLS) | {key for _g, key, _t, _w in groups.FRONT}
    assert not tools - known, "place these in palette_groups"
    assert not set(groups._TOOLS) - tools, "these are gone or the model may not use them"
    titles = {r["title"] for r in rows}
    assert not set(groups.OTHERS) - titles, "gone or renamed"


def test_no_two_rows_have_the_same_name(placed):
    names = [r["title"] for r in placed]
    assert len(names) == len(set(names)), sorted(n for n in names if names.count(n) > 1)


def test_a_group_opens_on_its_front_rows(placed):
    for g, (_word, head) in enumerate(groups.GROUPS):
        shown = groups.browse(placed, g)
        front = [r["front"] for r in shown]
        assert front == sorted(front, reverse=True) and front[0], head
        assert {r["head"] for r in shown if r["front"]} == {head}
        heads = [r["head"] for r in shown]
        assert len([h for i, h in enumerate(heads) if i == 0 or heads[i - 1] != h]) == len(set(heads)), head


def test_the_old_names_still_find_their_rows(rows, placed):
    for row in rows:
        found = rank_rows(row["title"].lower(), placed)
        first = [r["send"] for r in found if row["title"] in (r["title"], *r["finds"])]
        assert row["send"] in first, row["title"]


@pytest.mark.parametrize("asked,key", [
    ("light hits", "houdini_configure_light_linking"), ("take back", "/take-back"), ("undo", "line:undo that"), ("api key", "line:connect models"),
    ("is the cache stale", "line:is the cache up to date?"), ("rim light", "synapse_light_by_role"),
    ("what is broken in this scene", "/report"), ("fireflies", "synapse_validate_frame")])
def test_plain_words_find_a_row(placed, asked, key):
    assert rank_rows(asked, placed)[0].get("key") == key


def test_each_line_is_one_that_the_panel_answers():
    """The same reader and the same made-up scene as the examples on the help page."""
    import test_help_page_honest as honest
    from synapse.prompts import reader
    want = {"mark this look": "shot_mark", "add a camera": "camera", "tidy this network": "flow",
            "how is the render going?": "render_status", "cancel the render": "render_cancel", "cache the sim": "cache_start",
            "how is the cache going?": "cache_status", "is the cache up to date?": "cache_check",
            "switch the model": "open_model_picker", "connect models": "open_connect_models",
            "where does my work go?": "see_connection_details", "doctor": "run_doctor", "bigger text": "text_larger",
            "help": "open_help"}
    for line, action in want.items():
        got = reader.read(line, honest._scene())
        assert got.action == action and got.route in (reader.ACT, reader.ASK) and not got.asks, (line, got)
    # Two are read by parts of their own, before and after that reader.
    assert set(groups.LINES) - set(want) == {"undo that", "what have we decided so far?"}


def test_without_the_reader_no_row_is_a_typed_line(rows):
    assert not any(r["send"] in groups.LINES for r in groups.arrange(rows, answers=False))


def test_a_new_tool_is_placed_by_what_it_does():
    def row(tool, destructive=False):
        return dict(domain="x", title=tool, desc="", send="Use the `%s` tool." % tool, destructive=destructive, group="TOOLS")
    place = {r["title"]: r["place"] for r in groups.arrange(
        [row("houdini_new_read"), row("houdini_new_edit", True), row("tops_new")], answers=False)}
    assert place == {"houdini_new_read": groups.READ, "houdini_new_edit": groups.DIRECT, "tops_new": groups.RENDER}


def _node(name, where="Lop"):
    return SimpleNamespace(type=lambda: SimpleNamespace(
        nameComponents=lambda: ("", "", name, "2.0"), category=lambda: SimpleNamespace(name=lambda: where)))


@pytest.mark.parametrize("nodes,kind", [
    ([], ""), ([_node("light")], "light"), ([_node("domelight")], "light"), ([_node("hlight", "Object")], "light"),
    ([_node("lightlinker")], "node"), ([_node("light"), _node("distantlight")], "light"),
    ([_node("light"), _node("camera")], "nodes"), ([_node("camera")], "camera"), ([_node("cam", "Object")], "camera"),
    ([_node("filecache", "Sop")], "cache"), ([_node("usdrender_rop")], "render"), ([_node("karma", "Driver")], "render"),
    ([_node("genericgenerator", "Top")], "top"), ([_node("hairgen", "Sop")], "groom"), ([_node("box", "Sop")], "node"),
    ([_node("materiallibrary")], "material")])
def test_what_is_selected(nodes, kind):
    assert groups.kind_of(nodes) == kind


def test_the_selection_adds_rows_and_moves_none(placed):
    before = json.dumps(placed, default=str)
    for kind, (head, keys) in groups.SELECTED.items():
        top = groups.for_selection(placed, kind)
        assert [r["key"] for r in top] == list(keys), kind
        assert {r["head"] for r in top} == {head}
    assert groups.for_selection(placed, "") == []
    assert json.dumps(placed, default=str) == before


def test_only_what_cannot_be_taken_back_is_loud(placed):
    said = {r.get("key") or groups.tool_of(r): groups.effect(r) for r in placed}
    assert {k for k, (_w, heavy) in said.items() if heavy} == {
        "line:cancel the render", "tops_cancel_cook", "houdini_delete_node", "tops_dirty_node"}
    assert said["houdini_create_material"] == said["synapse_light_by_role"] == ("edits", False)
    assert said["/check"] == said["/report"] == said["houdini_get_parm"] == ("", False)
    assert all(groups.effect(r)[0] for r in placed if r["destructive"])
    assert {w for w, _heavy in said.values()} - {""} == set(groups.SAYS)
