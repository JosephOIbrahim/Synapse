"""journal.log's one-line tool summaries read each tool's real input keys.

Seen in journal.log: "Created geo at  " and "Set /rows = 1". The summaries
read ``path`` for houdini_create_node, houdini_set_parm and
houdini_delete_node, and none of those tools sends it (create sends
``parent`` and ``name``; set_parm and delete send ``node``).
houdini_connect_nodes read ``destination`` (the schema says ``target``),
houdini_execute_vex read ``node_path`` (``input_node``) and houdini_render
read ``rop_path`` (``node``). Each input below is shaped as the tool's schema
in python/synapse/mcp/_tool_registry.py asks for it; the old code fails every
path-bearing case.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "python"))

from synapse.panel.session_journal import TOOL_SUMMARIES, _summarize_tool  # noqa: E402


@pytest.mark.parametrize("tool, inp, want", [
    ("houdini_create_node", {"parent": "/obj", "type": "geo", "name": "ball"},
     "Created geo at /obj/ball"),
    ("houdini_create_node", {"parent": "/obj", "type": "geo"},
     "Created geo at /obj"),
    ("houdini_set_parm", {"node": "/obj/geo1/sphere1", "parm": "rows", "value": 1},
     "Set /obj/geo1/sphere1/rows = 1"),
    ("houdini_set_parm", {"node": "/obj/geo1/sphere1", "parms": {"rows": 8, "cols": 12}},
     "Set /obj/geo1/sphere1: rows = 8, cols = 12"),
    ("houdini_set_parm", {"node": "/obj/geo1/sphere1", "flags": {"display": True}},
     "Set flags on /obj/geo1/sphere1: display = True"),
    ("houdini_connect_nodes", {"source": "/obj/geo1/box1", "target": "/obj/geo1/xform1"},
     "Connected /obj/geo1/box1 -> /obj/geo1/xform1"),
    ("houdini_delete_node", {"node": "/obj/box1"}, "Deleted /obj/box1"),
    ("houdini_execute_python", {"code": "print(1)"}, "Ran Python (8 chars)"),
    ("houdini_execute_vex", {"snippet": "@P.y += 1;", "input_node": "/obj/geo1/grid1"},
     "Ran VEX on /obj/geo1/grid1"),
    ("houdini_execute_vex", {"snippet": "@P.y += 1;"}, "Ran VEX (10 chars)"),
    ("houdini_render", {"node": "/out/karma1", "frame": 1}, "Rendered /out/karma1"),
    ("houdini_render", {}, "Rendered the ROP the server found"),
    ("houdini_hda_package", {"name": "ball_tool"}, "Packaged HDA 'ball_tool'"),
])
def test_each_summary_reads_the_tools_real_keys(tool, inp, want):
    assert TOOL_SUMMARIES[tool](inp, None, None) == want
    assert _summarize_tool(tool, inp, None, None) == want


def test_path_is_still_read_when_an_older_caller_sends_it():
    assert _summarize_tool("houdini_delete_node", {"path": "/obj/a"}, None, None) == "Deleted /obj/a"
    assert _summarize_tool("houdini_create_node", {"type": "geo", "path": "/obj"}, None, None) \
        == "Created geo at /obj"


def test_every_summarized_tool_is_covered_here():
    covered = {"houdini_create_node", "houdini_set_parm", "houdini_connect_nodes",
               "houdini_delete_node", "houdini_execute_python", "houdini_execute_vex",
               "houdini_render", "houdini_hda_package"}
    assert set(TOOL_SUMMARIES) == covered
