"""The compact knowledge lookup a small-window panel model reads.

2026-12-09: the seat model (llama.cpp, 16,384-token window) answered six node
and parm questions from memory with invented names ("rootprimpath",
"samples", "map"); 0 of 6 were fully right. synapse_knowledge_lookup has the
verified names, but its node answer is 52 KB for sopcreate and 82 KB for
karmarendersettings. The compact reply carries only the parms the artist's
words match, in about 1,500 characters. These run against the committed
22.0.400 catalogue and corpus under rag/.
"""
import json
import warnings
from pathlib import Path

import pytest

from synapse.routing import knowledge_compact as kc

ROOT = Path(__file__).resolve().parent.parent
RAG = ROOT / "rag"

pytestmark = pytest.mark.skipif(
    not (RAG / "catalog" / "h22.0.400" / "Lop.json").is_file()
    or not (RAG / "corpus" / "h22_nodes.json").is_file(),
    reason="node catalogue or corpus not in this tree")


@pytest.fixture(scope="module")
def index():
    from synapse.routing.knowledge import KnowledgeIndex
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return KnowledgeIndex(rag_root=str(RAG))


def _ask(index, query, parm=None, context=None):
    reply = kc.compact_lookup(index, query, context, parm)
    size = len(json.dumps(reply, ensure_ascii=False))
    assert size <= kc.COMPACT_CAP, (query, parm, size)
    assert set(reply) == {"found", "compact", "answer"}
    return reply


def _line(answer, name):
    hits = [ln for ln in answer.splitlines() if (" -> %s" % name) in ln]
    assert hits, (name, answer)
    return hits[0]


@pytest.mark.parametrize("node", ["sopcreate", "karmarendersettings"])
def test_the_big_nodes_fit_the_cap_with_and_without_words(index, node):
    for parm in (None, "path", "samples", "a b c d e f g h", "zzzz"):
        reply = _ask(index, node, parm)
        assert reply["found"] is True


def test_root_prim_path_on_sopcreate_names_pathprefix(index):
    reply = _ask(index, "sopcreate", "root prim path")
    assert "Import Path Prefix -> pathprefix" in reply["answer"]
    assert "rootprimpath" not in reply["answer"]


def test_xpu_and_engine_name_the_engine_menu(index):
    for words in ("xpu", "engine"):
        line = _line(_ask(index, "karmarendersettings", words)["answer"], "engine")
        assert "cpu=CPU Parameters" in line and "xpu=XPU Parameters" in line, line


def test_samples_names_pathtracedsamples(index):
    answer = _ask(index, "karmarendersettings", "samples")["answer"]
    assert "Path Traced Samples -> pathtracedsamples" in answer
    assert "Primary Samples -> samplesperpixel" in answer


def test_texture_on_a_new_domelight_names_the_live_parm(index):
    """createNode('domelight') makes domelight::3.0 (the newest version). The
    live catalogue gives its texture parm as xn__inputstexturefile_r3ah; the
    doc corpus still lists xn__texturefile_0ta, which only the version-1 type
    has. The reply names the version it describes and the other versions."""
    answer = _ask(index, "domelight", "texture")["answer"]
    assert "domelight::3.0" in answer
    assert "Texture -> xn__inputstexturefile_r3ah" in answer
    assert "Also: domelight, domelight::2.0." in answer
    assert _ask(index, "domelight", "texture", context="lop")["answer"] == answer
    assert "xn__texturefile_0ta" not in answer
    # An explicit version is honoured.
    v2 = _ask(index, "domelight::2.0", "texture")["answer"]
    assert "lop/domelight::2.0" in v2


def test_specify_material_names_the_matspecmethod_menu(index):
    answer = _ask(index, "assignmaterial", "specify material")["answer"]
    line = _line(answer, "matspecmethod1")
    assert "Specify Material Using" in line and "multiparm" in line
    assert "path=Explicit Path" in line and "cvex=CVEX Script" in line
    assert "vexpr=Vexpression" in line


def test_a_note_rides_on_a_matched_parm(index):
    answer = _ask(index, "assignmaterial", "material path")["answer"]
    assert "which material gets applied" in _line(answer, "matspecpath1")


def test_no_words_gives_a_names_only_index(index):
    answer = _ask(index, "sopcreate")["answer"]
    assert "Parameters (" in answer and "label -> name:" in answer
    assert "Load As Reference -> asreference" in answer
    assert "Ask again with parm=" in answer
    assert "more parms" in answer
    assert "[String]" not in answer and "menu:" not in answer


def test_words_that_match_nothing_give_the_index_too(index):
    answer = _ask(index, "karmarendersettings", "zzzz")["answer"]
    assert "No parm matches 'zzzz'" in answer
    assert "Engine Settings -> engine" in answer
    assert "Ask again with parm=" in answer


def test_words_in_the_query_after_the_type_are_used(index):
    a = _ask(index, "sopcreate root prim path")["answer"]
    b = _ask(index, "sopcreate", "root prim path")["answer"]
    assert a == b


def test_the_compact_path_never_returns_the_full_list(index):
    reply = kc.compact_lookup(index, "karmarendersettings", None, "")
    assert "parameters" not in reply
    assert len(json.dumps(reply)) < 2000


def test_a_type_in_several_contexts_asks_for_one(index):
    reply = _ask(index, "null")
    assert "Ask again with context=" in reply["answer"]
    assert "sop" in reply["answer"] and "lop" in reply["answer"]
    one = _ask(index, "null", context="sop")["answer"]
    assert one.startswith("sop/null")


def test_a_recipe_is_whole_and_not_a_node_answer(index):
    reply = kc.compact_lookup(index, "karma blocker", None, None)
    assert len(json.dumps(reply)) <= kc.RECIPE_CAP
    assert "VERIFIED-RECIPE" in reply["answer"]
    assert "cut to fit" not in reply["answer"]


def test_a_type_asked_for_in_the_wrong_context_is_still_found(index):
    """The local model asked for a shader node as a lop, was told it is not in the list, and guessed names."""
    answer = _ask(index, "mtlxremap", context="lop")["answer"]
    assert answer.startswith("Not a lop node. vop/mtlxremap") and "inlow" in answer


def test_unknown_words_are_honest_not_found(index):
    reply = _ask(index, "qqqzzz notanode")
    assert reply["found"] is False
    assert "unverified" in reply["answer"]


def test_the_handler_routes_compact_and_keeps_the_full_reply():
    """compact=True reaches compact_lookup with parm; without it the reply is
    the full datasheet, unchanged."""
    from unittest.mock import patch
    from synapse.server.handlers import SynapseHandler
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from synapse.routing.knowledge import KnowledgeIndex
        idx = KnowledgeIndex(rag_root=str(RAG))
    h = SynapseHandler.__new__(SynapseHandler)
    h._knowledge = idx
    with patch.object(SynapseHandler, "_get_knowledge_index", return_value=idx):
        compact = h._handle_knowledge_lookup(
            {"query": "sopcreate", "parm": "root prim path", "compact": True})
        full = h._handle_knowledge_lookup({"query": "sopcreate"})
    assert compact["compact"] is True and "pathprefix" in compact["answer"]
    assert len(json.dumps(compact)) <= kc.COMPACT_CAP
    assert len(full["parameters"]) > 50 and full["serve_bytes"] > 15000


def test_the_registry_passes_parm_and_compact_to_the_handler():
    from synapse.mcp._tool_registry import TOOL_DEFS
    entry = next(e for e in TOOL_DEFS if e[0] == "synapse_knowledge_lookup")
    payload = entry[2]({"query": "sopcreate", "parm": "root prim path",
                        "compact": True, "junk": 1})
    assert payload == {"query": "sopcreate", "parm": "root prim path", "compact": True}
    # Every other caller sees the schema it saw before; only the small-window
    # roster advertises parm (the worker sets compact itself).
    assert set(entry[4]["properties"]) == {"query", "context", "k"}


def _small_roster(monkeypatch, window=16384):
    from synapse.panel import worker_policy as wp
    from synapse.panel.tool_bridge import get_anthropic_tools_for_worker
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_ALLOWLIST", raising=False)
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_MODE", raising=False)
    full = get_anthropic_tools_for_worker()
    return full, wp.fit_roster_to_window(full, window)


def test_the_small_roster_shows_a_short_static_lookup(monkeypatch):
    full, small = _small_roster(monkeypatch)
    tool = next(t for t in small if t["name"] == "synapse_knowledge_lookup")
    assert set(tool["input_schema"]["properties"]) == {"query", "parm", "context"}
    assert "compact" not in tool["input_schema"]["properties"]
    assert len(json.dumps(tool)) < 520
    # Static (byte-stable prompt prefix) and the registry tool is not mutated.
    _, again = _small_roster(monkeypatch)
    assert json.dumps(small, sort_keys=True) == json.dumps(again, sort_keys=True)
    reg = next(t for t in full if t["name"] == "synapse_knowledge_lookup")
    assert "parm" not in reg["input_schema"]["properties"]
    _, tiny = _small_roster(monkeypatch, 8192)
    assert any(t["name"] == "synapse_knowledge_lookup" for t in tiny)


def test_the_worker_asks_for_the_compact_lookup_in_a_small_window():
    # Read as text: claude_worker needs a Qt binding to import.
    from synapse import panel
    src = (Path(panel.__file__).parent / "claude_worker.py").read_text(encoding="utf-8")
    block = src[src.index("# Small window: ask for the compact inspect"):]
    block = block[:block.index("tool_input = dict(tool_input, compact=True)")]
    assert '"synapse_knowledge_lookup"' in block and '"synapse_inspect_node"' in block
    assert "_compact_inspect" in block


def test_the_prompt_sends_node_questions_to_the_lookup_first():
    from synapse.panel import system_prompt as sp
    ctx = {"network": "/stage", "selection": [], "frame": 1, "hip": "a.hip"}
    full = sp.build_system_prompt(ctx)
    for prompt in (full, sp.without_context_guidance(full)):
        assert "call synapse_knowledge_lookup first" in prompt
        assert "do one lookup instead of guessing names" in prompt
        assert "from memory and unverified" in prompt
        assert "Never create a node to answer a question" in prompt
    # Static: the same text whatever the scene.
    other = sp.build_system_prompt(dict(ctx, network="/obj/geo1", frame=40))
    start = full.index("For a question about a Houdini node type")
    end = full.index("to answer a question.", start)
    assert full[start:end] in other


# ---------------------------------------------------------------------------
# Ranking (2026-12-09 follow-up): best match first, at most MAX_MATCHES lines.
# ---------------------------------------------------------------------------

def _names(answer):
    """Internal names of the matched parm lines, in reply order."""
    out = []
    for ln in answer.splitlines():
        if " -> " in ln and not ln.endswith(":"):     # not the header line
            out.append(ln.split(" -> ", 1)[1].split(" ", 1)[0])
    return out


@pytest.mark.parametrize("node, words, context, expected", [
    ("sopcreate", "root prim path", None, "pathprefix"),
    ("assignmaterial", "specify material", None, "matspecmethod1"),
    ("domelight", "texture", None, "xn__inputstexturefile_r3ah"),
    ("camera", "aspect ratio", "lop", "aspectratio"),
    ("karmarendersettings", "xpu", None, "engine"),
    ("karmarendersettings", "path traced samples", None, "pathtracedsamples"),
])
def test_the_expected_parm_is_in_the_top_three(index, node, words, context, expected):
    names = _names(_ask(index, node, words, context)["answer"])
    assert expected in names[:3], (expected, names)


def test_root_prim_path_puts_pathprefix_and_primpath_first(index):
    answer = _ask(index, "sopcreate", "root prim path")["answer"]
    assert _names(answer)[:2] == ["pathprefix", "primpath"]
    assert "Load As Reference" in _line(answer, "primpath")


def test_a_label_phrase_outranks_a_name_or_doc_match(index):
    names = _names(_ask(index, "karmarendersettings", "path traced samples")["answer"])
    assert names[0] == "pathtracedsamples"
    # xpu is only a menu token on engine, and only doc text on pathtracedsamples.
    assert _names(_ask(index, "karmarendersettings", "xpu")["answer"])[:2] == [
        "engine", "pathtracedsamples"]


def test_matches_are_capped_with_a_count_of_the_rest(index):
    answer = _ask(index, "karmarendersettings", "samples")["answer"]
    assert len(_names(answer)) == kc.MAX_MATCHES
    assert "more matches; ask with narrower words." in answer


@pytest.mark.parametrize("build", ["22.0.400", "22.0.508"])
def test_our_own_notes_name_existing_parms(build):
    """Every note names a parameter that the catalogue has on that node, and fits a reply."""
    from synapse.routing.node_notes import NOTES, notes_for
    from synapse.validation.catalog import Catalog
    root = kc.catalog_root(RAG, build)
    types = kc._type_index(root)
    for node, notes in NOTES.items():
        ntype = kc._resolve(types, node, "lop")[1]
        names = {p["name"] for p in Catalog(root).signature("Lop", ntype)} | {""}
        assert not set(notes) - names, (node, set(notes) - names)
        assert all(0 < len(note.line) <= 110 and "->" not in note.line for note in notes.values())
        assert notes_for("lop", ntype).items() >= notes.items()
    assert notes_for("sop", "xform") == {}


def test_a_note_is_found_by_words_the_label_lacks(index):
    line = next(x for x in _ask(index, "karmarendersettings", "firefly speckles")["answer"].splitlines()
                if "-> colorlimit " in x)
    assert "removes fireflies" in line and "speckles" not in line
