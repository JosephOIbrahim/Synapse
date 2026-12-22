"""The generators can target a new build without touching another build's data.

The "22.0.999" files here are synthetic copies in a temp folder. They exercise
the scripts; they are not evidence about any Houdini build.
"""
import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NEW = "22.0.999"


def _load(relative):
    spec = importlib.util.spec_from_file_location("gen_" + Path(relative).stem, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# -- symbol table -----------------------------------------------------------

@pytest.fixture
def runtime(monkeypatch, tmp_path):
    module = _load("host/introspect_runtime.py")
    monkeypatch.setattr(module, "_data_path", lambda major=21: tmp_path / f"h{major}_symbol_table.json")
    monkeypatch.setattr(module, "build_table", lambda: {
        "houdini_version": NEW, "symbols": ["hou"], "symbol_count": 1, "truncated": False, "blake2b": "0" * 32})
    return module


def test_symbol_table_never_overwrites_another_builds(runtime, tmp_path):
    major = tmp_path / "h22_symbol_table.json"
    major.write_text(json.dumps({"houdini_version": "22.0.400"}))
    before = major.read_bytes()
    assert runtime.main([]) == 0
    assert major.read_bytes() == before
    assert json.loads((tmp_path / f"h{NEW}_symbol_table.json").read_text())["houdini_version"] == NEW


def test_symbol_table_default_is_still_the_major_file(runtime, tmp_path):
    runtime.main([])
    runtime.main([])
    assert [p.name for p in tmp_path.iterdir()] == ["h22_symbol_table.json"]


def test_symbol_table_out_option(runtime, tmp_path):
    runtime.main(["--out", str(tmp_path / "elsewhere" / "t.json")])
    assert [p.name for p in tmp_path.iterdir()] == ["elsewhere"]


# -- emitted types, docs join, guides ---------------------------------------

def test_emitted_types_audit_the_named_catalogue(tmp_path, capsys):
    module = _load("scripts/extract_emitted_node_types.py")
    assert module.main(["--build", NEW, "--out", str(tmp_path / "e.json")]) == 2
    assert NEW in capsys.readouterr().out and not (tmp_path / "e.json").exists()
    (tmp_path / "cat").mkdir()
    (tmp_path / "cat" / "Sop.json").write_text(json.dumps({"types": {"box": {}}}))
    assert module.main(["--catalog", str(tmp_path / "cat"), "--out", str(tmp_path / "e.json")]) == 1
    assert "PHANTOM: karmarendersettings" in capsys.readouterr().out
    assert (tmp_path / "e.json").is_file()


def test_docs_join_takes_a_build(monkeypatch, capsys):
    module = _load("scripts/catalog_docs_join.py")
    monkeypatch.setattr(sys, "argv", ["x", "--build", NEW])
    assert module.main() == 2 and "h" + NEW in capsys.readouterr().out


def test_guides_refuse_sources_from_another_build():
    guides = _load("rag/ingest/guides.py")
    assert guides.build(write=False)["build"] == "22.0.400"
    with pytest.raises(SystemExit, match="22.0.400, not " + NEW):
        guides.build(write=False, houdini_build=NEW)


# -- connectivity and node types --------------------------------------------

@pytest.mark.parametrize("name", ["introspect_connectivity", "introspect_nodetypes"])
def test_probe_reads_and_writes_where_told(monkeypatch, tmp_path, name):
    module = _load(f"host/{name}.py")
    seen = {}

    def build(emitted):
        seen["emitted"] = emitted
        return {"houdini_version": NEW, "entries": {} if "conn" in name else [], "probe_errors": [], "blake2b": "0" * 32,
                "punycode": {"aliases": {}}, "camera_probe": {}}

    monkeypatch.setattr(module, "build_catalog", build)
    monkeypatch.setattr(module, "NOTES_DIR", tmp_path / "notes")
    assert module.main(["--emitted", str(tmp_path / "e.json"), "--out", str(tmp_path / "o.json")]) == 0
    assert seen["emitted"] == tmp_path / "e.json" and (tmp_path / "o.json").is_file()
    assert not (tmp_path / "notes").exists()
    assert module._source_name(tmp_path / "e.json") == "e.json"
    assert module._source_name(module.EMITTED_JSON).startswith("python/synapse/")


# -- LOP knowledge ----------------------------------------------------------

@pytest.fixture(scope="module")
def author():
    return _load("scripts/author_lop_knowledge_22.py")


@pytest.fixture(scope="module")
def dump():
    source = ROOT / "rag" / "catalog" / "h22.0.400"
    return {c: json.loads((source / f"{c}.json").read_text(encoding="utf-8")) for c in ("Lop", "Vop", "Sop")}


@pytest.fixture
def new_build(author, dump, tmp_path):
    def make(change=lambda lop: None, stamp=NEW):
        for category, data in dump.items():
            data = dict(data, build=NEW, types=dict(data["types"]))
            if category == "Lop":
                change(data["types"])
            (tmp_path / f"{category}.json").write_text(json.dumps(data), encoding="utf-8")
        (tmp_path / "conn.json").write_text(json.dumps({"houdini_version": stamp, "blake2b": "x", "entries": {
            "Lop/cube": {"category": "Lop", "type_name": "cube"}}}))
        return author.Sources(NEW, tmp_path, tmp_path / "conn.json", tmp_path / "out.json")
    return make


def test_default_build_reproduces_the_shipped_file(author):
    assert author.main(["--check"]) == 0


def test_sentences_carry_the_argument_and_flag_what_was_not_proved(author, new_build, tmp_path):
    new_build()
    assert author.main(["--build", NEW, "--catalog", str(tmp_path), "--connectivity", str(tmp_path / "conn.json"),
                        "--out", str(tmp_path / "out.json")]) == 0
    result = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert result["houdini_version"] == NEW
    text = json.dumps(result["content"], ensure_ascii=False)
    assert "{build}" not in text and "{lop_count}" not in text
    for _, sentence in author._strings(result["content"]):
        if "22.0.400" in sentence:      # only as history
            assert "not re-proved on " + NEW in sentence, sentence


@pytest.mark.parametrize("change,claim", [
    (lambda t: t.pop("plane"), "entries.plane.gotchas[0]"),
    (lambda t: t.update({"domelight::4.0": t["domelight::3.0"]}), "entries.domelight.gotchas[0]"),
    (lambda t: t.update({"karmarenderproperties": dict(t["karmarenderproperties"], deprecated=False)}),
     "entries.karmarenderproperties.gotchas[0]"),
    (lambda t: t.update({"grid": t["plane"]}), "known_absent.grid.remediation"),
    (lambda t: t.update({"instancer": t["plane"]}), "known_absent.instancer.remediation"),
    (lambda t: t.update({"sublayer": {"parms": [{"name": "position"}]}}), "composition.sublayer.key_parms"),
])
def test_a_false_claim_stops_the_run_by_name(author, new_build, change, claim):
    with pytest.raises(SystemExit) as err:
        author.build_artifact(new_build(change))
    assert "claim " + claim in str(err.value) and NEW in str(err.value)


def test_a_sentence_without_a_proof_stops_the_run(author, new_build, monkeypatch):
    monkeypatch.setitem(author._ENTRIES["cube"], "gotchas", ["cube is new on {build}"])
    with pytest.raises(SystemExit, match=r"claim entries.cube.gotchas\[0\] has no proof"):
        author.build_artifact(new_build())


def test_another_builds_connectivity_is_refused(author, new_build):
    with pytest.raises(SystemExit, match="22.0.400"):
        author.build_artifact(new_build(stamp="22.0.400"))


def test_new_build_gets_its_own_package_file(author):
    assert author.Sources(NEW).package.name == f"lop_solaris_knowledge_{NEW}.json"
    assert author.Sources("22.0.400").package.name == "lop_solaris_knowledge_22.json"


# -- live probes ------------------------------------------------------------

def test_live_probes_accept_a_build_and_restore_the_product_check(monkeypatch):
    from synapse.server import main_thread, solaris_lookdev
    hou = types.ModuleType("hou")
    monkeypatch.setitem(sys.modules, "hou", hou)
    pxr = types.ModuleType("pxr")
    pxr.Sdf = pxr.Usd = object()
    monkeypatch.setitem(sys.modules, "pxr", pxr)
    monkeypatch.setattr(sys, "path", list(sys.path))
    probe = _load("scripts/live_probes/probe_copernicus_lookdev.py")
    counts = iter((1, 2))
    monkeypatch.setattr(main_thread, "main_thread_direct_stats", lambda: {"count": next(counts)})
    monkeypatch.setattr(main_thread, "run_on_main", lambda call, label: call())
    seen = []
    monkeypatch.setattr(probe, "_run_on_main", lambda build: seen.append((build, solaris_lookdev.QUALIFIED_BUILD)) or {})
    before = solaris_lookdev.QUALIFIED_BUILD
    assert probe.run(NEW)["product_qualified_build"] == before
    assert seen == [(NEW, NEW)] and solaris_lookdev.QUALIFIED_BUILD == before
