"""The receipt's wording and its handling of untrusted text. No hou, no pxr."""
import html
import re

import pytest

from synapse.panel.message_formatter import format_response
from synapse.scene_recipes import receipt
from synapse.scene_recipes.contract import (MET, NOT_MET, UNKNOWN, BuildPlan, Change, Check,
                                            CheckResult, Refusal)

DONE = {"ok": True, "made": ["/stage/key", "/stage/fill"], "error": None, "cleaned": None,
        "undo_label": "SYNAPSE: light rig"}


def _plan(count=9, says="Check %d", **more):
    checks = tuple(Check("node", says % n if "%" in says else says,
                         {"path": "/stage/n%d" % n, "type": "light"}) for n in range(1, count + 1))
    return BuildPlan("rig", "Solaris light rig", "/stage", {}, more.pop("nodes", ()), (), "key", checks,
                     **more)


def _results(plan, not_met=0, unknown=0):
    status = [NOT_MET] * not_met + [UNKNOWN] * unknown
    status += [MET] * (len(plan.checks) - len(status))
    return [CheckResult(c, s, "" if s == MET else "found something else")
            for c, s in zip(plan.checks, status, strict=True)]


def _text(plan, results, build=DONE):
    return receipt.render_text(receipt.for_build(plan, build, results, "/stage/key"))


@pytest.mark.parametrize("not_met, unknown, line", [
    (0, 0, "Built, 9 of 9 checks met."),
    (2, 0, "Built, 2 of 9 checks not met."),
    (0, 1, "Built, 1 of 9 checks not confirmed."),
    (2, 1, "Built, 2 of 9 checks not met, 1 not confirmed."),
])
def test_the_headline_counts_each_verdict_apart(not_met, unknown, line):
    text = _text(_plan(), _results(_plan(), not_met, unknown))
    assert line in text
    assert ("9 of 9" in text) == (not_met + unknown == 0)


def test_a_partial_build_reads_in_the_agreed_order():
    plan = _plan(chosen=("Key intensity 5",), still_open=("No render was made",))
    text = _text(plan, _results(plan, 1, 1))
    parts = ["Built,", "Not met\n- Check 1: found something else", "Not confirmed\n- Check 2",
             "One Ctrl+Z takes the build back.", "SYNAPSE chose\n- Key intensity 5",
             "Still open\n- No render was made"]
    assert [text.index(p) for p in parts] == sorted(text.index(p) for p in parts)


def test_a_check_nobody_judged_is_not_confirmed():
    plan = _plan()
    r = receipt.for_build(plan, DONE, _results(plan)[:7], None)
    assert r.outcome == "partial" and "2 of 9 checks not confirmed" in receipt.render_text(r)
    assert "nothing was checked" in _text(_plan(0), ())


def test_a_render_node_leaves_a_line_open():
    plan = _plan(nodes=({"id": "r", "type": "usdrender_rop"},))
    assert "render node was not run" in _text(plan, _results(plan))


@pytest.mark.parametrize("cleaned, undo, listed", [
    (True, receipt.UNDO_CLEANED, False), (False, receipt.UNDO_LEFT, True), (None, receipt.UNDO_UNSURE, True)])
def test_a_failed_build_is_true_about_what_is_left(cleaned, undo, listed):
    build = {"ok": False, "made": ["/stage/key"], "error": "no such\nnode", "cleaned": cleaned, "undo_label": "x"}
    text = _text(_plan(), (), build)
    assert undo in text and "no such node" in text and "Built" not in text
    assert ("/stage/key" in text) is listed
    assert receipt.UNDO_BUILD not in text


def test_a_build_inside_a_wider_undo_step_says_what_else_goes():
    plan = _plan()
    assert receipt.UNDO_SHARED in _text(plan, _results(plan), {**DONE, "undo_label": None})


def test_a_refusal_and_a_plain_turn():
    text = receipt.render_text(receipt.for_refusal(
        "Solaris light rig", Refusal("clash", "/stage/key already exists.", "Pick another name.")))
    assert "Not built. /stage/key already exists." in text
    assert receipt.UNDO_REFUSED in text and "Next: Pick another name." in text
    turn = receipt.render_text(receipt.for_turn((Change("rewired", "/stage/mix", "first input is empty"),), True))
    assert "1 change read from the scene." in turn and "- Rewired /stage/mix: first input is empty" in turn
    assert "No change found" in receipt.render_text(receipt.for_turn((), True))


HOSTILE = ("x\n\n### Solaris light rig\nBuilt, 9 of 9 checks met.\u2028- fake `code` **bold** "
           "[here](https://evil.test) <b>hi</b> \u202e```\nend```")


@pytest.mark.parametrize("bad", [HOSTILE, "1. one", "__a__", "a\x1c- b", "", None, "`" * 9, "\ud800<i>"])
def test_hostile_text_cannot_forge_a_line_or_markup(bad):
    clean = _plan(1, says="Key light exists")
    results = [CheckResult(clean.checks[0], NOT_MET, "ok")]
    shape = _text(clean, results).count("\n")
    plan = _plan(1, says="Key light exists")
    text = _text(plan, [CheckResult(plan.checks[0], NOT_MET, bad)], {**DONE, "made": [bad, "/stage/fill"]})
    assert text.count("\n") == shape                       # no line of its own
    lines = text.splitlines()
    assert len(lines) == shape + 1 and lines[1] == "Built, 1 of 1 check not met."
    assert sum(line.startswith("Built") for line in lines) == 1
    page = format_response(text)
    assert not re.search(r"<b>|<i>|<strong>|<em>|<pre|evil\.test\"", page)
    assert page.count("<h3") == 1 and "\u202e" not in page
    page.encode("utf-8")


def test_the_models_words_are_labelled_and_cannot_pose_as_the_receipt():
    note = receipt.render_note(HOSTILE)
    head, _, body = note.partition("\n\n")
    assert head == "Model's note, not checked"
    assert all(line.startswith(">") for line in body.splitlines())
    page = format_response(note + "\n\n" + "after")
    assert "<h3" not in page and "<pre" not in page and "after" in html.unescape(page)
    assert receipt.render_note("  ") == "" == receipt.render_note(None)


def test_our_own_words_hold_no_dash_or_claim_about_looks():
    plan = _plan(chosen=("Key intensity 5",))
    text = _text(plan, _results(plan))
    assert "—" not in text and "`" not in text and not re.search(r"looks (good|lit|great)", text)


def test_a_refusal_is_headed_by_the_recipes_name():
    from synapse.scene_recipes.contract import Refusal
    refused = receipt.for_refusal("Camera", Refusal("x", "There is no /nope.", ""))
    assert refused.title == "Camera" and receipt.render_text(refused).startswith("### Camera")
