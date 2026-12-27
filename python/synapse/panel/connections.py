"""Panel connection evidence and task-bound transports. No Qt or Houdini.

Setup requests metadata only. Task permission belongs to the panel; this module
does not imply that independent host/MCP traffic is governed by that permission.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from collections.abc import Mapping
import http.client
import ipaddress
import logging
import math
import sys
import threading
import time
import types
from types import MappingProxyType
from urllib.parse import urlsplit
import weakref

from synapse.core import loopback
from .providers.metadata_probes import MetadataError, ollama_show, request_json

logger = logging.getLogger(__name__)

CHECK_TTL_S = 180.0

# Everything that holds a model key in memory for the panel: bound providers
# and the panels' typed session keys (SessionKeys). Weak references only, so a
# holder is never kept alive by this list. One process anchor, so a panel
# module reload cannot hide an older holder from drop_remote_keys().
_holders_candidate = types.ModuleType("_synapse_model_key_holders_v1")
_holders_candidate.lock = threading.Lock()
_holders_candidate.refs = []
_KEY_HOLDERS = sys.modules.setdefault(_holders_candidate.__name__, _holders_candidate)
del _holders_candidate


ADDRESS_EXAMPLES = ("for example https://your-service/v1, or localhost:8080/v1 for a server on "
                    "this computer.")


def validate_endpoint(endpoint):
    """Accept a transport URL, never credentials or query strings in a URL."""
    if not isinstance(endpoint, str) or any(ord(c) < 32 for c in endpoint):
        raise ValueError("Type the address of the service, " + ADDRESS_EXAMPLES)
    p = urlsplit(endpoint)
    try:
        port = p.port
    except ValueError:
        raise ValueError("The port in this address isn't valid. Type an address " + ADDRESS_EXAMPLES) from None
    if (p.scheme not in ("http", "https") or not p.hostname or p.username
            or p.password or p.query or p.fragment or "\\" in endpoint):
        raise ValueError("Use an http:// or https:// address with no password, ? or # in it, " + ADDRESS_EXAMPLES)
    return p


def typed_address(text):
    """A service address as typed. "localhost:8080" gets the http:// it lacks,
    for this computer only: nothing leaves it. Another host without a scheme is
    refused, since http there would send work and keys unprotected."""
    text = text.strip()
    if not text:
        raise ValueError("Type the service address first, " + ADDRESS_EXAMPLES)
    if "//" in text:
        return text
    local = "http://" + text
    try:
        if is_loopback(local):
            return local
    except ValueError:
        pass        # unreadable either way: the example below says what to type
    raise ValueError("Start the address with https://, for example https://your-service/v1. "
                     "For a server on this computer, type for example localhost:8080/v1.")


def is_loopback(endpoint):
    host = validate_endpoint(endpoint).hostname.lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True)
class ConnectionSpec:
    provider: str
    model: str
    endpoint: str

    def __post_init__(self):
        validate_endpoint(self.endpoint)
        if (not isinstance(self.provider, str) or not self.provider
                or any(ord(c) < 32 for c in self.provider)):
            raise ValueError("Choose an available model service.")
        if (not isinstance(self.model, str) or not self.model or len(self.model) > 512
                or any(ord(c) < 32 for c in self.model)):
            raise ValueError("Choose a model first.")

    @property
    def identity(self):
        # Requested identifier; a server may resolve an alias internally.
        return "%s/%s" % (self.provider, self.model)


def _freeze_metadata(value, depth=0, memo=None):
    """Detach JSON-like input, retaining no mutable aliases or opaque objects."""
    if depth > 32:
        return None
    if memo is None:
        memo = {}
    if isinstance(value, (Mapping, list, tuple)):
        if id(value) in memo:
            return memo[id(value)]
        # Cycles are not JSON evidence. Shared subtrees reuse the immutable
        # copy, avoiding exponential expansion of caller-supplied aliases.
        memo[id(value)] = None
    if isinstance(value, Mapping):
        frozen = MappingProxyType({key: _freeze_metadata(item, depth + 1, memo)
                                   for key, item in value.items() if isinstance(key, str)})
        memo[id(value)] = frozen
        return frozen
    if isinstance(value, (list, tuple)):
        frozen = tuple(_freeze_metadata(item, depth + 1, memo) for item in value)
        memo[id(value)] = frozen
        return frozen
    if value is None or type(value) in (str, int, bool):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    return None


def _positive_int(value):
    return value if type(value) is int and value > 0 else None


#: OpenAI-compatible services that may be a llama.cpp server on this machine.
_LLAMA_PROPS_PROVIDERS = ("custom", "nemotron")
#: The /props fields a connection check keeps. The rest (the chat template
#: text, UI settings) is not evidence of anything the panel shows.
_LLAMA_PROPS_FIELDS = ("model_path", "model_alias", "chat_template_caps", "modalities",
                       "default_generation_settings")


def _llama_props(metadata):
    props = metadata.get("llama_props") if isinstance(metadata, Mapping) else None
    return props if isinstance(props, Mapping) else None


@dataclass(frozen=True)
class ConnectionFacts:
    spec: ConnectionSpec
    metadata: Mapping = field(default_factory=dict, repr=False, compare=False)
    checked_at: float = 0.0

    def __post_init__(self):
        object.__setattr__(self, "metadata", _freeze_metadata(
            self.metadata if isinstance(self.metadata, Mapping) else {}))

    def __deepcopy__(self, memo):
        # The spec and recursively detached metadata are immutable.
        return self

    def fresh(self, now=None):
        stamp = self.checked_at
        now = time.time() if now is None else now
        try:
            return (type(stamp) in (int, float) and math.isfinite(stamp) and stamp > 0
                    and type(now) in (int, float) and math.isfinite(now)
                    and 0 <= now - stamp <= CHECK_TTL_S)
        except OverflowError:
            return False

    @property
    def capabilities(self):
        props = _llama_props(self.metadata)
        if props is not None:
            # llama.cpp's own report of the loaded model's chat template. A
            # template is what turns a chat request into generation; tools and
            # vision count only when the server says so.
            caps = props.get("chat_template_caps")
            if not isinstance(caps, Mapping) or caps.get("supports_tools") is not True:
                # Not a report of "no tools": templates and llama.cpp builds
                # differ in what they say. Unknown keeps 5.105.0's behaviour,
                # where the artist's chosen model is not refused for it.
                return None
            found = {"completion", "tools"}
            modalities = props.get("modalities")
            if isinstance(modalities, Mapping) and modalities.get("vision") is True:
                found.add("vision")
            return frozenset(found)
        show = self.metadata.get("show")
        source = show if isinstance(show, Mapping) and "capabilities" in show else self.metadata
        caps = source.get("capabilities")
        if (not isinstance(caps, (list, tuple)) or any(
                not isinstance(cap, str) or not cap or any(ord(c) < 32 for c in cap) for cap in caps)):
            return None
        return frozenset(caps)

    @property
    def context_window(self):
        props = _llama_props(self.metadata)
        if props is not None:
            settings = props.get("default_generation_settings")
            return _positive_int(settings.get("n_ctx")) if isinstance(settings, Mapping) else None
        show = self.metadata.get("show")
        if not isinstance(show, Mapping):
            return None
        limits = []
        info = show.get("model_info")
        if isinstance(info, Mapping):
            limits.extend(value for key, value in info.items()
                          if key.endswith(".context_length") and _positive_int(value) is not None)
        params = show.get("parameters")
        if isinstance(params, str):
            for line in params.splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[0] == "num_ctx":
                    try:
                        value = _positive_int(int(parts[1]))
                    except ValueError:
                        value = None
                    if value is not None:
                        limits.append(value)
        return min(limits) if limits else None

    @property
    def location(self):
        return self.location_at()

    def location_at(self, now=None):
        if self.spec.provider in ("claude", "gemini"):
            return "Cloud"
        if self.spec.provider == "ollama" and (":cloud" in self.spec.model.lower() or self.spec.model.lower().endswith("-cloud")):
            return "Cloud relay"
        show = self.metadata.get("show")
        show = show if isinstance(show, Mapping) else {}
        if any(value is not None and not isinstance(value, str)
               for source in (self.metadata, show) for key in ("remote_host", "remote_model")
               if key in source for value in (source[key],)):
            return "Unverified"
        if (self.metadata.get("remote_host") or self.metadata.get("remote_model")
                or show.get("remote_host") or show.get("remote_model")):
            return "Cloud relay"
        if not is_loopback(self.spec.endpoint):
            return "Remote"
        if self.spec.provider in _LLAMA_PROPS_PROVIDERS and self.fresh(now):
            # The same rule as Ollama below: positive weight-file evidence from
            # the loopback server itself. llama.cpp's /props names the file it
            # loaded and the alias it serves; the alias must be the chosen model.
            props = _llama_props(self.metadata)
            if props is not None:
                path, alias = props.get("model_path"), props.get("model_alias")
                if (isinstance(path, str) and path.lower().endswith(".gguf")
                        and alias == self.spec.model):
                    return "Local"
        if self.spec.provider == "ollama" and self.fresh(now):
            # Positive weight-file metadata, not merely absence of remote_host.
            size = self.metadata.get("size")
            details = self.metadata.get("details")
            name = self.metadata.get("name") or self.metadata.get("model")
            if (_positive_int(size) is not None and isinstance(details, Mapping)
                    and details.get("format") == "gguf" and (name is None or name == self.spec.model)):
                return "Local"
        return "Unverified"

    @property
    def description(self):
        text = "%s\nRequested model: %s\nService: %s" % (
            self.location, self.spec.identity, self.spec.endpoint)
        if self.location == "Local":
            server = "llama.cpp server" if _llama_props(self.metadata) is not None else "Ollama service"
            text += "\nLocal weights reported by the loopback %s; checked within three minutes." % server
        elif self.location == "Unverified":
            text += "\nWhere inference runs has not been verified."
        text += "\nA provider may resolve model aliases internally."
        caps = self.capabilities
        text += "\nReported capabilities: " + (", ".join(sorted(caps)) if caps else "unknown" if caps is None else "none")
        text += "\nReported context: " + (str(self.context_window) if self.context_window is not None else "unknown")
        return text


def provider_spec(provider):
    if provider.id == "claude":
        endpoint = "https://api.anthropic.com/v1/messages"
    elif provider.id == "gemini":
        endpoint = "https://generativelanguage.googleapis.com/v1beta/models"
    elif provider.id in ("ollama", "nemotron", "custom"):
        scheme, host, path = provider._get_endpoint()
        endpoint = "%s://%s%s" % (scheme, host, path)
    else:
        raise ValueError("This engine is unavailable. Open Connect models to choose another.")
    return ConnectionSpec(provider.id, provider.model_identity, endpoint)


@dataclass
class BoundConnection:
    spec: ConnectionSpec
    provider: object = field(repr=False)
    facts: ConnectionFacts
    _revoked: bool = field(default=False, repr=False)
    # The Local only refusal when bind_provider held no key for this service.
    key_withheld: str | None = field(default=None, repr=False)

    def revoke(self):
        """Stop future requests immediately, retaining an in-flight secret."""
        if self._revoked:
            return
        self._revoked = True
        grant = getattr(self.provider, "_model_grant", None)
        if grant is not None:
            grant.release()
        scope = getattr(self.provider, "_model_scope", None)
        if scope is not None:
            scope.active = False

    def release(self):
        self.revoke()
        self.provider._panel_session_key = None


_UNSET = object()


def _key_withheld(endpoint):
    """The Local only refusal for ``endpoint``, or None. A loopback endpoint is
    never withheld; unreadable rules withhold, as they refuse every send."""
    from synapse.model_access import local_only_refusal  # lazy: model_access imports this module
    return local_only_refusal(endpoint)


def _remember_key_holder(holder):
    with _KEY_HOLDERS.lock:
        _KEY_HOLDERS.refs[:] = [ref for ref in _KEY_HOLDERS.refs if ref() is not None]
        try:
            _KEY_HOLDERS.refs.append(weakref.ref(holder))
        except TypeError:
            pass  # not weak-referenceable (a SimpleNamespace test double)


class DroppedKeys(int):
    """drop_remote_keys()'s result: the total, as an int, plus how many of
    each kind were forgotten. ``typed``: keys typed or pasted into the panel
    or Connect models (each copy counts). ``typesafe``: the TypeSafe session
    key. ``configured``: a bound engine's copy of a key read from outside
    SYNAPSE (environment, .env, Houdini's key store); the source is untouched
    and is read again once Local only is off."""

    def __new__(cls, typed=0, typesafe=0, configured=0):
        self = super().__new__(cls, typed + typesafe + configured)
        self.typed, self.typesafe, self.configured = typed, typesafe, configured
        return self


class SessionKeys(dict):
    """A panel's typed keys, ``(provider, endpoint) -> key``, in memory only.

    A plain dict that drop_remote_keys() can find: turning Local only on
    forgets every entry for a service off this machine."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _remember_key_holder(self)


def _is_loopback_endpoint(endpoint):
    try:
        return is_loopback(endpoint)
    except Exception:  # noqa: BLE001 -- an unreadable address is not this machine
        logger.debug("endpoint could not be read as loopback", exc_info=True)
        return False


def _is_real_key(value):
    return value not in (None, "", "not-needed")


def drop_remote_keys():
    """Local only was turned on: forget every key SYNAPSE holds in memory for
    a service off this machine. Bound providers, the panels' typed session keys
    and the JEV session key; a loopback service keeps its key. This drops
    SYNAPSE's own references only: the environment, hou.secure and a key
    already inside a running request's frame are not touched. Returns a
    DroppedKeys: the total as an int, and the count of each kind.

    Still held in memory under Local only, every send refused before a request
    is built (harness/local_only_fix/IN_MEMORY.md):
    - host/daemon.py:241 and :532: the daemon's SDK key and client
      (guarded_create, model_access.py begin_attempt);
    - routing/router.py:1029-1036: the router's SDK client (guarded_create);
    - worldlabs/client.py:152-154: AtlasClient reads its key at construction
      (_local_only_stop before every request);
    - panel/providers/probe.py:1001: configured_providers() reads each key to
      say whether one is set (no request);
    - a worker frame that read the key before the switch (guarded_stream)."""
    with _KEY_HOLDERS.lock:
        holders = [ref() for ref in _KEY_HOLDERS.refs]
        holders = [holder for holder in holders if holder is not None]
        _KEY_HOLDERS.refs[:] = [weakref.ref(holder) for holder in holders]
    # A bound engine's key counts as read from outside SYNAPSE only when
    # key_for marked it so; a key pasted into a field or typed counts as typed.
    typed = configured = typesafe = 0
    for holder in holders:
        if isinstance(holder, dict):
            for name in list(holder):
                endpoint = name[1] if isinstance(name, tuple) and len(name) == 2 else None
                if _is_real_key(holder.get(name)) and not _is_loopback_endpoint(endpoint):
                    holder.pop(name, None)
                    typed += 1
        elif (_is_real_key(getattr(holder, "_panel_session_key", None))
                and not _is_loopback_endpoint(getattr(holder, "_panel_bound_endpoint", None))):
            if getattr(holder, "_panel_key_configured", False) is True:
                configured += 1
            else:
                typed += 1
            holder._panel_session_key = None
    try:
        from synapse.jev import credentials as jev_credentials
        if jev_credentials.session_key():
            jev_credentials.clear_session_key()  # TypeSafe is never on this machine
            typesafe += 1
    except Exception:  # noqa: BLE001 -- the panel keys above are already dropped
        logger.debug("JEV session key could not be dropped", exc_info=True)
    return DroppedKeys(typed=typed, typesafe=typesafe, configured=configured)


def key_for(provider, session_keys=None):
    """The key a panel connection to ``provider`` may hold.

    Local only on and a service off this machine: None, and neither the
    configured key nor a typed session key is read. Otherwise the typed key for
    this exact service, else the provider's configured key, as before."""
    try:
        # Importing auth loads <repo>/.env once, as resolve_key always did: a
        # service address set only there (NVIDIA_BASE_URL) must count before
        # the check, or a loopback server reads as the cloud.
        import synapse.host.auth  # noqa: F401
    except Exception:  # noqa: BLE001 -- best-effort, as the loader itself is
        logger.debug(".env configuration could not be loaded", exc_info=True)
    if _key_withheld(provider_spec(provider).endpoint):
        return None
    # Resolve legacy .env configuration BEFORE taking the endpoint snapshot.
    configured = provider.resolve_key()
    spec = provider_spec(provider)
    if _key_withheld(spec.endpoint):
        return None
    name = (spec.provider, spec.endpoint)
    from_config = name not in (session_keys or {})
    try:
        # Where the key came from, for the forgotten-keys line (drop_remote_keys):
        # only a key read from outside SYNAPSE is marked; any other counts as typed.
        provider._panel_key_configured = from_config and configured is not None
    except AttributeError:   # a provider that takes no attributes: counted as typed
        pass
    return configured if from_config else session_keys[name]


def key_to_keep(provider):
    """The key Connect models > Use hands the panel to keep for this service:
    a key typed or pasted (or the panel's own typed key), or None when the
    bound engine's key was read from outside SYNAPSE (environment, .env,
    Houdini's key store). That key is not copied into the panel's typed keys:
    the next connection reads it from its source again, and Local only counts
    it as kept, not as typed."""
    if getattr(provider, "_panel_key_configured", False) is True:
        return None
    return provider.resolve_key()


def store_session_key(session_keys, name, key):
    """Keep ``key`` as the panel's typed key for ``name``; with no key (one
    read from outside SYNAPSE), forget any typed key held for it."""
    if _is_real_key(key):
        session_keys[name] = key
    else:
        session_keys.pop(name, None)


def bind_provider(provider, key=_UNSET, facts=None):
    """Freeze credentials and every endpoint used by this provider instance."""
    # Resolve legacy .env configuration BEFORE taking the endpoint snapshot.
    secret = key_for(provider) if key is _UNSET else key
    spec = provider_spec(provider)
    p = validate_endpoint(spec.endpoint)
    withheld = _key_withheld(spec.endpoint)
    if withheld:
        secret = None  # Local only: a service off this machine holds no key
    if p.scheme == "http" and not is_loopback(spec.endpoint) and secret not in (None, "", "not-needed"):
        raise ValueError("Use HTTPS to send an API key to a remote service.")
    provider._panel_session_key = secret
    provider._panel_bound_endpoint = spec.endpoint
    provider.resolve_key = lambda: provider._panel_session_key
    if withheld:
        provider.key_error_message = lambda: withheld
    _remember_key_holder(provider)
    original_stream = provider.stream

    def safe_stream(**kwargs):
        from synapse.model_access import ModelAccessDenied, ModelRequestFailed
        try:
            return original_stream(**kwargs)
        except (ModelAccessDenied, ModelRequestFailed):
            raise
        except Exception:
            # A service can echo Authorization in its error body. Suppress the
            # body and chained exception before worker logging or UI display.
            raise RuntimeError("The model request failed. Check the connection, model access, and service limits.") from None

    provider.stream = safe_stream
    if hasattr(provider, "_get_endpoint"):
        frozen_endpoint = (p.scheme, p.netloc, p.path)
        provider._get_endpoint = lambda: frozen_endpoint
    if provider.id == "ollama":
        provider._panel_ollama_base = (p.scheme, p.netloc,
                                      p.path.removesuffix("/v1/chat/completions"))
    return BoundConnection(spec, provider,
                           facts if facts and facts.spec == spec else ConnectionFacts(spec),
                           key_withheld=withheld)


@dataclass(frozen=True)
class ConnectionCheck:
    ok: bool
    message: str
    models: tuple = ()
    facts: ConnectionFacts | None = None
    # True only when no connection could be opened (refused, connect timeout,
    # unresolvable address): the service is down, not refusing or unreadable.
    unreachable: bool = False


# Stands in for the name while an artist without one asks what a service offers. It is not a
# model: such a check only reads the list, and can't end in "Use this model".
UNNAMED = "(no model chosen)"


def _get_json(endpoint, path, headers, timeout=3.0):
    return request_json(endpoint, path, headers, timeout=timeout)


def _show_json(spec, headers, timeout=3.0):
    return ollama_show(spec, headers, timeout=timeout)


def _model_rows(payload, collection, provider):
    items = payload.get(collection)
    if not isinstance(items, list):
        raise MetadataError("The service returned an unreadable model list.")
    rows = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        name = item.get("id") or item.get("name") or item.get("model")
        if isinstance(name, str):
            if provider == "gemini":
                name = name.removeprefix("models/")
            if name and not any(ord(c) < 32 for c in name):
                rows[name] = item
    return rows


class ModelNames(tuple):
    """Installed Ollama names, in Ollama's order, with the row each came from."""
    rows: Mapping = MappingProxyType({})


def _model_names(rows):
    names = ModelNames(rows)
    names.rows = rows
    return names


NO_INSTALLED_MODEL = ("Ollama has no local model installed. To get one, open a terminal and run "
                      "ollama pull qwen3:8b, then open Connect models again.")


def first_installed(endpoint, names):
    """The model to start a first Ollama setup from: the first one listed that
    runs where Ollama runs. A cloud model is never it. A model that only makes
    embeddings can't answer, so it is passed over. "" when there is none."""
    rows = getattr(names, "rows", {})
    for name in names:
        row = rows.get(name) or {}
        details = row.get("details") if isinstance(row.get("details"), Mapping) else {}
        if "embed" in name.lower() or "bert" in str(details.get("family") or "").lower():
            continue
        try:
            location = ConnectionFacts(ConnectionSpec("ollama", name, endpoint), row, time.time()).location
        except ValueError:
            continue
        if location != "Cloud relay":
            return name
    return ""


def no_tools_reason(facts):
    """Why a checked model can't be used here, or "". Only Ollama's own report
    counts: other servers use other words, or report a chat template that proves
    nothing about the model, so theirs stays unknown."""
    if facts is None or facts.spec.provider != "ollama":
        return ""
    caps = facts.capabilities
    if caps is None or "tools" in caps:
        return ""
    return ("%s can't use tools, so SYNAPSE can't read or change your scene with it. Choose a model that "
            "can, such as qwen3:8b. On ollama.com these are marked tools." % facts.spec.model)


def _local_only_stop(endpoint):
    """Raise before any request when Local only is on and the host is not loopback."""
    from synapse.model_access import local_only_refusal  # lazy: model_access imports this module
    refusal = local_only_refusal(endpoint)
    if refusal:
        raise MetadataError(refusal, "local_only")


def list_ollama_models(endpoint):
    """List-only discovery: bounded metadata, no credentials, prompts or grants."""
    p = validate_endpoint(endpoint)
    _local_only_stop(endpoint)
    path = p.path.removesuffix("/v1/chat/completions").rstrip("/") + "/api/tags"
    with loopback.check():      # a look round, which moves nothing
        payload = _get_json(endpoint, path, {}, timeout=2.0)
    return _model_names(_model_rows(payload, "models", "ollama"))


def check_connection(spec, key):
    """A bounded metadata check. Never sends prompts or claims inference works."""
    with loopback.check() as at:
        got = _check_connection(spec, key)
        if got.ok:
            at.keep()           # "localhost" means the address that was checked, for the chat too
        return got


def _check_connection(spec, key):
    try:
        if spec.provider not in ("claude", "gemini", "ollama", "nemotron", "custom"):
            raise MetadataError("This engine is unavailable. Choose an available model service.")
        p = validate_endpoint(spec.endpoint)
        _local_only_stop(spec.endpoint)
        if key and key != "not-needed" and p.scheme == "http" and not is_loopback(spec.endpoint):
            raise MetadataError("Use HTTPS before sending a key to a remote service.")
        headers = {}
        if spec.provider == "claude":
            headers = {"x-api-key": key or "", "anthropic-version": "2023-06-01"}
            path, collection = "/v1/models?limit=1000", "data"
        elif spec.provider == "gemini":
            headers = {"x-goog-api-key": key or ""}
            path, collection = "/v1beta/models?pageSize=1000", "models"
        else:
            if key and key != "not-needed":
                headers = {"Authorization": "Bearer " + key}
            if spec.provider == "ollama":
                path = p.path.removesuffix("/v1/chat/completions") + "/api/tags"
                collection = "models"
            else:
                path = p.path.removesuffix("/chat/completions") + "/models"
                collection = "data"
        payload = _get_json(spec.endpoint, path, headers)
        rows = _model_rows(payload, collection, spec.provider)
        if not rows:
            return ConnectionCheck(False, NO_INSTALLED_MODEL if spec.provider == "ollama" else
                                   "The service answered, but it lists no models. Load a model where the "
                                   "service runs, then check again.")
        if spec.model not in rows:
            return ConnectionCheck(False, "Service reached. This model was not listed; choose a listed model and check again.", _model_names(rows))
        metadata = dict(rows[spec.model])
        # Evidence of what a llama.cpp server loaded comes only from SYNAPSE's
        # own /props read below, never from a field in the model list (a relay
        # can pass another service's rows through).
        metadata.pop("llama_props", None)
        if spec.provider == "ollama":
            try:
                # 2 s, as /props below: the send's check waits for it on the panel's thread.
                metadata["show"] = _show_json(spec, headers, timeout=2.0)
            except Exception:
                # A failed detail check cannot erase a successful list check or
                # turn unknown capabilities into evidence from a model name.
                metadata["show"] = {"capabilities": None}
        elif spec.provider in _LLAMA_PROPS_PROVIDERS and is_loopback(spec.endpoint):
            # A llama.cpp server on this machine reports what it loaded. Loopback
            # only, no body; a server that is not llama.cpp leaves this unknown.
            try:
                props = _get_json(spec.endpoint, "/props", headers, timeout=2.0)
            except Exception as exc:  # noqa: BLE001 -- not llama.cpp, or down: location stays unknown
                logger.debug("connection check: /props unavailable: %s", exc)
                props = None
            if isinstance(props, dict):
                metadata["llama_props"] = {k: props[k] for k in _LLAMA_PROPS_FIELDS if k in props}
        facts = ConnectionFacts(spec, metadata, time.time())
        detail = " Capabilities unknown." if facts.capabilities is None else " Reported capabilities: " + (", ".join(sorted(facts.capabilities)) or "none") + "."
        return ConnectionCheck(True, "Service reached · model listed · generation untested. Location: " + facts.location + "." + detail,
                               _model_names(rows), facts)
    except MetadataError as exc:
        if exc.reason == "http_404" and spec.provider == "custom":
            return ConnectionCheck(False, "The service answered, but there is no list of models at this address. "
                                   "Many addresses end in /v1, " + ADDRESS_EXAMPLES)
        return ConnectionCheck(False, str(exc), unreachable=exc.reason == "not_running")
    except Exception:
        # Do not echo response bodies, transport errors, or entered secrets.
        return ConnectionCheck(False, "Could not check the service. Check the address, key, and whether it is running.")
