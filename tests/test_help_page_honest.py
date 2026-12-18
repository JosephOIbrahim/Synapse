"""Keep docs/help/index.html honest against the panel.

Collected: the text of every ``<span class="says">...</span>`` in the help page,
HTML-unescaped. That element is how the page quotes a word the panel shows an
artist (a status, a verdict, a button label), so each quote must exist in
python/synapse/panel source. Also pinned: the version the page prints
(``<span class="ver">`` block) equals the repo-root VERSION file.

Text only: no Houdini, no Qt.
"""
import ast
import html
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "docs" / "help" / "index.html"
PANEL = ROOT / "python" / "synapse" / "panel"

# name -> why it cannot appear verbatim in panel source. Keep short.
ALLOWLIST = {
    "2 CHANGES": "built at runtime from the format '%d CHANGE%s' (synapse_panel.py)",
}

_SAYS = re.compile(r'<span class="says">(.*?)</span>', re.S)


def collect_names():
    text = PAGE.read_text(encoding="utf-8")
    names = []
    for raw in _SAYS.findall(text):
        name = " ".join(html.unescape(re.sub(r"<[^>]+>", "", raw)).split())
        if name and name not in names:
            names.append(name)
    return names


def _panel_source():
    text = "\n".join(
        p.read_text(encoding="utf-8", errors="replace")
        for p in sorted(PANEL.rglob("*.py"))
    )
    # Source spells some glyphs as escapes ("← REVERT"); the artist sees the glyph.
    return re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)


def missing_names(names, source=None):
    source = _panel_source() if source is None else source
    return [n for n in names if n not in ALLOWLIST and n not in source]


def test_collector_finds_names():
    assert len(collect_names()) >= 10


def test_lookup_reports_made_up_name_missing():
    assert missing_names(["Zzyzx relay"]) == ["Zzyzx relay"]


def test_every_says_name_is_in_panel_source():
    missing = missing_names(collect_names())
    assert not missing, f"help page quotes names the panel never shows: {missing}"


def test_page_version_matches_version_file():
    text = PAGE.read_text(encoding="utf-8")
    m = re.search(r'<span class="ver">.*?<span>(v\d+\.\d+\.\d+)</span>', text, re.S)
    assert m, "help page prints no version"
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert m.group(1) == "v" + version


def test_revert_guidance_identifies_label_limits_and_partial_progress():
    page = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", PAGE.read_text(encoding="utf-8"))).split())
    readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    for text in (page, readme):
        assert "Clicking REVERT on a receipt can start undoing immediately without confirmation." in text
        assert "before making another edit" in text or "before editing" in text
        assert "Different edits can share a label" in text
        assert "some steps may already be undone" in text
        assert "next Undo step" in text and "Ctrl+Z can undo a later edit of yours" in text
        assert "Use Houdini's own Undo" not in text
        assert "If anything has changed since" not in text


def test_standard_worker_guidance_distinguishes_supported_wrangles():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    architecture = (ROOT / "docs/architecture/overview.md").read_text(encoding="utf-8")
    # The reference section preserves historical limits for older releases.
    current, heading, _history = readme.partition("## 05 Reference")
    assert heading and "### 02.1 Build in plain words" in current
    for text in (current, architecture):
        assert "direct Python and VEX execution" in text
        assert "VEX wrangles" in text and "snippet" in text
        assert "Python nodes" in text and "Python code parameters" in text
        assert "wrangle or Python node" not in text
    tree = ast.parse((PANEL / "worker_policy.py").read_text(encoding="utf-8"))
    blocked = next(n.value for n in tree.body if isinstance(n, ast.Assign)
                   and any(getattr(t, "id", None) == "PANEL_BLOCKED_TOOLS" for t in n.targets))
    names = {k.value for k in blocked.keys if isinstance(k, ast.Constant)}
    refusal = next(row for row in current.splitlines() if "It refuses explicit TOP cooks" in row)
    for tool in ("tops_cook_node", "houdini_wedge", "houdini_hda_create"):
        assert tool in names and tool in refusal
