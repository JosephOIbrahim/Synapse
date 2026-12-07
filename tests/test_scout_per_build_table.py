"""A symbol table introspected on the exact running point release outranks the
per-major one, so the phantom-API gate stays armed on every tested build.

22.0.429 ships h22.0.429_symbol_table.json next to the 22.0.400-stamped
h22_symbol_table.json. Pure Python: the running build is injected, no hou.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from synapse.cognitive.tools import scout
from synapse.panel.gate_stamp import phantom_gate_status

DATA = Path(scout.__file__).resolve().parent / "data"
NEW_ON_429 = "hou.UIEventDevice.isTouchPad"


@pytest.fixture
def running(monkeypatch, tmp_path):
    monkeypatch.setattr(scout, "RAG_ROOT", tmp_path)  # no store-root override
    monkeypatch.delenv("HOUDINI_VERSION", raising=False)
    scout._TABLE_CACHE.clear()

    def _set(build):
        monkeypatch.setattr(scout, "EXPECTED_HOUDINI_VERSION", build)
        return build
    yield _set
    scout._TABLE_CACHE.clear()


def _load(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def test_429_loads_its_own_table_and_the_gate_is_armed(running):
    running("22.0.429")
    assert scout._symbol_table_path().name == "h22.0.429_symbol_table.json"
    syms, status = scout._load_symbol_table()
    assert status["stale"] is False and status["houdini_version"] == "22.0.429"
    assert NEW_ON_429 in syms
    assert phantom_gate_status("22.0.429") is None


def test_400_keeps_the_per_major_table(running):
    running("22.0.400")
    assert scout._symbol_table_path().name == "h22_symbol_table.json"
    syms, status = scout._load_symbol_table()
    assert status["stale"] is False and NEW_ON_429 not in syms
    assert phantom_gate_status("22.0.400") is None


def test_an_untabled_build_still_reads_stale(running):
    running("22.0.504")
    assert scout._symbol_table_path().name == "h22_symbol_table.json"
    with pytest.warns(RuntimeWarning):
        syms, status = scout._load_symbol_table()
    assert syms is None and status["stale"] is True
    assert phantom_gate_status("22.0.504") == "symbol table 22.0.400 != running 22.0.504"


def test_the_gate_stamp_picks_the_table_for_the_build_it_is_given(running):
    running(None)  # nothing injected: the panel passes the build itself
    assert phantom_gate_status("22.0.429") is None
    assert phantom_gate_status("22.0.504") is not None


def test_a_misnamed_per_build_table_reads_stale(running, monkeypatch, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    for name in ("h21_symbol_table.json", "h22_symbol_table.json"):
        (data / name).write_bytes((DATA / name).read_bytes())
    wrong = _load("h22_symbol_table.json")  # stamped 22.0.400
    (data / "h22.0.429_symbol_table.json").write_text(json.dumps(wrong), encoding="utf-8")
    monkeypatch.setattr(scout, "_PKG_SYMBOL_TABLE", data / "h21_symbol_table.json")
    running("22.0.429")
    with pytest.warns(RuntimeWarning):
        syms, status = scout._load_symbol_table()
    assert syms is None and status["stale"] is True


def test_the_shipped_429_table_is_intact_and_a_superset_of_400():
    t400, t429 = _load("h22_symbol_table.json"), _load("h22.0.429_symbol_table.json")
    assert t429["houdini_version"] == "22.0.429" and t400["houdini_version"] == "22.0.400"
    digest = hashlib.blake2b("\n".join(sorted(t429["symbols"])).encode("utf-8"),
                             digest_size=16).hexdigest()
    assert digest == t429["blake2b"] and t429["symbol_count"] == len(t429["symbols"])
    assert {k: v for k, v in t429.items() if k not in ("symbols", "blake2b", "symbol_count",
                                                      "houdini_version")} == \
           {k: v for k, v in t400.items() if k not in ("symbols", "blake2b", "symbol_count",
                                                      "houdini_version")}
    assert set(t400["symbols"]) < set(t429["symbols"])


def _fake_data(tmp_path, monkeypatch, tables, running):
    import sys
    import types

    import synapse
    data = tmp_path / "pkg" / "cognitive" / "tools" / "data"
    data.mkdir(parents=True)
    (tmp_path / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    for name, stamp in tables.items():
        (data / name).write_text(json.dumps({"houdini_version": stamp, "symbol_count": 1,
                                             "blake2b": "fake"}), encoding="utf-8")
    monkeypatch.setattr(synapse, "__file__", str(tmp_path / "pkg" / "__init__.py"))
    monkeypatch.setitem(sys.modules, "hou",
                        types.SimpleNamespace(applicationVersionString=lambda: running))


def test_doctor_reads_the_table_for_the_running_build(tmp_path, monkeypatch):
    from synapse.server import doctor
    _fake_data(tmp_path, monkeypatch, {"h21_symbol_table.json": "21.0.671",
                                       "h22_symbol_table.json": "22.0.400",
                                       "h22.0.429_symbol_table.json": "22.0.429"}, "22.0.429")
    check = doctor._check_symbol_table()
    assert check["status"] == "ok" and "22.0.429" in check["detail"]


def test_doctor_on_an_untabled_build_still_fails(tmp_path, monkeypatch):
    from synapse.server import doctor
    _fake_data(tmp_path, monkeypatch, {"h21_symbol_table.json": "21.0.671",
                                       "h22_symbol_table.json": "22.0.400",
                                       "h22.0.429_symbol_table.json": "22.0.429"}, "22.0.504")
    check = doctor._check_symbol_table()
    assert check["status"] == "fail" and "22.0.400" in check["detail"]
