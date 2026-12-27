"""NVIDIA / Nemotron provider — Anthropic-envelope streaming over the
OpenAI-compatible chat-completions API.

Reaches an OpenAI-compatible endpoint (NVIDIA NIM cloud by default,
``integrate.api.nvidia.com/v1``) with stdlib ``http.client`` — consistent with
the Anthropic + Gemini providers' raw transport, so **no ``openai`` SDK** is
added to Houdini's Python. Returns NORMALIZED Anthropic-shaped content blocks
(``text`` / ``tool_use``) so the worker loop + tool dispatch are unchanged.

Endpoint-agnostic — the same OpenAI shape serves NVIDIA NIM cloud, OpenRouter,
Ollama cloud, or a self-hosted vLLM/SGLang/NIM. Pick the endpoint with
``NVIDIA_BASE_URL``; the model id selects the backend model.

Nemotron 'reasoning' models stream ``<think>...</think>`` as ordinary content.
Reasoning is OFF by default (a ``detailed thinking off`` system directive) —
the agent loop is tool-heavy and reasoning can exhaust ``max_tokens`` before the
tool call is emitted. A stateful filter strips any ``<think>`` that still leaks,
from BOTH the visible stream AND the returned text block (so replayed history
stays clean). ``NVIDIA_EMIT_REASONING=true`` requests reasoning ON (no filter).

Remote egress: ``integrate.api.nvidia.com:443`` by default (docs/studio/EGRESS.md).
The API key leaves as the ``Authorization: Bearer`` header, never in the payload.
No Qt, no hou. (Pattern ported from Comfy-Cozy ``agent/llm/_nvidia.py``.)

J2 (2026-09-05): the request asks for the final ``usage`` chunk
(``stream_options.include_usage``) and the parser lands it on ``last_usage``
in the Anthropic-shaped vocabulary the worker's usage_sink reads; the model's
context window comes from ``model_facts`` here (Ollama asks its daemon).
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import re
import ssl
from urllib.parse import urlsplit

from synapse.core import loopback
from . import model_facts as _facts
from .base import StreamProvider
from synapse.model_access import (guarded_stream, stream_spec, before_stream_send, ModelRequestFailed,
                                  ContextWindowExceeded, ModelServerUnreachable)
from synapse.panel.connections import validate_endpoint

logger = logging.getLogger(__name__)

_DEFAULT_HOST = "integrate.api.nvidia.com"
_DEFAULT_BASE_PATH = "/v1"
_HTTP_TIMEOUT = 120

_REASONING_ON = "detailed thinking on"
_REASONING_OFF = "detailed thinking off"


def _emit_reasoning() -> bool:
    return os.environ.get("NVIDIA_EMIT_REASONING", "").strip().lower() in (
        "1", "true", "yes", "on")


def _endpoint():
    """(scheme, host, request_path) for the chat-completions call, honouring
    ``NVIDIA_BASE_URL`` (default NVIDIA NIM cloud). The scheme is preserved so a
    plaintext self-hosted endpoint (``http://localhost:8000``) connects over HTTP,
    not TLS. An all-slash path (``https://host/``) collapses to the ``/v1``
    default instead of dropping it."""
    base = os.environ.get("NVIDIA_BASE_URL", "").strip()
    if not base:
        return "https", _DEFAULT_HOST, _DEFAULT_BASE_PATH + "/chat/completions"
    parts = urlsplit(base if "//" in base else "https://" + base)
    scheme = parts.scheme or "https"
    host = parts.netloc or _DEFAULT_HOST
    # rstrip FIRST so '/' collapses to '' → falls back to /v1 (a host-only base
    # with a trailing slash must not lose the version prefix).
    path = parts.path.rstrip("/") or _DEFAULT_BASE_PATH
    return scheme, host, path + "/chat/completions"


class _ThinkFilter:
    """Strip ``<think>...</think>`` spans from a streamed text sequence. Stateful
    across chunks (a tag can straddle a chunk boundary). ``feed`` returns the
    visible remainder; reasoning text is dropped entirely."""

    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self) -> None:
        self._in_think = False
        self._buf = ""

    def feed(self, text: str) -> str:
        self._buf += text
        out = []
        while self._buf:
            if not self._in_think:
                i = self._buf.find(self.OPEN)
                if i == -1:
                    keep = self._tail_len(self._buf, self.OPEN)
                    out.append(self._buf[: len(self._buf) - keep])
                    self._buf = self._buf[len(self._buf) - keep:]
                    break
                out.append(self._buf[:i])
                self._buf = self._buf[i + len(self.OPEN):]
                self._in_think = True
            else:
                j = self._buf.find(self.CLOSE)
                if j == -1:
                    keep = self._tail_len(self._buf, self.CLOSE)
                    self._buf = self._buf[len(self._buf) - keep:]
                    break
                self._buf = self._buf[j + len(self.CLOSE):]
                self._in_think = False
        return "".join(out)

    @staticmethod
    def _tail_len(s: str, tag: str) -> int:
        """Length of the longest suffix of ``s`` that is a prefix of ``tag``."""
        for k in range(min(len(s), len(tag) - 1), 0, -1):
            if tag.startswith(s[-k:]):
                return k
        return 0

    def flush(self):
        """At stream end: surface any buffered remainder that is NOT inside a
        think span (e.g. a held-back partial-tag tail like a literal '<thi' that
        never became '<think>'). If a ``<think>`` was left unclosed (the model was
        truncated mid-reasoning), the buffer is reasoning — dropped, and the
        caller is told via the returned ``unclosed`` flag. Idempotent."""
        unclosed = self._in_think
        out = "" if unclosed else self._buf
        self._buf = ""
        self._in_think = False
        return out, unclosed


#: Most of a refusal body this module reads. The body is never shown or logged.
_REFUSAL_BODY_BYTES = 65536
#: A service saying that the model, or the server as it was started, takes no tools:
#: Ollama ("does not support tools"), llama.cpp ("tools param requires --jinja flag"),
#: vLLM ("tool choice requires --enable-auto-tool-choice") and relays ("no endpoints
#: found that support tool use"). A complaint about one tool's own schema is none of these.
_ABOUT_TOOLS = re.compile(
    r"(?:not|n't) support (?:the )?(?:use of )?(?:tools?|function)\b|tools? (?:use |calling )?(?:is|are) not supported"
    r"|tools? (?:param|choice)\b.{0,20} requires? --|no endpoints found that support tool", re.I)
#: No real model has a window or a request this large; a larger figure is not repeated.
_MAX_TOKEN_FIGURE = 10 ** 9


def _token_figure(value):
    if isinstance(value, int) and not isinstance(value, bool) and 0 < value <= _MAX_TOKEN_FIGURE:
        return value
    return None


def _context_overflow(response):
    """``(request_tokens, window_tokens)`` when a refused request was larger than
    the model's context window, else None. A refusal that is about tools marks
    the response (``synapse_no_tools``). Both numbers are None unless the
    service gave both and the request is not the smaller.

    Reads the OpenAI-style error body a llama.cpp server sends
    (``error.type == "exceed_context_size_error"`` with ``n_prompt_tokens`` and
    ``n_ctx``) and the ``context_length_exceeded`` code other services use. Only
    the error kind and the two bounded whole numbers leave this function; the
    body's text is not kept (model_access.ModelRequestFailed carries SYNAPSE's
    words only)."""
    try:
        status = getattr(response, "status", None)
        if status not in (400, 404, 413, 422, 500, 501):
            return None
        body = json.loads(response.read(_REFUSAL_BODY_BYTES).decode("utf-8", "replace"))
        error = body.get("error") if isinstance(body, dict) else None
        message = error.get("message") if isinstance(error, dict) else error
        if isinstance(message, str) and _ABOUT_TOOLS.search(message):
            response.synapse_no_tools = True    # only the kind leaves; the words are SYNAPSE's
        if not isinstance(error, dict) or status not in (400, 413):
            return None
        kinds = (error.get("type"), error.get("code"))
        if not any(isinstance(kind, str) and kind in ("exceed_context_size_error", "context_length_exceeded")
                   for kind in kinds):
            return None
        request, window = _token_figure(error.get("n_prompt_tokens")), _token_figure(error.get("n_ctx"))
        if request is None or window is None or request < window:
            return (None, None)
        return (request, window)
    except (ValueError, TypeError, AttributeError, OSError, http.client.HTTPException):
        return None             # an unreadable body: the caller reports the status alone


def _overflow_message(over):
    request, window = over
    size = " ({:,} tokens against {:,})".format(request, window) if request and window else ""
    return ("This request is larger than the model's context window%s, and shortening the "
            "conversation did not make it fit. Load the model with a larger context, or start "
            "a new conversation." % size)


_NO_TOOLS = ("Model service error %s. The service says this model cannot use tools here, and SYNAPSE needs them. "
             "Choose a model with tool support in Connect models. If you started the server yourself, "
             "check that tool use is switched on.")


def _status_message(status):
    """SYNAPSE's words for a refusal that is not a context overflow. A 404 is a
    model name or address the service does not know, not a service limit."""
    if status == 404:
        return ("Model service error 404. The service did not find this model or address. "
                "Check the model name and the address in Connect models.")
    if status == 401:
        return ("Model service error 401. The service did not accept the key. Enter it again "
                "in Connect models, then send again.")
    if status == 403:
        return ("Model service error 403. This key is not allowed to use this model. Check the key "
                "and the model in Connect models.")
    if status == 429:
        return ("Model service error 429. The service is limiting requests. Wait a minute, then send "
                "again.")
    if isinstance(status, int) and status >= 500:
        return ("Model service error %s. Check model access and service limits. If the model server "
                "is on this computer, restart it, then send again." % status)
    return "Model service error %s. Check model access and service limits." % status


def _to_openai_tools(tools):
    """Anthropic ``{name, description, input_schema}`` → OpenAI function tools."""
    out = []
    for tdef in tools or []:
        out.append({
            "type": "function",
            "function": {
                "name": tdef.get("name", ""),
                "description": tdef.get("description", ""),
                "parameters": tdef.get("input_schema") or {"type": "object", "properties": {}},
            },
        })
    return out


#: TT-7: leads the text of a tool message whose Anthropic tool_result had
#: ``is_error`` set. A result with misses but no error stays unprefixed, as on
#: the Anthropic path (is_error False, the misses note leads the payload).
TOOL_ERROR_PREFIX = "ERROR: this tool call failed.\n"


def _stringify(content):
    """Anthropic tool_result content → a plain string for an OpenAI tool message."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for blk in content:
            if isinstance(blk, dict):
                parts.append(blk.get("text", "") if blk.get("type") == "text" else json.dumps(blk))
            else:
                parts.append(str(blk))
        return "\n".join(parts)
    return "" if content is None else str(content)


def _image_part(block):
    source = block.get("source") or {}
    if source.get("type") == "base64" and source.get("media_type") in (
            "image/png", "image/jpeg", "image/gif", "image/webp") and isinstance(source.get("data"), str):
        return {"type": "image_url", "image_url": {
            "url": "data:%s;base64,%s" % (source["media_type"], source["data"])}}
    raise ValueError("This image format cannot be sent to the selected service. Capture or attach a supported image.")


#: llama.cpp ``timings`` fields kept for the turn ledger (2026-12-12, ML
#: report item 2): tokens actually evaluated vs taken from the prompt cache,
#: and the server's own milliseconds. Other servers send no ``timings``.
_TIMING_FIELDS = ("prompt_n", "prompt_ms", "cache_n", "predicted_n", "predicted_ms")


def _timings_from_llamacpp(timings):
    """llama.cpp's ``timings`` object -> the numeric fields above, or None."""
    if not isinstance(timings, dict):
        return None
    out = {}
    for key in _TIMING_FIELDS:
        value = timings.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            out[key] = round(value, 3) if isinstance(value, float) else value
    return out or None


def _usage_from_openai(usage):
    """OpenAI ``usage`` (``prompt_tokens`` / ``completion_tokens``) → the
    Anthropic-shaped ``last_usage`` dict, or ``None`` when nothing genuine was
    reported. Only ``int``-and-not-``bool`` values land (the anthropic
    ``_merge_usage`` guard); a partial receipt keeps only its real fields."""
    if not isinstance(usage, dict):
        return None
    out = {}
    for src, dst in (("prompt_tokens", "input_tokens"),
                     ("completion_tokens", "output_tokens")):
        value = usage.get(src)
        if isinstance(value, int) and not isinstance(value, bool):
            out[dst] = value
    return out or None


_USE_DEFAULT_DIRECTIVE = object()   # sentinel: None is a real value ("no directive")
_NOT_LOOKED_UP = object()           # J2: context facts not yet looked up on this instance


def _to_openai_messages(messages, system, directive=_USE_DEFAULT_DIRECTIVE):
    """Anthropic messages → OpenAI ``messages`` (role/content + tool_calls /
    tool results), with the reasoning ``directive`` merged into the system turn.
    Default = Nemotron's on/off toggle; ``None`` ⇒ no directive (Ollama/Custom
    backends where 'detailed thinking on/off' is meaningless)."""
    if directive is _USE_DEFAULT_DIRECTIVE:
        directive = _REASONING_ON if _emit_reasoning() else _REASONING_OFF
    parts = [p for p in (directive, system) if p]
    out = []
    if parts:
        out.append({"role": "system", "content": "\n".join(parts)})

    for msg in messages or []:
        role = msg.get("role", "user")
        content = msg.get("content")
        if isinstance(content, str):
            out.append({"role": role, "content": content})
            continue
        if not isinstance(content, list):
            out.append({"role": role, "content": "" if content is None else str(content)})
            continue

        text_parts, tool_calls, tool_results = [], [], []
        user_parts, tool_images = [], []
        for blk in content:
            if not isinstance(blk, dict):
                text_parts.append(str(blk))
                user_parts.append({"type": "text", "text": str(blk)})
                continue
            btype = blk.get("type")
            if btype == "text":
                text_parts.append(blk.get("text", ""))
                user_parts.append({"type": "text", "text": blk.get("text", "")})
            elif btype == "image":
                if role != "user":
                    raise ValueError("This service cannot replay an assistant image. Start a new conversation with the image attached.")
                user_parts.append(_image_part(blk))
            elif btype == "tool_use":
                tool_calls.append({
                    "id": blk.get("id", ""),
                    "type": "function",
                    "function": {
                        "name": blk.get("name", ""),
                        "arguments": json.dumps(blk.get("input", {}) or {}),
                    },
                })
            elif btype == "tool_result":
                result_content = blk.get("content")
                if isinstance(result_content, list):
                    images = [part for part in result_content if isinstance(part, dict) and part.get("type") == "image"]
                    if images:
                        tool_images.append({"type": "text", "text": "Images returned by tool " + str(blk.get("tool_use_id", ""))})
                        tool_images.extend(_image_part(part) for part in images)
                        result_content = [part for part in result_content if part not in images]
                text = _stringify(result_content)
                if blk.get("is_error"):
                    # TT-7: an OpenAI tool message has no error flag, so the
                    # failure has to be in the text or it reads as success.
                    text = TOOL_ERROR_PREFIX + text
                tool_results.append({
                    "role": "tool",
                    "tool_call_id": blk.get("tool_use_id", ""),
                    "content": text,
                })

        if role == "assistant":
            entry = {"role": "assistant", "content": "".join(text_parts) or None}
            if tool_calls:
                entry["tool_calls"] = tool_calls
            out.append(entry)
        else:  # user — tool_results become standalone tool messages
            if user_parts:
                content = user_parts if any(part["type"] == "image_url" for part in user_parts) else "".join(text_parts)
                out.append({"role": "user", "content": content})
            out.extend(tool_results)
            if tool_images:
                # OpenAI tool messages take text. Actual images belong to a
                # following user content block, never a JSON string of pixels.
                out.append({"role": "user", "content": tool_images})
    return out


class NemotronProvider(StreamProvider):
    """Streams NVIDIA Nemotron (OpenAI chat-completions) into the Anthropic envelope."""

    id = "nemotron"

    #: J2: ask the endpoint to append a final ``usage`` chunk to the stream
    #: (``stream_options: {include_usage: true}``). Ollama 0.33.2 honours it
    #: (verified live 2026-09-05: the last chunk is ``{choices: [], usage:
    #: {prompt_tokens, completion_tokens, total_tokens}}``; without it no chunk
    #: carries usage). NVIDIA NIM honours it too — probed ONCE live on
    #: 2026-09-05 (nvidia/nemotron-3-super-120b-a12b, max_tokens 4, real key):
    #: HTTP 200, ``last_usage == {'input_tokens': 23, 'output_tokens': 4}``,
    #: so the default holds for Nemotron. An endpoint that 400s on the field
    #: gets ``False`` on its subclass, and the face then says
    #: "prompt/completion not reported by <id>" instead of a number.
    _SEND_STREAM_OPTIONS = True

    def __init__(self, model: str, max_tokens: int) -> None:
        self._model = model
        self._max_tokens = max_tokens
        self._ctx_facts = _NOT_LOOKED_UP    # J2: (window, source) once looked up

    @property
    def model_identity(self) -> str:
        return self._model

    def resolve_key(self):
        # Ensure the project .env is loaded into os.environ. host.auth does this
        # at import (_load_dotenv), but a Nemotron-first session may never touch
        # the Anthropic path — so a key placed ONLY in <repo>/.env would be
        # missed without this. Import for its side-effect; never raise.
        try:
            import synapse.host.auth  # noqa: F401 — side-effect: loads <repo>/.env
        except Exception:
            pass
        v = os.environ.get("NVIDIA_API_KEY")
        if v and v.strip():
            return v.strip()
        # A self-hosted endpoint may need no key — only treat as unconfigured
        # when the default cloud host is in play.
        _scheme, host, _path = _endpoint()
        if host != _DEFAULT_HOST:
            return "not-needed"
        return None

    def key_error_message(self) -> str:
        return (
            "No NVIDIA API key found. Set NVIDIA_API_KEY (nvapi-...) at the SYSTEM "
            "level so Houdini inherits it, then relaunch Houdini:  "
            'setx NVIDIA_API_KEY "nvapi-..."  '
            "(a terminal-scoped `set` won't carry into Houdini on Windows). "
            "Point NVIDIA_BASE_URL at a self-hosted endpoint to skip the key."
        )

    # ------------------------------------------------------------------
    # Subclass hooks (OllamaProvider / CustomProvider reuse the transport +
    # SSE parser + <think> filter; only endpoint and directive differ)
    # ------------------------------------------------------------------

    def _get_endpoint(self):
        """``(scheme, host, request_path)`` for the chat-completions call."""
        return _endpoint()

    def _sampling_params(self):
        """Extra sampling fields for the request body (``{}`` ⇒ the endpoint's
        own defaults). Nemotron and Ollama send none; CustomProvider sends
        what the artist configured."""
        return {}

    def _system_directive(self):
        """Reasoning directive merged into the system turn (``None`` ⇒ none).
        Nemotron-specific — backends without the on/off toggle return None."""
        return _REASONING_ON if _emit_reasoning() else _REASONING_OFF

    # ------------------------------------------------------------------
    # J2: context window — worker thread only, once per instance
    # ------------------------------------------------------------------

    def _context_facts(self):
        """``(window, source)`` or ``None``, looked up ONCE per instance.
        Nemotron / Custom read the documented table (``model_facts``, keyed by
        provider id + model id); Ollama overrides this to ask its daemon."""
        if self._ctx_facts is _NOT_LOOKED_UP:
            self._ctx_facts = _facts.context_window(self.id, self._model)
        return self._ctx_facts

    def context_window(self):
        facts = self._context_facts()
        return facts[0] if facts else None

    def context_window_source(self):
        facts = self._context_facts()
        return facts[1] if facts else None

    # ------------------------------------------------------------------
    # Streaming request
    # ------------------------------------------------------------------

    def _request_body(self, model, messages, tools, system):
        """The chat-completions request body (no I/O; tested directly)."""
        body = {
            "model": model,
            "max_tokens": self._max_tokens,
            "stream": True,
            "messages": _to_openai_messages(
                messages, system, directive=self._system_directive()),
        }
        body.update(self._sampling_params())
        if self._SEND_STREAM_OPTIONS:
            # J2: the final chunk then carries ``usage`` (with choices == []).
            body["stream_options"] = {"include_usage": True}
        otools = _to_openai_tools(tools)
        if otools:
            body["tools"] = otools
        return body

    @guarded_stream
    def stream(self, *, messages, tools, system, api_key, emit_token, should_abort):
        # Reset the per-call usage record BEFORE the request so a failed call
        # can never surface the previous call's numbers as its own (J2; the
        # anthropic_provider idiom).
        self.last_usage = None
        self.last_timings = None   # same rule as last_usage: never the previous call's
        self.last_cut = {}         # tool_use id -> why its arguments are not the model's whole call
        body = self._request_body(stream_spec(self).model, messages, tools, system)

        payload = json.dumps(body).encode("utf-8")
        endpoint = validate_endpoint(stream_spec(self).endpoint)
        scheme, host, path = endpoint.scheme, endpoint.netloc, endpoint.path

        if scheme == "http":   # plaintext self-hosted (vLLM/Ollama default posture)
            conn = http.client.HTTPConnection(host, timeout=_HTTP_TIMEOUT)
        else:
            ctx = ssl.create_default_context()
            conn = http.client.HTTPSConnection(host, timeout=_HTTP_TIMEOUT, context=ctx)
        loopback.direct(conn)                       # "localhost" is the address that was checked
        try:
            headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
            if api_key and api_key != "not-needed":
                headers["Authorization"] = "Bearer %s" % api_key
            before_stream_send(self, api_key, payload, "%s://%s%s" % (scheme, host, path))
            try:
                conn.request("POST", path, body=payload, headers=headers)
            except ssl.SSLError:
                raise
            except OSError:
                if getattr(conn, "sock", None) is not None:
                    raise
                # No socket was opened: the server is down or unreachable, which
                # is told apart from one that is slow to answer (a read timeout
                # comes later, from getresponse). Nothing was sent.
                raise ModelServerUnreachable(stream_spec(self).endpoint, self.id) from None
            response = conn.getresponse()
            if response.status != 200:
                over = _context_overflow(response)
                if over is not None:
                    logger.warning("Model service refused the request: larger than its "
                                   "context window (%s of %s tokens)", over[0], over[1])
                    raise ContextWindowExceeded(_overflow_message(over), over[0], over[1])
                raise ModelRequestFailed(_NO_TOOLS % response.status if getattr(response, "synapse_no_tools", False) is True
                                         else _status_message(response.status))
            return self._parse_sse_stream(response, emit_token, should_abort)
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # SSE parser (OpenAI chat-completions: data: {choices:[{delta:{...}}]})
    # ------------------------------------------------------------------

    def _iter_lines(self, response, should_abort):
        buf = ""
        while True:
            if should_abort():
                return
            chunk = response.read(4096)
            if not chunk:
                if buf:
                    yield buf
                return
            buf += chunk.decode("utf-8", errors="replace")
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                yield line

    def _parse_sse_stream(self, response, emit_token, should_abort):
        tfilter = _ThinkFilter()
        text_acc = []
        tool_acc = {}   # index -> {"id","name","arguments"}
        finish = None
        seen_usage = None   # J2: the usage chunk — last wins; it has choices == []
        seen_timings = None   # llama.cpp ``timings`` — last wins
        self.last_timings = None

        try:
            for raw_line in self._iter_lines(response, should_abort):
                if should_abort():
                    break
                line = raw_line.strip()
                if not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    self._stream_complete = True
                    continue
                if not data_str:
                    continue
                try:
                    data = json.loads(data_str)
                except json.JSONDecodeError:
                    logger.debug("Skipping non-JSON NVIDIA SSE data")
                    continue

                if data.get("model"):
                    self.reported_model = data["model"]
                usage = data.get("usage")
                if isinstance(usage, dict):
                    seen_usage = usage
                if isinstance(data.get("timings"), dict):
                    seen_timings = data["timings"]
                if "error" in data:
                    raise ModelRequestFailed("Model stream error. Check model access and service limits.")
                for choice in data.get("choices", []) or []:
                    delta = choice.get("delta", {}) or {}
                    text = delta.get("content")
                    if text:
                        visible = tfilter.feed(text)
                        if visible:
                            emit_token(visible)
                            text_acc.append(visible)
                    for tc in delta.get("tool_calls", []) or []:
                        idx = tc.get("index", 0)
                        slot = tool_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function", {}) or {}
                        if fn.get("name"):
                            slot["name"] = fn["name"]
                        if fn.get("arguments"):
                            slot["arguments"] += fn["arguments"]
                    if choice.get("finish_reason"):
                        self._stream_complete = True
                        finish = choice["finish_reason"]
        finally:
            # J2: publish observed usage even on abort or a mid-stream error —
            # those tokens were still billed. Nothing reported ⇒ None: "not
            # measured" stays visible, never estimated (the anthropic idiom).
            self.last_usage = _usage_from_openai(seen_usage)
            self.last_timings = _timings_from_llamacpp(seen_timings)

        # Flush the filter: surface any held-back partial-tag tail; warn (don't
        # silently swallow) if the model left a <think> unclosed (truncation).
        tail, unclosed = tfilter.flush()
        if tail:
            emit_token(tail)
            text_acc.append(tail)
        if unclosed:
            logger.warning(
                "NVIDIA stream ended inside an unclosed <think> — reasoning was "
                "dropped and no visible answer followed (likely max_tokens truncation).")

        blocks = []
        text = "".join(text_acc)
        if text.strip():
            blocks.append({"type": "text", "text": text})
        # Round 3 (12-12): a reply that hit its length limit, or arguments that
        # are not JSON, used to come back as a complete call with input {} --
        # one ran build_graph({}) after 4,096 tokens and reported "created".
        # Such a call is marked here (last_cut) and the worker does not run it.
        ordered = sorted(tool_acc.items())
        cut = {}
        for position, (_idx, slot) in enumerate(ordered):
            block_id = slot["id"] or ("nemotron-%s-%d" % (slot["name"], _idx))
            why = None
            try:
                args = json.loads(slot["arguments"]) if slot["arguments"] else {}
            except json.JSONDecodeError:
                logger.error("Failed to parse tool arguments for %s", slot["name"])
                args = {}
                why = "length" if finish == "length" else "bad_json"
            if why is None and not isinstance(args, dict):
                args, why = {}, "bad_json"
            if why is None and finish == "length" and position == len(ordered) - 1:
                # The reply stopped right after this call. Arguments that parse
                # as a whole object may be the whole call, but nothing says the
                # model was done with it: it is not run either, and the model
                # is told it ended at the limit (not that it was cut mid-way).
                # Empty arguments are a call that never arrived: cut.
                why = "length_after" if slot["arguments"] else "length"
            if why is not None:
                cut[block_id] = {"reason": why, "chars": len(slot["arguments"] or "")}
            blocks.append({
                "type": "tool_use",
                "id": block_id,
                "name": slot["name"],
                "input": args,
            })
        self.last_cut = cut

        stop_reason = "tool_use" if tool_acc else (
            "end_turn" if finish in (None, "stop") else finish)
        return stop_reason, blocks
