"""The receipt read-back of a ``parms`` write names which element missed.

A ``parms`` result carries one verdict (``mismatch``) for the whole call. The
handler decides it per element (parm_authored._readback's ``match`` list,
where a menu token read back as its index is compared against the menu), but
the panel row used to see only the call verdict. A token asked and an index
read back can only be judged by the menu, so the row guessed: 3d37e095 marks a
lone open token/index pair as the miss and leaves two or more without a
verdict (review S3 of e181c779 and its addendum).

The read-back now carries ``elements``: one ``{"parm", "asked", "observed",
"match"}`` per component written, in the order of ``authored.wrote``. The row
(turn_check._set_entries) takes its verdict from there. A receipt stored
before the list existed keeps the 3d37e095 behaviour.

Values are neutral stand-ins that copy the 22.0.400 probe tables in
test_parm_menu_readback.
"""
import copy
import json

import pytest

from synapse.panel import turn_check as T
from synapse.server.parm_authored import author_parm_write
from test_parm_menu_readback import (LIGHT_LABELS, LIGHT_TOKENS,
                                     SCATTER_LABELS, SCATTER_TOKENS, _MenuParm)
from test_parm_write_receipt import _Parm

SPHERE = LIGHT_TOKENS.index("UsdLuxSphereLight")          # 5
PER_PRIM = SCATTER_TOKENS.index("countperprimitive")      # 1


class _StuckIntParm(_Parm):
    """A non-menu int parm that keeps its value whatever is set."""

    def set(self, value, follow_parm_reference=True):
        self.writes.append(value)


def _light(lands=None):
    return _MenuParm(LIGHT_TOKENS, LIGHT_LABELS, value=3, name="lighttype",
                     lands=lands)


def _scatter(lands=None):
    return _MenuParm(SCATTER_TOKENS, SCATTER_LABELS, value=0, name="generateby",
                     lands=lands)


def _write(named):
    """A handler-shaped ``parms`` result: ``named`` is [(key, parm, value)]."""
    out = author_parm_write([p for _k, p, _v in named], [v for _k, _p, v in named])
    result = {"node": "/obj/geo1", "parm": [k for k, _p, _v in named],
              "parms": {k: v for k, _p, v in named}, **out}
    return json.loads(json.dumps(result))     # as the tool_result carries it


def _verdicts(result):
    return {e["parm"]: e.get("as_asked") for e in T._set_entries({}, result)}


def _without_elements(result):
    old = copy.deepcopy(result)
    old["receipt"]["readback"].pop("elements", None)
    return old


# -- the handler's read-back --------------------------------------------------

def test_readback_lists_one_element_per_component_with_its_match():
    result = _write([("lighttype", _light(lands=2), "UsdLuxSphereLight"),
                     ("intensity", _Parm(value=1.0, name="intensity"), 2.0)])
    elements = result["receipt"]["readback"]["elements"]
    assert elements == [
        {"parm": "/obj/geo1/lighttype", "asked": "UsdLuxSphereLight",
         "observed": 2, "match": False},
        {"parm": "/obj/geo1/intensity", "asked": 2.0, "observed": 2.0,
         "match": True},
    ]
    assert result["mismatch"] is True
    # Aligned with authored.wrote, which the row splits along.
    assert [e["parm"] for e in elements] == result["authored"]["wrote"]


def test_readback_state_is_the_conjunction_of_the_elements():
    result = _write([("lighttype", _light(), "UsdLuxSphereLight"),
                     ("generateby", _scatter(), "countperprimitive")])
    readback = result["receipt"]["readback"]
    assert [e["match"] for e in readback["elements"]] == [True, True]
    assert readback["state"] == "match"


# -- the row prefers the per-element list -------------------------------------

def test_one_menu_miss_among_equal_parms():
    result = _write([("lighttype", _light(lands=2), "UsdLuxSphereLight"),
                     ("intensity", _Parm(value=1.0, name="intensity"), 2.0)])
    assert _verdicts(result) == {"lighttype": False, "intensity": True}


def test_two_open_pairs_one_missed_one_landed():
    result = _write([("lighttype", _light(), "UsdLuxSphereLight"),
                     ("generateby", _scatter(lands=2), "countperprimitive")])
    assert result["observed"] == [SPHERE, 2]
    assert _verdicts(result) == {"lighttype": True, "generateby": False}


def test_two_open_pairs_both_missed():
    result = _write([("lighttype", _light(lands=0), "UsdLuxSphereLight"),
                     ("generateby", _scatter(lands=2), "countperprimitive")])
    assert _verdicts(result) == {"lighttype": False, "generateby": False}


def test_all_landed():
    result = _write([("lighttype", _light(), "UsdLuxSphereLight"),
                     ("generateby", _scatter(), "countperprimitive"),
                     ("intensity", _Parm(value=1.0, name="intensity"), 2.0)])
    assert result["observed"] == [SPHERE, PER_PRIM, 2.0]
    assert _verdicts(result) == {"lighttype": True, "generateby": True,
                                 "intensity": True}


def test_non_menu_int_written_as_string_is_the_miss():
    # "10" against 3 is a str/int pair the row cannot judge by type alone; the
    # handler found no menu on the parm and called it a miss.
    result = _write([("count", _StuckIntParm(value=3, name="count"), "10"),
                     ("lighttype", _light(), "UsdLuxSphereLight")])
    assert _verdicts(result) == {"count": False, "lighttype": True}
    entry = [e for e in T._set_entries({}, result) if e["parm"] == "count"][0]
    assert entry["asked"] == "10" and entry["landed"] == 3


def test_tuple_parm_missed_when_any_component_missed():
    result = {"node": "/obj/geo1", "parms": {"t": [1.0, 2.0, 3.0], "lighttype": "point"},
              "observed": [1.0, 2.0, 0.0, 3], "mismatch": True,
              "authored": {"wrote": ["/obj/geo1/tx", "/obj/geo1/ty", "/obj/geo1/tz",
                                     "/obj/geo1/lighttype"]},
              "receipt": {"readback": {"state": "mismatch", "elements": [
                  {"parm": "/obj/geo1/tx", "asked": 1.0, "observed": 1.0, "match": True},
                  {"parm": "/obj/geo1/ty", "asked": 2.0, "observed": 2.0, "match": True},
                  {"parm": "/obj/geo1/tz", "asked": 3.0, "observed": 0.0, "match": False},
                  {"parm": "/obj/geo1/lighttype", "asked": "point", "observed": 3,
                   "match": True}]}}}
    assert _verdicts(result) == {"t": False, "lighttype": True}


def test_element_without_a_bool_match_has_no_verdict_from_the_list():
    result = _write([("lighttype", _light(), "UsdLuxSphereLight"),
                     ("generateby", _scatter(lands=2), "countperprimitive")])
    for element in result["receipt"]["readback"]["elements"]:
        element["match"] = None
    # No per-element answer: the 3d37e095 rule applies (two open pairs).
    assert _verdicts(result) == {"lighttype": None, "generateby": None}


# -- the single-parm form is unchanged ----------------------------------------

@pytest.mark.parametrize("lands, expected", [(None, True), (2, False)])
def test_single_form_unchanged(lands, expected):
    out = author_parm_write([_light(lands=lands)], ["UsdLuxSphereLight"])
    result = json.loads(json.dumps(
        {"node": "/obj/geo1", "parm": "lighttype", "value": "UsdLuxSphereLight",
         **out}))
    with_list = T._set_entries({}, result)
    without = T._set_entries({}, _without_elements(result))
    assert with_list == without
    assert with_list[0]["as_asked"] is expected


# -- older receipts: the 3d37e095 guess ---------------------------------------

def test_old_receipt_lone_open_pair_is_still_the_miss():
    result = _without_elements(
        _write([("lighttype", _light(lands=2), "UsdLuxSphereLight"),
                ("intensity", _Parm(value=1.0, name="intensity"), 2.0)]))
    assert _verdicts(result) == {"lighttype": False, "intensity": True}


def test_old_receipt_two_open_pairs_stay_without_a_verdict():
    result = _without_elements(
        _write([("lighttype", _light(), "UsdLuxSphereLight"),
                ("generateby", _scatter(lands=2), "countperprimitive")]))
    assert _verdicts(result) == {"lighttype": None, "generateby": None}


def test_result_with_no_receipt_at_all_keeps_todays_rows():
    result = {"node": "/stage/light1", "parms": {"lighttype": "distant", "intensity": 5.0},
              "observed": [2, 4.0], "mismatch": True,
              "authored": {"wrote": ["lighttype", "intensity"]}}
    assert _verdicts(result) == {"lighttype": None, "intensity": False}


def test_element_list_that_does_not_fit_wrote_is_ignored():
    result = _write([("lighttype", _light(), "UsdLuxSphereLight"),
                     ("generateby", _scatter(lands=2), "countperprimitive")])
    result["receipt"]["readback"]["elements"].pop()
    assert _verdicts(result) == {"lighttype": None, "generateby": None}


# -- the turn record keeps the call-level warning on a handler miss -----------

def _record(result, tool_input=None):
    use = {"type": "tool_use", "id": "c1", "name": "houdini_set_parm",
           "input": tool_input or {"node": result["node"], "parms": result["parms"]}}
    res = {"type": "tool_result", "tool_use_id": "c1",
           "content": json.dumps(result), "is_error": False}
    msgs = [{"role": "user", "content": "set the light"},
            {"role": "assistant", "content": [use]},
            {"role": "user", "content": [res]},
            {"role": "assistant", "content": [{"type": "text", "text": "Done."}]}]
    return T.build_turn_check(msgs, [], {"outcome": "completed", "cap": None}, "Done.")


_MISSED_CALLS = {
    "one menu miss among equal parms": lambda: _write(
        [("lighttype", _light(lands=2), "UsdLuxSphereLight"),
         ("intensity", _Parm(value=1.0, name="intensity"), 2.0)]),
    "two open pairs, one missed": lambda: _write(
        [("lighttype", _light(), "UsdLuxSphereLight"),
         ("generateby", _scatter(lands=2), "countperprimitive")]),
    "two open pairs, both missed": lambda: _write(
        [("lighttype", _light(lands=0), "UsdLuxSphereLight"),
         ("generateby", _scatter(lands=2), "countperprimitive")]),
    "non-menu int as string beside a menu pair": lambda: _write(
        [("count", _StuckIntParm(value=3, name="count"), "10"),
         ("lighttype", _light(), "UsdLuxSphereLight")]),
}


@pytest.mark.parametrize("case", sorted(_MISSED_CALLS))
def test_handler_miss_always_reaches_the_turn_record(case):
    result = _MISSED_CALLS[case]()
    assert result["mismatch"] is True
    rec = _record(result)
    assert rec["landed_differently"], case
    flagged = {e["parm"] for e in rec["landed_differently"]}
    missed = {k for k, v in _verdicts(result).items() if v is False}
    assert flagged == missed


def test_handler_landed_call_gives_no_warning():
    rec = _record(_write([("lighttype", _light(), "UsdLuxSphereLight"),
                          ("generateby", _scatter(), "countperprimitive")]))
    assert rec["landed_differently"] == []
    assert rec["changed"] == ["/obj/geo1"]


def test_old_receipt_two_open_pairs_still_warns_at_call_level():
    # An old receipt (no elements) with two or more open token/index pairs
    # gets no verdict on any row; the turn record warns once at call level
    # (turn_check._call_level_miss), naming both parms as "one of".
    result = _without_elements(
        _write([("lighttype", _light(), "UsdLuxSphereLight"),
                ("generateby", _scatter(lands=2), "countperprimitive")]))
    assert result["mismatch"] is True
    assert _record(result)["landed_differently"]
