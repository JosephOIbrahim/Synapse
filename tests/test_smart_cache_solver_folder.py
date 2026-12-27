"""A fresh cache stays up to date when only a folder its solver could write to has changed.

Six solvers name a folder for checkpoints. It is $HIP/geo unless changed, the folder File
Cache writes to as well, so writing the cache itself changes the folder's time. Seen with
Pyro Solver in Houdini 22.0.508, with checkpoints off."""
import json
from pathlib import Path

import pytest
from synapse.sims import smart_cache as S

from tests.test_smart_cache import G, Node, Parm

FR = list(range(1, 9))
SOLVERS = [("mpmsolver", "savecheckpoints"), ("pyrosolver", "savecheckpoints"),
           ("vellumsolver", "savecheckpoints"), ("rbdbulletsolver", "savecheckpoints"),
           ("whitewatersolver", "savecheckpoints"), ("flipsolver", "explicitcache")]
CACHES = ["filecache::2.0", "vellumio::2.0", "rbdio::2.0"]
CATALOGUE = Path(__file__).resolve().parents[1] / "rag/catalog/h22.0.508/Sop.json"


@pytest.fixture()
def g(tmp_path):
    return G(tmp_path.as_posix())


def _solver(g, kind, gate, on=0):
    g.solver.t._name = kind
    g.solver.ps[gate] = Parm(gate, on)
    g.solver.ps["checkpoint_basedir"] = Parm("checkpoint_basedir", "$HIP/geo", file=True)


def _cache(g):
    """Cache as cache_control does: read the scene, write the files, then keep the record."""
    before = S.fingerprint(g.cache, g, FR)
    folder = Path(g.folder, "geo", "smoke", "v1")
    folder.mkdir(parents=True)
    files = {}
    for f in FR:
        p = folder / f"smoke.{f:04d}.bgeo.sc"
        p.write_bytes(b"x")
        files[f] = str(p)
    rec = S.new_record("cache", g.cache.path(), 1, str(folder), FR, before)
    rec["ended"], rec["files"] = "complete", {str(f): S._file_stamp(p) for f, p in files.items()}
    S.write_record(g.cache, rec)
    g.cache.data = json.loads(json.dumps(g.cache.data))
    return lambda: S.state(g.cache, g, folder_files=lambda v: files, current_version=1, frames=FR)


@pytest.mark.parametrize("kind,gate", SOLVERS)
@pytest.mark.parametrize("folder_there", [True, False])
def test_a_fresh_cache_is_up_to_date(g, kind, gate, folder_there):
    _solver(g, kind, gate)
    if folder_there:
        Path(g.folder, "geo").mkdir()
    state = _cache(g)
    assert state()["state"] == "up_to_date", state()["says"]
    Path(g.folder, "geo", "another_cache").mkdir()      # another node caches beside it later
    assert state()["state"] == "up_to_date", state()["says"]


@pytest.mark.parametrize("kind,gate", SOLVERS)
def test_a_real_change_is_still_seen(g, kind, gate):
    _solver(g, kind, gate)
    state = _cache(g)
    g.solver.ps["gravity"].value = -1.0
    assert state()["state"] == "out_of_date" and "gravity" in state()["says"]


@pytest.mark.parametrize("kind,gate", SOLVERS)
def test_with_checkpoints_on_it_does_not_say_up_to_date(g, kind, gate):
    _solver(g, kind, gate, on=1)
    state = _cache(g)
    assert state()["state"] == "cant_tell" and "checkpoints" in state()["says"]


@pytest.mark.parametrize("kind,gate", SOLVERS)
def test_turning_checkpoints_on_later_is_seen(g, kind, gate):
    _solver(g, kind, gate)
    state = _cache(g)
    g.solver.ps[gate].value = 1
    assert state()["state"] == "out_of_date" and gate in state()["says"]


@pytest.mark.parametrize("kind,gate", SOLVERS)
def test_a_cache_recorded_before_this_repair_is_not_called_old_for_the_folder(g, kind, gate):
    _solver(g, kind, gate)
    state = _cache(g)
    rec = S.read_records(g.cache)[-1]
    solver = next(e for e in rec["fingerprint"]["nodes"].values() if e["path"] == g.solver.path())
    for held in (None, [1, 4096]):                      # no folder yet, or its time back then
        solver["files"]["checkpoint_basedir"] = held
        assert not S.compare(rec["fingerprint"], S.fingerprint(g.cache, g, FR))["changed"]
    assert state()["state"] == "up_to_date"


@pytest.mark.parametrize("kind", CACHES)
def test_a_cache_above_that_only_passes_through_does_not_make_it_old(g, kind):
    up = Node(g, "/obj/sand/source_cache", kind, {
        "loadfromdisk": 0, "basedir": Parm("basedir", "$HIP/geo", file=True)})
    up.wires, g.solver.wires = [g.src], [up]
    state = _cache(g)
    assert state()["state"] == "up_to_date", state()["says"]
    up.ps["loadfromdisk"].value = 1
    assert state()["state"] == "out_of_date" and "loadfromdisk" in state()["says"]


@pytest.mark.parametrize("kind", CACHES)
def test_a_cache_above_that_loads_from_disk_is_still_read(g, kind):
    up = Node(g, "/obj/sand/source_cache", kind, {
        "loadfromdisk": 1, "basedir": Parm("basedir", "$HIP/other", file=True)})
    up.wires, g.solver.wires = [g.src], [up]
    state = _cache(g)
    assert state()["state"] == "up_to_date"
    Path(g.folder, "other").mkdir()
    assert state()["state"] == "out_of_date" and "basedir" in state()["says"]


def test_every_solver_with_a_checkpoint_folder_is_covered():
    types = json.loads(CATALOGUE.read_text(encoding="utf-8"))["types"]
    found = {}
    for name, spec in types.items():
        parms = {p["name"]: p for p in spec["parms"]}
        if "checkpoint_basedir" in parms:
            is_out, gate = S._type_output_gate(f"Sop/{name}", "checkpoint_basedir")
            assert is_out, name
            assert parms[gate]["type"] == "Toggle" and not parms[gate]["default"], (name, gate)
            found[name] = gate
    assert found == dict(SOLVERS)
