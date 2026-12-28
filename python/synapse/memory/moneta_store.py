"""MonetaBackedStore — SYNAPSE MemoryStore backed by the Moneta engine (Mile 4).

Replaces the JSONL ``MemoryStore`` so the two-store divergence, the dead gauge,
and the empty stubs become *structurally* impossible: there is one store, and
``count()`` reads the engine's live entity count directly.

Mapping:
  * Each SYNAPSE ``Memory`` is serialized whole (``Memory.to_json()``) into a
    Moneta deposit's ``payload`` — it round-trips byte-for-byte.
  * ``content`` is embedded (pinned ``Embedder``) for vector recall.
  * Importance signals (decision / SHOW tier / gate source) map to a
    ``protected_floor`` so pinned memories resist Moneta's time-decay.
  * Reads enumerate the engine (``ecs.iter_rows``), deserialize payloads back
    to ``Memory``, and apply SYNAPSE's filtering/scoring here. Keyword recall is
    preserved exactly (see :func:`score_memories`); vector recall is a
    deliberate later upgrade, measured against keyword recall in shadow first.

This class is pure logic over an injected, caller-owned Moneta handle (Moneta
enforces single-owner URI locking). The factory :meth:`from_storage_dir` builds
a durable handle; tests inject an ephemeral one.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from ..core.file_lock import locked
from ..core.patient_write import PATIENCE, patiently
from .models import (
    LinkType,
    Memory,
    MemoryQuery,
    MemorySearchResult,
    MemoryTier,
    MemoryType,
)

logger = logging.getLogger(__name__)

# Importance -> protected_floor. Pinned memories resist Moneta's decay.
_DEFAULT_PROTECTED_FLOOR = 0.9

# B1 -- the switch that arms the opportunistic prune inside ``add()``.
# Default OFF. The measured case for defaulting it OFF is recorded in full on
# the branch itself (see ``MonetaBackedStore.add``); do not re-arm it from here
# without reading that block first.
AUTO_CONSOLIDATE_ENV = "SYNAPSE_AUTO_CONSOLIDATE"
_TRUTHY = ("1", "true", "yes", "on")

# Opt-in for the ``sleep_pass`` command. Exactly "1"; the command itself is
# gated in ``server/handlers_memory.py``, which reads it from here.
SLEEP_PASS_OPT_IN_ENV = "SYNAPSE_ALLOW_SLEEP_PASS"


def _auto_consolidate_env_armed() -> bool:
    """True only when ``$SYNAPSE_AUTO_CONSOLIDATE`` is explicitly truthy.

    Same shape as ``core.floor_gate._fsync_is_synchronous`` and ``core.logfile``
    -- absent, empty, or unparseable all read as OFF, so a typo in the launching
    shell disarms a destructive path rather than arming one. The asymmetry is
    deliberate: the cost of a missed prune is disk, the cost of an unwanted
    prune is user memory that nothing can give back.
    """
    return os.environ.get(AUTO_CONSOLIDATE_ENV, "").strip().lower() in _TRUTHY


@dataclass(frozen=True)
class PruneAudit:
    """What a sleep pass actually removed — the lossless prune record.

    ``run_sleep_pass`` is the one destructive memory op (it permanently prunes
    unprotected memories). Moneta's ``ConsolidationResult`` reports only counts;
    this captures the ids + payloads + types of what was removed, so data loss
    is never silent. Back-compatible: ``.pruned``/``.staged``/``.attention_updated``
    mirror the old return shape.
    """

    pruned_ids: List[str] = field(default_factory=list)          # SYNAPSE Memory.id
    pruned_entity_ids: List[str] = field(default_factory=list)   # Moneta UUID (str)
    pruned_payloads: Dict[str, str] = field(default_factory=dict)
    pruned_types: Dict[str, str] = field(default_factory=dict)
    count_before: int = 0
    count_after: int = 0
    attention_updated: int = 0
    staged: int = 0

    @property
    def pruned(self) -> int:
        return len(self.pruned_entity_ids)


# -- Process-lifetime sleep-pass counter (read by the doctor) -----------------
#
# ``run_sleep_pass`` is reached from the APPROVE-gated ``synapse_sleep_pass``
# handler and from the opt-in every-100th-add trigger (``_maybe_auto_
# consolidate``). Both go through :meth:`MonetaBackedStore.run_sleep_pass`, so
# that method is the one place that counts. Module state, not an instance
# attribute: ``reset_synapse_memory()`` builds a new store, and a count that
# reset with it would say "never ran" about a pass that already pruned rows.
# The lock is a leaf (nothing else is taken while it is held), so recording
# from inside a store's own lock cannot deadlock.

_SLEEP_PASS_LOCK = threading.Lock()


def _fresh_sleep_pass_stats() -> Dict[str, Any]:
    return {"count": 0, "completed": 0, "failed": 0,
            "last_at": None, "last_monotonic": None, "last_result": None}


_SLEEP_PASS_STATS: Dict[str, Any] = _fresh_sleep_pass_stats()


def _record_sleep_pass(outcome: str, audit: Optional[PruneAudit],
                       error: Optional[BaseException] = None) -> None:
    """Count one pass that returned (``completed``) or raised (``failed``).

    ``audit`` is the pass's prune record, or None when a failed pass could not
    be diffed. Never raises: it runs inside ``run_sleep_pass``'s failure arm
    just before the ORIGINAL exception is re-raised, and a second failure here
    must not replace it.
    """
    try:
        summary = {
            "outcome": outcome,
            "pruned": audit.pruned if audit is not None else None,
            "staged": audit.staged if audit is not None else None,
            "attention_updated": audit.attention_updated if audit is not None else None,
            "count_before": audit.count_before if audit is not None else None,
            "count_after": audit.count_after if audit is not None else None,
            "error": None if error is None else f"{type(error).__name__}: {error}",
        }
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with _SLEEP_PASS_LOCK:
            _SLEEP_PASS_STATS["count"] += 1
            _SLEEP_PASS_STATS[outcome] += 1
            _SLEEP_PASS_STATS["last_at"] = stamp
            _SLEEP_PASS_STATS["last_monotonic"] = time.monotonic()
            _SLEEP_PASS_STATS["last_result"] = summary
    except Exception as exc:  # noqa: BLE001 -- counting must never mask the pass's own outcome
        logger.warning("sleep-pass counter could not record a %s pass (%s: %s)",
                       outcome, type(exc).__name__, exc)


def sleep_pass_stats() -> Dict[str, Any]:
    """Every sleep pass this process ran, through any store. A copy.

    ``count`` = ``completed`` + ``failed``. ``last_at`` is UTC ISO-8601 and
    ``last_monotonic`` the matching ``time.monotonic()``; ``last_result``
    carries ``outcome``, ``pruned``, ``staged``, ``attention_updated``,
    ``count_before``, ``count_after`` and ``error``. A pass that raised is
    counted ``failed`` with what it had already pruned, because Moneta prunes
    before it stages. A pass stopped by ``KeyboardInterrupt`` or
    ``SystemExit`` is not counted: the process is being stopped.
    """
    with _SLEEP_PASS_LOCK:
        stats = dict(_SLEEP_PASS_STATS)
        if stats["last_result"] is not None:
            stats["last_result"] = dict(stats["last_result"])
    return stats


def _reset_sleep_pass_stats_for_tests() -> None:
    """Zero the counter. Tests only: production never forgets a pass."""
    with _SLEEP_PASS_LOCK:
        _SLEEP_PASS_STATS.clear()
        _SLEEP_PASS_STATS.update(_fresh_sleep_pass_stats())


# Seconds one Houdini waits while another saves the same project's memory. After a
# save that was already refused it barely waits: the panel must not stall.
_TURN, _TURN_OWED = 1.0, 0.1
_HELD = 5.0     # seconds an open waits for a snapshot that another program holds


@contextlib.contextmanager
def _turn_on(path, patience=_TURN):
    """This project's memory for one writer at a time (two Houdinis can have it open).
    Yields "" while held, else why it isn't ours. The system frees it when a process dies."""
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(locked(path, patience))
            busy = ""
        except PermissionError:
            busy = "another Houdini is saving this project's memory"
        yield busy


_CREATED = re.compile(r'created_at\\?": \\?"(\d{4}-\d\d-\d\dT[\d:]+Z)')


def _memory_id(payload) -> str | None:
    try:
        return json.loads(payload).get("id")
    except (TypeError, ValueError, AttributeError):
        return payload


def score_memories(
    memories: Iterable[Memory], query: MemoryQuery
) -> List[MemorySearchResult]:
    """Faithful re-implementation of ``MemoryStore.search`` scoring (parity target).

    The narrowing predicates mirror the by_type / by_tag / by_keyword index
    narrowing (raw, case-sensitive tag match — matching ``search``, not
    ``get_by_tag``); the scoring mirrors the tag/keyword/text weights and the
    ``(-score, id)`` deterministic sort. Kept standalone so the JSONL store is
    untouched; Mile 5's shadow harness measures any divergence empirically.
    """
    pool = list(memories)
    if query.memory_types:
        types = set(query.memory_types)
        pool = [m for m in pool if m.memory_type in types]
    if query.tags:
        qtags = set(query.tags)
        pool = [m for m in pool if qtags & set(m.tags)]
    if query.keywords:
        qkw = set(query.keywords)
        pool = [m for m in pool if qkw & set(m.keywords)]

    results: List[MemorySearchResult] = []
    for memory in pool:
        if memory.is_consolidated and not query.include_consolidated:
            continue
        if query.tier and memory.tier != query.tier:
            continue
        if query.source and memory.source != query.source:
            continue
        if query.since and memory.created_at < query.since:
            continue
        if query.until and memory.created_at > query.until:
            continue

        score = 0.0
        match_reasons: List[str] = []

        if query.tags:
            matching_tags = set(query.tags) & set(memory.tags)
            if matching_tags:
                score += len(matching_tags) * 0.2
                match_reasons.append(f"tags: {', '.join(matching_tags)}")
        if query.keywords:
            matching_keywords = set(query.keywords) & set(memory.keywords)
            if matching_keywords:
                score += len(matching_keywords) * 0.2
                match_reasons.append(f"keywords: {', '.join(matching_keywords)}")
        if query.text:
            text_lower = query.text.lower()
            content_lower = memory.content.lower()
            summary_lower = memory.summary.lower()
            if text_lower in content_lower:
                score += 0.5
                match_reasons.append("content match")
            if text_lower in summary_lower:
                score += 0.3
                match_reasons.append("summary match")
            words = text_lower.split()
            word_matches = sum(
                1 for w in words if w in content_lower or w in summary_lower
            )
            if word_matches > 0:
                score += word_matches * 0.1
                match_reasons.append(f"{word_matches} word matches")

        if not query.text and not query.tags and not query.keywords:
            score = 0.5

        if score > 0:
            results.append(
                MemorySearchResult(
                    memory=memory,
                    score=min(1.0, score),
                    match_reasons=match_reasons,
                )
            )

    # Recency-aware ranking, IDENTICAL to MemoryStore/SqliteStore so recall parity holds
    # (test_moneta_store ranking parity): score desc, then fresher-first (created_at is an
    # ISO-8601 string, lexical desc == chronological desc), then id asc. Layered stable sorts.
    results.sort(key=lambda r: r.memory.id)
    results.sort(key=lambda r: r.memory.created_at, reverse=True)
    results.sort(key=lambda r: r.score, reverse=True)
    if query.limit > 0:
        results = results[: query.limit]
    return results


class MonetaUpdateNotSupported(NotImplementedError):
    """Moneta is append/consolidate; in-place update/delete/clear is not clean."""


class DuplicateMemoryIdentityError(ValueError):
    """``add()`` refused a payload under an identity the store already holds.

    R-033 / incident B2. ``Memory`` ids are content-addressed
    (``models.Memory._generate_id``: content + created_at + type), so the same
    content stored in the same second collides by construction, and a caller
    that re-uses an id with a *different* payload is how one identity ended up
    on two rows in the primary (and, in the mirror, on two JSONL lines -- the
    2026-09-15 DEGRADED-store incident). ``add()`` now CONVERGES on a
    byte-equal retry and raises this type on a conflicting one, instead of
    accepting a second row that the primary's own strict consumers
    (``memory_lifecycle._records``, ``add_durable_if_absent``) then reject.

    Subclasses :class:`ValueError` because the pre-existing conflict paths in
    this module raised that; callers that catch ``ValueError`` keep working.

    Attributes
    ----------
    memory_id:
        The identity the caller tried to store.
    existing_payloads:
        Every payload already stored under that identity, in engine order.
        An identical retry never reaches this exception -- it converges.
    """

    def __init__(self, memory_id: str, existing_payloads: List[str]):
        self.memory_id = memory_id
        self.existing_payloads = list(existing_payloads)
        super().__init__(
            f"Memory identity {memory_id!r} is already stored with different "
            f"or duplicate data ({len(self.existing_payloads)} row(s)); add() "
            "refused to deposit a second identity"
        )


def _identity_payloads(rows, memory_id: str) -> List[str]:
    """Every payload ``rows`` holds under ``memory_id`` (raw stored strings).

    The ``memory_id in payload`` pre-filter keeps the add() guard cheap: a row
    that cannot contain the identity is skipped without a JSON parse, so the
    cost is one substring scan over the engine per add rather than a full
    deserialize. Only rows that pass the filter are parsed, and only their
    ``id`` field is compared. Unreadable rows are skipped -- every read path in
    this adapter treats one corrupt row as a skip, never as a fatal.
    """
    matches: List[str] = []
    for row in rows:
        payload = getattr(row, "payload", None)
        if not isinstance(payload, str) or memory_id not in payload:
            continue
        try:
            payload_obj = json.loads(payload)
        except (TypeError, ValueError):
            continue
        if isinstance(payload_obj, dict) and payload_obj.get("id") == memory_id:
            matches.append(payload)
    return matches


def _same_identity_payload(stored: str, payload: str) -> bool:
    """Is ``stored`` the same record as ``payload``, byte for byte or by value?

    ``Memory.to_json()`` is ``json.dumps(..., sort_keys=True)``, so equal
    records serialize identically; the round-trip comparison is the same rule
    ``add_durable_if_absent`` applies (``matches[0].to_json() ==
    memory.to_json()``) and it only runs for the rare identity that actually
    collided.
    """
    if stored == payload:
        return True
    try:
        return Memory.from_json(stored).to_json() == payload
    except (TypeError, ValueError, KeyError, AttributeError):
        return False


def _live_duplicate_plan(rows) -> List[Dict[str, Any]]:
    """Plan one survivor per duplicated identity across live engine rows.

    The selection rule is ``primary_repair``'s, reused rather than
    re-implemented: the richest payload, the earlier row on a tie. If the two
    drifted apart, an in-product repair and the offline CLI would keep
    different copies of the same id, and ``_dual_write_jsonl`` re-appends on
    exactly that disagreement -- the re-poisoning mechanism
    ``primary_repair``'s docstring names.
    """
    from .primary_repair import canonical, richness

    by_id: Dict[str, List[tuple]] = {}
    for index, row in enumerate(rows):
        payload = getattr(row, "payload", None)
        if not isinstance(payload, str):
            continue
        try:
            payload_obj = json.loads(payload)
        except (TypeError, ValueError):
            continue
        memory_id = payload_obj.get("id") if isinstance(payload_obj, dict) else None
        if not isinstance(memory_id, str) or not memory_id:
            continue
        by_id.setdefault(memory_id, []).append(
            (index, getattr(row, "entity_id", None), payload_obj, payload)
        )

    plan: List[Dict[str, Any]] = []
    for memory_id, group in by_id.items():
        if len(group) <= 1:
            continue
        best = max(group, key=lambda item: (richness(item[2]), -item[0]))
        plan.append({
            "memory_id": memory_id,
            "count": len(group),
            "distinct_payloads": len({canonical(item[2]) for item in group}),
            "keep_index": best[0],
            "keep_entity": best[1],
            "drop": [
                (item[0], item[1], item[3])
                for item in group if item[0] != best[0]
            ],
        })
    plan.sort(key=lambda entry: entry["keep_index"])
    return plan


class MonetaBackedStore:
    """``MemoryStore``-compatible facade over a single Moneta handle.

    Durability
    ----------
    Every ``add()`` attempts a synchronous snapshot. Legacy callers retain
    best-effort error logging; a returned ID alone is not a durable receipt.
    ``add_durable_if_absent()`` is the opt-in strict boundary: it requires a
    persistent, readable store, propagates snapshot failures, and resolves
    retries by immutable memory identity before depositing again.

    When a prune is opted into, successful vector searches call
    ``signal_attention``, so the WAL (``wal.log``) may contain attention
    updates; otherwise it stays empty. Deposits are persisted through
    the snapshot below; an attention WAL is not proof of deposit journalling.

    The per-record JSON file (``snapshot.json``) is the durable source of
    truth. A corrupt snapshot is quarantined (renamed with a ``.corrupt-``
    suffix) and the store starts fresh, rather than crashing startup or
    silently abandoning the file. The background snapshot daemon is
    deliberately NOT started — under the async server it races the ECS
    single-writer (FC4).
    """

    def __init__(self, handle, embedder, *, protected_floor: float = _DEFAULT_PROTECTED_FLOOR,
                 cortex=None, jsonl_net=None):
        self._handle = handle
        self._embedder = embedder
        self._protected_floor = protected_floor
        # W3-STORE secondary sinks (both optional; None preserves the pure
        # engine-only adapter that tests inject). ``_cortex`` is a
        # UsdCortexStore that materializes cortex_root.usda so the doctor sees a
        # typed substrate; ``_jsonl_net`` is a JSONL MemoryStore safety net so a
        # memory never lands ONLY in moneta (dual-write, the wave non-negotiable).
        # Neither is authoritative for reads -- moneta stays the substrate.
        self._cortex = cortex
        self._jsonl_net = jsonl_net
        self._sidecar_ensured = False
        # Stamp the embedder id onto the store so a future embedder swap can
        # detect entries that need re-embedding (handoff capsule PARKED note).
        self.embedder_id = getattr(embedder, "id", "unknown")
        # FC4: serialize ALL engine access. Moneta's ECS is single-writer —
        # concurrent deposit/iterate/prune corrupts its swap-and-pop index. This
        # RLock makes the adapter thread-safe by construction. It guards ONLY
        # in-process Python state and is never held across an hdefereval
        # main-thread hop (this adapter makes zero hou.* calls — see the
        # no-hou-import guard test), so it cannot deadlock the async server.
        # RLock (not Lock) because close() -> save() is a guarded-calls-guarded edge.
        self._lock = threading.RLock()
        self._last_save: float = 0.0
        # Two Houdinis on one folder: each save writes the whole engine, so it first
        # takes in the rows of a snapshot the other one wrote.
        self._seen: tuple = ()              # the snapshot as this session last read or wrote it
        self._removed_seen: tuple = ()
        self._gone: set = set()             # memory and entity ids in removed.ids
        self._fresh: list = []              # ids deposited since the last snapshot landed
        self._save_interval: float = 30.0
        self._add_count: int = 0
        self._load_issue: Optional[str] = None
        self._unsaved = ""      # why the last snapshot failed, "" once one landed
        self._strict_deposit_failed = False
        # B1: the "consolidation is due and is being skipped" warning is latched
        # to ONE line per store. The condition it reports stays true on every
        # hundredth add for the rest of the process's life; logging it each time
        # would bury the signal in the log nobody reads -- which is exactly how
        # a DEGRADED store went unnoticed for two days.
        self._auto_consolidate_skip_logged = False

    # Protected memories (decisions / show-tier / gate) are exactly the
    # keep-forever set, so the per-handle protected quota is set high: Moneta's
    # default 100 is a backstop that would silently demote the 101st pin to
    # prunable (CRUCIBLE finding). We never want that for SYNAPSE.
    _PROTECTED_QUOTA = 100_000

    # B1: the opportunistic prune in ``add()`` is OPT-IN and defaults OFF.
    # ``None`` means "no opinion here, defer to $SYNAPSE_AUTO_CONSOLIDATE"; a
    # test or an operator pins it per-instance
    # (``store.auto_consolidate = True``/``False``) without mutating the process
    # environment, which no test can do safely while it shares an interpreter.
    auto_consolidate: Optional[bool] = None

    # No folder shared with another Houdini until from_storage_dir says so.
    _shared: Path | None = None    # the .moneta folder
    _recovers = False              # may bring records back from memory.jsonl
    _busy: str | None = None       # None: no turn open; "": ours; else why not

    @classmethod
    def from_storage_dir(
        cls,
        storage_dir,
        embedder=None,
        *,
        protected_floor: float = _DEFAULT_PROTECTED_FLOOR,
        protected_quota: int = _PROTECTED_QUOTA,
        dual_write_jsonl: Optional[bool] = None,
        require_compatible_snapshot: bool = False,
    ) -> "MonetaBackedStore":
        """Build a durable, project-scoped Moneta-backed store.

        Snapshot + WAL live under ``<storage_dir>/.moneta/``; the ``storage_uri``
        is stable per project dir so the URI lock and snapshot reload key are
        consistent across restarts. The background snapshot daemon is NOT
        started here — under the async server it races the ECS single-writer
        (FC4). Persistence is via :meth:`save` (synchronous snapshot).

        A corrupt snapshot is quarantined (renamed, preserved) and the store
        starts fresh, rather than crashing startup or silently abandoning the
        file — Moneta's ``hydrate()`` does a bare ``json.load`` (CRUCIBLE finding).
        """
        from .embedding import HashEmbedder, SemanticEmbedder
        from . import moneta_runtime as mr

        if not mr.moneta_available():
            raise RuntimeError(
                f"Moneta backend requested but not importable: {mr.import_error()}"
            )
        if embedder is None:
            try:
                embedder = SemanticEmbedder()
                logger.info(
                    "Using SemanticEmbedder (%s) as default embedder",
                    embedder.id,
                )
            except Exception as exc:
                logger.warning(
                    "SemanticEmbedder init failed (%s: %s); falling back to HashEmbedder",
                    type(exc).__name__, exc,
                )
                embedder = HashEmbedder()
        base = Path(storage_dir) / ".moneta"
        dim = cls._resolve_embedding_dim(embedder)
        if require_compatible_snapshot:
            cls._check_snapshot_compatible(base, dim)
        base.mkdir(parents=True, exist_ok=True)
        snapshot_path = base / "snapshot.json"
        load_issue = None if require_compatible_snapshot else cls._quarantine_if_corrupt(snapshot_path)
        if load_issue is None and any(base.glob("snapshot.json.corrupt-*")):
            load_issue = "A quarantined snapshot needs recovery before checked recall"
        if not require_compatible_snapshot:
            cls._quarantine_wal_if_unreplayable(base / "wal.log")
        # ONE dim authority (W3-DIM target 1): the vector index dimension is
        # whatever the ACTIVE embedder emits — resolved here, once, and fed to
        # BOTH construction paths below. Never a hardcoded pin, never a stale
        # snapshot's value. A provider swap changes embedder.dim and the whole
        # index follows from this single read.
        # Stale-snapshot reconcile (W3-DIM target 2): a persisted snapshot whose
        # vectors were written by a DIFFERENT provider (different dim) is derived
        # data gone stale. Rebuild those vectors from the source payloads at the
        # live dim BEFORE Moneta hydrates, so the vendor's upsert dim-guard
        # (vector_index.py:112) never aborts init into a silent jsonl fallback.
        if not require_compatible_snapshot:
            cls._reconcile_snapshot_dim(snapshot_path, embedder)
        cfg = mr.MonetaConfig(
            storage_uri=f"moneta-file://{Path(storage_dir).resolve().as_posix()}",
            embedding_dim=dim,
            quota_override=protected_quota,
            snapshot_path=snapshot_path,
            # Moneta's only WAL writer is signal_attention, which
            # _search_locked calls only while a prune is opted into. A save
            # removes only the lines a sleep pass has already applied, so
            # without a pass the log grows. It holds attention signals only:
            # deposit durability rests entirely on snapshots (save() + the
            # atexit hook in from_storage_dir), NOT on this log -- do not read
            # it as "deposits are journalled today," because they are not.
            wal_path=base / "wal.log",
            # Phase 4: author typed MonetaMemory prims to USD sublayers.
            # Requires the MonetaMemory schema to be registered
            # (PXR_PLUGINPATH_NAME in the package env) -- without it, USD
            # writes are schema-blind and produce dead bytes.
            use_real_usd=True,
            usd_target_path=base / "usd",  # USD sublayers live under .moneta/usd/
        )
        seen = cls._stamp(snapshot_path)     # before the read: a later save is read again
        try:
            handle = mr.Moneta(cfg)
        except Exception as exc:
            logger.warning(
                "Moneta init with use_real_usd=True failed (%s: %s); "
                "retrying without USD sublayers",
                type(exc).__name__, exc,
            )
            cfg_no_usd = mr.MonetaConfig(
                storage_uri=cfg.storage_uri,
                # Same single dim authority as the primary cfg above (target 1):
                # both construction paths resolve the dimension from the active
                # embedder, never from a snapshot or a per-config indirection.
                embedding_dim=dim,
                quota_override=cfg.quota_override,
                snapshot_path=cfg.snapshot_path,
                wal_path=cfg.wal_path,
                use_real_usd=False,
                usd_target_path=cfg.usd_target_path,
            )
            handle = mr.Moneta(cfg_no_usd)

        # W3-STORE: the handle is now built -- i.e. the W3-DIM dim check has
        # passed (handle construction is exactly what the dim gate protects).
        # Materialize the SYNAPSE-authored cortex at the resolved usd_root:
        # base/cortex_root.usda, the EXACT file server/doctor.py inspects (it
        # hints <store_dir>/.moneta and _resolve_usd_root appends
        # cortex_root.usda). Isolated -- an authoring failure never breaks store
        # construction; the JSONL safety net still carries every memory.
        cortex = None
        try:
            cortex = mr.UsdCortexStore(base)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "cortex_root.usda materialization failed (%s: %s); continuing "
                "without a typed USD substrate (JSONL dual-write unaffected)",
                type(exc).__name__, exc,
            )

        # W3-STORE dual-write: when THIS store is the PRIMARY moneta backend,
        # mirror every add to a JSONL MemoryStore so a memory never lands ONLY
        # in moneta. In shadow mode the ShadowMemoryStore ALREADY wraps a JSONL
        # primary, so dual-writing here would double-write memory.jsonl -- gate
        # it on the selected backend, read from the SAME env store.py::
        # _make_store reads (no store.py edit needed). Callers/tests may force it.
        if dual_write_jsonl is None:
            import os
            dual_write_jsonl = (
                os.environ.get("SYNAPSE_MEMORY_BACKEND", "").strip().lower() == "moneta"
            )
        jsonl_net = None
        if dual_write_jsonl:
            try:
                from .store import MemoryStore
                jsonl_net = MemoryStore(storage_dir)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "JSONL safety-net init failed (%s: %s); dual-write disabled "
                    "for this store", type(exc).__name__, exc,
                )

        store = cls(handle, embedder, protected_floor=protected_floor,
                    cortex=cortex, jsonl_net=jsonl_net)
        store._load_issue = load_issue
        store._shared, store._seen = base, seen
        store._recovers = not require_compatible_snapshot
        with store._turn():     # what an earlier overwrite dropped comes back here
            store._recover([] if snapshot_path.exists() else base.glob("snapshot.json.corrupt-*"))
            if load_issue is None and not require_compatible_snapshot:
                store._apply_leftover_attention()
        # Retain the clean-exit checkpoint in addition to per-deposit saves.
        import atexit
        atexit.register(store.close)
        return store

    _SNAPSHOT_REQUIRED_KEYS = (
        "entity_id", "payload", "semantic_vector", "utility",
        "attended_count", "protected_floor", "last_evaluated", "state",
    )

    @classmethod
    def _check_snapshot_compatible(cls, base: Path, dim: int) -> None:
        """Read-only preflight for developer imports/recall; never repair data.

        The strict factory skips both reconciliation and quarantine. Even if a
        concurrent external writer changes the file after this check, opening
        it cannot invoke an embedding rebuild through this factory path.
        """
        import json
        if any(base.glob("snapshot.json.corrupt-*")):
            raise RuntimeError("A quarantined snapshot needs recovery before checked memory")
        try:
            with (base / "wal.log").open("rb") as stream:
                if stream.read(1):
                    raise RuntimeError("Pending memory WAL requires review before checked memory")
        except FileNotFoundError:
            pass
        try:
            with (base / "snapshot.json").open("r", encoding="utf-8") as stream:
                data = json.load(stream)
        except FileNotFoundError:
            return
        if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
            raise RuntimeError("Unreadable snapshot rows; checked memory does not repair storage")
        # Moneta's ordinary hydrate attempts unknown formats on a best-effort
        # basis. Checked recall must not load and later rewrite such a file.
        if type(data.get("snapshot_version")) is not int or data["snapshot_version"] != 1:
            raise RuntimeError("Unsupported snapshot format; checked memory does not migrate storage")
        for row in data["rows"]:
            if not isinstance(row, dict) or not all(key in row for key in cls._SNAPSHOT_REQUIRED_KEYS):
                raise RuntimeError("Incomplete snapshot row")
            vector = row["semantic_vector"]
            if not isinstance(vector, list) or len(vector) != dim:
                raise RuntimeError("Incompatible embedding dimension; checked memory does not rebuild vectors")

    @classmethod
    def _quarantine_if_corrupt(cls, snapshot_path: Path) -> Optional[str]:
        """Rename a corrupt snapshot aside so startup neither crashes nor
        silently discards it. Best-effort; a valid/absent snapshot is untouched."""
        if not snapshot_path.exists():
            return
        import json
        import time as _time
        # A file somebody holds for a moment is not a damaged one: an open that
        # can't read it fails and leaves it where it is.
        text = cls._read_whole(snapshot_path, _HELD)
        try:
            data = json.loads(text)
            if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
                raise ValueError("snapshot missing a 'rows' list")
            for row in data.get("rows", []):
                if not all(k in row for k in cls._SNAPSHOT_REQUIRED_KEYS):
                    raise ValueError("snapshot row missing required keys")
        except MemoryError:
            raise
        except Exception as exc:
            bad = snapshot_path.with_name(f"{snapshot_path.name}.corrupt-{int(_time.time())}")
            try:
                snapshot_path.replace(bad)
                logger.error(
                    "Quarantined corrupt Moneta snapshot %s -> %s (%s); starting fresh",
                    snapshot_path, bad, exc,
                )
            except Exception as move_err:  # last resort: remove so startup proceeds
                logger.error(
                    "Corrupt snapshot %s unrecoverable (%s); removing", snapshot_path, move_err
                )
                try:
                    snapshot_path.unlink()
                except OSError:
                    pass
            return "Snapshot recovery required: " + str(exc)

    @classmethod
    def _quarantine_wal_if_unreplayable(cls, wal_path) -> None:
        """Rename aside a WAL Moneta cannot replay, so reopen neither crashes
        nor silently downgrades to jsonl (PRST SEAM, defense-in-depth).

        Moneta's ``durability.wal_read`` parses each entry's ``entity_id`` as a
        UUID with NO guard (only ``json.JSONDecodeError`` is caught upstream).
        A SYNAPSE string id ('mem_...') written there by an EARLIER
        ``signal_attention`` -- now fixed to signal on entity UUIDs, but already
        on disk in stores that ran the old code -- makes cold-start ``hydrate``
        raise, which ``store._make_store`` swallows into a silent empty-jsonl
        fallback. The WAL holds attention SIGNALS only (deposits live in the
        snapshot), so quarantining it loses no memory content: deposits are
        recalled from the snapshot and only a utility nudge is dropped.

        Best-effort; a clean or absent WAL is untouched. A malformed-JSON line
        is left alone -- Moneta itself skips those.
        """
        import json
        import time as _time
        import uuid as _uuid
        wal_path = Path(wal_path)
        if not wal_path.exists():
            return
        poisoned = False
        try:
            with open(wal_path, "r", encoding="utf-8") as fp:
                for raw in fp:
                    line = raw.strip()
                    if not line:
                        continue
                    try:
                        d = json.loads(line)
                    except json.JSONDecodeError:
                        continue  # Moneta itself skips malformed JSON lines
                    try:
                        _uuid.UUID(str(d.get("entity_id", "")))
                    except (ValueError, AttributeError, TypeError):
                        poisoned = True
                        break
        except OSError as exc:
            logger.warning(
                "Could not read Moneta WAL %s (%s); leaving as-is", wal_path, exc
            )
            return
        if not poisoned:
            return
        bad = wal_path.with_name(f"{wal_path.name}.unreplayable-{int(_time.time())}")
        try:
            wal_path.replace(bad)
            logger.error(
                "Quarantined unreplayable Moneta WAL %s -> %s (a non-UUID "
                "entity_id would crash cold-start replay); deposits are recovered "
                "from the snapshot, only attention signals are dropped",
                wal_path, bad,
            )
        except OSError as move_err:  # last resort: remove so reopen proceeds
            logger.error(
                "Unreplayable WAL %s could not be quarantined (%s); removing",
                wal_path, move_err,
            )
            try:
                wal_path.unlink()
            except OSError:
                pass

    # -- dim contract (W3-DIM) ----------------------------------------------

    @staticmethod
    def _resolve_embedding_dim(embedder) -> int:
        """The single embedding-dim authority (W3-DIM target 1).

        The vector index dimension is a property of the ACTIVE embedder, not a
        constant and not a persisted snapshot. This reads ``embedder.dim`` and
        validates it is a usable positive int, so a provider that forgot to
        expose a dim fails loudly HERE rather than surfacing later as a bare
        vendor ``ValueError`` deep inside Moneta's hydrate. Both construction
        paths in :meth:`from_storage_dir` feed from this one read, so a provider
        change can never leave the two configs disagreeing on the dimension.
        """
        dim = getattr(embedder, "dim", None)
        # bool is an int subclass — reject it explicitly so a truthy flag can
        # never masquerade as a dimension.
        if isinstance(dim, bool) or not isinstance(dim, int) or dim <= 0:
            raise ValueError(
                f"active embedder {getattr(embedder, 'id', embedder)!r} exposes "
                f"no usable .dim (got {dim!r}); the vector index cannot resolve "
                f"its dimension from the provider"
            )
        return dim

    @classmethod
    def _reconcile_snapshot_dim(cls, snapshot_path: Path, embedder) -> Optional[dict]:
        """Rebuild a stale-dim snapshot's vectors from source payloads (target 2).

        Moneta hydrates ``snapshot.json`` and rebuilds its shadow vector index by
        upserting each row's persisted ``semantic_vector``. That index's dim is
        set from the live ``embedding_dim`` (the active embedder), so when a
        snapshot was written by a DIFFERENT provider — e.g. a 384-dim
        SemanticEmbedder last session, a 256-dim HashEmbedder this session — the
        first upsert trips the vendor dim-guard (``vector_index.py:112``) and
        ``Moneta(cfg)`` raises inside its own constructor. Left alone,
        ``store._make_store`` then degrades the whole seat to jsonl for a
        condition that is fully recoverable.

        A row's ``payload`` is the SYNAPSE ``Memory`` (round-trips byte-for-byte);
        its ``semantic_vector`` is DERIVED from that payload by the same embedder
        path :meth:`add` uses (``content or summary or ""``). So a dim mismatch is
        repaired by re-embedding every row at the live dim and rewriting the
        snapshot in place — no memory is dropped, and Moneta then hydrates
        cleanly. The snapshot has already passed :meth:`_quarantine_if_corrupt`,
        so every row here carries the required keys.

        Loud, never papering (target 4): a detected mismatch is logged at WARNING
        and the rebuild announced with counts. A snapshot that is mismatched AND
        cannot be read or rewritten re-raises, so the failure surfaces and
        ``_make_store`` falls back to jsonl HONESTLY (recording
        ``backend_fallback``) rather than swallowing the error. Returns a summary
        dict when a rebuild happened, else ``None`` (absent snapshot, or already
        coherent — the fast path rewrites nothing).
        """
        import json
        if not snapshot_path.exists():
            return None
        live_dim = cls._resolve_embedding_dim(embedder)
        try:
            with open(snapshot_path, "r", encoding="utf-8") as fp:
                data = json.load(fp)
        except Exception as exc:
            # A snapshot that survived _quarantine_if_corrupt but cannot be read
            # here is a real I/O/format failure — surface it, never paper over it.
            raise RuntimeError(
                f"Moneta snapshot at {snapshot_path} is unreadable during dim "
                f"reconcile ({type(exc).__name__}: {exc})"
            ) from exc
        rows = data.get("rows", []) if isinstance(data, dict) else []
        # Detect a dim mismatch. All rows share the persisted dim in practice, so
        # the first vector whose length differs from the live dim is decisive.
        stale_dim: Optional[int] = None
        for row in rows:
            vec = row.get("semantic_vector")
            if isinstance(vec, list) and len(vec) != live_dim:
                stale_dim = len(vec)
                break
        if stale_dim is None:
            return None  # fast path: snapshot already matches the live provider

        # Rebuild EVERY row's vector at the live dim from its source payload —
        # a provider change wrote all of them, so all are re-derived uniformly.
        rebuilt = 0
        corrupt = 0
        for row in rows:
            try:
                mem = Memory.from_json(row.get("payload"))
                text = mem.content or mem.summary or ""
                row["semantic_vector"] = embedder.embed(text)
            except Exception as exc:
                # The payload (the durable asset) is preserved; only its derived
                # vector is neutralized to a correct-dim zero vector so the row
                # stays structurally valid and Moneta hydrates. That memory is
                # still keyword-recallable; it simply won't be a vector-recall
                # candidate until it is re-added under the live provider.
                corrupt += 1
                row["semantic_vector"] = [0.0] * live_dim
                logger.warning(
                    "Snapshot row %s payload unparseable during dim reconcile "
                    "(%s: %s); preserving payload with a zero vector",
                    row.get("entity_id", "<unknown>"), type(exc).__name__, exc,
                )
            rebuilt += 1

        logger.warning(
            "Moneta snapshot dim reconcile: provider changed (persisted dim=%s, "
            "live embedder=%s dim=%d); re-embedded %d row(s) from source payloads "
            "(%d unparseable -> zero vector). The stale vectors were DERIVED data; "
            "no memory was dropped.",
            stale_dim, getattr(embedder, "id", "unknown"), live_dim, rebuilt, corrupt,
        )

        # Atomic rewrite (tmp + fsync + replace) — a crash mid-write leaves the
        # original snapshot intact, mirroring durability.snapshot_ecs.
        import os
        tmp_path = snapshot_path.with_name(snapshot_path.name + ".dimtmp")
        try:
            with open(tmp_path, "w", encoding="utf-8") as fp:
                json.dump(data, fp)
                fp.flush()
                os.fsync(fp.fileno())
            os.replace(tmp_path, snapshot_path)
        except Exception as exc:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            raise RuntimeError(
                f"Could not rewrite reconciled Moneta snapshot at "
                f"{snapshot_path} ({type(exc).__name__}: {exc})"
            ) from exc
        return {"rebuilt": rebuilt, "from_dim": stale_dim, "to_dim": live_dim,
                "corrupt_rows": corrupt}

    # -- two Houdinis, one project folder ------------------------------------
    #
    # They exchange records through snapshot.json: a save first takes in the rows of
    # a snapshot this session has not seen, so what reached one stays in the next.
    # memory.jsonl is read only to recover what an overwrite or damage lost.

    @contextlib.contextmanager
    def _turn(self):
        """Take in, then write. Holds ``_lock``; safe to nest. When the other
        Houdini keeps its turn too long, ``save`` writes nothing."""
        with self._lock:
            if self._shared is None or self._busy is not None:
                yield
                return
            owed = self._unsaved and not getattr(self, "_closed", False)
            with _turn_on(self._shared / "store", _TURN_OWED if owed else _TURN) as busy:
                self._busy = busy
                try:
                    self._look_quietly()
                    yield
                finally:
                    self._busy = None

    def take_in_new(self) -> None:
        """Before decisions or recall are read: what another Houdini saved here counts."""
        if self._lock.acquire(timeout=0.2):     # else a save is under way; the next look finds it
            try:
                self._look_quietly()
            finally:
                self._lock.release()

    def _look_quietly(self) -> None:
        try:
            self._look()
        except Exception as exc:  # noqa: BLE001 -- what is loaded already still counts
            logger.warning("What another session saved in %s was not read (%s: %s)",
                           self._shared, type(exc).__name__, exc)

    @staticmethod
    def _read_whole(path, patience: float) -> bytes:
        """The file's bytes. Raises when it is held for longer, or read short."""
        text = patiently(path.read_bytes, patience)
        if len(text) != os.stat(path).st_size:
            raise OSError(f"{path} changed while it was read")
        return text

    @staticmethod
    def _stamp(path) -> tuple:
        try:
            seen = os.stat(path)
        except FileNotFoundError:
            return ()
        return seen.st_ino, seen.st_mtime_ns, seen.st_size

    def _listed(self, name: str) -> set:
        try:
            return set((self._shared / name).read_text(encoding="utf-8", errors="replace").split())
        except FileNotFoundError:
            return set()
        except OSError as exc:
            logger.warning("%s was not read: %s", name, exc)
            return set()

    def _note_ids(self, name: str, ids) -> None:
        if self._shared is None or not ids:
            return
        try:        # the first newline ends a line a crash may have cut short
            with open(self._shared / name, "a", encoding="utf-8") as stream:
                stream.write("\n" + "".join(str(one) + "\n" for one in ids))
        except OSError as exc:
            logger.warning("%s was not written: %s", name, exc)

    def _look(self) -> None:
        """Drop what a sleep pass removed elsewhere and take in the rows of a new
        snapshot. Raises when it can't be read, so that nothing is written over it.
        In our turn, a damaged one is copied first. Holds ``_lock``."""
        if self._shared is None:
            return
        removed = self._stamp(self._shared / "removed.ids")
        if removed != self._removed_seen:
            listed = self._listed("removed.ids")
            self._gone |= listed
            for row in list(self._handle.ecs.iter_rows()):
                if str(row.entity_id) in self._gone or _memory_id(row.payload) in self._gone:
                    index = getattr(self._handle, "vector_index", None)
                    if index is not None:
                        index.delete(row.entity_id)
                    self._handle.ecs.remove(row.entity_id)
            if listed:      # else it is read again next time
                self._removed_seen = removed
        snapshot = self._shared / "snapshot.json"
        state = self._stamp(snapshot)
        if state in ((), self._seen):
            return
        text = self._read_whole(snapshot, 0.0 if self._unsaved else PATIENCE)
        try:
            self._adopt(json.loads(text)["rows"])
        except Exception as exc:
            if self._busy != "" or isinstance(exc, MemoryError):    # nothing is written over it now
                raise
            # Not named .corrupt-: that name makes later opens refuse decisions, and
            # this session's own records are whole.
            copy = snapshot.with_name(f"{snapshot.name}.damaged-{time.time_ns()}")
            try:
                copy.write_bytes(text)
            except OSError:     # a full disk: no half copies
                copy.unlink(missing_ok=True)
                raise
            logger.error("A damaged snapshot was copied to %s (%s: %s)",
                         copy, type(exc).__name__, exc)
            self._recover([copy])
        self._seen = state

    def _adopt(self, rows) -> None:
        """Take the rows the engine lacks, with the vectors and values they hold. By
        memory id; the custody ledger keeps a second row under one id, so there by
        payload. Raises after the good rows when any row is unreadable."""
        from uuid import UUID

        from moneta.types import EntityState
        from moneta.types import Memory as Row
        unreadable = (KeyError, TypeError, ValueError, AttributeError, OverflowError)

        ecs, bad, fresh = self._handle.ecs, None, []
        for row in rows:
            try:
                entity = UUID(row["entity_id"])
                if not ecs.contains(entity) and str(entity) not in self._gone:
                    fresh.append((entity, row))
            except unreadable as exc:
                bad = exc
        if fresh:
            mine: dict[str, set] = {}
            for held in ecs.iter_rows():
                mine.setdefault(_memory_id(held.payload), set()).add(held.payload)
            theirs = Counter(_memory_id(row.get("payload")) for row in rows if isinstance(row, dict))
        for entity, row in fresh:
            try:
                payload = row["payload"]
                memory_id = _memory_id(payload)
                if memory_id in self._gone or payload in mine.get(memory_id, ()):
                    continue
                if memory_id in mine and theirs[memory_id] < 2 and "ledger" not in json.loads(payload)["tags"]:
                    continue
                vector = row["semantic_vector"]
                if len(vector) != self._embedder.dim:      # written with another embedder
                    memory = Memory.from_json(payload)
                    vector = self._embedder.embed(memory.content or memory.summary or "")
                state = EntityState(int(row["state"]))
                ecs.hydrate_row(Row(
                    entity_id=entity, payload=payload, semantic_vector=list(vector),
                    utility=float(row["utility"]), attended_count=int(row["attended_count"]),
                    protected_floor=float(row["protected_floor"]),
                    last_evaluated=float(row["last_evaluated"]), state=state,
                    usd_link=row.get("usd_link")))
                index = getattr(self._handle, "vector_index", None)
                if index is not None:
                    index.upsert(entity, vector, state)
                mine.setdefault(memory_id, set()).add(payload)
            except unreadable as exc:
                bad = exc
        if bad is not None:
            raise bad

    def _recover(self, damaged) -> None:
        """Deposit what memory.jsonl has and the engine lost: what a refused save owed,
        decisions made since the oldest record here, and what replaces or takes back a
        decision. With ``damaged`` files, everything since the oldest time they show.
        Never raises; a line that can't be read is skipped."""
        net = self._jsonl_net
        if net is None or not self._recovers:
            return
        try:
            from .store import _get_crypto
            crypto = _get_crypto()
            records: dict[str, Memory] = {}
            try:
                with open(net.memory_file, encoding="utf-8", errors="replace") as stream:
                    for line in stream:
                        try:
                            line = line.strip()
                            data = json.loads(crypto.decrypt_line(line) if crypto else line)
                            if data["id"] and data["created_at"]:
                                records[data["id"]] = Memory.from_dict(data)
                        except Exception as exc:  # noqa: BLE001 -- half a line, or another key
                            logger.debug("unreadable line in %s: %s", net.memory_file, exc)
            except FileNotFoundError:
                return
            here = self._iter_memories()
            have = {m.id for m in here}
            damaged = list(damaged)
            if damaged:
                since = min((found for copy in damaged
                             for found in _CREATED.findall(copy.read_bytes().decode("utf-8", "replace"))),
                            default="")
            else:       # no rows: a folder that never had a snapshot takes nothing in
                since = min((m.created_at for m in here), default=None)
            owed = self._listed("owed.ids")
            pool = {key: m for key, m in records.items() if key not in have and key not in self._gone}
            back = {key: m for key, m in pool.items()
                    if key in owed or (since is not None and m.created_at >= since
                                       and (damaged or self._is_protected(m)))}
            more = True
            while more:
                more = {key: m for key, m in pool.items() if key not in back and any(
                    link.link_type == LinkType.SUPERSEDES and (link.target_id in have or link.target_id in back)
                    for link in m.links)}
                back.update(more)
            for memory in sorted(back.values(), key=lambda m: m.created_at):
                self._handle.deposit(
                    memory.to_json(), self._embedder.embed(memory.content or memory.summary or ""),
                    protected_floor=self._protected_floor if self._is_protected(memory) else 0.0)
            if back:
                logger.warning("%d records brought back from %s", len(back), net.memory_file)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Nothing was recovered from %s (%s: %s)",
                           net.memory_file, type(exc).__name__, exc)

    def _mark_removed(self, audit: PruneAudit) -> None:
        """Name what a sleep pass removed, so no snapshot or line brings it back."""
        ids = set(audit.pruned_ids) - {_memory_id(row.payload)     # a second row can survive
                                       for row in self._handle.ecs.iter_rows()}
        self._note_ids("removed.ids", [*sorted(ids), *audit.pruned_entity_ids])

    # -- write --------------------------------------------------------------

    def _is_protected(self, memory: Memory) -> bool:
        return (
            memory.memory_type == MemoryType.DECISION
            or memory.tier == MemoryTier.SHOW
            or memory.source == "gate"
        )

    def add_durable_if_absent(self, memory: Memory) -> bool:
        """Store one immutable memory; return True if new, False if a retry.

        A failed snapshot may leave the deposit in memory. Retrying the same
        identity checkpoints that deposit instead of creating a duplicate.
        Failure is not rollback, and callers must not report it as STORED.
        """
        with self._turn():
            self._require_durable()
            matches = [m for m in self._iter_memories(strict=True) if m.id == memory.id]
            if matches:
                if len(matches) != 1 or matches[0].to_json() != memory.to_json():
                    raise DuplicateMemoryIdentityError(
                        memory.id, [m.to_json() for m in matches])
                if self._busy:
                    self._dual_write_jsonl(memory, only_if_missing=True)
                self._save_or_mirror([memory])
                self._write_cortex(memory, memory.to_json())
                self._dual_write_jsonl(memory, only_if_missing=True)
                return False
            self.add(memory, require_durable=True)
            return True

    def add_durable_many_if_absent(self, memories) -> int:
        """Store many immutable memories with one snapshot; return how many were new.

        For migration only (memory_lifecycle._copy_records); live writers stay
        on add(). add() snapshots the whole engine after every deposit (PRST
        SEAM A), and the cortex saves its whole layer after every prim, so
        carrying N records cost N snapshots, N layer saves and N strict scans.
        At 1,458 records that froze Houdini for about 7 minutes on the first
        save of an untitled scene (BP12 item 1). Here the whole batch is checked
        against one scan before anything is deposited, then deposited,
        snapshotted once, and mirrored with one layer save and one JSONL flush.

        This relaxes per-record durability inside the batch only. The source
        store holds every record until rebind_owner publishes a destination it
        has reopened and verified, so a crash mid-batch loses nothing, and the
        retry deposits only what is absent. As with add(require_durable=True),
        a failed deposit marks the store failed-strict and propagates. A record
        already present with identical data is not deposited again, but its
        mirrors are re-checked, as add_durable_if_absent does on a retry.
        """
        with self._turn():
            self._require_durable()
            present: Dict[str, str] = {}
            for existing in self._iter_memories(strict=True):
                if existing.id in present:
                    raise DuplicateMemoryIdentityError(
                        existing.id, [present[existing.id]])
                present[existing.id] = existing.to_json()
            batch: Dict[str, tuple] = {}
            for memory in memories:
                payload = memory.to_json()
                earlier = batch.get(memory.id)
                if earlier is not None:
                    if earlier[1] != payload:
                        raise DuplicateMemoryIdentityError(memory.id, [earlier[1]])
                    continue
                if memory.id in present and present[memory.id] != payload:
                    raise DuplicateMemoryIdentityError(
                        memory.id, [present[memory.id]])
                batch[memory.id] = (memory, payload)
            fresh = [item for key, item in batch.items() if key not in present]
            for memory, payload in fresh:
                embedding = self._embedder.embed(memory.content or memory.summary or "")
                floor = self._protected_floor if self._is_protected(memory) else 0.0
                deposited = False
                try:
                    self._handle.deposit(payload, embedding, protected_floor=floor)
                    deposited = True
                finally:
                    if not deposited:
                        # A backend error may land after ECS insertion; never
                        # retry the deposit here (same rule as add()).
                        self._strict_deposit_failed = True
            items = list(batch.values())
            self._fresh.extend(memory.id for memory, _ in fresh)
            if self._busy:
                self._dual_write_jsonl_items([memory for memory, _ in items], only_if_missing=True)
            self._save_or_mirror([memory for memory, _ in items])
            self._write_cortex_items(items)
            self._dual_write_jsonl_items([memory for memory, _ in items], only_if_missing=True)
        return len(fresh)

    def _save_or_mirror(self, memories) -> None:
        """A checked save. When it fails, the records go to memory.jsonl before the failure goes on: ``owed.ids`` holds
        only their ids, so without the lines a Houdini that dies now would lose them."""
        try:
            self.save(require_durable=True)
        except Exception:
            self._dual_write_jsonl_items(memories, only_if_missing=True)
            raise

    def _require_durable(self) -> None:
        if getattr(self, "_closed", False):
            raise RuntimeError("Memory store is closed")
        if self._load_issue:
            raise RuntimeError(self._load_issue)
        if self._strict_deposit_failed:
            raise RuntimeError("A partial backend deposit requires restart before checked memory can continue")
        if getattr(self._handle, "durability", None) is None:
            raise RuntimeError("Checked experience requires persistent Moneta storage")

    def add(self, memory: Memory, *, require_durable: bool = False,
            allow_duplicate_identity: bool = False) -> str:
        with self._lock:
            if getattr(self, "_closed", False):
                raise RuntimeError("Memory store is closed")
            if require_durable:
                self._require_durable()
        text = memory.content or memory.summary or ""
        embedding = self._embedder.embed(text)
        payload = memory.to_json()
        floor = self._protected_floor if self._is_protected(memory) else 0.0
        with self._turn():
            # Close or a strict failure can race embedding; recheck before deposit.
            if getattr(self, "_closed", False):
                raise RuntimeError("Memory store is closed")
            if require_durable:
                self._require_durable()
            # R-033 -- the id-collision guard, the Moneta twin of the JSONL
            # store's B3 guard. ``Memory`` ids are content-addressed, so an
            # identical retry (same content logged in the same second, an
            # unacknowledged write replayed) arrives with the SAME id; without
            # this check it became a SECOND row, and two rows under one id is
            # exactly what ``memory_lifecycle._records`` and
            # ``add_durable_if_absent`` then refuse the whole store for.
            #
            # new id            -> deposit (the untouched fast path below)
            # same id, same data-> CONVERGE: no second deposit; checkpoint and
            #                      re-assert the mirrors, return the id
            # same id, different-> REFUSE with a typed exception: Moneta is
            #                      append/consolidate and cannot express an
            #                      update, so silently keeping either copy
            #                      would lose the other
            # The custody ledger deposits by identity on purpose: its
            # append-only contract keeps a second row for a re-deposited
            # finding (test_ledger_moneta_seam pins it), so it asks for the
            # guard to stand down. User memory keeps the default.
            existing_payloads = ([] if allow_duplicate_identity else
                                 _identity_payloads(
                                     self._handle.ecs.iter_rows(), memory.id))
            if existing_payloads:
                if len(existing_payloads) == 1 and _same_identity_payload(
                        existing_payloads[0], payload):
                    # Retry checkpoint, mirroring add_durable_if_absent's retry
                    # arm: a failed snapshot may have left the FIRST deposit
                    # only in memory, so converge on a save rather than a
                    # second deposit. Mirrors re-assert with only_if_missing.
                    if self._busy:
                        self._dual_write_jsonl(memory, only_if_missing=True)
                    if require_durable:
                        self._save_or_mirror([memory])
                    else:
                        self.save()
                    self._write_cortex(memory, payload)
                    self._dual_write_jsonl(memory, only_if_missing=True)
                    return memory.id
                logger.warning(
                    "Duplicate memory identity refused: id=%s already stored "
                    "with different or duplicate data (%d row(s))",
                    memory.id, len(existing_payloads),
                )
                raise DuplicateMemoryIdentityError(memory.id, existing_payloads)
            try:
                self._handle.deposit(payload, embedding, protected_floor=floor)
            except Exception as exc:  # ProtectedQuotaExceededError, etc.
                if require_durable:
                    # A backend error may occur after ECS insertion. Never retry
                    # the legacy unprotected deposit and accidentally duplicate it.
                    self._strict_deposit_failed = True
                    raise
                if floor > 0.0:
                    # Never drop a memory because the protected quota is full.
                    logger.warning(
                        "Protected deposit failed (%s); storing unprotected: %s",
                        type(exc).__name__, exc,
                    )
                    self._handle.deposit(payload, embedding, protected_floor=0.0)
                else:
                    raise
            # The other Houdini has the turn, so no snapshot: the line in memory.jsonl
            # is what keeps the record, and it goes in first.
            self._fresh.append(memory.id)
            busy = bool(self._busy)
            if busy:
                self._dual_write_jsonl(memory)
            # Durability (PRST SEAM A): persist EVERY deposit synchronously
            # before add() returns. The previous 30s throttle
            # (now - _last_save >= _save_interval) acknowledged a NON-FIRST
            # deposit to the caller that never reached disk when the process
            # died via os._exit (no atexit, the crash class) -- the exact repro
            # in test_second_deposit_of_a_session_survives_abrupt_restart. save()
            # is a full atomic snapshot taken under self._lock, so it does not
            # race the single-writer ECS and can neither lose nor duplicate a
            # deposit. Cost is O(n) per deposit; the from_storage_dir docstring
            # already named a per-deposit save as the durability fix, and for
            # USER MEMORY correctness outranks the write cost.
            if require_durable:
                self._save_or_mirror([memory])
            else:
                self.save()  # legacy best-effort acknowledgement
            # Opportunistic consolidation: every 100 adds, if the engine has
            # more than 1000 entities, CONSIDER a sleep pass to keep memory
            # bounded.
            #
            # B1 (2026-09-17) -- THIS BRANCH IS NOW OPT-IN AND DEFAULTS OFF.
            # Do not re-arm it by deleting the switch. What was measured before
            # it was disarmed:
            #
            #   * add() defaults to require_durable=False and the live
            #     scene-memory writers call it bare, so this branch was LIVE on
            #     the PRIMARY substrate -- not a test-only path.
            #   * the engine held 1119 entities, rising ~111/day. The threshold
            #     is >1000, so the size condition was already crossed: this was
            #     armed and waiting on an add counter, not theoretical.
            #   * Moneta's prune rule deletes utility < 0.1 AND
            #     attended_count < 3. Against the 6-hour utility half-life that
            #     is every unprotected record older than roughly 20 hours. An
            #     audit measured 560 live rows qualifying.
            #   * 253 of those 560 existed in Moneta ONLY -- no JSONL mirror, no
            #     cortex copy. Pruning them is PERMANENT, unrecoverable loss of
            #     the artist's own memory.
            #   * it had never once fired: `grep -c "Consolidation pruned"` over
            #     the production log returned 0. Nothing in the product depends
            #     on this branch having run, so disarming it breaks nothing.
            #
            # The APPROVE consent gate on the synapse_sleep_pass tool guards the
            # MANUAL call only. This branch reached the same destructive prune
            # without ever passing that gate -- an automatic destructive
            # operation the artist never asked for. run_sleep_pass() itself is
            # deliberately untouched: the capability is intact, the ambush is not.
            self._add_count += 1
            if not require_durable and self._add_count % 100 == 0 and self._handle.ecs.n > 1000:
                self._maybe_auto_consolidate()

            # W3-STORE secondary sinks (still under the lock so the cortex stage
            # mutation is serialized against reads). The moneta deposit +
            # snapshot above are the PRIMARY substrate; these MIRROR it. Both are
            # isolated -- a sink failure is logged and never breaks the caller or
            # the moneta write.
            self._write_cortex(memory, payload)
            self._dual_write_jsonl(memory, only_if_missing=busy)
        return memory.id

    # -- identity integrity (R-033, incident B2) ---------------------------

    def duplicate_identities(self) -> List[Dict[str, Any]]:
        """Every memory id the LIVE engine holds more than one row for.

        In-product detection (R-033): it reads the same ECS this store writes,
        under the same lock every write takes, so it runs while the host is
        live. The offline CLI (``python -m synapse.memory.primary_repair``) is
        the tool for a store no process owns -- it must refuse on a live host
        because a live ``save()`` rewrites the snapshot whole; that refusal is
        a property of editing the file behind a running owner, not of the
        repair rule, and this method is that rule executed by the owner.

        Each entry is JSON-safe: ``memory_id``, ``rows``,
        ``distinct_payloads``, ``keep_entity_id``, ``drop_entity_ids``. The
        survivor is chosen with ``primary_repair``'s richness rule (see
        :func:`_live_duplicate_plan`). Unreadable rows are skipped -- they
        carry no identity this repair can reason about.
        """
        with self._lock:
            rows = list(self._handle.ecs.iter_rows())
        return [
            {
                "memory_id": entry["memory_id"],
                "rows": entry["count"],
                "distinct_payloads": entry["distinct_payloads"],
                "keep_entity_id": str(entry["keep_entity"]),
                "drop_entity_ids": [str(item[1]) for item in entry["drop"]],
            }
            for entry in _live_duplicate_plan(rows)
        ]

    def repair_duplicate_identities(self, *, apply: bool = False) -> Dict[str, Any]:
        """Converge each duplicated identity to ONE live row -- in-product.

        Dry run unless ``apply=True``. Runs on the live engine under the store
        lock, so there is no second process, no snapshot takeover and no
        liveness refusal: the constraint that makes the CLI a maintenance-
        window tool does not exist for the process that owns the handle.

        Selection matches ``primary_repair`` (richest payload, earlier row on a
        tie). Losslessness: each dropped row's payload is returned in the
        report BEFORE it leaves the engine, the entity is removed from the
        handle's vector index first when one is reachable (a stale vector entry
        would let recall surface a row that no longer exists -- a failure here
        REFUSES that id and leaves its rows in place), and the store is
        snapshotted after the removals. ``persistence`` reports honestly
        whether that snapshot happened or the handle is not durable.

        Returns a JSON-safe report: ``duplicate_ids``, ``rows_to_drop``,
        ``applied``, ``kept`` (id -> surviving entity), ``dropped``
        (``memory_id``/``entity_id``/``payload`` per removed row),
        ``refusals``, ``persistence`` and a post-repair
        ``remaining_duplicate_ids`` verification.
        """
        report: Dict[str, Any] = {
            "duplicate_ids": [], "rows_to_drop": 0, "applied": False,
            "kept": {}, "dropped": [], "refusals": [],
            "persistence": "not_attempted", "remaining_duplicate_ids": [],
        }
        with self._turn():
            if getattr(self, "_closed", False):
                raise RuntimeError("Memory store is closed")
            plan = _live_duplicate_plan(list(self._handle.ecs.iter_rows()))
            report["duplicate_ids"] = [entry["memory_id"] for entry in plan]
            report["rows_to_drop"] = sum(len(entry["drop"]) for entry in plan)
            if not plan:
                return report
            if not apply:
                # A dry run promises to change nothing; everything it found is
                # still there.
                report["remaining_duplicate_ids"] = list(report["duplicate_ids"])
                return report

            ecs = self._handle.ecs
            vector_index = getattr(self._handle, "vector_index", None)
            vector_delete = getattr(vector_index, "delete", None)
            removed = 0
            for entry in plan:
                memory_id = entry["memory_id"]
                refused = None
                vectors_removed = 0
                if callable(vector_delete):
                    # Vector first: if the index cannot drop the entity, the
                    # ECS row must stay, or recall would point at nothing.
                    for _index, entity_id, _payload in entry["drop"]:
                        try:
                            vector_delete(entity_id)
                        except Exception as exc:  # noqa: BLE001 -- any failure refuses the id
                            refused = (
                                f"{memory_id}: vector index delete failed for "
                                f"{entity_id} ({type(exc).__name__}: {exc}); "
                                "rows left in place"
                            )
                            if vectors_removed:
                                refused += (
                                    f" (vector entries for {vectors_removed} "
                                    "earlier row(s) were already removed)"
                                )
                            logger.warning(
                                "Duplicate-identity repair refused %s", refused)
                            break
                        vectors_removed += 1
                if refused:
                    report["refusals"].append(refused)
                    continue
                removed_here = []
                remove_error = None
                for _index, entity_id, payload in entry["drop"]:
                    try:
                        ecs.remove(entity_id)
                    except Exception as exc:  # noqa: BLE001 -- partial state must be reported
                        remove_error = (
                            f"{memory_id}: engine remove failed for {entity_id} "
                            f"({type(exc).__name__}: {exc})"
                        )
                        logger.warning(
                            "Duplicate-identity repair could not remove %s: %s",
                            memory_id, exc,
                        )
                        break
                    removed_here.append((entity_id, payload))
                if removed_here:
                    report["kept"][memory_id] = str(entry["keep_entity"])
                    for entity_id, payload in removed_here:
                        report["dropped"].append({
                            "memory_id": memory_id,
                            "entity_id": str(entity_id),
                            "payload": payload,
                        })
                        removed += 1
                if remove_error:
                    report["refusals"].append(remove_error)

            report["applied"] = removed > 0
            self._note_ids("removed.ids", [row["entity_id"] for row in report["dropped"]])
            if getattr(self._handle, "durability", None) is not None and removed:
                try:
                    self.save(require_durable=True)
                    report["persistence"] = "snapshot"
                except Exception as exc:  # noqa: BLE001 -- an unsaved repair reads as repaired
                    report["persistence"] = (
                        f"snapshot_failed: {type(exc).__name__}: {exc}")
                    logger.warning(
                        "Duplicate-identity repair snapshot failed: %s", exc)
            elif not removed:
                report["persistence"] = "not_attempted"
            else:
                # Ephemeral handle: the repair is real in memory and cannot be
                # persisted. Say so instead of implying a snapshot.
                report["persistence"] = "not_durable"
            # Verification is independent of how many removals succeeded: a
            # refused id is still a duplicate in the live engine.
            report["remaining_duplicate_ids"] = [
                entry["memory_id"]
                for entry in _live_duplicate_plan(list(ecs.iter_rows()))
            ]
            logger.warning(
                "moneta.identity-repair converged=%d dropped=%d "
                "remaining=%s persistence=%s refusals=%d",
                len(report["kept"]), removed,
                report["remaining_duplicate_ids"] or "none",
                report["persistence"], len(report["refusals"]),
            )
            return report

    # -- B1: the automatic-prune switch + its mirror-safety precondition ----

    def _auto_consolidate_armed(self) -> bool:
        """Is the UNASKED prune inside ``add()`` allowed to run at all?

        The instance/class attribute wins over the environment, so a caller that
        has deliberately armed (or disarmed) THIS store is never overridden by a
        stray ``SYNAPSE_AUTO_CONSOLIDATE`` inherited from the launching shell.
        ``None`` (the default) falls through to the environment, which itself
        defaults to OFF.
        """
        override = self.auto_consolidate
        if override is not None:
            return bool(override)
        return _auto_consolidate_env_armed()

    def _attention_has_a_reader(self) -> bool:
        """True when a prune may run in this process: the unasked one inside
        ``add()``, or the ``sleep_pass`` command, which is opt-in too."""
        return (self._auto_consolidate_armed()
                or os.environ.get(SLEEP_PASS_OPT_IN_ENV) == "1")

    def _apply_leftover_attention(self) -> None:
        """Empty a ``wal.log`` that earlier versions filled and nothing drained.

        The signals are applied to the records they name, then the store is
        saved, which removes the applied lines. No record is added, changed or
        removed. Best-effort: a failure leaves the log as it was."""
        with self._lock:
            log = getattr(self._handle, "attention", None)
            if log is None or not len(log) or self._attention_has_a_reader():
                return
            waiting = len(log)
            try:
                from moneta.attention_log import reduce_attention_log
                reduce_attention_log(log, self._handle.ecs, self._handle.decay, time.time())
            except Exception as exc:  # noqa: BLE001 -- never blocks opening the store
                logger.warning("Leftover attention signals were not applied (%s: %s)",
                               type(exc).__name__, exc)
                return
            self.save()
            logger.info("Applied %d leftover attention signals and cleared the log", waiting)

    def _mirror_gap_blocking_prune(self) -> Optional[str]:
        """Reason to REFUSE an automatic prune, or ``None`` when every live
        record demonstrably has a second copy.

        The exact prune set is not knowable from here in advance. Moneta decides
        it inside its own ``run_sleep_pass`` (utility < 0.1 AND
        attended_count < 3), and :class:`PruneAudit` can only recover it by
        diffing survivors AFTER the deletion has already happened. So this
        checks the conservative SUPERSET -- every live record -- and refuses if
        any single one of them exists in Moneta only. Over-refusing costs a
        skipped prune and some disk; under-refusing costs memories no mirror can
        give back. The audit that produced this guard found 253 such single-copy
        rows out of 1119, so the gap is measured, not hypothetical.

        A second copy is a row in the JSONL safety net (``_jsonl_net``) or a
        cortex prim carrying a NON-EMPTY payload. An id-only cortex prim is not
        a recovery source, so it does not count as one.

        Protected records are deliberately NOT excluded from the superset:
        ``add()`` falls back to an UNPROTECTED deposit when the protected quota
        rejects one, so ``_is_protected(memory)`` states our intent, not what the
        ECS will actually spare.

        Any failure to read a mirror is itself a refusal. "I could not check"
        and "it is safe" are different answers, and only one of them is honest.
        """
        try:
            live_ids = {m.id for m in self._iter_memories()}
        except Exception as exc:  # noqa: BLE001 -- cannot enumerate => cannot clear
            return ("the live Moneta rows could not be enumerated "
                    f"({type(exc).__name__}: {exc})")
        if not live_ids:
            return None  # nothing on the table to lose

        mirrored = set()
        sinks_read = 0

        net = self._jsonl_net
        if net is not None:
            try:
                # Lock order (this store's _lock -> the JSONL net's own lock) is
                # the SAME order _dual_write_jsonl already takes on every add(),
                # so this read introduces no new inversion. A DEGRADED net whose
                # all() comes back short simply widens the gap and refuses --
                # the safe direction.
                mirrored.update(m.id for m in net.all())
                sinks_read += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Mirror-safety check could not read the JSONL safety net "
                    "(%s: %s); counting its coverage as zero",
                    type(exc).__name__, exc,
                )

        cortex = self._cortex
        if cortex is not None and getattr(cortex, "available", False):
            try:
                mirrored.update(
                    str(row.get("id"))
                    for row in cortex.query()
                    if row.get("id") and row.get("payload")
                )
                sinks_read += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Mirror-safety check could not read the cortex stage "
                    "(%s: %s); counting its coverage as zero",
                    type(exc).__name__, exc,
                )

        if sinks_read == 0:
            return ("no readable mirror is attached -- the JSONL safety net and "
                    "the cortex stage are both absent or unreadable -- so all "
                    f"{len(live_ids)} live records are single-copy")

        gap = live_ids - mirrored
        if gap:
            return (f"{len(gap)} of {len(live_ids)} live records exist in Moneta "
                    f"only, with no mirror copy (e.g. {sorted(gap)[:5]})")
        return None

    def _maybe_auto_consolidate(self) -> None:
        """Run the opportunistic prune only if ARMED and provably RECOVERABLE.

        Called from ``add()`` with ``self._lock`` already held; the lock is an
        RLock, so ``run_sleep_pass`` re-entering it is fine. Two independent
        refusals, checked in this order:

        1. the switch (``auto_consolidate`` / ``$SYNAPSE_AUTO_CONSOLIDATE``),
           which defaults OFF -- a destructive operation the artist never asked
           for needs an explicit yes;
        2. the mirror-safety precondition, which applies EVEN WHEN ARMED,
           because "the operator armed consolidation" is not the same claim as
           "everything this prune would delete can be recovered afterwards".

        Never raises. A consolidation problem must not fail the caller's add() --
        the memory the caller just deposited is already durable by this point.
        """
        n = self._handle.ecs.n

        if not self._auto_consolidate_armed():
            if not self._auto_consolidate_skip_logged:
                self._auto_consolidate_skip_logged = True
                logger.warning(
                    "Consolidation is due (%d entities) and is being SKIPPED: "
                    "the automatic prune is opt-in and currently disabled. Run "
                    "it deliberately through the APPROVE-gated "
                    "synapse_sleep_pass tool, or arm the automatic path with "
                    "%s=1. This warning is latched -- one line per store, not "
                    "one per hundred adds.",
                    n, AUTO_CONSOLIDATE_ENV,
                )
            return

        refusal = self._mirror_gap_blocking_prune()
        if refusal is not None:
            # Deliberately NOT latched. The disabled case is a steady state
            # worth exactly one line; an ARMED prune blocked by missing mirrors
            # is an operator who asked for something they are not getting, and
            # they should keep hearing it until the mirror is repaired. Above
            # the >1000-entity threshold that is at most one line per 100 adds.
            logger.warning(
                "Automatic consolidation is ARMED and due (%d entities) but "
                "REFUSED: %s. Pruning here would be unrecoverable. Repair the "
                "mirror, or prune deliberately through the APPROVE-gated "
                "synapse_sleep_pass tool, which hands you the audit.",
                n, refusal,
            )
            return

        try:
            audit = self.run_sleep_pass()
            if audit.pruned > 0:
                logger.info(
                    "Consolidation pruned %d memories (before=%d, after=%d)",
                    audit.pruned, audit.count_before, audit.count_after,
                )
        except Exception as exc:  # noqa: BLE001 -- never fail the caller's add()
            logger.warning(
                "Periodic consolidation failed (%s: %s); continuing",
                type(exc).__name__, exc,
            )

    # -- W3-STORE secondary sinks (isolated; never break the primary write) --

    def _write_cortex(self, memory: Memory, payload: str) -> None:
        """Mirror the memory into cortex_root.usda as a typed prim keyed by
        (kind, id). ``kind`` is the memory type value, ``id`` the SYNAPSE id,
        ``payload`` the same ``Memory.to_json()`` deposited into moneta."""
        self._write_cortex_items([(memory, payload)])

    def _write_cortex_items(self, items) -> None:
        """Mirror (memory, payload) pairs into the cortex, saving the layer once
        when the cortex can defer saves (BP12 item 1). Each prim is isolated
        and best-effort, exactly as a single write always was."""
        cortex = self._cortex
        if cortex is None or not items:
            return
        deferred = getattr(cortex, "deferred_save", None)
        with (deferred() if callable(deferred) else contextlib.nullcontext()):
            for memory, payload in items:
                try:
                    cortex.write(memory.memory_type.value, memory.id, payload)
                except Exception as exc:  # noqa: BLE001 -- typed-USD authoring is best-effort
                    logger.warning("cortex write failed (isolated): %s", exc)

    def _dual_write_jsonl(self, memory: Memory, *, only_if_missing: bool = False) -> None:
        """Land the memory in the JSONL MemoryStore safety net via its own,
        unchanged write path (add -> buffered append -> flush). On first use,
        ensure the key.fingerprint sidecar exists (W3-STORE target 4)."""
        self._dual_write_jsonl_items([memory], only_if_missing=only_if_missing)

    def _dual_write_jsonl_items(self, memories, *, only_if_missing: bool = False) -> None:
        """Land memories in the JSONL safety net with one flush (BP12 item 1).
        Each record and the final flush are isolated, as a single write was."""
        net = self._jsonl_net
        if net is None or not memories:
            return
        get = getattr(net, "get", None)
        steps = [("add", memory) for memory in memories] + [("flush", None)]
        for step, memory in steps:
            try:
                if step == "add":
                    existing = get(memory.id) if only_if_missing and callable(get) else None
                    if existing is None or existing.to_json() != memory.to_json():
                        net.add(memory)
                    continue
                net.flush()  # synchronous append; drains the buffer to memory.jsonl
                if not self._sidecar_ensured:
                    self._ensure_keyfp_sidecar()
                    self._sidecar_ensured = True
            except Exception as exc:  # noqa: BLE001 -- the safety net must never break the caller
                logger.warning("JSONL dual-write failed (isolated): %s", exc)

    def _ensure_keyfp_sidecar(self) -> None:
        """Write ``<storage_dir>/key.fingerprint`` on first use so the doctor's
        ``memory_key_fingerprint`` check moves ``no_sidecar`` -> ``match``.

        Mirrors ``MemoryStore.save()``'s C3 stamp EXACTLY -- same file, same
        content (``crypto.fingerprint()``) -- but WITHOUT a full JSONL rewrite,
        so the safety net's write path is untouched. Uses the SAME cached
        CryptoEngine the net's ``add()`` used to encrypt its lines, so the
        fingerprint describes the key that actually wrote memory.jsonl (and the
        one the doctor resolves from ~/.synapse/encryption.key). No crypto (no
        ``cryptography`` / no key) -> no meaningful sidecar to write."""
        net = self._jsonl_net
        if net is None:
            return
        try:
            from . import store as _store_mod
            crypto = _store_mod._get_crypto()
            if crypto is None:
                return
            sidecar = net.storage_dir / "key.fingerprint"
            if not sidecar.exists():
                sidecar.write_text(crypto.fingerprint(), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001 -- non-critical
            logger.debug("key.fingerprint sidecar ensure failed (non-critical): %s", exc)

    # -- enumerate (the one coupling to Moneta internals, centralized) ------

    def _iter_memories(self, *, strict: bool = False, holding: str = "") -> List[Memory]:
        # ``holding``: read only the payloads with this text in them. Parsing is
        # the slow part, and a check that runs before each edit can't wait for it.
        # Snapshot the engine under the lock and return a list — NOT a generator.
        # A lazy generator would hold the lock across caller work (or until GC if
        # abandoned). Materializing the rows under the lock gives every read an
        # atomic point-in-time view; the expensive JSON deserialization runs
        # lock-free. All read methods inherit safety from this single snapshot.
        #
        # Corrupt payloads are skipped with a warning rather than failing the
        # entire read — one bad entry must never hide every other memory.
        with self._lock:
            rows = list(self._handle.ecs.iter_rows())
        if holding:
            rows = [row for row in rows if holding in row.payload]
        result: List[Memory] = []
        for row in rows:
            try:
                if strict:
                    import json
                    payload = json.loads(row.payload)
                    required = {"id", "created_at", "content", "memory_type", "tags", "source"}
                    if not isinstance(payload, dict) or not required <= set(payload):
                        raise ValueError("Incomplete memory payload")
                    if any(not isinstance(payload[key], str) for key in required - {"tags"}):
                        raise ValueError("Invalid memory field type")
                    if not payload["id"] or not payload["created_at"]:
                        raise ValueError("Missing stored memory identity or timestamp")
                    if type(payload["tags"]) is not list or any(type(tag) is not str for tag in payload["tags"]):
                        raise ValueError("Invalid stored memory tags")
                    result.append(Memory.from_dict(payload))
                else:
                    result.append(Memory.from_json(row.payload))
            except Exception as exc:
                if strict:
                    raise RuntimeError("Cannot establish complete recall: corrupt memory payload") from exc
                logger.warning(
                    "Skipping corrupt Moneta row %s: %s",
                    getattr(row, "entity_id", "<unknown>"), exc,
                )
        return result

    # -- read ---------------------------------------------------------------

    def count(self) -> int:
        with self._lock:
            return self._handle.ecs.n

    # -- the B6 write-health contract (R-030) --------------------------------
    #
    # ``MemoryStore`` answers ``is_degraded`` / ``degraded_reason`` / ``health()``
    # since Lane B3, and the two health surfaces
    # (``server/write_plane.py::read_store_write_health`` and
    # ``panel/health_strip.py::_read_write_health``) were written against that
    # contract. ``MonetaBackedStore`` — the PRIMARY substrate whenever
    # ``SYNAPSE_MEMORY_BACKEND=moneta`` — did not implement it, so both readers
    # fell through to the JSONL dual-write net and a healthy mirror vouched for
    # a primary that refused checked writes. R-030 closes that gap with the SAME
    # contract, so neither reader needs a Moneta special case: one contract,
    # every store that serves.
    #
    # What counts as "not accepting writes" here: the exact conditions
    # ``_require_durable`` refuses on (closed, ``_load_issue``,
    # ``_strict_deposit_failed``), plus duplicate identities, which the
    # primary's strict consumers refuse the whole store for
    # (``memory_lifecycle._records``, ``add_durable_if_absent``). A bare
    # ``add()`` may still deposit through ``_strict_deposit_failed`` — but
    # "checked memory accepts this write" is the question the surfaces ask, and
    # the answer must not read green while the strict path refuses.

    def _duplicate_identity_ids(self) -> List[str]:
        """Ids the LIVE engine holds more than one row for (sorted).

        Parse-only: it needs the ``id`` of each row, never a full ``Memory``
        round-trip (``_live_duplicate_plan`` is the repair's planner and
        computes richness). The lock is held only while the rows are
        snapshotted, matching ``_iter_memories``: the JSON work runs lock-free,
        so a health read cannot widen a writer's critical section.
        """
        with self._lock:
            rows = list(self._handle.ecs.iter_rows())
        seen: set = set()
        duplicates: set = set()
        for row in rows:
            payload = getattr(row, "payload", None)
            if not isinstance(payload, str):
                continue
            try:
                payload_obj = json.loads(payload)
            except (TypeError, ValueError):
                continue
            memory_id = payload_obj.get("id") if isinstance(payload_obj, dict) else None
            if not isinstance(memory_id, str) or not memory_id:
                continue
            if memory_id in seen:
                duplicates.add(memory_id)
            else:
                seen.add(memory_id)
        return sorted(duplicates)

    def _write_health_verdict(self) -> tuple:
        """``(degraded, reason)`` — the ONE probe every health member shares.

        Fail-closed: a step that raises is a store that cannot tell us how it is
        doing, and "cannot tell" is degraded with the failure in the reason,
        never an empty ok. ``health()``, ``is_degraded`` and ``degraded_reason``
        all read this, so the three members cannot disagree.
        """
        try:
            reasons: List[str] = []
            if getattr(self, "_closed", False):
                reasons.append("Memory store is closed")
            if self._load_issue:
                reasons.append(self._load_issue)
            if self._strict_deposit_failed:
                reasons.append(
                    "A partial backend deposit requires restart before checked "
                    "memory can continue")
            duplicates = self._duplicate_identity_ids()
            if duplicates:
                shown = ", ".join(duplicates[:3])
                if len(duplicates) > 3:
                    shown += ", ..."
                reasons.append(
                    "%d memory identity/identities are stored more than once "
                    "(%s); checked reads and strict writes refuse this store "
                    "until repair_duplicate_identities(apply=True) converges "
                    "them" % (len(duplicates), shown))
        except Exception as exc:  # noqa: BLE001 -- a health probe must never raise
            logger.warning("memory write-health probe failed: %s: %s",
                           type(exc).__name__, exc)
            return True, "health probe failed: %s: %s" % (type(exc).__name__, exc)
        return (True, "; ".join(reasons)) if reasons else (False, "")

    @property
    def is_degraded(self) -> bool:
        """True when the store is refusing checked writes (or cannot say)."""
        return self._write_health_verdict()[0]

    @property
    def degraded_reason(self) -> str:
        """Why the store is degraded. ``""`` when healthy -- never None."""
        return self._write_health_verdict()[1]

    def health(self) -> Dict[str, Any]:
        """Operator-readable verdict. ALWAYS the six keys, NEVER raises.

        Same contract as ``MemoryStore.health()`` (store.py), so
        ``read_store_write_health`` and the panel strip read both stores through
        ONE branch: ``degraded`` / ``reason`` / ``writable`` / ``records`` /
        ``rejected_writes`` / ``overwrote_prior``.

        - ``writable`` is the negation of the same probe ``_require_durable``
          enforces (plus duplicate identities), so "health says writable" and
          "a checked write is accepted" cannot drift apart.
        - ``records`` is the engine's live entity count, read WITHOUT the lock
          (a count one deposit stale is still an honest count; a health probe
          that queues behind a snapshot writer is a panel freeze). ``-1`` is
          the fail-closed sentinel, as on ``MemoryStore``.
        - ``rejected_writes`` / ``overwrote_prior`` are 0: this adapter REFUSES
          a conflicting identity by raising ``DuplicateMemoryIdentityError``
          and never silently overwrites prior data, so there is no swallowed
          loss to count -- the JSONL net keeps its own counters.
        - Any failure returns the fail-closed defaults, never a green blank.

        Durability is deliberately NOT part of this verdict: an ephemeral
        handle accepts writes into RAM, so ``writable`` is true. The missing
        persistence layer is a separate fact that ``write_plane.store_health``
        check (3) reports and degrades on.
        """
        report: Dict[str, Any] = {
            "degraded": True,
            "reason": "health probe did not complete",
            "writable": False,
            "records": -1,
            "rejected_writes": 0,
            "overwrote_prior": 0,
        }
        try:
            degraded, reason = self._write_health_verdict()
            report.update(
                degraded=degraded,
                reason=reason,
                writable=not degraded,
                records=int(self._handle.ecs.n),
            )
            unsaved = getattr(self, "_unsaved", "")
            if unsaved:     # as on MemoryStore: there only while a save is owed
                report["unsaved"] = unsaved
                report["reason"] = reason or unsaved
        except Exception as exc:  # noqa: BLE001 -- a health check that throws is not a health check
            report["reason"] = "health probe failed: %s: %s" % (
                type(exc).__name__, exc)
            logger.warning("MonetaBackedStore.health() probe failed: %s", exc)
        return report

    def all(self) -> List[Memory]:
        return list(self._iter_memories())

    def get(self, memory_id: str) -> Optional[Memory]:
        for m in self._iter_memories():
            if m.id == memory_id:
                return m
        return None

    def get_recent(self, limit: int = 10) -> List[Memory]:
        return sorted(
            self._iter_memories(), key=lambda m: m.created_at, reverse=True
        )[:limit]

    def get_by_type(self, memory_type: MemoryType) -> List[Memory]:
        self.take_in_new()
        return [m for m in self._iter_memories(holding=json.dumps(memory_type.value))
                if m.memory_type == memory_type]

    def get_by_tag(self, tag: str) -> List[Memory]:
        # Raw, case-sensitive — matches search() tag semantics across stores.
        return [m for m in self._iter_memories() if tag in m.tags]

    def get_by_tag_strict(self, tag: str, *, limit: int = 20) -> List[Memory]:
        """Complete exact-tag candidates or an explicit failure; no embeddings.

        Enumeration still scales with the store. The limit bounds returned
        records, not storage I/O. Never silently truncate a checked lookup.
        """
        if type(limit) is not int or limit < 1:
            raise ValueError("Candidate limit must be a positive integer")
        with self._lock:
            self._require_durable()
            matches = [m for m in self._iter_memories(strict=True) if tag in m.tags]
            if len(matches) > limit:
                raise RuntimeError("Checked recall candidate limit exceeded; result is incomplete")
            return matches

    def get_linked(self, memory_id: str) -> List[Memory]:
        all_mems = list(self._iter_memories())
        src = next((m for m in all_mems if m.id == memory_id), None)
        if src is None:
            return []
        targets = {link.target_id for link in src.links}
        return [m for m in all_mems if m.id in targets]

    def search(self, query: MemoryQuery) -> List[MemorySearchResult]:
        # Reject an already closed owner before invoking an expensive embedder.
        # Close can still race embedding, so check again under the engine lock.
        with self._lock:
            if getattr(self, "_closed", False):
                raise RuntimeError("Memory store is closed")
        # Embedding touches no engine state and can be expensive. Querying the
        # engine and signaling attention, however, must share its existing
        # owner lock with add/prune/save/close. Text search previously bypassed
        # that lock, including when reached through recall's knowledge fallback.
        embedding = self._embedder.embed(query.text) if query.text else None
        self.take_in_new()
        with self._lock:
            if getattr(self, "_closed", False):
                raise RuntimeError("Memory store is closed")
            return self._search_locked(query, embedding)

    def _search_locked(self, query: MemoryQuery, embedding) -> List[MemorySearchResult]:
        """Search while holding the adapter lock through the attention update."""
        # Every record is a candidate, and score_memories alone decides which
        # ones match and in what order, exactly as on the JSONL store.
        # Moneta ranks its hits by similarity times a utility that halves every
        # few hours. A pool of the top 50 therefore dropped records by age and by
        # how many others were stored, not by what they say: a three-day-old
        # render fix was found with 40 decisions stored and lost with 55.
        if query.text:
            # Map SYNAPSE memory id -> Moneta entity_id (UUID). Only the vector
            # path yields entity ids; the keyword fallback below does not, so it
            # will not signal attention (correct -- there is nothing to key on).
            entity_by_syn_id: Dict[str, object] = {}
            try:
                vector_results = self._handle.query(
                    embedding, limit=self._handle.ecs.n
                )
                memories = []
                for r in vector_results:
                    syn = Memory.from_json(r.payload)
                    memories.append(syn)
                    entity_by_syn_id[str(syn.id)] = r.entity_id
                logger.info(
                    "Vector recall: %d candidates from query (limit=%d)",
                    len(vector_results), query.limit,
                )
            except Exception as exc:
                logger.warning(
                    "Vector query failed (%s: %s); falling back to keyword scan",
                    type(exc).__name__, exc,
                )
                memories = self._iter_memories()
            results = score_memories(memories, query)
            # Attention signaling: boost utility of frequently-accessed memories.
            # Only the prune reads that utility, and only the prune drains the
            # log. With both prunes off (the default) the signals would pile up
            # in wal.log unread, so none are sent.
            # Signal on Moneta ENTITY ids (UUIDs), never SYNAPSE string ids
            # ('mem_...'). Two reasons: (1) those strings are not entities Moneta
            # indexes, so the old signal was a no-op; (2) PRST SEAM -- Moneta
            # journals every signal to its WAL, whose cold-start replay parses
            # entity_id as a UUID with NO guard (durability.wal_read), so a
            # non-UUID key there crashes the very NEXT reopen, which _make_store
            # then swallows into a silent empty-jsonl downgrade. Best-effort and
            # non-critical: failure never breaks search().
            if results and entity_by_syn_id and self._attention_has_a_reader():
                try:
                    weights = {}
                    for r in results[:5]:
                        eid = entity_by_syn_id.get(str(r.memory.id))
                        if eid is not None:
                            weights[eid] = float(r.score)
                    if weights:
                        self._handle.signal_attention(weights)
                        logger.debug(
                            "Attention signaled on %d entities", len(weights),
                        )
                except Exception as exc:
                    logger.debug("Attention signaling failed (non-critical): %s", exc)
            return results
        return score_memories(self._iter_memories(), query)

    # -- lifecycle ----------------------------------------------------------

    def save(self, *, require_durable: bool = False) -> None:
        """Snapshot the engine; strict callers receive missing/failed durability."""
        with self._turn():
            if require_durable:
                self._require_durable()
            dur = getattr(self._handle, "durability", None)
            if dur is not None:
                try:
                    if self._busy:      # not ours to write now; the records are in memory.jsonl
                        raise PermissionError(self._busy)
                    self._look()
                    # Each snapshot holds the whole engine, so the next one (any
                    # add, or close() at exit) also lands what this one didn't.
                    # After a refusal, one try each: a lasting one must not cost every edit the wait.
                    patiently(lambda: dur.snapshot_ecs(self._handle.ecs), 
                              0.0 if self._unsaved and not getattr(self, "_closed", False) else PATIENCE)
                    self._last_save = time.monotonic()
                    self._unsaved, self._fresh = "", []
                    if self._shared is not None:
                        self._seen = self._stamp(self._shared / "snapshot.json")
                except Exception as exc:
                    # Should no later save land, an open brings these back from memory.jsonl.
                    self._note_ids("owed.ids", self._fresh)
                    self._fresh = []
                    self._unsaved = (
                        "the last save did not reach the disk (%s: %s); it is kept in memory and "
                        "tried again at the next save and when Houdini closes" % (type(exc).__name__, exc))
                    if require_durable:
                        raise
                    logger.warning("Moneta snapshot on save() failed: %s", exc)

    def run_sleep_pass(self) -> PruneAudit:
        """Trigger Moneta consolidation/decay — AUDITABLE and serialized.

        This is the one destructive memory op: it permanently prunes unprotected
        memories. We enumerate the live id-set + payloads BEFORE the pass, run it,
        then diff the survivors to recover exactly which entities were pruned —
        so data loss is logged, never silent. Held under the lock (the prune
        mutates the ECS and must not interleave with deposit/iterate).

        A pass that RAISES is audited too (PRUNE-AUDIT-ON-FAILURE): Moneta
        prunes before it stages and snapshots, so rows can already be gone when
        it fails. The same diff is logged, marked FAILED, and the original
        exception is re-raised unchanged -- see :meth:`_log_failed_pass_audit`.

        Every pass that returns or raises is counted in the process-lifetime
        :func:`sleep_pass_stats` (the doctor's ``moneta_consolidation`` reads
        it); an operator interrupt is not.
        """
        with self._turn():
            if self._busy:      # the pass writes a snapshot of its own
                raise PermissionError(self._busy)
            self._look()
            ecs = self._handle.ecs
            before_payload: Dict[str, str] = {}
            before_mem: Dict[str, Optional[Memory]] = {}
            for row in ecs.iter_rows():
                eid = str(row.entity_id)
                before_payload[eid] = row.payload
                try:
                    before_mem[eid] = Memory.from_json(row.payload)
                except Exception:
                    before_mem[eid] = None  # keep the raw payload for forensics
            count_before = ecs.n

            try:
                result = self._handle.run_sleep_pass()
            except (KeyboardInterrupt, SystemExit):
                raise  # an operator interrupt is never held up by an audit
            except BaseException as exc:  # noqa: BLE001 -- pyo3's PanicException is a BaseException
                failed = self._log_failed_pass_audit(
                    ecs, before_payload, before_mem, count_before, exc)
                _record_sleep_pass("failed", failed, exc)
                if failed is not None:
                    self._mark_removed(failed)
                raise

            survivors = {str(row.entity_id) for row in ecs.iter_rows()}
            count_after = ecs.n
            audit = self._diff_prune_audit(
                before_payload, before_mem, survivors, count_before, count_after, result,
            )
            self._mark_removed(audit)
            if self._shared is not None:    # the pass wrote a snapshot
                self._seen = self._stamp(self._shared / "snapshot.json")

        _record_sleep_pass("completed", audit)
        if audit.pruned:
            logger.warning(
                "moneta.prune lossless-audit pruned=%d staged=%d before=%d after=%d ids=%s",
                audit.pruned, audit.staged, count_before, count_after, audit.pruned_ids,
            )
        else:
            logger.info(
                "moneta.sleep_pass pruned=0 staged=%d attended=%d n=%d",
                audit.staged, audit.attention_updated, count_after,
            )
        return audit

    @staticmethod
    def _diff_prune_audit(before_payload, before_mem, survivors, count_before,
                          count_after, result) -> PruneAudit:
        """The lossless prune record: every pre-pass row that is gone afterwards.

        One builder for the success path and the failed-pass audit, so the two
        records cannot drift apart. ``result`` is Moneta's ConsolidationResult,
        or None for a pass that raised; its staged / attention counts are then
        unreported and read as 0.
        """
        pruned_eids = [eid for eid in before_payload if eid not in survivors]
        pruned_ids: List[str] = []
        pruned_types: Dict[str, str] = {}
        for eid in pruned_eids:
            mem = before_mem.get(eid)
            if mem is not None:
                pruned_ids.append(mem.id)
                pruned_types[mem.id] = getattr(mem.memory_type, "value", str(mem.memory_type))

        return PruneAudit(
            pruned_ids=pruned_ids,
            pruned_entity_ids=pruned_eids,
            pruned_payloads={eid: before_payload[eid] for eid in pruned_eids},
            pruned_types=pruned_types,
            count_before=count_before,
            count_after=count_after,
            attention_updated=getattr(result, "attention_updated", 0),
            staged=getattr(result, "staged", 0),
        )

    def _log_failed_pass_audit(self, ecs, before_payload, before_mem, count_before,
                               exc: BaseException) -> Optional[PruneAudit]:
        """PRUNE-AUDIT-ON-FAILURE: the lossless record of a pass that RAISED.

        Moneta's ``run_pass`` removes the prune set (``ecs.remove`` +
        ``vector_index.delete``) BEFORE it stages, authors and snapshots, so a
        pass that fails late has already deleted rows, and the next ``save()``
        persists them as gone. Before this guard that path built no audit at
        all. The survivors are now diffed exactly as on success (same builder)
        and logged with the success line's fields, marked FAILED-PASS. A
        failed pass returns nothing that could carry the payloads, so this
        record carries them itself.

        Runs inside ``run_sleep_pass``'s ``except`` with ``self._lock`` held, so
        the diff cannot interleave with deposit/iterate. Never raises: the
        caller re-raises the ORIGINAL exception, and a second failure here (an
        ECS the failed pass left unreadable, which a native panic can do) must
        not replace it. KeyboardInterrupt and SystemExit are let through.

        Returns the audit, or None when the survivors could not be diffed, so
        the sleep-pass counter can say what a failed pass had already pruned.
        """
        import json
        failure = type(exc).__name__
        audit: Optional[PruneAudit] = None
        try:
            survivors = {str(row.entity_id) for row in ecs.iter_rows()}
            count_after = ecs.n
            audit = self._diff_prune_audit(
                before_payload, before_mem, survivors, count_before, count_after, None,
            )
            logger.warning(
                "moneta.prune lossless-audit FAILED-PASS (%s: %s) pruned=%d "
                "staged=%d before=%d after=%d ids=%s payloads=%s",
                failure, exc, audit.pruned, audit.staged, count_before,
                count_after, audit.pruned_ids,
                json.dumps(audit.pruned_payloads, default=str),
            )
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException as audit_exc:  # noqa: BLE001 -- must never mask exc
            logger.error(
                "moneta.prune lossless-audit FAILED-PASS (%s) could not be diffed "
                "(%s: %s): which rows the pass removed is UNKNOWN. Pre-pass live "
                "set before=%d ids=%s",
                failure, type(audit_exc).__name__, audit_exc, count_before,
                [mem.id for mem in before_mem.values() if mem is not None],
            )
        return audit

    def close(self) -> None:
        # Idempotent: registered with atexit AND callable explicitly, so a
        # normal `close()` followed by interpreter shutdown must not double-close
        # the handle (Moneta's URI lock release is not re-entrant).
        with self._lock:
            if getattr(self, "_closed", False):
                return
            self._closed = True
            self.save()
            # W3-STORE: drain the JSONL safety net and persist the cortex before
            # releasing the handle. Both isolated -- a sink close must not stop
            # the handle's URI-lock release.
            if self._jsonl_net is not None:
                try:
                    self._jsonl_net.flush()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("JSONL safety-net flush on close failed: %s", exc)
            if self._cortex is not None:
                try:
                    self._cortex.close()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("cortex close failed: %s", exc)
            close = getattr(self._handle, "close", None)
            try:
                if callable(close):
                    close()
            finally:
                self._shared = None
                self._release_usd_root_layer()

    def _release_usd_root_layer(self) -> None:
        """Let go of the engine target's root layer once the handle is closed.

        Moneta's ``UsdTarget.close()`` drops its stage and its sublayers but
        keeps ``_root_layer``, and ``atexit`` keeps this store alive until the
        process ends. Between them ``.moneta/usd/cortex_root.usda`` stayed
        registered with USD for the life of the process, so a second open of
        the same directory could not create it and came back without USD
        sublayers. ``rebind_owner`` makes exactly that second open, to verify a
        rebind. A mock target has no root layer and is left alone.
        """
        target = getattr(self._handle, "authoring_target", None)
        if getattr(target, "_root_layer", None) is not None:
            target._root_layer = None

    # -- unsupported (append/consolidate engine) ----------------------------

    def update(self, memory: Memory):
        raise MonetaUpdateNotSupported(
            "MonetaBackedStore is append/consolidate; in-place update is not "
            "supported. Re-add as a new memory or trigger consolidation."
        )

    def delete(self, memory_id: str) -> bool:
        raise MonetaUpdateNotSupported(
            "MonetaBackedStore does not support targeted delete; pruning is "
            "handled by run_sleep_pass() decay/consolidation."
        )

    def clear(self):
        raise MonetaUpdateNotSupported(
            "MonetaBackedStore.clear() is unsupported on a live handle; "
            "construct a fresh handle for a clean store."
        )
