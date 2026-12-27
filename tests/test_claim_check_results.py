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


def test_done_after_a_lost_reply_distinguishes_readback_from_a_failed_edit():
    from synapse.panel import capability_view as cv, turn_check
    target = {"node": "/stage/key", "parm": "tx"}
    action = (_use(1, "houdini_set_parm", **target, value=3),
              _res(1, {"outcome": "unknown_outcome", "error": "disconnected"}, is_error=True))
    read = (_use(2, "houdini_get_parm", **target), _res(2, dict(target, value=3.0, is_tuple=False)))
    msgs, answer = _turn([action, read], "Done. I moved the light.")
    record = turn_check.build_turn_check(msgs, [], {"outcome":"completed"}, answer)
    assert record["unbacked"] == {"done_after_unknown":["houdini_set_parm"]}
    line, tone, rows = cv.turn_row(record)
    assert tone == "warn" and "unconfirmed" in line and "Later read of /stage/key tx returned 3.0" in line
    assert "failed" not in line and "failed" not in C.reply_note(answer, msgs)
    assert "no confirmation" in C.reply_note(answer, msgs)
    assert not record["changed"] and not record["set"]
    failure = (_use(3, "houdini_set_parm", **target), _res(3, "refused", is_error=True))
    msgs, answer = _turn([action, read, failure], "Done.")
    assert C.reply_findings(answer, msgs) == {"done_after_error":["houdini_set_parm"]}


def test_later_read_requires_the_same_target_a_success_and_a_finite_scalar():
    from synapse.panel import capability_view as cv, turn_check
    target = {"node": "/stage/key", "parm": "tx"}
    lost = (_use(2, "houdini_set_parm", **target, value=3),
            _res(2, {"outcome":"unknown_outcome"}, is_error=True))
    payload = dict(target, is_tuple=False, value=3)
    read = (_use(1, "houdini_get_parm", **target), _res(1, payload))
    for wrong in ({"value": True}, {"value": float("nan")}, {"value": float("inf")},
                  {"value":"3"}, {"value":[3]}, {"is_tuple":True},
                  {"node":"/stage/fill"}, {"parm":"ty"}):
        msgs, text = _turn([read, lost, (_use(3,"houdini_get_parm", **target),
                                        _res(3,dict(payload, **wrong)))], "Checking.")
        record = turn_check.build_turn_check(msgs, [], {"outcome":"completed"}, text)
        assert "Later read" not in cv.turn_row(record)[0]
    for steps in ([read, lost], [lost, read, (_use(3,"houdini_set_parm", **target), _res(3, "refused", True))],
                  [lost, (_use(3,"houdini_get_parm", node="/stage/fill", parm="tx"), _res(3, payload))],
                  [lost, read, (_use(3,"houdini_get_parm", **target),
                                            _res(3,"unavailable", is_error=True))],
                  [lost, (_use(3,"houdini_set_parm", **target), _res(3, "refused", is_error=True)), read]):
        msgs, text = _turn(steps, "Checking.")
        record = turn_check.build_turn_check(msgs, [], {"outcome":"completed"}, text)
        assert "Later read" not in cv.turn_row(record)[0]


def test_lost_write_is_uncertain_and_preserves_the_transport_receipt():
    from synapse.core.tool_results import failure_detail
    from synapse.panel import capability_view as cv, turn_check

    err = RuntimeError("lost")
    assert failure_detail(err) == "lost"
    err.outcome_code = "transport.reply_lost"
    assert json.loads(failure_detail(err)) == {"error": "lost", "outcome": "unknown_outcome"}
    err.receipt = {"request_id": "fixture"}
    loss = failure_detail(err)
    assert json.loads(loss)["receipt"] == err.receipt
    del err.outcome_code
    err.outcome = {"outcome": "unknown_outcome"}
    assert failure_detail(err) == loss
    target = {"node": "/stage/key", "parm": "tx"}
    write = (_use(1, "houdini_set_parm", **target, value=3), _res(1, loss, True))
    messages, _ = _turn([write], "")
    original = json.dumps(messages)
    for outcome in ("completed", "stopped"):
        record = turn_check.build_turn_check(messages, [], {"outcome": outcome}, "")
        for readback in (None, {}):
            text, tone, rows = cv.turn_row(record, readback)
            assert tone == "warn" and text.startswith("Edit unconfirmed.")
            assert "failed" not in text and "not the reply's words" not in text and "no changes" not in text
            assert rows[0][0] == "/stage/key" and "unconfirmed" in rows[0][1]
            assert ("Stopped by you" in text) == (outcome == "stopped")
    assert json.dumps(messages) == original


def test_lost_read_refusal_and_confirmed_write_keep_distinct_receipts():
    from synapse.panel import capability_view as cv, turn_check

    target = {"node": "/stage/key", "parm": "tx"}
    read = (_use(1, "houdini_get_parm", **target), _res(1, {"outcome": "unknown_outcome"}, True))
    refused = (_use(2, "houdini_set_parm", **target), _res(2, "refused", True))
    success = (_use(3, "houdini_set_parm", **target, value=3),
               _res(3, dict(target, value=3, observed=3, mismatch=False)))
    for pair, state in ((read, "unchanged"), (refused, "failed"), (success, "changed")):
        messages, answer = _turn([pair], "Done.")
        record = turn_check.build_turn_check(messages, [], {"outcome": "completed"}, answer)
        text, tone, rows = cv.turn_row(record, {})
        assert record["state"] == state and "unconfirmed" not in text
        if state == "changed":
            assert record["changed"] == ["/stage/key"] and not record["failed"] and tone == "ok"
        else:
            assert not record["changed"] and "failed" in text and tone == "warn"


def test_uncertain_create_has_no_false_negative_or_false_confirmation():
    from synapse.panel import capability_view as cv, turn_check

    for answer in ("Done. I created the node.", "I added a node."):
        use = _use(1, "houdini_create_node", parent="/stage", name_hint="lighting")
        result = _res(1, {"outcome": "unknown_outcome", "error": "disconnected"}, True)
        msgs, text = _turn([(use, result)], answer)
        note = C.reply_note(text, msgs)
        record = turn_check.build_turn_check(msgs, [], {"outcome": "completed"}, text)
        line, tone, rows = cv.turn_row(record, {})
        assert tone == "warn" and "Edit unconfirmed" in line
        assert "did that" not in note and "no call did" not in line
        assert "not confirmed" in note and "created" in note
        assert "failed" not in note and "failed" not in line
        assert not record["made"] and not record["changed"]


def test_uncertain_create_does_not_silence_an_unrelated_delete_claim():
    from synapse.panel import capability_view as cv, turn_check

    use = _use(1, "houdini_create_node", parent="/stage")
    msgs, text = _turn([(use, _res(1, {"outcome": "unknown_outcome"}, True))],
                       "I created a node. I deleted the camera.")
    findings = C.reply_findings(text, msgs)
    assert findings["unbacked"] == ["delete"]
    assert findings["uncertain_actions"] == ["create"]
    note = C.reply_note(text, msgs)
    assert "created" in note and "not confirmed" in note and "deleted" in note
    line, tone, _ = cv.turn_row(turn_check.build_turn_check(msgs, [], {}, text), {})
    assert tone == "warn" and "unconfirmed" in line and "no call did" in line


def test_uncertainty_never_turns_a_lost_read_into_an_attempted_create():
    use = _use(1, "houdini_get_parm", node="/stage/key", parm="tx")
    msgs, text = _turn([(use, _res(1, {"outcome": "unknown_outcome"}, True))],
                       "I created a node.")
    assert C.reply_findings(text, msgs) == {"unbacked": ["create"]}


def test_uncertainty_cannot_leak_across_artist_requests():
    lost, _ = _turn([(_use(1, "houdini_create_node"), _res(1, {"outcome": "unknown_outcome"}, True))],
                    "I created a node.")
    msgs, text = _turn([], "I created another node.")
    assert C.reply_findings(text, lost + msgs) == {"unbacked": ["create"]}
    msgs, text = _turn([(_use(1, "houdini_create_node"), _res(1, {"node": "/stage/a"}))],
                       "I created a node.")
    assert C.reply_findings(text, lost + msgs) == {}


def test_lost_gateway_mutations_use_the_attempted_tool_in_both_receipts():
    from synapse.panel import capability_view as cv, turn_check

    for action, verb, name in [("create", "created", "houdini_create_node"),
                               ("connect", "connected", "houdini_connect_nodes")]:
        for args in ({"node": "/stage/key"}, '{"node":"/stage/key"}'):
            use = _use(1, "synapse_call_tool")
            use["input"] = {"name": name, "args": args}
            msgs, text = _turn([(use, _res(1, {"outcome": "unknown_outcome"}, True))],
                               "Done. I %s the node." % verb)
            fields = C.reply_findings(text, msgs)
            assert fields == {"uncertain_actions": [action], "done_after_unknown": [name]}
            assert "did that" not in C.reply_note(text, msgs)
            record = turn_check.build_turn_check(msgs, [], {}, text)
            line, tone, _ = cv.turn_row(record)
            assert "unconfirmed" in line and "no call did" not in line and tone == "warn"


def test_lost_gateway_reads_and_invalid_wrappers_do_not_count_as_edits():
    for inner, args in [("houdini_get_parm", {}), ("synapse_call_tool", {}),
                        ("synapse_find_tool", {}), ("houdini_create_node", "malformed"),
                        ("", {}), (None, {})]:
        use = _use(1, "synapse_call_tool")
        use["input"] = {"name": inner, "args": args}
        msgs, text = _turn([(use, _res(1, {"outcome": "unknown_outcome"}, True))], "Done.")
        assert C.reply_findings(text, msgs) == {}


def test_denied_gateway_is_not_promoted_to_an_uncertain_edit():
    use = _use(1, "synapse_call_tool")
    use["input"] = {"name": "houdini_create_node", "args": {}}
    msgs, text = _turn([(use, _res(1, {"error": "refused"}, True))], "Done. I created it.")
    findings = C.reply_findings(text, msgs)
    assert findings["unbacked"] == ["create"]
    assert not findings.get("uncertain_actions") and not findings.get("done_after_unknown")


def test_stopped_retry_preserves_unconfirmed_write_and_genuine_refusals():
    from synapse.panel import turn_check, capability_view as cv
    target = {"node": "/stage/key", "parm": "tx"}
    move = (_use(1, "houdini_set_parm", **target),
            _res(1, {"outcome": "unknown_outcome"}, True))
    blocked = (_use(2, "houdini_set_parm", **target),
               _res(2, {"outcome": "retry_blocked", "dispatched": "no",
                        "reason": "unconfirmed_solaris_translation"}, True))
    for calls in ([move, blocked], [blocked]):
        msgs, text = _turn(calls, "Done. I moved the key.")
        record = turn_check.build_turn_check(msgs, [], {}, text)
        line, tone, rows = cv.turn_row(record, {})
        assert "Retry blocked" in line and "failed" not in line and "no changes" not in line
        assert "not the reply's words" not in line
        assert tone == "warn" and "failed" not in C.reply_note(text, msgs)
        assert record.get("retry_blocked") is True and not record["changed"]
        if len(calls) == 2:
            assert "Edit unconfirmed" in line and len(record["failed"]) == 1
            assert record["unbacked"]["done_after_unknown"] == ["houdini_set_parm"]
    refusal = (_use(3, "houdini_set_parm", **target), _res(3, "refused", True))
    msgs, text = _turn([move, blocked, refusal], "Done.")
    assert "failed" in C.reply_note(text, msgs)
    assert C.reply_findings(text, msgs)["done_after_error"] == ["houdini_set_parm"]


def test_an_ordinary_error_cannot_be_called_a_blocked_retry():
    for payload in ({"outcome": "retry_blocked"}, {"outcome": "retry_blocked", "dispatched": "yes"},
                    {"outcome": "retry_blocked", "dispatched": "no", "reason": "other"}):
        msgs, text = _turn([(_use(1, "houdini_set_parm"), _res(1, payload, True))], "Done.")
        assert C.reply_findings(text, msgs) == {"done_after_error": ["houdini_set_parm"]}


def test_a_create_through_the_gateway_backs_the_claim():
    """The gateway call is stored under its own name; the tool it ran is the
    one that counts. A successful create read as "no tool call did that"."""
    for inner, expected in (("houdini_create_node", {}),
                            ("houdini_get_parm", {"unbacked": ["create"]})):
        use = _use(1, "synapse_call_tool")
        use["input"] = {"name": inner, "args": {"node": "/obj"}}
        msgs, text = _turn([(use, _res(1, {"node": "/obj/sphere1"}))], "I created a sphere.")
        assert C.reply_findings(text, msgs) == expected


# -- one part of a tuple, named beside it ------------------------------------

def _size(answer, value=(1, 3, 4)):
    back = {"node": "/obj/geo1/BASE", "parm": "sizez", "observed": 4,
            "tuple_values": [{"parm": "sizez", "tuple": "size", "value": list(value), "note": ""}]}
    msgs, text = _turn([(_use(1, "houdini_set_parm", node="/obj/geo1/BASE", parm="sizez", value=4), _res(1, back))], answer)
    return C.reply_findings(text, msgs).get("tuples")


def test_a_part_named_before_the_tuple_or_after_the_number_is_that_part():
    for answer in ("Done. I've set the Z size of BASE to 4.", "I set the z-size to 4.", "The Z axis size is 4 now.",
                   "I set the size to 4 in z.", "The size is now 4 units along the Z axis.",
                   "Done. I've set the Z size of BASE to 4.\n\nThe box now has dimensions (1, 3, 4)."):
        assert _size(answer) is None, answer


def test_the_wrong_part_or_no_part_at_all_is_still_told():
    for answer in ("I set the X size of BASE to 4.", "I set the size to 4 in y.", "The size is now 4.",
                   "The size is now 4. The box sits in z."):
        assert _size(answer) == ["the reply says size is 4, but it reads (1, 3, 4)"], answer
