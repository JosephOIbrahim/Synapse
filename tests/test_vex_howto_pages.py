"""Each VEX how-to page has a topic that leads to it, and sections that a small model gets whole."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGES = sorted((ROOT / "rag/skills/houdini21-reference").glob("vex_howto_*.md"))


def test_each_vex_page_has_a_topic_and_whole_sections():
    index = json.loads((ROOT / "rag/documentation/_metadata/semantic_index.json").read_text(encoding="utf-8"))
    assert len(PAGES) == 10
    for page in PAGES:
        assert index[page.stem]["reference_file"] == page.stem
        for section in page.read_text(encoding="utf-8").split("\n## ")[1:]:
            assert "\nRun over: " in section and len(re.findall(r"```vex\n.+?```", section, re.S)) == 1
            assert len(section) <= 900, section.splitlines()[0]        # a small model gets it whole
