"""Where everything in Commands stands: seven groups, in the order a CG supervisor works.

    read the scene, check the shot, fix and direct, build, render and cache, decisions, setup

``_load_entries`` in ``tool_palette`` says what there is. This says where it goes and what it is called. A name says
what you get or what you want to know. The old name still finds the row, and so do the words after it.

A row marked FRONT is in the list as it opens. The rest of a group shows once that group is chosen, and typing finds
every row. A row that nobody has placed yet lands in a group by a rule, never out of sight. Plain Python, no Qt.
"""
from __future__ import annotations

import re
from typing import Iterable, List, Mapping, Optional, Sequence, Tuple

READ, CHECK, DIRECT, BUILD, RENDER, DECISIONS, SETUP = range(7)
#: (the word on its button, its heading)
GROUPS: Tuple[Tuple[str, str], ...] = (
    ("Read", "Read the scene"), ("Check", "Check the shot"), ("Fix", "Fix and direct"), ("Build", "Build a setup"),
    ("Render", "Render and cache"), ("Decisions", "Decisions and history"), ("Setup", "Setup"))
MORE = "Single tools"
BY_MODEL = "Networks your model builds"
VEX = "VEX words"

# (group, what finds it in _load_entries, its name here, more words that find it). What finds a row is the command
# or the line that it sends, the tool that it names, or else its old title.
FRONT: Tuple[Tuple[int, str, str, str], ...] = (
    (READ, "/report", "Write a report on this scene", "overview summary inventory what is in it broken stats"),
    (READ, "/identify", "What do the selected nodes do?", "identify bubbles label"),
    (READ, "Explain", "Explain how this network works", "walk through understand"),
    (READ, "/trace", "Where does this value come from?", "trace source origin upstream driver expression channel"),
    (READ, "/reach", "What does this node change?", "reach drives feeds affects downstream depends"),
    (READ, "/who", "Who touched this?", "touched set changed by whom artist synapse when record history"),
    (READ, "/spatial", "How does the camera move?", "spatial path speed distance clearance collide"),

    (CHECK, "/check", "Check this shot", "before render problems will it render wrong ready preflight"),
    (CHECK, "/changes", "What changed since the marked look?", "difference compare version diff"),
    (CHECK, "line:mark this look", "Mark this look, to compare later", "approve approved snapshot version keep reference"),
    (CHECK, "/why", "Why did my change not show?", "nothing changed no effect override stuck"),
    (CHECK, "Fix", "What's wrong with the selected nodes?", "fix diagnose errors red broken problems"),
    (CHECK, "synapse_validate_frame", "Is this rendered frame clean?", "black frames nan fireflies clipping quality noise"),
    (CHECK, "check this groom", "Check this groom", "hair fur"),
    (CHECK, "check this mesh", "Check this mesh", "model topology geometry holes normals uvs faces"),

    (DIRECT, "line:undo that", "Undo the last request", "take back revert go back"),
    (DIRECT, "/take-back", "Take back SYNAPSE's changes to a node", "revert restore put back undo"),
    (DIRECT, "synapse_light_by_role", "Light a subject", "key fill rim lighting lights exposure"),
    (DIRECT, "houdini_configure_light_linking", "Choose what a light hits", "link exclude include only"),
    (DIRECT, "line:add a camera", "Add a camera", "lens focal length"),
    (DIRECT, "houdini_create_material", "Make a material", "shader look surface color"),
    (DIRECT, "houdini_assign_material", "Put a material on something", "assign shader"),
    (DIRECT, "houdini_set_parm", "Change one setting", "parameter value tweak adjust exposure intensity"),
    (DIRECT, "line:tidy this network", "Tidy this network", "flow organize organise layout clean up arrange"),
    (DIRECT, "Optimize", "Make this network faster", "optimize slow performance cook time speed"),

    (BUILD, "/build", "Build a Solaris setup", "light rig camera karma settings material import scatter"),
    (BUILD, "/saved-recipes", "Reuse a saved network", "saved networks library templates save tag"),
    (BUILD, "/lookdev-suggestion", "Suggest a saved lookdev setup", "materials"),
    (BUILD, "add fur to this", "Put fur on a mesh", "hair groom"),
    (BUILD, "make a sand pile", "Make a sand pile", "mpm grains simulation"),
    (BUILD, "make a soft-body drop", "Make a soft-body drop", "mpm jelly squash simulation"),
    (BUILD, "make a cloth sim", "Make a cloth sim", "vellum fabric drape simulation"),
    (BUILD, "make a glass", "Make a glass, bottle or bowl", "vessel model liquid"),
    (BUILD, "cut and bevel these", "Cut and bevel", "boolean hard surface model subtract"),

    (RENDER, "/render", "Set up and run a render", "workspace farm jobs frames submit history"),
    (RENDER, "line:how is the render going?", "How is the render going?", "progress status eta frames done"),
    (RENDER, "line:cancel the render", "Cancel the render", "stop kill abort"),
    (RENDER, "synapse_assess_cache", "Where should I cache?", "slow heavy file cache advice"),
    (RENDER, "line:cache the sim", "Write a cache", "simulation file cache disk bake"),
    (RENDER, "line:how is the cache going?", "How is the cache going?", "progress status"),
    (RENDER, "line:is the cache up to date?", "Is the cache up to date?", "stale old outdated recache"),
    (RENDER, "/events", "Follow renders and caches", "updates notifications watch alerts finished"),
    (RENDER, "Find out why a TOP node failed", "Why did a TOP node fail?", "pdg work item error farm"),

    (DECISIONS, "line:what have we decided so far?", "What have we decided?", "list memory remember agreed notes"),
    (DECISIONS, "synapse_decide", "Save a decision", "remember note approve lock keep"),
    (DECISIONS, "synapse_recall", "Why did we decide this?", "reason recall memory"),
    (DECISIONS, "Session journal and history", "What did we do this session?", "journal recap log today"),
    (DECISIONS, "/usd-history", "Keep the history in the USD", "record changes layer delivery"),
    (DECISIONS, "/own-layer", "SYNAPSE's work on its own layer", "usd sublayer separate"),
    (DECISIONS, "/strip-records", "Take SYNAPSE's records out of the scene", "strip clean remove history"),
    (DECISIONS, "/restore-session", "Bring back the last conversation", "restore yesterday previous history chat"),
    (DECISIONS, "/new", "Start a new conversation", "clear fresh empty chat"),

    (SETUP, "line:switch the model", "Choose a model", "engine llm qwen claude switch"),
    (SETUP, "line:connect models", "Connect a model or add a key", "api key ollama provider account"),
    (SETUP, "line:where does my work go?", "Where does my work go?", "privacy local cloud data sent client nda"),
    (SETUP, "line:doctor", "Check the installation", "doctor health connection not working bridge"),
    (SETUP, "line:bigger text", "Make the text larger", "font size scale small read"),
    (SETUP, "line:help", "Open the help page", "manual documentation guide"),
)

#: The rows that are typed lines. The panel's own reader answers each one, as if the artist had typed it.
LINES = {
    "mark this look": "Keeps this look in a file beside the scene, to ask later what changed since.",
    "undo that": "Takes back what your last request did in the scene, when nothing else was done after it.",
    "add a camera": "Adds a camera in Solaris. One undo step.",
    "tidy this network": "Lays the network out. Nothing is rewired or renamed.",
    "how is the render going?": "Shows the progress of the render that SYNAPSE started.",
    "cancel the render": "Cancels the render that SYNAPSE started, with no question.",
    "cache the sim": "Writes the selected File Cache. Asks first.",
    "how is the cache going?": "Shows how far the cache is.",
    "is the cache up to date?": "Compares the files on disk with the nodes above the cache.",
    "what have we decided so far?": "Lists the decisions kept with this scene.",
    "switch the model": "Opens the model list.",
    "connect models": "Opens Connect models, where services and keys are.",
    "where does my work go?": "Shows where the current model runs and what is sent.",
    "doctor": "Checks this installation without a model and without touching your scene.",
    "bigger text": "Makes the panel's text larger.",
    "help": "Opens SYNAPSE's help.",
}

# The other tools, each with a name that says what it does.
TOOLS: Mapping[int, Mapping[str, str]] = {
    READ: {
        "synapse_inspect_scene": "Look over the whole scene", "houdini_scene_info": "Read the file, frame range and units",
        "houdini_stage_info": "List what's on the USD stage", "houdini_query_prims": "Find prims on the stage",
        "houdini_network_explain": "Explain one network", "houdini_dive": "Follow one value through nested networks",
        "synapse_inspect_selection": "Read how the selected nodes are wired", "synapse_inspect_node": "Read everything on one node",
        "houdini_get_selection": "List the selected nodes", "houdini_get_parm": "Read one setting",
        "houdini_get_usd_attribute": "Read one USD attribute", "houdini_read_material": "Read which material is on a prim",
        "synapse_spatial_path": "Measure the camera's move", "cops_read_layer_info": "Read a COP layer's size and channels",
        "synapse_knowledge_lookup": "Look something up in the Houdini reference",
        "houdini_hda_list": "List the assets SYNAPSE made", "houdini_capture_viewport": "Take a picture of the viewport"},
    CHECK: {
        "synapse_assess_render_ready": "Is the stage ready to render?",
        "synapse_validate_ordering": "Does the order of a merge change the result?",
        "synapse_propose_graph": "Test a planned network before building it"},
    DIRECT: {
        "houdini_create_textured_material": "Make a material from texture files", "houdini_set_keyframe": "Set a keyframe",
        "houdini_set_usd_attribute": "Set one USD attribute", "houdini_modify_usd_prim": "Change a prim's kind, purpose or visibility",
        "houdini_manage_variant_set": "Make or pick a variant", "houdini_manage_collection": "Edit a USD collection",
        "houdini_connect_nodes": "Wire two nodes together", "houdini_delete_node": "Delete a node",
        "houdini_layout_network": "Lay out the nodes you name", "synapse_add_explode_control": "Add an explode control to an APEX rig",
        "synapse_spatial_trail": "Draw the camera's path in the scene",
        "synapse_place_camera": "Frame a subject with a camera", "synapse_place_light": "Add a sun, a sky or an area light",
        "cops_slap_comp": "Set up a slap comp in the viewport", "cops_stylize": "Give an image a drawn look"},
    BUILD: {
        "houdini_create_node": "Create one node", "houdini_create_usd_prim": "Create one prim",
        "houdini_reference_usd": "Bring in a USD file", "synapse_solaris_build_graph": "Build a Solaris network",
        "synapse_solaris_assemble_chain": "Wire loose Solaris nodes into a chain",
        "synapse_list_recipes": "List the recipes the model knows",
        "cops_create_network": "Create an old-style COP network", "cops_create_node": "Create one COP node",
        "cops_connect": "Wire two COP nodes together", "cops_create_solver": "Build a COP solver",
        "cops_growth_propagation": "Grow a pattern in COPs", "cops_procedural_texture": "Make a noise texture in COPs",
        "cops_set_opencl": "Put OpenCL code on a COP node", "cops_stamp_scatter": "Scatter stamps in COPs",
        "cops_to_materialx": "Feed a COP texture into a material", "cops_wetmap": "Make a wet map"},
    RENDER: {
        "houdini_render_settings": "Read or change render settings", "synapse_farm_jobs": "List earlier renders",
        "synapse_farm_job": "Look at one render job", "synapse_farm_inspect": "Read what a render would use",
        "synapse_farm_capabilities": "Which renders can this machine do?",
        "synapse_render_farm_status": "Check the running render job", "synapse_render_processes": "List render processes",
        "synapse_sim_cache": "Estimate or write a simulation cache", "cops_composite_aovs": "Composite the AOVs of a render",
        "tops_pipeline_status": "Check a whole TOP network", "tops_diagnose": "Look into a failed TOP node",
        "tops_get_work_items": "List the work items of a TOP node", "tops_query_items": "Find work items by value",
        "tops_get_cook_stats": "How long did the TOP cook take?", "tops_get_dependency_graph": "What waits for what in TOPs?",
        "tops_configure_scheduler": "Set how many TOP jobs run at once", "tops_dirty_node": "Clear a TOP node's results",
        "tops_cancel_cook": "Stop a TOP cook"},
    DECISIONS: {
        "synapse_search": "Search the project's memory", "synapse_memory_query": "Ask the project's memory",
        "synapse_context": "Read the project's context", "synapse_project_setup": "Load the project's memory",
        "synapse_add_memory": "Add a note to the project", "synapse_memory_write": "Write to the scene's memory",
        "synapse_memory_status": "How much does the project remember?"},
    SETUP: {
        "synapse_health": "Is the bridge healthy?", "synapse_ping": "Is Houdini answering?",
        "synapse_live_metrics": "Live numbers", "synapse_metrics": "Numbers for Prometheus",
        "synapse_router_stats": "How requests were routed"},
}
_TOOLS = {name: (group, title) for group, names in TOOLS.items() for name, title in names.items()}

# Rows for the model that are neither a tool nor a build, by their old titles.
OTHERS: Mapping[str, int] = {
    "Assign a material": DIRECT, "Move a prim": DIRECT,
    "Debug a wrangle": CHECK, "Area light": DIRECT, "Dome light with a texture": DIRECT, "Mesh light": DIRECT,
    "Sun light": DIRECT, "Spot light": DIRECT, "Color correction chain": DIRECT, "Null controller": BUILD,
    "Cache geometry to disk": RENDER, "Prepare render farm settings": RENDER, "Turntable": RENDER,
    "Velocity Motion Blur": RENDER}
_DESCRIBED: Mapping[str, int] = {       # command_palette names these by what they do
    "Pre-render validation checklist": CHECK, "Scene health audit and diagnostics": CHECK, "Scene summary and statistics": READ,
    "Inspect geometry or node details": READ, "High-level APEX architecture": READ, "Explain APEX graph structure": READ,
    "Trace APEX evaluation order": READ, "KineFX to APEX migration guide": READ}

# What a press does, as a quiet word at the end of the row.
EDITS, ASKS, STOPS, DELETES, CLEARS = "edits", "asks first", "stops it", "deletes", "clears"
SAYS = {EDITS: "Changes the open scene.", ASKS: "Asks before it starts.", STOPS: "Stops it at once. It can't be resumed.",
        DELETES: "Deletes nodes from the scene.", CLEARS: "Throws away results, which then cook again."}
_HEAVY = {"line:cancel the render": STOPS, "tops_cancel_cook": STOPS, "houdini_delete_node": DELETES, "tops_dirty_node": CLEARS}
_EDITS = {"line:undo that", "line:add a camera", "line:tidy this network", "/spatial", "synapse_light_by_role",
          "synapse_place_camera", "synapse_place_light", "synapse_spatial_trail", "houdini_layout_network", "synapse_solaris_build_graph", "synapse_solaris_assemble_chain",
          "synapse_add_explode_control", "add fur to this", "make a sand pile", "make a soft-body drop"}

_TOOL = re.compile(r"Use the `(\w+)` tool\.")

# What is selected decides which rows stand at the top as well. They keep their own places further down.
_LOOK = ("/identify", "/trace", "/why", "/reach")
SELECTED: Mapping[str, Tuple[str, Tuple[str, ...]]] = {
    "light": ("For the selected light", ("houdini_configure_light_linking", "houdini_set_parm", "/trace", "/why")),
    "camera": ("For the selected camera", ("/spatial", "houdini_set_parm", "/trace")),
    "material": ("For the selected material", ("houdini_assign_material", "/why", "/trace")),
    "cache": ("For the selected cache", ("line:is the cache up to date?", "line:cache the sim", "line:how is the cache going?")),
    "render": ("For the selected render node", ("/check", "/render", "/changes")),
    "top": ("For the selected TOP node", ("Find out why a TOP node failed", "/trace")),
    "groom": ("For the selected groom", ("check this groom", "/trace", "/why")),
    "node": ("For the selected node", _LOOK),
    "nodes": ("For the selected nodes", _LOOK),
}


def tool_of(row: Mapping) -> str:
    found = _TOOL.fullmatch(str(row.get("send") or ""))
    return found.group(1) if found else ""


def _names(row: Mapping) -> Tuple[str, ...]:
    return (row.get("send") or "", tool_of(row), row.get("title") or "", row.get("desc") or "")


def effect(row: Mapping) -> Tuple[str, bool]:
    """(the word for what a press does or "", whether it can't be taken back)"""
    names = {row.get("key"), tool_of(row), row.get("send")}
    for name in names & set(_HEAVY):
        return _HEAVY[name], True
    if "line:cache the sim" in names:
        return ASKS, False
    model_builds = row.get("group") in ("RECIPES", "PRESETS") and row.get("place") in (DIRECT, BUILD)
    return (EDITS if row.get("destructive") or names & _EDITS or model_builds else ""), False


def _own_rows(answers: bool) -> List[dict]:
    return [dict(domain="Commands", title=line, desc=says, send=line, destructive=False, verb="", context=None,
                 panel_answered=True, key="line:" + line) for line, says in LINES.items()] if answers else []


def _elsewhere(row: Mapping) -> Tuple[int, str, str]:
    """(group, heading, name) of a row that isn't at the front."""
    title, tool = row.get("title") or "", tool_of(row)
    if tool:
        if tool in _TOOLS:
            return _TOOLS[tool][0], MORE, _TOOLS[tool][1]
        # New since this table was written. It changes the scene, or it reads it.
        if tool.startswith("tops_") or "render" in tool or "cache" in tool:
            return RENDER, MORE, title
        return (DIRECT if row.get("destructive") else READ), MORE, title
    if row.get("domain") == "VEX":
        return READ, VEX, title
    if row.get("group") == "PRESETS":
        return DIRECT, MORE, title
    if title in OTHERS:
        return OTHERS[title], MORE, title
    if (row.get("desc") or "") in _DESCRIBED:
        return _DESCRIBED[row["desc"]], MORE, title
    if row.get("group") == "RECIPES":
        return BUILD, BY_MODEL, title
    return READ, MORE, title


def arrange(rows: Iterable[Mapping], answers: bool = True) -> List[dict]:
    """Every row in its one place: the seven groups in order, and in each the front rows first.

    Each comes back as a copy with ``place`` (its group), ``front``, ``head``, its new ``title`` and ``finds``, the
    old title and more words for the search. ``answers``: the panel reads typed lines itself."""
    left = [dict(row) for row in rows]
    out = []
    own = {row["key"]: row for row in _own_rows(answers)}
    for group, key, title, words in FRONT:
        row = own.get(key) or next((r for r in left if key in _names(r)), None)
        if row is None:
            continue            # switched off here, or the model may not use it
        if row in left:
            left.remove(row)
        out.append(dict(row, place=group, front=True, head=GROUPS[group][1], finds=(row["title"], words), title=title, key=key))
    for row in left:
        group, head, title = _elsewhere(row)
        out.append(dict(row, place=group, front=False, head=head, finds=(row["title"],), title=title))
    heads = {MORE: 1, BY_MODEL: 2, VEX: 3}
    out.sort(key=lambda r: (r["place"], 0 if r["front"] else heads[r["head"]]))       # stable, so each table's order holds
    return out


def browse(rows: Sequence[Mapping], group: Optional[int] = None) -> List[Mapping]:
    """The list with nothing typed: the front rows, or everything in one group."""
    return [r for r in rows if (r["front"] if group is None else r["place"] == group)]


def kind_of(nodes: Sequence) -> str:
    """What the selection is, "" for none. ``nodes`` are Houdini's. Reads names only and cooks nothing."""
    if not nodes:
        return ""
    seen = set()
    for node in list(nodes)[:20]:
        kind = node.type()
        name, where = kind.nameComponents()[2].lower(), kind.category().name()
        if where in ("Lop", "Object") and ("light" in name and "linker" not in name and "mixer" not in name or name == "envlight"):
            seen.add("light")
        elif where in ("Lop", "Object") and name in ("camera", "cam"):
            seen.add("camera")
        elif name in ("materiallibrary", "assignmaterial", "quickmaterial") or where == "Vop" and "standard_surface" in name:
            seen.add("material")
        elif name in ("filecache", "rop_geometry"):
            seen.add("cache")
        elif where == "Driver" or name == "usdrender_rop":
            seen.add("render")
        elif where == "Top":
            seen.add("top")
        elif name in ("hairgen", "guidegroom", "guideprocess", "fur"):
            seen.add("groom")
        else:
            seen.add("node")
    if len(seen) == 1 and seen != {"node"}:
        return seen.pop()
    return "node" if len(nodes) == 1 else "nodes"


def for_selection(rows: Sequence[Mapping], kind: str) -> List[dict]:
    """The rows for what is selected, under their own heading. Copies: each also stays where it stands."""
    if kind not in SELECTED:
        return []
    head, keys = SELECTED[kind]
    at = {row.get("key"): row for row in rows if row["front"]}
    return [dict(at[key], head=head) for key in keys if key in at]
