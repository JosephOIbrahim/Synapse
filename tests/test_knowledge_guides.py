"""KnowledgeIndex serves rag/corpus/guides/*.jsonl sections (hermetic fixtures, no hou).

Rules pinned here:
- a guide section is reachable by its page name plus a title word;
- a curated semantic-index topic wins ties, so guides never displace curated answers;
- a generic title word alone ("sim") never routes to a guide whose page the query did not name;
- the real shipped corpus loads and carries no unfilled template slot.
"""
from __future__ import annotations

import json
import pathlib

from synapse.routing.knowledge import KnowledgeIndex

_ROOT = pathlib.Path(__file__).resolve().parents[1]


def _rag(tmp_path, topics, guide_rows):
    meta = tmp_path / "documentation" / "_metadata"
    meta.mkdir(parents=True)
    (meta / "semantic_index.json").write_text(json.dumps(topics), encoding="utf-8")
    gdir = tmp_path / "corpus" / "guides"
    gdir.mkdir(parents=True)
    by_page: dict[str, list] = {}
    for row in guide_rows:
        by_page.setdefault(row["page"], []).append(row)
    for page, rows in by_page.items():
        (gdir / f"{page}.jsonl").write_text(
            "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return KnowledgeIndex(rag_root=str(tmp_path))


def _row(page, idx, title, text):
    return {"id": f"guide:{page}#{idx}", "page": page, "title": title, "text": text}


def test_guide_reachable_by_page_and_title_word(tmp_path):
    ki = _rag(tmp_path, {"lighting": {"summary": "lights", "keywords": ["light"]}},
              [_row("mpm", 0, "Particle Separation is the single quality dial",
                    "## Particle Separation\n\nmpmcontainer drives quality.")])
    res = ki.lookup("mpm particle separation")
    assert res.found and res.topic == "guide:mpm#0"
    assert "mpmcontainer" in res.answer
    assert res.sources == ["guide:mpm#0"]


def test_curated_topic_wins_a_tie(tmp_path):
    ki = _rag(tmp_path, {"mpm_solver": {"summary": "MPM", "keywords": ["mpm", "separation"]}},
              [_row("mpm", 0, "Separation", "## Separation\n\nbody")])
    assert ki.lookup("mpm separation").topic == "mpm_solver"


def test_title_word_alone_does_not_route_to_another_page(tmp_path):
    ki = _rag(tmp_path, {"mpm_solver": {"summary": "MPM", "keywords": ["mpm"]}},
              [_row("dopparticles", 0, "Inspecting a particle sim", "## Inspecting\n\nbody")])
    assert ki.lookup("mpm sim exploding").topic == "mpm_solver"


def test_shipped_guides_load_without_template_slots():
    ki = KnowledgeIndex(rag_root=str(_ROOT / "rag"))
    assert ki.stats()["guides"] >= 100
    leaked = [g for g, d in ki._guides.items() if "{network_housekeeping}" in d["description"]]
    assert leaked == []
