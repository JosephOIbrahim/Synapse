"""Who made a decision, what it replaces, and which edits go against it.

A wrong answer here is worse than none: a false "replaces" hides a decision
that still stands, and a false name credits the wrong person. So most cases
below pin the empty answer.
"""
import json
import time
from pathlib import Path

import pytest

from synapse.memory import decision_links as links
from synapse.memory import store
from synapse.memory.models import Memory, MemoryType
from synapse.session import tracker

KEY = "/stage/key"
SAVES = Path(__file__).parent / "fixtures" / "decision_saves.json"


@pytest.fixture
def bridge(monkeypatch, tmp_path):
    from cryptography.fernet import Fernet
    monkeypatch.setattr(store, "HOU_AVAILABLE", False)
    monkeypatch.setattr(tracker, "HOU_AVAILABLE", False)
    monkeypatch.setenv("SYNAPSE_MEMORY_BACKEND", "jsonl")
    monkeypatch.setenv("SYNAPSE_ENCRYPTION_KEY", Fernet.generate_key().decode())
    obj = tracker.SynapseBridge.__new__(tracker.SynapseBridge)
    obj._synapse = store.SynapseMemory(str(tmp_path))
    obj._markdown_sync = obj._context_cache = None
    return obj


def _decide(bridge, decision, reasoning="", targets=None, **extra):
    out = bridge.handle_memory_decide(
        dict(extra, decision=decision, reasoning=reasoning, targets=targets))
    assert out["recorded"] is True, out
    return out


# --- who decided -------------------------------------------------------------

@pytest.mark.parametrize("decision, reasoning, who", [
    ("Go with sand for the bottle", "The client asked for sand.", "the client"),
    ("Dome roughness 0.35, picked by Idris (art director)", "", "Idris (art director)"),
    ("Kelp density 0.35", "Noor, the environment artist, picked it after a test.",
     "Noor, the environment artist"),
    ("Fog samples 384", "Render supervisor Rob's new call.", "Render supervisor Rob"),
    ("35mm on the wide, per the cinematographer", "", "the cinematographer"),
    ("Frame range 1001-1180", "Helen approved the cut, but wants a longer tail later.", "Helen"),
])
def test_who_decided_is_read_from_the_words(decision, reasoning, who):
    assert links.who_decided(decision, reasoning) == who


@pytest.mark.parametrize("reasoning", [
    "", "It clips on the snow.", "Lena will review it on Monday.",
    "Tomas hasn't approved it.", "Hold it until the director approves.",
    "The compositor flagged the clipping.", "Tomas suggested 0.03.",
    "Lena wants 1.0 m/s, but that was not applied.",
    "Ruth (environment artist) wanted 0.35, not used.",
    "We wanted a softer edge.", "Nobody approved it.",
    "The client asked for red. The director chose blue.",   # two people
])
def test_nobody_is_named_when_the_words_do_not_say_who_decided(reasoning):
    assert links.who_decided("Bubble voxel size 0.05", reasoning) == ""


# --- what it replaces --------------------------------------------------------

@pytest.mark.parametrize("old, new, replaces", [
    ("Shot 010 sun key set to 6.5 stops", "Shot 010 sun key set to 6 stops", True),
    ("Lower caustic light intensity in SH010 to 0.6", "Switch SH010 caustic light intensity to 0.85", True),
    ("Keep the bottle color at teal", "Change the bottle color from teal to sand", True),
    ("Wide dolly move on the ridge", "Switch the ridge camera from dolly to handheld", True),
    ("Shot 010 sun key 6 stops", "Shot 040 sun key 7 stops", False),
    ("Shot 010 sun key 6 stops", "Sun key 7 stops", False),          # which shot is not said
    ("Passenger train paint roughness 0.35", "Freight car paint roughness 0.6", False),
    ("Hero bottle cap is matte", "Lowered the hero bottle key light", False),
    ("Wide dolly on the ridge", "Wide dolly on the lake; separate from the ridge move", False),
    ("Shot 010 sun key 6 stops", "Shot 010 sun key 6 stops", False),  # said again, not changed
])
def test_only_a_clear_change_replaces_a_decision(bridge, old, new, replaces):
    first = _decide(bridge, old)
    second = _decide(bridge, new)
    assert second.get("replaces", {}).get("id") == (first["id"] if replaces else None)


def test_a_chain_replaces_the_one_that_still_stands(bridge):
    for value in ("6.5", "6"):
        last = _decide(bridge, "Sun key exposure %s" % value)
    assert _decide(bridge, "Sun key exposure 5")["replaces"]["id"] == last["id"]


def test_the_same_parameter_replaces_even_in_other_words(bridge):
    first = _decide(bridge, "Hero light at two", targets=[{"node": KEY, "parm": "exposure", "value": 2}])
    second = _decide(bridge, "Dimmer, please", targets=[{"node": KEY, "parm": "exposure", "value": 1}])
    assert second["replaces"]["id"] == first["id"]
    rule = bridge.handle_memory_recall({"query": "hero light"})["answer_rule"]
    assert "A later decision replaced the first match" in rule and "Dimmer, please" in rule


def test_project_and_scene_decisions_do_not_replace_each_other(bridge):
    _decide(bridge, "Sun key exposure 6", scope="project")
    assert "replaces" not in _decide(bridge, "Sun key exposure 5", scope="scene")


def test_recall_says_who_decided(bridge):
    _decide(bridge, "Bottle color is sand", "The client asked for sand.")
    out = bridge.handle_memory_recall({"query": "bottle color"})
    assert "It was decided by: the client." in out["answer_rule"]
    assert set(out["matches"][0]) == {"id", "summary", "content", "date"}


def test_twenty_saves_written_by_someone_else_name_no_wrong_person_or_decision(bridge):
    """The last frozen set. Its author never saw the rules; every answer was
    then checked by hand. Empty is allowed, wrong is not."""
    ids = {}
    for i, row in enumerate(json.loads(SAVES.read_text(encoding="utf-8"))):
        out = _decide(bridge, row["decision"], row["reasoning"])
        ids[out["id"]] = i
        assert out.get("decided_by", "") in ("", row["who"]), row
        assert ids.get(out.get("replaces", {}).get("id")) in (None, row["replaces"]), row


# --- edits that go against a decision ----------------------------------------

@pytest.fixture
def decided(bridge):
    _decide(bridge, "Key exposure stays at 2", "The client asked for the softer key.",
            [{"node": KEY, "parm": "exposure", "value": 2.0}])
    _decide(bridge, "Karma engine is xpu", "It is faster on this card.",
            [{"node": "/stage/karma", "parm": "engine", "value": "xpu"}])
    _decide(bridge, "Hero sits left of centre", "",
            [{"node": "/obj/set/hero", "parm": "t", "value": [-1.5, 0, 0]}])
    return bridge


def _set(node, parm, value):
    return {"op": "set_parm", "node": node, "parm": parm, "value": value}


def _check(bridge, *edits):
    out = bridge.handle_decision_check({"edits": list(edits)})
    assert "error" not in out
    return out["conflicts"]


@pytest.mark.parametrize("edit, decision", [
    (_set(KEY, "exposure", 3), "Key exposure stays at 2"),
    (_set("/stage/karma", "engine", "cpu"), "Karma engine is xpu"),
    (_set("/obj/set/hero", "tx", 2), "Hero sits left of centre"),
    ({"op": "delete", "node": "/obj/set"}, "Hero sits left of centre"),      # it is inside
    ({"op": "bypass", "node": KEY}, "Key exposure stays at 2"),
])
def test_an_edit_against_a_decision_is_reported(decided, edit, decision):
    (row,) = _check(decided, edit)
    assert row["decision"] == decision


@pytest.mark.parametrize("edit", [
    _set(KEY, "exposure", "2.000001"),            # the same value, sent as text
    _set(KEY, "color", [1, 0, 0]),                # another parameter
    _set("/stage/key_fill", "exposure", 5),       # another node, similar name
    _set("/obj/set/hero", "t", [-1.5, 0, 0]),     # the same place again
    {"op": "delete", "node": "/obj/set2"},
])
def test_a_harmless_edit_is_not_reported(decided, edit):
    assert _check(decided, edit) == []


def test_a_conflict_carries_what_the_artist_needs_to_hear(decided):
    (row,) = _check(decided, _set(KEY, "exposure", 3))
    assert row == {
        "id": row["id"], "decision": "Key exposure stays at 2",
        "reasoning": "The client asked for the softer key.", "date": row["date"],
        "decided_by": "the client", "op": "set_parm", "node": KEY, "parm": "exposure",
        "decided": 2.0, "asked": 3}
    assert len(row["date"]) == 10
    (bare,) = _check(decided, _set("/obj/set/hero", "tx", 2))
    assert bare["decided_by"] == "" and bare["reasoning"] == ""


def test_only_the_newest_decision_on_a_parameter_stands(decided):
    _decide(decided, "Key exposure up to 3", targets=[{"node": KEY, "parm": "exposure", "value": 3}])
    assert _check(decided, _set(KEY, "exposure", 3)) == []
    (row,) = _check(decided, _set(KEY, "exposure", 2))
    assert row["decision"] == "Key exposure up to 3"


def test_a_decision_with_no_link_never_conflicts(bridge):
    _decide(bridge, "Never touch /stage/key")
    assert _check(bridge, {"op": "delete", "node": KEY}) == []


@pytest.mark.parametrize("edits", [
    None, "delete", [None], [{}], [{"op": "set_parm"}], [{"op": "delete", "node": 3}],
    [{"op": "set_parm", "node": KEY, "parm": "exposure"}], [{"op": "dance", "node": KEY}],
])
def test_a_malformed_edit_never_raises(decided, edits):
    assert "error" not in decided.handle_decision_check({"edits": edits})


def test_a_failed_check_reports_no_conflict_and_says_why(decided, monkeypatch):
    def broken(edits):
        raise RuntimeError("fixture store unavailable")
    monkeypatch.setattr(decided._synapse, "decision_conflicts", broken)
    out = decided.handle_decision_check({"edits": []})
    assert out["conflicts"] == [] and "fixture store unavailable" in out["error"]


def test_targets_are_cleaned_before_they_are_saved():
    assert links.clean_targets([
        {"node": KEY + "/", "parm": "exposure", "value": 1},
        {"node": KEY, "parm": "exposure", "value": 2},          # set again: the last one counts
        {"node": "key", "parm": "exposure", "value": 2}, {"parm": "x"}, "text", None,
        {"node": "/obj/a", "value": 4}, {"node": "/obj/b", "parm": "t", "value": (1, 2)},
        {"node": "/obj/c", "parm": "x", "value": {"a": 1}},
    ]) == [{"node": KEY, "parm": "exposure", "value": 2}, {"node": "/obj/a"},
           {"node": "/obj/b", "parm": "t", "value": [1, 2]}, {"node": "/obj/c", "parm": "x"}]
    assert links.clean_targets("nonsense") == []


def test_a_record_without_the_new_fields_keeps_its_exact_bytes():
    plain = Memory(content="A note", memory_type=MemoryType.NOTE)
    assert not {"decided_by", "targets"} & set(plain.to_dict())
    full = Memory(content="x", decided_by="the client", targets=[{"node": KEY}])
    assert Memory.from_json(full.to_json()) == full


def test_the_check_is_quick_with_many_decisions(bridge):
    for i in range(500):
        bridge._synapse.store.add(Memory(
            content="**Decision:** Light %d at 2\n**Reasoning:** Look." % i,
            memory_type=MemoryType.DECISION,
            targets=[{"node": "/stage/light%d" % i, "parm": "exposure", "value": 2}]))
    start = time.perf_counter()
    assert len(_check(bridge, _set("/stage/light7", "exposure", 3))) == 1
    assert time.perf_counter() - start < 0.5  # about 5 ms here; loose for a busy machine
