"""What a finishing task says about a question it sets aside."""
from types import SimpleNamespace

from synapse.panel import prompt_text


def test_an_action_nobody_named_still_gets_a_sentence():
    assert prompt_text.set_aside(SimpleNamespace(action="nobody_knows")).startswith("Set aside: the last question.")
