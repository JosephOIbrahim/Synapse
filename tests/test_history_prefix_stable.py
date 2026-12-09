"""L3: a small-window model is sent an append-only conversation.

12-09, llama.cpp log of 15 panel prompts (179 requests, 16,384-token window):
in 111 requests the server's prompt cache missed, and in 106 of them the
prompt first differed after the system prompt and tool roster. The history was
being refitted, and so rewritten, on every request. A stable prefix would have
saved about 344 s of the 416 s spent reading prompts.

Pinned here (panel/history_view.py, panel/claude_worker.py):
- request N+1 starts with request N, system prompt included, as the server
  receives it, unless a compaction happened in between;
- compactions are rare and each one is recorded;
- the newest tool result is always sent;
- the next request the artist sends starts with the last one of the request
  before, even with a different selection, and after a compaction;
- the last-round directive leaves the system prompt alone on this path;
- a refusal for size compacts once and stays compacted;
- a large window keeps the per-request fit.
"""
import ast
import copy
import functools
import json
import random
import types
from pathlib import Path
from unittest.mock import Mock

import pytest

from synapse.model_access import ContextWindowExceeded
from synapse.panel import history_view as hv
from synapse.panel.providers.nemotron_provider import _to_openai_messages, _to_openai_tools

WINDOW = 16384


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_ALLOWLIST", raising=False)
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_MODE", raising=False)
    hv.reset()
    yield
    hv.reset()


def _system(selection=(), network="/stage", frame=1):
    from synapse.panel import system_prompt as sp
    return sp.build_system_prompt({"network": network, "selection": list(selection),
                                   "frame": frame, "hip": "shot.hip"})


def _tools():
    from synapse.panel.tool_bridge import get_anthropic_tools_for_worker
    return get_anthropic_tools_for_worker()


def _words(chars, seed=0):
    rng = random.Random(seed)
    parts = []
    while sum(len(p) + 2 for p in parts) < chars:
        parts.append('"%s": %s' % (rng.choice(("path", "type", "name", "value", "inputs")),
                                   rng.choice(('"/stage/node_%d"' % rng.randrange(99), "true", "12.5"))))
    return ", ".join(parts)[:chars]


_METHODS = ("_conversation_loop", "_messages_for_send", "_refit_after_overflow", "_fit_roster_to_window")


def _worker_methods(cap=400):
    source = Path(__file__).parents[1] / "python/synapse/panel/claude_worker.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    found = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in _METHODS]
    constants = [n for n in tree.body if isinstance(n, ast.Assign)
                 and getattr(n.targets[0], "id", "") in ("_OVERFLOW_REFITS", "_NOT_LOADED_SOURCE")]
    ns = {"USAGE_SINK": None, "_MAX_TOOL_ITERATIONS": cap, "logger": Mock(), "json": json,
          "_SHORT_ROSTER_NOTE": " [short roster]", "_window_too_small": lambda *a: None,
          "__package__": "synapse.panel", "__name__": "synapse.panel.claude_worker"}
    exec(compile(ast.Module(body=constants + found, type_ignores=[]), str(source), "exec"), ns)
    return ns


class _Server:
    """A llama.cpp-like server: counts what it receives (prompt and tools at
    4.0 characters a token, measured on the 12-09 log's first request; the
    conversation at ``density``), refuses a request over its window, reports
    ``prompt_tokens`` as usage, and records each request as it would see it."""

    def __init__(self, window, replies, density=3.1, extra=None):
        self.window, self.replies, self.density = window, list(replies), density
        self.extra = extra or (lambda index: 0)
        self.requests, self.refused, self.last_usage = [], [], None

    def context_window(self):
        return self.window

    def context_window_source(self):
        return "llama.cpp /props"

    def small_window_assumed(self):
        return False

    def tokens(self, messages, tools, system):
        fixed = len(json.dumps(_to_openai_messages([], system, directive=None))) + len(
            json.dumps(_to_openai_tools(tools)))
        talk = (len(json.dumps(_to_openai_messages(messages, "", directive=None)))
                - len(json.dumps(_to_openai_messages([], "", directive=None))))
        return int(fixed / 4.0 + talk / self.density)

    def stream(self, *, messages, tools, system, **_):
        self.last_usage = None
        count = self.tokens(messages, tools, system) + self.extra(len(self.requests) + len(self.refused))
        if count > self.window:
            self.refused.append(count)
            raise ContextWindowExceeded("too large", count, self.window)
        self.last_usage = {"input_tokens": count}
        self.requests.append({"wire": _to_openai_messages(messages, system, directive=None),
                              "tools": _to_openai_tools(tools), "system": system,
                              "messages": copy.deepcopy(messages)})
        return self.replies.pop(0)


def _worker(server, messages, results, system, cap=400):
    ns = _worker_methods(cap)
    worker = types.SimpleNamespace(
        _abort=False, _messages=copy.deepcopy(messages), _tools=_tools(), _system=system,
        _provider=server, activity_changed=Mock(), token_received=Mock(), tool_status=Mock())
    for name in ("_messages_for_send", "_refit_after_overflow", "_fit_roster_to_window"):
        setattr(worker, name, functools.partial(ns[name], worker))
    results = list(results)
    compactions = []
    real_send = worker._messages_for_send

    def send(system_):
        sent = real_send(system_)
        view = getattr(worker, "_history_view", None)
        compactions.append(view.compactions if view is not None else None)
        return sent
    worker._messages_for_send = send
    worker._execute_tool_block = lambda block: {
        "type": "tool_result", "tool_use_id": block["id"], "content": results.pop(0)}
    worker._tools = worker._fit_roster_to_window(worker._tools)
    worker.compactions_at_send = compactions
    return worker, functools.partial(ns["_conversation_loop"], worker, "test-key")


def _use(i, name="synapse_inspect_node"):
    return ("tool_use", [{"type": "tool_use", "id": "call_%d" % i, "name": name,
                          "input": {"node": "/stage/node_%d" % i}}])


_DONE = ("end_turn", [{"type": "text", "text": "Done."}])


def _extends(later, earlier):
    """``later`` is ``earlier`` plus messages at the end, system turn included."""
    return len(later) >= len(earlier) and later[:len(earlier)] == earlier


def _set(i):
    return ("tool_use", [{"type": "tool_use", "id": "call_%d" % i, "name": "houdini_set_parm",
                          "input": {"node": "/stage/node_%d" % i, "parm": "tx", "value": i}}])


def _session(rounds, sizes=(1500, 2600, 900, 3800, 1200)):
    """A build: every third call writes a parm, so the turn keeps changing the
    scene and the no-progress stop (L4) never ends it."""
    replies = [(_set(i) if i % 3 == 2 else _use(i)) for i in range(rounds)] + [_DONE]
    results = [_words(sizes[i % len(sizes)], i) for i in range(rounds)]
    return replies, results


def test_each_request_extends_the_one_before_until_a_compaction():
    # About 250 new tokens a round: the median the 12-09 log measured.
    replies, results = _session(40, sizes=(600, 900, 1200, 500, 800))
    server = _Server(WINDOW, replies)
    worker, run = _worker(server, [{"role": "user", "content": "Check every light."}], results, _system())
    run()
    assert server.refused == [] and len(server.requests) == 41
    systems = {r["system"] for r in server.requests}
    assert len(systems) == 1                                  # byte-identical every round
    marks = worker.compactions_at_send
    broken = 0
    for n in range(1, len(server.requests)):
        if marks[n] == marks[n - 1]:
            assert _extends(server.requests[n]["wire"], server.requests[n - 1]["wire"]), n
            assert server.requests[n]["tools"] == server.requests[0]["tools"]
        else:
            broken += 1
            assert server.requests[n]["wire"][0] == server.requests[0]["wire"][0]   # system turn kept
    # Rare: about one in seven rounds at the measured growth.
    assert 1 <= broken == worker._history_view.compactions <= 40 // 6
    assert all(count <= WINDOW for count in (server.tokens(r["messages"], worker._tools, r["system"])
                                             for r in server.requests))


def test_the_newest_tool_result_is_always_sent():
    replies, results = _session(40, sizes=(5000, 9000, 700))
    server = _Server(WINDOW, replies)
    worker, run = _worker(server, [{"role": "user", "content": "Read them all."}], results, _system())
    run()
    for n, request in enumerate(server.requests[1:]):
        last = request["messages"][-1]
        assert last["role"] == "user" and last["content"][0]["tool_use_id"] == "call_%d" % n
        before = request["messages"][-2]
        assert before["content"][0]["id"] == "call_%d" % n
    # What is stored is never changed.
    stored = [b["content"] for m in worker._messages if isinstance(m["content"], list)
              for b in m["content"] if b.get("type") == "tool_result"]
    assert stored == results


def test_the_next_request_starts_with_the_last_one_across_a_compaction_and_a_new_selection():
    replies, results = _session(30)
    server = _Server(WINDOW, replies)
    worker, run = _worker(server, [{"role": "user", "content": "Check every light."}], results,
                          _system(selection=()))
    run()
    assert worker._history_view.compactions >= 1
    # The fixture leaves headroom: a history that ends at the high-water mark
    # compacts on the next send by design. 12-09: with the small prompt, 30
    # results ended at 0.85 of the room (26 was used); with the 2,000-char
    # per-result cut at send, 30 ends near 0.5 again.
    view = worker._history_view
    assert view._history_tokens(view._last_sent) < 0.75 * hv.HIGH_WATER * view._room()
    last = server.requests[-1]["wire"]
    # The panel's next request: the stored conversation, a new message, and a
    # system prompt built with a different selection and frame.
    server.replies = [_use(99, "synapse_inspect_selection"), _DONE]
    stored = worker._messages + [{"role": "user", "content": "And the key light?"}]
    worker2, run2 = _worker(server, stored, [_words(800, 99)],
                            _system(selection=["/stage/key"], frame=1042))
    run2()
    first = server.requests[len(server.requests) - 2]["wire"]
    assert _extends(first, last)                                 # the compaction was taken up
    assert worker2.compactions_at_send[0] == 0
    assert first[0] == last[0]                                   # the system turn did not change
    asked = [m for m in first if m["role"] == "user" and isinstance(m["content"], str)
             and m["content"].startswith("And the key light?")]
    assert len(asked) == 1 and "Selected: /stage/key" in asked[0]["content"]
    assert "Frame: 1042" in asked[0]["content"] and "Frame: 1042" not in first[0]["content"]


def test_the_scene_lines_stay_with_the_message_they_came_with():
    server = _Server(WINDOW, [_DONE, _DONE])
    worker, run = _worker(server, [{"role": "user", "content": "Hi."}], [], _system(selection=["/stage/a"]))
    run()
    stored = worker._messages + [{"role": "user", "content": "Again."}]
    worker2, run2 = _worker(server, stored, [], _system(selection=["/stage/b"], frame=7))
    run2()
    one, two = server.requests[0]["wire"], server.requests[1]["wire"]
    assert _extends(two, one)
    assert "/stage/a" in two[1]["content"] and "/stage/b" in two[-1]["content"]
    assert worker._messages[0]["content"] == "Hi."                # the stored message is unchanged


def test_the_scene_lines_ride_a_message_with_an_attached_image():
    server = _Server(WINDOW, [_DONE])
    typed = {"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}},
        {"type": "text", "text": "Match this look."}]}
    _, run = _worker(server, [typed], [], _system(selection=["/stage/key"], frame=4))
    run()
    request = server.requests[0]
    assert "/stage/key" not in request["system"]
    assert "Selected: /stage/key" in request["messages"][-1]["content"][-1]["text"]
    assert typed["content"][-1] == {"type": "text", "text": "Match this look."}   # stored unchanged


def test_split_scene_takes_only_the_scene_block_from_the_real_prompt():
    system = _system(selection=["/stage/key"], frame=12)
    rest, scene = hv.split_scene(system)
    assert scene == "Network: /stage; Selected: /stage/key; Frame: 12; File: shot.hip"
    assert "## Current Scene Context" not in rest and "/stage/key" not in rest
    assert hv.split_scene(_system(selection=["/x"], frame=3))[0] == rest
    assert hv.split_scene("no scene here") == ("no scene here", None)


def test_the_last_round_leaves_the_system_prompt_alone():
    replies, results = _session(4)
    server = _Server(WINDOW, replies[:4])
    worker, run = _worker(server, [{"role": "user", "content": "Go."}], results, _system(), cap=4)
    run()
    assert len({r["system"] for r in server.requests}) == 1
    last = server.requests[-1]
    assert "Do not call a tool" in last["messages"][-1]["content"][0]["text"]
    assert "Do not call a tool" not in last["system"]
    without_note = last["wire"][:-1]
    assert _extends(without_note, server.requests[-2]["wire"])
    assert not any("Do not call a tool" in json.dumps(m) for m in worker._messages[:-1])


def test_a_refusal_compacts_once_and_the_requests_after_it_extend_that():
    replies, results = _session(12, sizes=(3000,))
    # A whole window over on the fourth send: sized from the window, not from
    # the size of the prompt and roster (12-09: 9,000 stopped overflowing once
    # the small prompt and the 2,000-char cut at send shrank the request).
    server = _Server(WINDOW, replies, extra=lambda i: WINDOW if i == 3 else 0)
    worker, run = _worker(server, [{"role": "user", "content": "Inspect them."}], results, _system())
    run()
    assert len(server.refused) == 1
    marks = worker.compactions_at_send
    assert worker._history_view.compactions >= 1
    for n in range(1, len(server.requests)):
        if marks[n + 1] == marks[n]:      # marks also has the refused send
            assert _extends(server.requests[n]["wire"], server.requests[n - 1]["wire"])


def test_each_refit_sends_less_and_a_request_that_cannot_fit_stops():
    replies, results = _session(6, sizes=(3000,))
    server = _Server(WINDOW, replies[:6] + [_DONE], extra=lambda i: 60_000 if i >= 4 else 0)
    worker, run = _worker(server, [{"role": "user", "content": "Inspect them."}], results, _system())
    from synapse.core.tool_results import history_chars
    sizes = []
    send = worker._messages_for_send

    def recording(system_):
        sent = send(system_)
        sizes.append(history_chars(sent))
        return sent
    worker._messages_for_send = recording
    with pytest.raises(ContextWindowExceeded):
        run()
    tail = sizes[4:]
    assert 2 <= len(tail) <= 4 and all(b < a for a, b in zip(tail, tail[1:]))


def test_a_large_window_keeps_the_per_request_fit():
    server = _Server(200_000, [_DONE])
    stored = [{"role": "user", "content": "Hi."}]
    worker, run = _worker(server, stored, [], _system(selection=["/stage/a"]))
    run()
    assert getattr(worker, "_history_view", None) is None
    assert "Selected: /stage/a" in server.requests[0]["system"]       # left where it was
    assert server.requests[0]["messages"] == stored


def test_a_restarted_worker_with_no_record_compacts_at_most_once_then_extends():
    replies, results = _session(30)
    server = _Server(WINDOW, replies)
    worker, run = _worker(server, [{"role": "user", "content": "Check every light."}], results, _system())
    run()
    hv.reset()                                    # Houdini restarted: no records
    server.replies = [_use(i, "synapse_inspect_scene") for i in range(100, 104)] + [_DONE]
    stored = worker._messages + [{"role": "user", "content": "Now the camera."}]
    worker2, run2 = _worker(server, stored, [_words(400, i) for i in range(4)], _system())
    run2()
    assert worker2._history_view.compactions <= 1
    mine = server.requests[-5:]
    for a, b in zip(mine, mine[1:]):
        assert _extends(b["wire"], a["wire"])
