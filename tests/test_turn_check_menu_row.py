"""The receipt row never says a menu parm "landed differently" when the only
difference is token against index.

A menu parm written by token reads back its index (probe on houdini 22.0.400:
light::2.0 lighttype and scatter::2.0 generateby read back the index).
The handler decides that per call (parm_authored._menu_match). A ``parms``
result carries one verdict for the whole call, so when another parm in the
call missed, the panel's per-parm comparison had only "point" against 2 and
wrote a false "landed differently" row. Without the menu the row cannot tell,
so a token/index pair gets no verdict. Every other comparison is unchanged.
"""
from synapse.panel.turn_check import _menu_pair, _set_entries


def _parms_result(parms, observed, mismatch):
    return {"node": "/stage/light1", "parms": parms, "observed": observed,
            "mismatch": mismatch,
            "authored": {"wrote": list(parms)}}


def _verdicts(entries):
    return {e["parm"]: e.get("as_asked") for e in entries}


# -- the rule itself ----------------------------------------------------------

def test_menu_pair_is_token_against_index_either_way():
    assert _menu_pair("point", 2)
    assert _menu_pair(2, "point")


def test_menu_pair_is_never_a_bool_or_a_float():
    assert not _menu_pair("on", True)
    assert not _menu_pair(True, "on")
    assert not _menu_pair("2", 2.0)
    assert not _menu_pair(1, 1)
    assert not _menu_pair("a", "b")


# -- single form, no handler verdict (an older result) ------------------------

def test_single_token_read_back_as_index_has_no_verdict():
    result = {"node": "/stage/light1", "parm": "lighttype", "value": "distant",
              "observed": 2}
    (entry,) = _set_entries({}, result)
    assert "as_asked" not in entry


def test_single_handler_verdict_still_wins():
    result = {"node": "/stage/light1", "parm": "lighttype", "value": "distant",
              "observed": 2, "mismatch": True}
    (entry,) = _set_entries({}, result)
    assert entry["as_asked"] is False


def test_single_number_that_differs_is_still_a_miss():
    result = {"node": "/stage/light1", "parm": "intensity", "value": 5.0,
              "observed": 4.0}
    (entry,) = _set_entries({}, result)
    assert entry["as_asked"] is False


# -- parms form: one call, one verdict ----------------------------------------

def test_parms_token_parm_is_not_blamed_for_another_parms_miss():
    result = _parms_result({"lighttype": "distant", "intensity": 5.0},
                           [2, 4.0], mismatch=True)
    v = _verdicts(_set_entries({}, result))
    assert "lighttype" in v and v["lighttype"] is None
    assert v["intensity"] is False


def test_parms_handler_says_all_landed():
    result = _parms_result({"lighttype": "distant", "intensity": 5.0},
                           [2, 5.0], mismatch=False)
    v = _verdicts(_set_entries({}, result))
    assert v == {"lighttype": True, "intensity": True}


def test_parms_string_against_string_still_compared():
    result = _parms_result({"label": "key", "intensity": 5.0},
                           ["fill", 5.0], mismatch=True)
    v = _verdicts(_set_entries({}, result))
    assert v["label"] is False


# -- a real miss is still shown (review 2026-12-13) ---------------------------

def test_parms_lone_token_parm_that_missed_is_still_a_miss():
    # The only parm in the call; the handler compared it against the menu and said it missed.
    result = _parms_result({"lighttype": "distant"}, [3], mismatch=True)
    assert _verdicts(_set_entries({}, result)) == {"lighttype": False}


def test_parms_preset_button_asked_by_index_is_still_a_miss():
    # resolutionMenu has no menu items (a preset button): index 1 asked, a string held.
    result = _parms_result({"resolutionMenu": 1, "intensity": 5.0},
                           ["640 480 1", 5.0], mismatch=True)
    v = _verdicts(_set_entries({}, result))
    assert v == {"resolutionMenu": False, "intensity": True}


def test_parms_two_open_pairs_stay_without_a_verdict():
    result = _parms_result({"lighttype": "distant", "generateby": "countperprimitive"},
                           [2, 1], mismatch=True)
    v = _verdicts(_set_entries({}, result))
    assert v == {"lighttype": None, "generateby": None}
