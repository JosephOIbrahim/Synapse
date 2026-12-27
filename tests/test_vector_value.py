"""A vector as an object or in brackets is the list it says (core/vector_value.py)."""
import pytest

from synapse.core.type_alias import resolve
from synapse.core.vector_value import as_list, bracketed


@pytest.mark.parametrize("sent, read", [
    ({"x": 0, "y": 5, "z": 0}, [0, 5, 0]), ({"Z": 3, "X": 1, "Y": 2}, [1, 2, 3]), ({"r": .8, "g": .6, "b": .2}, [.8, .6, .2])])
def test_an_object_that_names_every_part_is_a_list(sent, read):
    assert as_list(sent) == read


@pytest.mark.parametrize("sent", [{"y": 5}, {"x": 1, "z": 2}, {"x": 1, "y": "2", "z": 3}, {"x": 1, "y": True, "z": 3}, {}, "x", 3,
                                  [1, 2, 3], None, {1: 2}, {"x": 1, "X": 2, "y": 3}])
def test_anything_else_stays_as_it_was_sent(sent):
    assert as_list(sent) is sent


@pytest.mark.parametrize("sent, read", [("{0 0 3}", [0, 0, 3]), ("(0, -1.5, 3e2)", [0, -1.5, 300]), (" [1,2] ", [1, 2])])
def test_numbers_in_brackets_are_read(sent, read):
    assert bracketed(sent) == read


@pytest.mark.parametrize("sent", ["0 0 3", "{a b c}", "{3}", "$F4", "", None, 3, "{1 2 3 4 5}", "[1, 2, 3] m"])
def test_other_text_is_not_a_vector(sent):
    assert bracketed(sent) is None


@pytest.mark.parametrize("sent, real", [("null_2", "null"), ("lop:camcreate", "camera"), ("cameralop", "camera"), ("light_node", "light"),
                                        ("merge2", "merge")])
def test_a_type_with_something_behind_it_is_that_type(sent, real):
    assert resolve(sent, {"null", "camera", "light", "merge", "sopcreate"}.__contains__, "Lop") == real


@pytest.mark.parametrize("sent", ["create", "node", "lop", "2"])
def test_only_something_behind_is_no_type(sent):
    assert resolve(sent, {"null", "camera", ""}.__contains__, "Lop") is None
