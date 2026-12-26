"""Keep docs/help/index.html honest against the panel.

Collected: the text of every ``<span class="says">...</span>`` in the help page,
HTML-unescaped. That element is how the page quotes a word the panel shows an
artist (a status, a verdict, a button label), so each quote must exist in
python/synapse/panel source. Also pinned: the version the page prints
(``<span class="ver">`` block) equals the repo-root VERSION file.

A typed example carries ``data-does="<action>"``. Each one is read here by the
panel's own prompt reader, in a small made-up scene, and must start that action.

Text only: no Houdini, no Qt.
"""
import ast
import html
import re
import xml.etree.ElementTree as ET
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


def test_pypanel_help_describes_undo_limits_and_unversioned_tool_count():
    panel = ROOT / "houdini" / "python_panels" / "synapse_panel.pypanel"
    help_text = " ".join(ET.parse(panel).findtext(".//help").split())
    assert "SYNAPSE Revert is unavailable" in help_text
    assert "undo-safe" not in help_text and "can't undo" not in help_text
    assert '"/" command palette' in help_text
    assert "built-in tools" in help_text and not re.search(r"\d+\s+built-in tools", help_text)


def test_manual_history_guidance_warns_about_unrelated_edits():
    page = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", PAGE.read_text(encoding="utf-8"))).split())
    readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    for text in (page, readme):
        assert "SYNAPSE Revert is unavailable." in text
        assert "Houdini Undo only" in text
        assert "Different edits can share a label" in text
        assert "next Undo step" in text and "Ctrl+Z can undo a later edit of yours" in text
        assert "If you cannot identify the step, leave history alone." in text
        assert "Clicking REVERT" not in text and "some steps may already be undone" not in text
    assert not any("REVERT" in name for name in collect_names())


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


# -- typed examples and links ------------------------------------------------------------

_DOES = re.compile(r'<(span|code)[^>]*\bdata-does="([a-z_]+)"[^>]*>(.*?)</\1>', re.S)


def typed_examples():
    text = PAGE.read_text(encoding="utf-8")
    return [(action, " ".join(html.unescape(line).split())) for _tag, action, line in _DOES.findall(text)]


def _scene():
    from synapse.prompts.world import World
    from synapse.scene_recipes.names import NODE, PRIM, Known
    things = (Known("/obj/sim/filecache1", "filecache", NODE), Known("/obj/rock", "geo", NODE),
              Known("/stage/mat/tex1", "mtlximage", NODE), Known("/World", "Xform", PRIM),
              Known("/World/chair", "Mesh", PRIM), Known("/World/crate", "Mesh", PRIM),
              Known("/World/ground", "Mesh", PRIM))
    return World(things=things, selection=("/stage/a", "/stage/b"), caches=("/obj/sim/filecache1",),
                 running=("/obj/sim/filecache1",), faults={"/stage/mat/tex1": "a data map read as sRGB"},
                 saved={"hero lights": ("n1", 1)})


def test_each_typed_example_starts_the_action_the_page_says():
    from synapse.prompts import reader
    wrong = []
    for action, line in typed_examples():
        got = reader.read(line, _scene())
        if got.action != action or got.route not in (reader.ACT, reader.ASK) or got.asks:
            wrong.append((line, action, got.route, got.action, got.asks))
    assert len(typed_examples()) >= 20
    assert not wrong, wrong


def test_examples_the_page_says_ask_first_do_ask():
    from synapse.prompts import reader
    from synapse.prompts.kinds import CONSENT
    asks = {"cache_start", "cache_stop", "render", "network_save", "network_insert"}
    seen = {a: reader.risk(reader.read(line, _scene())) for a, line in typed_examples() if a in asks}
    assert seen == dict.fromkeys(asks, CONSENT)


def test_the_page_shows_an_example_of_every_setup():
    from synapse.prompts.actions import ACTIONS
    assert {a.id for a in ACTIONS.values() if a.recipe} <= {action for action, _line in typed_examples()}


def test_every_link_inside_the_page_lands():
    text = PAGE.read_text(encoding="utf-8")
    ids = re.findall(r'\bid="([^"]+)"', text)
    assert len(ids) == len(set(ids))
    assert not set(re.findall(r'href="#([^"]+)"', text)) - set(ids)


def test_hda_help_matches_the_worker_policy():
    from synapse.panel.worker_policy import is_tool_advertised_for_worker
    refused = "the model may not create asset files" in " ".join(PAGE.read_text(encoding="utf-8").split())
    assert refused != is_tool_advertised_for_worker("houdini_hda_package")


def test_the_first_session_sends_a_newcomer_to_connect_models():
    page = PAGE.read_text(encoding="utf-8")
    steps = re.search(r'id="first-session".*?<ol class="steps">(.*?)</ol>', page, re.S).group(1)
    assert steps.count("<li>") == 3
    assert "<b>Connect models</b>" in steps and "Click <b>Connect</b>" not in steps
