"""Custom provider — a user-configured OpenAI-compatible endpoint (id="custom").

A thin subclass of ``NemotronProvider`` (like Ollama): the chat-completions
transport, SSE parser, and stateful ``<think>`` filter are inherited verbatim.
Configuration — base URL, model id, optional key env-var name — lives in
``<repo>/.synapse/panel_settings.json`` (``panel/settings.py``); the registry
injects it at construction. An UNCONFIGURED Custom engine is surfaced through
the worker's ``resolve_key`` → ``key_error_message`` path — never a silent
Claude switch (D3).

Endpoint follows the ``NVIDIA_BASE_URL`` semantics: scheme preserved (http and
https both work), a bare host defaults to https, an empty/all-slash path
collapses to ``/v1``. This file deliberately holds no raw TLS-connection
literal — the streaming transport is pinned in ``nemotron_provider.py``
(tests/test_m3_egress_docs.py); the user-configured-endpoint posture is
documented in docs/studio/EGRESS.md. No Qt, no hou.
"""
from __future__ import annotations

import logging
import os
from urllib.parse import urlsplit

from .nemotron_provider import NemotronProvider, _NOT_LOOKED_UP

logger = logging.getLogger("synapse.panel.providers.custom")

_DEFAULT_BASE_PATH = "/v1"


def _parse_props_context(data):
    """llama.cpp ``GET /props`` JSON -> the running context window, or None.
    Only an int-and-not-bool > 0 is a window."""
    if not isinstance(data, dict):
        return None
    settings = data.get("default_generation_settings")
    n_ctx = settings.get("n_ctx") if isinstance(settings, dict) else None
    if isinstance(n_ctx, int) and not isinstance(n_ctx, bool) and n_ctx > 0:
        return n_ctx
    return None


def _env_number(name, kind):
    """``kind(os.environ[name])`` when set and parseable, else None.
    A bad value is logged and ignored: sampling falls back to the server's."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        value = kind(raw)
    except ValueError:
        logger.warning("%s=%r is not a number; the server's own value is used", name, raw)
        return None
    if kind is float and not (0.0 <= value <= 2.0):
        logger.warning("%s=%r is outside 0..2; the server's own value is used", name, raw)
        return None
    return value


#: Opt-in sampling for the custom endpoint (2026-12-12, ML report item 2).
#: Unset (the default) sends nothing, so a llama.cpp server keeps the
#: temperature and seed it was launched with. Set them to make the panel
#: request match a bench run (harness/scorecard/probe_build.py --provider
#: llamacpp sets both). What the server actually used is read from /props
#: and written to the turn ledger (``server_sampling``).
TEMPERATURE_ENV = "SYNAPSE_CUSTOM_TEMPERATURE"
SEED_ENV = "SYNAPSE_CUSTOM_SEED"


def _parse_props_sampling(data):
    """llama.cpp ``GET /props`` JSON -> ``{"temperature", "seed", "n_predict"}``
    as the server runs them (only real numbers), or None."""
    if not isinstance(data, dict):
        return None
    settings = data.get("default_generation_settings")
    if not isinstance(settings, dict):
        return None
    params = settings.get("params") if isinstance(settings.get("params"), dict) else settings
    out = {}
    for key in ("temperature", "seed", "n_predict", "top_p", "top_k"):
        value = params.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            out[key] = value
    return out or None


class CustomProvider(NemotronProvider):
    """Streams a user-configured OpenAI-compat endpoint into the Anthropic
    envelope via the inherited Nemotron transport."""

    id = "custom"

    def __init__(self, base_url: str = "", model: str = "", key_env: str = "",
                 max_tokens: int = 4096) -> None:
        super().__init__(model=model, max_tokens=max_tokens)
        self._base_url = (base_url or "").strip()
        self._key_env = (key_env or "").strip()

    def _configured(self) -> bool:
        return bool(self._base_url and self._model)

    def _get_endpoint(self):
        parts = urlsplit(self._base_url if "//" in self._base_url
                         else "https://" + self._base_url)
        scheme = parts.scheme or "https"
        host = parts.netloc
        # rstrip FIRST so '/' collapses to '' → falls back to /v1 (the
        # nemotron ``_endpoint`` idiom — a trailing slash must not drop /v1).
        path = parts.path.rstrip("/") or _DEFAULT_BASE_PATH
        return scheme, host, path + "/chat/completions"

    # -- context window of a local server (worker thread, once) -----------

    _PROPS_TIMEOUT = 1.0

    def _is_local(self) -> bool:
        """True when the configured endpoint is this machine (loopback)."""
        try:
            from ..connections import is_loopback
            scheme, host, _path = self._get_endpoint()
            return bool(host) and is_loopback("%s://%s" % (scheme, host))
        except Exception as exc:  # noqa: BLE001 -- unparseable address: not local
            logger.debug("custom endpoint locality unknown: %s", exc)
            return False

    def _context_facts(self):
        """The documented table first (``model_facts``). A model that is not
        in it, served from this machine, is asked once: ``GET /props`` is the
        llama.cpp server's own report of the window it runs with
        (``default_generation_settings.n_ctx``). Loopback only: nothing new is
        sent to a remote service, and the request carries no body and no key.
        Any failure leaves the window unreported."""
        if self._ctx_facts is not _NOT_LOOKED_UP:
            return self._ctx_facts
        facts = super()._context_facts()
        if facts or not self._configured() or not self._is_local():
            return facts
        try:
            from .metadata_probes import request_json
            scheme, host, _path = self._get_endpoint()
            data = request_json("%s://%s" % (scheme, host), "/props",
                                timeout=self._PROPS_TIMEOUT)
            window = _parse_props_context(data)
            if window:
                self._ctx_facts = (window, "llama.cpp /props")
        except Exception as exc:  # noqa: BLE001 -- not a llama.cpp server, or down
            logger.debug("custom /props unavailable: %s", exc)
        return self._ctx_facts

    def small_window_assumed(self) -> bool:
        """A local model whose window nobody reports is treated as a small
        one when the worker picks its tool roster. Local models are the ones
        with small windows; a full roster that overflows one is refused by
        the server (HTTP 400) and the artist gets nothing."""
        return self.context_window() is None and self._configured() and self._is_local()

    def _sampling_params(self):
        """Temperature and seed, each sent only when the artist set it
        (TEMPERATURE_ENV / SEED_ENV). Read per request, so a change applies
        to the next message without a restart."""
        out = {}
        temperature = _env_number(TEMPERATURE_ENV, float)
        if temperature is not None:
            out["temperature"] = temperature
        seed = _env_number(SEED_ENV, int)
        if seed is not None:
            out["seed"] = seed
        return out

    def server_sampling(self):
        """What a local llama.cpp server samples with (``/props``), looked up
        once per instance; None when not local or not llama.cpp. Recorded in
        the turn ledger so a seat run says which temperature it ran at."""
        cached = getattr(self, "_server_sampling", _NOT_LOOKED_UP)
        if cached is not _NOT_LOOKED_UP:
            return cached
        self._server_sampling = None
        if not self._configured() or not self._is_local():
            return None
        try:
            from .metadata_probes import request_json
            scheme, host, _path = self._get_endpoint()
            data = request_json("%s://%s" % (scheme, host), "/props",
                                timeout=self._PROPS_TIMEOUT)
            self._server_sampling = _parse_props_sampling(data)
        except Exception as exc:  # noqa: BLE001 -- not a llama.cpp server, or down
            logger.debug("custom /props sampling unavailable: %s", exc)
        return self._server_sampling

    def _system_directive(self):
        # Nemotron's "detailed thinking on/off" toggle is meaningless to an
        # arbitrary backend — no directive; the inherited <think> filter
        # handles any reasoning leakage.
        return None

    def resolve_key(self):
        if not self._configured():
            return None   # surfaced via key_error_message — no silent switch
        if not self._key_env:
            return "not-needed"   # keyless endpoint (local vLLM/Ollama posture)
        # Ensure the project .env is loaded into os.environ — a Custom-first
        # session may never touch the Anthropic path. Side-effect import,
        # never raise (the nemotron/ollama idiom).
        try:
            import synapse.host.auth  # noqa: F401 — side-effect: loads <repo>/.env
        except Exception:
            pass
        v = os.environ.get(self._key_env)
        if v and v.strip():
            return v.strip()
        return None

    def key_error_message(self) -> str:
        if not self._configured():
            return ("Custom engine not configured — set Base URL and model "
                    "(model chip → Configure…).")
        return ("No key found in %s. Set it at the SYSTEM level so Houdini "
                "inherits it, then relaunch Houdini — or clear the key env in "
                "the Configure… dialog for a keyless endpoint." % self._key_env)
