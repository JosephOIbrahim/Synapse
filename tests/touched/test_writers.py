"""Every place that writes to nodes has been decided on. A new one fails here until somebody does.

HANDLE: reached through the command handler (or writes one parm of a command that is), which records
or counts it. STEP: its own entry point, which calls capture.step or capture.built (or capture itself). NOT_SCENE:
nothing the artist would call a setting of their scene. Counts, so a new write in a listed file is
looked at too. Source held in strings runs through execute_python, which the handler counts.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "python" / "synapse"
NAMES = {"set", "setExpression", "setKeyframe", "setKeyframes", "deleteAllKeyframes", "revertToDefaults", "setParms",
         "createNode", "destroy", "setInput", "setFirstInput", "setNamedInput", "setNextInput"}
HANDLE, STEP, NOT_SCENE = "handle", "step", "not the scene"

WRITERS = {
    "blocks/runtime.py": (9, HANDLE, "runs as execute_python"),
    "core/created_nodes.py": (1, HANDLE, "removes what a failed command made"),
    "core/wiring.py": (2, HANDLE, "wiring for the handlers"),
    "host/graph_builder.py": (5, HANDLE, "instantiate_graph"),
    "mcp/tool_impls/solaris/component_builder.py": (10, HANDLE, "solaris tool"),
    "mcp/tool_impls/solaris/create_variants.py": (8, HANDLE, "solaris tool"),
    "mcp/tool_impls/solaris/import_megascans.py": (30, HANDLE, "solaris tool"),
    "mcp/tool_impls/solaris/scene_template.py": (26, HANDLE, "solaris tool"),
    "mcp/tool_impls/solaris/set_purpose.py": (7, HANDLE, "solaris tool"),
    "scene_recipes/engine.py": (4, HANDLE, "solaris_build_graph"),
    "server/copernicus_texture.py": (4, HANDLE, "cops command"),
    "server/guards.py": (8, HANDLE, "helpers for the handlers"),
    "server/handlers.py": (6, HANDLE, "the handler"),
    "server/handlers_apex.py": (6, HANDLE, "commands"),
    "server/handlers_cache.py": (4, HANDLE, "commands"),
    "server/handlers_cops.py": (76, HANDLE, "commands"),
    "server/handlers_hda.py": (7, HANDLE, "commands"),
    "server/handlers_light_role.py": (9, HANDLE, "commands"),
    "server/handlers_material.py": (26, HANDLE, "commands"),
    "server/handlers_node.py": (7, HANDLE, "commands; create_node records what it made"),
    "server/handlers_render.py": (16, HANDLE, "commands"),
    "server/handlers_solaris_assemble.py": (1, HANDLE, "command"),
    "server/handlers_solaris_graph.py": (4, HANDLE, "command"),
    "server/handlers_spatial.py": (4, HANDLE, "commands"),
    "server/handlers_tops/_common.py": (3, HANDLE, "tops commands"),
    "server/handlers_tops/cook.py": (3, HANDLE, "tops commands"),
    "server/handlers_tops/render_sequence.py": (27, HANDLE, "tops command"),
    "server/handlers_tops/wedge.py": (4, HANDLE, "tops commands"),
    "server/handlers_usd.py": (43, HANDLE, "commands"),
    "server/multiparm.py": (1, HANDLE, "puts a count back for a handler"),
    "server/parm_authored.py": (7, HANDLE, "parm_write records it"),
    "server/parm_write.py": (2, HANDLE, "records it itself"),
    "server/solaris_compose.py": (4, HANDLE, "compose command"),
    "server/solaris_compose_tools.py": (3, HANDLE, "compose commands"),
    "server/solaris_lookdev.py": (5, HANDLE, "lookdev command"),
    "sims/cache_job.py": (11, HANDLE, "sim_cache; a start from the panel calls step in prompt_drive"),
    "sims/h22_recipes.py": (24, HANDLE, "sim_cache"),
    "server/wiring.py": (3, HANDLE, "create_node puts a light into the chain on display, then records it"),
    "validation/parm_gate.py": (2, HANDLE, "cops commands"),
    "dive/learn/network.py": (23, STEP, "the preview subnet built from the panel"),
    "host/saved_networks.py": (2, STEP, "insert from the panel"),
    "panel/scene_doctor.py": (3, STEP, "panel fixes"),
    "server/api_adapter.py": (7, STEP, "the other API's own dispatch"),
    "groom/setups.py": (5, STEP, "the fur setup from the panel"),
    "model/mesh_check.py": (1, NOT_SCENE, "parameters of a verb, which runs on a copy in memory"),
    "model/setups.py": (4, STEP, "the modeling setups from the panel"),
    "sims/cloth.py": (8, STEP, "the cloth setup from the panel"),
    "sims/pyro.py": (3, STEP, "the smoke setup from the panel"),
    "sims/pyro_guide.py": (3, STEP, "one smoke control, from the panel"),
    "sims/first_cache.py": (3, STEP, "a File Cache after a solver, from the panel"),
    "sims/setups.py": (2, STEP, "panel simulation setups"),
    "touched/inline.py": (6, HANDLE, "the artist's own prompt; the new nodes are recorded there"),
    "touched/layer.py": (7, HANDLE, "the artist's own prompt: wires, and the switch"),
    "touched/usd_history.py": (1, HANDLE, "the artist's own prompt; the node is recorded in inline"),
    "touched/request_code.py": (1, HANDLE, "strip, on the artist's own yes: the records go in the same step"),
    "touched/wiring.py": (3, HANDLE, "take back, inside back.py's undo step; the scene is compared before and after"),
    "touched/back.py": (4, HANDLE, "take back, which rewrites the records itself"),
    "worldlabs/importer.py": (23, STEP, "panel import"),
    "core/floor_gate.py": (1, NOT_SCENE, "context variable"),
    "core/request_scope.py": (2, NOT_SCENE, "a context variable"),
    "core/scene_tie.py": (1, NOT_SCENE, "a context variable"),
    "core/undo_record.py": (1, NOT_SCENE, "a context variable"),
    "dive/learn/worker.py": (2, NOT_SCENE, "its own worker process"),
    "farm/native_driver.py": (7, NOT_SCENE, "its own hython on a frozen copy"),
    "host/retina_manifest.py": (3, NOT_SCENE, "render hooks on a render node, put back after"),
    "model_access.py": (3, NOT_SCENE, "context variables"),
    "panel/dive_words.py": (1, NOT_SCENE, "context variable"),
    "recipes/light_headless.py": (1, NOT_SCENE, "a disposable headless fixture"),
    "server/handler_helpers.py": (1, NOT_SCENE, "network boxes"),
    "server/handlers_network_layout.py": (2, NOT_SCENE, "network boxes"),
    "server/network_organise.py": (2, NOT_SCENE, "network boxes and notes"),
    "server/panel_identity.py": (2, NOT_SCENE, "context variables"),
    "validation/solaris/verify_set_purpose.py": (7, NOT_SCENE, "a probe script's own nodes"),
}


def writes(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return sum(1 for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and n.func.attr in NAMES and (n.func.attr != "set" or n.args or n.keywords))  # Event.set() takes none


def test_every_writer_has_been_decided():
    found = {path.relative_to(ROOT).as_posix(): writes(path) for path in ROOT.rglob("*.py")
             if "_vendor" not in path.parts}
    found = {name: count for name, count in found.items() if count}
    assert found == {name: count for name, (count, _, _) in WRITERS.items()}


def test_a_writer_listed_as_counting_itself_does():
    for name, (_, how, why) in WRITERS.items():
        assert how in (HANDLE, STEP, NOT_SCENE) and why
        if how == STEP:
            source = (ROOT / name).read_text(encoding="utf-8")
            assert any(call in source for call in ("capture.step(", "touched.step(", "capture.built(", "capture.after(")), name


# -- the one place ------------------------------------------------------------------------------------
# "Undo everything" knows SYNAPSE's work from the artist's by what it saw inside undo_record.step, build or writes, or
# inside the command handler's capture.around. A write anywhere else counts as the artist's. So each file that changes how a
# node looks or opens an undo step says here which of them it goes through.

LOOKS = {"setComment", "setGenericFlag", "setColor", "setName", "setDisplayFlag", "setRenderFlag", "setTemplateFlag", "setSelectableTemplateFlag",
         "setHighlightFlag", "setMaterialFlag", "setCompressFlag", "bypass", "createNetworkBox", "createStickyNote", "createNetworkDot",
         "layoutChildren", "addSpareParmTuple", "addSpareParmFolder", "removeSpareParmTuple", "removeSpareParms", "setParmTemplateGroup",
         "allowEditingOfContents", "matchCurrentDefinition", "changeNodeType", "insertMultiParmInstance", "removeMultiParmInstance",
         "copyItems", "pasteItemsFromClipboard", "loadItemsFromFile", "loadChildrenFromFile", "collapseIntoSubnet", "extractAndDelete",
         "setHardLocked", "moveNodesTo", "copyNodesTo", "copyTo", "setConnectionDrawStyle", "setDetailHighLightFlag", "setUserData", "destroyUserData"}
OF_A_WIDGET = {"setColor", "setName", "bypass"}       # Qt and others have them too; panel/ has no scene writer with only these
ENTRY = {"step", "build", "writes", "quiet_write"}    # what the one place is called
BARE = {"group", "disabler", "quiet_history", "undo_group"}

TOOL, ENTERS, RECORDS, ELSEWHERE = "through the command handler", "enters the one place itself", "only user data, which no print holds", "not the artist's scene"
LOOKERS = {
    "blocks/runtime.py": (TOOL, "runs as execute_python"),
    "scene_recipes/engine.py": (TOOL, "solaris_build_graph"),
    "server/collapse.py": (TOOL, "collapse_to_subnet"),
    "server/handler_helpers.py": (TOOL, "helpers for the handlers"),
    "server/locked_hda.py": (TOOL, "opens an asset for a handler"),
    "server/solaris_compose_tools.py": (TOOL, "compose commands"),
    "server/solaris_lookdev.py": (TOOL, "lookdev command"),
    "server/wiring.py": (TOOL, "create_node"),
    "host/graph_builder.py": (TOOL, "instantiate_graph"),
    "dive/learn/network.py": (ENTERS, "the preview subnet"),
    "groom/setups.py": (ENTERS, "the fur setup"),
    "host/saved_networks.py": (ENTERS, "insert from the panel"),
    "identify/apply.py": (ENTERS, "takes old Identify notes off"),
    "model/setups.py": (ENTERS, "the modeling setups"),
    "panel/scene_doctor.py": (ENTERS, "the doctor's repairs"),
    "server/network_flow.py": (ENTERS, "wire style and layout from the panel"),
    "server/network_organise.py": (ENTERS, "the tidying after a turn"),
    "sims/cache_control.py": (ENTERS, "the cache from the panel"),
    "sims/cache_job.py": (ENTERS, "a cache's start and its end"),
    "sims/cloth.py": (ENTERS, "the cloth setup"),
    "sims/first_cache.py": (ENTERS, "a File Cache after a solver"),
    "sims/pyro.py": (ENTERS, "the smoke setup"),
    "sims/setups.py": (ENTERS, "panel simulation setups"),
    "touched/inline.py": (ENTERS, "the artist's own prompt"),
    "touched/layer.py": (ENTERS, "the artist's own prompt"),
    "touched/request_notes.py": (ENTERS, "notes on the artist's own prompt"),
    "touched/strip.py": (ENTERS, "strip, on the artist's yes"),
    "touched/usd_history.py": (ENTERS, "the artist's own prompt"),
    "worldlabs/importer.py": (ENTERS, "the splat import"),
    "touched/wiring.py": (ENTERS, "take back, inside back.py's step"),
    "server/decided_nodes.py": (ENTERS, "marks the nodes of a decision"),
    "server/main_thread.py": (ENTERS, "defines quiet_write"),
    "host/memory_lifecycle.py": (RECORDS, "the scene's id"),
    "sims/smart_cache.py": (RECORDS, "what was cached"),
    "touched/record.py": (RECORDS, "SYNAPSE's records on the nodes"),
}
READS = {       # an undo context without a write in the list above
    "core/undo_record.py": "the one place",
    "dive/walk.py": "loads the inside of a locked asset that Houdini put off",
    "panel/dive_action.py": "a look", "panel/read_first.py": "a look", "panel/restore.py": "a look", "panel/shot_action.py": "a look",
    "panel/undo_all.py": "the update mode, put back after",
    "recipes/transaction.py": "the undo list for the recipes' own hython",
    "touched/capture.py": "records on the nodes",
}
#: Undo contexts of Houdini's own in a file that enters the one place. Each stands inside it; another one is looked at first.
BARE_IN = {"dive/learn/network.py": 1, "host/saved_networks.py": 1, "server/network_organise.py": 1, "sims/cache_control.py": 1, "sims/cache_job.py": 3,
           "touched/layer.py": 1, "server/main_thread.py": 2}


def _uses(path):
    """(the look writers, the bare undo contexts, whether the one place is entered)"""
    looks, bare, enters = set(), [], False
    for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
        on = ast.unparse(f.value).lower() if isinstance(f, ast.Attribute) else ""
        if isinstance(f, ast.Attribute) and name in LOOKS:
            looks.add(name)
        if name in BARE and (name != "group" or "undos" in on):
            bare.append(name)
        enters = enters or name in ENTRY and (name == "quiet_write" or "undo_record" in on or on == "record")
    return looks, bare, enters


def _outside_the_handler():
    for path in sorted(ROOT.rglob("*.py")):
        name = path.relative_to(ROOT).as_posix()
        if "_vendor" in path.parts or name.startswith(("server/handlers", "mcp/tool_impls/", "validation/", "farm/")):
            continue
        looks, bare, enters = _uses(path)
        if name.startswith("panel/") or looks <= {"setName"}:
            looks -= OF_A_WIDGET
        if looks or bare:
            yield name, looks, bare, enters


def test_everything_that_writes_outside_the_tools_goes_through_the_one_place():
    found = {name: (looks, bare, enters) for name, looks, bare, enters in _outside_the_handler()}
    assert set(found) == set(LOOKERS) | set(READS), "a new writer, or one that is gone: say above how undo everything gets to know of it"
    for name, (how, why) in LOOKERS.items():
        looks, bare, enters = found[name]
        assert why and (how != ENTERS or len(bare) == BARE_IN.get(name, 0)), (name, bare)
        if how == ENTERS:
            assert enters or name in ("touched/wiring.py", "server/main_thread.py"), name
        elif how == RECORDS:
            assert looks <= {"setUserData", "destroyUserData"}, name
    for name in READS:
        assert not found[name][0], name


def test_whoever_only_sets_values_goes_through_it_too():
    """Values, new nodes and wires, which the list of looks leaves out: every entry point of its own, such as the other API."""
    for name in ("touched/back.py", *(name for name, (_, how, _) in WRITERS.items() if how == STEP)):
        assert _uses(ROOT / name)[2], name
