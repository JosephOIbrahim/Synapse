"""The lookup reads "sop/scatter", the way its own replies spell a node type."""
import warnings
from pathlib import Path

import pytest

from synapse.routing import knowledge_compact as kc
from synapse.routing.knowledge import KnowledgeIndex, plain_names

RAG = Path(__file__).resolve().parent.parent / "rag"
pytestmark = pytest.mark.skipif(not (RAG / "corpus" / "h22_nodes.json").is_file(), reason="corpus not in this tree")


@pytest.fixture(scope="module")
def index():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return KnowledgeIndex(rag_root=str(RAG))


SPELLED = [
    ("sop/scatter", "scatter", "sop"), ("sop/attribwrangle", "attribwrangle", "sop"),
    ("SOP/Resample", "resample", "sop"), ("cop/resample", "resample", "cop"),
    ("lop/karmarendersettings", "karmarendersettings", "lop"),
    ("vop/mtlxstandard_surface", "mtlxstandard_surface", "vop"), ("dop/vellumsolver", "vellumsolver", "dop"),
    ("sop/copytopoints::2.0", "copytopoints::2.0", "sop"), ("`sop/pyrosolver`?", "pyrosolver", "sop"),
    ("top/wedge", "wedge", "top"), ("obj/cam", "cam", "obj"), ("driver/karma", "karma", "out"),
    ("sop/scatter density", "scatter density", "sop"),
]


@pytest.mark.parametrize("asked, plain, context", SPELLED)
def test_it_gets_what_the_plain_name_gets(index, asked, plain, context):
    reply = kc.compact_lookup(index, asked)
    assert reply == kc.compact_lookup(index, plain, context) and reply["found"] is True
    if plain in index._h22_by_type:         # the full lookup knows fewer types than the catalogue
        assert index.lookup(asked) == index.lookup(plain, context=context)


def test_the_words_beside_it_pick_the_settings(index):
    answer = kc.compact_lookup(index, "sop/scatter", "sop", "density")["answer"]
    assert "sop/scatter" in answer and "Density Scale" in answer


def test_a_reply_can_be_asked_for_again_in_its_own_words(index):
    first = kc.compact_lookup(index, "scatter", "sop")["answer"].split()[0]
    assert first.startswith("sop/scatter")
    assert kc.compact_lookup(index, first)["answer"].split()[0] == first


def test_the_name_in_front_wins_over_a_context_that_differs(index):
    assert kc.compact_lookup(index, "sop/scatter", "lop") == kc.compact_lookup(index, "scatter", "sop")


def test_a_type_of_another_network_is_named_with_the_right_one(index):
    answer = kc.compact_lookup(index, "lop/scatter")["answer"]
    assert "Not a lop node" in answer and "sop/scatter" in answer


@pytest.mark.parametrize("line", ["/obj/geo1/scatter1", "obj/geo1", "sop/", "sop/notanode", "sop/scatter/density", "in/out", "and/or",
                                  "input/output", "render/output path", "https://www.sidefx.com/docs", "scatter",
                                  "how do I scatter points on a surface", "Smoke  hits an object"])
def test_everything_else_stays_as_it_was_written(index, line):
    known = kc._type_index(kc.catalog_root(index._rag_root, "22.0.400"))
    assert plain_names(line, lambda name: name in known) == (line, None)
