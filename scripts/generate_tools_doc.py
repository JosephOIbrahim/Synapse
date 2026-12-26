"""Write docs/tools.md from the tool registry.

    python scripts/generate_tools_doc.py           # write the page
    python scripts/generate_tools_doc.py --check   # exit 1 if the page is out of date

``tests/test_tools_doc.py`` compares the page with what this script renders.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs" / "tools.md"
WIDTH = 140

# prefix -> (section heading, what is in it)
GROUPS = {
    "houdini_": ("Houdini", "scene, nodes, parameters, code, USD and Solaris, materials, HDAs, render"),
    "synapse_": ("SYNAPSE", "memory, inspection, building, caches, render jobs, health"),
    "cops_": ("Copernicus (COPs)", "networks, solvers, textures, stylize, AOV comp, MaterialX"),
    "tops_": ("TOPs / PDG", "cooking, wedges, work items, schedulers"),
}


def _tool_defs():
    sys.path.insert(0, str(ROOT / "python"))
    from synapse.mcp._tool_registry import TOOL_DEFS
    return TOOL_DEFS


def _short(description: str) -> str:
    """One table cell: the first sentences that fit, else a cut marked with an ellipsis."""
    text = " ".join(description.split()).replace("|", "\\|")
    if len(text) <= WIDTH:
        return text
    ends = [m.end() for m in re.finditer(r"(?<!e\.g)(?<!i\.e)(?<!vs)\.(?= |$)", text[:WIDTH])]
    if ends and ends[-1] > 30:
        return text[:ends[-1]]
    return text[:WIDTH].rsplit(" ", 1)[0].rstrip("\\") + "…"


def render(tool_defs=None) -> str:
    defs = sorted(tool_defs or _tool_defs(), key=lambda d: d[0])
    grouped = {prefix: [d for d in defs if d[0].startswith(prefix)] for prefix in GROUPS}
    missed = [d[0] for d in defs if not d[0].startswith(tuple(GROUPS))]
    if missed:
        raise ValueError("tools with no group in scripts/generate_tools_doc.py: %s" % missed)
    lines = [
        "# MCP Tools Reference",
        "",
        "SYNAPSE registers **%d tools**. This page is made from the tool registry" % len(defs),
        "(`python/synapse/mcp/_tool_registry.py`). Do not edit it by hand: run",
        "`python scripts/generate_tools_doc.py`.",
        "",
        "Registered does not mean offered. The panel's model is refused some of these, and a",
        "small local model gets a short list. See [Current limits](status.md). Descriptions are",
        "cut to fit; `tools/list` gives the full text and input schemas. How to connect:",
        "[`docs/mcp/SETUP.md`](mcp/SETUP.md).",
        "",
        "| Prefix | Tools | What is in it |",
        "|---|---|---|",
    ]
    lines += ["| `%s` | %d | %s |" % (p, len(grouped[p]), GROUPS[p][1]) for p in GROUPS]
    for prefix, (heading, _what) in GROUPS.items():
        lines += ["", "## %s" % heading, "", "**%d tools.**" % len(grouped[prefix]), "",
                  "| Tool | Description |", "|---|---|"]
        lines += ["| `%s` | %s |" % (d[0], _short(d[3])) for d in grouped[prefix]]
    lines += [
        "",
        "## Scaffolds are labelled",
        "",
        "A tool whose description says **SCAFFOLD** or *placeholder* creates nodes but does not do",
        "the whole job. Read the description before you depend on one.",
        "",
    ]
    return "\n".join(lines)


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    page = render()
    if "--check" in args:
        current = PAGE.read_text(encoding="utf-8") if PAGE.exists() else ""
        if current != page:
            print("docs/tools.md is out of date. Run: python scripts/generate_tools_doc.py")
            return 1
        return 0
    PAGE.write_text(page, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
