"""Locked assets, output paths and saved records, from the 22.0.508 PC run 2 (Dec 25).

What the run showed: a saved record never equalled a fresh reading (tuples in, lists out);
the solver's checkpoint folder, written by caching, counted as an input file; references from
SideFX's own locked assets to their own insides made 521 nodes, 4 of them "blind", and kept
about 600 KB of SideFX's code in every record. The text here is made up; only the shapes
(tuples, keys, expressions, long code) come from that record.
"""
import json
from pathlib import Path

import pytest
from synapse.sims import cache_control as C
from synapse.sims import smart_cache as S

from tests.test_smart_cache import G, Defn, Key, Node, Parm, fp


@pytest.fixture()
def g(tmp_path):
    return G(tmp_path.as_posix())


CODE = "# made-up code that reads nothing outside\n" + "x = 1\n" * 60
OTHER = "hou.node('/obj/elsewhere').geometry()\n" + "y = 2\n" * 60


def _asset(g, tmp_path, code=CODE):
    """A locked asset like a SideFX solver: a python node, a DOP network with an explicit
    cache path made by an expression, and an output node that references it."""
    lib = tmp_path / "OPlibSop.hda"
    lib.write_bytes(b"lib")
    a = Node(g, "/obj/sand/solver2", "mpmsolver", {"substeps": 2,
             "savecheckpoints": 0,
             "checkpoint_basedir": Parm("checkpoint_basedir", "$HIP/geo", file=True),
             "remap": Parm("remap", "x")}, definition=Defn(str(lib), 100))
    py = Node(g, "/obj/sand/solver2/force_dirty", "python", {"python": code})
    dop = Node(g, "/obj/sand/solver2/dopnet1", "dopnet", {
        "explicitcache": Parm("explicitcache", 0),
        "explicitcachename": Parm("explicitcachename",
                                  '`chs("../checkpoint_basedir")`/x.$SF.sim', file=True)})
    dop.ps["explicitcache"].keys = [Key(1, 0.0, 'ch("../savecheckpoints")')]
    out = Node(g, "/obj/sand/solver2/output0", "output", {})
    a.kids, out.wires = [py, dop, out], [dop]
    a.wires = [g.src]
    g.cache.wires = [a]
    return a, py, dop, out


def test_a_record_read_back_from_disk_equals_a_fresh_reading(g):
    g.solver.ps["gravity"].keys = [Key(1, -9.8), Key(40, -9.8, "$F*0.1")]
    rec = S.new_record("cache", g.cache.path(), 1, "/c/v1", list(range(1, 25)), fp(g))
    S.write_record(g.cache, rec)
    g.cache.data = json.loads(json.dumps(g.cache.data))       # saved in the .hip, reopened
    back = S.read_records(g.cache)[-1]["fingerprint"]
    raw = dict(fp(g))
    assert not S.compare(back, raw)["changed"]
    assert not S.compare(raw, back)["changed"]


def test_references_into_a_locked_asset_are_not_read_as_nodes(g, tmp_path):
    a, py, dop, out = _asset(g, tmp_path)
    now = fp(g)
    paths = {e["path"] for e in now["nodes"].values()}
    assert a.path() in paths and not any(p.startswith(a.path() + "/") for p in paths)
    entry = [e for e in now["nodes"].values() if e["path"] == a.path()][0]
    assert entry["inside"]["read"] is True and entry["inside"]["nodes"] == 3


def test_code_inside_a_locked_asset_that_reads_elsewhere_is_cant_tell(g, tmp_path):
    _asset(g, tmp_path, code=OTHER)
    assert any(b["path"].endswith("force_dirty") for b in fp(g)["blind"])


def test_settled_code_inside_an_asset_is_not_blind_until_its_text_changes(g, tmp_path, monkeypatch):
    import hashlib
    a, py, dop, out = _asset(g, tmp_path, code=OTHER)
    digest = hashlib.sha256(OTHER.encode()).hexdigest()
    monkeypatch.setitem(S._SETTLED_INSIDE, ("Sop/mpmsolver", "force_dirty", "python", digest),
                        "read by hand")
    now = fp(g)
    assert not now["blind"]
    entry = [e for e in now["nodes"].values() if e["path"] == a.path()][0]
    assert entry["inside"]["settled"] == ["force_dirty python: read by hand"]
    py.ps["python"].value = OTHER + "z = 3\n"
    assert any(b["path"].endswith("force_dirty") for b in fp(g)["blind"])


def test_a_checkpoint_folder_that_caching_creates_is_not_an_input(g, tmp_path):
    _asset(g, tmp_path)
    before = fp(g)
    assert not before["blind"]
    (tmp_path / "geo").mkdir()
    assert not S.compare(before, fp(g))["changed"]


def test_checkpoints_switched_on_are_cant_tell(g, tmp_path):
    a, py, dop, out = _asset(g, tmp_path)
    a.ps["savecheckpoints"].value = 1
    dop.ps["explicitcache"].keys = []
    dop.ps["explicitcache"].value = 1
    blind = fp(g)["blind"]
    assert any("resume" in b["why"] for b in blind)


def test_an_editable_node_inside_a_locked_asset_is_read_in_full(g, tmp_path):
    a, py, dop, out = _asset(g, tmp_path)
    knob = Node(g, "/obj/sand/solver2/editable_force", "popforce", {"amp": 1.0})
    knob.editable = True
    a.kids.append(knob)
    out_ = S.compare(fp(g), (lambda: (setattr(knob.ps["amp"], "value", 2.0), fp(g))[1])())
    assert out_["changed"] and any("editable_force" in r for r in out_["reasons"])


def test_a_reference_from_inside_an_asset_to_outside_is_followed(g, tmp_path):
    a, py, dop, out = _asset(g, tmp_path)
    inner = Node(g, "/obj/sand/solver2/scale_in", "null", {"s": Parm("s", 0.0)})
    inner.ps["s"].keys = [Key(1, 0.0, 'ch("/obj/ctrl/null1/scale")')]
    a.kids.append(inner)
    before = fp(g)
    g.ctrl.ps["scale"].value = 3.0
    diff = S.compare(before, fp(g))
    assert diff["changed"] and any("scale" in r for r in diff["reasons"])


def test_long_text_is_kept_as_a_hash_and_named_by_its_first_line(g):
    g.solver.ps["notes"] = Parm("notes", "first line here\n" + "words " * 100)
    before = fp(g)
    kept = [e for e in before["nodes"].values() if e["path"] == g.solver.path()][0]["parms"]
    assert set(kept["notes"]) == {"text_sha256", "first", "length"}
    g.solver.ps["notes"].value = "first line here\n" + "other " * 100
    diff = S.compare(before, fp(g))
    assert diff["changed"] and any("first line here" in r for r in diff["reasons"])


def test_a_record_with_full_text_compares_with_a_hashed_one(g):
    """Records written before hashing keep their text; the same scene still matches."""
    g.solver.ps["notes"] = Parm("notes", "x" * 500)
    old = json.loads(json.dumps(fp(g)))
    for e in old["nodes"].values():
        if e["path"] == g.solver.path():
            e["parms"]["notes"] = "x" * 500                    # as an older build kept it
    assert not S.compare(old, fp(g))["changed"]


def test_an_earlier_builds_record_says_cant_tell(g, tmp_path):
    folder = str(tmp_path / "v1")
    frames = list(range(1, 4))
    Path(folder).mkdir()
    for f in frames:
        Path(folder, f"cache.{f:04d}.bgeo.sc").write_bytes(b"x")
    old = dict(fp(g))
    old.pop("schema")
    rec = S.new_record("cache", g.cache.path(), 1, folder, frames, old)
    rec["ended"] = "complete"
    S.write_record(g.cache, rec)
    out = S.state(g.cache, g, folder_files=lambda v: C._frames_on_disk(folder),
                  current_version=1, frames=frames)
    assert out["state"] == "cant_tell" and "earlier SYNAPSE build" in out["says"]


def test_a_record_of_the_runs_shape_is_small(g, tmp_path):
    a, py, dop, out = _asset(g, tmp_path)
    for i in range(120):                       # a solver with many parms, some long
        a.ps[f"p{i}"] = Parm(f"p{i}", "v" * (300 if i % 10 == 0 else 8))
    size = len(json.dumps(fp(g)))
    assert size < 20_000, size


def test_a_wrangle_inside_an_asset_whose_vop_takes_chs_of_its_snippet_is_read_through(g, tmp_path):
    """22.0.508: every attribwrangle's inner attribvop1 vexsnippet is keyed chs("../snippet")
    (35 of them in the sand scene). The text it points at is what counts."""
    a, py, dop, out = _asset(g, tmp_path)
    w = Node(g, "/obj/sand/solver2/set_attr", "attribwrangle", {"snippet": "@a = 1;"})
    vop = Node(g, "/obj/sand/solver2/set_attr/attribvop1", "attribvop", {"vexsnippet": ""})
    vop.ps["vexsnippet"].keys = [Key(1, None, 'chs("../snippet")')]
    w.kids = [vop]
    a.kids.append(w)
    assert not fp(g)["blind"]
    w.ps["snippet"].value = 'v@P = point("/obj/other/geo", "P", 0);'
    assert any(b["path"].endswith("attribvop1") or b["path"].endswith("set_attr")
               for b in fp(g)["blind"])


def test_any_other_expression_on_code_inside_an_asset_is_cant_tell(g, tmp_path):
    a, py, dop, out = _asset(g, tmp_path)
    py.ps["python"].keys = [Key(1, None, 'chs("/obj/elsewhere/code")')]
    assert any(b["path"].endswith("force_dirty") for b in fp(g)["blind"])
