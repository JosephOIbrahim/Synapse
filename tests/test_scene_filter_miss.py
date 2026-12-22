"""inspect_scene's context_filter: any case matches, and a filter that matches
nothing can never be read as an empty scene.

A local model sent ``context_filter="lop"``. The category is ``"Lop"``, so the
reply was an empty tree with node_count 0 and complete true, and the artist was
told the scene was empty.

Pure Python: no hou, no hython, no network.
"""
from __future__ import annotations

import json

import pytest

from synapse.panel.model_reply import (
    REPLY_BUDGET_CHARS, _LEVELS, _trim, shape_tool_results)
from synapse.server import introspection
from tests.test_r020_inspect_scene_ceiling import _FakeNode, _install_root


def _scene():
    """/ with /obj/geo1/{box1,null1} and /stage/{key_light,camera1,merge1}."""
    return _FakeNode("/", "Director", "root", children=[
        _FakeNode("/obj", "Manager", "obj", children=[
            _FakeNode("/obj/geo1", "Object", "geo", children=[
                _FakeNode("/obj/geo1/box1", "Sop", "box"),
                _FakeNode("/obj/geo1/null1", "Sop", "null", warnings=["unused"]),
            ]),
        ]),
        _FakeNode("/stage", "Manager", "stage", children=[
            _FakeNode("/stage/key_light", "Lop", "light::2.0"),
            _FakeNode("/stage/camera1", "Lop", "camera"),
            _FakeNode("/stage/merge1", "Lop", "merge"),
        ]),
    ])


def _read(monkeypatch, scene=None, **kwargs):
    _install_root(monkeypatch, scene or _scene())
    return introspection.inspect_scene(**kwargs)


def _dump(value):
    return json.dumps(value, separators=(",", ":"))


# -- controls: recorded from the code before this change ---------------------

GOLDEN_UNFILTERED = (
    '{"overview":{"node_count":9,"contexts":{"Director":1,"Manager":2,"Object":1,"Sop":2,"Lop'
    '":3},"counts_complete":true,"visit_ceiling":100000},"network_tree":[{"path":"/","name":"'
    '","type":"root","category":"Director","children":[{"path":"/obj","name":"obj","type":"ob'
    'j","category":"Manager","children":[{"path":"/obj/geo1","name":"geo1","type":"geo","cate'
    'gory":"Object","children":[{"path":"/obj/geo1/box1","name":"box1","type":"box","category'
    '":"Sop"},{"path":"/obj/geo1/null1","name":"null1","type":"null","category":"Sop"}]}]},{"'
    'path":"/stage","name":"stage","type":"stage","category":"Manager","children":[{"path":"/'
    'stage/key_light","name":"key_light","type":"light::2.0","category":"Lop"},{"path":"/stag'
    'e/camera1","name":"camera1","type":"camera","category":"Lop"},{"path":"/stage/merge1","n'
    'ame":"merge1","type":"merge","category":"Lop"}]}]}],"issues":[{"path":"/obj/geo1/null1",'
    '"warnings":["unused"],"errors":[]}],"artist_notes":[],"truncated":false,"truncated_reaso'
    'n":null,"complete":true,"omitted_count":0,"node_ceiling":5000,"record_count":9,"token_bu'
    'dget":200000,"depth_limited":false,"issues_omitted_count":0,"notes_omitted_count":0,"tok'
    'en_estimate":285,"budget_exceeded":false}')

GOLDEN_SOP = (
    '{"overview":{"node_count":2,"contexts":{"Sop":2},"counts_complete":true,"visit_ceiling":'
    '100000},"network_tree":[{"path":"/","children":[{"path":"/obj","children":[{"path":"/obj'
    '/geo1","children":[{"path":"/obj/geo1/box1","name":"box1","type":"box","category":"Sop"}'
    ',{"path":"/obj/geo1/null1","name":"null1","type":"null","category":"Sop"}]}]}]}],"issues'
    '":[{"path":"/obj/geo1/null1","warnings":["unused"],"errors":[]}],"artist_notes":[],"trun'
    'cated":false,"truncated_reason":null,"complete":true,"omitted_count":0,"node_ceiling":50'
    '00,"record_count":5,"token_budget":200000,"depth_limited":false,"issues_omitted_count":0'
    ',"notes_omitted_count":0,"token_estimate":160,"budget_exceeded":false}')


def test_unfiltered_reply_is_byte_identical(monkeypatch):
    assert _dump(_read(monkeypatch)) == GOLDEN_UNFILTERED


def test_exact_filter_reply_is_byte_identical(monkeypatch):
    assert _dump(_read(monkeypatch, context_filter="Sop")) == GOLDEN_SOP


# -- matching ----------------------------------------------------------------

@pytest.mark.parametrize("sent, category", [
    ("lop", "Lop"), ("LOP", "Lop"), ("  Lop \n", "Lop"), ("sop", "Sop"),
    ("object", "Object"), ("manager", "Manager"),
    # The words the knowledge lookup already maps to a context.
    ("lops", "Lop"), ("solaris", "Lop"), ("SOPs", "Sop"), ("obj", "Object"),
])
def test_filter_matches_as_the_real_category_would(monkeypatch, sent, category):
    exact = _read(monkeypatch, context_filter=category)
    assert exact["overview"]["contexts"].get(category)
    assert _dump(_read(monkeypatch, context_filter=sent)) == _dump(exact)


@pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
def test_blank_filter_is_no_filter(monkeypatch, blank):
    assert _dump(_read(monkeypatch, context_filter=blank)) == GOLDEN_UNFILTERED


# -- a filter that matched nothing -------------------------------------------

@pytest.mark.parametrize("sent", ["Chop", "stage", "geometry"])
def test_filter_miss_names_what_is_there(monkeypatch, sent):
    result = _read(monkeypatch, context_filter=sent)

    assert result["network_tree"] == []
    assert result["overview"]["node_count"] == 0
    miss = result["filter_miss"]
    assert miss["nodes_under_root"] == 8
    assert miss["categories"] == {"Lop": 3, "Manager": 2, "Sop": 2, "Object": 1}
    assert repr(sent) in miss["note"]
    assert "not mean" in miss["note"] and "empty" in miss["note"]
    assert "max_depth" not in miss["note"]
    assert result["complete"] is False
    assert result["truncated"] is False


def test_filter_miss_with_no_children_says_so(monkeypatch):
    result = _read(monkeypatch, _FakeNode("/obj", "Manager", "obj"),
                   root="/obj", context_filter="sop")

    miss = result["filter_miss"]
    assert miss["nodes_under_root"] == 0
    assert "no children" in miss["note"]
    assert "categories" not in miss
    # Everything under the root was read, and that is nothing.
    assert result["complete"] is True


def test_filter_miss_with_children_past_the_depth_limit(monkeypatch):
    result = _read(monkeypatch, root="/", max_depth=0, context_filter="lop")

    miss = result["filter_miss"]
    assert result["depth_limited"] is True
    assert "max_depth" in miss["note"]
    assert "no children" not in miss["note"]
    assert result["complete"] is False


def test_filter_miss_above_the_depth_limit_names_both(monkeypatch):
    result = _read(monkeypatch, root="/", max_depth=1, context_filter="lop")

    miss = result["filter_miss"]
    assert miss["categories"] == {"Manager": 2}
    assert "max_depth" in miss["note"]


def test_filter_miss_after_the_visit_cap_is_a_partial_count(monkeypatch):
    monkeypatch.setattr(introspection, "SCENE_VISIT_CAP", 3)
    result = _read(monkeypatch, context_filter="chop")

    assert result["overview"]["counts_complete"] is False
    assert "partial" in result["filter_miss"]["note"]
    assert result["complete"] is False


def test_non_string_filter_is_reported_not_raised(monkeypatch):
    result = _read(monkeypatch, context_filter=["Lop"])
    assert result["filter_miss"]["nodes_under_root"] == 8


# -- what the model is given -------------------------------------------------

def test_filter_miss_survives_the_small_window_trim(monkeypatch):
    """Every Houdini category present and a very long filter: the reply still
    fits the small-window budget, uncut, and the field is a kept key."""
    names = ("Apex Chop ChopNet Cop Cop2 CopNet Data Director Dop Driver Lop "
             "Manager Object Shop Sop Top TopNet VopNet").split()
    root = _FakeNode("/", "Director", "root", children=[
        _FakeNode("/obj/node%d" % i, name) for i, name in enumerate(names)])
    result = _read(monkeypatch, root, context_filter="x" * 5000)

    call = {"type": "tool_use", "id": "t1", "name": "synapse_inspect_scene"}
    block = {"type": "tool_result", "tool_use_id": "t1", "content": json.dumps(result)}
    text = shape_tool_results([block], small_window=True, calls=[call])[0]["content"]

    assert len(text) <= REPLY_BUDGET_CHARS
    assert json.loads(text)["filter_miss"] == result["filter_miss"]
    # Even the tightest level keeps the sentence.
    tight = _trim(result, *_LEVELS[-1])
    assert tight["filter_miss"]["note"].startswith("No node")
