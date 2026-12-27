"""A sentence in an artist's words gets the page it is about, and a named node still gets its parameters."""
import re
from pathlib import Path

import pytest

from synapse.routing.knowledge import KnowledgeIndex
from synapse.routing.knowledge_compact import COMPACT_CAP, compact_lookup

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def ask():
    index = KnowledgeIndex(rag_root=str(ROOT / "rag"))
    topics = []
    plain = index.lookup

    def lookup(*args, **kwargs):
        found = plain(*args, **kwargs)
        topics.append(found.topic if found.found else "")
        return found
    index.lookup = lookup

    def answered(query, **kwargs):
        topics.clear()
        said = compact_lookup(index, query, **kwargs)["answer"]
        node = re.match(r"(\w+/[\w.]+)", said)
        return (node[1] if node else topics[-1] if topics else ""), said
    return answered


@pytest.mark.parametrize("line, page", [
    ("Build a napkin that drops and drapes", "vellum_simulation"),
    ("let the ring fall and bounce on the floor", "rbd_simulation"),
    ("I want steam coming off the kettle", "pyro_simulation"),
    ("pour milk into the bowl and let it slosh", "flip_simulation"),
    ("make the light warmer and less bright", "lighting_setup"),
    ("the ropes pass through each other", "wire_dynamics"),
    ("the glass looks black when I render it", "common_errors")])
def test_an_ordinary_word_that_is_also_a_node_does_not_take_the_answer(ask, line, page):
    assert ask(line)[0] == page


@pytest.mark.parametrize("line, node", [
    ("how do I set relax iterations on the scatter sop", "sop/scatter"),
    ("which settings does the scatter node have", "sop/scatter"),
    ("how do I set the primitive path on sopcreate", "lop/sopcreate"),
    ("how do I scatter points on a grid", "sop/scatter"),
    ("how do I fuse the points that sit on top of each other", "sop/fuse")])
def test_a_node_that_is_meant_keeps_its_parameters(ask, line, node):
    assert ask(line)[0] == node


@pytest.mark.parametrize("query, node", [("sopcreate root prim path", "lop/sopcreate"), ("box size", "sop/box"), ("scatter", "sop/scatter")])
def test_a_name_with_a_few_words_is_read_as_before(ask, query, node):
    assert ask(query)[0] == node


def test_a_sentence_means_the_geometry_node_and_the_others_are_named(ask):
    said = ask("how do I merge these two objects")[1]
    assert said.startswith("Also a node type in: ") and "sop/merge" in said.split("\n")[0]
    assert ask("merge")[1].startswith("'merge' is a node type in: "), "a bare name is still asked about"


@pytest.mark.parametrize("line, node", [("fuse the corners of this box", "sop/fuse"), ("subdivide the cushion so it looks smooth", "sop/subdivide")])
def test_an_order_that_begins_with_a_geometry_node_is_about_it(ask, line, node):
    assert node in ask(line)[1].split("\n")[0]


def test_a_context_or_words_from_the_caller_still_ask_about_a_node(ask):
    assert ask("grid", context="sop", words="how many rows does it have")[0] == "sop/grid"


# -- what must not change --------------------------------------------------------------------

@pytest.mark.parametrize("words", [
    "light intensity", "camera focal length", "snow rope camera", "vellum cloth stiffness", "karma samples noise", "steam puddle light",
    "box and size", "merge", "pyro", "flicker denoise animation render", "usd layer override opinion"])
def test_a_name_or_a_few_search_words_never_meet_the_new_rules(monkeypatch, words):
    from synapse.routing import knowledge
    index = KnowledgeIndex(rag_root=str(ROOT / "rag"))
    here = compact_lookup(index, words)
    monkeypatch.setattr(knowledge, "_SAID", {})
    monkeypatch.setattr(knowledge, "_LITTLE", frozenset())
    assert compact_lookup(index, words) == here


@pytest.mark.parametrize("line", [
    "Build a napkin that drops and drapes", "how do I merge these two objects", "how do I set relax iterations on the scatter sop",
    "the glass looks black when I render it", "how do I add noise to the material of the crate", "make a very long request about " + "the crate and " * 40])
def test_a_sentence_gets_no_longer_text_than_any_other_question(ask, line):
    import json
    assert len(json.dumps({"found": True, "compact": True, "answer": ask(line)[1]}, ensure_ascii=False)) <= COMPACT_CAP
