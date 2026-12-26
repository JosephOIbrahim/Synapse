"""docs/tools.md is made from the tool registry, so the two cannot drift."""
import importlib.util
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "generate_tools_doc", _ROOT / "scripts" / "generate_tools_doc.py")
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)


def test_tools_page_matches_the_registry():
    page = (_ROOT / "docs" / "tools.md").read_text(encoding="utf-8")
    assert page == gen.render(), "run: python scripts/generate_tools_doc.py"


def test_every_registered_tool_has_a_row():
    page = (_ROOT / "docs" / "tools.md").read_text(encoding="utf-8")
    missing = [d[0] for d in gen._tool_defs() if "| `%s` |" % d[0] not in page]
    assert not missing
