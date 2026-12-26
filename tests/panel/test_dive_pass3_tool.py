"""houdini_dive says plainly what it can't take, and its reply stays small."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pxr")
from types import SimpleNamespace  # noqa: E402

from synapse.core.errors import SynapseUserError  # noqa: E402
from synapse.dive import facts  # noqa: E402
from synapse.server import handlers_dive  # noqa: E402
from synapse.server.dive_read import Reply  # noqa: E402


@pytest.mark.parametrize("payload", [{}, {"node": "/obj"}, {"ask": "trace"}, {"ask": "why"},
                                     {"ask": "x" * 100_000, "node": "/a"},
                                     {"ask": "why", "node": "/obj", "what": "x" * 100_000},
                                     {"ask": "why", "node": "/" + "x" * 100_000}])
def test_a_request_it_cannot_take_is_refused_in_a_short_sentence(payload):
    with pytest.raises(SynapseUserError) as no:
        handlers_dive.DiveHandlerMixin()._handle_dive(payload)
    assert len(str(no.value)) < 200


def test_every_list_in_a_reply_is_bounded():
    unread = tuple(facts.Unread("/obj/n%d" % i, "locked") for i in range(600))
    answer = facts.Answer("Cd", "/obj/a", facts.PARTLY, unread=unread, notes=("n",) * 600,
                          would_cook=("/obj/a",) * 600)
    out = handlers_dive._plain(Reply("trace", answer, would_cook=answer.would_cook))
    assert len(out["answer"]["unread"]) == handlers_dive.MOST_LISTED and out["unread_left_out"] == 550
    assert out["notes_left_out"] == 550 and out["would_cook_left_out"] == 550
    assert len(str(out)) < 30_000

