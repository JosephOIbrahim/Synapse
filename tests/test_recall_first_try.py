"""The next artist asks why, and gets the stored reason on the first try.

Pins the recall fixes made for a new conversation's "why" question (2026-12-05). Each
case below is one way recall missed on the seat on 2026-11-28, or one
way a looser match could start lying. A false hit is the same failure as a
miss: the artist gets a confident reason that is not theirs.
"""
import pytest

from synapse.memory import store
from synapse.panel.system_prompt import build_system_prompt
from synapse.mcp._tool_registry import TOOL_JSON
from synapse.session import tracker

DECISION = "Add explode control for the layout check"
REASON = "The lead asked to see the internal parts of the asset during the layout check"


@pytest.fixture
def bridge(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "HOU_AVAILABLE", False)
    monkeypatch.setattr(tracker, "HOU_AVAILABLE", False)
    monkeypatch.setenv("SYNAPSE_MEMORY_BACKEND", "jsonl")
    # Without this the store reads, or creates, ~/.synapse/encryption.key.
    from cryptography.fernet import Fernet
    monkeypatch.setenv("SYNAPSE_ENCRYPTION_KEY", Fernet.generate_key().decode())
    memory = store.SynapseMemory(str(tmp_path))
    obj = tracker.SynapseBridge.__new__(tracker.SynapseBridge)
    obj._synapse = memory
    obj._markdown_sync = None
    obj._context_cache = None
    stored = obj.handle_memory_decide(
        {"decision": DECISION, "reasoning": REASON, "scope": "scene"})
    assert stored["recorded"] is True
    obj.stored_id = stored["id"]
    yield obj
    memory.save()


@pytest.mark.parametrize("query", [
    "explode control",                       # what the fixed prompt makes the model send
    "Why was the explode control added?",
    "why is SYNAPSE_explode_control here",   # the node's name
    "SYNAPSE_explode_control",
    "explodeControl",
    "explode slider",                        # the artist's word for it
    "Why does the asset have an explode slider?",
    "Why did someone add the explode control?",
])
def test_the_stored_reason_comes_back(bridge, query):
    result = bridge.handle_memory_recall({"query": query, "scope": "scene"})
    assert result["found"] is True, result
    assert result["matches"][0]["id"] == bridge.stored_id
    assert "Do not call another tool" in result["answer_rule"]


@pytest.mark.parametrize("query", [
    "Why did we add the wing control?",      # a control nobody recorded
    "SYNAPSE_wing_control",
    "synapse",                               # the product name alone
    "Why did someone add the fog?",
    "Why is the ring light here?",           # 'ring' looks like -ing; it is a subject
])
def test_an_unrecorded_subject_is_still_a_miss(bridge, query):
    result = bridge.handle_memory_recall({"query": query, "scope": "scene"})
    assert result["found"] is False and result["matches"] == []
    assert "Do not offer a reason of your own" in result["answer_rule"]


def test_a_wrong_scope_says_where_the_decision_is_without_widening(bridge):
    # A live test asked at scope project for a scene decision.
    result = bridge.handle_memory_recall(
        {"query": "explode control", "scope": "project"})
    assert result["found"] is False and result["matches"] == []
    assert result["matches_at_other_scope"] == "scene"
    assert "scope all" in result["answer_rule"]


def test_the_prompt_sends_why_questions_to_recall_first():
    prompt = build_system_prompt({"network": "/obj", "selection": []})
    assert "call \\\nsynapse_recall" not in prompt  # no stray continuation text
    assert "asks WHY something was added, changed or chosen" in prompt
    assert "synapse_recall before anything else" in prompt
    assert "never a node path or node name" in prompt
    assert "never supply a reason yourself" in prompt
    assert "it goes to synapse_recall" in prompt


def test_the_recall_tool_says_when_to_call_it():
    tool = TOOL_JSON["synapse_recall"]
    assert "why something was added, changed or chosen" in tool["description"]
    assert "Not a node path" in tool["inputSchema"]["properties"]["query"]["description"]
    # 2026-12-05: "default all in the current project store" led the local
    # model to pass scope=project for a scene decision and miss.
    assert "Leave unset" in tool["inputSchema"]["properties"]["scope"]["description"]


# --- refinement pass, 2026-12-05: ways the looser match above could lie ---

def test_a_one_letter_name_part_is_not_a_word():
    # "MaterialX" as "material" + "x" answered any shader question.
    assert store._recall_words("MaterialX") == ["materialx"]
    assert store._recall_words("MaterialXLookdev") == ["materialx", "lookdev"]
    assert store._recall_words("heroMaterialX use_MATERIALX") == [
        "hero", "materialx", "use", "materialx"]
    # A one-letter suffix on a node name splits off and STAYS part of the
    # name: it is the side or the index, and keyLightR is not keyLightL.
    assert store._recall_words("explodeControlA keyLightL") == [
        "explode", "control", "a", "key", "light", "l"]
    required, _, _, names = store._recall_question("why is keyLightL here")
    assert required == {"name:keylightl"}
    assert names["name:keylightl"][1] == ("key", "light", "l")
    # the product's own prefix says nothing about which decision
    assert store._recall_question("SYNAPSE_explode_control")[3][
        "name:synapseexplodecontrol"][1] == tuple(
            store._fold_recall_word(w) for w in ("explode", "control"))
    assert store._recall_words("explodeControl SYNAPSE_explode_control") == [
        "explode", "control", "synapse", "explode", "control"]
    assert store._fold_recall_word("materialx") != store._fold_recall_word("material")


@pytest.mark.parametrize("stored, asked", [
    ("OpenEXR", "openexr"), ("openexr", "OpenEXR"), ("ProRes", "prores"), ("sRGB", "srgb"),
    ("KineFX", "kinefx"), ("OpenCL", "opencl"), ("4K", "4k"), ("iPhone", "iphone"),
])
def test_a_product_name_answers_in_either_case(stored, asked):
    # Splitting node names must not split these: before the split both sides
    # were one casefolded word, and they still are.
    assert store._recall_words(stored) == store._recall_words(asked) == [asked.casefold()]


def test_a_slider_is_a_control_and_the_verb_slide_is_not():
    control = store._fold_recall_word("control")
    assert store._fold_recall_word("slider") == control
    assert store._fold_recall_word("sliders") == control
    assert store._fold_recall_word("slide") != control
    assert store._fold_recall_word("slides") != control


def test_a_hit_is_a_record_not_a_reading_of_the_scene(bridge):
    rule = bridge.handle_memory_recall(
        {"query": "explode control", "scope": "scene"})["answer_rule"]
    assert "with the stored reason" in rule
    assert "not a check of the scene as it is now" in rule


def test_a_decision_stored_without_a_reason_is_not_given_one(bridge):
    bridge._synapse.decision(decision="Use the wide lens on the turntable", reasoning="")
    result = bridge.handle_memory_recall({"query": "wide lens turntable"})
    assert result["found"] is True, result
    rule = result["answer_rule"]
    assert "no reason was recorded" in rule and "do not supply a reason" in rule
    assert "with the stored reason" not in rule
    assert "Do not call another tool" in rule


def test_a_reason_in_the_prose_or_on_the_next_line_is_still_a_reason(bridge):
    bridge.handle_memory_add({
        "content": "Turntable camera uses the 85mm lens because the lead wants compression",
        "type": "decision"})
    bridge._synapse.decision(decision="Plate goes behind the cyc",
                             reasoning="\nbecause the plate needs the bounce")
    bridge._synapse.decision(decision="Rim goes warmer on the hero",
                             reasoning="**Client note:** the rim read too cold")
    for query in ("turntable camera lens", "plate behind cyc", "rim warmer hero"):
        result = bridge.handle_memory_recall({"query": query})
        assert result["found"] is True, result
        assert "with the stored reason" in result["answer_rule"], query
        assert "no reason was recorded" not in result["answer_rule"], query


# --- last refinement pass: compared against the matcher before this work ---

@pytest.fixture
def notes(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "HOU_AVAILABLE", False)
    monkeypatch.setenv("SYNAPSE_MEMORY_BACKEND", "jsonl")
    from cryptography.fernet import Fernet
    monkeypatch.setenv("SYNAPSE_ENCRYPTION_KEY", Fernet.generate_key().decode())
    memory = store.SynapseMemory(str(tmp_path))
    yield memory
    memory.save()


@pytest.mark.parametrize("decision, question", [
    ("Use subD on the teapot body", "why subd on the teapot"),
    ("Use subd on the teapot body", "why subD on the teapot"),
    ("Hand the bottle to lookDev on Friday", "when does lookdev get the bottle"),
    ("Hand the bottle to lookdev on Friday", "when does lookDev get the bottle"),
    ("Keep displayColor on the proxy", "displaycolor proxy"),
])
def test_a_compound_answers_however_its_inner_capital_is_written(notes, decision, question):
    made = notes.decision(decision=decision, reasoning="the lead asked")
    found = notes.recall(question)
    assert [m.id for m in found] == [made.id], question


@pytest.mark.parametrize("question", [
    "why is only the teapot subdivided", "is the teapot fully subdivided",
    "why is the teapot oddly subdivided", "the newly subdivided teapot",
])
def test_a_short_adverb_is_not_a_subject(notes, question):
    made = notes.decision(decision="Subdivide the teapot twice", reasoning="the lid faceted")
    assert [m.id for m in notes.recall(question)] == [made.id], question


def test_a_split_name_still_misses_what_was_never_recorded(notes):
    notes.decision(decision="Add explode control for the layout check", reasoning="r")
    for question in ("why is wingControl here", "SYNAPSE_wingControl", "why is the ring light here",
                     # half of a name is not the name, whatever the other half ends in
                     "why is explodeSeed here", "explode_seed", "SYNAPSE_explodeSeed",
                     "why is explodeOnly here", "explodePoly", "why is controlSeed here",
                     "why is the wingRing control here", "why is explodeRing here",
                     "why is the keyRed control here"):
        assert notes.recall(question) == [], question


def test_plain_subjects_that_end_like_adverbs_are_still_subjects(notes):
    notes.decision(decision="Scatter density is 500 on the ground plane", reasoning="r")
    notes.decision(decision="High angle on the hero camera", reasoning="r")
    for question in ("why is scatterSeed locked", "noise_seed", "highPoly", "high_poly"):
        assert notes.recall(question) == [], question


def test_the_one_word_form_does_not_take_a_place_in_the_subject(notes):
    older = notes.decision(decision="heroSphere look is chrome", reasoning="r")
    assert store._recall_tokens("heroSphere look is chrome", joined=False) == [
        store._fold_recall_word(w) for w in ("hero", "sphere", "look", "is", "chrome")]
    assert store._fold_recall_word("herosphere") in store._recall_tokens("heroSphere look is chrome")
    assert notes.recall("heroSphere look")[0].id == older.id


@pytest.mark.parametrize("key", ["memory_type", "type"])
def test_add_memory_keeps_the_kind_it_was_given(bridge, key):
    # The synapse_add_memory tool sends memory_type; only "type" was read, so
    # every record it saved became a note.
    out = bridge.handle_memory_add({"content": "Lighting pass starts Tuesday", key: "task"})
    assert out["type"] == "task"
    assert bridge._synapse.store.get(out["id"]).memory_type.value == "task"


def test_add_memory_with_no_kind_or_an_unknown_one_is_a_note(bridge):
    for payload in ({}, {"memory_type": ""}, {"memory_type": "limerick"}):
        out = bridge.handle_memory_add(dict(payload, content="Cloth cache lives on the big drive"))
        assert out["type"] == "note"


def test_the_tool_s_own_payload_reaches_the_record(bridge):
    from synapse.mcp._tool_registry import add_memory_payload
    out = bridge.handle_memory_add(add_memory_payload(
        {"content": "Plate library index", "memory_type": "reference", "tags": ["plates"]}))
    assert out["type"] == "reference"


def test_a_miss_does_not_say_that_nothing_was_recorded(bridge):
    # The search goes by words. "A decision exists under another word" and
    # "nobody decided it" look the same from here, so only the search is named.
    out = bridge.handle_memory_recall({"query": "Why did we pick the wing colour?"})
    assert out["found"] is False and out["matches"] == []
    rule = out["answer_rule"]
    assert "found no matching decision" in rule and "Do not offer a reason of your own" in rule
    assert "no reason was recorded" not in rule
