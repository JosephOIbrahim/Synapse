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
    for text in ("UNKNOWN", "", "a * b ** c", "2 ** 8 is 256\nand ** again",
                 "x**2 + y**2", "**/cache/**", "keep **this** bold",
                 "Decision: use x**2 + y**2 for the falloff"):
        assert plain_deposit(text) == text
    assert plain_deposit(None) is None


def test_only_the_label_markers_go():
    stored = ("**Decision:** Cache under **/cache/**\n**Reasoning:** x**2 + y**2 reads right\n"
              "**Alternatives Considered:**\n- none")
    assert plain_deposit(stored) == (
        "Decision: Cache under **/cache/**\nReasoning: x**2 + y**2 reads right\n"
        "Alternatives Considered:\n- none")


def test_the_card_shows_the_deposit_through_plain_deposit():
    # The helper alone fixes nothing: the card has to call it.
    import ast
    from pathlib import Path
    from synapse import panel
    tree = ast.parse((Path(panel.__file__).parent / "recall_card.py").read_text(encoding="utf-8"))
    shown = [ast.unparse(c.args[0]) for c in ast.walk(tree)
             if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
             and c.func.attr == "setPlainText" and c.args]
    assert any(s.startswith("plain_deposit(") for s in shown), shown
