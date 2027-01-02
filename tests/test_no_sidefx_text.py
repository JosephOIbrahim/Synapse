"""SideFX's help text stays out of the repository."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _strip():
    spec = importlib.util.spec_from_file_location("strip_sidefx_text", ROOT / "scripts/strip_sidefx_text.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_nothing_is_left_to_strip():
    assert _strip().main(["--check"]) == 0, "run scripts/strip_sidefx_text.py"


def test_it_reads_the_same_files_where_names_have_no_case(monkeypatch, capsys):
    """Windows: glob("[A-Z]*.json") matches lower case too."""
    glob = Path.glob
    monkeypatch.setattr(Path, "glob", lambda self, pattern: glob(self, pattern.replace("[A-Z]", "[A-Za-z]")))
    assert _strip().main(["--check"]) == 0 and "0 to take out" in capsys.readouterr().out


def test_strip_takes_sentences_and_keeps_facts_and_labs():
    strip = _strip()
    types = {"box": {"doc": {"title": "Box", "summary": "S"}, "parms": [
                 {"name": "t", "help": "H", "default": [0.0]}, {"name": "code", "default": ["a\nb\nc\nd"]}]},
             "labs::tool": {"parms": [{"name": "t", "help": "H"}]}}
    assert strip.strip_types(types) == 3
    assert types == {"box": {"doc": {"title": "Box"}, "parms": [{"name": "t", "default": [0.0]}, {"name": "code"}]},
                     "labs::tool": {"parms": [{"name": "t", "help": "H"}]}}
    entry = {"type": "box", "summary": "S", "parameters": [
        {"label": "Size", "ids": ["size"], "description": "D"},
        {"label": "You can set the size here in one of several ways", "ids": []}]}
    assert strip.strip_fields([entry]) == 3
    assert entry == {"type": "box", "parameters": [{"label": "Size", "ids": ["size"]}]}
