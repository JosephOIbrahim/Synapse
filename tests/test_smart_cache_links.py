"""What a node reads besides its wires, from what the artist wrote: the PC run 3 (Dec 25).

What the run showed: node.references() on 22.0.508 also lists links Houdini makes while
cooking (a DOP Import inside the solver links to its object after a cook, and loses the link
when a solver parameter changes), so a good cache read "out of date" after an edit and its
undo. Code checks also matched a node path inside a // comment, and the DOP Output's inner
ROP (Dop/rop_dop) wrote a path that counted as an input. The text here is made up; only the
shapes come from that run.
"""
import pytest
from synapse.sims import smart_cache as S

from tests.test_smart_cache import G, Defn, Key, Node, Parm, fp, refer


@pytest.fixture()
def g(tmp_path):
    return G(tmp_path.as_posix())


def _wrangle(g, code):
    w = Node(g, "/obj/sand/wrangle", "attribwrangle", {"snippet": code})
    w.wires = [g.src]
    g.solver.wires = [w]
    return w


def _locked(g, tmp_path, kids=()):
    lib = tmp_path / "OPlibSop.hda"
    lib.write_bytes(b"lib")
    a = Node(g, "/obj/sand/solver2", "mpmsolver", {"substeps": 2},
             definition=Defn(str(lib), 100))
    a.kids = list(kids)
    a.wires = [g.src]
    g.cache.wires = [a]
    return a


# ------------------------------------------------------------------ comments

def test_a_node_path_in_a_vex_comment_is_not_a_read(g):
    _wrangle(g, 'i@dead = 1; // was detail("other/Domain", "x")\n'
                '/* point("/obj/elsewhere", "P", 0) */\nremovedetailattrib(0, "x");')
    assert not fp(g)["blind"]


def test_a_real_read_after_a_comment_still_counts(g):
    _wrangle(g, '// a note\nfloat d = detail("/obj/other/out", "x");')
    assert fp(g)["blind"]


def test_a_comment_marker_inside_quotes_is_text(g):
    _wrangle(g, 's@p = "a//b"; float d = detail("/obj/other/out", "x");')
    assert fp(g)["blind"]


def test_python_comments_are_skipped_and_code_is_not(g, tmp_path):
    py = Node(g, "/obj/sand/py", "python", {"python": "# hou.node('/obj/x')\nx = 1\n"})
    py.wires = [g.src]
    g.solver.wires = [py]
    assert not fp(g)["blind"]
    py.ps["python"].value = "x = hou.node('/obj/x')  # read it\n"
    assert fp(g)["blind"]


def test_a_commented_read_inside_a_locked_asset_is_settled_by_reading(g, tmp_path):
    inner = Node(g, "/obj/sand/solver2/trigger", "geometrywrangle",
                 {"snippet": '// uses detail("obj1/Domain", "x")\ni@hasdead = 1;'})
    _locked(g, tmp_path, [inner])
    assert not fp(g)["blind"]


# ------------------------------------------------------------------ the DOP Output's ROP

def test_the_dop_output_rop_path_is_written_not_read(g, tmp_path):
    out = Node(g, "/obj/sand/solver2/output", "output",
               {"dopoutput": Parm("dopoutput", "`chs('../explicit')`", file=True)}, "Dop")
    rop = Node(g, "/obj/sand/solver2/output/render", "rop_dop",
               {"dopoutput": Parm("dopoutput", "", file=True)}, "Dop")
    rop.ps["dopoutput"].keys = [Key(1, None, 'chs("../dopoutput")')]
    out.kids = [rop]
    _locked(g, tmp_path, [out])
    assert not fp(g)["blind"]


# ------------------------------------------------------------------ SideFX text

def test_text_inside_a_locked_asset_is_kept_as_a_hash_alone(g, tmp_path):
    knob = Node(g, "/obj/sand/solver2/editable", "subnet",
                {"tabmenufilter": "*,^Made Up Tools/*,^Other Made Up/*", "n": "short"}, "Dop")
    knob.editable = True
    _locked(g, tmp_path, [knob])
    entry = [e for e in fp(g)["nodes"].values() if e["path"] == knob.path()][0]
    assert set(entry["parms"]["tabmenufilter"]) == {"text_sha256", "length"}
    assert entry["parms"]["n"] == "short"


def test_text_on_a_sidefx_asset_is_kept_as_a_hash_alone(g, tmp_path, monkeypatch):
    hfs = tmp_path / "hfs"
    (hfs / "houdini" / "otls").mkdir(parents=True)
    lib = hfs / "houdini" / "otls" / "OPlibSop.hda"
    lib.write_bytes(b"lib")
    monkeypatch.setenv("HFS", str(hfs))
    a = Node(g, "/obj/sand/solver3", "mpmsolver",
             {"kerneloptions": "`ifs(made_up_call(\"X\") == 2, \"-a-flag\", \"-b\")`"},
             definition=Defn(str(lib), 100))
    a.wires = [g.src]
    g.cache.wires = [a]
    entry = [e for e in fp(g)["nodes"].values() if e["path"] == a.path()][0]
    assert entry["hda"]["sidefx"] is True
    assert set(entry["parms"]["kerneloptions"]) == {"text_sha256", "length"}
    before = fp(g)
    a.ps["kerneloptions"].value = "-c"
    assert S.compare(before, fp(g))["changed"]


# ------------------------------------------------------------------ authored links

def test_links_come_from_expressions_not_from_references(g):
    refer(g.src, g.ctrl)                    # references() raises in the stand-in
    paths = {e["path"] for e in fp(g)["nodes"].values()}
    assert g.ctrl.path() in paths


def test_a_node_path_parm_is_a_link(g):
    g.src.ps["target"] = Parm("target", "/obj/ctrl/null1", kind="node")
    before = fp(g)
    assert g.ctrl.path() in {e["path"] for e in before["nodes"].values()}
    g.ctrl.ps["scale"].value = 4.0
    out = S.compare(before, fp(g))
    assert out["changed"] and any("scale" in r for r in out["reasons"])


def test_a_node_path_pattern_cant_be_followed(g):
    g.src.ps["target"] = Parm("target", "/obj/ctrl/*", kind="nodelist")
    assert any("pattern" in b["why"] for b in fp(g)["blind"])


def test_a_lookup_worked_out_when_it_runs_cant_be_followed(g):
    g.src.ps["amp"] = Parm("amp", 0.0)
    g.src.ps["amp"].keys = [Key(1, 0.0, 'ch(chs("which") + "/scale")')]
    assert any("worked out when it runs" in b["why"] for b in fp(g)["blind"])


@pytest.mark.parametrize("text, blind", [
    ('point("../" + chs("which"), 0, "P", 0)', True), ('ch("../"+opdigits(".")+"/tx")', True),
    ('point("../src", 0, "P", 0) + 1', False), ('ch("../src/tx")+ch("../src/ty")', False)])
def test_a_path_that_only_starts_with_quoted_text_cant_be_followed(g, text, blind):
    assert S._expression_links(text, False)[1] == blind


def test_a_python_expression_with_a_literal_path_is_a_link(g):
    g.src.ps["amp"] = Parm("amp", 0.0)
    g.src.ps["amp"].keys = [Key(1, 0.0, 'hou.node("/obj/ctrl/null1").evalParm("scale")',
                                "exprLanguage.Python")]
    fpr = fp(g)
    assert g.ctrl.path() in {e["path"] for e in fpr["nodes"].values()} and not fpr["blind"]


def test_a_linked_node_that_appears_later_is_a_change(g):
    g.src.ps["target"] = Parm("target", "/obj/ctrl/later", kind="node")
    before = fp(g)
    Node(g, "/obj/ctrl/later", "null", {"k": 1})
    assert S.compare(before, fp(g))["changed"]


# ------------------------------------------------------------------ the DOP Import

def _with_import(g, tmp_path, keep=1, doppath="/obj/sim/dopnet1"):
    obj = Node(g, "/obj/sand", "geo", {"tx": 0.0, "ty": 0.0}, "Object")
    Node(g, "/obj/sim", "dopnet", {}, "Object")
    Node(g, "/obj/sim/dopnet1", "dopnet", {}, "Dop")
    imp = Node(g, "/obj/sand/solver2/import_cfl", "dopimport::2.0",
               {"doppath": Parm("doppath", doppath, kind="node"),
                "keepworldspacepos": keep})
    dop = Node(g, "/obj/sand/solver2/dopnet1", "dopnet", {}, "Sop")
    _locked(g, tmp_path, [imp, dop])
    return obj


def test_a_dop_import_reads_its_objects_transform_whatever_was_cooked(g, tmp_path):
    obj = _with_import(g, tmp_path)
    before = fp(g)
    entry = [e for e in before["nodes"].values() if e["path"] == obj.path()]
    assert entry and entry[0]["transform_only"]
    assert not S.compare(before, fp(g))["changed"]
    obj.ps["tx"].value = 5.0
    out = S.compare(before, fp(g))
    assert out["changed"] and any("tx" in r for r in out["reasons"])


def test_a_dop_import_in_object_space_doesnt_read_the_object(g, tmp_path):
    obj = _with_import(g, tmp_path, keep=0)
    before = fp(g)
    assert obj.path() not in {e["path"] for e in before["nodes"].values()}
    obj.ps["tx"].value = 5.0
    assert not S.compare(before, fp(g))["changed"]


def test_a_link_to_a_network_the_node_sits_in_reads_its_parameters_only(g):
    obj = Node(g, "/obj/sand", "geo", {"tx": 0.0}, "Object")
    obj.kids, obj.display = [g.after], g.after
    g.src.ps["amp"] = Parm("amp", 0.0)
    g.src.ps["amp"].keys = [Key(1, 0.0, 'ch("../tx")')]
    before = fp(g)
    entry = [e for e in before["nodes"].values() if e["path"] == obj.path()][0]
    assert entry["transform_only"]
    obj.ps["tx"].value = 2.0
    assert S.compare(before, fp(g))["changed"]


# ------------------------------------------------------------------ PC run 4

def test_every_node_inside_an_asset_is_read_on_the_first_reading(g, tmp_path):
    deep = Node(g, "/obj/sand/solver2/dopnet1/inner/trigger", "geometrywrangle",
                {"snippet": 'float d = detail("/obj/other/out", "x");'}, "Dop")
    inner = Node(g, "/obj/sand/solver2/dopnet1/inner", "subnet", {}, "Dop")
    inner.kids = [deep]
    dop = Node(g, "/obj/sand/solver2/dopnet1", "dopnet", {})
    dop.kids = [inner]
    dop.delayed = inner.delayed = True            # nested assets not loaded after a load
    a = _locked(g, tmp_path, [dop])
    first = fp(g)
    entry = [e for e in first["nodes"].values() if e["path"] == a.path()][0]
    assert entry["inside"]["nodes"] == 3 and g.syncs == 2
    assert any(b["path"] == deep.path() for b in first["blind"])
    assert not S.compare(first, fp(g))["changed"]


def test_a_quoted_slash_is_not_the_root_network(g):
    g.src.ps["sep"] = Parm("sep", 0.0)
    g.src.ps["sep"].keys = [Key(1, 0.0, 'strlen(chs("name")) + find("/", "a/b")')]
    Node(g, "/", "root", {}, "Director")
    assert "/" not in {e["path"] for e in fp(g)["nodes"].values()}


def test_an_objects_light_masks_dont_make_it_blind(g, tmp_path):
    obj = _with_import(g, tmp_path)
    obj.ps["lightmask"] = Parm("lightmask", "*", kind="nodelist")
    assert not fp(g)["blind"]


def _kernel(g, tmp_path, value="sim/made_up.cl"):
    k = Node(g, "/obj/sand/solver2/gasopencl1", "gasopencl",
             {"kernelfile": Parm("kernelfile", value, file=True), "usecode": 0}, "Dop")
    _locked(g, tmp_path, [k])
    return k


def test_a_relative_file_that_ships_with_houdini_is_covered_by_the_build(g, tmp_path,
                                                                          monkeypatch):
    hfs = tmp_path / "hfs"
    (hfs / "houdini" / "ocl" / "sim").mkdir(parents=True)
    (hfs / "houdini" / "ocl" / "sim" / "made_up.cl").write_text("kernel")
    monkeypatch.setenv("HFS", str(hfs))
    _kernel(g, tmp_path)
    assert not fp(g)["blind"]


def test_a_relative_file_found_outside_houdini_is_stamped(g, tmp_path, monkeypatch):
    monkeypatch.delenv("HFS", raising=False)
    user = tmp_path / "mine" / "ocl" / "sim"
    user.mkdir(parents=True)
    (user / "made_up.cl").write_text("kernel")
    g.findFile = lambda rel: str(tmp_path / "mine" / rel) if (tmp_path / "mine" / rel).is_file() \
        else (_ for _ in ()).throw(RuntimeError("not found"))
    _kernel(g, tmp_path)
    before = fp(g)
    assert not before["blind"]
    (user / "made_up.cl").write_text("kernel changed, longer")
    assert S.compare(before, fp(g))["changed"]


def test_a_relative_file_found_nowhere_cant_be_told(g, tmp_path, monkeypatch):
    monkeypatch.delenv("HFS", raising=False)
    _kernel(g, tmp_path)
    assert any("relative path" in b["why"] for b in fp(g)["blind"])


# ------------------------------------------------------------------ PC run 5

RUN5_PRECOOK = [{"frame": 1, "seconds": 4.30, "bytes": 13185, "startup": True},
                {"frame": 2, "seconds": 1.25, "bytes": 35636, "startup": False},
                {"frame": 3, "seconds": 0.07, "bytes": 36018, "startup": False}]


def test_the_full_cache_after_a_precook_pays_its_own_start_up():
    frames = list(range(1, 49))
    plain = S.forecast(RUN5_PRECOOK, frames)
    again = S.forecast(RUN5_PRECOOK, frames, restart=True)
    assert again["restart_seconds"] == pytest.approx(4.30)
    assert again["time_low"] == pytest.approx(plain["time_low"] + 4.30)
    assert again["time_low"] <= 13.82                  # the run's actual total, frames 1-48
    assert "starting again" in S.describe(again, lambda b: f"{b} B")


def test_no_restart_is_added_when_nothing_is_left():
    fc = S.forecast(RUN5_PRECOOK, [1, 2, 3], restart=True)
    assert fc["restart_seconds"] == 0.0


def test_a_dop_import_of_a_network_in_its_own_object_doesnt_read_the_object(g, tmp_path):
    """PC run 5: the MPM solver's own DOP network; moving and turning the object moved no
    point."""
    obj = _with_import(g, tmp_path, doppath="../dopnet1")
    before = fp(g)
    assert obj.path() not in {e["path"] for e in before["nodes"].values()}
    obj.ps["tx"].value = 5.0
    assert not S.compare(before, fp(g))["changed"]


def test_a_dop_import_named_by_a_stamps_default_in_its_own_object(g, tmp_path):
    """PC run 6: mpmsolver's inner dop_geometry has doppath `stamps("..", "DOPNET", "../..")`."""
    obj = _with_import(g, tmp_path, doppath='`stamps("..", "DOPNET", "../dopnet1")`')
    assert obj.path() not in {e["path"] for e in fp(g)["nodes"].values()}


def test_a_dop_import_named_by_another_expression_still_reads_the_object(g, tmp_path):
    obj = _with_import(g, tmp_path, doppath='`chs("../netpath")`')
    assert obj.path() in {e["path"] for e in fp(g)["nodes"].values()}
