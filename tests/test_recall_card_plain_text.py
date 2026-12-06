"""The recall card shows a stored decision as plain text.

2026-12-05, live panel: a stored decision is written with markdown labels
and the card, which is plain text, showed the asterisks.
"""
from synapse.panel.recall_card import plain_deposit


def test_markdown_labels_read_as_plain_labels():
    stored = "**Decision:** Light TEAPOT by role\n**Reasoning:** Set lights skip the teapot."
    assert plain_deposit(stored) == (
        "Decision: Light TEAPOT by role\nReasoning: Set lights skip the teapot.")


def test_other_text_is_left_alone():
    for text in ("UNKNOWN", "", "a * b ** c", "2 ** 8 is 256\nand ** again"):
        assert plain_deposit(text) == text
    assert plain_deposit(None) is None
