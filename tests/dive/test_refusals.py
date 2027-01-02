"""Every command says what is missing or locked and what to do next, and leaves the scene as it was.

One row per command: a request that works on an open scene, with ``@`` for the node it is about. The same
request is then sent for a node that isn't there, for one inside a locked asset, and with the settings locked.
A command without a row fails :func:`test_every_command_has_a_row`.
"""
import re
import sys

import pytest

from synapse.core.protocol import SynapseCommand, normalize_command_type
from synapse.server import handlers, reach

BOX, WRANGLE, NET = "/obj/geo1/box1", "/obj/geo1/w", "/obj/geo1"
LOP, STAGE, COPS, ROP = "/stage/grade", "/stage", "/obj/cops", "/out/karma1"

#: command -> (the node "@" stands for, the request)
ASKS = {
    "create_node": (NET, {"parent": "@", "type": "null"}),
    "delete_node": (BOX, {"node": "@"}),
    "connect_nodes": (WRANGLE, {"source": BOX, "target": "@"}),
    "set_parm": (BOX, {"node": "@", "parm": "sizex", "value": 2}),
    "set_keyframe": (BOX, {"node": "@", "parm": "sizex", "value": 1, "frame": 1}),
    "execute_vex": (BOX, {"snippet": "@P.y += 1;", "input_node": "@"}),
    "layout_network": (NET, {"parent": "@", "nodes": ["@/box1", "@/box2"]}),
    "add_explode_control": (BOX, {"node": "@"}),
    "sim_cache": (BOX, {"node": "@", "action": "status"}),
    "set_usd_attribute": (LOP, {"node": "@", "prim_path": "/imp", "usd_attribute": "x", "value": 1}),
    "set_usd_primvar": (LOP, {"node": "@", "prim_path": "/imp", "primvar_name": "x", "value": 1.0}),
    "create_usd_prim": (LOP, {"node": "@", "prim_path": "/new", "prim_type": "Xform"}),
    "modify_usd_prim": (LOP, {"node": "@", "prim_path": "/imp", "purpose": "render"}),
    "set_payload_loadstate": (LOP, {"node": "@", "prim_path": "/imp", "action": "load"}),
    "create_point_instancer": (LOP, {"node": "@", "prim_path": "/many", "prototypes": ["/imp"],
                                     "positions": [[0, 0, 0]]}),
    "manage_variant_set": (LOP, {"node": "@", "prim_path": "/imp", "action": "create", "variant_set": "look",
                                 "variants": ["a", "b"]}),
    "manage_collection": (LOP, {"node": "@", "prim_path": "/imp", "action": "create", "collection_name": "c",
                                "paths": ["/imp"]}),
    "configure_light_linking": (LOP, {"node": "@", "action": "include", "light_path": "/key",
                                      "geo_paths": ["/imp"]}),
    "configure_render_passes": (LOP, {"node": "@", "passes": ["beauty"]}),
    "create_material": (LOP, {"node": "@", "name": "m"}),
    "create_textured_material": (LOP, {"node": "@", "name": "m", "diffuse_map": "/a.exr"}),
    "assign_material": (LOP, {"node": "@", "prim_pattern": "/imp", "material_path": "/materials/red"}),
    "matlib_bind": (LOP, {"input_node": "@", "material": "/materials/red", "targets": "/imp"}),
    "spatial_trail": (LOP, {"node": "@"}),
    "reference_usd": (STAGE, {"file": __file__, "prim_path": "/a", "parent": "@"}),
    "light_by_role": (STAGE, {"parent": "@", "subject": "/imp"}),
    "place_camera": (STAGE, {"parent": "@"}), "place_light": (STAGE, {"parent": "@", "kind": "sky"}),
    "shot_render_ready": (STAGE, {"parent": "@", "skip_render": True}),
    "solaris_assemble_chain": (STAGE, {"parent": "@", "mode": "all"}),
    "solaris_build_graph": (STAGE, {"parent": "@", "nodes": [{"id": "a", "type": "null"}]}),
    "solaris_component_builder": (STAGE, {"asset_name": "a", "parent": "@"}),
    "solaris_scene_template": (STAGE, {"scene_name": "s", "parent": "@"}),
    "solaris_import_megascans": (STAGE, {"usdc_path": "/a.usdc", "asset_name": "m", "parent": "@"}),
    "solaris_create_variants": ("/stage/comp", {"component_path": "@", "variant_type": "material",
                                                "variants": [{"name": "a"}, {"name": "b"}]}),
    "solaris_set_purpose": ("/stage/comp", {"component_path": "@", "purpose": "render"}),
    "solaris_shotsetup_karma_xpu": (STAGE, {"stage": "@"}),
    "render": (ROP, {"node": "@"}),
    "render_settings": ("/stage/karma", {"node": "@", "settings": {"engine": "xpu"}}),
    "render_sequence": (ROP, {"rop": "@", "start_frame": 1, "end_frame": 2}),
    "safe_render": (ROP, {"rop_path": "@"}),
    "render_progressively": (ROP, {"rop_path": "@"}),
    "hda_create": ("/obj/geo1/sub", {"subnet_path": "@", "operator_name": "a", "operator_label": "A",
                                     "category": "Sop", "save_path": "/tmp/a.hda"}),
    "hda_promote_parm": ("/obj/geo1/tool", {"hda_path": "@", "internal_node": "box1", "parm_name": "sizex"}),
    "hda_set_help": ("/obj/geo1/tool", {"hda_path": "@", "summary": "a"}),
    "cops_create_network": (COPS, {"parent": "@"}),
    "cops_create_copnet": (COPS, {"parent": "@"}),
    "cops_create_node": (COPS, {"parent": "@", "type": "null"}),
    "cops_composite_aovs": (COPS, {"parent": "@", "exr_path": "/a.exr"}),
    "cops_create_solver": (COPS, {"parent": "@"}),
    "cops_procedural_texture": (COPS, {"parent": "@"}),
    "cops_growth_propagation": (COPS, {"parent": "@"}),
    "cops_reaction_diffusion": (COPS, {"parent": "@"}),
    "cops_pixel_sort": (COPS, {"parent": "@"}),
    "cops_stylize": (COPS, {"parent": "@"}),
    "cops_wetmap": (COPS, {"parent": "@"}),
    "cops_bake_textures": (COPS, {"parent": "@"}),
    "cops_stamp_scatter": (COPS, {"parent": "@"}),
    "cops_connect": (COPS + "/a", {"source": COPS + "/b", "target": "@"}),
    "cops_set_opencl": (COPS + "/kernel", {"node": "@", "kernel_code": "x"}),
    "cops_to_materialx": ("/stage/mats/red", {"cop_path": COPS + "/a", "material_node": "@", "input_name": "base"}),
    "cops_slap_comp": (COPS + "/a", {"cop_path": "@"}),
    "cops_temporal_analysis": (COPS + "/a", {"node": "@"}),
    "cops_batch_cook": (COPS + "/a", {"nodes": ["@"]}),
    "network_explain": (NET, {"node": "@"}),
    "dive": (BOX, {"node": "@", "ask": "trace", "attrib": "P"}),
    "get_parm": (BOX, {"node": "@", "parm": "sizex"}),
    "inspect_node": (BOX, {"node": "@"}),
    "get_stage_info": (LOP, {"node": "@"}),
    "get_usd_attribute": (LOP, {"node": "@", "prim_path": "/imp", "usd_attribute": "x"}),
    "query_prims": (LOP, {"node": "@"}),
    "solaris_validate_ordering": (LOP, {"node": "@"}),
    "get_spatial_path": (LOP, {"node": "@"}),
    "read_material": (LOP, {"node": "@", "prim_path": "/materials/red"}),
    "cops_read_layer_info": (COPS + "/a", {"node": "@"}),
    "cops_analyze_render": (COPS + "/a", {"node": "@"}),
}

#: Works on what a locked asset holds, or on its definition: a lock is no obstacle.
LOCK_IS_FINE = {c for c, row in reach.REACH.items() if not (row.on or row.beside or row.inside)}
#: Writes a setting on a node that exists. Every other command sets only nodes it makes, or none.
SETS = {c for c, row in reach.REACH.items() if row.sets}


@pytest.fixture
def send(scene, monkeypatch):
    """``send(command, request)`` on a scene with every network twice, once inside a locked asset."""
    import hou

    def sops(net):
        box = scene.node(net, "box", "box1")
        scene.node(net, "box", "box2")
        scene.node(net, "attribwrangle", "w", box)
        scene.node(net, "subnet", "sub")

    def lops(net):
        imp = scene.node(net, "sopimport", "imp", soppath=BOX)
        key = scene.node(net, "light", "key", imp)
        mats = scene.node(net, "materiallibrary", "mats", key)
        scene.node(mats, "mtlxstandard_surface", "red")
        grade = scene.node(net, "xform", "grade", mats)
        scene.node(net, "subnet", "comp", grade)
        scene.node(net, "karmarendersettings", "karma", grade)

    def cops(net):
        for kind, name in (("null", "a"), ("null", "b"), ("opencl", "kernel")):
            scene.node(net, kind, name)

    geo = scene.geo()
    sops(geo)
    scene.asset(geo, "tool", "studio::tool::1.0", sops)
    lops(STAGE)
    scene.asset(STAGE, "shut", "studio::shot::1.0", lops)
    cops(copnet(scene, "/obj", "cops"))
    scene.asset("/obj", "comp", "studio::comp::1.0", lambda a: cops(copnet(scene, a, "cops")))
    scene.node("/out", "ifd", "karma1")
    for name, module in list(sys.modules.items()):
        if name.startswith("synapse") and module is not None:
            for known, value in (("hou", hou), ("HOU_AVAILABLE", True)):
                if hasattr(module, known):
                    monkeypatch.setattr(module, known, value)
    handler = handlers.SynapseHandler()
    return lambda command, request: handler.handle(SynapseCommand(type=command, id="1", payload=request))


def copnet(scene, parent, name):
    """The stand-in has no Copernicus: a network that holds its nodes is enough here."""
    net = scene.node(parent, "geo", name)
    net.__dict__["_child_category"] = "Cop"
    return net


def filled(value, node):
    if isinstance(value, str):
        return value.replace("@", node) if value.startswith("@/") or value == "@" else value
    if isinstance(value, list):
        return [filled(v, node) for v in value]
    if isinstance(value, dict):
        return {k: filled(v, node) for k, v in value.items()}
    return value


def shut(node):
    """The same node inside the locked asset, and the asset."""
    for start, asset, inside in ((NET, "/obj/geo1/tool", ""), (STAGE, "/stage/shut", ""), (COPS, "/obj/comp", "/cops")):
        if node == start or node.startswith(start + "/"):
            return asset + inside + node[len(start):], asset
    raise AssertionError(node)


def as_left(scene):
    """The scene without its root, where SYNAPSE keeps its own record of what was asked."""
    nodes, *rest = scene.fingerprint()
    return [n for n in nodes if n[0] != "/"], rest


def refused(reply, *names):
    """It failed, names what it's about and says what to do next, in words for an artist."""
    said = reply.error or ""
    assert not reply.success, reply.data
    for name in names:
        assert name in said
    assert "Hit a snag" not in said and "Changes may remain" not in said and "Traceback" not in said
    assert re.search(r"Close names there|inspect_node|In \S+ there are|Children at that path|is empty|instead|To change its result|Build it outside|"
                     r"the asset|[Uu]nlock", said), said


def commands(chosen=ASKS):
    return pytest.mark.parametrize("command", sorted(chosen))


def test_every_command_has_a_row():
    known = {normalize_command_type(c) for c in handlers.SynapseHandler()._registry.registered_types}
    named = {c for c in known if not c.startswith(reach.TOPS)}
    assert named == set(reach.REACH) | set(reach.NO_NODE)
    assert not set(reach.REACH) & set(reach.NO_NODE) and all(reach.NO_NODE.values())
    assert set(ASKS) == set(reach.REACH), "a command that works on a node needs its request here"


@commands()
def test_a_missing_node_is_named(command, scene, send):
    node, request = ASKS[command]
    gone = node.rpartition("/")[0] + "/nope_7"
    before = as_left(scene)
    refused(send(command, filled(request, gone)), "nope_7")
    assert as_left(scene) == before


@commands(set(ASKS) - LOCK_IS_FINE)
def test_a_locked_asset_is_named(command, scene, send):
    node, request = ASKS[command]
    inside, asset = shut(node)
    before = as_left(scene)
    refused(send(command, filled(request, inside)), asset)
    assert as_left(scene) == before


@commands(SETS)
def test_a_locked_setting_is_named(command, scene, send):
    node, request = ASKS[command]
    here = scene.hou.node(node)
    name = {"set_keyframe": "sizex", "set_parm": "sizex", "render_settings": "engine",
            "cops_set_opencl": "kernelcode", "cops_to_materialx": "base"}[command]
    with scene.building():
        here.parm(name).lock(True)
    before = as_left(scene)
    refused(send(command, filled(request, node)), name, node, "locked")
    assert as_left(scene) == before


@commands()
def test_an_open_node_is_not_refused(command, scene, send):
    from synapse.server.reach import in_the_way
    node, request = ASKS[command]
    assert in_the_way(command, filled(request, node), scene.hou) is None


@commands({"connect_nodes", "cops_connect"})
def test_a_wire_houdini_dropped_is_not_called_made(command, scene, send, monkeypatch):
    node, request = ASKS[command]
    monkeypatch.setattr(type(scene.hou.node(node)), "setInput", lambda *a, **k: None)
    refused(send(command, dict(filled(request, node), target_input=3)), node, "didn't keep the wire", "inspect_node")


def test_a_wire_a_merge_moved_up_is_reported_where_it_is(scene, send):
    merge = scene.node(NET, "merge", "all", BOX)
    real = type(merge).setInput
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(type(merge), "setInput", lambda node, index, *rest: real(node, min(index, 1), *rest))
        reply = send("connect_nodes", {"source": NET + "/box2", "target": NET + "/all", "target_input": 7})
    assert reply.success and reply.data["target_input"] == 1


def test_a_network_that_can_be_edited_inside_a_locked_asset_stays_open(scene, send):
    """A SOP Create's inner network, for one: nothing there is shut."""
    inner = scene.hou.node("/obj/geo1/tool/sub")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(type(inner), "isInsideLockedHDA", lambda node: True)
        patch.setattr(type(inner), "isEditableInsideLockedHDA", lambda node: True)
        assert reach.in_the_way("reference_usd", {"parent": inner.path()}, scene.hou) is None


def test_reading_render_settings_in_a_locked_asset_is_no_change(scene, send):
    inside = {"node": "/stage/shut/karma"}
    assert reach.in_the_way("render_settings", inside, scene.hou) is None
    assert reach.in_the_way("render_settings", dict(inside, settings={"engine": "xpu"}), scene.hou) is not None


def test_a_chain_with_one_wrong_name_is_still_put_together(scene, send):
    asked = {"parent": STAGE, "mode": "selected", "nodes": [LOP, "/stage/nope_7"]}
    assert reach.in_the_way("solaris_assemble_chain", asked, scene.hou) is None


def test_a_component_whose_geometry_isnt_there_is_not_begun(scene, send):
    before = as_left(scene)
    refused(send("solaris_component_builder", {"asset_name": "a", "parent": STAGE, "geometry_source": "/obj/geo1/nope_7"}), "nope_7")
    assert as_left(scene) == before
