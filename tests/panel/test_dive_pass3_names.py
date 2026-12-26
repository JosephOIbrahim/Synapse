"""A name between double underscores is shown as typed, in a reopened chat too."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pxr")
from synapse.panel.message_formatter import _inline_markdown  # noqa: E402


@pytest.mark.parametrize("name", ["__tmp__", "__init__", "__OUT__"])
def test_a_node_name_keeps_its_underscores(name):
    assert name in _inline_markdown("%s changes it after that." % name, 1.0)


def test_a_phrase_is_still_bold():
    assert "<strong>read this</strong>" in _inline_markdown("__read this__ first", 1.0)

