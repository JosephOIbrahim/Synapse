"""
SYNAPSE install/ops doctor (M3-C) — the ``doctor`` command / synapse_doctor tool.

NOT the artist-facing Scene Doctor (panel/scene_doctor.py — scene
diagnostics). This one answers "is this SEAT healthy": version stamp, log
file, telemetry freshness, memory encryption-key fingerprint, Moneta's native
(Rust) module and its pinned hash, symbol-table build stamp, SideFX
help-library readiness, bridge endpoint, hou availability, where loaded
third-party code comes from (runtime provenance) — plus an optional
diagnostic zip bundle.

Truth contract: a check reports ok/fail ONLY if its probe actually
executed; anything not probed is "skipped" with the reason. The bundle
manifest lists what was actually collected, what was absent (and why),
and what was deliberately excluded (secrets — test-pinned denylist).

Adjudicated a NEW command, not a synapse_health extension: get_health's
shape is test-pinned and read-only-classified, and a bundle mode that
writes a zip cannot live behind a read-only-classified command (the
WP6/M1 lesson). (That shape is now FOUR keys — get_health gained an
additive ``write_plane`` field on 2026-08-02, pinned by
tests/test_write_plane_health.py. The adjudication is unaffected: a
transient probe file that is unlinked in the same call is not a durable
artifact, which is what the WP6/M1 lesson is about — see the read-only
tension section in server/write_plane.py.) "doctor" is deliberately NOT
in _READ_ONLY_COMMANDS — a
run takes the C5 lock and leaves audit + Floor provenance (zero hou work,
so the lock hold is milliseconds).

Read-only by construction: the key-fingerprint check resolves key bytes
itself ($SYNAPSE_ENCRYPTION_KEY else ~/.synapse/encryption.key) and NEVER
instantiates CryptoEngine — get_instance() auto-generates and WRITES a
new key when none exists (crypto.py). A diagnostics run must never mint
a key.
"""

import hashlib
import importlib.machinery
import json
import logging
import os
import re
import sys
import time
import types
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("synapse.doctor")

# Secrets / show content NEVER collected into a bundle (test-pinned).
# users.json carries password hashes; memory.jsonl is show content —
# the M3-D egress lane, not a diagnostics artifact.
BUNDLE_EXCLUDE = (
    "encryption.key",
    "encryption.key.bak",
    "auth.key",
    "users.json",
    "memory.jsonl",
)
_EXCLUDE_REASONS = {
    "encryption.key": "secret key material, never collected",
    "encryption.key.bak": "secret key material (escrow copy), never collected",
    "auth.key": "secret key material, never collected",
    "users.json": "password hashes, never collected",
    "memory.jsonl": "show content — egress is M3-D's lane, never collected",
}

MAX_BUNDLE_FILE_BYTES = 10 * 1024 * 1024   # global per-file cap
AUDIT_PER_FILE_CAP = 5 * 1024 * 1024       # newest-3 audit files
HEALTH_TAIL_CAP = 1 * 1024 * 1024          # agent_health_history.jsonl tail

INSTALL_STAMP_FILENAME = "install_stamp.json"  # M3-A's installer stamp


def _read_on_main(fn, label="synapse_doctor"):
    """Marshal a ``hou.*`` read onto Houdini's main thread when called off it.

    W2-S1: run_doctor is dispatched OFF Houdini's main thread on the hwebserver
    transport (server.py off-main-safe branch). A bare ``hou.*`` call from that
    worker thread faults the process natively -- a crash no ``try/except`` can
    catch (W1-MTFIX finding F1). ``run_on_main`` is a DIRECT passthrough when the
    caller is already on the main thread (the headless/hython and GUI-main
    paths), so those paths are byte-unchanged; only an off-main caller hops. The
    ``label`` attributes the marshalled hold to ``synapse_doctor`` in the OCC
    main-thread-hold histogram.

    An import failure falls back to a direct call (the only reachable path when
    ``server.main_thread`` is absent is a no-hou context); a ``run_on_main``
    timeout raises, which every hou site here already absorbs via its own
    ``try/except`` -> the check reports 'skipped'. It never falls back to a bare
    off-main hou call.
    """
    try:
        from .main_thread import run_on_main
    except Exception:  # noqa: BLE001 -- marshal unavailable => historical direct call
        return fn()
    return run_on_main(fn, label=label)


def _running_package_repo_root(package_file: Optional[str]) -> Optional[Path]:
    """Repo root of the RUNNING ``synapse`` package, or None if it does not
    sit in the repo layout ``<root>/python/synapse/__init__.py``.

    None means "cannot be determined robustly" — callers must NOT infer a
    repo-direct install from it. A wrong 'ok' is worse than a noisy fail.
    """
    if not package_file:
        return None
    try:
        init = Path(package_file).resolve()
    except Exception:
        return None
    parents = init.parents
    if len(parents) < 3:
        return None
    if parents[0].name != "synapse" or parents[1].name != "python":
        return None
    return parents[2]


def _same_tree(a: Path, b: Path) -> bool:
    """Path identity, case-insensitively on Windows."""
    try:
        return os.path.normcase(str(a.resolve())) == os.path.normcase(str(b.resolve()))
    except Exception:
        return False


def _resolve_log_dir(home: Path) -> str:
    """The same env-first logic as core/logfile.py, with an injectable home:
    ``$SYNAPSE_LOG_DIR`` else ``<home>/.synapse/logs``."""
    override = os.environ.get("SYNAPSE_LOG_DIR", "").strip()
    if override:
        return override
    return str(home / ".synapse" / "logs")


# =============================================================================
# CHECKS — each returns {"name", "status": ok|fail|skipped, "detail", ...}
# =============================================================================

def _check_version(base: Path) -> Dict[str, Any]:
    name = "version"
    try:
        import synapse
        from ..core.protocol import PROTOCOL_VERSION
        running = getattr(synapse, "__version__", "?")
        detail = f"synapse {running} / protocol {PROTOCOL_VERSION}"
        stamp_file = base / INSTALL_STAMP_FILENAME
        if not stamp_file.exists():
            return {"name": name, "status": "ok",
                    "detail": detail + " (no install stamp)"}
        stamped = json.loads(stamp_file.read_text(encoding="utf-8"))
        stamped_version = stamped.get("synapse_version")
        if stamped_version and stamped_version != running:
            # G1c: a repo-direct install has no deployed copy to disagree
            # with — packages/synapse.json puts the repo itself on
            # PYTHONPATH, so the running code IS the stamped tree and the
            # stamp's version is just bookkeeping frozen at install time.
            # Evidence for that, and nothing weaker: the running package
            # file resolves inside the very root the stamp was written from.
            stamped_root = stamped.get("repo_root")
            live_root = _running_package_repo_root(
                getattr(synapse, "__file__", None))
            if (stamped_root and live_root is not None
                    and _same_tree(Path(stamped_root), live_root)):
                return {"name": name, "status": "ok",
                        "detail": (f"{detail}; install stamp says {stamped_version} "
                                   f"but the running package IS the stamped tree "
                                   f"({live_root.as_posix()}) — repo-direct install, "
                                   f"stale stamp bookkeeping, not tree drift"),
                        "install_stamp": "stale_repo_direct"}
            return {"name": name, "status": "fail",
                    "detail": (f"{detail}; install stamp says {stamped_version} "
                               f"— installed tree and stamp disagree")}
        return {"name": name, "status": "ok",
                "detail": f"{detail}; install stamp matches"}
    except Exception as e:
        return {"name": name, "status": "skipped", "detail": f"probe failed: {e}"}


def _check_log_file(home: Path) -> Dict[str, Any]:
    name = "log_file"
    try:
        from ..core.logfile import LOG_FILENAME, file_logging_disabled
        if file_logging_disabled():
            return {"name": name, "status": "skipped",
                    "detail": "file logging disabled (SYNAPSE_FILE_LOG=0)"}
        path = Path(_resolve_log_dir(home)) / LOG_FILENAME
        if path.exists():
            st = path.stat()
            mtime = datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat()
            return {"name": name, "status": "ok",
                    "detail": f"{path} ({st.st_size} bytes, mtime {mtime})"}
        return {"name": name, "status": "fail",
                "detail": (f"file logging enabled but {path} does not exist — "
                           "no SYNAPSE process has logged on this seat yet, "
                           "or the bootstrap failed")}
    except Exception as e:
        return {"name": name, "status": "skipped", "detail": f"probe failed: {e}"}


def _check_telemetry(home: Path) -> Dict[str, Any]:
    name = "telemetry"
    try:
        from .telemetry_dump import TELEMETRY_FILENAME, flush_interval_s
        interval = flush_interval_s()
        if interval <= 0:
            return {"name": name, "status": "skipped",
                    "detail": "periodic flush disabled (SYNAPSE_TELEMETRY_FLUSH_S<=0)"}
        path = Path(_resolve_log_dir(home)) / TELEMETRY_FILENAME
        if not path.exists():
            return {"name": name, "status": "skipped",
                    "detail": f"{path} absent — no server/panel has flushed on this seat"}
        age = time.time() - path.stat().st_mtime
        if age <= 2 * interval:
            return {"name": name, "status": "ok",
                    "detail": f"{path} is {age:.0f}s old (flush interval {interval:.0f}s)"}
        return {"name": name, "status": "fail",
                "detail": (f"{path} is stale: {age:.0f}s old vs flush interval "
                           f"{interval:.0f}s — the flusher thread is not running")}
    except Exception as e:
        return {"name": name, "status": "skipped", "detail": f"probe failed: {e}"}


# -- memory key fingerprint (check design owned by M3-D; implemented here) ----

def _live_store_dir() -> Optional[Path]:
    """The folder of the memory store this process is ALREADY serving from,
    or None when no store is live.

    An observer, never an authority: it reads ``store._global_synapse`` the
    way ``store.memory_handle_census()`` and ``write_plane._live_store()`` do,
    and never calls ``get_synapse_memory()``, which would construct a store
    (mkdir ``.synapse``, open a Moneta handle) and, for an unsaved scene, mint
    a launch session. A plain attribute read: no hou, nothing to marshal.
    """
    try:
        from ..memory import store as _store_mod
    except ImportError:
        return None
    held = getattr(_store_mod, "_global_synapse", None)
    storage = getattr(held, "storage_dir", None) if held is not None else None
    return Path(storage) if storage else None


def _resolve_store_base_dir() -> Path:
    """The directory a scene-memory store lives IN, or would be created in.
    READ-ONLY: no migration copies, no mkdir, no store construction, and never
    a new launch session. In order:

    1. The live store's own folder (``_live_store_dir``): where the store this
       process serves from actually lives, whatever bound it (an unsaved
       scene's launch session, a saved scene's folder, a $JOB project).
    2. No store is live yet: the address the store would bind, read on the
       main thread. A saved scene: its HIP directory. An unsaved scene: this
       launch's EXISTING session folder,
       ``$HOUDINI_TEMP_DIR/untitled/sessions/<id>``, asked of the lifecycle
       (``memory_lifecycle.existing_unsaved_base``), never minted. With no
       session yet, the ``sessions`` folder the session will be created in:
       no store lives there, so ``_resolve_store_dir`` finds none, and it is
       the folder the store's first mkdir has to write into, so the
       write-plane probe tests the right directory. Never the shared
       ``untitled`` root itself: since BP12 item 1 (2026-09-29) no store binds
       there, and the old shared store left in it is not this launch's.
    3. No hou: the cwd fallback.

    Split out of ``_resolve_store_dir`` so ``server.write_plane`` can ask where
    a store WOULD be created without a second copy of this logic — a second
    copy is precisely how the C-0 unsaved-scene bug survived (see below), and
    how this resolver kept answering the shared root after BP12 item 1."""
    live = _live_store_dir()
    if live is not None:
        return live.parent
    project: Optional[Path] = None
    try:
        import hou
        # C-0: the unsaved-scene verdict lives in ONE place — the store's
        # hip_is_unsaved (basename + getattr-guarded isNewFile). The old
        # inline copy compared the FULL path against "untitled.hip", which
        # never matched, so this mirror inspected the wrong directory for
        # every unsaved scene.
        from ..memory.store import hip_is_unsaved

        # W2-S1: marshal the hou reads to the main thread in ONE hop (hip path
        # + unsaved verdict + the lifecycle's session lookup, which expands
        # $HOUDINI_TEMP_DIR). This is the FIRST hou.* the off-main run_doctor
        # dispatch reaches (check #4, before the store construct), so leaving
        # it bare would crash the worker natively before any store-side
        # marshalling could help. On-main callers pass through.
        def _resolve_on_main():
            hip = hou.hipFile.path()
            if not hip_is_unsaved(hip, hou):
                return Path(hip)
            from ..host.memory_lifecycle import (
                existing_unsaved_base, unsaved_sessions_dir,
            )
            session = existing_unsaved_base()
            return session if session is not None else unsaved_sessions_dir()
        project = _read_on_main(_resolve_on_main)
    except Exception:
        project = None
    if project is None:
        project = Path.cwd() / "untitled.hip"
    return project.parent if project.is_file() else project


def _resolve_store_dir() -> Optional[Path]:
    """The scene-memory storage dir that exists in ``_resolve_store_base_dir()``,
    found in the store's own .synapse/.nexus/.engram order: the live store's
    folder when one is serving, else the store dir where the store would bind.
    READ-ONLY: no migration copies, no mkdir. None when no store dir exists."""
    base_dir = _resolve_store_base_dir()
    for store_name in (".synapse", ".nexus", ".engram"):
        candidate = base_dir / store_name
        if candidate.is_dir():
            return candidate
    return None


def _resolve_key_bytes_readonly(home: Path) -> Optional[bytes]:
    """Key resolution in the live order ($SYNAPSE_ENCRYPTION_KEY else
    <home>/.synapse/encryption.key) MINUS the auto-generate branch —
    the doctor must never mint and write a key."""
    env_key = os.environ.get("SYNAPSE_ENCRYPTION_KEY")
    if env_key:
        return env_key.encode("utf-8") if isinstance(env_key, str) else env_key
    key_file = home / ".synapse" / "encryption.key"
    try:
        if key_file.exists():
            return key_file.read_bytes().strip()
    except OSError:
        pass
    return None


MISMATCH_REMEDIATION = (
    "Provision the show key via SYNAPSE_ENCRYPTION_KEY (env beats the "
    "per-user file). Do NOT delete or resave the store — the ciphertext "
    "is recoverable with the right key."
)


def check_memory_key_fingerprint(
    home: Optional[Path] = None,
    storage_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """M3-D's check, exactly as specced: compare the active key fingerprint
    to the store's key.fingerprint sidecar as a PURE READ — never construct
    a MemoryStore (flusher threads + a load), never instantiate CryptoEngine
    (auto-generates + writes). Both fingerprints are non-secret by design
    (sha256[:8]) — safe to print and bundle.

    status: "match" | "mismatch" | "not_checked"; not_checked carries
    reason in {"no_store_dir", "no_sidecar", "no_crypto", "no_key"}.
    """
    home = Path(home) if home is not None else Path.home()
    result: Dict[str, Any] = {
        "check": "memory_key_fingerprint",
        "status": "not_checked",
        "active_fingerprint": None,
        "sidecar_fingerprint": None,
        "storage_dir": None,
        "reason": None,
    }
    store_dir = Path(storage_dir) if storage_dir is not None else _resolve_store_dir()
    if store_dir is None or not store_dir.is_dir():
        result["reason"] = "no_store_dir"
        return result
    result["storage_dir"] = str(store_dir)
    try:
        result["degraded_quarantine_count"] = len(
            list(store_dir.glob("memory.jsonl.degraded-*"))
        )
    except OSError:
        pass

    sidecar = store_dir / "key.fingerprint"
    if not sidecar.exists():
        result["reason"] = "no_sidecar"
        return result
    try:
        result["sidecar_fingerprint"] = sidecar.read_text(encoding="utf-8").strip()
    except OSError:
        result["reason"] = "no_sidecar"
        return result

    try:
        from ..core.crypto import key_fingerprint  # pure function, no engine
    except Exception:
        result["reason"] = "no_crypto"
        return result
    key = _resolve_key_bytes_readonly(home)
    if key is None:
        result["reason"] = "no_key"
        return result
    result["active_fingerprint"] = key_fingerprint(key)

    if result["active_fingerprint"] == result["sidecar_fingerprint"]:
        result["status"] = "match"
    else:
        result["status"] = "mismatch"
        result["remediation"] = MISMATCH_REMEDIATION
    return result


def _wrap_memory_key_check(home: Path) -> Dict[str, Any]:
    """Adapt M3-D's result shape into the doctor's check shape, carrying
    the full M3-D contract in ``result``."""
    name = "memory_key_fingerprint"
    try:
        res = check_memory_key_fingerprint(home=home)
    except Exception as e:
        return {"name": name, "status": "skipped", "detail": f"probe failed: {e}"}
    status_map = {"match": "ok", "mismatch": "fail", "not_checked": "skipped"}
    if res["status"] == "match":
        detail = f"active key fingerprint {res['active_fingerprint']} matches the store sidecar"
    elif res["status"] == "mismatch":
        detail = (f"key fingerprint mismatch (sidecar {res['sidecar_fingerprint']} "
                  f"!= active {res['active_fingerprint']}). {MISMATCH_REMEDIATION}")
    else:
        detail = f"not checked ({res['reason']})"
    return {"name": name, "status": status_map[res["status"]],
            "detail": detail, "result": res}


# -- Moneta substrate truth (H6 / R64) ----------------------------------------

#: The four (schema_registered, schema_in_use) cells, named. R63: a ruling
#: scoped to its evidence is scoped to whatever was looked at first, so every
#: combination gets a verdict rather than only the one the brief named.
#:
#:   True/True   the substrate is typed AND the runtime understands the type
#:   True/False  registered, migration not applied -- the cell R64 named: it
#:               LOOKS like success while nothing typed is authored
#:   False/True  DEAD BYTES -- typeName is on disk and this runtime cannot
#:               resolve it. Sdf authoring is schema-blind, so USD writes the
#:               string with or without a registered schema (VERIFIED-RUNTIME
#:               2026-07-26: IsA(Usd.Typed) False, prim definition empty)
#:   False/False nothing typed anywhere
_MONETA_BACKENDS = ("moneta", "shadow")

_MONETA_REMEDIATION = (
    "Register the schema by setting PXR_PLUGINPATH_NAME to Moneta's schema/ "
    "directory before pxr loads (nothing in packages/synapse.json or in "
    "Moneta itself sets it today). Registration is process-global, so it must "
    "be in the Houdini package env, not set at runtime."
)


def _check_moneta_substrate() -> Dict[str, Any]:
    """H6 / R64: report the substrate as its independent conditions.

    ``moneta_available()`` is one boolean carrying five claims and tests only
    the first. This check reports conditions 3 (schema registered with USD) and
    4 (prims authored with that type) as the tri-state they are, and refuses to
    call the pair healthy unless BOTH are demonstrated.

    Statuses: ``skipped`` when the Moneta backend is not selected or the
    registry could not be queried at all; ``ok`` only for registered AND
    in-use; ``fail`` for every other known combination, including the two that
    look like success (registered-but-unused, and unregistered-but-authored).
    """
    name = "moneta_substrate"
    try:
        backend = os.environ.get("SYNAPSE_MEMORY_BACKEND", "jsonl").strip().lower()
        if backend not in _MONETA_BACKENDS:
            return {"name": name, "status": "skipped",
                    "detail": (f"SYNAPSE_MEMORY_BACKEND={backend!r} — the Moneta "
                               "backend is not selected on this seat")}
        # C-0 loudness: a backend that was selected but fell back to jsonl in
        # this process is a fail regardless of what the schema registry says —
        # the substrate the operator asked for is not the one serving.
        from ..memory import store as _store_mod
        fallback = _store_mod.backend_fallback()
        if fallback is not None:
            return {"name": name, "status": "fail",
                    "result": {"backend": backend, "fallback": fallback},
                    "detail": (f"backend {fallback.get('requested')!r} was "
                               "selected but this process FELL BACK to jsonl "
                               f"({fallback.get('reason')}; attempted storage: "
                               f"{fallback.get('storage_dir')}). Memory is "
                               "being served by jsonl, not the selected "
                               "backend.")}
        from ..memory import moneta_runtime as mr
        # Hint the store's own Moneta dir: from_storage_dir materializes the
        # cortex at <store_dir>/.moneta/cortex_root.usda (W3-STORE) and has
        # built its handle with use_real_usd=True since 2026-08-05.
        # _resolve_store_dir is the live store's folder, for an unsaved scene
        # this launch's session folder. With no store dir there is no hint,
        # and schema_in_use reports UNKNOWN, not False.
        store_dir = _resolve_store_dir()
        hint = str(store_dir / ".moneta") if store_dir is not None else None
        prov = mr.moneta_provenance(usd_root=hint)
        registered = prov.get("schema_registered")
        in_use = prov.get("schema_in_use")
        result = {
            "backend": backend,
            "available": prov.get("available"),
            "moneta_file": prov.get("file"),
            "moneta_version": prov.get("version"),
            "schema_registered": registered,
            "schema_registered_reason": prov.get("schema_registered_reason"),
            "schema_in_use": in_use,
            "schema_in_use_reason": prov.get("schema_in_use_reason"),
            "usd_root_inspected": prov.get("usd_root_inspected"),
        }
        cell = f"registered={registered}, in_use={in_use}"

        if registered is None:
            return {"name": name, "status": "skipped", "result": result,
                    "detail": (f"{cell} — schema registration could not be "
                               f"checked: {prov.get('schema_registered_reason')}")}
        if registered and in_use:
            return {"name": name, "status": "ok", "result": result,
                    "detail": (f"{cell} — MonetaMemory is registered with this "
                               "USD runtime and at least one authored prim "
                               "carries it")}
        if registered and in_use is False:
            return {"name": name, "status": "fail", "result": result,
                    "detail": (f"{cell} — the schema is REGISTERED but no prim "
                               "is authored with it. This is the cell that "
                               "looks like success while the substrate does "
                               "nothing typed. "
                               f"{prov.get('schema_in_use_reason')}")}
        if registered and in_use is None:
            return {"name": name, "status": "fail", "result": result,
                    "detail": (f"{cell} — the schema is REGISTERED but no typed "
                               "prim can be demonstrated. "
                               f"{prov.get('schema_in_use_reason')}")}
        # registered is False from here.
        if in_use:
            return {"name": name, "status": "fail", "result": result,
                    "detail": (f"{cell} — DEAD BYTES: prims carry "
                               "typeName='MonetaMemory' and this USD runtime "
                               "cannot resolve it. Sdf authoring is "
                               "schema-blind, so the string is written with or "
                               f"without a registered schema. {_MONETA_REMEDIATION}")}
        return {"name": name, "status": "fail", "result": result,
                "detail": (f"{cell} — MonetaMemory is not registered with this "
                           f"USD runtime. {prov.get('schema_registered_reason')} "
                           f"{_MONETA_REMEDIATION}")}
    except Exception as e:
        return {"name": name, "status": "skipped", "detail": f"probe failed: {e}"}


# -----------------------------------------------------------------------------

def _check_moneta_consolidation() -> Dict[str, Any]:
    """Consolidation telemetry: entity counts and sleep-pass evidence.

    Best-effort — skips when the store is not Moneta-backed or unreachable.
    Reports total entity count, protected entity count (via
    ``ecs.count_protected()`` when available), and the process-lifetime
    sleep-pass counter ``moneta_store.sleep_pass_stats()``: how many passes
    ran in this process (completed / failed), when the last one ended, and
    what it pruned. ``run_sleep_pass`` maintains it for every caller (the
    ``synapse_sleep_pass`` handler and the opt-in every-100th-add trigger).
    ``sleep_pass_called`` is ``count > 0``; until the counter existed it was
    the string ``"not_tracked"``.
    """
    name = "moneta_consolidation"
    try:
        from ..memory import store as _store_mod
        from ..memory.moneta_store import MonetaBackedStore, sleep_pass_stats

        sm = _store_mod.get_synapse_memory()
        store = sm.store
        if not isinstance(store, MonetaBackedStore):
            return {"name": name, "status": "skipped",
                    "detail": "store is not Moneta-backed"}

        total = store.count()
        protected = None
        try:
            protected = store._handle.ecs.count_protected()
        except AttributeError:
            # count_protected not available on this moneta version
            pass

        passes = sleep_pass_stats()
        result = {
            "total_entities": total,
            "protected_entities": protected,
            "sleep_pass_called": passes["count"] > 0,
            "sleep_passes": passes,
        }
        if passes["count"]:
            last = passes["last_result"] or {}
            pass_note = (f"{passes['count']} sleep pass(es) in this process "
                         f"({passes['completed']} completed, {passes['failed']} "
                         f"failed); the last ended {passes['last_at']}: "
                         f"{last.get('outcome')}, pruned {last.get('pruned')}"
                         + (f", {last['error']}" if last.get("error") else ""))
        else:
            pass_note = "no sleep pass has run in this process"
        return {"name": name, "status": "ok", "result": result,
                "detail": (f"{total} entities"
                           + (f", {protected} protected" if protected is not None
                              else "")
                           + f"; {pass_note}")}
    except Exception as e:
        return {"name": name, "status": "skipped",
                "detail": f"probe failed: {e}"}


def _check_vector_recall() -> Dict[str, Any]:
    """Report whether vector recall is active in the Moneta store.

    Vector recall requires a Moneta-backed store with an embedder. When the
    store is not Moneta-backed, or the embedder is absent, vector recall is
    inactive and keyword-only search is used instead.
    """
    name = "vector_recall"
    try:
        from ..memory import store as _store_mod
        from ..memory.moneta_store import MonetaBackedStore

        sm = _store_mod.get_synapse_memory()
        store = sm.store
        if not isinstance(store, MonetaBackedStore):
            return {"name": name, "status": "skipped",
                    "detail": "store is not Moneta-backed; vector recall unavailable"}

        embedder = getattr(store, "_embedder", None)
        embedder_id = getattr(store, "embedder_id", "unknown")
        if embedder is None:
            return {"name": name, "status": "fail",
                    "detail": "Moneta store has no embedder; vector recall is inactive",
                    "result": {"active": False, "embedder_id": None}}

        return {"name": name, "status": "ok",
                "detail": f"vector recall active (embedder: {embedder_id})",
                "result": {"active": True, "embedder_id": embedder_id}}
    except Exception as e:
        return {"name": name, "status": "skipped",
                "detail": f"probe failed: {e}"}


def _check_use_real_usd() -> Dict[str, Any]:
    """Report whether USD authoring (use_real_usd) is enabled in the Moneta store.

    When use_real_usd is True, the Moneta store authors typed USD prims to
    sublayers under .moneta/usd/. When False (or when the store is not
    Moneta-backed), USD sublayers are not written.
    """
    name = "use_real_usd"
    try:
        from ..memory import store as _store_mod
        from ..memory.moneta_store import MonetaBackedStore

        sm = _store_mod.get_synapse_memory()
        store = sm.store
        if not isinstance(store, MonetaBackedStore):
            return {"name": name, "status": "skipped",
                    "detail": "store is not Moneta-backed; USD authoring not applicable"}

        handle = getattr(store, "_handle", None)
        if handle is None:
            return {"name": name, "status": "skipped",
                    "detail": "Moneta handle not available"}

        # Probe the handle's config for use_real_usd. The config may be
        # accessible via handle.config or handle._config depending on the
        # Moneta version; probe both.
        config = getattr(handle, "config", None) or getattr(handle, "_config", None)
        if config is None:
            return {"name": name, "status": "skipped",
                    "detail": "Moneta handle has no accessible config"}

        use_real_usd = getattr(config, "use_real_usd", None)
        usd_target = getattr(config, "usd_target_path", None)
        result = {
            "use_real_usd": use_real_usd,
            "usd_target_path": str(usd_target) if usd_target else None,
        }
        if use_real_usd:
            return {"name": name, "status": "ok",
                    "detail": f"USD authoring enabled (target: {usd_target})",
                    "result": result}
        return {"name": name, "status": "fail",
                "detail": "USD authoring is disabled (use_real_usd=False)",
                "result": result}
    except Exception as e:
        return {"name": name, "status": "skipped",
                "detail": f"probe failed: {e}"}


# -- Moneta native (Rust) module: which binary, and is it the pinned one -------

#: Moneta's Rust extension. The shipped wheel is a maturin package: the
#: package ``__file__`` is its ``__init__.py`` and the compiled module is the
#: ``moneta_native.moneta_native`` submodule (the ``.pyd``).
_NATIVE_MODULE = "moneta_native"
#: The file the reviewed policy pins, as named in its ``manifest.files``.
_NATIVE_PYD_MEMBER = "moneta_native/moneta_native.pyd"
_NATIVE_POLICY_NAME = "native_artifact.json"
_NATIVE_POLICY_SCHEMA = "synapse-native-policy-1"
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")

#: ``MONETA_NATIVE`` classes, normalized (stripped, lower-cased) as Moneta
#: 1.3.0's ``moneta._native.classify_env`` does; the installer's
#: ``native_policy.OFF`` is the same OFF set. Unset and unknown values mean
#: auto to Moneta. SYNAPSE's own kill switch
#: (``moneta_runtime._apply_native_kill_switch``) arms only on exactly "0".
#: Only an absent variable classifies as ``unset`` (the doctor's
#: ``not_requested`` verdict); a set empty string is ``auto``, as to Moneta.
_NATIVE_ENV_AUTO = frozenset({"", "1", "true", "on", "yes", "auto"})
_NATIVE_ENV_OFF = frozenset({"0", "false", "off", "no"})

#: Moneta's own probe states for a wheel it could not use: it then runs its
#: pure-Python oracle.
_NATIVE_PROBE_FALLBACK_STATES = ("absent", "broken", "incompatible")
_NATIVE_WHEEL_FIELDS = ("state", "reason", "version", "api", "path", "sha256",
                        "record_match")
_NATIVE_SEAM_FIELDS = ("requested", "active", "reason", "demoted", "native_calls")

#: The package root the memory modules live under (``synapse``), so the check
#: can PEEK ``sys.modules`` for them without importing anything.
_PACKAGE_ROOT = __name__.rsplit(".", 2)[0]


def _classify_moneta_native_env(raw: Optional[str]) -> str:
    """``unset`` / ``auto`` / ``off`` / ``require`` / ``unknown``. Pure."""
    if raw is None:
        return "unset"
    value = raw.strip().lower()
    if value in _NATIVE_ENV_AUTO:
        return "auto"
    if value in _NATIVE_ENV_OFF:
        return "off"
    if value == "require":
        return "require"
    return "unknown"


def _native_pin_candidates(package_file: Optional[str]) -> List[Path]:
    """Where the reviewed native policy sits, relative to the running package.

    One file in two layouts, the same pair ``installer/synapse_setup/
    native_policy.py::policy()`` reads (its own folder, else its parent):

    * a checkout or repo-direct install: ``<root>/installer/native_artifact.json``;
    * an installed seat, whose package is ``<app>/versions/<id>/python/synapse``:
      ``<app>/maintenance/synapse_setup/native_artifact.json``, where
      ``installer/build_windows.py`` copies the policy verbatim.

    The runtime payload itself carries no copy (``installer/`` is not a
    runtime tree). Empty when the package is not in the ``python/synapse``
    layout, which the check then reports as UNKNOWN.
    """
    root = _running_package_repo_root(package_file)
    if root is None:
        return []
    candidates = [root / "installer" / _NATIVE_POLICY_NAME]
    if root.parent.name.lower() == "versions":
        candidates.append(root.parent.parent / "maintenance" / "synapse_setup"
                          / _NATIVE_POLICY_NAME)
    return candidates


def _native_pins_from_policy(data: Any) -> Tuple[Optional[str], Dict[str, str], Optional[str]]:
    """``(bundled_pin, {approved_sha256: label}, problem)`` from a parsed policy.

    The bundled pin is ``manifest.pyd_sha256`` (the build the payload ships).
    ``external_artifacts`` rows are the existing wheels the installer also
    accepts (``native_policy._external``), so their ``.pyd`` hashes are
    approved too, labelled as such. A policy whose two statements of the pin
    disagree pins nothing.
    """
    if not isinstance(data, dict) or data.get("schema") != _NATIVE_POLICY_SCHEMA:
        return None, {}, f"schema is not {_NATIVE_POLICY_SCHEMA!r}"
    manifest = data.get("manifest") if isinstance(data.get("manifest"), dict) else {}
    pinned = manifest.get("pyd_sha256")
    if not isinstance(pinned, str) or not _SHA256_HEX.fullmatch(pinned):
        return None, {}, "manifest.pyd_sha256 is not a lowercase sha256 hex digest"
    files = manifest.get("files")
    member = files.get(_NATIVE_PYD_MEMBER) if isinstance(files, dict) else None
    if member is not None and member != pinned:
        return None, {}, (f"manifest.pyd_sha256 and manifest.files"
                          f"[{_NATIVE_PYD_MEMBER!r}] disagree")
    approved = {pinned: "bundled_pin"}
    rows = data.get("external_artifacts")
    for row in rows if isinstance(rows, list) else []:
        row_files = row.get("files") if isinstance(row, dict) else None
        digest = row_files.get(_NATIVE_PYD_MEMBER) if isinstance(row_files, dict) else None
        if isinstance(digest, str) and _SHA256_HEX.fullmatch(digest):
            approved.setdefault(digest, "approved_external_artifact")
    return pinned, approved, None


def _resolve_native_pin(package_file: Optional[str]) -> Dict[str, Any]:
    """The pinned sha256 for ``moneta_native.pyd``, from the reviewed policy.

    The first candidate that exists decides; a later one is never consulted
    behind a bad first one. A missing, unreadable or unusable policy sets
    ``error`` and pins nothing, which the check reports as UNKNOWN, never as
    a pass.
    """
    pin: Dict[str, Any] = {"source": None, "tried": [], "pinned_sha256": None,
                           "approved": {}, "error": None}
    for path in _native_pin_candidates(package_file):
        pin["tried"].append(str(path))
        if not path.is_file():
            continue
        pin["source"] = str(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            pin["error"] = f"{path} is unreadable: {type(exc).__name__}: {exc}"
            return pin
        pinned, approved, problem = _native_pins_from_policy(data)
        if problem is not None:
            pin["error"] = f"{path} is not a usable pin: {problem}"
            return pin
        pin["pinned_sha256"], pin["approved"] = pinned, approved
        return pin
    if pin["tried"]:
        pin["error"] = "no pinned-hash source found (tried " + ", ".join(pin["tried"]) + ")"
    else:
        pin["error"] = ("no pinned-hash source found: the running synapse package "
                        f"({package_file}) is not in a python/synapse layout")
    return pin


def _native_extension_file() -> Optional[str]:
    """The compiled extension behind the loaded ``moneta_native``, or None.

    Candidates in the order Moneta 1.3.0's ``_native._extension_path`` uses:
    the ``moneta_native.moneta_native`` submodule, the package attribute of
    that name, then the module itself (a flat single-file build). Only a
    ``__file__`` ending in an extension-module suffix counts, so the package
    ``__init__.py`` is never hashed as the binary. Reads ``sys.modules`` and
    module namespace dicts only; imports nothing.
    """
    suffixes = tuple(os.path.normcase(s) for s in importlib.machinery.EXTENSION_SUFFIXES)
    package = sys.modules.get(_NATIVE_MODULE)
    namespace = getattr(package, "__dict__", None)
    candidates = (
        sys.modules.get(f"{_NATIVE_MODULE}.{_NATIVE_MODULE}"),
        namespace.get(_NATIVE_MODULE) if isinstance(namespace, dict) else None,
        package,
    )
    for candidate in candidates:
        if not isinstance(candidate, types.ModuleType):
            continue
        path = vars(candidate).get("__file__")
        if isinstance(path, str) and os.path.normcase(path).endswith(suffixes):
            return path
    return None


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _json_scalar(value: Any) -> Any:
    return value if value is None or isinstance(value, (str, int, float, bool)) else str(value)


def _int_map(raw: Any) -> Dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    return {str(key): count for key, count in raw.items() if type(count) is int}


def _moneta_native_loader_reading() -> Tuple[Optional[Dict[str, Any]],
                                             Optional[Dict[str, Any]], Optional[str]]:
    """``(probe, counters, note)`` from Moneta's own native loader.

    Moneta 1.3.0's ``moneta._native`` keeps the cached probe record
    (``current_wheel()``: state, path, the sha256 Moneta took of the extension
    when it loaded it) and the process-wide seam counters (``counters()``,
    the ``native_calls`` and ``fallbacks`` the installer's qualification
    reads as ``native_calls_delta`` / ``native_fallbacks``). Only those two
    are called: ``wheel_info()``, ``native_available()`` and ``select()`` run
    the import probe, and a diagnostics read must not be the load it reports.
    The loader is peeked in ``sys.modules``, never imported.
    """
    loader = sys.modules.get("moneta._native")
    if not isinstance(loader, types.ModuleType):
        return None, None, ("Moneta's native loader (moneta._native) is not in this "
                            "process: Moneta is not imported yet, or it predates "
                            "1.3.0 and exposes no native counters")
    namespace = vars(loader)
    probe = counters = None
    notes = []
    current_wheel = namespace.get("current_wheel")
    if callable(current_wheel):
        wheel = current_wheel()
        probe = {field: _json_scalar(getattr(wheel, field, None))
                 for field in _NATIVE_WHEEL_FIELDS}
    else:
        notes.append("moneta._native has no current_wheel()")
    read_counters = namespace.get("counters")
    if callable(read_counters):
        raw = read_counters()
        counters = {
            str(seam): {"native_calls": (entry.get("native_calls")
                                         if type(entry.get("native_calls")) is int else None),
                        "fallbacks": _int_map(entry.get("fallbacks"))}
            for seam, entry in (raw.items() if isinstance(raw, dict) else ())
            if isinstance(entry, dict)
        }
    else:
        notes.append("moneta._native has no counters()")
    return probe, counters, "; ".join(notes) or None


def _live_store_native_reading() -> Optional[Dict[str, Any]]:
    """The native picture of the store this process is ALREADY serving.

    Peeks ``store._global_synapse`` the way ``backend_health`` does and never
    constructs one (``get_synapse_memory()`` would, and a new Moneta handle
    loads the native module). ``vector_backend`` / ``native_decay`` come from
    ``native_status(store)``, which reads every Moneta generation; a Moneta
    1.3.0 handle adds its ``native_status`` seams (requested / active /
    reason / demoted / native_calls / fallbacks). None when no store is live.
    """
    from ..memory import store as _store_mod
    from ..memory.native_status import _HANDLE_PATHS, native_status

    held = _store_mod._global_synapse
    store = getattr(held, "store", None) if held is not None else None
    if store is None:
        return None
    reading = native_status(handle=store)
    live: Dict[str, Any] = {
        "store": type(store).__name__,
        "handle_via": reading.get("handle_via"),
        "vector_backend": reading.get("vector_backend"),
        "native_decay": reading.get("native_decay"),
        "error": reading.get("error"),
        "seams": None,
    }
    # The same one-hop paths native_status walked, to reach the handle object.
    handle = None
    for label, path in _HANDLE_PATHS:
        if label == live["handle_via"]:
            handle = store
            for attr in path:
                handle = getattr(handle, attr, None)
            break
    status = getattr(handle, "native_status", None) if handle is not None else None
    seams = {}
    for seam in ("scan", "decay"):
        record = getattr(status, seam, None) if status is not None else None
        if record is None:
            continue
        seams[seam] = {field: _json_scalar(getattr(record, field, None))
                       for field in _NATIVE_SEAM_FIELDS}
        seams[seam]["fallbacks"] = _int_map(getattr(record, "fallbacks", None))
    live["seams"] = seams or None
    return live


def _native_fallback_evidence(state: Optional[str], probe: Optional[Dict[str, Any]],
                              counters: Optional[Dict[str, Any]],
                              live: Optional[Dict[str, Any]]) -> Tuple[List[str], Dict[str, int]]:
    """``(evidence, per_query)``: why Moneta is on its Python oracle, if it is.

    Moneta's own definition (``_native.require_satisfied``): both seams active
    native, neither demoted, no decay fallbacks. A scan's per-query oracle
    answer (``query_nonfinite`` / ``cosine_overflow``) is permitted even under
    require, so it is returned separately as ``per_query`` and reported, not
    failed. Collected only when ``MONETA_NATIVE`` is not off. The caller turns
    the evidence into ``python_fallback`` (fail) when the variable is set to a
    value that leaves native on, and into ``not_requested`` (skipped) when it
    is unset; a ``hash_mismatch`` outranks both and lists the evidence in its
    own detail, after "Also:".
    """
    evidence: List[str] = []
    if state == "blocked":
        evidence.append("sys.modules['moneta_native'] is None (blocked in this "
                        "process), so Moneta cannot import it and runs Python")
    if probe and probe.get("state") in _NATIVE_PROBE_FALLBACK_STATES:
        evidence.append(f"Moneta's native probe found the module {probe['state']} "
                        f"({probe.get('reason')})")
    if live is not None:
        seams = live.get("seams")
        if seams:
            for seam, record in sorted(seams.items()):
                if record.get("requested") == "off":
                    continue  # this handle was built with native off by choice
                if record.get("active") != "native" or record.get("demoted"):
                    evidence.append(
                        f"the live {live.get('store')}'s {seam} seam runs "
                        f"{record.get('active')} (demoted={record.get('demoted')}, "
                        f"reason={record.get('reason')})")
                if seam == "decay" and record.get("fallbacks"):
                    evidence.append(f"the live {live.get('store')}'s decay seam fell "
                                    f"back to Python: {record['fallbacks']}")
        else:
            if live.get("vector_backend") == "python":
                evidence.append(f"the live {live.get('store')} runs the Python vector scan")
            if live.get("native_decay") is False:
                evidence.append(f"the live {live.get('store')} runs Python decay")
    per_query: Dict[str, int] = {}
    if counters:
        decay_fallbacks = (counters.get("decay") or {}).get("fallbacks") or {}
        if decay_fallbacks:
            evidence.append(f"Moneta counted decay fallbacks to Python: {decay_fallbacks}")
        scan_fallbacks = (counters.get("scan") or {}).get("fallbacks") or {}
        demoted = {k: v for k, v in scan_fallbacks.items() if k.startswith("demoted:")}
        if demoted:
            evidence.append(f"Moneta demoted the vector scan to Python: {demoted}")
        per_query = {k: v for k, v in scan_fallbacks.items() if not k.startswith("demoted:")}
    return evidence, per_query


def _check_moneta_native(package_file: Optional[str] = None) -> Dict[str, Any]:
    """Moneta's native (Rust) module: is it loaded, from where, and pinned?

    Reports ``MONETA_NATIVE`` (raw and classified), the module's state
    (``not_loaded`` / ``blocked`` / ``loaded``), the compiled extension file
    and its sha256 against the reviewed pin in ``native_artifact.json``
    (:func:`_native_pin_candidates`), Moneta's own load-time hash and native
    counters when Moneta 1.3.0's loader is in the process, and the live
    store's seams. Read-only: it imports neither ``moneta`` nor
    ``moneta_native``, constructs no store and touches no ``hou``; the only
    file it opens besides the policy is the extension, to hash it.

    *package_file* is the running ``synapse/__init__.py`` the pin is resolved
    from (default: the imported package). Verdicts, first match wins:

    ======================  ========  =========================================
    verdict                 status    when
    ======================  ========  =========================================
    ``hash_mismatch``       fail      the loaded extension's sha256 (or the one
                                      Moneta took at load) is outside the pin
                                      set, or the two disagree. Whatever
                                      ``MONETA_NATIVE`` says, unset included:
                                      the binary loaded.
    ``not_requested``       skipped   ``MONETA_NATIVE`` is unset and Moneta runs
                                      Python (any ``python_fallback`` evidence,
                                      reported in the detail). Unset is
                                      Moneta's auto, not a request from SYNAPSE
                                      (owner ruling, 2026-11-09).
    ``python_fallback``     fail      ``MONETA_NATIVE`` is set and leaves native
                                      on (any value but 0/false/off/no; the
                                      empty string is auto to Moneta, so it
                                      counts) and Moneta runs Python: module
                                      blocked, wheel absent/broken/incompatible,
                                      a seam not native or demoted, decay
                                      fallbacks.
    ``off_by_choice``       skipped   ``MONETA_NATIVE`` is 0/false/off/no.
    ``ok``                  ok        loaded, and its sha256 IS a pinned one.
                                      The hash comparison is the only way here.
    ``unknown``             skipped   loaded, but no usable pin, or no
                                      extension file could be hashed.
    ``not_loaded_yet``      skipped   ``MONETA_NATIVE`` not off (set to leave
                                      native on, or unset), nothing loaded, and
                                      no evidence Moneta fell back. The detail
                                      says which: unset is not a request.
    ======================  ========  =========================================
    """
    name = "moneta_native"
    try:
        return _moneta_native_verdict(name, package_file)
    except Exception as exc:  # noqa: BLE001 -- a diagnostics read degrades, never raises
        logger.warning("moneta_native doctor probe raised (%s: %s)",
                       type(exc).__name__, exc)
        return {"name": name, "status": "skipped",
                "detail": f"probe failed: {type(exc).__name__}: {exc}"}


def _moneta_native_verdict(name: str, package_file: Optional[str]) -> Dict[str, Any]:
    from ..memory.native_status import native_status

    raw = os.environ.get("MONETA_NATIVE")
    env_class = _classify_moneta_native_env(raw)
    env_on = env_class != "off"
    module = native_status()
    state = module.get("state")
    runtime = sys.modules.get(f"{_PACKAGE_ROOT}.memory.moneta_runtime")
    if package_file is None:
        import synapse
        package_file = getattr(synapse, "__file__", None)
    pin = _resolve_native_pin(package_file)

    try:
        probe, counters, loader_note = _moneta_native_loader_reading()
    except Exception as exc:  # noqa: BLE001 -- Moneta's code; the hash verdict stands without it
        logger.warning("moneta_native doctor: moneta._native could not be read (%s: %s)",
                       type(exc).__name__, exc)
        probe = counters = None
        loader_note = f"moneta._native could not be read: {type(exc).__name__}: {exc}"
    try:
        live = _live_store_native_reading()
    except Exception as exc:  # noqa: BLE001 -- same: report it, keep the hash verdict
        logger.warning("moneta_native doctor: the live store could not be read (%s: %s)",
                       type(exc).__name__, exc)
        live = {"error": f"{type(exc).__name__}: {exc}"}

    ext = sha = hash_problem = None
    if state == "loaded":
        ext = _native_extension_file()
        if ext is None:
            hash_problem = ("moneta_native is loaded but no compiled extension file "
                            f"is visible on it (package file {module.get('file')}), "
                            "so nothing was hashed")
        else:
            try:
                sha = _sha256_file(ext)
            except OSError as exc:
                hash_problem = f"{ext} could not be read: {type(exc).__name__}: {exc}"

    approved: Dict[str, str] = pin["approved"]
    pin_match = approved.get(sha) if sha is not None else None
    where = pin["source"]
    mismatches: List[str] = []
    if sha is not None and approved and pin_match is None:
        mismatches.append(f"sha256 {sha} is neither the pinned "
                          f"{pin['pinned_sha256']} nor an approved external build "
                          f"in {where}")
    probe_sha = probe.get("sha256") if probe else None
    if isinstance(probe_sha, str) and probe_sha:
        if sha is not None and probe_sha != sha:
            mismatches.append(f"Moneta hashed the extension it loaded "
                              f"({probe.get('path')}) as {probe_sha}; {ext} now "
                              f"hashes {sha}")
        elif sha is None and approved and probe_sha not in approved:
            mismatches.append(f"Moneta hashed the extension it loaded "
                              f"({probe.get('path')}) as {probe_sha}, which is not "
                              f"pinned in {where}")

    fallback, per_query = (_native_fallback_evidence(state, probe, counters, live)
                           if env_on else ([], {}))

    env_note = f"MONETA_NATIVE={raw!r} ({env_class})"
    loaded_note = (f"loaded from {ext}, sha256 {sha}" if sha is not None
                   else f"loaded ({hash_problem})" if state == "loaded"
                   else state.replace("_", " ") if isinstance(state, str) else str(state))
    if mismatches:
        verdict, status = "hash_mismatch", "fail"
        detail = (f"moneta_native {loaded_note}: HASH MISMATCH. " + "; ".join(mismatches)
                  + ". A native binary SYNAPSE did not pin is in this process"
                  + ("" if env_on else f", although {env_note} turns native off "
                     "(the module loaded before or despite the switch)")
                  + "." + (" Also: " + "; ".join(fallback) + "." if fallback else ""))
    elif fallback and env_class == "unset":
        # Unset is Moneta's auto, not a request from SYNAPSE: the same evidence
        # is reported, not failed (owner ruling, 2026-11-09). A hash mismatch
        # above still fails whatever MONETA_NATIVE says.
        verdict, status = "not_requested", "skipped"
        detail = ("MONETA_NATIVE is not set (Moneta's auto), so SYNAPSE did not ask "
                  "for native and Moneta running Python is reported, not failed: "
                  + "; ".join(fallback) + f". moneta_native {loaded_note}.")
    elif fallback:
        verdict, status = "python_fallback", "fail"
        detail = (f"{env_note} leaves native on, but Moneta fell back to Python: "
                  + "; ".join(fallback) + f". moneta_native {loaded_note}.")
    elif not env_on:
        verdict, status = "off_by_choice", "skipped"
        if state == "loaded":
            match_note = (f"the {pin_match.replace('_', ' ')}" if pin_match
                          else "pin not verified")
            switch = ("SYNAPSE's kill switch found it already loaded"
                      if raw == "0" else
                      f"SYNAPSE's kill switch arms only on exactly '0', not {raw!r}")
            situation = (f"yet moneta_native IS {loaded_note} ({match_note}): "
                         f"{switch}, and a loaded module cannot be unloaded")
        elif state == "blocked":
            situation = "moneta_native is blocked in this process (SYNAPSE's kill switch)"
        else:
            situation = "moneta_native is not loaded"
        detail = f"native is off by choice, {env_note}; {situation}."
    elif state == "loaded" and sha is not None and pin_match is not None:
        verdict, status = "ok", "ok"
        label = ("the bundled pin" if pin_match == "bundled_pin"
                 else "an approved external build (not the bundled pin "
                      f"{pin['pinned_sha256']})")
        detail = f"moneta_native {loaded_note} matches {label} in {where}"
        if counters:
            calls = {seam: entry.get("native_calls") for seam, entry in sorted(counters.items())}
            detail += f"; Moneta native calls {calls}"
        if per_query:
            detail += (f"; per-query Python oracle answers {per_query} (permitted "
                       "by Moneta, not a fallback)")
        detail += f"; {env_note}."
    elif state == "loaded":
        verdict, status = "unknown", "skipped"
        reason = hash_problem or pin["error"]
        detail = (f"UNKNOWN: moneta_native {loaded_note}, but its hash cannot be "
                  f"verified: {reason}. Not a pass.")
    elif probe and probe.get("state") == "loaded":
        verdict, status = "unknown", "skipped"
        detail = (f"UNKNOWN: Moneta's probe says it loaded {probe.get('path')}, but "
                  "sys.modules holds no moneta_native to hash. Not a pass.")
    elif state != "not_loaded":
        verdict, status = "unknown", "skipped"
        detail = (f"UNKNOWN: the moneta_native module state could not be read "
                  f"({module.get('error')}). Not a pass.")
    else:
        verdict, status = "not_loaded_yet", "skipped"
        why = (loader_note if probe is None
               else "Moneta has not probed it in this process yet"
               if probe.get("state") == "not_probed"
               else f"Moneta's probe state is {probe.get('state')!r}")
        # Unset is not a request for native (see not_requested), so its detail
        # must not say MONETA_NATIVE left native on.
        premise = ("MONETA_NATIVE is not set (Moneta's auto), so SYNAPSE did not ask "
                   "for native, and" if env_class == "unset"
                   else f"{env_note} leaves native on, but")
        detail = f"{premise} moneta_native is not loaded yet: {why}. Nothing to hash."

    result = {
        "verdict": verdict,
        "env_MONETA_NATIVE": raw,
        "env_class": env_class,
        "kill_switch": getattr(runtime, "_NATIVE_KILL_SWITCH", None),
        "module_state": state,
        "module_error": module.get("error"),
        "package_file": module.get("file"),
        "version": module.get("version"),
        "file": ext,
        "sha256": sha,
        "hash_problem": hash_problem,
        "pin_source": where,
        "pin_sources_tried": pin["tried"],
        "pin_error": pin["error"],
        "pinned_sha256": pin["pinned_sha256"],
        "approved_sha256": sorted(approved),
        "pin_match": pin_match,
        "mismatches": mismatches,
        "fallback_evidence": fallback,
        "per_query_oracle_answers": per_query,
        "moneta_probe": probe,
        "counters": counters,
        "loader_note": loader_note,
        "live_store": live,
    }
    return {"name": name, "status": status, "detail": detail, "result": result}


def _check_symbol_table() -> Dict[str, Any]:
    name = "symbol_table"
    try:
        import synapse
        # Committed package authority (scout.py _PKG_SYMBOL_TABLE path).
        data_dir = (Path(synapse.__file__).resolve().parent
                    / "cognitive" / "tools" / "data")
        running = None
        try:
            import hou
            # W2-S1: marshal — off-main run_doctor reaches this on check #9.
            running = _read_on_main(lambda: hou.applicationVersionString())
        except Exception:
            running = None
        # Mirror scout's loader rule (scout._pkg_symbol_table_path): prefer
        # h<build>_symbol_table.json for the exact RUNNING build, then
        # h<major>_symbol_table.json (runway §1.4), else the h21 file (the
        # stamp compare below still trips the gate).
        table = data_dir / "h21_symbol_table.json"
        build = str(running or "").strip()
        major = build.split(".", 1)[0]
        exact = (data_dir / f"h{build}_symbol_table.json"
                 if re.fullmatch(r"\d+\.\d+\.\d+", build) else None)
        if exact is not None and exact.exists():
            table = exact
        elif major.isdigit():
            candidate = data_dir / f"h{major}_symbol_table.json"
            if candidate.exists():
                table = candidate
        if not table.exists():
            return {"name": name, "status": "fail",
                    "detail": f"symbol table missing: {table}"}
        meta = json.loads(table.read_text(encoding="utf-8"))
        stamp = meta.get("houdini_version")
        described = (f"stamp {stamp} ({meta.get('symbol_count')} symbols, "
                     f"blake2b {meta.get('blake2b')})")
        if not isinstance(running, str):
            return {"name": name, "status": "skipped",
                    "detail": f"{described}; runtime comparison skipped (no hou)"}
        if running == stamp:
            return {"name": name, "status": "ok",
                    "detail": f"{described} == running {running}"}
        return {"name": name, "status": "fail",
                "detail": (f"{described} != running {running} — regenerate via "
                           "host/introspect_runtime.py (scout distrusts a "
                           "version-mismatched table)")}
    except Exception as e:
        return {"name": name, "status": "skipped", "detail": f"probe failed: {e}"}


_SIDEFX_LIBRARY_CONSEQUENCE = (
    "Grounded SideFX help answers are OFF: Scout falls back to the repo rag/ "
    "corpus only and Identify finds no node help pages."
)


def _check_sidefx_library() -> Dict[str, Any]:
    """SC-02: is the configured SideFX help library actually readable?

    The library root comes from ``$SYNAPSE_SIDEFX_CORPUS_ROOT`` or
    ``<repo>/.synapse/sidefx_library.json`` (on the dev seat a ``G:`` path).
    When it is unreachable every lookup degrades quietly to the repo corpus,
    so the doctor is where the operator learns it.

    The probe IS the library's own read path: ``query_library("", k=0)``
    resolves the config, reads the pointer, opens the published sqlite
    read-only and validates schema/generation/coverage, then returns before
    any search. No second copy of the resolution logic lives here.

    not configured -> skipped; configured but unreadable -> fail with the
    library's reason; ready -> ok.
    """
    name = "sidefx_library"
    try:
        from ..cognitive.tools import sidefx_library as lib
    except ImportError as e:
        return {"name": name, "status": "skipped",
                "detail": f"probe failed: sidefx_library not importable: {e}"}
    source = (f"${lib.ROOT_ENV}" if os.environ.get(lib.ROOT_ENV) is not None
              else str(lib.CONFIG_PATH))
    try:
        probe = lib.query_library("", k=0)
    except Exception as e:  # noqa: BLE001 -- query_library absorbs the expected classes
        logger.warning("sidefx_library doctor probe raised: %s", e)
        return {"name": name, "status": "skipped",
                "detail": f"probe failed: {type(e).__name__}: {e}"}
    if probe is None:
        return {"name": name, "status": "skipped",
                "detail": (f"not configured (no ${lib.ROOT_ENV}, no "
                           f"{lib.CONFIG_PATH}) — Scout uses the repo rag/ "
                           "corpus only")}
    status = dict(probe.get("source_status") or {})
    status["config_source"] = source
    root = status.get("root")
    if status.get("status") == "ready":
        coverage = status.get("coverage") or {}
        counts = "".join(f", {coverage[key]} {key.replace('_', ' ')}"
                         for key in ("indexed_pages", "chunks") if key in coverage)
        return {"name": name, "status": "ok", "result": status,
                "detail": (f"{root} (from {source}) ready: generation "
                           f"{status.get('generation')}{counts}")}
    if root and not Path(root).is_dir():
        return {"name": name, "status": "fail", "result": status,
                "detail": (f"SideFX library root {root} (from {source}) does not "
                           "exist — drive not mounted or library moved. "
                           f"{_SIDEFX_LIBRARY_CONSEQUENCE} Mount it or re-point "
                           f"{source}.")}
    where = f"root {root}" if root else "configuration"
    return {"name": name, "status": "fail", "result": status,
            "detail": (f"SideFX library {where} (from {source}) is unreadable: "
                       f"{status.get('reason')}. {_SIDEFX_LIBRARY_CONSEQUENCE}")}


def _check_bridge_endpoint(base: Path) -> Dict[str, Any]:
    name = "bridge_endpoint"
    try:
        path = base / "bridge.json"
        if not path.exists():
            return {"name": name, "status": "skipped",
                    "detail": f"{path} absent — server not started on this machine"}
        data = json.loads(path.read_text(encoding="utf-8"))
        return {"name": name, "status": "ok",
                "detail": (f"{path}: ws://{data.get('host')}:{data.get('port')} "
                           f"(pid {data.get('pid')}, published {data.get('ts')})")}
    except json.JSONDecodeError as e:
        return {"name": name, "status": "fail",
                "detail": f"bridge.json unreadable/corrupt: {e}"}
    except Exception as e:
        return {"name": name, "status": "skipped", "detail": f"probe failed: {e}"}


# H5 (multi-client hardening): known localhost MCP-server ports to audit for
# coexistence. Add the official H22 APEX MCP port here once task 1.7 reveals
# it. Hazards + posture: docs/MCP_COEXISTENCE.md.
KNOWN_MCP_PORTS = {8100: "fxhoudinimcp"}


def _check_mcp_coexistence(base: Path) -> Dict[str, Any]:
    """H5: port-collision audit. Resolve our actual bound port (the injectable
    sidecar at ``base/bridge.json`` when present, else the live resolver's
    env/home sidecar → 9999/$SYNAPSE_PORT fallback), TCP-probe the known
    foreign MCP ports, and confirm our own port accepts a connection.
    Read-only, stdlib-only, info/warn detail — NEVER fail: a foreign MCP is a
    documented coexistence hazard, not a broken seat."""
    name = "mcp_coexistence"
    try:
        import socket
        from .bridge_endpoint import resolve_endpoint

        host, our_port = resolve_endpoint()
        sidecar = base / "bridge.json"
        if sidecar.exists():
            try:
                data = json.loads(sidecar.read_text(encoding="utf-8"))
                host = str(data.get("host") or host)
                our_port = int(data.get("port") or our_port)
            except Exception:
                pass  # unreadable sidecar is _check_bridge_endpoint's finding

        def _open(probe_host: str, port: int) -> bool:
            try:
                with socket.create_connection((probe_host, port), timeout=0.25):
                    return True
            except OSError:
                return False

        ours_up = _open(host, our_port)
        foreign = [
            f"{label} on :{port}"
            for port, label in sorted(KNOWN_MCP_PORTS.items())
            if port != our_port and _open("127.0.0.1", port)
        ]
        parts = [
            f"SYNAPSE endpoint {host}:{our_port} "
            + ("accepting connections" if ours_up
               else "not accepting connections (server may be down)")
        ]
        if foreign:
            parts.append(
                "foreign MCP detected: " + ", ".join(foreign)
                + " — coexistence hazards documented in docs/MCP_COEXISTENCE.md"
            )
        else:
            parts.append("no known foreign MCP ports open")
        return {"name": name, "status": "ok", "detail": "; ".join(parts),
                "result": {"our_host": host, "our_port": our_port,
                           "our_endpoint_up": ours_up,
                           "foreign_detected": foreign}}
    except Exception as e:
        return {"name": name, "status": "skipped", "detail": f"probe failed: {e}"}


def _probe_tcp(host: str, port: int, timeout: float = 0.25) -> bool:
    """True when a TCP connection to host:port is accepted. Never raises."""
    import socket
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _local_non_loopback_addresses() -> List[str]:
    """This machine's own IPv4 addresses other than 127.0.0.0/8.

    A listener bound to 0.0.0.0 accepts on these; a loopback-only listener
    refuses. Resolution failures are not a finding — an empty list only means
    the port probe cannot distinguish the two binds on this host.
    """
    import socket
    found = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            address = info[4][0]
            if address and not address.startswith("127."):
                found.add(address)
    except OSError:
        pass
    return sorted(found)


def _check_bind_address(base: Path) -> Dict[str, Any]:
    """SIDEFXCTO-1 (R-011): assert the transport's listen posture.

    Local mode must listen on loopback only. Evidence, strongest first: the
    in-process adapter's recorded ADDRESS, then the discovery sidecar's host;
    either way the actual TCP listener is probed on 127.0.0.1 and on every
    local non-loopback IPv4 address. A non-loopback address that accepts means
    the listener is wider than loopback, whatever the configuration said.
    Studio modes expect a non-loopback bind and require an auth key. Read-only
    and stdlib-only; a probe that cannot run reports skipped, never ok.
    """
    name = "bind_address"
    try:
        from .auth import get_auth_key
        from .bind_posture import is_loopback_address

        mode = (os.environ.get("SYNAPSE_DEPLOY_MODE", "") or "local").strip().lower() or "local"
        local_mode = mode == "local"

        address = None
        port = None
        live_evidence = False
        adapter = sys.modules.get("synapse.server.hwebserver_adapter")
        if adapter is not None and getattr(adapter, "_running", False):
            address = getattr(adapter, "_bound_address", None)
            port = getattr(adapter, "_port", None)
            live_evidence = address is not None
        if not isinstance(port, int) or not (0 < port < 65536):
            sidecar = base / "bridge.json"
            if sidecar.exists():
                data = json.loads(sidecar.read_text(encoding="utf-8"))
                address = address or data.get("host")
                port = data.get("port")
        if not isinstance(port, int) or not (0 < port < 65536):
            return {"name": name, "status": "skipped",
                    "detail": "no listen port reported — the bridge server is not running"}

        loopback_up = _probe_tcp("127.0.0.1", port)
        lan = _local_non_loopback_addresses()
        reachable = [ip for ip in lan if _probe_tcp(ip, port)]

        result = {"address": address, "port": port,
                  "loopback_accepts": loopback_up,
                  "non_loopback_probed": lan,
                  "non_loopback_accepts": reachable, "mode": mode}

        # A stale sidecar may name an old bind; only a live adapter record or a
        # listener that actually answers is evidence about the CURRENT posture.
        if (local_mode and address and not is_loopback_address(str(address))
                and (live_evidence or loopback_up or reachable)):
            return {"name": name, "status": "fail", "result": result,
                    "detail": (f"Local mode but the transport asked hwebserver to bind "
                               f"{address}:{port} — that address is reachable from other "
                               f"machines. Restart without SYNAPSE_BIND_ADDRESS (loopback "
                               f"127.0.0.1 is the local default).")}
        if reachable and local_mode:
            return {"name": name, "status": "fail", "result": result,
                    "detail": (f"The listener on :{port} accepts TCP on non-loopback "
                               f"{', '.join(reachable)} — the bridge is reachable from the "
                               f"LAN. Local mode must bind 127.0.0.1 (ADDRESS setting).")}
        if not loopback_up:
            return {"name": name, "status": "skipped", "result": result,
                    "detail": (f"nothing accepts on 127.0.0.1:{port} — the bridge is not "
                               f"listening (start Connect or the server first)")}
        if not local_mode:
            if get_auth_key() is None:
                return {"name": name, "status": "fail", "result": result,
                        "detail": (f"Deploy mode {mode} listens beyond loopback but no "
                                   f"authentication key is configured — mint "
                                   f"~/.synapse/auth.key or set SYNAPSE_API_KEY.")}
            return {"name": name, "status": "ok", "result": result,
                    "detail": (f"Deploy mode {mode}: bound {address or 'as reported'}:"
                               f"{port} with authentication on (non-loopback expected).")}
        probed = (f"{len(lan)} non-loopback local address(es) refused"
                  if lan else "no non-loopback local address available to probe")
        return {"name": name, "status": "ok", "result": result,
                "detail": (f"Local mode listens on loopback only: 127.0.0.1:{port} "
                           f"accepts; {probed}.")}
    except Exception as e:  # noqa: BLE001 -- the doctor's truth contract: not probed
        logger.warning("bind_address doctor probe raised: %s", e)
        return {"name": name, "status": "skipped", "detail": f"probe failed: {e}"}


def _check_main_thread() -> Dict[str, Any]:
    """H3 surfacing: stall-detector state + dispatch-wait histogram. Reports
    state only — the bounded recovery probe belongs to the fast-fail gates."""
    name = "main_thread"
    try:
        from .main_thread import (
            dispatch_wait_stats, main_thread_hold_stats, stall_state,
        )
        state = stall_state()
        waits = dispatch_wait_stats()
        # OCC: deferred-path payload holds — real main-thread occupancy, the
        # number the freeze investigations previously inferred from proxies.
        holds = main_thread_hold_stats()
        # F1 (freeze-relief): update-mode sandwich A/B readout — hold duration
        # + collapsed-cook estimate, gated dev-flag state included so an
        # "enabled: false" snapshot reads as instrumented-but-off, not broken.
        from .update_mode import sandwich_stats
        result = {"stall": state, "dispatch_waits": waits,
                  "main_thread_holds": holds,
                  "cook_sandwiches": sandwich_stats()}
        # JSON object keys are strings. The live orjson transport rejects the
        # numeric histogram bounds; normalize only these copied snapshots so
        # the instrumentation keeps its numeric keys and the doctor can reply.
        for metric in (waits, holds, result["cook_sandwiches"]):
            metric["buckets"] = {str(bound): count
                                 for bound, count in metric["buckets"].items()}
        if state["stalled"]:
            return {"name": name, "status": "fail",
                    "detail": (f"main thread stalled "
                               f"({state['consecutive_timeouts']} consecutive "
                               "run_on_main timeouts) — a heavy cook, render, or "
                               "another MCP client may be saturating it"),
                    "result": result}
        hold_note = (f", {holds['count']} hold samples, max hold "
                     f"{holds['max_ms']:.0f}ms"
                     + (f" ({holds['slowest_label']})"
                        if holds["slowest_label"] else ""))
        return {"name": name, "status": "ok",
                "detail": (f"not stalled ({state['consecutive_timeouts']} "
                           f"consecutive timeouts, {waits['count']} dispatch-wait "
                           f"samples, max {waits['max_ms']:.0f}ms{hold_note})"),
                "result": result}
    except Exception as e:
        return {"name": name, "status": "skipped", "detail": f"probe failed: {e}"}


# -- Runtime provenance (seat self-containment) --------------------------------

#: Process entry points, not imports: a script's own file is not a loaded package.
_PROVENANCE_ENTRY_MODULES = frozenset({"__main__", "__mp_main__"})
#: Foreign packages the one-line detail names before "and N more" (all are in result).
_PROVENANCE_DETAIL_LIMIT = 8


def _canonical_path(path) -> Optional[str]:
    """One spelling per folder: ``normcase(realpath(path))``. realpath expands Windows 8.3
    short names (Houdini's own sys.path mixes ``C:/PROGRA~1/...`` with long forms) and
    resolves links, so two names for one folder compare equal."""
    try:
        return os.path.normcase(os.path.realpath(os.fspath(path)))
    except (OSError, TypeError, ValueError):
        return None


def _path_within(path: str, root: str) -> bool:
    if path == root:
        return True
    return path.startswith(root if root.endswith(os.sep) else root + os.sep)


def _in_runtime_payload(path: str, runtime: str) -> bool:
    """Inside the runtime root and not under one of its dot-folders. The payload never
    ships a dot-folder (installer/build_payload.py), so ``<root>/.hython_deps`` on a
    repo-direct seat is outside like any other folder."""
    if not _path_within(path, runtime):
        return False
    return not path[len(runtime):].lstrip(os.sep).split(os.sep, 1)[0].startswith(".")


def _module_file(module) -> Optional[str]:
    """``__file__`` read straight from a module's namespace. ``type()`` and
    ``object.__getattribute__`` run no Python code, so a lazily loaded module
    (importlib.util.LazyLoader) is not executed by being looked at, and an entry
    that is not a module is never touched."""
    if module is None or not issubclass(type(module), type(sys)):
        return None
    file = object.__getattribute__(module, "__dict__").get("__file__")
    return file if isinstance(file, str) and file else None


def _check_runtime_provenance(modules=None, runtime_root=None, houdini_root=None,
                              sys_path=None, interpreter_roots=None) -> Dict[str, Any]:
    """Name the third-party code this process runs from outside its own runtime.

    Evidence: on 2026-11-09 the installed 5.99.0 seat loaded orjson's compiled module
    from a development checkout's ``.hython_deps`` folder, which a ``.pth`` file in
    Houdini's own site-packages had put on every Houdini Python's search path. orjson
    is an optional import the payload does not ship, so the seat ran code a clean
    install of the same version does not have, and nothing reported it.

    Reads ``sys.modules`` (a one-call copy, since other threads import) and ``sys.path``
    and never imports anything. A module is foreign when its file lies outside the
    running SYNAPSE runtime root (the ``<root>/python/synapse`` layout of the running
    package; a dot-folder under it is never payload), outside Houdini's install folder
    ($HFS) and outside Houdini's Python (``sys.prefix`` and friends). Standard-library
    names and file-less entries (built-ins, namespace portions) are not third-party. A
    module whose ``__file__`` is not an absolute path counts as file-less too, wherever
    the working folder is: PySide6's shiboken support modules report names such as
    ``shibokensupport/feature.py`` and one ``hou`` module reports ``hou.session``, and
    resolving those against the working folder made them foreign whenever that folder
    lay outside all three. Only the form of the name decides: an absolute path is
    checked even when no file exists there, as for a module imported from a zip archive
    on an absolute ``sys.path`` entry.
    First-party code loaded from another tree IS reported.

    ``fail`` (the panel shows NEEDS ATTENTION) when any foreign module is loaded, with
    each package and the folder it came from; ``ok`` when none is; ``skipped`` outside
    Houdini or when the runtime root cannot be determined. Search-path folders outside
    both roots are listed either way. No ``hou`` call, so nothing to marshal (W2-S1).
    All arguments default to the live process and are injectable for tests.
    """
    name = "runtime_provenance"
    try:
        stdlib = getattr(sys, "stdlib_module_names", None)
        if stdlib is None:
            return {"name": name, "status": "skipped",
                    "detail": ("this Python has no sys.stdlib_module_names (3.10+), so the "
                               "standard library cannot be told from third-party code "
                               "without importing")}
        snapshot = list(dict(sys.modules if modules is None else modules).items())
        if runtime_root is None:
            package = dict(snapshot).get("synapse")
            runtime_root = _running_package_repo_root(_module_file(package))
        if runtime_root is None:
            return {"name": name, "status": "skipped",
                    "detail": ("the running synapse package is not in a "
                               "<root>/python/synapse layout, so the runtime root is unknown")}
        if houdini_root is None:
            houdini_root = os.environ.get("HFS", "").strip() or None
        if houdini_root is None:
            return {"name": name, "status": "skipped",
                    "detail": ("not inside Houdini ($HFS is not set), so Houdini's install "
                               "folder is unknown")}
        if not os.path.isdir(houdini_root):
            return {"name": name, "status": "skipped",
                    "detail": f"$HFS ({houdini_root}) is not a folder"}
        if interpreter_roots is None:
            interpreter_roots = sorted({sys.prefix, sys.base_prefix, sys.exec_prefix})
        if sys_path is None:
            sys_path = list(sys.path)

        runtime = _canonical_path(runtime_root)
        others = [c for c in (_canonical_path(r) for r in [houdini_root, *interpreter_roots]) if c]
        if runtime is None:
            return {"name": name, "status": "skipped",
                    "detail": f"runtime root {runtime_root} could not be resolved"}

        def trusted(canonical: str) -> bool:
            return (_in_runtime_payload(canonical, runtime)
                    or any(_path_within(canonical, root) for root in others))

        outside_entries, seen = [], set()
        for entry in sys_path:
            canonical = _canonical_path(entry) if isinstance(entry, str) and entry else None
            if canonical and canonical not in seen and not trusted(canonical):
                seen.add(canonical)
                outside_entries.append((entry, canonical))

        folders: Dict[str, Optional[str]] = {}
        checked = unlocated = 0
        foreign: Dict[str, Dict[str, Any]] = {}
        for module_name, module in snapshot:
            if not isinstance(module_name, str) or module_name in _PROVENANCE_ENTRY_MODULES:
                continue
            top = module_name.partition(".")[0]
            if top in stdlib or top in sys.builtin_module_names:
                continue
            try:
                file = _module_file(module)
            except Exception as exc:  # noqa: BLE001 -- an unreadable entry is counted, never fatal
                logger.debug("runtime_provenance: sys.modules[%r] unreadable: %s",
                             module_name, exc)
                unlocated += 1
                continue
            if file is None or not os.path.isabs(file):
                continue  # no file, or a name that is not an absolute path: counted as none
            folder = os.path.dirname(file)
            if folder not in folders:
                folders[folder] = _canonical_path(folder)
            where = folders[folder]
            if where is None:
                unlocated += 1
                continue
            checked += 1
            if trusted(where):
                continue
            row = foreign.setdefault(top, {"name": top, "modules": 0})
            row["modules"] += 1
            rank = (module_name != top, module_name)  # the package's own file first
            if "_rank" not in row or rank < row["_rank"]:
                row.update(_rank=rank, file=file, _where=where)

        rows = []
        for row in sorted(foreign.values(), key=lambda r: r["name"].lower()):
            containing = [(len(c), entry) for entry, c in outside_entries
                          if _path_within(row["_where"], c)]
            origin = max(containing)[1] if containing else os.path.dirname(row["file"])
            rows.append({"name": row["name"], "modules": row["modules"],
                         "file": row["file"], "origin": origin})
        search_outside = [entry for entry, canonical in outside_entries
                          if os.path.exists(canonical)]
        result = {"runtime_root": str(runtime_root), "houdini_root": str(houdini_root),
                  "interpreter_roots": [str(r) for r in interpreter_roots],
                  "checked": checked, "unlocated": unlocated, "foreign": rows,
                  "search_path_outside": search_outside}
        if rows:
            named = "; ".join(f"{r['name']} from {r['origin']}"
                              for r in rows[:_PROVENANCE_DETAIL_LIMIT])
            more = (f"; and {len(rows) - _PROVENANCE_DETAIL_LIMIT} more"
                    if len(rows) > _PROVENANCE_DETAIL_LIMIT else "")
            return {"name": name, "status": "fail", "result": result,
                    "detail": (f"{len(rows)} non-standard-library package(s) loaded from "
                               f"outside this SYNAPSE runtime ({runtime_root}) and Houdini's install "
                               f"({houdini_root}): {named}{more}. The payload does not carry "
                               "these copies, so this seat can behave differently from a "
                               "clean install of the same version.")}
        note = ""
        if search_outside:
            note = (f"; {len(search_outside)} search-path folder(s) outside both could "
                    "still supply later imports: " + ", ".join(search_outside))
        return {"name": name, "status": "ok", "result": result,
                "detail": (f"all {checked} non-standard-library modules loaded here come from "
                           f"this SYNAPSE runtime ({runtime_root}) or Houdini's own install "
                           f"({houdini_root}){note}")}
    except Exception as e:  # noqa: BLE001 -- the doctor's truth contract: not probed
        logger.warning("runtime_provenance probe raised: %s", e)
        return {"name": name, "status": "skipped", "detail": f"probe failed: {e}"}


def _check_houdini(handler) -> Dict[str, Any]:
    name = "houdini"
    if handler is None:
        return {"name": name, "status": "skipped",
                "detail": "no live handler (doctor run outside the bridge)"}
    try:
        from . import handlers as handlers_mod
        if bool(getattr(handlers_mod, "HOU_AVAILABLE", False)):
            return {"name": name, "status": "ok", "detail": "hou available"}
        return {"name": name, "status": "fail",
                "detail": "handler is live but hou is unavailable"}
    except Exception as e:
        return {"name": name, "status": "skipped", "detail": f"probe failed: {e}"}


# =============================================================================
# BUNDLE
# =============================================================================

def _newest_files(directory: Path, count: int) -> List[Path]:
    files = [p for p in directory.iterdir() if p.is_file()]
    files.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
    return files[:count]


def _bundle_candidates(base: Path, home: Path) -> List[Dict[str, Any]]:
    """Manifest-driven candidate table. Each row: arcname, path (None when
    the source is unresolvable), per-file cap, optional tail cap, group —
    so every candidate resolves to a collected/absent manifest row."""
    rows: List[Dict[str, Any]] = []
    log_dir = Path(_resolve_log_dir(home))

    def add(arcname, path, cap=MAX_BUNDLE_FILE_BYTES, tail=None):
        rows.append({"arcname": arcname, "path": path, "cap": cap, "tail": tail})

    add("logs/synapse.log", log_dir / "synapse.log")
    for i in (1, 2, 3):
        add(f"logs/synapse.log.{i}", log_dir / f"synapse.log.{i}")
    add("logs/telemetry.json", log_dir / "telemetry.json")
    freeze_dumps = sorted(log_dir.glob("freeze_dump_*.json")) if log_dir.is_dir() else []
    if freeze_dumps:
        for p in freeze_dumps:
            add(f"logs/{p.name}", p)
    else:
        add("logs/freeze_dump_*.json", None)

    add("bridge.json", base / "bridge.json")
    add("deploy.json", base / "deploy.json")

    audit_dir = base / "audit"
    if audit_dir.is_dir():
        for p in _newest_files(audit_dir, 3):
            add(f"audit/{p.name}", p, cap=AUDIT_PER_FILE_CAP)
    else:
        add("audit/", None)

    # Agent-health history (panel/agent_health.py path), tail-capped.
    health_root = os.environ.get("SYNAPSE_ROOT") or str(home)
    add("agent_health_history.jsonl",
        Path(health_root) / ".synapse" / "agent_health_history.jsonl",
        tail=HEALTH_TAIL_CAP)

    # Repo-scoped Floor provenance + ledger, newest 3 each, when resolvable.
    try:
        from ..core.floor_gate import resolve_provenance_dir
        prov_dir = Path(resolve_provenance_dir())
        if prov_dir.is_dir():
            for p in _newest_files(prov_dir, 3):
                add(f"provenance/{p.name}", p)
        else:
            add("provenance/", None)
    except Exception:
        add("provenance/", None)
    try:
        from ..memory.ledger import ledger_dir
        led_dir = Path(ledger_dir())
        if led_dir.is_dir():
            for p in _newest_files(led_dir, 3):
                add(f"ledger/{p.name}", p)
        else:
            add("ledger/", None)
    except Exception:
        add("ledger/", None)

    return rows


def _build_bundle(base: Path, home: Path,
                  checks: List[Dict], summary: Dict) -> Dict[str, Any]:
    """Write the diagnostic zip. The manifest records what was actually
    collected, what was absent (with the reason), and what was deliberately
    excluded — the truth contract applied to collection."""
    collected: List[Dict[str, Any]] = []
    absent: List[Dict[str, Any]] = []
    excluded: List[Dict[str, Any]] = [
        {"name": name, "reason": _EXCLUDE_REASONS[name]} for name in BUNDLE_EXCLUDE
    ]
    try:
        diag_dir = base / "diagnostics"
        diag_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        zip_path = diag_dir / f"synapse_diag_{stamp}.zip"

        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for row in _bundle_candidates(base, home):
                arcname, path = row["arcname"], row["path"]
                if path is None or not path.exists():
                    absent.append({"name": arcname, "reason": "missing"})
                    continue
                if path.name in BUNDLE_EXCLUDE:
                    continue  # already listed in the static exclusion manifest
                try:
                    size = path.stat().st_size
                    if row["tail"] is None and size > row["cap"]:
                        absent.append({"name": arcname,
                                       "reason": f"too large ({size} bytes > {row['cap']})"})
                        continue
                    if row["tail"] is not None:
                        with open(path, "rb") as f:
                            if size > row["tail"]:
                                f.seek(size - row["tail"])
                            data = f.read(row["tail"])
                        zf.writestr(arcname, data)
                        collected.append({"name": arcname, "size": len(data)})
                    else:
                        zf.write(path, arcname)
                        collected.append({"name": arcname, "size": size})
                except OSError as e:
                    absent.append({"name": arcname, "reason": f"unreadable: {e}"})

            report = {
                "checks": checks,
                "summary": summary,
                "collected": collected,
                "absent": absent,
                "excluded": excluded,
                "generated": datetime.now(timezone.utc).isoformat(),
            }
            report_blob = json.dumps(report, indent=2, default=str)
            zf.writestr("doctor_report.json", report_blob)
            collected.append({"name": "doctor_report.json", "size": len(report_blob)})

        return {"path": str(zip_path), "collected": collected,
                "absent": absent, "excluded": excluded}
    except Exception as e:
        logger.exception("Diagnostic bundle failed")
        return {"path": None, "collected": collected, "absent": absent,
                "excluded": excluded, "error": str(e)}


# -- Write-plane for the STORE (W3-HARDEN target 3) ---------------------------

def _check_write_plane_store() -> Dict[str, Any]:
    """Surface ``write_plane`` for the STORE in the doctor, not just health.

    Spec §8 Phase-6 telemetry item: *"doctor reports write_plane for the STORE,
    not just the bridge"*. ``synapse_health`` already carries the ``write_plane``
    field; the doctor did not. This runs the same non-mutating probe and reports
    its store-derived verdict, INDEPENDENTLY of ``_check_moneta_substrate`` — the
    acceptance is that the memory section reads all-ok AND write-plane is
    independently verified, so the two must be able to disagree.

    Tri-state mapping is honest: ``degraded`` -> ``fail`` (a demonstrated
    break), ``unknown`` -> ``skipped`` (a legitimate could-not-tell, never a
    false ok), ``ok`` -> ``ok``.
    """
    name = "write_plane_store"
    try:
        from .write_plane import write_plane_state
        wp = write_plane_state()
    except Exception as e:  # noqa: BLE001
        return {"name": name, "status": "skipped",
                "detail": f"write_plane probe failed: {type(e).__name__}: {e}"}
    status = wp.get("status")
    store = wp.get("store")
    doctor_status = {"ok": "ok", "degraded": "fail", "unknown": "skipped"}.get(
        status, "skipped")
    if isinstance(store, dict) and store.get("evaluated"):
        store_note = (f" store: serving={store.get('serving_class')}, "
                      f"requested={store.get('requested_backend')}, "
                      f"store_status={store.get('status')}")
    else:
        store_note = " store: not evaluated (no live store in this process)"
    reason = f" {wp.get('reason')}" if wp.get("reason") else ""
    detail = f"write_plane={status}.{reason}{store_note}"
    return {"name": name, "status": doctor_status, "detail": detail,
            "result": {"write_plane": wp}}


# =============================================================================
# ENTRY POINT
# =============================================================================

def run_doctor(payload: Dict, handler=None, home: Optional[Path] = None) -> Dict[str, Any]:
    """Run every diagnostic check; optionally write the bundle.

    *home* defaults to Path.home() and is injectable for tests (the
    AuditLog(log_dir=...)/HumanGate(storage_dir=...) precedent).
    """
    home = Path(home) if home is not None else Path.home()
    base = home / ".synapse"

    checks = [
        _check_version(base),
        _check_log_file(home),
        _check_telemetry(home),
        _wrap_memory_key_check(home),
        _check_moneta_substrate(),
        _check_write_plane_store(),
        _check_moneta_consolidation(),
        _check_vector_recall(),
        _check_use_real_usd(),
        # After the memory checks on purpose: the consolidation check builds
        # the process store if none exists yet, and with a Moneta store that
        # is what loads the native module. This check itself only peeks.
        _check_moneta_native(),
        _check_symbol_table(),
        _check_sidefx_library(),
        _check_bridge_endpoint(base),
        _check_mcp_coexistence(base),
        _check_bind_address(base),
        _check_main_thread(),
        _check_houdini(handler),
        _check_runtime_provenance(),
    ]
    summary = {"ok": 0, "fail": 0, "skipped": 0}
    for check in checks:
        summary[check["status"]] += 1

    bundle = None
    if payload.get("bundle"):
        bundle = _build_bundle(base, home, checks, summary)

    return {"checks": checks, "summary": summary, "bundle": bundle}
