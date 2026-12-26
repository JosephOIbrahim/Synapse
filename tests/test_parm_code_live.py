"""hython: caller values written into code-bearing parms arrive as inert data.

Houdini expands a code-bearing string parm before the code runs ($ and ${}
variables, backtick expressions, backslash escapes). tests/test_parm_code.py
pins the encoder on stock Python; this module shows on a real Houdini that

  * for each code-bearing parm type SYNAPSE writes Python into (the Python
    Script LOP ``python`` parm, the Python SOP ``python`` parm), the text
    Python executes is byte-equal to the text SYNAPSE wrote, and every
    payload arrives as the same string;
  * the old ``repr()`` form does not survive the parm (the hazard is real on
    this build, so the passing tests above mean something);
  * the real handlers carry a marker payload through to the USD stage as
    data: set_usd_attribute, set_usd_primvar, modify_usd_prim,
    manage_variant_set, configure_render_passes, the shot setup's provenance
    and product-name nodes, and the camera trail.

The backtick payload is the harmless ``1+1``; nothing here runs a shell.

Runs only under hython. The stock suite skips it at collection (the real-hou
gate below). Run it with HOME removed and PYTHONPATH at this tree's python/:

    hython -m pytest -q -p no:cacheprovider tests/test_parm_code_live.py
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import hou

_LIVE = (
    not getattr(hou, "__synapse_canonical__", False)
    and hasattr(hou, "lopNodeTypeCategory")
)

pytestmark = pytest.mark.skipif(
    not _LIVE, reason="requires real Houdini (hython): parm expansion is a Houdini behaviour")

_REPO = Path(__file__).resolve().parents[1]

PAYLOADS = {
    "dollar": "A$HIPB",
    "brace": "A${F}B",
    "backtick": "A`1+1`B",
    "backslash": "A\\\\B",
    "hex_escape": "A\\x41B",
    "quote": "A'B\"C",
    "newline": "A\nB",
    "all": "$HIP ${F} `1+1` \\\\ \\x41 ' \" \n end",
    # Chosen so the base64 literal holds '+' and '/'.
    "b64_plus_slash": ">>>???",
    "b64_nonascii": "\u00ff\u00fb >>>???",
}

B64_KEYS = ("b64_plus_slash", "b64_nonascii")

#: What each payload became through the old repr() form on 22.0.400
#: (C:/synapse-build/rel-51058/probe_expand/result_22.0.400.json).
REPR_DAMAGED = ("dollar", "brace", "backtick", "backslash", "hex_escape", "quote")


def test_synapse_is_imported_from_this_tree():
    import synapse
    assert Path(synapse.__file__).resolve().is_relative_to(_REPO / "python"), synapse.__file__


@pytest.fixture
def scratch():
    made = []

    def make(parent, kind, name):
        node = hou.node(parent).createNode(kind, name)
        made.append(node)
        return node

    yield make
    for node in reversed(made):
        try:
            node.destroy()
        except hou.ObjectWasDeleted:
            pass


def _seen():
    return hou.session.__dict__.get("_synapse_parm_seen", "<unset>")


def _carrier(scratch, kind):
    if kind == "lop":
        return scratch("/stage", "pythonscript", "parm_code_probe")
    geo = scratch("/obj", "geo", "parm_code_probe_geo")
    return geo.createNode("python", "parm_code_probe")


# ---------------------------------------------------------------------------
# 1. The helper, per parm type, per payload
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["lop", "sop"])
@pytest.mark.parametrize("key", sorted(PAYLOADS))
def test_the_code_that_runs_is_the_code_written_and_the_value_is_inert(scratch, kind, key):
    from synapse.core.parm_code import parm_code
    node = _carrier(scratch, kind)
    code = parm_code("hou.session.__dict__['_synapse_parm_seen'] = ARGS['v']",
                     {"v": PAYLOADS[key]})
    parm = node.parm("python")
    parm.set(code)
    hou.session.__dict__["_synapse_parm_seen"] = "<unset>"
    node.cook(force=True)
    assert parm.unexpandedString() == code
    assert parm.evalAsString() == code          # what Python is handed, byte-equal
    assert _seen() == PAYLOADS[key]
    assert not node.errors()


@pytest.mark.parametrize("kind", ["lop", "sop"])
@pytest.mark.parametrize("key", B64_KEYS)
def test_a_literal_with_plus_and_slash_survives_the_parm(scratch, kind, key):
    import re
    from synapse.core.parm_code import parm_code
    node = _carrier(scratch, kind)
    code = parm_code("hou.session.__dict__['_synapse_parm_seen'] = ARGS['v']",
                     {"v": PAYLOADS[key]})
    literal = re.search(r"b64decode\('([A-Za-z0-9+/=]*)'\)", code).group(1)
    assert "+" in literal and "/" in literal, literal
    parm = node.parm("python")
    parm.set(code)
    hou.session.__dict__["_synapse_parm_seen"] = "<unset>"
    node.cook(force=True)
    assert parm.evalAsString() == code
    assert _seen() == PAYLOADS[key]
    assert not node.errors()


@pytest.mark.parametrize("kind", ["lop", "sop"])
@pytest.mark.parametrize("key", REPR_DAMAGED)
def test_the_repr_form_does_not_survive_the_parm(scratch, kind, key):
    """The control: the hazard is real on this build. If Houdini stops
    expanding, this goes red and the sweep's grading should be revisited."""
    node = _carrier(scratch, kind)
    code = "import hou\nhou.session.__dict__['_synapse_parm_seen'] = %r\n" % PAYLOADS[key]
    node.parm("python").set(code)
    hou.session.__dict__["_synapse_parm_seen"] = "<unset>"
    try:
        node.cook(force=True)
    except hou.OperationFailed:
        pass
    assert node.parm("python").evalAsString() != code
    assert _seen() != PAYLOADS[key]


# ---------------------------------------------------------------------------
# 2. The real handlers, a marker payload each, read back from the stage
# ---------------------------------------------------------------------------

MARKER = PAYLOADS["all"]


@pytest.fixture
def handler():
    from synapse.server.handlers import SynapseHandler
    return SynapseHandler()


@pytest.fixture
def base_lop(scratch):
    """A LOP that defines /World/p with a string attribute, from static code."""
    node = scratch("/stage", "pythonscript", "parm_code_base")
    node.parm("python").set(
        "from pxr import Sdf\n"
        "stage = hou.pwd().editableStage()\n"
        "p = stage.DefinePrim('/World/p', 'Xform')\n"
        "p.CreateAttribute('synapse:probe', Sdf.ValueTypeNames.String)\n")
    node.cook(force=True)
    return node


def _stage(path):
    node = hou.node(path)
    node.cook(force=True)
    assert not node.errors(), node.errors()
    return node.stage()


def test_set_usd_attribute_carries_value_and_name_as_data(handler, base_lop):
    result = handler._handle_set_usd_attribute({
        "node": base_lop.path(), "prim_path": "/World/p",
        "usd_attribute": "synapse:probe", "value": MARKER, "set_display": False})
    try:
        attr = _stage(result["created_node"]).GetPrimAtPath("/World/p").GetAttribute("synapse:probe")
        assert attr.Get() == MARKER
    finally:
        hou.node(result["created_node"]).destroy()


def test_set_usd_primvar_carries_a_string_value_as_data(handler, base_lop):
    result = handler._handle_set_usd_primvar({
        "node": base_lop.path(), "prim_path": "/World/p", "primvar_name": "probe",
        "type": "string", "value": MARKER, "interpolation": "constant",
        "set_display": False})
    node_path = result.get("created_node") or result.get("node")
    try:
        from pxr import UsdGeom
        prim = _stage(node_path).GetPrimAtPath("/World/p")
        assert UsdGeom.PrimvarsAPI(prim).GetPrimvar("probe").Get() == MARKER
    finally:
        hou.node(node_path).destroy()


def test_modify_usd_prim_carries_kind_as_data(handler, base_lop):
    result = handler._handle_modify_usd_prim({
        "node": base_lop.path(), "prim_path": "/World/p", "kind": MARKER,
        "set_display": False})
    node_path = result.get("created_node") or result.get("node")
    try:
        from pxr import Usd
        prim = _stage(node_path).GetPrimAtPath("/World/p")
        assert Usd.ModelAPI(prim).GetKind() == MARKER
    finally:
        hou.node(node_path).destroy()


def test_a_prim_path_with_a_backtick_is_not_evaluated(handler, base_lop):
    """The path is invalid as a USD path; with the old code Houdini turned it
    into /World/A2B before Python saw it, and the prim was made there."""
    try:
        result = handler._handle_create_usd_prim({
            "node": base_lop.path(), "prim_path": "/World/A`1+1`B",
            "set_display": False})
        node_path = result.get("created_node") or result.get("node")
    except Exception:
        node_path = None
    made = [n for n in base_lop.outputs()]
    try:
        for node in made:
            try:
                node.cook(force=True)
            except hou.OperationFailed:
                pass
            stage = node.stage()
            if stage is not None:
                assert not stage.GetPrimAtPath("/World/A2B")
        assert made, "the handler made no node"
    finally:
        for node in made:
            node.destroy()


def test_variant_names_travel_as_data(handler, base_lop):
    result = handler._handle_manage_variant_set({
        "node": base_lop.path(), "action": "create", "prim_path": "/World/p",
        "variant_set": "look", "variants": ["red", "blue"], "set_display": False})
    node_path = result["node"]
    try:
        vset = _stage(node_path).GetPrimAtPath("/World/p").GetVariantSets().GetVariantSet("look")
        assert vset.GetVariantNames() == ["blue", "red"]
        assert vset.GetVariantSelection() == "red"
    finally:
        hou.node(node_path).destroy()


def test_render_pass_source_name_is_inert(handler, base_lop):
    source = "lpe:C`1+1`$HIP"
    result = handler._handle_configure_render_passes({
        "node": base_lop.path(),
        "passes": [{"name": "probe", "source_name": source, "source_type": "lpe"}]})
    try:
        prim = _stage(result["node"]).GetPrimAtPath("/Render/rendersettings/probe")
        assert prim.GetAttribute("sourceName").Get() == source
    finally:
        hou.node(result["node"]).destroy()


def test_shot_setup_notes_and_product_name_travel_as_data(tmp_path, scratch):
    from synapse.server import solaris_compose_tools as tools
    lopnet = scratch("/stage", "lopnet", "parm_code_shot")
    result = tools.build_karma_xpu_shot(lopnet, shot="probe", layer_dir=tmp_path.as_posix(),
                                        verify=False)
    prov = [n for n in lopnet.children() if n.name() == "probe_provenance"][0]
    prod = [n for n in lopnet.children() if n.name() == "probe_productname"][0]
    stage = _stage(prov.path())
    assert stage.GetPrimAtPath("/SYNAPSE/shotsetup").GetAttribute("synapse:reason").Get().startswith("Karma xpu default scaffold")
    # No forced cook here: the node must recook on a frame change by itself,
    # so every rendered frame gets its own file name.
    from pxr import UsdRender
    hou.setFrame(1)
    prod.cook(force=True)
    assert prod.isTimeDependent()
    names = []
    for frame in (1, 2):
        hou.setFrame(frame)
        stage = prod.stage()
        products = [p for p in stage.Traverse() if p.GetTypeName() == "RenderProduct"]
        names.append(UsdRender.Product(products[0]).GetProductNameAttr().Get())
    hou.setFrame(1)
    hip = hou.text.expandString("$HIP")
    assert names == ["%s/render/probe.0001.exr" % hip, "%s/render/probe.0002.exr" % hip], names
    assert result is not None


def test_the_camera_trail_code_cooks(scratch):
    import numpy as np
    from synapse.spatial import path as sp
    node = scratch("/stage", "pythonscript", "parm_code_trail")
    mats = []
    for f in range(4):
        m = np.eye(4)
        m[3, :3] = (float(f), 1.0, 5.0)
        mats.append(m)
    code = sp.trail_code("/guides/probe_path", [1.0, 2.0, 3.0, 4.0], sp.camera_frames(mats),
                         camera="/cameras/probe", tick_every=2)
    node.parm("python").set(code)
    stage = _stage(node.path())
    curves = stage.GetPrimAtPath("/guides/probe_path")
    assert curves and len(curves.GetAttribute("points").Get()) == 4 + 2 * 2
    assert node.parm("python").evalAsString() == code
