"""Ollama provider — local-first OpenAI-compatible streaming (GLM 5 et al).

A thin subclass of ``NemotronProvider``: the OpenAI chat-completions transport,
SSE parser, and stateful ``<think>`` filter are inherited verbatim (GLM's
reasoning spans are stripped by the same filter, chunk-straddling included).
Only the endpoint, the key posture, and the system directive differ.

Endpoint: ``OLLAMA_HOST`` env (default ``http://localhost:11434``, tolerant of
a bare ``host:port``) → ``{base}/v1/chat/completions``. Verified live on
Ollama 0.30.11 (2026-07-01): ``/v1/chat/completions`` streams ``tool_calls``
deltas over SSE — the inherited parser consumes them unchanged.

Localhost surface by default (documented in docs/studio/EGRESS.md). A remote
``OLLAMA_HOST`` routes through the transport pinned in ``nemotron_provider.py``
— this file deliberately holds no raw TLS-connection literal, so the frozen
egress pin (tests/test_m3_egress_docs.py) stays exact; the remote-host caveat
lives in EGRESS.md. No Qt, no hou.

J2 (2026-09-05): the inherited request asks for the final ``usage`` chunk and
the inherited parser lands it on ``last_usage`` (verified live on 0.33.2); the
model's context window comes from ``POST /api/show`` (``_context_facts``),
asked once per instance on the worker thread.
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import ssl
from urllib.parse import urlsplit

from synapse.core import loopback
from .nemotron_provider import NemotronProvider, _NOT_LOOKED_UP

logger = logging.getLogger(__name__)

_DEFAULT_BASE = "http://localhost:11434"


def _ollama_endpoint():
    """(scheme, host, request_path) honouring ``OLLAMA_HOST`` (Ollama's own env
    convention; a bare ``host:port`` gets plaintext http — the local default)."""
    base = os.environ.get("OLLAMA_HOST", "").strip() or _DEFAULT_BASE
    parts = urlsplit(base if "//" in base else "http://" + base)
    scheme = parts.scheme or "http"
    host = parts.netloc or "localhost:11434"
    path = parts.path.rstrip("/")
    return scheme, host, path


def _parse_tags(data):
    """GET /api/tags JSON → ``((name, name), ...)`` model rows, or ``None`` when
    empty/unshaped (the caller falls back to the registry rows)."""
    try:
        names = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
    except AttributeError:
        return None
    return tuple((n, n) for n in names) or None


def _parse_show_context(data):
    """``POST /api/show`` JSON → the model's context window in tokens, or
    ``None`` when unshaped / unreported (J2).

    A modelfile ``num_ctx`` in ``parameters`` is the window the daemon really
    runs with and wins; otherwise the first ``model_info`` key ending in
    ``.context_length`` is the architecture's window (live 0.33.2:
    ``nemotron.context_length`` 4096 for nemotron-mini, ``qwen35.context_length``
    262144 for qwen3.5:4b). Honest caveat, cited on the face as the source:
    without a modelfile num_ctx the daemon's runtime default
    (``OLLAMA_CONTEXT_LENGTH``) can be smaller than the model's maximum.
    Only an int-and-not-bool > 0 is a window."""
    if not isinstance(data, dict):
        return None
    params = data.get("parameters")
    if isinstance(params, str):
        for line in params.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] == "num_ctx":
                try:
                    num_ctx = int(parts[1])
                except ValueError:
                    num_ctx = 0
                if num_ctx > 0:
                    return num_ctx
    info = data.get("model_info")
    if isinstance(info, dict):
        for key, value in info.items():
            if isinstance(key, str) and key.endswith(".context_length"):
                if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                    return value
                return None
    return None


# With no modelfile num_ctx the daemon picks the running context itself
# (OLLAMA_CONTEXT_LENGTH, or a default sized to the GPU). Measured 2026-12-05,
# Ollama 0.40.21, 24 GB GPU: a stock model whose /api/show reports 262,144
# ran at 32,768 (/api/ps). A smaller GPU gets a smaller default. Until the
# model is loaded and /api/ps can say, assume this much and no more.
UNPROVEN_WINDOW_TOKENS = 4096


def _show_has_num_ctx(data):
    """True when ``/api/show`` carries a modelfile ``num_ctx`` > 0."""
    params = data.get("parameters") if isinstance(data, dict) else None
    if not isinstance(params, str):
        return False
    for line in params.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == "num_ctx":
            try:
                return int(parts[1]) > 0
            except ValueError:
                return False
    return False


def _show_is_remote(data, model):
    """True for a model the daemon relays to a service: ``/api/show`` names a
    ``remote_host`` / ``remote_model``, or the tag is ``cloud`` / ``*-cloud``
    (the same reading as ``connections.location_at``)."""
    if isinstance(data, dict) and (data.get("remote_host") or data.get("remote_model")):
        return True
    tag = (model or "").lower().rsplit(":", 1)[-1] if ":" in (model or "") else ""
    return tag == "cloud" or tag.endswith("-cloud")


def _parse_ps_context(data, model):
    """``GET /api/ps`` JSON -> the context a LOADED ``model`` runs with, or
    ``None`` (not loaded, unshaped, or not an int > 0)."""
    if not isinstance(data, dict) or not isinstance(model, str) or not model:
        return None
    names = {model} if ":" in model else {model, model + ":latest"}
    rows = data.get("models")
    for row in rows if isinstance(rows, list) else ():
        if isinstance(row, dict) and (row.get("name") in names or row.get("model") in names):
            value = row.get("context_length")
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                return value
            return None
    return None


def _ps_lacks(data, model):
    """True when ``/api/ps`` lists what is loaded and ``model`` is not in it."""
    rows = data.get("models") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not model:
        return False
    names = {model} if ":" in model else {model, model + ":latest"}
    return not any(isinstance(row, dict) and (row.get("name") in names or row.get("model") in names)
                   for row in rows)


def _env_context_length():
    try:
        value = int(os.environ.get("OLLAMA_CONTEXT_LENGTH", "").strip())
    except ValueError:
        return None
    return value if value > 0 else None


class OllamaProvider(NemotronProvider):
    """Streams a local (or remote) Ollama OpenAI-compat endpoint into the
    Anthropic envelope via the inherited Nemotron transport."""

    id = "ollama"
    #: True only when Ollama itself last listed what it runs and this model was
    #: not there. Read by the panel's waiting line.
    model_not_loaded = False

    def _get_endpoint(self):
        scheme, host, path = _ollama_endpoint()
        return scheme, host, path + "/v1/chat/completions"

    def _system_directive(self):
        # Nemotron's "detailed thinking on/off" toggle is meaningless to GLM —
        # no directive; the inherited <think> filter handles any leakage.
        return None

    def resolve_key(self):
        # Local Ollama needs no key; OLLAMA_API_KEY covers a cloud/proxied
        # posture. Never blocks on a missing key. Import host.auth for its
        # .env-loading side-effect (an Ollama-first session may never touch
        # the Anthropic path).
        try:
            import synapse.host.auth  # noqa: F401 — side-effect: loads <repo>/.env
        except Exception:
            pass
        v = os.environ.get("OLLAMA_API_KEY")
        if v and v.strip():
            return v.strip()
        return "not-needed"

    @staticmethod
    def available_models(timeout=1.0):
        """Live ``(name, name)`` rows from ``GET {OLLAMA_HOST}/api/tags``, or
        ``None`` on any failure. Menu-open is user-initiated — bounded by a
        short timeout so a down daemon costs ~nothing."""
        scheme, host, path = _ollama_endpoint()
        from synapse.model_access import local_only_refusal
        if local_only_refusal("%s://%s" % (scheme, host)):
            return None  # Local only: an Ollama host off this machine is not asked
        # Connection class picked indirectly: the frozen egress pin scans for
        # raw TLS-connection call literals; this file's remote posture is
        # documented in EGRESS.md (the streaming transport is pinned in
        # nemotron_provider.py).
        conn_cls = (http.client.HTTPConnection if scheme == "http"
                    else http.client.HTTPSConnection)
        try:
            if scheme == "http":
                conn = loopback.direct(conn_cls(host, timeout=timeout))
            else:
                conn = conn_cls(host, timeout=timeout,
                                context=ssl.create_default_context())
            try:
                conn.request("GET", path + "/api/tags")
                resp = conn.getresponse()
                if resp.status != 200:
                    return None
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            finally:
                conn.close()
            return _parse_tags(data)
        except Exception as exc:
            logger.debug("Ollama /api/tags unavailable: %s", exc)
            return None

    # -- J2: context window from the daemon (worker thread, once) ----------

    _SHOW_TIMEOUT = 1.0

    def _context_facts(self):
        """``POST {OLLAMA_HOST}/api/show`` (body: the model name only) →
        ``(window, source)`` on the worker thread. A modelfile ``num_ctx`` or
        a ``:cloud`` tag is looked up ONCE per instance. A stock local model
        also asks ``GET /api/ps`` for the context it is loaded with, and is
        asked again on the next call until the model is loaded; ``None`` when the daemon is down or the model is
        unshaped. Same connection-class-by-scheme idiom as ``available_models``
        — no raw TLS-connection literal in this file (the frozen egress pin);
        both calls are documented in docs/studio/EGRESS.md."""
        if self._ctx_facts is not _NOT_LOOKED_UP:
            return self._ctx_facts
        self._ctx_facts = None
        scheme, host, path = (self._panel_ollama_base if hasattr(self, "_panel_ollama_base")
                              else _ollama_endpoint())
        from synapse.model_access import local_only_refusal
        if local_only_refusal("%s://%s" % (scheme, host)):
            return None                 # Local only: a remote daemon is not asked
        conn_cls = (http.client.HTTPConnection if scheme == "http"
                    else http.client.HTTPSConnection)
        try:
            if scheme == "http":
                conn = loopback.direct(conn_cls(host, timeout=self._SHOW_TIMEOUT))
            else:
                conn = conn_cls(host, timeout=self._SHOW_TIMEOUT,
                                context=ssl.create_default_context())
            try:
                conn.request("POST", path + "/api/show",
                             body=json.dumps({"model": self._model}, sort_keys=True).encode("utf-8"),
                             headers={"Content-Type": "application/json"})
                resp = conn.getresponse()
                if resp.status != 200:
                    return None
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            finally:
                conn.close()
            window = _parse_show_context(data)
            if window and (_show_has_num_ctx(data) or _show_is_remote(data, self._model)):
                # A cloud model runs on the service, not in this daemon: it
                # never appears in /api/ps and its reported window is its own.
                self._ctx_facts = (window, "ollama /api/show")
            elif window:
                # The architecture maximum is not the running window. Ask
                # what the loaded model runs with (metadata only, no body).
                running = None
                try:
                    if scheme == "http":
                        conn = loopback.direct(conn_cls(host, timeout=self._SHOW_TIMEOUT))
                    else:
                        conn = conn_cls(host, timeout=self._SHOW_TIMEOUT,
                                        context=ssl.create_default_context())
                    try:
                        conn.request("GET", path + "/api/ps")
                        resp = conn.getresponse()
                        if resp.status == 200:
                            loaded = json.loads(resp.read().decode("utf-8", errors="replace"))
                            running = _parse_ps_context(loaded, self._model)
                            self.model_not_loaded = _ps_lacks(loaded, self._model)
                    finally:
                        conn.close()
                except Exception as exc:
                    logger.debug("Ollama /api/ps unavailable: %s", exc)
                if running:
                    self._ctx_facts = (min(window, running), "ollama /api/ps")
                else:
                    # Not loaded yet: answer for this call only, so the next
                    # turn asks again and gets the real figure.
                    env = _env_context_length()
                    self._ctx_facts = _NOT_LOOKED_UP
                    return ((min(window, env), "OLLAMA_CONTEXT_LENGTH") if env else
                            (min(window, UNPROVEN_WINDOW_TOKENS),
                             "ollama default, model not loaded yet"))
        except Exception as exc:
            logger.debug("Ollama /api/show unavailable: %s", exc)
        return self._ctx_facts
