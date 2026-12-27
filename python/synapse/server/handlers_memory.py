"""
Synapse Memory Handler Mixin

Extracted from handlers.py -- contains memory bridge handlers and Living Memory
(scene memory) handlers for the SynapseHandler class.
"""

import logging
import os
import threading
from datetime import datetime
from typing import Dict

try:
    import hou
    HOU_AVAILABLE = True
except ImportError:
    HOU_AVAILABLE = False

from ..core.aliases import resolve_param, resolve_param_with_default
from ..core.show_config import get_show_config, reload_show_config
from ..core.errors import SynapseServiceError, SynapseUserError
from .handler_helpers import _HOUDINI_UNAVAILABLE

logger = logging.getLogger(__name__)

# What the caller got wrong. Everything else a memory handler reports under
# "error" is the store failing.
_MEMORY_CALLER_ERRORS = (
    "no valid kind",
    "Decision scope must",
    "A decision must contain",
    "scope must be",
)


def _fail_on_error(result):
    """A memory result that carries ``error`` is a failed call, not data (BRIDGE-13).

    The tracker reports a dead store, a failed write and a bad kind as a dict
    with an ``error`` key. Returned as it was, handle() wrapped that dict as
    success, so on the recall path a store that could not be read looked the
    same as a store with nothing in it. Raising makes handle() answer
    success=False, which the MCP layer flags isError.
    """
    error = result.get("error") if isinstance(result, dict) else None
    if not error:
        return result
    text = str(error)
    if text.startswith(_MEMORY_CALLER_ERRORS):
        raise SynapseUserError(text)
    raise SynapseServiceError(text)


#: D4 (2026-10-18). The sleep pass permanently prunes unprotected memories, and
#: the APPROVE class it carries on the bridge cannot block: the process bridge
#: is built auto-approve with its gate nulled (CLAUDE.md 1.2.1). So the handler
#: refuses unless the PROCESS ENVIRONMENT holds exactly "1" here. The request
#: payload is never consulted, so no caller can opt itself in.
#: The name is defined beside the search that also reads it.
from ..memory.moneta_store import SLEEP_PASS_OPT_IN_ENV  # noqa: E402

_SLEEP_PASS_REFUSAL = (
    "synapse_sleep_pass is refused by default because it permanently prunes "
    "unprotected memories; set SYNAPSE_ALLOW_SLEEP_PASS=1 in the environment "
    "of the process that runs the SYNAPSE server to opt in."
)

#: delta_hash of the observe-only block. The pass touches no scene, so no scene
#: hash is taken. An empty delta would score a mutating op whose delta was never
#: computed (FIDELITY_DEGRADED); this sentinel says why there is none.
SLEEP_PASS_DELTA = "scene_free"


def _record_sleep_pass_block(main_thread_executed: bool) -> None:
    """Append one observe-only IntegrityBlock for a sleep pass that ran.

    Built the way the live envelope builds its blocks
    (``integrity_envelope.record_live_block``) and appended with
    ``record_external_block``. No gate ran, nothing was undo-wrapped and no
    composition check ran, so those anchors are recorded False AND not
    applicable, never claimed. ``main_thread_executed`` is the identity of the
    thread that ran the pass, measured by the caller, never asserted.
    Attributed to CONDUCTOR, the agent the pass ran as inside
    ``bridge.execute()`` before D4.

    Never raises. The pass has already pruned, so its audit must reach the
    caller even when this record cannot be made; the failure is logged.
    """
    try:
        from . import integrity_envelope as envelope
        if envelope.IntegrityBlock is None or envelope.get_process_bridge is None:
            raise RuntimeError("shared.bridge is not importable in this process")
        from shared.types import AgentID
        block = envelope.IntegrityBlock(
            undo_group_active=False,
            main_thread_executed=main_thread_executed,
            consent_verified=False,
            composition_valid=False,
            agent_id=AgentID.CONDUCTOR.value,
            operation_type="sleep_pass",
            timestamp=datetime.now().isoformat(),
            scene_hash_before="",
            scene_hash_after="",
            delta_hash=SLEEP_PASS_DELTA,
            execution_path="live",
            consent_applicable=False,
            composition_applicable=False,
            undo_applicable=False,
            hash_target="",
        )
        envelope.get_process_bridge().record_external_block(block)
    except Exception:  # noqa: BLE001 -- the pass result must still be returned
        logger.warning(
            "sleep pass ran, but its observe-only integrity block was not "
            "recorded; returning the pass result anyway",
            exc_info=True,
        )


class MemoryHandlerMixin:
    """Mixin providing memory bridge and Living Memory (scene memory) handlers."""

    def _memory_on_main(self, callback):
        """Resolve, borrow and use the host owner within one main-thread hop."""
        from .main_thread import run_on_main
        def on_main():
            bridge = self._get_bridge()  # type: ignore[attr-defined]
            refresh = getattr(bridge, "refresh_memory_owner", None)
            if callable(refresh):
                refresh()
            return callback(bridge)
        return run_on_main(on_main, label="memory:owner")

    @staticmethod
    def _scene_paths() -> Dict:
        """Common boilerplate for Living Memory handlers.

        Returns: {hip_path, hip_dir, job_path}
        Raises RuntimeError if Houdini is not available.

        Thread-safe: dispatches hou.* calls to the main thread via
        run_on_main() to avoid crashes when called from the MCP async loop.
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        from .main_thread import run_on_main
        from ..memory.scene_memory import resolve_hip_dir, resolve_job_dir

        def _on_main():
            hip_path = hou.hipFile.path()
            # Must match the writer's resolution (ensure_scene_structure) so
            # reads land on the same claude/ dirs writes use -- critical for
            # unsaved/untitled scenes, where dirname(hip) != the writer's dir
            # AND $JOB points at Houdini's own install bin, which this process
            # may not write to (WinError 5). Both resolvers are idempotent.
            #
            # TWO keys, two meanings (G1a crucible, SEV 3):
            #   job_path -- the RESOLVED memory ADDRESS. Where memory is
            #               written and read back. May relocate to temp.
            #   job_root -- the RAW project ROOT ($JOB as configured). Where
            #               DISCOVERY looks: cross-scene search and show.json.
            #               A show root is routinely readable-not-writable;
            #               relocating it silently empties discovery.
            hip_dir = resolve_hip_dir(hip_path)
            job_root = hou.getenv("JOB", hip_dir)
            job_path = resolve_job_dir(job_root)
            return {"hip_path": hip_path, "hip_dir": hip_dir,
                    "job_path": job_path, "job_root": job_root}

        return run_on_main(_on_main, label="memory:_scene_paths")

    def _handle_memory_context(self, payload: Dict) -> Dict:
        """Handle context/engram_context command."""
        result = self._memory_on_main(lambda bridge: bridge.handle_memory_context(payload))
        from ..host.memory_loop import enabled, context_for_request
        if enabled():
            result = dict(result, memory_loop=context_for_request(payload.get("query", "")))
        return result

    def _augment_with_knowledge(self, query: str, result: Dict) -> Dict:
        """Unify Moneta and RAG corpus results into a single result set.

        The recall/search handlers only see Moneta/project memory; the VEX
        corpus and other reference docs live in the RAG ``KnowledgeIndex`` on a
        separate retrieval path (``synapse_knowledge_lookup``). Mid-session VEX
        recall therefore returned nothing. This bridges the seam: after the
        memory lookup, consult the RAG and merge the top hit into the main
        result list, deduped by content hash and labeled by source.

        Best-effort: never raises, and only attaches when the RAG actually
        found something. A knowledge row never sets ``found``: on recall,
        ``found`` reports a remembered decision only. The separate
        ``knowledge`` key is preserved for backward compatibility.
        """
        if not query:
            return result
        try:
            knowledge = self._get_knowledge_index()  # type: ignore[attr-defined]
            if knowledge is None:
                return result
            hit = knowledge.lookup(query)
            if not hit.found:
                return result

            import hashlib

            # Determine which list to merge into (recall uses "matches",
            # search uses "results")
            target_key = "matches" if "matches" in result else (
                "results" if "results" in result else None
            )

            # Build content hash for dedup
            content_hash = hashlib.sha256(
                (hit.answer or "").encode("utf-8")
            ).hexdigest()[:16]

            # Check for existing entries with same content hash
            existing_hashes = set()
            for entry in result.get(target_key, []) if target_key else []:
                entry_content = entry.get("content") or entry.get("answer") or ""
                existing_hashes.add(
                    hashlib.sha256(entry_content.encode("utf-8")).hexdigest()[:16]
                )

            if target_key and content_hash not in existing_hashes:
                # Shape the knowledge entry to match the target list
                if target_key == "matches":
                    knowledge_entry = {
                        "id": f"knowledge_{content_hash}",
                        "summary": hit.summary or hit.answer[:200],
                        "content": hit.answer,
                        "date": "",
                        "source": "knowledge",
                    }
                else:
                    knowledge_entry = {
                        "id": f"knowledge_{content_hash}",
                        "type": "knowledge",
                        "summary": hit.summary or hit.answer[:200],
                        "content": hit.answer,
                        "score": hit.confidence,
                        "tags": hit.sources,
                        "created_at": "",
                        "source": "knowledge",
                    }

                result.setdefault(target_key, []).append(knowledge_entry)
                result["count"] = result.get("count", 0) + 1
                # A reference-docs row is context, not memory: ``found`` stays
                # whatever the bridge said about remembered decisions.

            # Preserve the separate knowledge key for backward compat
            result["knowledge_found"] = True
            result["knowledge"] = {
                "answer": hit.answer,
                "confidence": hit.confidence,
                "topic": hit.topic,
                "sources": hit.sources,
                "reference_file": hit.reference_file,
                "summary": hit.summary,
            }
        except Exception:
            pass
        return result

    def _handle_memory_search(self, payload: Dict) -> Dict:
        """Handle search/engram_search command.

        Augmented to also reach the RAG corpus (VEX/reference docs) so the
        memory-search path is no longer blind to the knowledge index.
        """
        def search(bridge):
            result = bridge.handle_memory_search(payload)
            if payload.get("scope", "all") != "all" or result.get("error"):
                return result
            return self._augment_with_knowledge(payload.get("query", ""), result)
        return _fail_on_error(self._memory_on_main(search))

    def _handle_memory_add(self, payload: Dict) -> Dict:
        """Handle add_memory/engram_add command."""
        return _fail_on_error(self._memory_on_main(lambda bridge: bridge.handle_memory_add(payload)))

    def _handle_memory_decide(self, payload: Dict) -> Dict:
        """Handle decide/engram_decide command."""
        return _fail_on_error(self._memory_on_main(lambda bridge: bridge.handle_memory_decide(payload)))

    def _handle_memory_recall(self, payload: Dict) -> Dict:
        """Handle recall/engram_recall command.

        The bridge recall only matches prior DECISION memories. We additively
        bridge in the RAG corpus so a mid-session question like
        "vex @attrib promote" surfaces the VEX reference, not just decisions.
        At scope=all the reference row rides along in ``matches``, but
        ``found`` stays true only when a remembered decision matched.
        """
        def recall(bridge):
            result = bridge.handle_memory_recall(payload)
            if payload.get("scope", "all") != "all" or result.get("error"):
                return result
            if result.get("possible_decisions") or result.get("close_decisions"):
                return result  # a reference page beside them would read as an answer
            return self._augment_with_knowledge(payload.get("query", ""), result)
        return _fail_on_error(self._memory_on_main(recall))

    def _handle_project_setup(self, payload: Dict) -> Dict:
        """Initialize or load SYNAPSE project structure for current scene."""
        from ..memory.scene_memory import ensure_scene_structure, load_full_context

        sp = self._scene_paths()
        hip_path, job_path = sp["hip_path"], sp["job_path"]

        paths = ensure_scene_structure(hip_path, job_path)
        ctx = load_full_context(sp["hip_dir"], job_path)

        # M2-I: session start is the explicit show-config reload touchpoint
        # (mcp/server.py instructs project_setup at every session start).
        # Dirs were already resolved on the main thread by _scene_paths --
        # no new hou surface here. Result keys are purely additive.
        reload_show_config()
        # show.json is DISCOVERY, not memory: read it from the raw project
        # root. A readable-but-unwritable show root must still serve its
        # config -- resolving here silently swapped a real show.json for
        # defaults (G1a crucible, proven fps 48.0 -> None).
        cfg = get_show_config(hip_dir=sp["hip_dir"],
                              job_dir=sp.get("job_root", job_path))

        return {
            "paths": paths,
            "project_memory": ctx["project"].get("content", "")[:2000],
            "scene_memory": ctx["scene"].get("content", "")[:3000],
            "agent_state": ctx["agent"],
            "evolution_stage": ctx["scene"].get("evolution", "none"),
            "suspended_tasks": [],
            "show_config": cfg.as_dict(),
            "show_config_sources": cfg.source_files,
        }

    def _handle_memory_write(self, payload: Dict) -> Dict:
        """Write a memory entry to scene or project memory."""
        from ..memory.scene_memory import write_memory_entry, ensure_scene_structure

        sp = self._scene_paths()
        paths = ensure_scene_structure(sp["hip_path"], sp["job_path"])

        entry_type = resolve_param(payload, "entry_type")
        content = resolve_param(payload, "content")
        scope = resolve_param_with_default(payload, "scope", "scene")

        if isinstance(content, str):
            content = {"content": content}
        content["scope"] = scope

        write_memory_entry(paths["scene_dir"], content, entry_type)
        return {"written": True, "entry_type": entry_type, "scope": scope}

    def _handle_memory_query(self, payload: Dict) -> Dict:
        """Query scene or project memory with section-aware ranked search."""
        from ..memory.scene_memory import load_full_context, search_memory

        sp = self._scene_paths()

        query = resolve_param(payload, "query")
        scope = resolve_param_with_default(payload, "scope", "all")
        type_filter = resolve_param_with_default(payload, "type_filter", "")

        ctx = load_full_context(sp["hip_dir"], sp["job_path"])
        results = []

        # Section-aware search with word-level scoring
        for layer_name in ("project", "scene"):
            if scope not in ("all", layer_name):
                continue
            content = ctx[layer_name].get("content", "")
            for hit in search_memory(content, query, type_filter):
                hit["layer"] = layer_name
                results.append(hit)

        # Cross-scene search walks the RAW project root ($JOB), not the
        # resolved memory address: on a studio layout the show root is
        # readable-not-writable, so resolving it points the glob at temp and
        # every sibling scene's memory silently vanishes from results
        # (G1a crucible, proven 2 hits -> 0).
        job_root = sp.get("job_root") or sp["job_path"]
        if scope == "all" and HOU_AVAILABLE and job_root:
            import glob as glob_mod
            current_scene_md = os.path.join(sp["hip_dir"], "claude", "memory.md")
            for scene_md in sorted(glob_mod.glob(
                os.path.join(job_root, "**", "claude", "memory.md"),
                recursive=True,
            )):
                if scene_md == current_scene_md:
                    continue
                try:
                    with open(scene_md, "r", encoding="utf-8") as f:
                        scene_content = f.read()
                except Exception:
                    continue
                scene_name = os.path.basename(
                    os.path.dirname(os.path.dirname(scene_md))
                )
                for hit in search_memory(scene_content, query, type_filter):
                    hit["layer"] = f"scene:{scene_name}"
                    results.append(hit)

        # Sort all results by score descending, stable tiebreak on layer+line
        results.sort(key=lambda r: (-r["score"], r["layer"], r["line"]))

        return {
            "query": query,
            "scope": scope,
            "type_filter": type_filter,
            "count": len(results),
            "results": results[:50],
        }

    def _handle_memory_status(self, payload: Dict) -> Dict:
        """Get memory system status -- including whether memory ACCEPTS WRITES.

        B6 / the 2026-09-15 incident. Measured live DURING a two-day outage in
        which the store refused every single write, this handler returned::

            {"entries_total": 1117, "project": {...}, "scene": {...},
             "agent": {...}}

        A dead store and a healthy store returned the IDENTICAL shape. There was
        no degraded field and no write-health field, so neither the artist nor an
        agent could ask "is memory working" and get a true answer -- a direct
        breach of INTENT.md section 9, which requires that for a failed action
        "the actual limit, partial result, and recovery options are visible".

        Note what ``entries_total`` did during that outage: it looked NORMAL.
        ``MemoryStore._load`` keeps the FIRST occurrence of a duplicated id and
        raises only on the second differing one, so the count survived intact
        while the store refused writes. A record count is not evidence of
        health, and this handler used to report nothing else.

        The ``health`` block below is therefore ALWAYS present, on every path
        including the failure paths. It is seeded with an explicit unknown
        BEFORE anything is attempted, so a raise, a marshal timeout or a store
        that predates the health contract downgrades the answer to "unknown"
        rather than omitting the key -- and an omitted key reads as "fine",
        which is how two days of discarded memories stayed invisible.

        The ``binding`` block (R-031) reports a FAILED Save As / load memory
        carry. ``memory_lifecycle`` recorded the failure on the owner but before
        this block nothing read it: the artist saved, believed memory followed,
        and it did not. It is seeded ok (no failed carry pending) and replaced
        by the recorded failure, naming the old and new project, on the failure
        path -- including when the retry inside the hop raises.
        """
        from ..host.memory_lifecycle import pending_binding_report
        from ..memory.native_status import native_status
        from ..memory.scene_memory import get_memory_status
        from .write_plane import read_store_write_health

        sp = self._scene_paths()
        status = get_memory_status(sp["hip_dir"], sp["job_path"])

        # Seeded unknown, never absent. Overwritten only by a real reading.
        status["health"] = {
            "status": "unknown",
            "accepting_writes": None,
            "reason": "memory write health was not read on this call",
            "rejected_writes": None,
            "sources": {},
        }

        # Seeded ok, never absent: "no failed carry is pending" is a real
        # answer, and an omitted key would read as the same thing by accident.
        status["binding"] = {
            "status": "ok",
            "error": None,
            "cause": None,
            "hip_path": None,
            "old_project": None,
            "new_project": None,
            "recovery": None,
        }

        # NATIVE-STATUS: which Moneta native path this process is on. Seeded the
        # same way as health, so a failed hop cannot drop the key: this first
        # reading needs no store (sys.modules, MONETA_NATIVE, one os.stat). The
        # hop below replaces it with a reading that also names the live store's
        # vector backend and decay kernel. native_status() never raises.
        status["native"] = native_status()

        # Single source of truth (Contract 1): the live entry store (Store A,
        # the JSONL-backed SynapseMemory) is the authority for "how many
        # entries", not the markdown file stats. Surface it here so status no
        # longer contradicts synapse_context -- which read 176 from the live
        # store while status reported 0 from a near-empty markdown file.
        #
        # The count and the health verdict are read in ONE main-thread hop off
        # the SAME store object: two hops could straddle a store swap and pair a
        # count from one store with a verdict from another, and a health answer
        # about a store that is no longer serving is worse than none.
        try:
            def read(bridge):
                memory = getattr(bridge, "_synapse", None)
                if memory is None:
                    # We looked and there is nothing there. Report THAT, rather
                    # than leaving the seeded "was not read" reason standing —
                    # "no store is loaded" is a different (and answerable) fact
                    # from "we never checked".
                    return (None, read_store_write_health(None), None,
                            pending_binding_report(None))
                store = getattr(memory, "store", None)
                count = store.count() if store is not None else None
                # The pending carry is recorded on the owner (and is a pure
                # attribute read), so it survives a store that cannot answer.
                return (count, read_store_write_health(store), native_status(store),
                        pending_binding_report(memory))
            entries, health, native, binding = self._memory_on_main(read)
            if entries is not None:
                status["entries_total"] = entries
            if health is not None:
                status["health"] = health
            if native is not None:
                status["native"] = native
            if binding is not None:
                status["binding"] = binding
        except Exception as exc:  # noqa: BLE001 -- status must not raise
            # Do NOT swallow this into silence the way the old bare `pass` did.
            # A status call that could not reach the store must SAY so, because
            # the alternative is reporting a stale markdown count next to an
            # implied-healthy memory system.
            status["health"] = {
                "status": "unknown",
                "accepting_writes": None,
                "reason": ("could not reach the live memory store (%s: %s), so "
                           "whether memory is accepting writes is unknown"
                           % (type(exc).__name__, exc)),
                "rejected_writes": None,
                "sources": {},
            }
            # The hop itself may have been the retry: if it raised, the carry
            # failed again and the failure is recorded on the serving owner.
            # Read it AFTER the attempt so a successful retry reads as ok.
            pending = pending_binding_report()
            if pending is not None:
                status["binding"] = pending

        return status

    def _handle_sleep_pass(self, payload: Dict) -> Dict:
        """Run one Moneta sleep pass (consolidation/decay) and return its audit.
        DESTRUCTIVE: the pass permanently prunes unprotected memories.

        Refused by default (D4, 2026-10-18). The pass runs only when the
        process environment has SYNAPSE_ALLOW_SLEEP_PASS set to exactly "1";
        anything else returns ``{"ran": False, "refused": True, "reason": ...}``
        and logs one INFO line. This check is the gate that actually holds:
        the 'sleep_pass' APPROVE class on the bridge cannot block, because the
        process bridge auto-approves, and the panel worker's DENY covers the
        panel alone. ``payload`` is never read, so no request can opt in.

        When opted in, the pass is called directly, not through
        ``bridge.execute()``. It touches no scene, so it opens no undo group
        and nothing can ``performUndo`` the artist's last edit. A pass that
        ran appends one observe-only IntegrityBlock to the process bridge
        trail: consent, undo and composition are recorded not applicable,
        and the thread it ran on is measured.

        A pass that raises returns ``{"ran": False, "error": ...}``. It is not
        retried and no fallback runs it again. A native Moneta (PyO3) panic is
        answered the same way. KeyboardInterrupt, SystemExit, GeneratorExit
        and asyncio.CancelledError propagate untouched.

        No-op (with a clear reason) when the active store isn't Moneta-backed,
        so it is safe under the default jsonl backend.
        """
        if os.environ.get(SLEEP_PASS_OPT_IN_ENV) != "1":
            logger.info(
                "sleep pass refused: %s is not set to 1 in this process",
                SLEEP_PASS_OPT_IN_ENV,
            )
            return {"ran": False, "refused": True, "reason": _SLEEP_PASS_REFUSAL}

        bridge = self._get_bridge()  # type: ignore[attr-defined]
        synapse_mem = getattr(bridge, "_synapse", None)
        store = getattr(synapse_mem, "store", None) if synapse_mem is not None else None
        if store is None or not hasattr(store, "run_sleep_pass"):
            return {"ran": False, "reason": "active memory backend is not Moneta-backed"}

        from ..memory.native_panic import is_native_panic

        def _do_prune() -> Dict:
            before = store.count()
            audit = store.run_sleep_pass()
            after = store.count()
            return {
                "ran": True,
                "pruned": getattr(audit, "pruned", before - after),
                "pruned_ids": list(getattr(audit, "pruned_ids", [])),
                "staged": getattr(audit, "staged", 0),
                "before": before,
                "after": after,
            }

        try:
            result = _do_prune()
        except Exception as exc:  # noqa: BLE001 -- answered once, never retried
            logger.warning(
                "sleep pass failed (%s: %s); returning ran=False with no retry "
                "and no fallback pass",
                type(exc).__name__, exc,
                exc_info=True,
            )
            return {
                "ran": False,
                "error": (
                    "sleep pass failed (%s: %s); it was not retried. Rows may "
                    "already be pruned: a Moneta-backed store logs the failed "
                    "pass's prune audit" % (type(exc).__name__, exc)
                ),
            }
        except BaseException as exc:
            # PyO3 raises a Rust panic as pyo3_runtime.PanicException, which
            # derives from BaseException, so the arm above never sees it.
            # Anything else here is interpreter control flow (KeyboardInterrupt,
            # SystemExit, GeneratorExit, asyncio.CancelledError): re-raised as is.
            if not is_native_panic(exc):
                raise
            logger.error(
                "sleep pass hit a native Moneta panic (%s: %s); returning "
                "ran=False with no retry and no fallback pass",
                type(exc).__name__, exc,
                exc_info=True,
            )
            return {
                "ran": False,
                "error": (
                    "sleep pass hit a native Moneta panic (%s: %s); it was not "
                    "retried. Rows may already be pruned: a Moneta-backed "
                    "store logs the failed pass's prune audit"
                    % (type(exc).__name__, exc)
                ),
            }

        _record_sleep_pass_block(
            threading.current_thread() is threading.main_thread()
        )
        return result
