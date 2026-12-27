"""A topic answer carries the part of its page that fits the request, within a length a local model can afford."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from synapse.routing import knowledge
from synapse.routing.knowledge import KnowledgeIndex
from synapse.routing.knowledge_compact import COMPACT_CAP, compact_lookup

ROOT = Path(__file__).resolve().parents[1]
PAGE = """# Boats
## Triggers
boat, sail
## Which rope goes where
The first rope goes to the mast.
## Stiffer sails
Set `battens`.
```python
# Sail settings
sail.parm("battens").set(4)
```
## Boat leaks
Check `hull`.
"""


@pytest.fixture(scope="module")
def index():
    return KnowledgeIndex(rag_root=str(ROOT / "rag"))


def part(ask, room=700):
    return knowledge._page_part(PAGE, set(ask.split()), room)


def test_the_section_that_fits_is_sent_instead_of_the_opening():
    assert part("make sail stiffer").startswith("## Stiffer sails")
    assert part("leaking").startswith("## Boat leaks")


def test_without_a_fit_the_page_opens_as_before_but_without_its_search_words():
    said = part("harbour")
    assert said.startswith("# Boats\n## Which rope") and "Triggers" not in said


def test_a_comment_in_code_is_not_a_heading():
    assert [h for h, _ in knowledge._sections(PAGE)] == ["Which rope goes where", "Stiffer sails", "Boat leaks"]


def test_a_cut_ends_on_a_line_and_closes_the_code():
    said = part("stiffer sails", room=60)
    assert len(said) <= 60 and said.endswith("\n```") and said.count("```") == 2


@pytest.mark.parametrize("ask, setting", [
    ("make the cloth stiffer", "bendstiffness"),
    ("pin the corners of the cloth", "pingroup"),
    ("fire makes no smoke", "soot_doemit"),
    ("smoke is too blocky more detail", "divsize"),
    ("rbd glue is too weak", "glue_strength"),
])
def test_both_lookups_name_the_setting_an_artist_asks_for(index, ask, setting):
    assert setting in index.lookup(ask).answer
    reply = compact_lookup(index, ask)
    assert setting in reply["answer"]
    assert len(json.dumps(reply, ensure_ascii=False)) <= COMPACT_CAP


def test_every_topic_answer_stays_within_its_room(index):
    for topic, data in index._semantic_index.items():
        words = " ".join(data.get("keywords", [])[:4]) if isinstance(data, dict) else ""
        result = index._match_keywords(set(index._tokenize(words))) if words else None
        if result and "Reference:\n" in result.answer:
            own, part_sent = result.answer.split("\n---\nReference:\n", 1)
            assert len(part_sent) <= max(knowledge.PART_LEAST, min(knowledge.PART_MOST, knowledge.ANSWER_ROOM - len(own)))


@pytest.mark.parametrize("query, context, parm, starts", [
    ("pyrosolver smoke rises too fast", "sop", None, "sop/pyrosolver"),
    ("vellumsolver", "sop", "wind speed", "sop/vellumsolver"),
    ("smoke", "vop", None, "vop/smoke"),
    ("scatter points on surface", "sop", None, "sop/scatter"),
])
def test_a_node_question_still_gets_the_nodes_parameters(index, query, context, parm, starts):
    said = compact_lookup(index, query, context, parm)["answer"]
    assert starts in said[:40], said[:80]


def test_a_solvers_own_name_is_not_taken_for_a_plain_question(index):
    said = compact_lookup(index, "pyrosolver smoke rises too fast")["answer"]
    assert "is a node type in: sop, dop" in said


def test_the_same_question_gets_the_same_page_after_a_restart():
    code = ("import sys; from synapse.routing.knowledge import KnowledgeIndex as K; k = K(rag_root=sys.argv[1]);"
            "print([(r.topic, r.answer) for r in map(k.lookup, ['smoke is too blocky more detail', 'sim explodes'])])")
    said = {subprocess.run([sys.executable, "-c", code, str(ROOT / "rag")], capture_output=True, text=True, check=True,
                           env={**os.environ, "PYTHONHASHSEED": str(seed), "PYTHONPATH": str(ROOT / "python")}).stdout
            for seed in (1, 2, 3)}
    assert len(said) == 1
