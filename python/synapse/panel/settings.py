"""Panel settings — persisted engine/model picks + the Custom provider config.

One JSON file at ``<repo>/.synapse/panel_settings.json`` (install-scoped state;
``/.synapse/`` is gitignored). Repo root is resolved by package-absolute path
(the ``host/auth.py`` idiom) — Houdini launches from an unrelated CWD.

Schema v3::

    {"version": 3,
     "profile": "expert",              # curious | expert | ml — exactly three
     "fresh_install": true,            # picker flag; see load_settings
     "provider_id": "claude",
     "model_by_provider": {"claude": "claude-sonnet-4-6", ...},
     "model_choice": {"mode": "exact", "value": "claude-sonnet-4-6"},
     "custom": {"base_url": "", "model": "", "key_env": ""},
     "composer_height": null}          # int, the artist's dragged composer
                                       # height; null = never dragged → the
                                       # panel opens it centred (L5-22)

``model_choice`` is the profile-aware pick: ``curious`` writes ``semantic``
(``free_local`` | ``balanced`` | ``best``), ``expert``/``ml`` write ``exact``
model ids. A semantic value becomes a concrete id ONLY at compose time
(:func:`resolve_model_choice`, reading the L4-2a catalog) — never at write
time, so the pick tracks the catalog as it changes.

v1 files (no ``profile`` key) migrate at load: profile ``expert``, and the
active provider's ``model_by_provider`` pick carries over as an ``exact``
``model_choice``. v2 files (no ``composer_height`` key) migrate at load the
same way: the key reads ``None`` — never dragged — so the panel opens the
composer centred (L5-22); a grip drag persists on release and is restored
in preference to the centred default thereafter.

``load_settings`` returns defaults on a missing/corrupt/unshaped file — it
never raises and never blocks boot (the ``_load_dotenv`` posture).
``save_settings`` writes atomically (tmp + ``os.replace``), best-effort.
Qt-free, hou-free.

``SwitcherState`` (L5-4) is the Qt-free state core of the panel's profile
tab strip: restore-on-construct, validated write-through select.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import re
import tempfile
import time
from pathlib import Path

logger = logging.getLogger(__name__)

SETTINGS_VERSION = 3    # v3 (L5-22): + composer_height

PROFILES = ("curious", "expert", "ml")
"""Exactly three. The write-side rule the panel enforces: ``curious`` picks
semantically, ``expert``/``ml`` pick exact model ids."""

SEMANTIC_VALUES = ("free_local", "balanced", "best")

ORGANISE_BUILDS_DEFAULT = True
"""The organiser after a build (colours, boxes, notes) when the artist has not
chosen. The one constant to flip. On since 5.108: it moves only nodes SYNAPSE
made in that turn, and adds an undo step only when it draws or changes a box or
a note. Its notes are scene content the model reads back, and that effect has not
been measured. The setting is kept in the file only once the artist sets it, so a
flip reaches everyone else."""

_DEFAULTS = {
    "version": SETTINGS_VERSION,
    "profile": "expert",
    "fresh_install": True,
    "provider_id": "claude",
    "model_by_provider": {},
    "model_choice": {"mode": "exact", "value": ""},
    "custom": {"base_url": "", "model": "", "key_env": ""},
    "composer_height": None,    # None = never dragged → centred (L5-22)
    "routing_mode": "chosen_model",
    "jev_routing_mode": "off",  # Optional shadow measurement; never generation routing.
    "jev_suggestions_enabled": False,  # Explicit action ranking; separate from measurement.
    "task_need": "conversation",
    "notifications": {"quiet": False, "desktop": False,
                      "completions": True, "connections": True},
}

_SIZE_HINT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*b\b", re.IGNORECASE)


def _repo_root() -> Path:
    """``settings.py`` lives at ``<root>/python/synapse/panel/settings.py`` →
    ``parents[3]`` is the repo root (the ``auth.py`` idiom)."""
    return Path(__file__).resolve().parents[3]


def settings_path() -> Path:
    """Where the artist's picks live. ``SYNAPSE_PANEL_SETTINGS`` overrides
    (audits and tests point it at a scratch file so a verdict never depends
    on, or rewrites, the artist's state - CTO B4 2026-09-05)."""
    override = os.environ.get("SYNAPSE_PANEL_SETTINGS", "").strip()
    if override:
        return Path(override)
    return _repo_root() / ".synapse" / "panel_settings.json"


def default_settings() -> dict:
    return copy.deepcopy(_DEFAULTS)


def organise_builds(settings: dict | None = None) -> bool:
    """Should a finished build be organised? The artist's choice, else the default."""
    chosen = (load_settings() if settings is None else settings).get("organise_builds")
    return chosen if isinstance(chosen, bool) else ORGANISE_BUILDS_DEFAULT


def _sanitized_choice(mc: object) -> dict | None:
    """``model_choice`` if well-shaped, else ``None``. Semantic values are a
    closed set (``SEMANTIC_VALUES``); an exact value is any string, ``""``
    included (no pick made yet)."""
    if not isinstance(mc, dict):
        return None
    mode, value = mc.get("mode"), mc.get("value")
    if mode not in ("semantic", "exact") or not isinstance(value, str):
        return None
    value = value.strip()
    if mode == "semantic" and value not in SEMANTIC_VALUES:
        return None
    return {"mode": mode, "value": value}


def load_settings(path: Path | None = None) -> dict:
    """Read + sanitize the settings file; defaults on any failure.

    ``fresh_install`` answers "may the panel show the (skippable) profile
    picker?": ``True`` until a well-shaped file is read. A file without the
    key (v1) reads ``False`` — a configured install predates the picker.
    Skipping the picker keeps the default profile, ``expert``.
    """
    out = default_settings()
    try:
        # An ordinary preferences write must not repair ambiguous authority
        # fields into a permissive value. Explicit project selection can repair.
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("Duplicate settings field")
                result[key] = value
            return result
        with (path or settings_path()).open("rb") as stream:
            raw = stream.read(65537)
        if len(raw) > 65536:
            raise ValueError("Oversized settings")
        data = json.loads(raw, object_pairs_hook=unique)
    except FileNotFoundError:
        return out
    except Exception:
        out["model_policy_path"] = None
        return out
    if not isinstance(data, dict):
        out["model_policy_path"] = None
        return out
    out["fresh_install"] = data.get("fresh_install") is True
    if isinstance(data.get("provider_id"), str) and data["provider_id"]:
        out["provider_id"] = data["provider_id"]
    mbp = data.get("model_by_provider")
    if isinstance(mbp, dict):
        out["model_by_provider"] = {
            k: v for k, v in mbp.items()
            if isinstance(k, str) and isinstance(v, str) and v
        }
    cust = data.get("custom")
    if isinstance(cust, dict):
        for key in ("base_url", "model", "key_env"):
            v = cust.get(key)
            if isinstance(v, str):
                out["custom"][key] = v.strip()
    if data.get("profile") in PROFILES:
        out["profile"] = data["profile"]
    # else: v1 file or unknown value — expert by definition
    choice = _sanitized_choice(data.get("model_choice"))
    if choice is None:
        # v1 migration (and the bad-shape fallback): the active provider's
        # pick carries over as an exact id
        choice = {"mode": "exact",
                  "value": out["model_by_provider"].get(out["provider_id"], "")}
    out["model_choice"] = choice
    # Policy selection is an authority, not a cosmetic preference. Preserve
    # even malformed values so an unrelated UI save cannot turn refusal into
    # the permissive default. model_access validates them before every send.
    for key in ("model_policy_path", "model_policy_generation"):
        if key in data:
            out[key] = data[key]
    if data.get("routing_mode") in ("chosen_model", "prefer_checked_local"):
        out["routing_mode"] = data["routing_mode"]
    if data.get("jev_routing_mode") in ("off", "shadow"):
        out["jev_routing_mode"] = data["jev_routing_mode"]
    # Locked assets (server/locked_hda.py): present only when the artist set
    # it, so an absent key falls through to UNLOCK_LOCKED_ASSETS_DEFAULT.
    if data.get("unlock_locked_assets") in ("created_this_request", "always", "never"):
        out["unlock_locked_assets"] = data["unlock_locked_assets"]
    if type(data.get("jev_suggestions_enabled")) is bool:
        out["jev_suggestions_enabled"] = data["jev_suggestions_enabled"]
    if type(data.get("organise_builds")) is bool:
        out["organise_builds"] = data["organise_builds"]
    if data.get("task_need") in ("conversation", "tools", "vision"):
        out["task_need"] = data["task_need"]
    notifications = data.get("notifications")
    if isinstance(notifications, dict):
        for key in out["notifications"]:
            if type(notifications.get(key)) is bool:
                out["notifications"][key] = notifications[key]
    ch = data.get("composer_height")
    if isinstance(ch, int) and not isinstance(ch, bool) and ch > 0:
        out["composer_height"] = ch
    # else: v2 file or junk value — None keeps the centred first run (L5-22)
    return out


def save_settings(settings: dict, path: Path | None = None, *, _project_selection=None) -> bool:
    """Atomic write (tmp + ``os.replace``). Best-effort — returns False rather
    than raise (a locked/read-only disk must never break a provider switch)."""
    target = path or settings_path()
    tmp = None
    lock = target.with_name(target.name + ".lock")
    lock_fd = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(10):
            try:
                lock_fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                break
            except FileExistsError:
                try:    # left by a crash: a save takes milliseconds
                    if time.time() - lock.stat().st_mtime > 30:
                        lock.unlink()
                        continue
                except OSError:
                    pass
                time.sleep(.01)
        if lock_fd is None:
            return False
        # Cosmetic saves can come from another window or process with an old
        # snapshot. Only the explicit project selector may replace authority.
        payload = dict(settings)
        current = load_settings(target)
        for key in ("model_policy_path", "model_policy_generation"):
            payload.pop(key, None)
            if key in current:
                payload[key] = current[key]
        if _project_selection is not None:
            payload["model_policy_path"], payload["model_policy_generation"] = _project_selection
        with tempfile.NamedTemporaryFile(prefix=".panel-settings-", suffix=".tmp",
                                         dir=target.parent, delete=False) as stream:
            tmp = Path(stream.name)
            stream.write(json.dumps(payload, indent=2, sort_keys=True).encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, target)
        tmp = None
        return True
    except Exception as exc:
        logger.debug("panel settings save skipped: %s", exc)
        return False
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        if lock_fd is not None:
            os.close(lock_fd)
            try:
                lock.unlink(missing_ok=True)
            except OSError:
                pass


COMPOSER_FLOOR = 64
"""Composer height rails, mirroring the panel's own (the values the resize
grip already enforces). The panel passes ITS rails into
:func:`composer_start_height`; these defaults serve headless callers."""
COMPOSER_MAX = 600


def composer_start_height(persisted, shared_h,
                          floor=COMPOSER_FLOOR, max_h=COMPOSER_MAX):
    """The height the composer opens at (L5-22).

    The artist's persisted drag (``composer_height``) wins whenever it is a
    positive int — the panel keeps THEIR answer, never re-imposes its own
    (L6). Otherwise first run: half of ``shared_h``, the space the chat and
    the composer share, so the divider lands equidistant between prompt and
    chat instead of at the old 132 constant. Both answers clamp to
    ``floor``..``max_h`` so a short pane still leaves room to type and a
    tall one never swallows the chat, and a persisted drag from a taller
    dock is capped to what THIS pane can hold. Pure and Qt-free: the panel
    measures, this decides, the artist overrides.
    """
    if (isinstance(persisted, int) and not isinstance(persisted, bool)
            and persisted > 0):
        h = persisted
    else:
        h = int(shared_h) // 2
    # CTO B4 ruling 2026-09-05: the artist's answer wins, but never past
    # the space this pane actually has. A drag persisted on a tall dock
    # (514px) re-applied to a 420px dock pushed Send 441px below the pane
    # (G3 'input not clipped' FAIL). The ceiling leaves the chat at least
    # one floor's worth; on a pane too short for both, floor still wins.
    ceiling = max_h
    if int(shared_h) > 0:
        ceiling = max(floor, min(max_h, int(shared_h) - floor))
    return max(floor, min(ceiling, h))


def _size_hint(model_id: str) -> float:
    """Parameter-count hint from the model id (``qwen3:32b`` → 32.0); 0.0
    when the id carries none — unhinted models rank smallest, never error."""
    m = _SIZE_HINT_RE.search(model_id)
    return float(m.group(1)) if m else 0.0


def resolve_model_choice(settings: dict,
                         catalog_path: str | os.PathLike | None = None) -> str:
    """Concrete model id for the persisted ``model_choice`` — compose-time only.

    ``exact`` returns the stored id verbatim (no catalog read). ``semantic``
    reads the L4-2a catalog (one local file, no network) and ranks by the
    parameter-size hint in the id: ``free_local`` = fastest local entry,
    ``balanced`` = median size, ``best`` = largest. Returns ``""`` when
    nothing qualifies — a determinate "no model", never an exception. This is
    the ONLY place a semantic value becomes concrete; write paths persist the
    token untouched so the pick tracks the catalog as it changes.
    """
    choice = _sanitized_choice(settings.get("model_choice"))
    if choice is None:
        return ""
    if choice["mode"] == "exact":
        return choice["value"]
    try:
        from .providers.catalog import load_catalog
    except Exception as exc:  # pragma: no cover — packaging breakage only
        logger.debug("catalog unavailable for semantic resolve: %s", exc)
        return ""
    entries = list(load_catalog(catalog_path))
    if not entries:
        return ""
    want = choice["value"]
    if want == "free_local":
        local = [e for e in entries if e.local]
        if not local:
            return ""
        local.sort(key=lambda e: (
            e.latency_ms if e.latency_ms is not None else float("inf"),
            _size_hint(e.id), e.id))
        return local[0].id
    ranked = sorted(entries, key=lambda e: (_size_hint(e.id), e.id))
    if want == "best":
        return ranked[-1].id
    return ranked[len(ranked) // 2].id    # balanced — the median-size entry


class SwitcherState:
    """State core of the panel's profile tab strip (L5-4).

    Qt-free on purpose: the tab strip delegates selection + persistence here
    so the logic tests headless; the panel owns the Qt recompose half.

    * **restore** — construction reads the persisted profile
      (missing/corrupt file → ``expert``, the ``load_settings`` posture).
    * **select** — validates against ``PROFILES``, persists write-through
      (read-modify-write, so sibling keys survive), and returns ``True``
      only when the selection changed — the caller's cue to recompose.
      Persistence stays best-effort (``save_settings``): a failed write
      still switches the live session, and ``persist_ok`` records the
      failure so the panel can say so instead of pretending it saved.
    """

    def __init__(self, path: Path | None = None):
        self._path = path
        self.profile = load_settings(path)["profile"]
        self.persist_ok = True

    def select(self, profile: str) -> bool:
        if profile not in PROFILES or profile == self.profile:
            return False
        st = load_settings(self._path)
        st["profile"] = profile
        self.persist_ok = save_settings(st, self._path)
        self.profile = profile
        return True


def merged_model_picks(settings: dict, defaults: dict) -> dict:
    """Persisted ``model_by_provider`` merged over the registry defaults —
    unknown provider ids are dropped (a retired engine never resurrects)."""
    out = dict(defaults)
    for pid, mid in (settings.get("model_by_provider") or {}).items():
        if pid in out and isinstance(mid, str) and mid:
            out[pid] = mid
    return out
