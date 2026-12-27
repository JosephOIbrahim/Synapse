"""What a small-window model is sent: an append-only view of the conversation.

12-09 measurement (llama.cpp log, 15 panel prompts, 179 model requests, a
16,384-token window): in 111 requests the server's prompt cache missed. In 106
of them the prompt first differed more than 8,000 tokens in, after the system
prompt and the tool roster. The history after them was being rewritten. Each
request refitted the WHOLE stored conversation to the window
(core.tool_results.fit_history_to_window): once it ran over, the oldest results
were stubbed and the oldest calls dropped one at a time, so the start of the
history changed on every round and the server read about 4,000 tokens again
each time (about 344 s of 416 s of prompt reading).

This module keeps the prompt's start fixed. What is sent is:

    [history note]? + the stored messages from ``cut`` on, each tool result
    cut once, the same way every time, to ``per_result`` characters

Between compactions nothing already sent changes: the next request is the
previous one plus what was appended. When the estimate reaches the high-water
mark (``HIGH_WATER`` of the room the history has), one compaction moves ``cut``
forward to bring it down to ``TARGET`` of that room, and the messages before
``cut`` become a short, fixed history note. The newest call and its results
are never cut away.

The room is the window less the reply reserve and the system prompt plus tool
schemas, which are sent with every request and are not counted as history.
For the /stage prompt and the 15-tool short roster that is about 9,700 tokens
measured (the first request in the log), so a 16,384-token window leaves
about 5,600 tokens of history.

The view outlives the worker: the panel builds a new worker for every request
the artist sends, and the view that worker builds would otherwise start over.
The compaction points and the scene lines (below) are kept in this module,
each checked against a hash of the stored messages it covers. The stored
conversation is never changed here; a model with a larger window still gets
all of it.

Both are kept per conversation. The panel gives the worker no conversation id,
and two chats can hold the same words ("make a sphere" at index 0), so the
words cannot name one. A view gets an id here instead: the id of the
conversation whose stored messages, as this module last saw them, are a
strict prefix of the ones it is given (the longest such, the newest on a tie),
or a new id. A worker records what it sent at every request and, through
``finish``, what it handed back to the panel, so the next request the artist
sends finds its conversation again. A new chat, a chat after a restart, or
one this module has forgotten gets a new id: its earlier messages go without
their scene lines, and nothing from another chat is ever added.

Scene lines: the panel's system prompt carries the network, selection, frame
and file at send. They change between requests, and the system prompt comes
first, so every change made the server read the whole prompt again. On this
path the worker takes them out of the system prompt and the view adds them to
the artist's message they were sent with, where they stay the same from then on.

No Qt, no hou.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import uuid

logger = logging.getLogger(__name__)

#: Compact when the history estimate passes this share of its room.
HIGH_WATER = 0.85
#: A compaction brings the history estimate down to this share of its room.
TARGET = 0.50
#: Windows up to this many tokens get the view. Larger ones (cloud models) keep
#: the per-request fit: their sessions rarely reach the budget.
MAX_WINDOW_TOKENS = 32_768
#: Tokens kept free for the reply (as core.tool_results).
REPLY_TOKENS = 1024
#: Characters per token the estimate starts from, until the server's own count
#: is known (as core.tool_results: 3.0 for history, 3.6 for the prompt and tools).
HISTORY_CHARS_PER_TOKEN = 3.0
OVERHEAD_CHARS_PER_TOKEN = 3.6
#: The per-result cut, as a share of the window in characters at 3.0 a token,
#: rounded down to a thousand so a few characters more or less of system
#: prompt never moves it.
PER_RESULT_SHARE = 0.2
MIN_PER_RESULT = 2000
STUB_PER_RESULT = 600
#: The history note's list of earlier calls is kept under this many characters.
NOTE_MAX_CHARS = 2400

NOTE_PREFIX = "[SYNAPSE history note]"
#: User-role text SYNAPSE writes itself (claude_worker._publish_terminal_messages).
#: Not something the artist typed: no scene line rides it, and a history note
#: lists it as a note, not as an ask.
GENERATED_PREFIXES = ("[SYNAPSE task status]", NOTE_PREFIX)
#: How the endings SYNAPSE writes in the assistant's place begin: the
#: no-progress and repeat stops (progress_watch.closing_text), and the round,
#: time and token caps (claude_worker._closing_line). The writers build their
#: text from these. 5.105.7 seat run: sent back as history, the stop message
#: was copied by the model, which ended later requests with it.
STOP_PREFIX = "I stopped without finishing this request: "
CAP_PREFIX = "I stopped here: this request "
#: Begins the ending of a turn whose reply hit the length limit in the middle of a call.
CUT_PREFIX = "The response limit cut off my "
#: Begins a reply SYNAPSE wrote in place of one that claimed work nothing did
#: (truth_gate.replacement).
WITHHELD_PREFIX = "The model's reply was left out: "
#: The key on a stored ending's text block: ``{"nodes": [paths left in the
#: scene]}``. Never sent: ``neutral_endings`` rebuilds the block.
ENDING_KEY = "_synapse_ending"
#: The key on a stored reply that names the model that wrote it. Never sent.
MODEL_KEY = "_synapse_model"
#: The key on a stored message for the lines SYNAPSE showed under it ("Check: ...", "We hit
#: a snag: ..."): ``[{"text", "by"}]``, ``by`` being "reply" for a line that ended the reply
#: itself, "panel" for one of its own and "ask" for a question SYNAPSE put to the artist. A reopened chat draws them. Never sent.
#: A question about a held change also has "held", the change itself, until it is answered.
LINES_KEY = "_synapse_lines"
_PRIVATE_KEYS = (MODEL_KEY, LINES_KEY)
#: What the panel says when a task stops or fails. The worker stores the same words.
STOPPED_LINE = "Stopped this task. An operation already sent to Houdini may still be finishing."
#: Kept in the chat of the scene the request was asked in. The scene open now gets :func:`left_said`.
LEFT_LINE = "Stopped this task, because another scene was opened. What it had done until then is in this scene, if it was saved."
ERROR_LINE = "We hit a snag: %s"
NO_ERROR_TEXT = "The task ended before completion."
#: What the model is sent in an ending's place.
ENDED_TEXT = "[SYNAPSE ended this turn here. The request above is unfinished.]"
#: What the model is sent in the place of a recipe's receipt, which closed the
#: turn (scene_recipes/panel_turn.py). The tool result before it has the detail.
RECEIPT_TEXT = "[SYNAPSE ended this turn here with its receipt. The build is in the scene.]"
RECEIPT_FAILED_TEXT = ("[SYNAPSE ended this turn here with its receipt. The build did not finish, "
                       "and part of it may be in the scene.]")
NOT_BUILT_TEXT = "[SYNAPSE ended this turn here with its receipt. Nothing was built.]"
#: What the model is sent for the change list that followed its reply, when
#: the list was all the message held. Beside a reply, nothing is sent for it.
TURN_TEXT = "[SYNAPSE listed this turn's changes for the artist here.]"
_TURN_RECEIPT = re.compile(r"\s*### (Changes this turn in |Not checked\nSYNAPSE could not read )")
#: A receipt whose mark is gone (a reloaded session, or the model's own copy).
_RECEIPT = re.compile(r"\s*### [^\n]+\n(Built, |Not confirmed as built\. Reason: |Not built\. )")
SCENE_PREFIX = "[Scene when this was sent]"
_ENDINGS = (ENDED_TEXT, RECEIPT_TEXT, RECEIPT_FAILED_TEXT, NOT_BUILT_TEXT, TURN_TEXT)
_SCENE_HEADING = "## Current Scene Context"

_lock = threading.Lock()
#: Compaction records, newest first:
#: {"conversation", "digest", "cut", "note", "lines", "per_result", "window"}.
_RECORDS: list = []
#: Scene lines by conversation id -> {(index, digest of the artist message): text}.
_SCENES: dict = {}
#: Where each conversation was last seen, by id -> (message count, digest of
#: those messages). Least recently seen first.
_CONVERSATIONS: dict = {}
#: The last calibration, by window: server tokens / estimated tokens.
_SCALES: dict = {}
_MAX_RECORDS = 16
_MAX_SCENES = 256
_MAX_CONVERSATIONS = 64


def ending_block(text, nodes=()):
    """The text block to store for an ending SYNAPSE wrote."""
    return {"type": "text", "text": text, ENDING_KEY: {"nodes": list(nodes)}}


def receipt_block(text, outcome):
    """The text block to store for a recipe's receipt."""
    return {"type": "text", "text": text, ENDING_KEY: {"nodes": [], "receipt": outcome}}


def name_the_model(messages, start, model):
    """Store which model wrote each reply from ``start`` on. A reply that holds only
    SYNAPSE's own text gets no name, and neither does one that has a name already."""
    if not (isinstance(model, str) and model):
        return
    for i in range(start, len(messages)):
        message = messages[i]
        if not isinstance(message, dict) or message.get("role") != "assistant" or MODEL_KEY in message:
            continue
        content = message.get("content")
        if isinstance(content, list) and all(isinstance(b, dict) and ENDING_KEY in b for b in content):
            continue
        messages[i] = dict(message, **{MODEL_KEY: model})


def keep_line(messages, text, by="reply", held=None):
    """Store a line the artist was shown after the newest message, so a reopened chat
    shows it too. Nothing is stored in an empty chat."""
    text = text.strip() if isinstance(text, str) else ""
    if not text or not messages or not isinstance(messages[-1], dict):
        return
    last = messages[-1]
    line = {"text": text, "by": by, **({"held": held} if held else {})}
    messages[-1] = dict(last, **{LINES_KEY: lines_of(last) + [line]})


def held_in(messages):
    """The change that the chat's newest question is still waiting on, or None. A question
    with a message after it was passed by."""
    if not messages:
        return None
    held = next((line["held"] for line in reversed(lines_of(messages[-1])) if line.get("held")), None)
    return held if isinstance(held, dict) and isinstance(held.get("values"), dict) else None


def answer_held(messages) -> bool:
    """The question was answered or dropped: its line stays, and nothing waits on it. True
    when the chat changed."""
    if held_in(messages) is None:
        return False
    messages[-1] = dict(messages[-1], **{LINES_KEY: [
        {k: v for k, v in line.items() if k != "held"} for line in lines_of(messages[-1])]})
    return True


def lines_of(message):
    """The lines stored with a message; anything that is not one is left out."""
    lines = message.get(LINES_KEY) if isinstance(message, dict) else None
    return [line for line in lines if isinstance(line, dict) and isinstance(line.get("text"), str)
            and line["text"].strip()] if isinstance(lines, list) else []


def keep_ending(messages, text, said):
    """Store an ending SYNAPSE wrote in the newest reply, or as a reply of its own when
    the model said nothing (``said`` False)."""
    if said:
        messages[-1] = dict(messages[-1], content=list(messages[-1]["content"]) + [ending_block(text)])
    else:
        messages.append({"role": "assistant", "content": [ending_block(text)]})


def said_blocks(blocks, shown):
    """A reply's blocks with its text as it was shown, for a reply ``truth_gate`` kept in
    part off screen: stored whole, the claim came back when the chat was reopened."""
    kept, said = [], False
    for block in blocks:
        if block.get("type") != "text":
            kept.append(block)
        elif not said and shown.strip():
            kept.append(dict(block, text=shown))
            said = True
    return kept


def keep_turn_receipt(messages, text):
    """Store a turn's change list at the end of the reply it followed."""
    block = receipt_block(text, "turn")
    last = messages[-1] if messages else {}
    if last.get("role") != "assistant":
        messages.append({"role": "assistant", "content": [block]})
        return
    said = last.get("content")
    said = [{"type": "text", "text": said}] if isinstance(said, str) else list(said or ())
    messages[-1] = dict(last, content=said + [block])


def _neutral_text(text, mark=None):
    """What to send in place of ``text``, or None when it is not an ending.
    Without a mark (an older save, or the model's own copy) the nodes
    are not known, so none are named."""
    if isinstance(mark, dict) and mark.get("receipt") == "held":
        return text         # it says what was not done, which a later request needs
    if (mark.get("receipt") == "turn" if isinstance(mark, dict)
            else isinstance(text, str) and _TURN_RECEIPT.match(text)):
        return TURN_TEXT
    if isinstance(mark, dict) and "receipt" in mark:
        if mark["receipt"] == "refused":
            return NOT_BUILT_TEXT
        return RECEIPT_FAILED_TEXT if mark["receipt"] == "failed" else RECEIPT_TEXT
    receipt = _RECEIPT.match(text) if not isinstance(mark, dict) and isinstance(text, str) else None
    if receipt:
        return (RECEIPT_TEXT if receipt.group(1).startswith("Built") else
                NOT_BUILT_TEXT if receipt.group(1).startswith("Not built") else RECEIPT_FAILED_TEXT)
    if not isinstance(mark, dict) and not (
            isinstance(text, str) and text.lstrip().startswith((STOP_PREFIX, CAP_PREFIX, CUT_PREFIX, WITHHELD_PREFIX))):
        return None
    nodes = [str(n) for n in (mark.get("nodes") or ())] if isinstance(mark, dict) else []
    if not nodes:
        return ENDED_TEXT
    more = " and %d more" % (len(nodes) - 8) if len(nodes) > 8 else ""
    return "%s\nNodes left in the scene: %s%s." % (ENDED_TEXT, ", ".join(nodes[:8]), more)


def _neutral_message(message):
    """``message`` with each SYNAPSE-written ending replaced and none of SYNAPSE's own keys, or itself."""
    if not isinstance(message, dict):
        return message
    if any(key in message for key in _PRIVATE_KEYS):
        message = {k: v for k, v in message.items() if k not in _PRIVATE_KEYS}
    if message.get("role") != "assistant":
        return message
    content = message.get("content")
    if isinstance(content, str):
        text = _neutral_text(content)
        return message if text is None else dict(message, content=text)
    if not isinstance(content, list):
        return message
    blocks = []
    for block in content:
        text = (_neutral_text(block.get("text"), block.get(ENDING_KEY))
                if isinstance(block, dict) and block.get("type") == "text" else None)
        blocks.append(block if text is None else {"type": "text", "text": text})
    if all(new is old for new, old in zip(blocks, content)):
        return message
    listed = {"type": "text", "text": TURN_TEXT}
    return dict(message, content=[b for b in blocks if b != listed] or [listed])


def neutral_endings(messages):
    """``messages`` as a model is sent them: every ending SYNAPSE wrote becomes
    ``ENDED_TEXT``, and no reply carries its model's name. The worker applies this to every request, last, whatever
    the provider or window. The same list when there is none; the replacement
    depends only on the stored block, so it is the same on every request."""
    from synapse.panel.own_line import for_the_model
    sent = [_neutral_message(m) for m in for_the_model(messages)]
    return messages if all(new is old for new, old in zip(sent, messages)) else sent


def applies(window) -> bool:
    """True when a model with this window is sent the append-only view."""
    return (isinstance(window, int) and not isinstance(window, bool)
            and 0 < window <= MAX_WINDOW_TOKENS)


def split_scene(system):
    """``(system without the scene block, scene block)``; the block is None when
    the prompt has none (any prompt the panel did not build)."""
    if not isinstance(system, str) or _SCENE_HEADING not in system:
        return system, None
    start = system.index(_SCENE_HEADING)
    # The heading is followed by one blank line, then the "- " lines.
    body = start + len(_SCENE_HEADING)
    while system.startswith("\n", body):
        body += 1
    end = system.find("\n\n", body)
    block = system[start:] if end < 0 else system[start:end]
    before = system[:start].rstrip("\n")
    after = "" if end < 0 else system[end:].lstrip("\n")
    rest = before + ("\n\n" + after if after and before else after)
    lines = [ln[2:] if ln.startswith("- ") else ln
             for ln in block.splitlines()[1:] if ln.strip()]
    return rest, "; ".join(lines)


def with_scene_line(system, line):
    """``system`` with one more line at the end of its scene block; unchanged without a block."""
    if not line or not isinstance(system, str) or _SCENE_HEADING not in system:
        return system
    body = system.index(_SCENE_HEADING) + len(_SCENE_HEADING)
    while system.startswith("\n", body):
        body += 1
    end = system.find("\n\n", body)
    end = len(system.rstrip("\n")) if end < 0 else end
    return "%s\n- %s%s" % (system[:end], line, system[end:])


def reset():
    """Forget every record (tests)."""
    with _lock:
        _RECORDS.clear()
        _SCENES.clear()
        _CONVERSATIONS.clear()
        _SCALES.clear()


def _digest(messages):
    # A line can be added under a reply that was already seen; the chat is still the same one.
    messages = [{k: v for k, v in m.items() if k != LINES_KEY} if isinstance(m, dict) and LINES_KEY in m else m
                for m in messages] if isinstance(messages, list) else messages
    return hashlib.sha256(
        json.dumps(messages, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _find_conversation(messages):
    """The id of the conversation ``messages`` continues, or None. See the
    module docstring."""
    with _lock:
        seen = list(_CONVERSATIONS.items())
    best, digests = None, {}
    for conversation, (count, digest) in seen:      # least recently seen first
        if count >= len(messages):
            continue
        if count not in digests:
            digests[count] = _digest(messages[:count])
        if digests[count] == digest and (best is None or count >= best[0]):
            best = (count, conversation)
    return best[1] if best else None


def _seen(conversation, messages):
    """Record where ``conversation`` is now: ``messages``, all of them."""
    mark = (len(messages), _digest(messages))
    with _lock:
        _CONVERSATIONS.pop(conversation, None)
        _CONVERSATIONS[conversation] = mark
        while len(_CONVERSATIONS) > _MAX_CONVERSATIONS:
            forgotten = next(iter(_CONVERSATIONS))
            del _CONVERSATIONS[forgotten]
            _SCENES.pop(forgotten, None)


#: What the model reads of one tool result on this path: the reply budget
#: (panel/model_reply.REPLY_BUDGET_CHARS). A 9,000-char result in about
#: 6,600 chars of history room forced a compaction every time.
REPLY_PER_RESULT = 2000


def _budgeted(messages, index):
    """The message at ``index`` with each tool result cut to the reply budget,
    structurally (panel/model_reply.budget). Deterministic, so a result is cut
    the same way on every request and the prompt prefix holds."""
    message = messages[index]
    content = message.get("content") if isinstance(message, dict) else None
    if not (isinstance(message, dict) and message.get("role") == "user" and isinstance(content, list)
            and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content)):
        return message
    try:
        from synapse.panel.model_reply import shape_tool_results
        prior = messages[index - 1] if index > 0 and isinstance(messages[index - 1], dict) else {}
        calls = [b for b in prior.get("content") or () if isinstance(b, dict)
                 and b.get("type") == "tool_use"] if isinstance(prior.get("content"), list) else []
        blocks = shape_tool_results(content, small_window=True, calls=calls)
    except Exception:  # noqa: BLE001 -- the plain per-result cut still applies
        logger.debug("history view: structured reply budget skipped", exc_info=True)
        return message
    return message if blocks == content else dict(message, content=blocks)


def _per_result(window):
    """The per-result cut. Every window the view applies to (up to
    ``MAX_WINDOW_TOKENS``) gets ``REPLY_PER_RESULT``; the window share is kept
    for any larger one."""
    if applies(window):
        return REPLY_PER_RESULT
    return max(MIN_PER_RESULT, int(window * HISTORY_CHARS_PER_TOKEN * PER_RESULT_SHARE) // 1000 * 1000)


def _is_generated(text):
    return isinstance(text, str) and text.lstrip().startswith(GENERATED_PREFIXES)


def _is_typed(message):
    """A message the artist sent: plain text, or blocks (text and an attached
    image) with no tool result among them. Text SYNAPSE wrote itself
    (``GENERATED_PREFIXES``) is not."""
    if not (isinstance(message, dict) and message.get("role") == "user"):
        return False
    content = message.get("content")
    if isinstance(content, str):
        return not _is_generated(content)
    return (isinstance(content, list) and bool(content)
            and not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content))


def _typed_text(message):
    content = message.get("content")
    if isinstance(content, str):
        return content
    text = " ".join(str(b.get("text") or "") for b in content
                    if isinstance(b, dict) and b.get("type") == "text").strip()
    images = sum(1 for b in content if isinstance(b, dict) and b.get("type") == "image")
    return text + (" [%d image%s attached]" % (images, "" if images == 1 else "s") if images else "")


def _clip(text, limit):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


_BEFORE = re.compile(r'"value_before": (?:"(?:[^"\\]|\\.)*"|\[[^\]]*\]|\{[^}]*\}|[^,}]+)')


def _value_before(text):
    """What a write says the setting held before, for the note that replaces its result."""
    found = _BEFORE.search(text) if isinstance(text, str) else None
    return _clip(found.group(0), 120) if found else ""


def _note_lines(messages, start, stop):
    """One fixed line per thing in ``messages[start:stop]`` worth remembering."""
    lines = []
    for index in range(start, stop):
        message = _neutral_message(messages[index])
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        role = message.get("role")
        if _is_typed(message):
            lines.append(("ask", 'Artist asked: "%s"' % _clip(_typed_text(message), 1500)))
            continue
        if role == "user" and _is_generated(content):
            if not content.lstrip().startswith(NOTE_PREFIX):
                lines.append(("note", "Note: %s" % _clip(content, 200)))
            continue
        if not isinstance(content, list):
            continue
        if role == "assistant":
            texts = [str(b.get("text") or "") for b in content
                     if isinstance(b, dict) and b.get("type") == "text"]
            said = " ".join(t for t in texts if not t.startswith(_ENDINGS)).strip()
            if said:
                lines.append(("said", 'You said: "%s"' % _clip(said, 160)))
            lines.extend(("note", "Note: %s" % _clip(t, 400)) for t in texts if t.startswith(_ENDINGS))
            results = {}
            following = messages[index + 1] if index + 1 < len(messages) else None
            if isinstance(following, dict) and isinstance(following.get("content"), list):
                for block in following["content"]:
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        results[block.get("tool_use_id")] = block
            for block in content:
                if not (isinstance(block, dict) and block.get("type") == "tool_use"):
                    continue
                args = _clip(json.dumps(block.get("input") or {}, sort_keys=True, default=str), 140)
                result = results.get(block.get("id"))
                if result is None:
                    outcome = "no result"
                else:
                    text = result.get("content")
                    if isinstance(text, list):
                        text = " ".join(str(p.get("text") or "") for p in text
                                        if isinstance(p, dict) and p.get("type") == "text")
                    outcome = ("failed: " if result.get("is_error") else "ok: ") + _clip(text or "", 110)
                    before = _value_before(text)
                    if before and before not in outcome:
                        outcome += " " + before
                lines.append(("call", "%s %s -> %s" % (block.get("name"), args, outcome)))
        elif role == "user":
            said = " ".join(str(b.get("text") or "") for b in content
                            if isinstance(b, dict) and b.get("type") == "text").strip()
            if said and not said.startswith(NOTE_PREFIX):
                lines.append(("note", "Note: %s" % _clip(said, 200)))
    return lines


def _note_text(lines, elided):
    """The history note for these lines. Keeps the newest lines under
    ``NOTE_MAX_CHARS``, and always the newest request the artist typed."""
    kept, total = [], 0
    newest_ask = next((i for i in range(len(lines) - 1, -1, -1) if lines[i][0] == "ask"), None)
    for i in range(len(lines) - 1, -1, -1):
        kind, text = lines[i]
        if kind == "ask" and i != newest_ask:
            text = _clip(text, 300)
        size = len(text) + 3
        if total + size > NOTE_MAX_CHARS and i != newest_ask:
            continue
        kept.append(text)
        total += size
    kept.reverse()
    dropped = len(lines) - len(kept)
    head = ("%s So the conversation fits this model's context window, its first %d messages "
            "are not sent; this is what they held, oldest first%s:"
            % (NOTE_PREFIX, elided, (" (%d older lines left out)" % dropped) if dropped else ""))
    tail = ("Everything after this note is sent in full. Do not repeat a call listed here "
            "unless the current request needs a value it did not show.")
    return "\n".join([head] + ["- " + line for line in kept] + [tail])


class HistoryView:
    """The append-only view for one worker. See the module docstring."""

    def __init__(self, window, overhead_chars, conversation=None):
        self.window = window
        #: Which conversation this is (module docstring); found on first use.
        self.conversation = conversation
        self.overhead_chars = max(int(overhead_chars or 0), 0)
        self.per_result = _per_result(window)
        self.cut = 0
        self.note = None
        self.lines = []
        self.compactions = 0
        self.scale = _SCALES.get(window, 1.0)
        self._shortened = {}
        self._last_sent = None

    # -- the record that outlives the worker ------------------------------

    def _conversation_for(self, messages):
        if self.conversation is None:
            self.conversation = _find_conversation(messages) or uuid.uuid4().hex
        return self.conversation

    def adopt(self, messages):
        """Take up the newest compaction this conversation already had."""
        conversation = self._conversation_for(messages)
        with _lock:
            records = list(_RECORDS)
        for record in records:
            if (record.get("conversation") != conversation or record["window"] != self.window
                    or record["cut"] > len(messages)):
                continue
            if _digest(messages[:record["cut"]]) == record["digest"]:
                self.cut, self.note = record["cut"], record["note"]
                self.lines, self.per_result = list(record["lines"]), record["per_result"]
                return True
        return False

    def _remember(self, messages):
        record = {"conversation": self._conversation_for(messages),
                  "digest": _digest(messages[:self.cut]), "cut": self.cut, "note": self.note,
                  "lines": list(self.lines), "per_result": self.per_result, "window": self.window}
        with _lock:
            _RECORDS.insert(0, record)
            del _RECORDS[_MAX_RECORDS:]

    def add_scene(self, messages, scene):
        """Keep ``scene`` with the newest message when the artist typed it.
        That message has not been sent yet, so the scene is the one it is
        sent with: it replaces any earlier one at that place in this
        conversation (a request sent again after a failure)."""
        conversation = self._conversation_for(messages)
        if not scene or not messages or not _is_typed(messages[-1]):
            return
        key = (len(messages) - 1, _digest(messages[-1]))
        with _lock:
            _SCENES.setdefault(conversation, {})[key] = scene
            # Too many: forget whole conversations, least recently seen first,
            # never this one (its messages are being sent now).
            total = sum(len(scenes) for scenes in _SCENES.values())
            for other in [c for c in _CONVERSATIONS if c != conversation] + \
                    [c for c in list(_SCENES) if c not in _CONVERSATIONS and c != conversation]:
                if total <= _MAX_SCENES:
                    break
                total -= len(_SCENES.pop(other, {}))

    def finish(self, messages):
        """Record the conversation as the worker hands it back to the panel,
        so the next request finds it (module docstring)."""
        _seen(self._conversation_for(messages), messages)

    # -- what is sent -------------------------------------------------------

    def _message(self, messages, index):
        message = messages[index]
        cached = self._shortened.get(index)
        if cached is not None and cached[0] is message:
            return cached[1]
        from synapse.core.tool_results import _shorten_results
        # An ending is replaced here too, so the size estimate counts what is sent.
        sent = _neutral_message(_budgeted(messages, index))
        sent = _shorten_results(sent, self.per_result)
        if _is_typed(message):
            # Resolve the conversation before taking the lock: _conversation_for
            # may call _find_conversation, which takes the same (non-reentrant) lock.
            conversation = self._conversation_for(messages)
            with _lock:
                scene = _SCENES.get(conversation, {}).get((index, _digest(message)))
            if scene:
                line = "%s %s" % (SCENE_PREFIX, scene)
                if isinstance(sent.get("content"), str):
                    sent = dict(sent, content="%s\n\n%s" % (sent["content"], line))
                else:   # an attached image: the scene rides as one more text block
                    sent = dict(sent, content=list(sent["content"]) + [{"type": "text", "text": line}])
        self._shortened[index] = (message, sent)
        return sent

    def _assemble(self, messages, cut, note):
        sent = [] if note is None else [{"role": "user", "content": [{"type": "text", "text": note}]}]
        return sent + [self._message(messages, i) for i in range(cut, len(messages))]

    def _history_tokens(self, sent):
        from synapse.core.tool_results import history_chars
        return self.scale * history_chars(sent) / HISTORY_CHARS_PER_TOKEN

    def _room(self):
        overhead = self.scale * self.overhead_chars / OVERHEAD_CHARS_PER_TOKEN
        return max(self.window - REPLY_TOKENS - overhead, 0.0)

    def request(self, messages):
        """The messages for the next request (a new list; ``messages`` is untouched)."""
        _seen(self._conversation_for(messages), messages)
        sent = self._assemble(messages, self.cut, self.note)
        room = self._room()
        if self._history_tokens(sent) > HIGH_WATER * room:
            if self.compact(messages, TARGET * room):
                sent = self._assemble(messages, self.cut, self.note)
        self._last_sent = sent
        return sent

    def compact(self, messages, target_tokens):
        """Move ``cut`` forward, once, to the first point where the history fits
        ``target_tokens``; at most to the newest assistant message. True when it moved."""
        last = max((i for i, m in enumerate(messages)
                    if isinstance(m, dict) and m.get("role") == "assistant"), default=-1)
        candidates = [i for i in range(self.cut + 1, last + 1)
                      if isinstance(messages[i], dict) and messages[i].get("role") == "assistant"]
        if not candidates:
            return False
        from synapse.core.tool_results import history_chars
        current = history_chars(self._assemble(messages, self.cut, self.note))
        base_lines = list(self.lines)
        chosen = None
        for cut in candidates:
            lines = base_lines + _note_lines(messages, self.cut, cut)
            note = _note_text(lines, cut)
            sent = self._assemble(messages, cut, note)
            chosen = (cut, note, lines, history_chars(sent))
            if self._history_tokens(sent) <= target_tokens:
                break
        if chosen[3] >= current:
            return False        # the note would cost as much as what it replaces
        self.cut, self.note, self.lines = chosen[:3]
        self.compactions += 1
        self._remember(messages)
        logger.info("Model window %d tokens: history compacted once; the first %d stored "
                    "messages are summarized (compaction %d this request)",
                    self.window, self.cut, self.compactions)
        return True

    # -- what the server said -----------------------------------------------

    def _estimate_total(self, sent):
        from synapse.core.tool_results import history_chars
        return (self.overhead_chars / OVERHEAD_CHARS_PER_TOKEN
                + history_chars(sent or []) / HISTORY_CHARS_PER_TOKEN)

    def accepted(self, usage):
        """Calibrate the estimate from the server's count of the request just sent."""
        tokens = usage.get("input_tokens") if isinstance(usage, dict) else None
        if not isinstance(tokens, int) or isinstance(tokens, bool) or tokens <= 0:
            return
        estimate = self._estimate_total(self._last_sent)
        if estimate <= 0 or tokens < 0.5 * estimate:
            return       # a count of new tokens only, not the whole prompt: not used
        self.scale = min(max(tokens / estimate, 0.3), 4.0)
        _SCALES[self.window] = self.scale

    def refused(self, messages, request_tokens, window_tokens):
        """The service refused the last request for size. Calibrate from its
        count and compact; when that sends nothing less, cut results shorter.
        Without a count, what is sent is halved. True when the next request
        will be smaller; False when nothing is left to cut."""
        from synapse.core.tool_results import history_chars
        last = self._last_sent or []
        before = history_chars(last)
        if isinstance(window_tokens, int) and window_tokens > 0 and window_tokens != self.window:
            self.window = window_tokens
        counted = isinstance(request_tokens, int) and request_tokens > 0
        estimate = self._estimate_total(last)
        if counted and estimate > 0:
            self.scale = min(max(request_tokens / estimate, self.scale), 8.0)
            _SCALES[self.window] = self.scale
        target = TARGET * self._room() if counted else 0.5 * self._history_tokens(last)
        self.compact(messages, target)
        if history_chars(self._assemble(messages, self.cut, self.note)) < before:
            return True
        kept = self.per_result
        while self.per_result > STUB_PER_RESULT:
            self.per_result = max(STUB_PER_RESULT, self.per_result // 2)
            self._shortened.clear()
            if history_chars(self._assemble(messages, self.cut, self.note)) < before:
                # Kept with no compaction too (cut 0): the next worker in
                # this conversation cuts results the same way.
                self._remember(messages)
                return True
        self.per_result = kept
        self._shortened.clear()
        return False


def left_said(line) -> str:
    """For the scene that was opened while ``line`` was still being worked on."""
    line = " ".join(str(line or "").split())
    line = line if len(line) <= 80 else line[:77].rstrip() + "..."
    return ("Stopped %s: another scene was opened while it ran. SYNAPSE changed nothing in this one for it. Ask again if you want it here."
            % ("\u201c%s\u201d" % line if line else "the last request"))
