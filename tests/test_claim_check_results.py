"""claim_check against what the calls returned (5.105.7).

Two answers from the 5.105.6 seat run (2026-12-09), with the replies the
5.105.7 handlers give for the same calls (tuple_values on a one-component
set_parm, handlers._noop_annotate).
"""
from __future__ import annotations

import json

from synapse.panel import claim_check as C


def _use(i, name, **inp):
    return {"type": "tool_use", "id": "c%d" % i, "name": name, "input": inp}


def _res(i, payload, is_error=False):
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return {"type": "tool_result", "tool_use_id": "c%d" % i, "content": text,
            "is_error": is_error}


def _turn(calls_and_results, answer):
    msgs = [{"role": "user", "content": "Insert a camera, aspect ratio 2.39"}]
    for use, res in calls_and_results:
        msgs.append({"role": "assistant", "content": [use]})
        msgs.append({"role": "user", "content": [res]})
    msgs.append({"role": "assistant", "content": [{"type": "text", "text": answer}]})
    return msgs, answer


def _aspect(y):
    return {"node": "/stage/shot_cam", "parm": "aspectratiox", "observed": 2.39,
            "mismatch": False,
            "tuple_values": [{"parm": "aspectratiox", "tuple": "aspectratio",
                              "value": [2.39, y], "note": "aspectratio is now (2.39, %g)" % y}]}


ANSWER_239 = ("Camera LOP `shot_cam` is now inserted between `env_dome_light` and `OUTPUT`.\n\n"
              "The camera is set up for a 2x anamorphic look: focal length 50mm, aspect ratio "
              "2.39, horizontal aperture 43.9mm.")


def test_claims_239_when_the_tuple_reads_239_9():
    msgs, text = _turn([(_use(1, "houdini_set_parm", node="/stage/shot_cam",
                              parm="aspectratiox", value=2.39), _res(1, _aspect(9.0)))], ANSWER_239)
    findings = C.reply_findings(text, msgs)
    assert findings["tuples"] == ["the reply says aspectratio is 2.39, but it reads (2.39, 9)"]
    note = C.reply_note(text, msgs)
    assert "aspectratio is 2.39, but it reads (2.39, 9)" in note


def test_the_same_claim_is_quiet_when_the_tuple_reads_239_1():
    msgs, text = _turn([(_use(1, "houdini_set_parm"), _res(1, _aspect(1.0)))], ANSWER_239)
    assert C.reply_findings(text, msgs) == {}


def test_a_ratio_claim_is_checked_against_both_components():
    answer = "Done. The camera is now correctly configured for a 2.39:1 aspect ratio."
    msgs, text = _turn([(_use(1, "houdini_set_parm"), _res(1, _aspect(9.0)))], answer)
    assert "2.39:1" in C.reply_findings(text, msgs)["tuples"][0]
    msgs, text = _turn([(_use(1, "houdini_set_parm"), _res(1, _aspect(1.0)))], answer)
    assert C.reply_findings(text, msgs) == {}


def test_the_latest_read_back_wins():
    msgs, text = _turn([(_use(1, "houdini_set_parm"), _res(1, _aspect(9.0))),
                        (_use(2, "houdini_set_parm"), _res(2, _aspect(1.0)))], ANSWER_239)
    assert C.reply_findings(text, msgs) == {}


def test_claims_done_after_an_error():
    err = ("failed: Couldn't find parameter 'pathtracing_samplecount' on /stage/karma_xpu")
    msgs, text = _turn([(_use(1, "houdini_set_parm", node="/stage/karma_xpu"), _res(1, err, True))],
                       "Done. I've set path traced samples on /stage/karma_xpu to 128.")
    findings = C.reply_findings(text, msgs)
    assert findings["done_after_error"] == ["houdini_set_parm"]
    assert "last change in this request (houdini_set_parm) failed" in C.reply_note(text, msgs)


def test_done_after_a_later_success_is_quiet():
    err = "failed: Couldn't find parameter 'samplecount' on /stage/karma_xpu"
    msgs, text = _turn([(_use(1, "houdini_set_parm"), _res(1, err, True)),
                        (_use(2, "houdini_set_parm"), _res(2, {"node": "/stage/karma_xpu",
                                                              "parm": "pathtracedsamples",
                                                              "observed": 128}))],
                       "Done. I've set pathtracedsamples to 128.")
    assert C.reply_findings(text, msgs) == {}


def test_a_reply_that_says_it_failed_is_quiet():
    err = "failed: Couldn't find parameter 'bypass' on /stage/ground"
    msgs, text = _turn([(_use(1, "houdini_set_parm"), _res(1, err, True))],
                       "Done looking: I couldn't set bypass, it is a node flag.")
    assert C.reply_findings(text, msgs) == {}


def test_a_read_after_the_failed_change_does_not_hide_it():
    err = "failed: Hit a snag processing that request: Node is locked"
    msgs, text = _turn([(_use(1, "houdini_connect_nodes"), _res(1, err, True)),
                        (_use(2, "synapse_inspect_node"), _res(2, {"name": "a"}))],
                       "All set, the nodes are wired up.")
    assert C.reply_findings(text, msgs)["done_after_error"] == ["houdini_connect_nodes"]


def test_only_the_current_request_counts():
    earlier = [{"role": "user", "content": "first"},
               {"role": "assistant", "content": [_use(9, "houdini_set_parm")]},
               {"role": "user", "content": [_res(9, "failed: x", True)]},
               {"role": "assistant", "content": [{"type": "text", "text": "It failed."}]}]
    msgs, text = _turn([(_use(1, "houdini_set_parm"), _res(1, {"observed": 1}))], "Done.")
    assert C.reply_findings(text, earlier + msgs) == {}


def test_the_old_unbacked_claim_still_reports():
    msgs, text = _turn([(_use(1, "synapse_inspect_node"), _res(1, {"name": "a"}))],
                       "Deleted the old nodes.")
    assert C.reply_findings(text, msgs)["unbacked"] == ["delete"]


def test_the_name_only_check_missed_both():
    """Why the results are read: unbacked_claims sees only tool names."""
    assert C.unbacked_claims(ANSWER_239, ["houdini_set_parm"]) == []
    assert C.unbacked_claims("Done. I've set path traced samples to 128.", []) == []


def test_a_short_tuple_name_is_not_found_inside_words():
    """'t' (translate) after a ty write: "didn't ... 1.2" is not a claim about t."""
    result = {"node": "/stage/cam", "parm": "ty", "observed": 1.2,
              "tuple_values": [{"parm": "ty", "tuple": "t", "value": [0.0, 1.2, 6.0]}]}
    msgs, text = _turn([(_use(1, "houdini_set_parm"), _res(1, result))],
                       "I didn't move it sideways; it is 1.2 units up.")
    assert C.reply_findings(text, msgs) == {}


def test_an_apostrophe_is_not_a_word_start():
    result = {"tuple_values": [{"parm": "sizex", "tuple": "size", "value": [2.0, 9.0]}]}
    msgs, text = _turn([(_use(1, "houdini_set_parm"), _res(1, result))],
                       "The grid's size 2 matches.")
    assert C.reply_findings(text, msgs)["tuples"]       # 'size' after a space is a claim
    msgs, text = _turn([(_use(1, "houdini_set_parm"), _res(1, result))],
                       "It's grid'size 2.")
    assert C.reply_findings(text, msgs) == {}
