"""The location chip between tasks shows what the last check found.

Red on v5.105.0: the chip read "Unverified" at rest, and went back to it three
minutes after any check, because a location is verified only while a check is
fresh. Joe asked (2026-12-06) for production wording from state SYNAPSE
already keeps. Permission never rests on this label: every task checks again.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qt_stub_window import qt_stub_window  # noqa: E402

with qt_stub_window():
    from synapse.panel import synapse_panel as sp  # noqa: E402

from synapse.panel import connections as cn  # noqa: E402

SPEC = cn.ConnectionSpec("custom", "qwen4-houdini22-rd-v001", "http://127.0.0.1:18442/v1/chat/completions")
OTHER = cn.ConnectionSpec("custom", "another-model", "http://127.0.0.1:18442/v1/chat/completions")
PROPS = {"llama_props": {"model_path": "F:\\m\\w.gguf", "model_alias": SPEC.model,
                         "chat_template_caps": {"supports_tools": True}}}


def _facts(spec=SPEC, metadata=PROPS, age=0.0, checked=True):
    return cn.ConnectionFacts(spec, metadata, (time.time() - age) if checked else 0.0)


def test_never_checked_reads_not_checked():
    text, detail = sp._location_at_rest(cn.ConnectionFacts(SPEC), None, "base")
    assert text == "Not checked"
    assert detail.startswith("base") and "Not checked yet" in detail


def test_a_fresh_check_shows_its_location():
    assert sp._location_at_rest(_facts(), None, "base") == ("Local", "base")


def test_an_old_check_keeps_its_answer_and_says_when():
    text, detail = sp._location_at_rest(_facts(age=600), None, "base")
    assert text == "Local"
    assert "as of the check at" in detail and "every task checks again" in detail


def test_the_last_task_counts_for_the_same_model_only():
    unchecked = cn.ConnectionFacts(SPEC)
    assert sp._location_at_rest(unchecked, _facts(age=600), "b")[0] == "Local"
    assert sp._location_at_rest(unchecked, _facts(OTHER, age=600), "b")[0] == "Not checked"


def test_no_evidence_stays_unverified():
    assert sp._location_at_rest(_facts(metadata={}, age=600), None, "b")[0] == "Unverified"


def test_the_newest_check_wins():
    newer = _facts(metadata={}, age=10)          # a newer check that found no evidence
    older = _facts(age=900)
    assert sp._location_at_rest(newer, older, "b")[0] == "Unverified"


def test_permission_still_needs_a_fresh_check():
    # The chip may say Local as of an old check; the facts themselves do not.
    assert _facts(age=600).location == "Unverified"
