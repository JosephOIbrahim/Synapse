"""Every request is fitted to the model's context window.

2026-12-06, live panel, a model with a 16,384-token window: after a build the
model inspected one node. The result was about 32,000 characters (10,212 tokens
by the model server's count). The next request was 20,023 tokens, the server
refused it, and every later request in that conversation was refused too,
because the result stayed in the history.

Two layers are pinned here. The fit (core.tool_results) cuts by an estimate.
The worker (panel.claude_worker) sends the fitted copy and, when the model
service still refuses the request for size, fits again from the service's own
count. The second layer is what makes the request fit; the first decides how
much is cut on the first try.
"""
import ast
import copy
import functools
import io
import json
import random
import types
from pathlib import Path
from unittest.mock import Mock

import pytest

from synapse.core import tool_results as tr
from synapse.model_access import ContextWindowExceeded, ModelRequestFailed

WINDOW = 16384


@pytest.fixture(autouse=True)
def _fresh_history_view():
    """The append-only view (panel/history_view.py) keeps its records across
    workers on purpose; each test starts without any."""
    from synapse.panel import history_view
    history_view.reset()
    yield
    history_view.reset()


def _overhead():
    """The system prompt and short roster the worker sends a 16,384-token model
    whose window the service reports, and their characters together. Produced
    by the worker's own _fit_roster_to_window from the panel's real prompt, so
    the small prompt it selects (panel/system_prompt_small.py), the short-roster
    note and the scene lines it moves out (panel/history_view.py) all count."""
    from synapse.panel import system_prompt as sp
    from synapse.panel.tool_bridge import get_anthropic_tools_for_worker
    ns = _worker_methods()
    ns["_SHORT_ROSTER_NOTE"] = _real_short_roster_note()
    worker = types.SimpleNamespace(
        _provider=_Service(WINDOW, []),
        _system=sp.build_system_prompt({"network": "/stage", "selection": [], "frame": 1, "hip": "a.hip"}))
    tools = ns["_fit_roster_to_window"](worker, get_anthropic_tools_for_worker())
    system = worker._system
    return system, tools, len(system) + len(json.dumps(tools))


def _real_short_roster_note():
    tree = ast.parse((Path(__file__).parents[1] / "python/synapse/panel/claude_worker.py")
                     .read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "_SHORT_ROSTER_NOTE":
            return ast.literal_eval(node.value)
    raise AssertionError("_SHORT_ROSTER_NOTE not found")


@pytest.fixture()
def overhead(monkeypatch):
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_ALLOWLIST", raising=False)
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_MODE", raising=False)
    return _overhead()[2]


def _words(chars, seed=0):
    """Ordinary JSON-like text, ``chars`` long."""
    rng = random.Random(seed)
    parts = []
    while sum(len(p) + 2 for p in parts) < chars:
        parts.append('"%s": %s' % (rng.choice(("path", "type", "name", "value", "inputs", "flags")),
                                   rng.choice(('"/stage/node_%d"' % rng.randrange(99), "true", "12.5", '"light"'))))
    return ", ".join(parts)[:chars]


def _call(i, name="synapse_inspect_node"):
    return {"role": "assistant", "content": [
        {"type": "tool_use", "id": "call_%d" % i, "name": name, "input": {"node": "/stage/node_%d" % i}}]}


def _result(i, chars):
    return {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "call_%d" % i, "content": _words(chars, i)}]}


def _session(big=32_000):
    """One task: a few small tool calls, a build, then one large inspect result."""
    messages = [{"role": "user", "content": "Add a key light on the sphere."}]
    for i, chars in enumerate((5400, 600, 3100, 2000)):
        messages += [_call(i), _result(i, chars)]
    messages += [_call(4), _result(4, big)]
    return messages


def _result_sizes(messages):
    return [len(b["content"]) for m in messages if m["role"] == "user" and isinstance(m["content"], list)
            for b in m["content"] if b.get("type") == "tool_result" and isinstance(b.get("content"), str)]


def _opens_with(sent, request):
    """The first message sent is the artist's request, or the append-only
    view's history note that quotes it (panel/history_view.py)."""
    first = sent[0]["content"]
    if isinstance(first, str):     # the scene lines at send ride with it on that path
        return first == request or first.startswith(request + "\n\n[Scene when this was sent] ")
    return first[0]["text"].startswith("[SYNAPSE history note]") and request in first[0]["text"]


def _paired(messages):
    """Every tool result answers a call in the message before it, and the reverse."""
    for index, message in enumerate(messages):
        content = message.get("content")
        if not isinstance(content, list):
            continue
        results = [b["tool_use_id"] for b in content if b.get("type") == "tool_result"]
        calls = [b["id"] for b in content if b.get("type") == "tool_use"]
        if results:
            assert index > 0
            before = messages[index - 1]["content"]
            assert isinstance(before, list)
            assert results == [b["id"] for b in before if b.get("type") == "tool_use"]
        if calls:
            assert index + 1 < len(messages)
            after = messages[index + 1]["content"]
            assert calls == [b["tool_use_id"] for b in after if b.get("type") == "tool_result"]
    return True


# ---------------------------------------------------------------------------
# The fit
# ---------------------------------------------------------------------------

def test_the_live_session_is_cut_to_the_budget(overhead):
    messages = _session()
    budget = tr.window_char_budget(WINDOW, overhead)
    assert tr.history_chars(messages) > budget
    fitted = tr.fit_history_to_window(messages, WINDOW, overhead)
    assert tr.history_chars(fitted) <= budget
    assert len(fitted) == len(messages) and _paired(fitted)
    sizes = _result_sizes(fitted)
    # The newest result keeps half the room and says so. Older ones give way first,
    # oldest first, and only as many as it takes.
    whole = [5400, 600, 3100, 2000]
    cut = [i for i in range(4) if sizes[i] != whole[i]]
    assert cut == list(range(len(cut))) or cut == [0, 2]     # the 600-character one cannot get shorter
    assert all(sizes[i] < 1000 for i in cut)
    whole_text = messages[-1]["content"][0]["content"]
    kept = budget // 2
    assert fitted[-1]["content"][0]["content"] == whole_text[:kept] + tr._fit_note(kept, len(whole_text))
    assert "kept the first %d of %d characters" % (kept, len(whole_text)) in tr._fit_note(kept, len(whole_text))


def test_the_stored_conversation_is_not_changed(overhead):
    messages = _session()
    before = copy.deepcopy(messages)
    fitted = tr.fit_history_to_window(messages, WINDOW, overhead)
    assert messages == before and fitted is not messages


def test_the_next_task_in_the_same_conversation_fits_too(overhead):
    """The second failure of that session: a new question, refused in 40 ms."""
    messages = _session() + [
        {"role": "user", "content": "[status] The previous task ended with an error."},
        {"role": "user", "content": "Why is the key light here?"}]
    fitted = tr.fit_history_to_window(messages, WINDOW, overhead)
    assert tr.history_chars(fitted) <= tr.window_char_budget(WINDOW, overhead)
    assert _paired(fitted) and fitted[-1] == messages[-1]


def test_a_conversation_that_fits_is_sent_as_it_is(overhead):
    # Sized from the real budget, so the prompt or roster growing does not
    # turn this into a test of their size (the floor test below does that).
    budget = tr.window_char_budget(WINDOW, overhead)
    messages = [{"role": "user", "content": "Add a key light on the sphere."}]
    for i in range(4):
        messages += [_call(i), _result(i, budget // 8)]
    assert tr.history_chars(messages) < budget
    assert tr.fit_history_to_window(messages, WINDOW, overhead) is messages


def test_a_small_window_keeps_room_for_history(overhead):
    # 2026-12-09: the full prompt + 16-tool roster were 39,511 chars, leaving
    # about 6,600 chars of history room in a 16,384 window, and the
    # append-only view compacted nearly every round. With the small prompt and
    # the small-window tool text the floor is 20,000 chars. Every prompt or
    # roster addition comes out of this.
    assert tr.window_char_budget(WINDOW, overhead) >= 20_000, (
        "system prompt + short roster left too little history room; "
        "shrink a schema or the guidance before adding more")


def test_the_overhead_is_the_small_prompt_the_worker_sends():
    from synapse.panel import system_prompt_small as small
    system, tools, _ = _overhead()
    assert system.startswith(small.build_small_system_prompt())
    assert "## Current Scene Context" not in system      # moved to the artist's message
    assert "Lighting Law" not in system
    assert "synapse_recall" in {t["name"] for t in tools}


@pytest.mark.parametrize("window", [None, 0, -1, True, "16384", 16384.0])
def test_an_unknown_window_changes_nothing(window):
    messages = _session()
    assert tr.fit_history_to_window(messages, window, 0) is messages
    assert tr.window_char_budget(window, 0) is None


def test_a_large_window_keeps_everything(overhead):
    messages = _session(big=90_000)
    assert tr.fit_history_to_window(messages, 200_000, overhead) is messages
    # A mid-size window with a large roster keeps ordinary results whole.
    ordinary = [{"role": "user", "content": "Inspect four nodes."}]
    for i, chars in enumerate((4100, 600, 4400, 2000)):
        ordinary += [_call(i), _result(i, chars)]
    assert tr.fit_history_to_window(ordinary, 32_768, 90_000) is ordinary


def test_the_budget_formula():
    # 31,827 characters were 10,212 tokens: 3.12 characters a token.
    assert tr._FIT_CHARS_PER_TOKEN <= 31_827 / 10_212
    assert tr.window_char_budget(WINDOW, 0) == int((WINDOW - 1024) * 3.0)
    assert tr.window_char_budget(WINDOW, 36_000) == int((WINDOW - 1024 - 36_000 / 3.6) * 3.0)
    assert tr.window_char_budget(WINDOW, 10 ** 9) == 0
    # A cap learned from a refusal is a ceiling, and it holds without a window.
    assert tr.window_char_budget(WINDOW, 0, 5000) == 5000
    assert tr.window_char_budget(WINDOW, 0, 10 ** 9) == int((WINDOW - 1024) * 3.0)
    assert tr.window_char_budget(None, 0, 5000) == 5000 and tr.window_char_budget(None, 0, 0) == 0
    for ignored in (None, -1, 2.5, True, "5000"):
        assert tr.window_char_budget(WINDOW, 0, ignored) == tr.window_char_budget(WINDOW, 0)
        assert tr.window_char_budget(None, 0, ignored) is None


def test_the_cap_after_a_refusal():
    # 20,023 tokens against 16,384; 10,000 of them prompt and tools (36,000 characters).
    # 5,277 of the 10,023 history tokens have to go for the request to be a tenth under the window.
    assert tr.cap_after_refusal(30_000, 36_000, 20_023, 16_384) == int(30_000 * (1 - (20_023 - 0.9 * 16_384) / 10_023))
    # The prompt and tools are never taken as more than nine tenths of the request.
    assert tr.cap_after_refusal(30_000, 10 ** 9, 20_000, 16_384) == 0
    assert tr.cap_after_refusal(30_000, 0, 16_385, 16_384) == int(30_000 * (1 - (16_385 - 0.9 * 16_384) / 16_385))
    # A cut is always at least a tenth, and without counts it is half.
    assert tr.cap_after_refusal(30_000, 0, 10, 10 ** 6) == 27_000
    assert tr.cap_after_refusal(30_000, 36_000, None, None) == 15_000
    assert tr.cap_after_refusal(30_000, 36_000, 20_023, None) == 15_000
    assert tr.cap_after_refusal(0, 0, 20_023, 16_384) == 0


def test_what_is_counted():
    typed = {"role": "user", "content": "abc"}
    said = {"role": "assistant", "content": [{"type": "text", "text": "x" * 40}]}
    call = {"role": "assistant", "content": [{"type": "tool_use", "id": "i", "name": "tool", "input": {"a": "b" * 30}}]}
    listed = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "i", "content": [
        {"type": "text", "text": "t" * 50}, {"type": "image", "source": {"data": "A" * 9000}},
        {"type": "other", "value": "v" * 70}, "bare"]}]}
    frame, wrap = tr._FIT_MESSAGE_FRAME_CHARS, tr._FIT_BLOCK_FRAME_CHARS
    assert tr.history_chars([typed]) == frame + 3
    assert tr.history_chars([said]) == frame + 40
    assert tr.history_chars([call]) == frame + wrap + 4 + len(json.dumps({"a": "b" * 30}))
    other = len(json.dumps({"type": "other", "value": "v" * 70}))
    assert tr.history_chars([listed]) == frame + wrap + 50 + other + 4      # the image is not text
    assert tr.history_chars([typed, said, call, listed]) == sum(
        tr.history_chars([m]) for m in (typed, said, call, listed))
    assert frame > 0 and wrap > 0


def test_the_per_result_limit_has_a_floor(overhead):
    # Almost no room: results are cut to the floor first, not to nothing.
    messages = [{"role": "user", "content": "Inspect it."}, _call(0), _result(0, 9000)]
    del overhead
    tight = int((WINDOW - 1024 - 1000) * 3.6)       # leaves 1,000 tokens: 3,000 characters of room
    budget = tr.window_char_budget(WINDOW, tight)
    assert 2900 < budget <= 3000
    fitted = tr.fit_history_to_window(messages, WINDOW, tight)
    text = fitted[-1]["content"][0]["content"]
    assert text == messages[-1]["content"][0]["content"][:2000] + tr._fit_note(2000, 9000)


def test_older_results_are_stubbed_one_at_a_time_before_the_newest(overhead):
    messages = [{"role": "user", "content": "Inspect all of them."}]
    for i in range(8):
        messages += [_call(i), _result(i, 5000)]
    budget = tr.window_char_budget(WINDOW, overhead)
    fitted = tr.fit_history_to_window(messages, WINDOW, overhead)
    assert tr.history_chars(fitted) <= budget and _paired(fitted) and len(fitted) == len(messages)
    sizes = _result_sizes(fitted)
    stub = len(_words(5000, 0)[:600] + tr._fit_note(600, 5000))
    cut = [s for s in sizes if s != 5000]
    assert cut and set(cut) == {stub}
    assert sizes == [stub] * len(cut) + [5000] * (8 - len(cut))      # oldest first, newest whole
    # One fewer stub would not have fit: nothing is cut that did not need to be.
    assert tr.history_chars(fitted) + (5000 - stub) > budget


def test_two_results_in_the_newest_message_are_not_both_stubbed(overhead):
    budget = tr.window_char_budget(WINDOW, overhead)
    messages = [{"role": "user", "content": "Inspect both."},
                {"role": "assistant", "content": [
                    {"type": "tool_use", "id": "a", "name": "tool", "input": {}},
                    {"type": "tool_use", "id": "b", "name": "tool", "input": {}}]},
                {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": "a", "content": _words(30_000, 1)},
                    {"type": "tool_result", "tool_use_id": "b", "content": _words(30_000, 2)}]}]
    fitted = tr.fit_history_to_window(messages, WINDOW, overhead)
    assert tr.history_chars(fitted) <= budget and _paired(fitted)
    first, second = _result_sizes(fitted)
    assert first < 1000 and second > budget // 2


def test_a_text_block_inside_a_list_result_is_cut(overhead):
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}}
    messages = [{"role": "user", "content": "Capture it."}, _call(0),
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "call_0", "content": [
                    {"type": "text", "text": _words(60_000)}, image]}]}]
    fitted = tr.fit_history_to_window(messages, WINDOW, overhead)
    assert tr.history_chars(fitted) <= tr.window_char_budget(WINDOW, overhead)
    parts = fitted[-1]["content"][0]["content"]
    assert parts[1] == image and "kept the first" in parts[0]["text"]
    assert messages[-1]["content"][0]["content"][0]["text"] == _words(60_000)


def _tasks(count, result_chars=500):
    messages = []
    for task in range(count):
        messages.append({"role": "user", "content": "Task %d: %s" % (task, _words(2400, task))})
        messages += [_call(task), _result(task, result_chars)]
        messages.append({"role": "assistant", "content": [{"type": "text", "text": _words(1800, task)}]})
    return messages


def test_earlier_tasks_are_dropped_at_a_typed_message_and_the_rest_is_whole(overhead):
    messages = _tasks(12)
    messages[-2] = _result(11, 4000)
    budget = tr.window_char_budget(WINDOW, overhead)
    assert tr.history_chars(messages) > budget
    fitted = tr.fit_history_to_window(messages, WINDOW, overhead)
    assert tr.history_chars(fitted) <= budget and _paired(fitted)
    assert 0 < len(fitted) < len(messages) and len(fitted) % 4 == 0
    # What is kept is the end of the conversation, uncut, starting where the artist typed.
    assert fitted == messages[-len(fitted):]
    assert fitted[0]["content"].startswith("Task ")
    # One more task would not have fit.
    assert tr.history_chars(messages[-len(fitted) - 4:]) > budget


def test_a_task_of_many_small_calls_loses_its_oldest_calls_in_pairs(overhead):
    messages = [{"role": "user", "content": "Set all of them."}]
    for i in range(160):
        messages += [_call(i, "houdini_set_parm"), _result(i, 60)]
    budget = tr.window_char_budget(WINDOW, overhead)
    assert tr.history_chars(messages) > budget
    fitted = tr.fit_history_to_window(messages, WINDOW, overhead)
    assert tr.history_chars(fitted) <= budget and _paired(fitted)
    assert fitted[0] == messages[0] and fitted[-1] == messages[-1]
    assert len(fitted) % 2 == 1 and fitted[1:] == messages[-(len(fitted) - 1):]
    assert tr.history_chars(fitted) + tr.history_chars(messages[1:3]) > budget


def test_the_last_message_is_never_dropped():
    for messages in (_session(), _tasks(6), [{"role": "user", "content": "w" * 200_000}],
                     _session() + [{"role": "user", "content": "And now?"}]):
        for window, overhead_chars in ((WINDOW, 10 ** 9), (1, 0), (2048, 0)):
            fitted = tr.fit_history_to_window(messages, window, overhead_chars)
            assert fitted and _paired(fitted)
            assert fitted[-1].get("role") == messages[-1].get("role")
            if isinstance(messages[-1]["content"], str):
                assert fitted[-1] == messages[-1]
            assert fitted[0]["role"] == "user" and isinstance(fitted[0]["content"], str)


def test_with_no_room_at_all_the_question_and_the_newest_pair_are_sent():
    messages = _session()
    for fitted in (tr.fit_history_to_window(messages, WINDOW, 10 ** 9),
                   tr.fit_history_to_window(messages, None, 0, 0)):
        assert len(fitted) == 3 and _paired(fitted)
        assert fitted[0] == messages[0] and fitted[1] == messages[-2]
        assert fitted[2]["content"][0]["tool_use_id"] == "call_4"


@pytest.mark.parametrize("messages", [
    None, [], "text", [None, 3, "x"], [{"role": "user"}], [{"role": "user", "content": [None, 3, {}]}],
    [{"role": "user", "content": [{"type": "tool_result", "content": [None, 3, {"type": "text"}]}]}],
    [{"role": "user", "content": [{"type": "tool_result", "content": 12345}]}],
    [{"role": "assistant", "content": [{"type": "tool_use"}]}, {"role": "user", "content": "x" * 99_000}],
])
def test_malformed_history_never_raises(messages):
    tr.fit_history_to_window(messages, WINDOW, 0)
    tr.fit_history_to_window(messages, 1, 10 ** 9)
    tr.fit_history_to_window(messages, WINDOW, 0, 10)
    tr.fit_history_to_window(messages, None, 0, 0)


def test_a_long_history_is_fitted_quickly(overhead):
    import time
    messages = [{"role": "user", "content": "Set all of them."}]
    for i in range(1000):
        messages += [_call(i), _result(i, 700)]
    started = time.perf_counter()
    fitted = tr.fit_history_to_window(messages, WINDOW, overhead)
    assert time.perf_counter() - started < 1.0
    assert tr.history_chars(fitted) <= tr.window_char_budget(WINDOW, overhead)


# ---------------------------------------------------------------------------
# The worker: what is sent, and what happens when the service refuses it
# ---------------------------------------------------------------------------

_METHODS = ("_conversation_loop", "_messages_for_send", "_refit_after_overflow", "_fit_roster_to_window")


def _worker_methods():
    """The worker's methods, compiled from source: the module needs a Qt
    binding to import and the stock interpreter has none."""
    source = Path(__file__).parents[1] / "python/synapse/panel/claude_worker.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    found = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in _METHODS]
    assert sorted(n.name for n in found) == sorted(_METHODS)
    constants = [n for n in tree.body if isinstance(n, ast.Assign)
                 and getattr(n.targets[0], "id", "") in ("_OVERFLOW_REFITS", "_NOT_LOADED_SOURCE")]
    assert len(constants) == 2
    found = constants + found
    ns = {"USAGE_SINK": None, "_MAX_TOOL_ITERATIONS": 400, "logger": Mock(), "json": json,
          "_SHORT_ROSTER_NOTE": " [short roster]", "_window_too_small": lambda *a: None,
          "__package__": "synapse.panel", "__name__": "synapse.panel.claude_worker"}
    exec(compile(ast.Module(body=found, type_ignores=[]), str(source), "exec"), ns)
    assert ns["_OVERFLOW_REFITS"] == 3
    return ns


class _Service:
    """A model service with a context window. It counts a request the way a
    server does: everything that is sent, the system prompt and tool schemas at
    3.6 characters a token and the conversation at ``density`` (3.1 measured
    live on a tool result), and it refuses one that is too large, as llama.cpp
    does."""

    def __init__(self, window, replies, density=3.1, reported=True, source="reported by the service",
                 numbers=True, assumed=False):
        self.window, self.replies, self.density = window, list(replies), density
        self.reported, self.source, self.numbers, self.assumed = reported, source, numbers, assumed
        self.accepted, self.refused = [], []

    def small_window_assumed(self):
        return self.assumed

    def context_window(self):
        return self.reported if self.reported is not True else self.window

    def context_window_source(self):
        return self.source

    def tokens(self, messages, tools, system):
        from synapse.panel.providers.nemotron_provider import _to_openai_messages, _to_openai_tools
        fixed = len(json.dumps(_to_openai_messages([], system))) + len(json.dumps(_to_openai_tools(tools)))
        talk = len(json.dumps(_to_openai_messages(messages, ""))) - len(json.dumps(_to_openai_messages([], "")))
        return int(fixed / 3.6 + talk / self.density)

    def stream(self, *, messages, tools, system, **_):
        count = self.tokens(messages, tools, system)
        if count > self.window:
            self.refused.append(count)
            if self.numbers:
                raise ContextWindowExceeded("too large", count, self.window)
            raise ContextWindowExceeded("too large")
        self.accepted.append((count, copy.deepcopy(messages)))
        return self.replies.pop(0)


def _worker(service, messages, results, system, tools):
    ns = _worker_methods()
    worker = types.SimpleNamespace(
        _abort=False, _messages=copy.deepcopy(messages), _tools=tools, _system=system,
        _provider=service, activity_changed=Mock(), token_received=Mock(), tool_status=Mock())
    worker.log = ns["logger"]
    for name in ("_messages_for_send", "_refit_after_overflow", "_fit_roster_to_window"):
        setattr(worker, name, functools.partial(ns[name], worker))
    results = list(results)
    worker._execute_tool_block = lambda block: {
        "type": "tool_result", "tool_use_id": block["id"], "content": results.pop(0)}
    worker._tools = worker._fit_roster_to_window(tools)      # as run() does, before the loop
    return worker, functools.partial(ns["_conversation_loop"], worker, "test-key")


def _use(i, name="synapse_inspect_node", node="/stage/n"):
    return ("tool_use", [{"type": "tool_use", "id": "call_%d" % i, "name": name, "input": {"node": node}}])


_DONE = ("end_turn", [{"type": "text", "text": "Done."}])


@pytest.fixture()
def panel(monkeypatch):
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_ALLOWLIST", raising=False)
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_MODE", raising=False)
    from synapse.panel.tool_bridge import get_anthropic_tools_for_worker
    system, _, _ = _overhead()
    return system, get_anthropic_tools_for_worker()


def test_the_live_session_completes_without_a_refusal(panel):
    """Build, then a large inspect result, then the answer; then a second task."""
    system, tools = panel
    service = _Service(WINDOW, [_use(0, "synapse_light_by_role"), _use(1), _DONE])
    worker, run = _worker(service, [{"role": "user", "content": "Add a key light on the sphere."}],
                          [_words(2000), _words(32_000, 5)], system, tools)
    run()
    assert service.refused == [] and len(service.accepted) == 3
    assert service.accepted[-1][0] <= WINDOW
    # What is stored is whole; what was sent was cut.
    assert _result_sizes(worker._messages) == [2000, 32_000]
    # The newest result is sent, cut (12-09: the append-only view may have
    # summarized the build before it into its history note).
    # Cut to the reply budget (panel/model_reply.REPLY_BUDGET_CHARS), structurally.
    assert 0 < _result_sizes(service.accepted[-1][1])[-1] <= 2000 + 200
    assert worker._messages[-1]["content"][0]["text"] == "Done."
    # The next task, same conversation, as the panel starts it.
    service.replies = [_use(2, "synapse_recall"), _DONE]
    stored = worker._messages + [{"role": "user", "content": "Why is the key light here?"}]
    worker2, run2 = _worker(service, stored, ["The key light shapes the sphere."], system, tools)
    run2()
    assert service.refused == [] and worker2._messages[-1]["content"][0]["text"] == "Done."


def test_without_the_fit_that_session_is_refused(panel):
    """The same session on a worker that sends its history whole: the failure seen live."""
    system, tools = panel
    service = _Service(WINDOW, [_use(0, "synapse_light_by_role"), _use(1), _DONE])
    worker, run = _worker(service, [{"role": "user", "content": "Add a key light on the sphere."}],
                          [_words(2000), _words(32_000, 5)], system, tools)
    worker._messages_for_send = lambda system: worker._messages
    worker._refit_after_overflow = lambda exc, tries: False
    with pytest.raises(ModelRequestFailed):
        run()
    assert len(service.refused) == 1 and service.refused[0] > WINDOW


def test_the_recorded_window_is_what_makes_the_fit_run(panel):
    system, tools = panel
    service = _Service(WINDOW, [])
    worker, _ = _worker(service, _session(), [], system, tools)
    assert worker._window == WINDOW and len(worker._tools) < len(tools)
    sent = worker._messages_for_send(system)
    assert sent is not worker._messages and service.tokens(sent, worker._tools, system) <= WINDOW
    assert worker._messages == _session()
    del worker._window                      # a caller that skipped the roster fit
    assert worker._messages_for_send(system) is worker._messages


@pytest.mark.parametrize("density", [1.1, 1.7, 2.4])
def test_dense_text_is_refused_then_fits(panel, density):
    """The estimate is 3 characters a token. Lists of numbers run near 1. The
    service's own count corrects the fit, and the task completes."""
    system, tools = panel
    # Two different nodes: an identical read repeated is answered without
    # running (panel/progress_watch.py), which is not under test here.
    service = _Service(WINDOW, [_use(0), _use(1, node="/stage/m"), _DONE], density=density)
    worker, run = _worker(service, [{"role": "user", "content": "Read the point positions."}],
                          [_words(9000, 1), _words(9000, 2)], system, tools)
    run()
    assert worker._messages[-1]["content"][0]["text"] == "Done."
    assert len(service.accepted) == 3 and all(count <= WINDOW for count, _ in service.accepted)
    assert len(service.refused) <= 3 * 2                  # at most three refits a request
    # With each result cut to the 2,000-char reply budget, a two-call task fits
    # even near 1 character a token; when it does not, the refusal path above holds.
    assert worker._fit_cap_chars is None                  # a cap is for the request that was refused
    assert _result_sizes(worker._messages) == [9000, 9000]
    for _, sent in service.accepted:
        assert _paired(sent) and _opens_with(sent, "Read the point positions.")


def test_many_small_calls_fit_after_one_refusal(panel):
    system, tools = panel
    calls = 150
    service = _Service(WINDOW, [_use(i, "houdini_set_parm") for i in range(calls)] + [_DONE])
    worker, run = _worker(service, [{"role": "user", "content": "Set all of them."}],
                          ['{"status": "ok", "parm": "tx"}'] * calls, system, tools)
    run()
    assert worker._messages[-1]["content"][0]["text"] == "Done."
    assert len(service.accepted) == calls + 1 and all(count <= WINDOW for count, _ in service.accepted)
    assert len(worker._messages) == 2 * calls + 2          # stored whole
    assert len(service.accepted[-1][1]) < len(worker._messages)
    for _, sent in service.accepted:
        assert _paired(sent) and _opens_with(sent, "Set all of them.")


def test_a_window_nobody_reported_is_learned_from_the_refusal(panel):
    """A service that reports no window gets the whole roster and the whole
    history. Its refusal names the window, and the history is fitted to it."""
    system, tools = panel
    service = _Service(10 ** 6, [_use(0), _DONE], reported=None)
    worker, run = _worker(service, [{"role": "user", "content": "Inspect the light."}],
                          [_words(60_000)], system, tools)
    # A window that holds the full roster and 6,000 tokens more, not a 19,000-token result as well.
    window = service.window = service.tokens(worker._messages, worker._tools, system) + 6000
    assert worker._window is None and len(worker._tools) == len(tools)
    run()
    assert worker._window == window and 1 <= len(service.refused) <= 3
    assert service.refused[0] > window and service.accepted[-1][0] <= window
    assert worker._messages[-1]["content"][0]["text"] == "Done."
    assert _result_sizes(worker._messages) == [60_000]
    assert 2000 <= _result_sizes(service.accepted[-1][1])[0] < 60_000


def test_a_model_that_is_not_loaded_yet_is_not_cut_to_its_placeholder(panel):
    """A cold local model reports a default of 4,096, not its window."""
    system, tools = panel
    service = _Service(32_768, [_DONE], reported=4096, source="ollama default, model not loaded yet")
    stored = _tasks(2) + [{"role": "user", "content": "And the third?"}]
    worker, run = _worker(service, stored, [], system, tools)
    assert worker._window is None
    run()
    assert service.refused == [] and service.accepted[0][1] == stored
    # The same figure, when the service really reports it, does fit the history.
    real = _Service(4096, [], reported=4096)
    worker, _ = _worker(real, stored, [], system, tools)
    assert worker._window == 4096 and worker._messages_for_send(system) is not worker._messages


def test_a_cap_from_one_refusal_does_not_starve_the_next_request(panel, monkeypatch):
    """One request is refused and cut hard. The requests after it are fitted
    to the window again, not to that cap. (The per-request fit, which windows
    above history_view.MAX_WINDOW_TOKENS keep. The append-only view keeps a
    refusal's compaction: tests/test_history_prefix_stable.py.)"""
    from synapse.panel import history_view
    monkeypatch.setattr(history_view, "MAX_WINDOW_TOKENS", 0)
    system, tools = panel
    # Three different nodes: a third identical read ends the turn (L4, panel/progress_watch.py).
    service = _Service(WINDOW, [_use(i, node="/stage/n%d" % i) for i in range(3)] + [_DONE])
    base = service.tokens
    seen = []

    def tokens(messages, tools_, system_):
        seen.append(1)
        count = base(messages, tools_, system_)
        # The second request only, 2,500 tokens over the window: sized from the
        # window, not from the size of the prompt and roster.
        return count + (max(0, WINDOW + 2500 - count) if len(seen) == 2 else 0)
    service.tokens = tokens
    worker, run = _worker(service, [{"role": "user", "content": "Inspect three nodes."}],
                          [_words(3000, 1), _words(3000, 2), _words(3000, 3)], system, tools)
    run()
    assert len(service.refused) == 1 and len(service.accepted) == 4
    assert _result_sizes(service.accepted[1][1])[0] < 3000          # the refused request, sent cut
    assert service.accepted[-1][1] == worker._messages[:-1]         # the later ones, whole
    assert worker._fit_cap_chars is None


def test_a_refusal_without_counts_halves_what_was_sent(panel, monkeypatch):
    """The per-request fit (windows above history_view.MAX_WINDOW_TOKENS).
    The append-only view's refusals: tests/test_history_prefix_stable.py."""
    from synapse.panel import history_view
    monkeypatch.setattr(history_view, "MAX_WINDOW_TOKENS", 0)
    system, tools = panel
    service = _Service(WINDOW, [], numbers=False)
    service.tokens = lambda *a: WINDOW + 1                   # nothing ever fits
    worker, run = _worker(service, _tasks(12), [], system, tools)
    sizes = []
    send = worker._messages_for_send

    def recording(system_):
        sent = send(system_)
        sizes.append(tr.history_chars(sent))
        return sent
    worker._messages_for_send = recording
    with pytest.raises(ContextWindowExceeded):
        run()
    assert 2 <= len(service.refused) == len(sizes) <= 4     # the first send and at most three refits
    assert sizes[1] <= sizes[0] // 2 and all(later < earlier for earlier, later in zip(sizes, sizes[1:]))
    # No window either: what was sent is still halved.
    blind = _Service(WINDOW, [], reported=None, numbers=False)
    blind.tokens = lambda *a: WINDOW + 1
    worker, run = _worker(blind, _tasks(12), [], system, tools)
    with pytest.raises(ContextWindowExceeded):
        run()
    assert 2 <= len(blind.refused) <= 4 and worker._window is None


def test_a_request_with_nothing_left_to_cut_is_sent_once(panel):
    """A typed question larger than the window cannot be cut. It is refused
    once and reported, not sent four times."""
    system, tools = panel
    service = _Service(WINDOW, [])
    worker, run = _worker(service, [{"role": "user", "content": _words(90_000)}], [], system, tools)
    with pytest.raises(ContextWindowExceeded):
        run()
    assert len(service.refused) == 1


def test_a_stopped_task_is_not_sent_again(panel):
    system, tools = panel
    # Dense enough that the first request is refused whatever the prompt size
    # (12-09: at 1.0 it fit once the small prompt and the 2,000-char cut at
    # send shrank it).
    service = _Service(WINDOW, [], density=0.25)
    worker, run = _worker(service, _session(), [], system, tools)
    refuse = service.stream

    def stream(**kwargs):
        worker._abort = True                    # the artist pressed Stop while the request was out
        return refuse(**kwargs)
    service.stream = stream
    with pytest.raises(ContextWindowExceeded):
        run()
    assert len(service.refused) == 1


def test_the_refit_decides_from_the_refusal_alone(panel):
    system, tools = panel
    service = _Service(WINDOW, [])
    worker, _ = _worker(service, _session(), [], system, tools)
    refit = worker._refit_after_overflow
    over = ContextWindowExceeded("SECRET-TEXT from the service", 20_000, WINDOW)
    assert refit(over, 0) is False                           # nothing was sent yet
    worker._messages_for_send(system)
    assert refit(ModelRequestFailed("x"), 0) is False
    assert refit(over, 3) is False and refit(over, 2) is True
    # The refusal's words are not logged; the two counts are.
    logged = " ".join(repr(call) for call in worker.log.info.call_args_list)
    assert "SECRET-TEXT" not in logged and "20000" in logged


def test_an_assumed_window_shortens_the_roster_but_cuts_no_history(panel):
    """A local endpoint whose window nobody reports is treated as small for
    the roster. Its history is not cut to that guess: a large model keeps
    all of it, and a small one says so itself."""
    system, tools = panel
    stored = _session(big=60_000)
    large = _Service(131_072, [_DONE], reported=None, source=None, assumed=True)
    worker, run = _worker(large, stored, [], system, tools)
    assert worker._window is None and len(worker._tools) < len(tools)
    run()
    assert large.refused == [] and large.accepted[0][1] == stored
    small = _Service(WINDOW, [_DONE], reported=None, source=None, assumed=True)
    worker, run = _worker(small, stored, [], system, tools)
    run()
    assert len(small.refused) == 1 and worker._window == WINDOW
    assert small.accepted[0][0] <= WINDOW and small.accepted[0][1][0] == stored[0]


def test_the_placeholder_wording_is_the_provider_s():
    from synapse.panel.providers import ollama_provider as op
    marker = _worker_methods()["_NOT_LOADED_SOURCE"]
    assert marker and marker in Path(op.__file__).read_text(encoding="utf-8")


def test_any_other_failure_is_not_sent_again(panel):
    system, tools = panel
    service = _Service(WINDOW, [])
    attempts = []

    def stream(**kwargs):
        attempts.append(1)
        raise ModelRequestFailed("Model service error 500.")
    service.stream = stream
    worker, run = _worker(service, _session(), [], system, tools)
    with pytest.raises(ModelRequestFailed):
        run()
    assert attempts == [1]


# ---------------------------------------------------------------------------
# The provider names a refusal for size, in SYNAPSE's words
# ---------------------------------------------------------------------------

def _response(status, body):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    return types.SimpleNamespace(status=status, read=io.BytesIO(raw).read)


_REFUSAL = {"error": {"code": 400, "type": "exceed_context_size_error", "n_prompt_tokens": 20023,
                      "n_ctx": 16384, "message": "request (20023 tokens) exceeds SECRET-TEXT"}}


def test_a_context_refusal_is_recognised():
    from synapse.panel.providers import nemotron_provider as np
    assert np._context_overflow(_response(400, _REFUSAL)) == (20023, 16384)
    assert np._context_overflow(_response(413, _REFUSAL)) == (20023, 16384)
    message = np._overflow_message((20023, 16384))
    assert "20,023 tokens against 16,384" in message and "context window" in message
    assert "SECRET-TEXT" not in message and "exceeds" not in message
    assert np._context_overflow(_response(400, {"error": {"code": "context_length_exceeded"}})) == (None, None)
    assert "tokens" not in np._overflow_message((None, None))
    # A long body is still read, and no more than 65,536 bytes are asked for.
    long = {"error": dict(_REFUSAL["error"], message="m" * 30_000)}
    assert np._context_overflow(_response(400, long)) == (20023, 16384)
    asked = []
    raw = json.dumps(_REFUSAL).encode("utf-8")
    np._context_overflow(types.SimpleNamespace(status=400, read=lambda *n: asked.append(n) or raw))
    assert asked == [(65536,)]
    # A request exactly the size of the window is refused by some servers.
    same = {"error": dict(_REFUSAL["error"], n_prompt_tokens=16384)}
    assert np._context_overflow(_response(400, same)) == (16384, 16384)


@pytest.mark.parametrize("status,body", [
    (400, {"error": {"type": "invalid_request_error", "message": "context"}}),
    (400, b"not json"), (400, b""), (400, []), (400, {"error": "exceed_context_size_error"}),
    (400, {"error": {"type": ["exceed_context_size_error"]}}),
    (401, _REFUSAL), (500, _REFUSAL), (200, _REFUSAL),
])
def test_any_other_refusal_keeps_the_plain_message(status, body):
    from synapse.panel.providers import nemotron_provider as np
    assert np._context_overflow(_response(status, body)) is None


@pytest.mark.parametrize("request_tokens,window_tokens", [
    ("<b>9</b>", 16384), (20023, True), (10 ** 3900, 16384), (20023, 10 ** 12), (5, 16384),
    (16383, 16384), (-1, 16384), (20023.5, 16384), (20023, 0), (None, None),
])
def test_figures_that_make_no_sense_are_not_repeated(request_tokens, window_tokens):
    from synapse.panel.providers import nemotron_provider as np
    body = {"error": {"type": "exceed_context_size_error", "n_prompt_tokens": request_tokens, "n_ctx": window_tokens}}
    raw = json.dumps(body).encode("utf-8")
    over = np._context_overflow(types.SimpleNamespace(status=400, read=lambda n=-1: raw))
    assert over == (None, None)
    assert len(np._overflow_message(over)) < 250


def test_the_provider_raises_the_named_refusal_before_the_plain_one():
    """stream() asks ``_context_overflow`` about every refusal and raises
    ContextWindowExceeded with both counts. Read from source: the call sits
    behind the model-access guard, which a test cannot pass without a rule file."""
    from synapse.panel.providers import nemotron_provider as np
    tree = ast.parse(Path(np.__file__).read_text(encoding="utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "NemotronProvider")
    stream = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "stream")
    refused = next(n for n in ast.walk(stream) if isinstance(n, ast.If)
                   and ast.unparse(n.test) == "response.status != 200")
    assert ast.unparse(refused.body[0]) == "over = _context_overflow(response)"
    named = refused.body[1]
    assert isinstance(named, ast.If) and ast.unparse(named.test) == "over is not None"
    raised = [n for n in named.body if isinstance(n, ast.Raise)]
    assert [ast.unparse(n.exc) for n in raised] == [
        "ContextWindowExceeded(_overflow_message(over), over[0], over[1])"]
    assert isinstance(refused.body[2], ast.Raise) and "ModelRequestFailed(" in ast.unparse(refused.body[2])
    assert issubclass(ContextWindowExceeded, ModelRequestFailed)
    raised = ContextWindowExceeded("words", 20023, 16384)
    assert (str(raised), raised.request_tokens, raised.window_tokens) == ("words", 20023, 16384)
