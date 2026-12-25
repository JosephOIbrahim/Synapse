"""Second outside break-in (Dec 25): each test asserts the correct verdict.

Written by a helper that didn't write the cache code, on stand-ins. The ones marked xfail
are known and on the later list; "can't tell" or "out of date" there errs on the safe side
unless the reason says otherwise."""
import json
import os
from pathlib import Path

import pytest
from synapse.sims import cache_control as C
from synapse.sims import smart_cache as S

from tests.test_smart_cache import G, Defn, Key, Node, Parm
from tests.test_smart_cache_values import ObjParm, Ramp

FR = list(range(1, 25))


@pytest.fixture()
def g(tmp_path):
    return G(tmp_path.as_posix())


def recorded(g, frames=FR):
    """Record a complete cache with real files, round-tripped through the node's JSON."""
    folder = Path(g.folder, "out", "v1")
    folder.mkdir(parents=True, exist_ok=True)
    files = {}
    for f in frames:
        p = folder / f"cache.{f:04d}.bgeo.sc"
        p.write_bytes(b"x")
        files[f] = str(p)
    rec = S.new_record("cache", g.cache.path(), 1, str(folder), frames,
                       S.fingerprint(g.cache, g, frames))
    rec["ended"] = "complete"
    rec["files"] = {str(f): S._file_stamp(p) for f, p in files.items()}
    S.write_record(g.cache, rec)
    g.cache.data = json.loads(json.dumps(g.cache.data))
    return lambda: S.state(g.cache, g, folder_files=lambda v: files, current_version=1,
                           frames=frames)


def expect_stale(st):
    out = st()
    assert out["state"] != "up_to_date", out["says"]


def expect_fresh(st):
    out = st()
    assert out["state"] == "up_to_date", (out["state"], out["says"])


def wrangle(g, code):
    w = Node(g, "/obj/sand/wrangle", "attribwrangle", {"snippet": code})
    w.wires = [g.src]
    g.solver.wires = [w]
    return w


# ------------------------------------------------------------- A: stale called fresh

def test_A_file_parm_set_by_expression_and_file_changes(g):
    g.ctrl.ps["path"] = Parm("path", "$HIP/rock.bgeo")
    g.src.ps["geo"].keys = [Key(1, None, 'chs("/obj/ctrl/null1/path")')]
    g.src.ps["geo"].unexpandedString = lambda: (_ for _ in ()).throw(RuntimeError("expr"))
    st = recorded(g)
    Path(g.folder, "rock.bgeo").write_bytes(b"r" * 999)
    expect_stale(st)


def _subnet(g):
    net = Node(g, "/obj/sand/sub", "subnet", {})
    a = Node(g, "/obj/sand/sub/scatter", "scatter", {"n": 100})
    b = Node(g, "/obj/sand/sub/jitter", "xform", {"s": 1.0})
    b.wires = [a]
    out = Node(g, "/obj/sand/sub/output0", "output", {})
    out.wires = [b]
    net.kids = [a, b, out]
    g.solver.wires = [net]
    return net, a, b, out


def test_A_subnet_display_flag_off_output_node_edit_after_flag(g):
    net, a, b, out = _subnet(g)
    net.display = a                       # viewing an intermediate node; Output SOP still result
    st = recorded(g)
    b.ps["s"].value = 5.0
    expect_stale(st)


def test_A_vex_single_quoted_outside_path(g):
    wrangle(g, "v@P = point('/obj/other/geo', 'P', @ptnum);")
    st = recorded(g)          # the other geometry can now change unseen
    expect_stale(st)


@pytest.mark.parametrize("code", [
    'i@n = npoints("/obj/other/geo");',
    'f@d = volumesample("/obj/other/vol", 0, @P);',
    'string path = "/obj/other/geo"; v@P = point(path, "P", @ptnum);',
    '#include "mylib.h"\nv@v = myforce(@P);',
])
def test_A_vex_other_outside_reads(g, code):
    wrangle(g, code)
    expect_stale(recorded(g))


def test_A_rename_node_that_uses_OS(g):
    g.src.ps["groupname"] = Parm("groupname", "$OS")
    st = recorded(g)
    g.nodes.pop("/obj/sand/source")
    g.src._path = "/obj/sand/water"
    g.nodes[g.src._path] = g.src
    expect_stale(st)


def test_A_scene_fps_changed(g):
    g.fps_value = 24.0
    g.fps = lambda: g.fps_value
    st = recorded(g)
    g.fps_value = 48.0
    expect_stale(st)


def test_A_playbar_start_changes_sim_start_expression(g):
    g.range = [1.0, 24.0]
    g.playbar = type("PB", (), {"frameRange": staticmethod(lambda: tuple(g.range))})
    g.env["FSTART"] = "1"
    g.solver.ps["startframe"] = Parm("startframe", 1)
    g.solver.ps["startframe"].keys = [Key(1, None, "$FSTART")]
    st = recorded(g)
    g.env["FSTART"] = "-20"
    g.range = [-20.0, 24.0]
    expect_stale(st)


def test_A_expression_language_switched_same_text(g):
    p = g.solver.ps["gravity"]
    p.keys = [Key(1, None, "7/2")]                  # 3.5 in Python, 3 in old Hscript ints
    st = recorded(g)
    p.keys = [Key(1, None, "7/2", lang="exprLanguage.Python")]
    expect_stale(st)


def test_A_sequence_frame_before_cache_range_changed(g):
    for f in range(1, 25):
        Path(g.folder, f"in.{f:04d}.bgeo").write_bytes(b"a")
    g.src.ps["geo"] = Parm("geo", g.folder + "/in.$F4.bgeo", file=True)
    st = recorded(g, frames=list(range(10, 25)))      # sim pre-rolls from frame 1
    Path(g.folder, "in.0001.bgeo").write_bytes(b"a" * 50)
    expect_stale(st)


def test_A_relative_file_path(g, tmp_path, monkeypatch):
    other = tmp_path / "cwd"
    other.mkdir()
    monkeypatch.chdir(other)              # Houdini's cwd is not necessarily $HIP
    g.src.ps["geo"].value = "rock.bgeo"
    st = recorded(g)
    Path(g.folder, "rock.bgeo").write_bytes(b"r" * 99)
    expect_stale(st)


def test_A_udim_file_changed(g):
    Path(g.folder, "mask.1001.exr").write_bytes(b"a")
    g.src.ps["geo"].value = "$HIP/mask.<UDIM>.exr"
    st = recorded(g)
    Path(g.folder, "mask.1001.exr").write_bytes(b"a" * 40)
    expect_stale(st)


def test_A_hard_lock_flag_released(g):
    g.src.hard = True
    g.src.isHardLocked = lambda: g.src.hard
    st = recorded(g)
    g.src.hard = False                    # frozen geometry is replaced by a fresh cook
    expect_stale(st)


def _merge(g, xformtype=1, parent=None):
    """An Object Merge in the sim's network bringing in /obj/mover/box, as in Houdini."""
    mover = Node(g, "/obj/mover", "geo", {"tx": 0.0, "ty": 0.0}, category="Object")
    box = Node(g, "/obj/mover/box", "box", {"size": 1.0})
    mover.kids, mover.display = [box], box
    if parent is not None:
        mover.wires = [parent]
    om = Node(g, "/obj/sand/merge_in", "object_merge",
              {"xformtype": xformtype, "objpath1": "/obj/mover/box", "xformpath": ""})
    g.solver.wires = [g.src, om]
    return mover, box, om


@pytest.mark.parametrize("mode", [1, 2])           # Into This Object, Into Specified Object
def test_A_object_merge_source_object_moved(g, mode):
    mover, box, om = _merge(g, mode)
    st = recorded(g)
    mover.ps["tx"].value = 10.0
    expect_stale(st)
    mover.ps["tx"].value = 0.0
    expect_fresh(st)


def test_A_object_merge_parent_object_moved(g):
    rig = Node(g, "/obj/rig", "null", {"tx": 0.0}, category="Object")
    mover, box, om = _merge(g, 1, parent=rig)
    st = recorded(g)
    rig.ps["tx"].value = 5.0
    expect_stale(st)


def test_A_object_merge_into_this_object_moved(g):
    sand = Node(g, "/obj/sand", "geo", {"tx": 0.0}, category="Object")
    mover, box, om = _merge(g, 1)
    st = recorded(g)
    sand.ps["tx"].value = 2.0                       # the object it merges into
    expect_stale(st)


def test_A_object_merge_by_pattern_is_cant_tell(g):
    mover, box, om = _merge(g, 1)
    om.ps["objpath1"].value = "/obj/mov*/box"
    assert recorded(g)()["state"] == "cant_tell"


def test_B_object_merge_with_no_transform_ignores_moves(g):
    mover, box, om = _merge(g, 0)
    st = recorded(g)
    mover.ps["tx"].value = 10.0
    expect_fresh(st)


def test_A_pretransform_changed(g):
    mover, box, om = _merge(g, 1)
    mover.pre = [1.0] * 16
    mover.preTransform = lambda: type("M", (), {"asTuple": lambda s: tuple(mover.pre)})()
    st = recorded(g)
    mover.pre = [2.0] * 16
    expect_stale(st)


def test_A_keyed_code_in_locked_asset_reads_outside(g, tmp_path):
    lib = tmp_path / "a.hda"
    lib.write_bytes(b"l")
    a = Node(g, "/obj/sand/asset", "my_asset", {}, definition=Defn(str(lib), 1))
    inner = Node(g, "/obj/sand/asset/file1", "file",
                 {"file": Parm("file", "x", file=True)})
    inner.ps["file"].keys = [Key(1, None, 'chs("/obj/ctrl/null1/p")')]
    inner.ps["file"].unexpandedString = lambda: (_ for _ in ()).throw(RuntimeError("expr"))
    a.kids = [inner]
    g.solver.wires = [a]
    expect_stale(recorded(g))


# ------------------------------------------------------------- B: fresh called stale

@pytest.mark.xfail(strict=True, reason='safe side: any hou. call in Python code counts as an outside read')
def test_B_default_python_sop(g):
    w = Node(g, "/obj/sand/py", "python",
             {"python": "node = hou.pwd()\ngeo = node.geometry()\n"})
    w.wires = [g.src]
    g.solver.wires = [w]
    expect_fresh(recorded(g))


@pytest.mark.xfail(strict=True, reason='later: a folder path is stamped by its time')
def test_B_cache_creates_folder_inside_upstream_directory_parm(g):
    Path(g.folder, "geo").mkdir()
    g.src.ps["basedir"] = Parm("basedir", "$HIP/geo", file=True)
    st = recorded(g)
    os.utime(Path(g.folder, "geo"), ns=(1, 1))
    st = recorded(g)
    Path(g.folder, "geo", "cache").mkdir()           # the cache makes its own folder
    expect_fresh(st)


def test_B_subnet_display_flag_moved_output_node_unchanged(g):
    net, a, b, out = _subnet(g)
    net.display = out
    st = recorded(g)
    net.display = a
    expect_fresh(st)


@pytest.mark.xfail(strict=True, reason='safe side: the expression text changed')
def test_B_rename_referenced_node_houdini_rewrites_ch_path(g):
    g.src.ps["gravity"] = Parm("gravity", 1.0)
    g.src.ps["gravity"].keys = [Key(1, None, 'ch("/obj/ctrl/null1/scale")')]
    st = recorded(g)
    g.nodes.pop("/obj/ctrl/null1")
    g.ctrl._path = "/obj/ctrl/SCALE"
    g.nodes[g.ctrl._path] = g.ctrl
    g.src.ps["gravity"].keys = [Key(1, None, 'ch("/obj/ctrl/SCALE/scale")')]
    expect_fresh(st)


def test_B_synapse_cache_mode_added_upstream(g):
    st = recorded(g)
    g.src.ps[C.MODE_PARM] = Parm(C.MODE_PARM, 1)   # what set_mode(src, "auto") adds
    expect_fresh(st)


def test_B_folder_tab_switched(g):
    g.solver.ps["folder0"] = Parm("folder0", 0)    # tab parms are listed by node.parms()
    kind = type("K", (), {"name": lambda self: "FolderSet"})()
    g.solver.ps["folder0"].parmTemplate = lambda: type("T", (), {"type": lambda s: kind,
                                                                 "stringType": lambda s: "x"})()
    st = recorded(g)
    g.solver.ps["folder0"].value = 2
    expect_fresh(st)


def test_B_checkpoint_gate_single_quoted_ch_off(g):
    g.solver.ps["savecheckpoints"] = Parm("savecheckpoints", 0)
    dop = Node(g, "/obj/sand/solver/dop", "dopnet", {
        "explicitcache": Parm("explicitcache", 0),
        "explicitcachename": Parm("explicitcachename", "$HIP/x.$SF.sim", file=True)},
        category="Sop")
    dop.ps["explicitcache"].keys = [Key(1, 0.0, "ch('../savecheckpoints')")]
    g.solver.kids, g.solver.display = [dop], dop
    expect_fresh(recorded(g))


@pytest.mark.xfail(strict=True, reason="safe side: a path made by an expression inside an asset is can't tell")
def test_B_locked_asset_inner_path_from_own_parm(g, tmp_path):
    lib = tmp_path / "a.hda"
    lib.write_bytes(b"l")
    a = Node(g, "/obj/sand/fc_up", "filecache::2.0", {"sopoutput": "$HIP/rock.bgeo"},
             definition=Defn(str(lib), 1))
    inner = Node(g, "/obj/sand/fc_up/file1", "file",
                 {"file": Parm("file", '`chs("../sopoutput")`', file=True)})
    a.kids = [inner]
    g.solver.wires = [a]
    expect_fresh(recorded(g))


def test_B_nan_value(g):
    g.solver.ps["gravity"].value = float("nan")
    expect_fresh(recorded(g))


def test_B_long_node_path_with_blind_code_does_not_crash(g):
    w = Node(g, "/obj/sand/" + "w" * 220, "attribwrangle", {"snippet": 'hou.node("/x")'})
    w.wires = [g.src]
    g.solver.wires = [w]
    assert recorded(g)()["state"] == "cant_tell"


# ------------------------------------------------------------- held (real risks, passed)

def test_held_ramp_long_text_expression_keys_roundtrip(g):
    g.solver.ps["ramp"] = ObjParm("ramp", Ramp([0.0, 1.0], [0.0, 1.0]))
    g.solver.ps["notes"] = Parm("notes", "n\n" * 400)
    g.solver.ps["gravity"].keys = [Key(1, -9.8), Key(40, None, "$F*0.1 + " + "1+" * 200 + "1")]
    expect_fresh(recorded(g))


def test_held_ramp_value_change(g):
    g.solver.ps["ramp"] = ObjParm("ramp", Ramp([0.0, 1.0], [0.0, 1.0]))
    st = recorded(g)
    g.solver.ps["ramp"].value = Ramp([0.0, 1.0], [0.0, 0.5])
    expect_stale(st)


def test_held_rename_and_parm_order(g):
    st = recorded(g)
    g.solver.ps = dict(reversed(list(g.solver.ps.items())))
    g.nodes.pop("/obj/sand/solver")
    g.solver._path = "/obj/sand/s2"
    g.nodes[g.solver._path] = g.solver
    expect_fresh(st)


def test_held_checkpoint_gate_driven_by_other_expression_is_not_fresh(g):
    g.src.t._name = "mpmsolver"
    g.src.ps["savecheckpoints"] = Parm("savecheckpoints", 0)
    g.src.ps["savecheckpoints"].keys = [Key(1, 0.0, "$F>0")]
    g.src.ps["checkpoint_basedir"] = Parm("checkpoint_basedir", "$HIP/cp", file=True)
    expect_stale(recorded(g))
