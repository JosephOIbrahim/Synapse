"""A newer decision in other words: "the chrome is too shiny, 0.45 now" may end "hero metal roughness stays at 0.3".

SYNAPSE can't be sure, so it asks once. Until the artist answers, a model that gets them is told that it isn't settled, and
a change of that setting is asked about with both named. Found with Qwen: every outdated value it used had been handed to it.
"""
import pytest

from synapse.prompts.decision_same import Said, meant, value_for

SCENE = "key fill rim sky robot floor crate rock cloth smoke render camera hydrant".split()
STANDING = {
    "key": "key exposure stays at 5.5", "fill": "the fill stays at 2", "rim": "rim is locked at exposure 4.6", "sky": "sky stays at exposure 1.3",
    "temp": "key temp is locked at 5000", "robot": "robot roughness is locked at 0.1", "floor": "floor roughness is locked at 0.4",
    "coat": "crate coat stays at 0.2", "lens": "we shoot on a 50mm", "stop": "shot cam stays at f4", "samples": "karma sampling stays at 512",
    "size": "we deliver at 1920x1080", "rocks": "rocks are locked at 2000 pts", "seed": "rock seed stays at 14", "steps": "cloth substeps stay at 6",
    "passes": "vellum niter stays at 200", "voxels": "smoke voxels stay at 0.05", "end": "cache the cloth thru 1130", "engine": "we render on cpu",
    "limit": "no light goes above 8"}
ROWS = [Said(i, text) for i, text in STANDING.items()]


@pytest.mark.parametrize("line,older", [
    ("the bot was reading like a mirror, we're going 0.45 on its shine", ["robot"]), ("the bot goes to 0.45", ["robot"]),
    ("actually the main light goes to 6.4 from now on, 5 was mushy", ["key"]), ("scrap the longer glass, lens is 28 now", ["lens"]),
    ("noise budget got cut, 320 rays per pixel is the number now", ["samples"]), ("we want the bg mushier, iris goes to 2", ["stop"]),
    ("the dome was washing everything out, ambient sits at -0.2 now", ["sky"]), ("that rubble was way too busy, thin it to 600", ["rocks"]),
    ("sim times are brutal, plume res is 0.08 till further notice", ["voxels"]), ("constraint passes on the cape drop to 140", ["passes"]),
    ("edit trimmed the shot, sim only needs to run up to 1085", ["end"]), ("we're on xpu from here on, cpu was too slow", ["engine"]),
    ("key goes 4200 kelvin from now on", ["temp"]), ("the big guy should read wetter, 0.05 rough from now on", ["robot", "floor"])])
def test_the_older_ones_that_can_be_meant_are_found(line, older):
    assert meant(Said("", line), ROWS, SCENE) == older


@pytest.mark.parametrize("line", [
    "the hydrant's roughness is 0.7 from now on",               # another thing in the scene
    "key intensity stays at 1 from now on",                     # another setting of the same thing
    "the client now wants the robot a touch left of center", "from now on we name lights by role", "the smoke cache now goes to the F drive",
    "for turntables we render at 128 samples now",              # one case beside the rule
    "sun's exposure is 2 from now on",                          # within the limit
    "deadline moved to friday, so no new fx", "reviews are at 4 now", "the rock scale is 1.4 now",
    "the bot stays at 0.1 roughness from now on"])              # it says the same again
def test_a_line_with_words_of_change_that_replaces_nothing_asks_nothing(line):
    assert meant(Said("", line), ROWS, SCENE) == []


def test_with_no_words_of_change_only_the_same_thing_counts():
    assert meant(Said("", "robot finish is 0.6"), ROWS, SCENE) == ["robot"]
    assert meant(Said("", "roughness on the big guy is 0.6"), ROWS, SCENE) == []
    assert meant(Said("", "the key never goes above 7"), ROWS, SCENE) == []     # both can hold
    assert meant(Said("", "lens is 35"), ROWS, SCENE) == ["lens"]               # there is one lens
    assert meant(Said("", "the fog density is 0.2 now"), ROWS, SCENE) == []     # no number of rocks
    assert meant(Said("", "ok final is 4k now"), ROWS, SCENE) == ["size"]


@pytest.mark.parametrize("new,value", [("the bot goes to 0.45 now, 0.1 was a mirror", 0.45), ("bring the bot down by 0.2", None), ("the bot is 0.4 or 0.5 now", None),
                                       ("the bot never goes above 0.4 now", None), ("the bot goes to 45 now", None)])
def test_the_guard_moves_on_only_with_one_clear_number(new, value):
    guard = {"node": "/stage/mats/robot", "parm": "specular_roughness", "value": 0.1}
    assert value_for(new, STANDING["robot"], [guard]) == ([] if value is None else [{**guard, "value": value}])


# -- in the panel ---------------------------------------------------------------------------

pytest.importorskip("PySide6")
from synapse.panel import decision_action, decision_hold, prompt_drive              # noqa: E402
from test_decisions_said import at_work, standing, studio                                          # noqa: E402,F401
from test_prompt_panel import panel                                                                # noqa: E402,F401

OLD, NEW = "hero metal roughness stays at 0.3", "the chrome was reading like a mirror, we're going 0.45 on its shine from now on"
METAL = "/stage/mats/hero_metal"


def waits(p):
    waiting = prompt_drive.talk(p).waiting
    return waiting.action if waiting is not None else None


def words(p):
    return [d["decision"].lower() for d in standing(p)]


@pytest.fixture
def two(studio):        # noqa: F811
    studio._send(OLD)
    assert waits(studio) is None
    studio._send(NEW)
    assert waits(studio) == "decision_replaces" and "hero metal roughness stays at 0.3" in studio.said[-1].lower()
    return studio


def test_yes_ends_the_older_one_and_it_stays_in_the_record(two):
    assert two._send("yes") is True
    assert words(two) == [NEW] and "unsettled" not in standing(two)[0]
    assert standing(two)[0]["typed"] and standing(two)[0]["guards"] == [{"node": METAL, "parm": "specular_roughness", "value": 0.45}]
    kept = [m.content.lower() for m in two.bridge._synapse._decisions_in_reach()]
    assert any(OLD in text for text in kept)


def test_no_keeps_both_and_it_is_not_asked_again(two):
    two._send("no")
    assert sorted(words(two)) == sorted([OLD, NEW]) and not any(d.get("unsettled") for d in standing(two)) and waits(two) is None
    two._send(NEW)
    assert waits(two) is None and len(words(two)) == 2


@pytest.mark.parametrize("line", ["hm, let me think", "yes, and the key stays at 4", "maybe", "not now", "no idea"])
def test_anything_else_keeps_both_and_the_trial_gives_neither_value_to_the_model(two, monkeypatch, line):
    monkeypatch.setattr(two, "_start_model", lambda *a, **k: True, raising=False)
    decision_action.take(two, line)
    rows = [d for d in standing(two) if d["decision"].lower() in (OLD, NEW)]
    assert len(rows) == 2 and all(d["unsettled"] for d in rows)
    monkeypatch.setattr(decision_action, "NEARBY", "all")
    assert "0.3" not in decision_action.beside("make the hero metal match", rows) and "0.45" not in decision_action.beside("make the hero metal match", rows)
    assert decision_action.beside("set the hero metal roughness back to what we agreed", rows) == ""


def test_the_yes_counts_only_right_after_the_question(two):
    two._messages.append({"role": "assistant", "content": "A render finished."})
    from synapse.panel import file_yes
    assert file_yes.guards(prompt_drive.talk(two).waiting)
    before = prompt_drive.before_a_line(two)
    assert before[0] is None and waits(two) is None and "Left open" in two.said[-1]
    two._send("yes")
    assert len(words(two)) == 2


@pytest.mark.parametrize("value", [0.3, 0.45, 0.8])
def test_while_it_is_open_every_change_of_that_setting_is_asked_about_with_both_named(two, value):
    found = decision_hold.conflicts("houdini_set_parm", {"node": METAL, "parm": "specular_roughness", "value": value}, "make it %s" % value)
    text = decision_hold.plan(found).lower()
    assert len(found) == 1 and OLD in text and "going 0.45" in text and "not settled" in text
    assert decision_hold.conflicts("houdini_set_parm", {"node": METAL, "parm": "metalness", "value": 0.5}, "less metal") == []


def test_after_the_answer_the_hold_goes_by_the_new_value(two):
    two._send("yes")
    write = lambda v: decision_hold.conflicts("houdini_set_parm", {"node": METAL, "parm": "specular_roughness", "value": v}, "set it")     # noqa: E731
    assert write(0.45) == [] and len(write(0.3)) == 1


def test_several_are_offered_in_one_question(studio):       # noqa: F811
    for line in ("robot roughness stays at 0.1", "floor roughness stays at 0.4"):
        studio._send(line)
    asked = prompt_drive._times_asked(studio)
    studio._send("the big guy's roughness is 0.6 from now on")
    assert waits(studio) == "decision_replaces" and prompt_drive._times_asked(studio) == asked + 1
    assert "robot roughness" in studio.said[-1].lower() and "floor roughness" in studio.said[-1].lower()
    asked = prompt_drive.talk(studio).waiting
    assert decision_action._which("yes", asked) is None and decision_action._which("3", asked) is None
    assert len(decision_action._which("all", asked)) == 2 and decision_action._which("none of them", asked) == []
    robot = 1 + [r["decision"].lower() for r in asked.values["rows"]].index("robot roughness stays at 0.1")
    studio._send(str(robot))
    assert "robot roughness stays at 0.1" not in words(studio) and "floor roughness stays at 0.4" in words(studio)
    assert not any(d.get("unsettled") for d in standing(studio))


def test_a_question_about_a_file_keeps_its_place(studio, monkeypatch):      # noqa: F811
    studio._send(OLD)
    monkeypatch.setattr(prompt_drive, "went_on", lambda p: None)
    prompt_drive.ask(studio, prompt_drive.Question("cache_start", {"node": "/obj/a/cache"}), "Writes a file.")
    studio._send(NEW)
    assert waits(studio) == "cache_start" and any(d.get("unsettled") for d in standing(studio))


def test_beside_work_it_is_asked_when_the_work_is_done(at_work):        # noqa: F811
    at_work._send(OLD)
    assert decision_action.save(at_work, NEW, work=True) and waits(at_work) is None
    decision_action.turn_ended(at_work)
    decision_action.after_the_turn(at_work, None)
    assert waits(at_work) == "decision_replaces"
    at_work._send("yes")
    assert words(at_work) == [NEW]


def test_a_clear_new_value_from_the_model_still_asks(studio):      # noqa: F811
    """Typed by the artist it ends the older one. In a model's own words it doesn't, until the artist says so."""
    studio._send("the key stays at exposure 5.5")
    saved = studio.bridge.handle_memory_decide({"decision": "the key stays at exposure 6.5", "reasoning": "late afternoon"})
    assert len(standing(studio)) == 2 and all(d.get("unsettled") for d in standing(studio)) and saved["may_replace"]
    studio.bridge.handle_decision_settle({"id": saved["id"], "replaces": []})
    assert len(standing(studio)) == 2


def test_after_a_yes_the_model_cannot_end_it_either(studio):      # noqa: F811
    studio._send("the key stays at exposure 5.5")
    saved = studio.bridge.handle_memory_decide({"decision": "the key stays at exposure 6.5", "reasoning": "late afternoon"})
    studio.bridge.handle_decision_settle({"id": saved["id"], "replaces": [saved["may_replace"][0]["id"]]})
    assert [d["typed"] for d in standing(studio)] == [True]
    assert studio.bridge.handle_memory_decide({"decision": "the key stays at exposure 7.5", "reasoning": "dusk"})["may_replace"]


@pytest.mark.parametrize("again", ["the key stays at exposure 5.5", "Key light exposure stays at 5.5"])
def test_a_model_that_says_the_artists_decision_again_adds_nothing(studio, again):      # noqa: F811
    studio._send("the key stays at exposure 5.5")
    before = standing(studio)
    saved = studio.bridge.handle_memory_decide({"decision": again, "reasoning": "the artist said so"})
    assert saved["recorded"] and saved["already"] is True and saved["id"] == before[0]["id"]
    assert standing(studio) == before


def test_what_the_model_just_set_ends_only_a_decision_about_that(studio):      # noqa: F811
    studio._send("the key stays at exposure 5.5")
    (guard,) = standing(studio)[0]["guards"]
    other = {**guard, "parm": "xn__inputsintensity_i0a", "value": 2.0}
    studio.bridge.handle_memory_decide({"decision": "the key stays at exposure 6.5", "reasoning": "dusk", "targets": [other]})
    assert "the key stays at exposure 5.5" in [w.lower() for w in words(studio)]
    studio.bridge.handle_memory_decide({"decision": "the key goes to exposure 7", "reasoning": "dusk", "targets": [{**guard, "value": 7.0}]})
    assert "the key goes to exposure 7" in [w.lower() for w in words(studio)]


def test_a_model_ends_what_a_model_saved(studio):      # noqa: F811
    for value in (5.5, 6.5):
        studio.bridge.handle_memory_decide({"decision": "the key stays at exposure %s" % value, "reasoning": "late afternoon"})
    assert [d["decision"] for d in standing(studio)] == ["the key stays at exposure 6.5"]


def test_what_the_model_saved_is_open_too(studio):      # noqa: F811
    studio._send(OLD)
    saved = studio.bridge.handle_memory_decide({"decision": "Chrome shine changed to 0.45 now", "reasoning": "artist said so"})
    assert [d["decision"].lower() for d in saved["may_replace"]] == [OLD] and "use neither" in saved["not_settled"]
    studio.bridge.handle_decision_settle({"id": saved["id"], "replaces": [saved["may_replace"][0]["id"]]})
    assert [d["typed"] for d in standing(studio)] == [True]             # the artist said yes to its words


def test_the_question_survives_a_restart(two):
    from synapse.memory.store import SynapseMemory
    two.bridge._synapse = SynapseMemory(str(two.folder))
    assert all(d["unsettled"] for d in standing(two))


# -- found by a fresh reader ------------------------------------------------------------------

def gives(p, monkeypatch):
    monkeypatch.setattr(decision_action, "NEARBY", "all")
    return str(decision_action.beside("make the hero metal match", standing(p)))


@pytest.mark.parametrize("line", ["floor roughness stays at 0.4", "floor"])
def test_the_older_ones_own_words_are_no_answer(studio, line):      # noqa: F811
    for said in ("robot roughness stays at 0.1", "floor roughness stays at 0.4", "the big guy's roughness is 0.6 from now on"):
        studio._send(said)
    assert waits(studio) == "decision_replaces"
    studio._send(line)
    assert "floor roughness stays at 0.4" in words(studio) and len(words(studio)) == 3


@pytest.mark.parametrize("answer,place", [("the second one", 1), ("first", 0)])
def test_a_place_in_words_is_an_answer(studio, answer, place):      # noqa: F811
    for said in ("floor roughness stays at 0.4", "robot roughness stays at 0.1", "the big guy's roughness is 0.6 from now on"):
        studio._send(said)
    ended = prompt_drive.talk(studio).waiting.options[place].lower()
    studio._send(answer)
    assert len(words(studio)) == 2 and ended not in words(studio)


def test_a_new_number_for_the_open_line_leaves_it_open(two, monkeypatch):
    two._send(NEW.replace("0.45", "0.6"))
    assert waits(two) == "decision_replaces"
    assert not any("0.45" in w for w in words(two))
    told = gives(two, monkeypatch)
    assert "0.3" not in told and "0.6" not in told
    two._send("yes")
    assert len(words(two)) == 1 and "0.6" in words(two)[0]


def test_a_new_number_for_the_older_line_asks_about_the_open_one(two, monkeypatch):
    two._send("from now on hero metal roughness is 0.6")
    assert OLD not in words(two) and len(words(two)) == 2
    assert waits(two) == "decision_replaces"
    told = gives(two, monkeypatch)
    assert "0.45" not in told and "0.6" not in told


def test_a_third_line_is_asked_against_both_that_are_open(studio, monkeypatch):     # noqa: F811
    for said in ("robot roughness stays at 0.1", "the bot goes to 0.45 from now on", "the big guy's shine is 0.6 from now on"):
        studio._send(said)
    assert len(prompt_drive.talk(studio).waiting.values["rows"]) == 2
    studio._send("all")
    assert len(words(studio)) == 1 and "0.6" in words(studio)[0]


def test_nothing_is_called_open_once_one_of_them_is_taken_back(two):
    before = len(two.said)
    two._send("forget that decision")
    assert len(words(two)) == 1
    assert "Left open" not in " ".join(two.said[before:])


def test_a_saved_decision_is_never_called_unsaved(studio, monkeypatch):      # noqa: F811
    studio._send(OLD)
    from synapse.memory import decision_links
    monkeypatch.setattr(decision_links, "unsettled", lambda *a: 1 / 0)
    studio._send(NEW)
    assert "was not saved" not in " ".join(map(str, studio.said))


@pytest.mark.parametrize("old,new,then", [
    ("hero metal roughness stays at 0.3", "the hero metal's corner bracket is locked at roughness 0.6", "both"),      # a part of it
    ("hero metal roughness stays at 0.3", "hero metal roughness stays at 0.6 for turntables", "both"),                  # one case
    ("hero metal roughness never goes above 0.5", "hero metal roughness is 0.4 from now on", "both"),                # it keeps to the limit
    ("hero metal roughness never goes above 0.5", "hero metal roughness is 0.6 from now on", "ask"),
    ("hero metal roughness stays at 0.3", "hero metal roughness is 0.6 from now on", "one"),
    ("hero metal roughness stays at 0.3", "hero metal roughness on the armor kit is 0.6 from now on", "ask"),          # a word it doesn't know
    ("the key stays at 5.5", "a second key goes in at exposure 2 from now on", "both")])
def test_nothing_that_still_holds_is_ended_without_a_question(studio, old, new, then):      # noqa: F811
    """Up to here a line that guarded the same setting ended the older one, whatever else it said: 14 of 60 lines."""
    studio._send(old)
    studio._send(new)
    assert len(words(studio)) == (1 if then == "one" else 2), words(studio)
    assert (waits(studio) == "decision_replaces") is (then == "ask")


# -- found by the second fresh reader -----------------------------------------------------------

@pytest.mark.parametrize("old,new,then", [
    ("hero metal roughness stays at 0.3", "from now on hero metal roughness on the armor kit is 0.6, not the hero metal", "ask"),
    ("hero metal roughness stays at 0.3", "hero metal roughness on the armor kit is 0.6, not the whole hero metal", "both"),
    ("the key stays at 5.5", "with the gobo the key stays at 3, not the usual key", "both"),
    ("the key stays at 5.5", "key 2 stays at 3", "both"),
    ("the lens stays at 50mm", "the b cam lens stays at 85mm", "both"),
    ("the second key stays at 3", "the second key stays at 2", "one"),          # the same words, about a part or another one too
    ("in sh010 the key stays at 3", "in sh020 the key stays at 5", "both")])
def test_the_thing_named_again_or_by_a_number_ends_nothing(studio, old, new, then):      # noqa: F811
    studio._send(old)
    studio._send(new)
    assert len(words(studio)) == (1 if then == "one" else 2), words(studio)
    assert (waits(studio) == "decision_replaces") is (then == "ask")


@pytest.mark.parametrize("line", ["from now on the key drops 2 stops", "key loses 2 from now on", "pull 2 out of the key from now on", "the key is another 2 up now",
                                  "the key is 2 over now", "raise the key by 2 from now on"])
def test_an_amount_is_never_the_value_that_is_guarded(studio, line):      # noqa: F811
    guard = {"node": "/stage/key", "parm": "exposure", "value": 5.5}
    assert value_for(line, "the key stays at 5.5", [guard]) == []
    studio._send("the key stays at 5.5")
    saved = studio.bridge.handle_memory_decide({"decision": line, "reasoning": "", "source": "user"})
    assert not saved.get("guards") and any("5.5" in w for w in words(studio))
    if saved.get("may_replace"):
        studio.bridge.handle_decision_settle({"id": saved["id"], "replaces": [saved["may_replace"][0]["id"]]})
    assert not any(g.get("value") == 2 for d in standing(studio) for g in d["guards"])


@pytest.mark.parametrize("line", ["the key drops to 2 from now on", "the key is 2 now", "lower the key to 2 from now on", "from now on the key goes down to 2"])
def test_where_it_goes_to_is_a_value(line):
    guard = {"node": "/stage/key", "parm": "exposure", "value": 5.5}
    assert value_for(line, "the key stays at 5.5", [guard]) == [{**guard, "value": 2.0}]


def test_whatever_the_model_looks_up_says_that_it_is_open(two):
    look = two.bridge
    for told in (look.handle_memory_recall({"query": "what was agreed for the reflective material"}), look.handle_memory_recall({"query": "hero metal roughness"}),
                 look.handle_memory_search({"query": "roughness"}), look.handle_memory_search({"query": "shine"}),
                 look.handle_memory_context({}), look.handle_memory_context({"format": "markdown"})):
        text = str(told).lower()
        assert "not settled" in text and "0.3" in text and "0.45" in text, told
    two._send("yes")
    for told in (look.handle_memory_recall({"query": "hero metal roughness"}), look.handle_memory_search({"query": "shine"}), look.handle_memory_context({})):
        assert "not settled" not in str(told).lower()


def test_a_look_at_the_decisions_leaves_the_question_waiting(two):
    before = prompt_drive.before_a_line(two)
    assert decision_action.take(two, "what did we decide about the metal?")
    prompt_drive.after_a_line(two, "what did we decide about the metal?", before, None, False)
    assert waits(two) == "decision_replaces" and "Left open" not in two.said[-1]
    two._send("yes")
    assert words(two) == [NEW]


@pytest.mark.parametrize("line", ["ok", "ok thanks", "k", "go", "continue"])
def test_an_ok_is_no_yes(two, line):
    two._send(line)
    assert len(words(two)) == 2 and all(d["unsettled"] for d in standing(two))


@pytest.mark.parametrize("line", ["yes", "yep", "yes please", "yeah it does", "sure"])
def test_a_yes_is_one(two, line):
    two._send(line)
    assert words(two) == [NEW]


@pytest.mark.parametrize("line", ["the key stays at exposure 5.5, client pushed it 1 stop yesterday", "keep the key at exposure 5.5, we lost 1 day on this",
                                  "the key stays at exposure 5.5 after 3 more rounds of notes"])
def test_an_amount_in_the_reason_leaves_the_value_guarded(line):
    from synapse.prompts.decision_same import by_amount
    assert 5.5 not in by_amount(line) and by_amount(line)


def test_a_pasted_row_of_separators_is_read_at_once():
    import time
    from synapse.panel.decision_action import _SOME_OF
    start = time.perf_counter()
    assert not _SOME_OF.fullmatch("1" + ", " * 2000 + "x")
    assert time.perf_counter() - start < 2
    assert [m and m.group(0) for m in map(_SOME_OF.fullmatch, ("1 and 3", "1, and 2", "no. 2", "1 , , 2"))] == ["1 and 3", "1, and 2", "no. 2", "1 , , 2"]


# -- which of several, in other words than its number -----------------------------------------

OTHER = "the hero metal has a 0.6 rough finish for good"


@pytest.fixture
def three(studio):      # noqa: F811
    studio._send(OLD)
    studio._send(OTHER)
    studio._send("no")          # both hold
    studio._send(NEW)
    assert waits(studio) == "decision_replaces" and "2. " in studio.said[-1]
    return studio


@pytest.mark.parametrize("line", ["2", "use option 2", "take the second one", "the last one", "number 2 please"])
def test_the_one_that_is_picked_is_the_one_that_ends(three, line):
    picked = prompt_drive.talk(three).waiting.values["rows"][1]["decision"].lower()
    three._send(line)
    assert len(words(three)) == 2 and picked not in words(three) and NEW in words(three) and waits(three) is None


@pytest.mark.parametrize("line", [OLD, OTHER, "go with 2"])
def test_an_answer_that_could_mean_something_else_ends_nothing(three, line):
    """An older decision's own words, typed again, can say that it holds."""
    three._send(line)
    assert waits(three) == "decision_replaces" and "2. " in three.said[-1]      # the whole question again
    three._send("yes")
    assert len(words(three)) == 3


def test_an_open_question_stays_open_when_the_new_one_is_saved_again_with_a_setting(studio):       # noqa: F811
    """A decision saved once more, to guard a setting, is found through its first record."""
    memory, lamp = studio.bridge._synapse, "the witness lamp stays at 5.5"
    first = memory.decision(lamp, "", source="user")
    memory.decision("the witness lamp is 4 now", "", source="user", tags=["decision", "may_replace:" + first.id])
    memory.decision(lamp, "", source="user", replaces=first.id)
    assert set(words(studio)) == {lamp, "the witness lamp is 4 now"} and all(d.get("unsettled") for d in standing(studio))


def test_two_numbers_and_an_or_give_no_guard():
    guard = {"node": "/stage/mats/robot", "parm": "specular_roughness", "value": 0.1}
    assert value_for("the bot is 0.1 or 0.5 now", STANDING["robot"], [guard]) == []


def test_the_digit_of_a_name_moves_no_guard():
    guard = {"node": "/stage/light1", "parm": "exposure", "value": 2.0}
    assert value_for("light1 goes to -3 now", "light1 exposure stays at 2", [guard]) in ([], [{**guard, "value": -3.0}])


def test_a_number_tells_two_lights_apart_only_where_the_words_say_it():
    one, two = ({"node": "/stage/key%d" % n, "parm": "exposure", "value": 3} for n in (1, 2))
    assert not meant(Said("", "key2 exposure stays at 5", (two,)), [Said("a", "key1 exposure stays at 3", (one,))])
    # the light was swapped for another one
    assert meant(Said("", "the key exposure stays at 5", (two,)), [Said("a", "the key exposure stays at 3", (one,))]) == ["a"]
