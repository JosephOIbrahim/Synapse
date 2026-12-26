"""The fur probe's own rules: real Houdini names, lines the reader knows, and no run in an open Houdini."""
import ast
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "python")]
import fur_probe as probe  # noqa: E402

TABLE = ROOT / "python/synapse/cognitive/tools/data/h22.0.508_symbol_table.json"


def _hou_names(source):
    names = set()
    for node in ast.walk(ast.parse(source)):
        parts = []
        while isinstance(node, ast.Attribute):
            parts.append(node.attr)
            node = node.value
        if parts and isinstance(node, ast.Name) and node.id == "hou":
            names.add("hou." + parts[-1])
    return names


@pytest.mark.parametrize("path", ["scripts/fur_probe.py", "python/synapse/groom/selected.py"])
def test_every_hou_name_is_in_22_0_508(path):
    names = _hou_names((ROOT / path).read_text(encoding="utf-8"))
    assert names and not names - set(json.loads(TABLE.read_text(encoding="utf-8"))["symbols"])


def test_it_refuses_an_open_houdini(monkeypatch, tmp_path):
    cleared = []
    monkeypatch.setitem(sys.modules, "hou", SimpleNamespace(
        isUIAvailable=lambda: True, hipFile=SimpleNamespace(clear=lambda **_k: cleared.append(1))))
    with pytest.raises(SystemExit, match="hython"):
        probe.main(["--out", str(tmp_path / "x.json")])
    assert not cleared


def test_a_crash_is_written_down_and_is_no_go(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "hou", SimpleNamespace(
        isUIAvailable=lambda: False, applicationVersionString=lambda: "22.0.508",
        hipFile=SimpleNamespace(clear=lambda **_k: None)))

    def ask(_hou, _facts, passed):
        passed["first"] = True
        raise RuntimeError("stopped here")
    monkeypatch.setattr(probe, "ask", ask)
    probe.main(["--out", str(tmp_path / "x.json")])
    seen = json.loads((tmp_path / "x.json").read_text(encoding="utf-8"))
    assert seen["go"] is False and "stopped here" in seen["traceback"]
