"""inspect_scene reads every level, and a material's wiring.

The case Joe reported on 2026-12-23: asked about a shader, SYNAPSE went blind
right away. From the top it stopped one level above the shader nodes and called
the reply complete; with the material open it saw node names and no wires.

Pure Python: no hou, no hython. The fakes use the member names of the 22.0.508
symbol table. How real Houdini fills them in is for the PC check.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from synapse.panel.model_reply import REPLY_BUDGET_CHARS, budget_value
from synapse.server import deep_look, introspection, shader_read


class _Parm:
    def __init__(self, value, default):
        self.value, self.default = value, default

    def eval(self):
        return self.value

    def evalAsString(self):
        return str(self.value)

    def rawValue(self):
        return str(self.value)


class _ParmTuple(list):
    def __init__(self, name, parm):
        super().__init__([parm])
        self._name = name

    def name(self):
        return self._name

    def isAtDefault(self):
        return self[0].value == self[0].default


class Node:
    def __init__(self, name, kind="null", category="Sop", children=(), errors=(), warnings=(),
                 parms=None, locked=False, material=False, bypassed=False, uncooked=False):
        self._name, self._kind, self._category = name, kind, category
        self._errors, self._warnings = list(errors), list(warnings)
        self._parms = {k: _Parm(v, "" if isinstance(v, str) else None) for k, v in (parms or {}).items()}
        self._locked, self._material = locked, material
        self._bypassed, self._uncooked = bypassed, uncooked
        self._parent, self._inputs, self._children = None, [], []
        self.reads = 0
        for child in children:
            child._parent = self
            self._children.append(child)

    def wire(self, name, source, output="out"):
        self._inputs.append(SimpleNamespace(
            inputNode=lambda: source, inputName=lambda: output, outputName=lambda: name))
        return self

    def path(self):
        if self._parent is None:
            return "/" + self._name
        return self._parent.path().rstrip("/") + "/" + self._name

    def name(self): return self._name
    def parent(self): return self._parent
    def children(self): return tuple(self._children)
    def inputConnections(self): return tuple(self._inputs)
    def errors(self):
        self.reads += 1
        return list(self._errors)
    def warnings(self): return list(self._warnings)
    def stickyNotes(self): return ()
    def needsToCook(self): return self._uncooked
    def isLockedHDA(self): return self._locked
    def isMaterialFlagSet(self): return self._material
    def isBypassed(self): return self._bypassed
    def parm(self, name): return self._parms.get(name)
    def parms(self): return ()
    def inputs(self): return tuple(c.inputNode() for c in self._inputs)
    def outputConnections(self): return ()
    def parmTuples(self): return [_ParmTuple(k, p) for k, p in self._parms.items()]

    def type(self):
        return SimpleNamespace(
            name=lambda: self._kind, definition=lambda: None,
            category=lambda: SimpleNamespace(name=lambda: self._category))

    def node(self, rel):
        here = self
        for part in rel.split("/"):
            here = next((c for c in here._children if c._name == part), None)
            if here is None:
                return None
        return here


def vop(name, kind, **kw):
    return Node(name, kind, "Vop", **kw)


def copper(tmp_path, **flags):
    """A 10-node material that renders wrong with no Houdini error."""
    good = tmp_path / "copper_col.1001.exr"
    good.write_bytes(b"x")
    col = vop("col_tex", "mtlximage", parms={"file": str(tmp_path / "copper_col.<UDIM>.exr")})
    rough = vop("rough_tex", "mtlximage", parms={
        "file": str(good), "filecolorspace": "srgb_texture"})
    remap = vop("remap1", "mtlxremap").wire("in", rough)
    metal = vop("metal_tex", "mtlximage", parms={
        "file": str(tmp_path / "copper_metal.exr"), "filecolorspace": "Raw"})
    nrm = vop("nrm_tex", "mtlximage", parms={"file": str(good), "filecolorspace": "Raw"})
    std = vop("std1", "mtlxstandard_surface", parms={"base": 0.5})
    (std.wire("base_color", col).wire("specular_roughness", remap)
        .wire("metalness", metal).wire("normal", nrm))
    disp = vop("disp_tex", "mtlximage", parms={"file": str(tmp_path / "gone.exr")})
    out = vop("surface_output", "subnetconnector", parms={"connectorkind": "output"})
    out.wire("suboutput", std)
    return vop("copper", "subnet", children=[col, rough, remap, metal, nrm, std, disp, out], **flags)


def scene(*stage_children):
    return Node("", "root", "Manager", children=[
        Node("stage", "stage", "Manager", children=[
            Node("materiallibrary1", "materiallibrary", "Lop", children=stage_children)])])


@pytest.fixture
def read(monkeypatch):
    def _read(top, root="/", **kw):
        def find(path):
            node = top
            for part in [p for p in path.split("/") if p]:
                node = node.node(part)
            return node
        monkeypatch.setattr(introspection, "hou", SimpleNamespace(node=find))
        return introspection.inspect_scene(root=root, **kw)
    return _read


def facts(result):
    return {(i["path"].rsplit("/", 1)[-1], w) for i in result["issues"] for w in i["warnings"]}


# -- any depth ---------------------------------------------------------------

def test_an_error_at_any_depth_is_found_from_the_top(read):
    inner = vop("bad", "mtlximage", errors=["no such signature"])
    for level in range(12):
        inner = vop("sub%d" % level, "subnet", children=[inner])
    result = read(scene(inner))
    assert [i["path"] for i in result["issues"] if i["errors"]] == [
        "/stage/materiallibrary1/" + "/".join("sub%d" % n for n in range(11, -1, -1)) + "/bad"]
    assert result["complete"] is False
    assert "every level" in result["search_note"]


def test_the_last_printed_level_says_what_is_inside(read, tmp_path):
    result = read(scene(copper(tmp_path)))
    record = result["network_tree"][0]["children"][0]["children"][0]["children"][0]
    assert record["name"] == "copper"
    assert record["inside"] == {"nodes": 8, "problems": 4}


def test_a_reading_that_ran_out_of_time_says_where_it_stopped(monkeypatch, read):
    monkeypatch.setattr(deep_look, "LOOK_SECONDS", -1.0)
    result = read(scene(vop("mat", "subnet", children=[vop("bad", "mtlximage", errors=["x"])])))
    assert result["complete"] is False and result["issues"] == []
    assert "Stopped early" in result["search_note"]
    assert "/stage/materiallibrary1/mat/bad" in result["search_note"]
    assert "every level" not in result["search_note"]


def test_a_reading_that_ran_out_of_nodes_says_so(monkeypatch, read):
    monkeypatch.setattr(introspection, "SCENE_VISIT_CAP", 5)
    result = read(scene(vop("mat", "subnet", children=[vop("n%d" % n, "null") for n in range(9)])))
    assert "Stopped early at the node limit" in result["search_note"]
    assert "Not read: /stage/materiallibrary1/mat/n0" in result["search_note"]


def test_find_reaches_every_level(read, tmp_path):
    result = read(scene(copper(tmp_path)), find="MTLXSTANDARD")
    assert result["found"] == [{"path": "/stage/materiallibrary1/copper/std1",
                                "type": "mtlxstandard_surface"}]
    assert result["network_tree"] == []
    assert read(scene(copper(tmp_path)), find="glass")["found_note"].startswith("0 nodes match")


def test_a_context_filter_does_not_hide_that_there_are_problems(read):
    result = read(scene(Node("geo", "sopnet", "Lop", children=[Node("bad", "x", "Sop", errors=["e"])])),
                  context_filter="Lop")
    assert result["issues"] == []
    assert "context_filter hid 1 problems" in result["search_note"]


# -- locked assets -----------------------------------------------------------

def _asset(errors=()):
    return Node("asset1", "studio::thing", "Lop", locked=True, errors=errors, children=[
        Node("guts", "null", children=[Node("deep", "null", errors=["inner fault"])])])


def test_an_error_inside_a_locked_asset_is_reported_as_locked(read):
    result = read(scene(_asset(errors=["asset failed"])))
    inner = next(i for i in result["issues"] if i["path"].endswith("/guts/deep"))
    assert inner["inside_locked_asset"] == "/stage/materiallibrary1/asset1"
    assert "guts" not in json.dumps(result["network_tree"])


def test_an_inner_error_the_asset_does_not_report_is_counted(read):
    result = read(scene(_asset()))
    assert result["issues"] == []
    assert "1 nodes inside locked assets have errors the assets do not report" in result["search_note"]


def test_the_editable_part_of_a_locked_asset_is_listed_once(read):
    box = Node("box1", "box", errors=["bad"])
    made = Node("sopcreate1", "sopcreate", "Lop", locked=True, children=[
        Node("sopnet", "sopnet", "Lop", children=[
            Node("machinery", "null"), Node("create", "subnet", children=[box])])])
    result = read(Node("stage", "stage", "Manager", children=[made]), root="/", max_depth=9)
    assert [i["path"] for i in result["issues"]] == ["/stage/sopcreate1/sopnet/create/box1"]
    assert box.reads == 1
    assert "machinery" not in json.dumps(result["network_tree"])


# -- the material ------------------------------------------------------------

def test_an_open_material_shows_its_wiring_and_its_silent_faults(read, tmp_path):
    result = read(scene(copper(tmp_path)), root="/stage/materiallibrary1/copper")
    lines = result["shader_nodes"]
    assert lines[0] == "surface_output [subnetconnector] <- suboutput: std1 | connectorkind=output"
    assert lines[1] == ("std1 [mtlxstandard_surface] <- base_color: col_tex, specular_roughness: "
                        "remap1, metalness: metal_tex, normal: nrm_tex | base=0.5")
    assert lines[-1].startswith("disp_tex ")
    found = facts(result)
    assert found == {
        ("rough_tex", "SYNAPSE check: read as srgb_texture, but it only feeds data "
                      "(specular_roughness), which should be Raw"),
        ("metal_tex", "SYNAPSE check: no file on disk at %s" % (tmp_path / "copper_metal.exr")),
        ("nrm_tex", "SYNAPSE check: wired straight into std1.normal with no normal map node between"),
        ("copper", "SYNAPSE check: not connected to the output: disp_tex"),
    }
    assert "Houdini reports a problem on none of them" in result["search_note"]


def test_the_small_model_gets_all_of_it_within_its_budget(read, tmp_path):
    result = read(scene(copper(tmp_path)), root="/stage/materiallibrary1/copper")
    seen = budget_value(result, "synapse_inspect_scene")
    text = json.dumps(seen)
    assert len(text) <= REPLY_BUDGET_CHARS
    assert "partial" not in seen
    for word in ("std1", "col_tex", "rough_tex", "metal_tex", "nrm_tex", "disp_tex", "search_note"):
        assert word in text


def test_a_thirty_node_material_keeps_its_faults_and_the_wires_near_the_output(read, tmp_path):
    top = scene(copper(tmp_path))
    mat = top.node("stage/materiallibrary1/copper")
    last = mat.node("col_tex")
    for n in range(20):
        node = vop("grade_%02d" % n, "mtlxcolorcorrect", parms={"gain": 1.1, "lift": 0.1})
        node._parent = mat
        mat._children.append(node)
        last.wire("in", node)
        last = node
    seen = budget_value(read(top, root="/stage/materiallibrary1/copper"), "synapse_inspect_scene")
    text = json.dumps(seen)
    assert len(text) <= REPLY_BUDGET_CHARS and "partial" not in seen
    assert len(seen["issues"]) == 4
    assert seen["shader_nodes"][1].startswith("std1 [mtlxstandard_surface] <- base_color: col_tex")


def test_the_small_model_still_gets_the_faults_in_a_big_scene(read, tmp_path):
    many = [copper(tmp_path)] + [
        vop("mat%02d" % n, "subnet", children=[vop("a%d" % i, "null") for i in range(12)])
        for n in range(60)]
    seen = budget_value(read(scene(*many)), "synapse_inspect_scene")
    text = json.dumps(seen)
    assert len(text) <= REPLY_BUDGET_CHARS
    assert "/stage/materiallibrary1/copper/rough_tex" in text and "search_note" in text


def test_the_library_is_read_when_the_question_is_asked_from_inside(read, tmp_path):
    top = scene(copper(tmp_path))
    library = top.node("stage/materiallibrary1")
    library._errors = ["copper did not translate"]
    result = read(top, root="/stage/materiallibrary1/copper")
    assert result["library"]["path"] == "/stage/materiallibrary1"
    assert result["library"]["errors"] == ["copper did not translate"]


def test_a_sound_material_raises_nothing_but_is_not_called_right(read, tmp_path):
    tex = tmp_path / "c.png"
    tex.write_bytes(b"x")
    img = vop("img", "mtlximage", parms={"file": str(tex), "filecolorspace": "srgb_texture"})
    raw = vop("raw", "mtlximage", parms={"file": str(tex), "filecolorspace": "Raw"})
    nmap = vop("nmap", "mtlxnormalmap").wire("in", raw)
    std = vop("std", "mtlxstandard_surface", material=True).wire("base_color", img).wire("normal", nmap)
    result = read(scene(vop("m", "subnet", children=[img, raw, nmap, std])),
                  root="/stage/materiallibrary1/m")
    assert result["issues"] == []
    assert "does not show the values or the look are right" in result["search_note"]


def test_a_network_that_is_no_material_gets_no_material_verdicts(read):
    loose = vop("loose", "mtlximage", parms={"file": "/nowhere/x.exr"})
    result = read(Node("wrangle", "attribvop", children=[loose]), root="/")
    assert result["issues"] == []


def test_a_surface_output_with_nothing_wired_is_reported(read):
    out = vop("surface_output", "subnetconnector", parms={"connectorkind": "output"})
    result = read(scene(vop("m", "subnet", children=[out, vop("std", "mtlxstandard_surface")])))
    assert ("surface_output", "SYNAPSE check: nothing is connected to the surface output") in facts(result)


def test_a_texture_that_also_feeds_colour_is_not_called_wrong():
    img = vop("img", "mtlximage", parms={"filecolorspace": "srgb_texture"})
    std = vop("std", "mtlxstandard_surface", material=True)
    std.wire("base_color", img).wire("specular_roughness", img)
    vop("m", "subnet", children=[img, std])
    assert shader_read.checks([img, std], shader_read.Disk()) == []


def _colour_facts(kind, parms, into="specular_roughness"):
    tex = vop("tex", kind, parms=parms)
    std = vop("std", "mtlxstandard_surface", material=True).wire(into, tex)
    vop("m", "subnet", children=[tex, std])
    return [fact for _node, fact in shader_read.checks([tex, std], shader_read.Disk())]


@pytest.mark.parametrize("kind,parms", [
    ("mtlximage", {"file": "rough.png", "filecolorspace": ""}),
    ("mtlxtiledimage", {"file": "rough.<UDIM>.JPG", "filecolorspace": "", "signature": "default"}),
    ("mtlxtriplanarprojection", {"filex": "rough.png", "filexcolorspace": "srgb_texture"}),
    ("usduvtexture::2.0", {"file": "rough.png", "sourceColorSpace": "sRGB"}),
    ("kma_hextiled_texture", {"filename": "rough.exr", "sourceColorSpace": "sRGB"}),
])
def test_a_data_map_read_as_colour_is_caught_on_every_kind_of_texture(kind, parms):
    facts = _colour_facts(kind, parms)
    assert len(facts) == 1 and "should be Raw" in facts[0]


@pytest.mark.parametrize("kind,parms,into", [
    ("mtlximage", {"file": "rough.png", "filecolorspace": "Raw"}, "specular_roughness"),
    ("mtlximage", {"file": "rough.exr", "filecolorspace": ""}, "specular_roughness"),
    ("mtlximage", {"file": "rough.png", "filecolorspace": "", "signature": "float"}, "specular_roughness"),
    ("mtlximage", {"file": "col.png", "filecolorspace": ""}, "base_color"),
    ("mtlxgltf_image", {"file": "rough.png", "filecolorspace": ""}, "specular_roughness"),   # float by default
    ("usduvtexture::2.0", {"file": "rough.png", "sourceColorSpace": "auto"}, "specular_roughness"),
    ("mtlximage", {"file": "rough.png", "filecolorspace": "`chs('../cs')`"}, "specular_roughness"),
])
def test_a_colour_space_that_may_be_right_is_left_alone(kind, parms, into):
    assert _colour_facts(kind, parms, into) == []


# -- textures on disk --------------------------------------------------------

def test_paths_the_disk_cannot_settle_are_not_called_missing():
    disk = shader_read.Disk()
    for path in ("", "tex/relative.exr", "op:/img/out", "$HIP/x.exr", "https://a/b.exr"):
        assert disk.missing(path) is False
    assert disk.missing("/nowhere/at/all.exr") is True
    assert shader_read._is_disk_path("D:/show/tex.exr") and shader_read._is_disk_path("//srv/tex.exr")


def test_a_slow_drive_is_asked_once(monkeypatch):
    asked, now = [], [0.0]

    def slow(path):
        asked.append(path)
        now[0] += 1.0
        return True
    monkeypatch.setattr(shader_read.os.path, "exists", slow)
    disk = shader_read.Disk(clock=lambda: now[0])
    for n in range(5):
        disk.missing("//deadserver/share/t%d.exr" % n)
    assert len(asked) == 1 and disk.unchecked == 4


def test_a_bake_node_writes_its_file_so_it_is_not_missing():
    assert shader_read.texture_paths(vop("b", "pxrbaketexture", parms={"filename": "/x/y.tex"})) == []


# -- order -------------------------------------------------------------------

def test_errors_come_first_and_the_inner_node_before_its_container():
    ranked = deep_look.rank_issues([
        {"path": "/a", "errors": [], "warnings": ["w"]},
        {"path": "/lib", "errors": ["e"], "warnings": []},
        {"path": "/lib/mat/bad", "errors": ["e"], "warnings": []}])
    assert [i["path"] for i in ranked] == ["/lib/mat/bad", "/lib", "/a"]


def test_an_expression_is_shown_and_never_evaluated(monkeypatch):
    ran = []
    monkeypatch.setattr(_Parm, "eval", lambda self: ran.append(self.value) or self.value)
    monkeypatch.setattr(_Parm, "evalAsString", lambda self: ran.append(self.value) or str(self.value))
    img = vop("tex", "mtlximage", parms={"file": 'hou.node("/obj/a").cook()', "filecolorspace": "`chs('../space')`"})
    assert shader_read.texture_paths(img) == []
    assert shader_read.colour_spaces(img) == {}
    assert "file=hou.node" in " ".join(shader_read._changed(img))
    assert ran == []


# -- the same material, asked about the ways a small model asks -----------------

def _bypassed(tmp_path):
    mat = copper(tmp_path)
    mat.node("remap1")._bypassed = True
    return scene(mat)


@pytest.mark.parametrize("asked", [
    {"context_filter": "*", "find": "*", "max_depth": 2},
    {"context_filter": "lop", "find": "copper", "max_depth": 1},
    {"context_filter": "all"},
])
def test_a_filter_the_model_guessed_never_hides_a_materials_faults(read, tmp_path, asked):
    result = read(_bypassed(tmp_path), root="/stage/materiallibrary1/copper", **asked)
    text = json.dumps(budget_value(result, "synapse_inspect_scene"))
    assert "remap1" in text and "bypassed, and it is in the chain" in text
    assert "hid" not in result["search_note"]


def test_inspecting_the_material_node_itself_gives_its_wiring_and_faults(read, tmp_path):
    read(_bypassed(tmp_path))
    detail = introspection.inspect_node_detail("/stage/materiallibrary1/copper", compact=True)
    seen = json.dumps(budget_value(detail, "synapse_inspect_node"))
    assert "remap1: bypassed, and it is in the chain that reaches the output" in seen
    assert "std1 [mtlxstandard_surface] <- base_color: col_tex" in seen
    one = introspection.inspect_node_detail("/stage/materiallibrary1/copper/remap1", compact=True)
    assert one["issues"]["warnings"] == ["SYNAPSE check: bypassed, and it is in the chain that reaches the output"]
    assert "shader_nodes" not in one
    assert "shader_checks" not in introspection.inspect_node_detail("/stage", compact=True)


def _sound(tmp_path):
    tex = tmp_path / "c.png"
    tex.write_bytes(b"x")
    img = vop("img", "mtlximage", parms={"file": str(tex), "filecolorspace": "srgb_texture"})
    std = vop("std", "mtlxstandard_surface", material=True).wire("base_color", img)
    return vop("m", "subnet", children=[img, std])


def test_a_sound_material_is_said_to_have_no_fault_found(read, tmp_path):
    """Asked "what's broken?" of a healthy material, the local model blamed a default value each time."""
    top = scene(_sound(tmp_path))
    result = read(top, root="/stage/materiallibrary1/m")
    assert shader_read.SOUND in budget_value(result, "synapse_inspect_scene")["search_note"]
    detail = introspection.inspect_node_detail("/stage/materiallibrary1/m", compact=True)
    seen = budget_value(detail, "synapse_inspect_node")
    assert seen["shader_note"] == shader_read.SOUND and seen["shader_checks"] == []


def test_no_fault_found_is_never_said_when_the_checks_could_not_judge(read, tmp_path):
    loose = scene(vop("net", "subnet", children=[vop("a", "mtlxconstant")]))
    assert shader_read.SOUND not in read(loose, root="/stage/materiallibrary1/net")["search_note"]
    assert "shader_note" not in introspection.inspect_node_detail("/stage/materiallibrary1/net", compact=True)
    assert shader_read.SOUND not in read(scene(copper(tmp_path)))["search_note"]


def test_a_filter_for_the_library_keeps_the_faults_in_its_materials(read, tmp_path):
    result = read(scene(copper(tmp_path)), context_filter="lop")
    assert ("nrm_tex", "SYNAPSE check: wired straight into std1.normal with no normal map node between") in facts(result)
    assert "hid" not in result["search_note"]


def test_inspecting_the_library_names_the_faults_in_its_materials(read, tmp_path):
    read(scene(copper(tmp_path), _sound(tmp_path)))
    detail = introspection.inspect_node_detail("/stage/materiallibrary1", compact=True)
    seen = budget_value(detail, "synapse_inspect_node")
    assert any(line.startswith("copper/nrm_tex: wired straight into") for line in seen["shader_checks"])
    assert seen["shader_note"].startswith("Read 2 of 2 materials inside for faults: 4 found.")
    assert not any(line.startswith("m/") for line in seen["shader_checks"])


def test_the_wiring_leaves_out_the_version_of_a_node_type(read):
    """The local model read "mtlxnormalmap::2.0" as a normal map at scale 2."""
    assert shader_read.node_lines([vop("nrm_map", "mtlxnormalmap::2.0")]) == ["nrm_map [mtlxnormalmap]"]
    assert shader_read.node_lines([vop("a", "studio::skin::1.3.1")]) == ["a [studio::skin]"]


@pytest.mark.parametrize("name,space,told", [
    ("col.exr", "srgb_texture", True), ("sky.hdr", "srgb_texture", True),
    ("col.png", "srgb_texture", False), ("col.exr", "Raw", False), ("col.exr", "", False)])
def test_an_exr_read_as_srgb_is_worth_a_look_and_never_changed_unasked(name, space, told):
    facts = _colour_facts("mtlximage", {"file": name, "filecolorspace": space}, "base_color")
    assert bool(facts) is told
    assert not any(shader_read.repairable(fact) for fact in facts)


def test_a_healthy_material_low_in_a_printed_tree_is_said_to_be_checked(read, tmp_path):
    result = read(scene(_sound(tmp_path)), root="/stage", max_depth=5)
    assert shader_read.SOUND in result["search_note"]


def library(*more):
    flagged = Node("gold", "mtlxstandard_surface", "Vop", material=True)
    return Node("lib", "materiallibrary", "Lop", children=[flagged, *more])


def folder(name, *inside):
    return Node(name, "subnet", "Vop", children=inside)


def said(network):
    return [text for _node, text in shader_read.checks(network.children(), None)]


def test_a_folder_of_materials_is_no_loose_node():
    metals = folder("metals", Node("suboutput1", "suboutput", "Vop"), Node("iron", "mtlxstandard_surface", "Vop"))
    deeper = folder("set", folder("stone", Node("slate", "mtlxstandard_surface", "Vop", material=True)))
    shared = Node("grime", "mtlximage", "Vop")
    metals.wire("in", shared)
    assert said(library(metals, deeper, shared)) == []


def test_what_really_reaches_no_output_is_still_named():
    helper = folder("helper", Node("mix", "mtlxmix", "Vop"))
    loose = Node("spare_tex", "mtlximage", "Vop")
    assert said(library(helper, loose)) == ["not connected to the output: helper, spare_tex"]
    # Inside one material, a subnet with a surface in it that is wired to nothing is a loose part.
    end = Node("surface_output", "subnetconnector", "Vop", parms={"connectorkind": "output"})
    std = Node("std", "mtlxstandard_surface", "Vop")
    end.wire("suboutput", std)
    inside = folder("m", end, std, folder("old_look", Node("s", "mtlxstandard_surface", "Vop")))
    assert said(inside) == ["not connected to the output: old_look"]
    # A shader's part with output connectors that nobody wired isn't a folder.
    part = folder("part", Node("o", "subnetconnector", "Vop", parms={"connectorkind": "output"}),
                  Node("s", "mtlxstandard_surface", "Vop"))
    assert said(library(part)) == ["not connected to the output: part"]
