"""A missed ``parms`` call no row can pin down still warns, once, at call level.

Review S3 addendum (2026-12-13): a ``parms`` call the handler called a miss,
whose receipt has no per-element verdicts (a stored chat from before the
read-back named its elements) and two or more token/index pairs left open,
kept no verdict on any row, so the turn record had no warning at all. It now
adds one call-level entry to ``landed_differently`` naming the open parms as
"one of", without saying any one of them missed.
"""
from synapse.panel import capability_view as cv
from test_parm_readback_elements import (_light, _record, _scatter,
                                         _without_elements, _write)


def _two_open_pairs(lands=2):
    return _without_elements(
        _write([("lighttype", _light(), "UsdLuxSphereLight"),
                ("generateby", _scatter(lands=lands), "countperprimitive")]))


def test_old_receipt_two_open_pairs_warns_once_naming_both():
    record = _record(_two_open_pairs())
    assert record["landed_differently"] == [{
        "node": "/obj/geo1", "parm": "lighttype or generateby",
        "asked": ["UsdLuxSphereLight", "countperprimitive"], "landed": [5, 2],
        "one_of": True}]
    # Neither row is marked: the call missed, not necessarily either parm.
    assert all("as_asked" not in e for e in record["set"])


def test_the_receipt_row_says_a_value_landed_differently():
    text, tone, rows = cv.turn_row(_record(_two_open_pairs()))
    assert "1 value landed differently" in text and tone == "warn"
    assert any("lighttype or generateby asked" in words for _p, words in rows)


def test_a_landed_call_adds_no_call_level_entry():
    record = _record(_two_open_pairs(lands=None))
    assert record["landed_differently"] == []


def test_a_receipt_with_elements_names_the_parm_instead():
    result = _write([("lighttype", _light(), "UsdLuxSphereLight"),
                     ("generateby", _scatter(lands=2), "countperprimitive")])
    record = _record(result)
    assert [e["parm"] for e in record["landed_differently"]] == ["generateby"]
    assert not any(e.get("one_of") for e in record["landed_differently"])
