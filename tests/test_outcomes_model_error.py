"""core.outcomes.model_error_text: the failed-call text a model is handed.

Texts are the 5.105.6 seat run's (2026-12-09), as the panel's model got them.
"""
from __future__ import annotations

import json

import pytest

from synapse.core import outcomes as O
from synapse.panel import model_reply as M

GENERIC = " Next: Read the error; it names what failed."


def test_the_wire_line_is_unchanged():
    line = O.outcome_line(O.info("tool.failed", "Couldn't find a node").to_dict())
    assert line.endswith(GENERIC.strip())


def test_the_generic_next_step_and_the_bridge_prefix_are_left_off():
    text = "failed: Bridge: Couldn't find a node at '/stage/x'" + GENERIC
    assert O.model_error_text(text) == "failed: Couldn't find a node at '/stage/x'"


def test_a_specific_next_step_is_kept():
    line = O.outcome_line(O.info("houdini.busy", "Houdini is cooking").to_dict())
    assert "Next: Wait for Houdini" in O.model_error_text(line)


def test_nothing_was_written_is_said_once():
    text = ("failed: Bridge: existing node '/stage/output' was not found -- Check the name. "
            "Nothing was changed. Nothing was written." + GENERIC)
    out = O.model_error_text(text)
    assert out.count("Nothing was") == 1
    assert out.endswith("Nothing was changed.")


@pytest.mark.parametrize("name,flag", [("bypass", "bypass"), ("display", "display"),
                                        ("displayFlag", "display"), ("display_flag", "display"),
                                        ("render", "render"), ("template", "template")])
def test_a_flag_miss_names_the_flag_route(name, flag):
    text = "failed: Bridge: Couldn't find parameter '%s' on /stage/ground%s" % (name, GENERIC)
    out = O.model_error_text(text, 300)
    assert "is a node flag, not a parameter" in out
    assert '"flags": {"%s": true}' % flag in out
    assert '"node": "/stage/ground"' in out
    assert len(out) <= 300


def test_a_flag_read_points_at_inspect_node():
    text = "failed: Couldn't find parameter 'display' on /stage/a%s" % GENERIC
    out = O.model_error_text(text, 300, reading=True)
    assert "synapse_inspect_node's issues.display_flag" in out


def test_a_real_parm_is_not_called_a_flag():
    out = O.model_error_text("failed: Couldn't find parameter 'radius' on /stage/a" + GENERIC)
    assert "flag" not in out


def test_the_cap_keeps_the_similar_names():
    text = ("failed: Couldn't find parameter 'enableColorTemperature' on /stage/fill_light -- try "
            "'Similar parameters: xn__inputsenableColorTemperature_omb (Enable Color Temperature), "
            "xn__inputscolorTemperature_wcb (Color Temperature), "
            "xn__inputsenableColorTemperature_control_pzb (EnableColorTemperature)' instead" + GENERIC)
    out = O.model_error_text(text, 250)
    assert len(out) <= 250
    assert "xn__inputsenableColorTemperature_omb (Enable Color Temperature)" in out
    assert "more" in out          # an item dropped whole, counted


def test_the_cap_keeps_nothing_was_changed_whole():
    text = ("failed: Bridge: Input 0 of /stage/key_light is already connected to /stage/lights "
            "output 0 -- Choose an unused input or omit input to append to an existing node. To "
            "insert between two existing nodes, reference both with existing:true and mark the "
            "wire into the downstream one insert:true. Nothing was changed." + GENERIC)
    out = O.model_error_text(text, 300)
    assert len(out) <= 300 and out.endswith("Nothing was changed.")


def test_the_panel_copy_of_an_error_block():
    block = {"type": "tool_result", "tool_use_id": "t", "is_error": True,
             "content": "failed: Bridge: Couldn't find parameter 'bypass' on /stage/ground" + GENERIC}
    out = M.shape_tool_results([block], small_window=True,
                               calls=[{"id": "t", "name": "houdini_set_parm"}])[0]["content"]
    assert "Read the error" not in out and "node flag" in out and len(out) <= 300


def test_a_failure_with_a_receipt_keeps_its_json():
    block = {"type": "tool_result", "tool_use_id": "t", "is_error": True,
             "content": json.dumps({"error": "failed: Bridge: refused" + GENERIC,
                                    "receipt": {"schema": "synapse.parm-write/1", "write": "refused",
                                                "readback": {"state": "not_read"}}})}
    out = json.loads(M.shape_tool_results([block])[0]["content"])
    assert out["error"] == "failed: refused"
    assert out["receipt"]["write"] == "refused"


@pytest.mark.parametrize("text", [
    O.outcome_line(O.info("transport.timeout", "set_parm on /stage/karma_xpu took longer than 30 s "
                          "while Houdini was cooking a large network with many nodes " * 3).to_dict()),
    ("Tool 'houdini_delete_node' is not permitted for the panel worker: it may only delete nodes "
     "created in this request, and /stage/geo_set was not created here. " * 2
     + "Choose a different, lower-privilege approach."),
    ("Tool 'houdini_set_parm' did not finish within 30s -- it may STILL be running inside "
     "Houdini. Do not retry; check the scene/cook state first. " * 3),
])
def test_other_classes_keep_their_instruction_whole(text):
    assert O.model_error_text(text, 300) == text.strip()


def test_a_specific_next_step_survives_the_cap():
    line = O.outcome_line(O.info("cook.error", "the cook failed on /stage/karma_xpu: " + "x " * 200)
                          .to_dict())
    out = O.model_error_text(line, 300)
    assert len(out) <= 300
    assert out.endswith("Next: Read the cook error on the node, fix it, then try again.")


def test_the_panel_copy_is_stable_when_shaped_twice():
    text = "failed: Bridge: Couldn't find parameter 'bypass' on /stage/ground" + GENERIC
    once = O.model_error_text(text, 300)
    assert O.model_error_text(once, 300) == once
    assert once.count("node flag") == 1
