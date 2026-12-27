"""A page or a list opens when a line asks for it, and never because the line holds its word.

The lines in ``data/prompts/page_lines.jsonl`` were written by someone who hasn't seen the code, in five
sets. Each set was scored once before anyone here read it, and then used to repair the reading.
Set 5 came last and nothing was changed after it: 0 of 160 everyday lines opened a page and 6 of
120 requests missed theirs. So a full mark on sets 1 to 4 says nothing about new lines.
"""
import collections
import json
from pathlib import Path

import pytest

from synapse.prompts import decisions, pages, reader
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, PRIM, Known

_ROWS = [json.loads(line) for line in (Path(__file__).parent / "data/prompts/page_lines.jsonl").read_text(encoding="utf-8").splitlines()]
_PAGE = {
    "open_updates": "updates", "open_commands": "commands", "run_doctor": "doctor", "open_model_picker": "models", "pick_model": "models",
    "open_connect_models": "connect", "see_connection_details": "connect", "open_setup_list": "setups", "open_render_workspace": "render",
    "open_saved_networks": "saved", "network_find": "saved", "open_help": "help", "text_larger": "text", "text_default": "text",
    "new_conversation": "new_chat", "restore_session": "restore", "scene_report": "report", "identify_selected": "selected",
    "spatial_read": "camera_path", "flow": "flow", "flow_across": "flow", "flow_down": "flow", "flow_compact": "flow",
    "wires_smooth": "wires", "wires_straight": "wires"}
_THINGS = (Known("/set/crate", PRIM, "Mesh"), Known("/set/tree", PRIM, "Mesh"), Known("/obj/geo1", NODE, "geo"),
           Known("/obj/geo1/filecache1", NODE, "filecache"), Known("/obj/geo1/box1", NODE, "box"))
_WORLDS = (World(things=_THINGS, network="/obj/geo1", selection=("/obj/geo1/box1",)),
           World(things=_THINGS, network="/stage", caches=("/obj/geo1/filecache1",), running=("/obj/geo1/filecache1",), cache_news=True))
_UNREAD = World(read=False)


def _opens(line: str) -> set:
    """Every page the line opens, in a few scenes and with the scene unread."""
    if decisions.read(line).kind == decisions.LIST:
        return {"decisions"}
    return {_PAGE.get(reader.read(line, world).action) for world in _WORLDS} - {None}


def test_no_everyday_line_opens_a_page():
    caught = [(row["line"], _opens(row["line"])) for row in _ROWS if row["want"] == "work"]
    assert len(caught) > 600
    assert [c for c in caught if c[1]] == []


def test_a_real_request_opens_its_page():
    asked = [row for row in _ROWS if row["want"] != "work"]
    missed = [(row["want"], row["line"]) for row in asked if _opens(row["line"]) != {row["want"]}]
    assert len(missed) * 20 <= len(asked), missed
    all_, gone = collections.Counter(row["want"] for row in asked), collections.Counter(want for want, _ in missed)
    assert not [want for want in all_ if gone[want] * 5 > all_[want]], missed


def test_a_request_never_opens_another_page():
    wrong = [(row["line"], _opens(row["line"])) for row in _ROWS if row["want"] != "work" and _opens(row["line"]) - {row["want"]}]
    assert wrong == []


@pytest.mark.parametrize("line", ["show me updates", "check for updates", "any updates?", "updates", "notifications pls", "open the alerts",
                                  "what did i miss while i was at lunch"])
def test_updates_open_also_before_the_scene_is_read(line):
    assert reader.might(line)
    for world in _WORLDS + (_UNREAD,):
        assert reader.read(line, world).action == "open_updates"


@pytest.mark.parametrize("line", [
    "the fence posts should update once i move the gate", "update the roughness on the door", "make the clones update with the source",
    "nothing updates when i drag the slider", "wire an update button on the hda", "alert me if the sim explodes",
    "clean up the edges on the model", "the manual says divisions, set it to 12", "the thread on the bolt is too coarse",
    "render the library shot at half res", "help the smoke reach the ceiling", "straighten the lamp post"])
def test_the_word_of_a_page_inside_a_task_goes_to_work(line):
    assert _opens(line) == set() and pages.read(line) is None


@pytest.mark.parametrize("line,told", [("show me the scene summary", True), ("the summary is wrong on slide two", False),
                                       ("i saved this graph over the old one", False), ("which graphs have i saved", True)])
def test_a_statement_asks_for_nothing(line, told):
    assert bool(pages.read(line)) is told


def test_a_slip_in_the_name_of_a_page_is_read():
    assert pages.read("show me the updatse") == "open_updates"
    assert pages.read("open the comands") == "open_commands"
    assert pages.read("show me the updraft") is None


@pytest.mark.parametrize("line,node", [("make the text bigger", Known("/obj/geo1/font1", NODE, "font")),
                                       ("clean up the tree", Known("/obj/tree1", NODE, "geo")),
                                       ("smooth wires", Known("/obj/wire_bundle", NODE, "geo"))])
def test_a_name_the_scene_has_too_is_the_scenes(line, node):
    assert reader.read(line, World(things=(), network="/obj")).route == reader.ACT
    assert reader.read(line, World(things=(node,), network="/obj")).route == reader.PASS


def test_houdinis_update_mode_is_no_cache_mode():
    world = World(things=_THINGS, network="/obj/geo1", caches=("/obj/geo1/filecache1",))
    for line in ("set the update mode to manual", "switch houdini to auto update"):
        assert reader.read(line, world).action not in ("cache_mode", "open_updates")


def test_a_name_in_the_scene_is_no_decision():
    assert decisions.read("add a new attribute called age to each point").kind != decisions.LIST
    assert decisions.read("what did i ask you to remember").kind == decisions.LIST


def test_only_a_short_plain_line_is_read():
    for line in ("", "updates " * 40, "show updates\nand help", "print(\"updates\")", "show me updates = 3"):
        assert pages.read(line) is None
