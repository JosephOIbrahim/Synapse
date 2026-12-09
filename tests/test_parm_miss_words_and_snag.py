"""A parm miss with no look-alike, and an exception Houdini gave no reason for.

5.105.6 seat run (2026-12-09): get_parm 'pathtracing_samplecount' on a Karma
Render Settings LOP named no real parm, and a connect_nodes failure reached the
model as "Hit a snag processing that request: The attempted operation failed."
"""
from __future__ import annotations

from synapse.core import parm_repair
from synapse.server import handler_helpers as H

KARMA = ["xn__karmaglobalpathtracedsamples_kcb", "xn__karmaglobalpixelsamples_wcb",
         "xn__karmaglobalsamplesperpixel_x", "resolutionx", "engine", "camera"]
LABELS = {"xn__karmaglobalpathtracedsamples_kcb": "Path Traced Samples",
          "xn__karmaglobalpixelsamples_wcb": "Pixel Samples"}


def test_similar_finds_nothing_for_it():
    assert parm_repair.similar("pathtracing_samplecount", KARMA) == []


def test_shared_words_find_the_real_parm_first():
    found = parm_repair.by_shared_words("pathtracing_samplecount", KARMA, LABELS)
    assert found[0] == "xn__karmaglobalpathtracedsamples_kcb"
    assert "engine" not in found and "camera" not in found


def test_shared_words_split_camel_case():
    assert parm_repair.by_shared_words("enableColorTemperature",
                                       ["xn__inputscolorTemperature_wcb", "intensity"]) == [
        "xn__inputscolorTemperature_wcb"]


def test_short_or_unrelated_names_find_nothing():
    assert parm_repair.by_shared_words("tx", KARMA) == []
    assert parm_repair.by_shared_words("zzzzzz", KARMA) == []


class _Template:
    def __init__(self, label):
        self._label = label

    def label(self):
        return self._label


class _Parm:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name

    def parmTemplate(self):
        return _Template(LABELS.get(self._name, self._name))


class _Node:
    def parms(self):
        return [_Parm(n) for n in KARMA]

    def parm(self, name):
        return _Parm(name) if name in KARMA else None


def test_the_miss_hint_now_names_closest_real_parms():
    hint = H._suggest_parms(_Node(), "pathtracing_samplecount")
    assert hint.startswith(" Similar parameters: ")
    assert "xn__karmaglobalpathtracedsamples_kcb (Path Traced Samples)" in hint


class OperationFailed(Exception):
    def __init__(self, text, instance=""):
        super().__init__(text)
        self._instance = instance

    def instanceMessage(self):
        return self._instance


def test_the_instance_message_is_used():
    exc = OperationFailed("The attempted operation failed.", "Input 1 is out of range")
    assert H.snag_detail(exc, "connect_nodes") == "Input 1 is out of range (OperationFailed)"


def test_a_later_line_is_used():
    exc = OperationFailed("The attempted operation failed.\nNode is locked")
    assert H.snag_detail(exc) == "Node is locked (OperationFailed)"


def test_no_reason_at_all_names_the_type_the_command_and_its_arguments():
    exc = OperationFailed("The attempted operation failed.")
    text = H.snag_detail(exc, "connect_nodes", {"source": "/stage/a", "target": "/stage/b",
                                                "input": 1})
    assert text.startswith("OperationFailed: The attempted operation failed.")
    assert "connect_nodes (source=/stage/a, target=/stage/b)" in text


def test_a_specific_message_is_kept_as_it_is():
    exc = RuntimeError("Failed to modify node or parameter because of a permission error.")
    assert H.snag_detail(exc, "set_parm") == str(exc)
