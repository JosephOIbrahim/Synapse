"""One independent read of the smart cache (Dec 25, on 5.109): ways a changed scene could
still read as up to date, each shown here first against the stand-in. Made-up scenes."""
from pathlib import Path

import pytest
from synapse.sims import smart_cache as S

from tests.test_smart_cache import G, Defn, Key, Node, Parm, fp


@pytest.fixture()
def g(tmp_path):
    return G(tmp_path.as_posix())


def _diff(g, before):
    return S.compare(before, fp(g))


def _stale_or_blind(g, before):
    now = fp(g)
    return bool(S.compare(before, now)["changed"] or now["blind"])


# ------------------------------------------------------------------ wires and keys

def test_a_rewire_to_a_node_still_waiting_to_be_read_is_seen(g):
    m = Node(g, "/obj/sand/merge", "merge")
    d = Node(g, "/obj/sand/D", "box", {"size": 1})
    e = Node(g, "/obj/sand/E", "box", {"size": 2})
    b, f = Node(g, "/obj/sand/B", "null"), Node(g, "/obj/sand/F", "null")
    c = Node(g, "/obj/sand/C", "xform", {"t": 1})
    b.wires, f.wires, c.wires, m.wires = [d], [e], [d], [b, f, c]
    g.solver.wires = [m]
    before = fp(g)
    c.wires = [e]
    assert _diff(g, before)["changed"]


def test_a_full_read_isnt_hidden_by_an_earlier_transform_only_read(g):
    obj = Node(g, "/obj/col", "geo", {"tx": 0}, "Object")
    out = Node(g, "/obj/col/OUT", "box", {"size": 1})
    shown = Node(g, "/obj/col/shown", "box", {"size": 1})
    obj.kids, obj.display = [out, shown], shown
    near = Node(g, "/obj/sand/om1", "object_merge",
                {"objpath1": Parm("objpath1", "/obj/col/OUT", kind="node")})
    n = Node(g, "/obj/sand/n", "null")
    far = Node(g, "/obj/sand/om2", "object_merge",
               {"objpath1": Parm("objpath1", "/obj/col", kind="node"), "xformtype": "none"})
    n.wires, near.wires, g.solver.wires = [far], [n], [near]
    before = fp(g)
    shown.ps["size"].value = 9
    assert _diff(g, before)["changed"]


def test_a_subnets_control_null_is_read(g):
    sub = Node(g, "/obj/sand/sub", "subnet", {"amp": 0.0})
    ctrl = Node(g, "/obj/sand/sub/CTRL", "null", {"amp": 1.0})
    w = Node(g, "/obj/sand/sub/out", "xform", {"t": 0.0})
    w.ps["t"].keys = [Key(1, 0, 'ch("../amp")')]
    sub.ps["amp"].keys = [Key(1, 0, 'ch("CTRL/amp")')]
    sub.kids, sub.display, g.solver.wires = [ctrl, w], w, [sub]
    before = fp(g)
    ctrl.ps["amp"].value = 5.0
    assert _diff(g, before)["changed"]


# ------------------------------------------------------------------ input files

def test_a_braced_frame_before_a_suffix_is_a_sequence(g):
    p = Path(g.folder, "geo.0001_v2.bgeo")
    p.write_bytes(b"a")
    g.src.ps["geo"] = Parm("geo", "$HIP/geo.${F4}_v2.bgeo", file=True)
    before = fp(g)
    assert before["nodes"]["0.0"]["files"]["geo"]["sequence"] == 1
    p.write_bytes(b"changed!!")
    assert _diff(g, before)["changed"]


def test_a_bare_frame_running_on_into_a_name_cant_be_told(g):
    g.src.ps["geo"] = Parm("geo", "$HIP/geo.$F4_v2.bgeo", file=True)
    assert any("running on" in b["why"] for b in fp(g)["blind"])


def test_a_folder_with_brackets_isnt_a_pattern(g):
    d = Path(g.folder, "sh[1]")
    d.mkdir()
    p = d / "a.0001.bgeo"
    p.write_bytes(b"a")
    g.src.ps["geo"] = Parm("geo", "$HIP/sh[1]/a.$F4.bgeo", file=True)
    before = fp(g)
    assert before["nodes"]["0.0"]["files"]["geo"]["sequence"] == 1
    p.write_bytes(b"changed!!")
    assert _diff(g, before)["changed"]


@pytest.mark.parametrize("code", ['f@d = volumesample("/data/wind.vdb", 0, @P);',
                                  'v@v = primuv("/data/a.bgeo", "v", 0, 0);',
                                  'i@n = npoints("/data/a.bgeo");',
                                  'i@n = npoints("wind.vdb");'])
def test_code_that_reads_a_file_cant_be_told(g, code):
    w = Node(g, "/obj/sand/w", "attribwrangle", {"snippet": code})
    w.wires, g.solver.wires = [g.src], [w]
    assert fp(g)["blind"]


def test_code_with_only_its_own_inputs_stays_readable(g):
    w = Node(g, "/obj/sand/w", "attribwrangle",
             {"snippet": 'i@n = npoints(0); printf("%d\\n", @ptnum);'})
    w.wires, g.solver.wires = [g.src], [w]
    assert not fp(g)["blind"]


# ------------------------------------------------------------------ other sources

def test_a_chop_channel_in_an_expression_is_followed(g):
    wave = Node(g, "/obj/motion/wave1", "wave", {"amp": 1.0}, category="Chop")
    g.solver.ps["gravity"].keys = [Key(1, 0, 'chop("/obj/motion/wave1/chan1")')]
    before = fp(g)
    wave.ps["amp"].value = 7.0
    assert _diff(g, before)["changed"]


def test_a_parm_exported_from_a_chop_follows_the_chop(g):
    wave = Node(g, "/obj/motion/wave1", "wave", {"amp": 1.0}, category="Chop")
    track = type("Track", (), {"chopNode": lambda s: wave})()
    g.solver.ps["gravity"].overrideTrack = lambda: track
    before = fp(g)
    wave.ps["amp"].value = 7.0
    assert _diff(g, before)["changed"]


def test_an_objects_displayed_node_counts_beside_its_output_node(g):
    obj = Node(g, "/obj/col", "geo", {}, "Object")
    old = Node(g, "/obj/col/out0", "output")
    shown = Node(g, "/obj/col/shown", "box", {"size": 1})
    obj.kids, obj.display = [old, shown], shown
    g.src.ps["target"] = Parm("target", "/obj/col", kind="node")
    before = fp(g)
    shown.ps["size"].value = 9
    assert _diff(g, before)["changed"]


def test_an_assets_text_parm_naming_a_node_is_followed_with_its_object(g, tmp_path):
    lib = tmp_path / "u.hda"
    lib.write_bytes(b"l")
    other = Node(g, "/obj/other", "geo", {"tx": 0.0}, "Object")
    tgt = Node(g, "/obj/other/OUT", "box", {"size": 1})
    other.kids = [tgt]
    a = Node(g, "/obj/sand/tool", "mytool", {"target": "/obj/other/OUT"},
             definition=Defn(str(lib), 1))
    om = Node(g, "/obj/sand/tool/om", "object_merge",
              {"objpath1": Parm("objpath1", '`chs("../target")`', kind="node")})
    a.kids, g.solver.wires = [om], [a]
    before = fp(g)
    tgt.ps["size"].value = 9
    assert _stale_or_blind(g, before)
    tgt.ps["size"].value = 1
    other.ps["tx"].value = 3.0
    assert _stale_or_blind(g, before)


def test_a_text_parm_of_slash_obj_doesnt_read_every_object(g):
    g.src.ps["where"] = Parm("where", "/obj")
    assert all(not e["path"].startswith("/obj/") or e["path"].startswith("/obj/sand")
               for e in fp(g)["nodes"].values())


# ------------------------------------------------------------------ reads that fail

def test_an_asset_whose_contents_cant_be_read_cant_be_told(g, tmp_path):
    lib = tmp_path / "u.hda"
    lib.write_bytes(b"l")
    a = Node(g, "/obj/sand/tool", "mytool", {}, definition=Defn(str(lib), 1))
    g.solver.wires = [a]

    def boom():
        raise RuntimeError("unreadable")
    a.children = boom
    assert fp(g)["blind"]


def test_a_node_whose_parms_cant_be_read_cant_be_told(g):
    def boom():
        raise RuntimeError("unreadable")
    g.src.parms = boom
    assert any(b["path"] == g.src.path() for b in fp(g)["blind"])


# ------------------------------------------------------------------ the record

def test_writing_a_record_stays_out_of_undo(g):
    calls = []

    class Off:
        def __enter__(self):
            calls.append("off")

        def __exit__(self, *a):
            calls.append("on")
    hou = type("H", (), {"undos": type("U", (), {"disabler": staticmethod(Off)})()})()
    S.write_record(g.cache, {"id": "r1", "fingerprint": fp(g)}, hou=hou)
    assert calls == ["off", "on"]
    assert "r1" in g.cache.userData(S.USER_DATA_KEY)
