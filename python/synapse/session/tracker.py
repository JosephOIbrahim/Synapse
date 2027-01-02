"""
Synapse Session Tracker

Tracks AI sessions and integrates with the memory system.
Handles session lifecycle, action logging, and context provision.
"""

import logging
import os
import re
import time
import threading
from typing import Dict, Any, List, Optional, Callable
from dataclasses import dataclass, field

try:
    import hou
    HOU_AVAILABLE = True
except ImportError:
    HOU_AVAILABLE = False

from ..memory.recall_question import local_day
from ..memory.store import (
    SynapseMemory, get_synapse_memory, recall_replaces, reset_synapse_memory)
from ..memory.native_panic import is_native_panic
from ..memory.models import Memory, MemoryType, MemoryQuery, MemoryTier
from ..memory.markdown import MarkdownSync, load_context
from .summary import generate_session_summary

logger = logging.getLogger("synapse.session")


def _auto_memory_enabled() -> bool:
    """AUTO-MEMORY switch for the three automatic housekeeping rows.

    Off unless asked for. ``SYNAPSE_AUTO_MEMORY=1`` (or on / true / yes) makes
    the tracker write "AI session started", "Executed: <cmd>" and the session
    summary into the memory store. Unset, or any other value, writes none of
    them: an automated client on the bridge must not be able to fill decision
    memory by observing (461 rows in one night, 2026-10-04). Session
    bookkeeping and cache invalidation always run, and explicit writes
    (decisions, add_memory, errors) are untouched.
    """
    value = os.environ.get("SYNAPSE_AUTO_MEMORY", "").strip().lower()
    return value in ("1", "on", "true", "yes")


def _scope_tier(scope):
    if scope == "all":
        return None
    if scope == "scene":
        return MemoryTier.SHOT
    if scope == "project":
        return MemoryTier.SHOW
    raise ValueError("scope must be scene, project, or all")


# =============================================================================
# SESSION DATACLASS
# =============================================================================

@dataclass
class SynapseSession:
    """Tracks a single AI session for memory purposes."""
    session_id: str
    client_id: str
    started_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    ended_at: Optional[str] = None

    # Session activity
    commands_executed: int = 0
    nodes_created: List[str] = field(default_factory=list)
    nodes_modified: List[str] = field(default_factory=list)
    decisions_made: List[str] = field(default_factory=list)
    errors_encountered: List[str] = field(default_factory=list)

    # Conversation excerpts worth preserving
    notable_exchanges: List[Dict[str, str]] = field(default_factory=list)

    def duration_seconds(self) -> float:
        """Get session duration in seconds."""
        if self.ended_at:
            end = time.mktime(time.strptime(self.ended_at, "%Y-%m-%dT%H:%M:%SZ"))
        else:
            end = time.time()
        start = time.mktime(time.strptime(self.started_at, "%Y-%m-%dT%H:%M:%SZ"))
        return end - start

    def to_summary(self) -> str:
        """Generate a human-readable session summary."""
        return generate_session_summary(self)


# Backwards compatibility
NexusSession = SynapseSession


# =============================================================================
# SYNAPSE BRIDGE
# =============================================================================

class SynapseBridge:
    """
    Bridges Synapse communication with memory system.

    Responsibilities:
    - Provide project context to AI on connect
    - Log significant actions to memory
    - Handle memory-related commands
    - Generate session summaries
    """

    def __init__(self):
        self._sessions: Dict[str, SynapseSession] = {}
        self._synapse: Optional[SynapseMemory] = None
        self._markdown_sync: Optional[MarkdownSync] = None
        self._lock = threading.Lock()

        # Auto-logging settings
        self.log_node_creation = True
        self.log_node_modification = True
        self.log_parameter_changes = False  # Too noisy by default
        self.log_errors = True

        self._context_cache = None
        self._context_cache_time = 0.0
        self._context_cache_ttl = 30.0  # seconds — stale-while-revalidate

        self._init_synapse()

    def _init_synapse(self):
        """Initialize Synapse memory for current project."""
        try:
            self._synapse = get_synapse_memory()
            if self._synapse:
                self._markdown_sync = MarkdownSync(self._synapse.storage_dir)
                self._markdown_sync.ensure_files()
                logger.info("Connected to memory at %s", self._synapse.storage_dir)
        except Exception as e:
            logger.error("Failed to initialize memory: %s", e)

    def reload_synapse(self):
        """Reload memory (e.g., when project changes)."""
        reset_synapse_memory()
        self._init_synapse()

    def refresh_memory_owner(self):
        """Borrow the current host owner; never retain a closed prior scene."""
        from ..host.memory_lifecycle import ensure_current_memory
        owner = ensure_current_memory()
        if self._synapse is not owner:
            self._init_synapse()
            self.invalidate_context_cache()

    # Backwards compatibility
    def reload_nexus(self):
        """Reload memory (backwards compatible)."""
        self.reload_synapse()

    # =========================================================================
    # SESSION MANAGEMENT
    # =========================================================================

    def start_session(self, client_id: str) -> str:
        """
        Start a new session when AI connects.

        Returns:
            Session ID
        """
        session_id = f"sess_{int(time.time())}_{client_id}"

        session = SynapseSession(
            session_id=session_id,
            client_id=str(client_id)
        )

        with self._lock:
            self._sessions[session_id] = session

        # Log session start to memory
        if self._synapse and _auto_memory_enabled():
            try:
                self._synapse.add(
                    content=f"AI session started (client: {client_id})",
                    memory_type=MemoryType.NOTE,
                    tags=["session", "start"],
                    source="auto"
                )
            except BaseException as exc:  # noqa: BLE001 -- PyO3's PanicException is a BaseException
                if not is_native_panic(exc):
                    raise
                logger.error(
                    "A native (Rust) extension panicked while writing the session "
                    "start row (%s: %s); the row was not written and the session "
                    "continues", type(exc).__name__, exc, exc_info=True,
                )

        return session_id

    def end_session(self, session_id: str) -> Optional[str]:
        """
        End a session and generate summary.

        Returns:
            Session summary string
        """
        with self._lock:
            session = self._sessions.pop(session_id, None)

        if not session:
            return None

        session.ended_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        summary = session.to_summary()

        # Log session summary to memory
        if self._synapse and session.commands_executed > 0 and _auto_memory_enabled():
            try:
                self._synapse.add(
                    content=summary,
                    memory_type=MemoryType.SUMMARY,
                    tags=["session", "summary"],
                    source="auto",
                    # H-4: an explicit, session-distinguishing summary. Without it,
                    # Memory.__post_init__ auto-derives summary from the first content
                    # line — always the literal "## Session Summary" heading — so
                    # recent_activity shows N identical rows to the AI on every connect.
                    summary=f"Session summary — {session.commands_executed} cmds, "
                            f"{len(getattr(session, 'nodes_created', []) or [])} nodes ({session_id})",
                )
            except BaseException as exc:  # noqa: BLE001 -- PyO3's PanicException is a BaseException
                if not is_native_panic(exc):
                    raise
                logger.error(
                    "A native (Rust) extension panicked while writing the session "
                    "summary row (%s: %s); the row was not written and the session "
                    "continues", type(exc).__name__, exc, exc_info=True,
                )

        return summary

    def get_session(self, session_id: str) -> Optional[SynapseSession]:
        """Get a session by ID."""
        with self._lock:
            return self._sessions.get(session_id)

    # =========================================================================
    # CONTEXT LOADING
    # =========================================================================

    def get_connection_context(self) -> Dict[str, Any]:
        """
        Get full project context for AI on connection.

        This is sent to AI immediately when it connects, giving it
        full awareness of the project state.

        Cached with TTL to avoid re-parsing disk/IPC on rapid calls.
        """
        import time as _time
        now = _time.monotonic()
        if self._context_cache is not None and (now - self._context_cache_time) < self._context_cache_ttl:
            return self._context_cache

        context: dict = {
            "project": {},
            "recent_decisions": [],
            "recent_activity": [],
            "current_state": {},
            "memory_stats": {}
        }

        if not self._synapse:
            context["warning"] = "Memory not available"
            return context

        # Project context from context.md
        try:
            shot_context = load_context(self._synapse.storage_dir)
            context["project"] = {
                "overview": shot_context.overview,
                "goals": shot_context.goals,
                "constraints": shot_context.constraints,
                "assets": shot_context.assets,
                "client_notes": shot_context.client_notes
            }
        except Exception as e:
            context["project"]["error"] = str(e)

        # Recent decisions
        try:
            decisions = self._synapse.get_decisions()
            context["recent_decisions"] = [
                {
                    "date": d.created_at.split("T")[0] if d.created_at else "",
                    "summary": d.summary,
                    "id": d.id
                }
                for d in decisions[-5:]  # Last 5
            ]
        except Exception as e:
            context["recent_decisions"] = []

        # Recent activity
        try:
            recent = self._synapse.get_recent(10)
            context["recent_activity"] = [
                {
                    "type": m.memory_type.value,
                    "summary": m.summary,
                    "timestamp": m.created_at
                }
                for m in recent
            ]
        except Exception as e:
            context["recent_activity"] = []

        # Current Houdini state
        if HOU_AVAILABLE:
            try:
                context["current_state"] = {
                    "hip_file": hou.hipFile.name(),
                    "frame": int(hou.frame()),
                    "fps": hou.fps(),
                    "selection": [n.path() for n in hou.selectedNodes()[:5]]
                }
            except Exception:
                pass

        # Memory stats
        context["memory_stats"] = {
            "total_memories": self._synapse.store.count(),
            "storage_dir": str(self._synapse.storage_dir)
        }

        # Cache for TTL
        self._context_cache = context
        self._context_cache_time = now

        return context

    def invalidate_context_cache(self):
        """Invalidate cached context after mutations."""
        self._context_cache = None

    def get_context_markdown(self) -> str:
        """Get project context as markdown (for AI prompt injection)."""
        if not self._markdown_sync:
            return "# No project context available\n"
        return self._markdown_sync.get_context_for_ai()

    # =========================================================================
    # ACTION LOGGING
    # =========================================================================

    def log_action(
        self,
        action: str,
        session_id: str = None,
        node_paths: List[str] = None,
        details: Dict[str, Any] = None
    ):
        """Log an action to memory."""
        if not self._synapse:
            return

        # Update session stats
        if session_id:
            session = self.get_session(session_id)
            if session:
                session.commands_executed += 1
                if node_paths:
                    session.nodes_modified.extend(node_paths)

        # Log to memory
        if _auto_memory_enabled():
            try:
                self._synapse.add(
                    content=action,
                    memory_type=MemoryType.ACTION,
                    tags=["action", "ai"],
                    node_paths=node_paths or [],
                    source="ai"
                )
            except BaseException as exc:  # noqa: BLE001 -- PyO3's PanicException is a BaseException
                if not is_native_panic(exc):
                    raise
                logger.error(
                    "A native (Rust) extension panicked while writing the session "
                    "action row (%s: %s); the row was not written and the session "
                    "continues", type(exc).__name__, exc, exc_info=True,
                )
        self.invalidate_context_cache()

    def log_node_created(self, node_path: str, node_type: str, session_id: str = None):
        """Log node creation."""
        if not self.log_node_creation:
            return

        if session_id:
            session = self.get_session(session_id)
            if session:
                session.nodes_created.append(node_path)

        self.log_action(
            f"Created {node_type} node: {node_path}",
            session_id=session_id,
            node_paths=[node_path]
        )

    def log_decision(
        self,
        decision: str,
        reasoning: str,
        session_id: str = None,
        alternatives: List[str] = None
    ):
        """Log a decision with reasoning."""
        if not self._synapse:
            return

        memory = self._synapse.decision(
            decision=decision,
            reasoning=reasoning,
            alternatives=alternatives,
            tags=["ai_decision"]
        )

        # Update session
        if session_id:
            session = self.get_session(session_id)
            if session:
                session.decisions_made.append(decision)

        # Sync to markdown
        if self._markdown_sync:
            self._markdown_sync.append_decision(memory)

    def log_error(self, error: str, session_id: str = None):
        """Log an error."""
        if not self.log_errors or not self._synapse:
            return

        if session_id:
            session = self.get_session(session_id)
            if session:
                session.errors_encountered.append(error)

        self._synapse.add(
            content=error,
            memory_type=MemoryType.ERROR,
            tags=["error", "ai"],
            source="auto"
        )

    # =========================================================================
    # MEMORY COMMANDS (for handler integration)
    # =========================================================================

    def handle_memory_search(self, payload: Dict) -> Dict:
        """Handle memory search command, with a kind filter routed on type.

        W3-KIND: ``types`` (aka ``kinds``) filters to specific memory kinds. The
        filter routes on the store's typed by_type index, not a free-text scan.

        Negative control: an UNKNOWN kind must fail loud -- if the caller
        supplied kinds but NONE resolve to a valid MemoryType, return an empty
        result with ``invalid_kinds``, never silently widen to a full-store scan.
        """
        from ..memory.kind_schema import resolve_kinds, typed_fields

        if not self._synapse:
            return {"error": "Memory not available", "results": []}

        try:
            tier = _scope_tier(payload.get("scope", "all"))
        except ValueError as exc:
            return {"error": str(exc), "count": 0, "results": []}

        query_text = payload.get("query", "")
        limit = payload.get("limit", 20)
        raw_types = payload.get("types") or payload.get("kinds") or []

        type_enums, invalid = resolve_kinds(raw_types)
        # Negative control: kinds were requested but none are valid -> empty +
        # loud, NOT an unfiltered scan of the whole store.
        if raw_types and not type_enums:
            return {
                "query": query_text,
                "count": 0,
                "results": [],
                "error": f"no valid kind in {list(raw_types)}",
                "invalid_kinds": invalid,
            }

        results = self._synapse.search(
            query_text, limit=limit, memory_types=type_enums or None, tier=tier,
        )

        out = {
            "query": query_text,
            "count": len(results),
            "results": [
                {
                    "id": r.memory.id,
                    "type": r.memory.memory_type.value,
                    "summary": r.memory.summary,
                    "content": r.memory.content,
                    "score": r.score,
                    "tags": r.memory.tags,
                    "created_at": r.memory.created_at,
                    # W3-KIND: surface the typed per-kind fields of the prim
                    # (decision -> reasoning+alternatives, task -> status, ...).
                    "fields": typed_fields(r.memory),
                }
                for r in results
            ],
        }
        if invalid:
            out["invalid_kinds"] = invalid
        open_ = self._open_words({r.memory.id for r in results})
        if open_:
            out["not_settled"] = open_
        return out

    def handle_memory_add(self, payload: Dict) -> Dict:
        """Handle memory add command."""
        if not self._synapse:
            return {"error": "Memory not available"}

        content = payload.get("content", "")
        # The synapse_add_memory tool and the HTTP endpoint send
        # ``memory_type``; older callers send ``type``.
        memory_type_str = payload.get("memory_type") or payload.get("type") or "note"
        tags = payload.get("tags", [])
        keywords = payload.get("keywords", [])

        try:
            memory_type = MemoryType(memory_type_str)
        except ValueError:
            memory_type = MemoryType.NOTE

        memory = self._synapse.add(
            content=content,
            memory_type=memory_type,
            tags=tags,
            keywords=keywords,
            source="ai"
        )

        # Living Memory: dual-write to file-based scene memory
        try:
            from ..memory.scene_memory import write_memory_entry, ensure_scene_structure
            if HOU_AVAILABLE:
                hip_path = hou.hipFile.path()
                job_path = hou.getenv("JOB", os.path.dirname(hip_path))
                paths = ensure_scene_structure(hip_path, job_path)
                write_memory_entry(
                    paths["scene_dir"], {"content": content}, "note",
                    # The rich record went into Moneta ~15 lines up, at
                    # self._synapse.add(..., source="ai"). Letting scene_memory
                    # deposit it again would write the same content in the same
                    # second with tags/hip_file/frame at defaults -- same id,
                    # different payload -- which is the exact write that degraded
                    # the store for two days on 2026-09-15.
                    deposit_to_moneta=False,
                )
        except Exception as e:
            logger.warning("Scene memory dual-write failed: %s", e)

        return {
            "id": memory.id,
            "type": memory.memory_type.value,
            "summary": memory.summary,
            "created": True
        }

    def handle_memory_decide(self, payload: Dict) -> Dict:
        """Handle decision recording."""
        if not self._synapse:
            return {"error": "Memory not available", "recorded": False}

        decision = payload.get("decision", "")
        reasoning = payload.get("reasoning", "")
        alternatives = payload.get("alternatives", [])
        tags = payload.get("tags", [])
        scope = payload.get("scope", "project" if "project" in tags else "scene")
        if scope not in ("scene", "project"):
            return {"error": "Decision scope must be scene or project", "recorded": False}
        if not isinstance(decision, str) or not decision.strip():
            return {"error": "A decision must contain readable text", "recorded": False}
        warnings = []
        from_edits = payload.get("targets")
        # A model's own record guards what it was given, and more only when its words settle something:
        # "key exposure set to 5.5" says what was done.
        from ..prompts.decisions import SAVE, Said, read
        look = payload.get("find_targets", True) and (payload.get("source") == "user" or read(decision) == Said(SAVE))
        guard = self.settings_said(decision, str(payload.get("work") or "")) if look else None
        from ..memory.store import NotOnDiskYet
        replaces = payload.get("replaces")
        replaces = [replaces] if isinstance(replaces, str) else [i for i in replaces or () if isinstance(i, str)]
        same = None if payload.get("source") == "user" or replaces else self._saved_already(_settings_of(from_edits, guard), scope)
        if same is not None:
            open_words = self._open_words([same.id])
            return {"recorded": True, "already": True, "id": same.id, "summary": same.summary, "scope": scope, "guards": list(same.targets),
                    "storage_dir": str(self._synapse.storage_dir),
                    "note": "This is saved already. " + open_words if open_words else "This is saved already, and it stands."}
        from ..memory.decision_links import MAY_REPLACE
        tags = [t for t in tags if isinstance(t, str) and not t.startswith(MAY_REPLACE)]
        if not payload.get("settled"):
            tags += self._open_from(replaces) if replaces else self._may_replace(decision, scope, tags, guard)
            if payload.get("picked"):                       # which setting it is about is known only now
                tags += [t for t in self._may_replace(decision, scope, tags, guard, from_edits)
                         if t not in tags and t[len(MAY_REPLACE):] not in replaces]
        try:
            memory = self._synapse.decision(
                decision=decision,
                reasoning=reasoning,
                alternatives=alternatives,
                tags=tags + ["ai_decision"],
                tier=_scope_tier(scope),
                targets=_settings_of(from_edits, guard),
                source=payload.get("source", "ai"),
                set_now=from_edits,
                **({"replaces": replaces} if replaces else {}),
            )
        except NotOnDiskYet as exc:
            # "Not recorded" would be wrong a moment later, and saying it again would double it.
            memory = exc.memory
            warnings.append("The decision is kept in memory but is not on disk yet (%s). SYNAPSE tries again "
                            "by itself, also when Houdini closes. Don't record it again." % exc.__cause__)
        except Exception as exc:
            # A partial in-memory deposit is not a durable acknowledgement.
            return {"error": f"Decision persistence failed: {exc}", "recorded": False,
                    "scope": scope, "storage_dir": str(self._synapse.storage_dir)}

        on_disk = not warnings
        if memory.targets and HOU_AVAILABLE:
            from ..memory.store import _read_on_main
            from ..server.decided_nodes import mark
            try:
                _read_on_main(lambda: mark(hou, memory.targets), label="memory:decision_nodes")
            except Exception as exc:  # noqa: BLE001 -- the decision is saved
                logger.warning("The decision's nodes can't be followed through a rename: %s", exc)

        if scope == "scene" and HOU_AVAILABLE:
            from ..memory.store import _read_on_main
            from ..host.memory_lifecycle import remember_scene
            try:
                _read_on_main(lambda: remember_scene(hou, self._synapse), label="memory:scene_id")
            except Exception as exc:  # noqa: BLE001 -- the decision is saved
                logger.warning("This scene could not be named for its decisions: %s", exc)

        # Sync to markdown. The same words, saved again with their setting, are there already.
        mirror = payload.get("mirror", True) is not False
        if self._markdown_sync and mirror:
            try:
                self._markdown_sync.append_decision(memory)
            except Exception as exc:
                warnings.append(f"Readable decision mirror failed: {exc}")

        # Living Memory: dual-write to file-based scene memory
        try:
            from ..memory.scene_memory import write_decision, ensure_scene_structure
            if HOU_AVAILABLE and mirror:
                from ..memory.store import _read_on_main
                hip_path = _read_on_main(hou.hipFile.path, label="memory:decision_paths")
                # The host already resolved JOB vs local-project fallback.
                # Re-resolving raw JOB here can write the readable mirror to a
                # different project from the canonical record.
                job_path = str(self._synapse.storage_dir.parent)
                paths = ensure_scene_structure(hip_path, job_path)
                write_decision(paths["scene_dir"], {
                    "id": memory.id,
                    "name": decision,
                    "choice": decision,
                    "reasoning": reasoning,
                    "alternatives": alternatives,
                }, scope=scope, project_dir=paths["project_dir"])
        except Exception as e:
            logger.warning("Scene memory dual-write failed: %s", e)
            warnings.append(f"Scene/project readable mirror failed: {e}")

        self.invalidate_context_cache()
        result = {
            "id": memory.id,
            "summary": memory.summary,
            "recorded": True,
            "on_disk": on_disk,
            "scope": scope,
            "tier": memory.tier.value,
            "storage_dir": str(self._synapse.storage_dir),
        }
        # What a later change is compared with, so nobody is told of a guard that isn't there.
        result["guards"] = memory.targets
        if not memory.targets:
            result["guard_note"] = ("Only a note: it names no setting in this scene that SYNAPSE can compare a change with, "
                                    "so nothing is held because of it.")
            if guard is not None and guard.why:
                result["not_guarded"] = guard.why
                if guard.could_be and payload.get("source") == "user":
                    result["could_be"] = list(guard.could_be)       # the panel asks which one is meant
        # Read from the words, so the artist can hear them back and correct them.
        if memory.decided_by:
            result["decided_by"] = memory.decided_by
        old = self._synapse.store.get(memory.links[0].target_id) if memory.links else None
        if old is not None:
            result["replaces"] = {"id": old.id, "summary": old.summary, "date": _recall_date(old)}
        try:
            may = self._unsettled().get(memory.id)
        except Exception:  # noqa: BLE001 -- the decision is saved, and only the question is left out
            logger.warning("Could not look for what this decision leaves open", exc_info=True)
            may = None
        if may:
            result["may_replace"] = [{"id": d["id"], "decision": d["decision"]} for d in may if not d["newer"]]
            result["not_settled"] = ("The artist hasn't said whether this replaces an earlier decision. SYNAPSE asks. "
                                     "Until then, use neither value.")
        if warnings:
            result["warnings"] = warnings
        return result

    def _saved_already(self, targets, scope: str):
        """The standing decision for these very settings and values, or None. A model that says it again adds nothing,
        and must not make the artist choose between two of the same."""
        from ..memory.decision_links import clean_targets
        told = lambda found: sorted(repr(sorted(t.items())) for t in found)  # noqa: E731
        wanted = clean_targets(targets)
        if not wanted:
            return None
        try:
            return next((m for m in self._synapse.standing_decisions() if m.tier == _scope_tier(scope)
                         and told(m.targets or ()) == told(wanted)), None)
        except Exception:  # noqa: BLE001 -- the decision itself must still be saved
            logger.warning("Could not look for the same decision by the artist", exc_info=True)
            return None

    def _may_replace(self, decision: str, scope: str, tags: List[str], guard, targets=()) -> List[str]:
        """A tag for each standing decision that this one may replace, in words that code can't be sure of
        (prompts/decision_same.py)."""
        from ..memory.decision_links import MAY_REPLACE, WITHDRAWN, _decision_text, _numbers, _places
        from ..prompts.decision_same import Said, meant
        if WITHDRAWN in tags:
            return []
        try:
            new = list(guard.targets) if guard is not None else list(targets or ())
            here = _places(decision)
            older = [Said(m.id, _decision_text(m), tuple(m.targets or ())) for m in self._synapse.standing_decisions()
                     if not (scope == "project" and m.tier != MemoryTier.SHOW)
                     and here == _numbers(m)]
            found = meant(Said("", decision, tuple(new)), older, self._called_in_scene()) if older else []
            # What was left open with one of them belongs in the same question, or it would stand unasked beside the new one.
            unsettled = self._unsettled() if found else {}
            for i in found:
                found += [d["id"] for d in unsettled.get(i, ()) if d["id"] not in found]
        except Exception:  # noqa: BLE001 -- the decision itself must still be saved
            logger.warning("Could not look for decisions this one may replace", exc_info=True)
            return []
        return [MAY_REPLACE + i for i in found]

    def _open_from(self, replaced: List[str]) -> List[str]:
        """The same words saved again, now with a setting to guard: what the artist wasn't sure of, or wasn't
        asked yet, stays open."""
        from ..memory.decision_links import MAY_REPLACE
        return [MAY_REPLACE + d["id"] for i in replaced for d in self._unsettled().get(i, ())
                if not d["newer"] and d["id"] not in replaced]

    @staticmethod
    def _called_in_scene() -> set:
        """The words in the names of the scene's nodes."""
        if not HOU_AVAILABLE:
            return set()
        from ..memory.store import _read_on_main
        from ..panel.prompt_world import _nodes
        from ..prompts.decision_notes import _called
        return _read_on_main(lambda: {w for n in _nodes(hou)[0] for w in _called({"node": n.path()})[0]}, label="memory:node_names")

    def _open_words(self, among=None) -> str:
        """What isn't settled, for a model that is given saved decisions, or "". ``among``: ids of those it is given."""
        if among is not None and not among:
            return ""
        try:
            open_, now = self._unsettled(), {}
            if open_:
                from ..memory.decision_links import _decision_text
                now = {m.id: _decision_text(m) for m in self._synapse.standing_decisions()}
        except Exception:  # noqa: BLE001 -- the answer goes out, and says that this couldn't be told
            logger.warning("Could not look for what is left open", exc_info=True)
            return "It couldn't be read whether a later decision may replace one of these. Say so, and use none of their values for a change."
        pairs = ["\"%s\" may replace \"%s\"" % (now[i], d["decision"]) for i, others in open_.items() for d in others
                 if not d["newer"] and (among is None or i in among or d["id"] in among)]
        if not pairs:
            return ""
        return ("Not settled, the artist hasn't said which holds: %s. Give both and say that. Use neither value for a change until the artist says which."
                % "; ".join(pairs[:8]))

    def _unsettled(self) -> Dict[str, List[Dict]]:
        """For each standing decision that may replace another, or be replaced: the other ones, and whether they are newer."""
        from ..memory.decision_links import MAY_REPLACE, _decision_text, unsettled
        out: Dict[str, List[Dict]] = {}
        standing = self._synapse.standing_decisions()
        if not any(t.startswith(MAY_REPLACE) for m in standing for t in m.tags or ()):
            return out
        # With the replaced ones: a decision saved again to guard a setting is found through its first record.
        for newer, older in unsettled(self._synapse._decisions_in_reach()):
            out.setdefault(newer.id, []).append({"id": older.id, "decision": _decision_text(older), "newer": False})
            out.setdefault(older.id, []).append({"id": newer.id, "decision": _decision_text(newer), "newer": True})
        return out

    def handle_decision_settle(self, payload: Dict) -> Dict:
        """The artist said which older decisions the one with ``id`` replaces: those in ``replaces``, or none. It is saved
        once more with that answer. What it replaces stays in the record."""
        if not self._synapse:
            return {"error": "Memory not available", "recorded": False}
        from ..memory.decision_links import MAY_REPLACE, _decision_text
        from ..prompts.decision_same import value_for
        standing = {m.id: m for m in self._synapse.standing_decisions()}
        new, open_ = standing.get(payload.get("id")), self._unsettled().get(payload.get("id")) or []
        asked = [d["id"] for d in open_ if not d["newer"]]
        ended = [i for i in payload.get("replaces") or () if i in asked]
        if new is None or not asked or len(ended) != len(payload.get("replaces") or ()):
            return {"error": "One of these decisions no longer stands", "recorded": False}
        targets = list(new.targets or ()) or (value_for(_decision_text(new), _decision_text(standing[ended[0]]), standing[ended[0]].targets or ())
                                              if len(ended) == 1 else [])
        saved = self.handle_memory_decide({
            "decision": _decision_text(new), "reasoning": new.reasoning or "", "alternatives": list(new.alternatives or ()),
            "scope": "project" if new.tier == MemoryTier.SHOW else "scene", "replaces": [*ended, new.id],
            "source": "user" if ended else new.source,         # a yes to its words makes a model's decision the artist's own
            "tags": [t for t in new.tags or () if t != "ai_decision" and not t.startswith(MAY_REPLACE)],
            "targets": targets, "find_targets": False, "mirror": False, "settled": True})
        return {**saved, "ended": [_decision_text(standing[i]) for i in ended]}

    def handle_decision_setting(self, payload: Dict) -> Dict:
        """The artist said which setting the decision with ``id`` is about: ``targets``. It is saved once more, in the
        same words, with that setting to guard."""
        if not self._synapse:
            return {"error": "Memory not available", "recorded": False}
        from ..memory.decision_links import _decision_text
        from ..memory.store import _read_on_main
        old = next((m for m in self._synapse.standing_decisions() if m.id == payload.get("id")), None)
        if old is None:
            return {"error": "That decision no longer stands", "recorded": False}
        targets = list(payload.get("targets") or ())

        def there():
            nodes = [(hou.node(t["node"]), t["parm"]) for t in targets]
            return bool(nodes) and all(n is not None and n.parm(p) is not None for n, p in nodes)
        if not HOU_AVAILABLE or not _read_on_main(there, label="memory:decision_settings"):
            return {"error": "that setting isn't in the scene any more", "recorded": False}
        return self.handle_memory_decide({
            "decision": _decision_text(old), "reasoning": old.reasoning or "", "alternatives": list(old.alternatives or ()),
            "scope": "project" if old.tier == MemoryTier.SHOW else "scene", "replaces": old.id, "source": "user",
            "targets": targets, "find_targets": False, "mirror": False, "picked": True})

    def settings_said(self, decision: str, work: str = ""):
        """:meth:`_decided_settings`, unless the words are about something that this scene doesn't have, or say by how much."""
        from ..prompts.decision_same import about_another, by_amount, numbered
        # "A second rim, intensity 1.2" is no value for the rim that is there.
        guard = self._decided_settings(decision, work) if not about_another(decision) else None
        if guard is None:
            return None
        told = [*guard.targets, *(t for row in guard.could_be for t in row["targets"])]
        how_much = by_amount(decision)                      # "the key drops 2 stops": 2 isn't where it is then
        which = {n.rsplit(" ", 1)[1] for n in numbered(decision)}       # "key 2 stays at 3", and the scene has one key
        if any(isinstance(t.get("value"), (int, float)) and abs(t["value"]) in how_much for t in told) or (
                which and not all(any(n in t["node"].rsplit("/", 1)[-1] for n in which) for t in told)):
            return None
        return guard

    def _decided_settings(self, decision: str, work: str = ""):
        """The settings of the open scene that these words are about (server/decision_guard.py),
        or None without a scene to look in. The decision is saved either way."""
        if not HOU_AVAILABLE:
            return None
        from ..memory.store import _read_on_main
        from ..server.decision_guard import in_scene
        try:
            return _read_on_main(lambda: in_scene(hou, decision, work), label="memory:decision_settings")
        except Exception as exc:  # noqa: BLE001 -- the decision itself must still be saved
            logger.warning("The setting of a decision was not looked for: %s", exc)
            return None

    def handle_decisions_standing(self, payload: Dict) -> Dict:
        """What was decided for this scene and its project and still holds, newest first."""
        if not self._synapse:
            return {"decisions": [], "error": "Memory not available"}
        only, store = payload.get("only"), getattr(self._synapse, "store", None)
        found = {"storage_dir": str(self._synapse.storage_dir), "decisions": self._standing_rows(only)}
        if getattr(store, "is_degraded", False) is True:
            found["damaged"] = str(getattr(store, "degraded_reason", "") or "its file is damaged")
        if payload.get("about") is True:
            told = self._about(found["decisions"])
            for row in found["decisions"]:
                row["about"] = told.get(row["id"], "")
        return found

    def _standing_rows(self, only=None) -> List[Dict]:
        open_ = self._unsettled()
        return [{**self._decision_row(m), **({"unsettled": open_[m.id]} if m.id in open_ else {})}
                for m in self._synapse.standing_decisions() if only is None or m.id in only]

    def _about(self, rows: List[Dict]) -> Dict[str, str]:
        """Which setting each of these decisions is about, as a model is told it (server/decided_settings.py)."""
        if not any(d.get("typed") is True and not d.get("unsettled") for d in rows):
            return {}
        from ..memory.store import _read_on_main
        from ..server.decided_settings import about

        def unsaid(decision: str) -> bool:
            if not HOU_AVAILABLE:
                return False
            from ..server.decision_guard import in_scene
            guard = in_scene(hou, decision)
            return bool(guard.could_be) and not guard.targets
        try:
            return _read_on_main(lambda: about(hou if HOU_AVAILABLE else None, rows, unsaid), label="memory:decision_about")
        except Exception:  # noqa: BLE001 -- the decisions go out in their own words, and the guard still holds
            logger.warning("Which settings the decisions are about was not read", exc_info=True)
            return {}

    @staticmethod
    def _decision_row(m) -> Dict:
        from ..memory.decision_links import _decision_text
        return {"id": m.id, "decision": _decision_text(m), "reasoning": m.reasoning or "", "date": _recall_date(m),
                "decided_by": m.decided_by or "", "scope": "project" if m.tier == MemoryTier.SHOW else "scene",
                "guards": list(m.targets or ()), "typed": m.source == "user", "file": m.hip_file or ""}

    def handle_decided_settings(self, payload: Dict) -> Dict:
        """Every setting that a typed decision which still stands gives a value for, with how it is in the scene now
        (server/decided_settings.py). Reads only. ``things``: the names an order can say."""
        found = self.handle_decisions_standing({})
        if found.get("error") or found.get("damaged"):
            return {"rows": [], "things": [], "error": found.get("error") or found["damaged"]}
        if not HOU_AVAILABLE:
            return {"rows": [], "things": [], "error": "no scene is open"}
        from ..memory.decision_links import _doubted
        from ..server.decided_settings import read
        now = self._synapse.standing_decisions()
        by_id = {m.id: m for m in now}

        def doubted(row: Dict, node: str) -> bool:
            return bool(row.get("unsettled")) or _doubted(by_id[row["id"]], now, node)
        return read(hou, [d for d in found["decisions"] if d["id"] in by_id], doubted)

    def handle_decisions_came_along(self, payload: Dict) -> Dict:
        """The decisions that a scene copied for another shot brought along, the first time this is
        asked for it (host/memory_lifecycle.py), and the files they are from."""
        from ..host.memory_lifecycle import part_from_other_shots
        copies, files = part_from_other_shots()
        return {**self.handle_decisions_standing({"only": {m.id for m in copies}}), "from": files}

    def handle_decisions_merged_in(self, payload: Dict) -> Dict:
        """What was decided in a scene that File > Merge just brought in. Nothing is saved: ``records``
        goes back to :meth:`handle_decisions_take_in` when the artist wants them here."""
        from ..host.memory_lifecycle import merged_decisions
        records, files = merged_decisions()
        return {"decisions": [self._decision_row(m) for m in records], "from": files, "records": records}

    def handle_decisions_take_in(self, payload: Dict) -> Dict:
        from ..host.memory_lifecycle import take_in
        take_in(payload["records"])
        self.invalidate_context_cache()
        return {"recorded": True}

    def handle_decision_withdraw(self, payload: Dict) -> Dict:
        """Say that one saved decision no longer holds. It stays in the record, with the line that took it back."""
        if not self._synapse:
            return {"error": "Memory not available", "recorded": False}
        from ..memory.decision_links import WITHDRAWN
        old = next((d for d in self.handle_decisions_standing({})["decisions"] if d["id"] == payload.get("id")), None)
        if old is None:
            return {"error": "That decision no longer stands", "recorded": False}
        saved = self.handle_memory_decide({
            "decision": "No longer decided: %s" % old["decision"], "reasoning": str(payload.get("said") or ""),
            "scope": old["scope"], "tags": [WITHDRAWN], "source": "user", "replaces": old["id"], "find_targets": False})
        return {**saved, "withdrew": old}

    def handle_decision_check(self, payload: Dict) -> Dict:
        """The saved decisions that edits about to run would go against.

        ``payload``: {"edits": [{"op": "set_parm", "node", "parm", "value"} or
        {"op": "delete" | "bypass", "node"} or
        {"op": "rewire", "node", "input", "source"}]}. Reads only, never
        blocks an edit and never raises: with no answer it reports no conflict
        and says why under ``error``. With ``back`` it also gives ``kept``: the
        decisions whose values these edits bring back."""
        if not self._synapse:
            return {"conflicts": [], "error": "Memory not available"}
        try:
            edits = payload.get("edits")
            if HOU_AVAILABLE:
                from ..server.decided_nodes import resolve
                edits = resolve(hou, edits)
            if payload.get("back"):
                return {"conflicts": [], "kept": self._synapse.decisions_kept(edits)}
            found = self._synapse.decision_conflicts(edits)
            if payload.get("line") and HOU_AVAILABLE:
                found += self._notes_against(str(payload["line"]), edits, {row["id"] for row in found})
            found = self._with_unsettled(edits, found)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Decision check failed: %s", exc)
            return {"conflicts": [], "error": f"Decision check failed: {exc}"}
        for row in found:
            row["date"] = _stamp_date(row["date"])
        return {"conflicts": found}

    def _with_unsettled(self, edits: List[Dict], found: List[Dict]) -> List[Dict]:
        """While it isn't settled which of two decisions holds, a change of that setting is asked about whatever its
        value is, and both are named."""
        open_ = self._unsettled()
        if not open_:
            return found
        from ..memory.decision_links import _asked_value, _decision_text, _origin, _row
        from ..prompts import decision_notes
        from ..server.decision_guard import as_said
        for row in found:
            if row["id"] in open_:
                row["unsettled"] = open_[row["id"]]
        sets = [e for e in edits or () if isinstance(e, dict) and e.get("op") == "set_parm" and isinstance(e.get("node"), str)]
        said = as_said(hou, sets) if HOU_AVAILABLE else []
        named = {i for row in found for i in (row["id"], *(d["id"] for d in row.get("unsettled") or ()))}
        out = []
        for m in self._synapse.standing_decisions():
            if m.id not in open_ or m.id in named:
                continue
            row = next((_row(m, t, e, "set_parm", e["node"].rstrip("/")) for e in sets for t in m.targets or ()
                        if t.get("parm") and t["node"] in {e["node"].rstrip("/"), *(e.get("names") or ())}
                        and _asked_value(t["parm"], e) is not None), None)
            if row is None and not m.targets:
                # any value, far off both ways: is this the setting that its words give a value for?
                hit = next((e for e, told, others in said for far in (1e9, -1e9)
                            if decision_notes.breaks(_decision_text(m), {**told, "value": far, "now": None}, others)), None)
                row = hit and {"id": m.id, "decision": _decision_text(m), "reasoning": m.reasoning, "date": m.created_at,
                               "decided_by": m.decided_by, "op": "set_parm", **_origin(m), "node": hit["node"], "parm": hit.get("parm") or "",
                               "decided": None, "asked": hit.get("value"), "note": True}
            if row:
                named |= {m.id, *(d["id"] for d in open_[m.id])}
                out.append({**row, "unsettled": open_[m.id]})
        return found + out

    def _notes_against(self, line: str, edits: List[Dict], known: set) -> List[Dict]:
        """The decisions that guard no node and still give another value for what these edits set
        (prompts/decision_notes.py). ``line``: the order the edits are for."""
        from ..memory.decision_links import _decision_text, _origin, beside_exposure
        from ..prompts import decision_notes
        from ..server.decision_guard import as_said
        notes = [m for m in self._synapse.standing_decisions() if not m.targets and m.id not in known]
        if not notes:
            return []
        out, seen = [], set()

        def told_intensity(told, others):
            return any(decision_notes.gives(_decision_text(m), told, others) for m in notes)
        for edit, told, others in as_said(hou, edits):
            for m in notes:
                beside = False
                if m.id not in seen and beside_exposure(edit) and not told_intensity(told, others):
                    beside = decision_notes.gives(_decision_text(m), {**told, "parm": "exposure"}, others)
                if m.id not in seen and (beside or decision_notes.breaks(_decision_text(m), told, others)):
                    seen.add(m.id)
                    out.append({"id": m.id, "decision": _decision_text(m), "reasoning": m.reasoning, "date": m.created_at,
                                "decided_by": m.decided_by, "op": edit["op"], **_origin(m), "node": edit["node"], "parm": edit.get("parm") or "",
                                "decided": None, "asked": edit.get("value"), "note": True, **({"beside": edit["parm"], "was": edit.get("was")} if beside else {})})
        return out

    def handle_memory_context(self, payload: Dict) -> Dict:
        """Handle context request -- now includes file-based scene memory."""
        format_type = payload.get("format", "json")

        # Living Memory: merge file-based memory
        file_context = {}
        try:
            from ..memory.scene_memory import load_full_context, resolve_hip_dir
            if HOU_AVAILABLE:
                hip_path = hou.hipFile.path()
                # Match the writer's scene-dir resolution so unsaved scenes
                # load from the same claude/ dir they were written to.
                hip_dir = resolve_hip_dir(hip_path)
                job_path = hou.getenv("JOB", hip_dir)
                file_context = load_full_context(hip_dir, job_path)
        except Exception as e:
            logger.warning("Scene memory load failed: %s", e)

        if format_type == "markdown":
            md = self.get_context_markdown()
            if file_context.get("summary"):
                md += "\n\n" + file_context["summary"]
            open_ = self._open_words()
            return {"format": "markdown", "context": md + "\n\n" + open_ if open_ else md}
        else:
            base_context = self.get_connection_context()
            if file_context:
                base_context["scene_memory"] = file_context.get("summary", "")
                base_context["evolution_stage"] = file_context.get("scene", {}).get("evolution", "none")
            open_ = self._open_words()
            return {"format": "json", "context": {**base_context, **({"not_settled": open_} if open_ else {})}}

    def handle_memory_recall(self, payload: Dict) -> Dict:
        """
        Handle recall request - check if we've decided on something before.

        This is for questions like "Did we already decide on rim light color?"

        W3-KIND: recall now accepts an optional kind filter (``types`` / ``kinds``)
        and routes on type via the store's by_type index (never a full-store
        scan). With no kind given it defaults to DECISION -- the historical recall
        surface -- so existing callers are unchanged.

        Determinism (PRST/FIX-B1) is preserved inside SynapseMemory.recall: the
        by_type route is re-sorted id asc then fresher-first, so `matches[:5]`
        answers the SAME prompt with the SAME records after a prune or restart.

        Negative control: kinds supplied but none valid -> empty + ``invalid_kinds``,
        never a silent widening to the whole store.

        Payload shape: a match stays PROSE-ONLY -- exactly {id, summary, content,
        date}, no structural keys. This is a deliberate SEAM-C contract pinned by
        tests/test_prst_network_persistence.py::test_recall_returns_prose_not_a_network
        (recall hands back text that cannot rebuild a network). The typed per-kind
        fields (reasoning/alternatives/status) are already baked into a decision's
        ``content`` prose, and the structured view lives on synapse_search's
        ``fields`` key -- recall does not widen the contract.
        """
        from ..memory.kind_schema import resolve_kinds

        if not self._synapse:
            return {"error": "Memory not available", "found": False}

        try:
            tier = _scope_tier(payload.get("scope", "all"))
        except ValueError as exc:
            return {"error": str(exc), "found": False, "count": 0, "matches": []}

        query = payload.get("query", "")
        raw_types = payload.get("types") or payload.get("kinds") or []

        type_enums, invalid = resolve_kinds(raw_types)
        if raw_types and not type_enums:
            return {
                "query": query,
                "found": False,
                "count": 0,
                "matches": [],
                "error": f"no valid kind in {list(raw_types)}",
                "invalid_kinds": invalid,
            }

        # kinds=None -> DECISION default (back-compat). Routed on type inside recall.
        recalled = self._synapse.recall(query, kinds=type_enums or None, limit=5, tier=tier)

        # A model picks the scope, and it picks wrong: a live test
        # asked at scope project for a decision stored at scope scene and got
        # nothing (2026-11-28). The scope stays a strict filter (an artist who
        # names a scope gets that scope). An EMPTY scoped answer only checks
        # this scene's other tier and says so, without returning its records.
        elsewhere = None
        if not recalled and tier is not None:
            other = MemoryTier.SHOW if tier == MemoryTier.SHOT else MemoryTier.SHOT
            if self._synapse.recall(query, kinds=type_enums or None, limit=1, tier=other):
                elsewhere = "project" if other == MemoryTier.SHOW else "scene"

        # Prose-only match contract (SEAM-C): exactly {id, summary, content, date}.
        matches = [
            {
                "id": m.id,
                "summary": m.summary,
                "content": m.content,
                "date": _recall_date(m),
            }
            for m in recalled
        ]

        out = {
            "query": query,
            "found": len(matches) > 0,
            "count": len(matches),
            "matches": matches,  # recall() already caps at limit=5
        }
        if invalid:
            out["invalid_kinds"] = invalid
        if elsewhere:
            out["matches_at_other_scope"] = elsewhere
        if not matches:
            # After a missed recall a small local model wrote a confident,
            # false reason (2026-11-28). The miss now says what to do with it.
            out["answer_rule"] = (
                ("Nothing matches at scope %s, but a decision at scope %s does. "
                 "Call synapse_recall again with scope all before answering."
                 % (payload.get("scope"), elsewhere)) if elsewhere else
                # A miss is a search by words, so it can't say that nothing was
                # recorded: the record may use other words than the question.
                ("No stored decision matches the words of this question. Tell the "
                 "artist that you found no matching decision, and that it may be "
                 "saved under other words. Do not offer a reason of your own."))
            # Something may still have been written down about it. It goes under
            # its own key: found and matches speak for decisions only.
            notes = [] if raw_types or elsewhere else self._synapse.recall_notes(query, tier=tier)
            if notes:
                out["notes"] = [{"content": (m.content or "")[:400], "date": _recall_date(m)}
                                for m in notes]
                out["answer_rule"] = (
                    "No stored decision matches this question, but a note does. Tell the "
                    "artist what the note says and its date, and that it is a note, not a "
                    "recorded decision. Do not offer a reason of your own.")
            close = None if raw_types or elsewhere or notes else self._synapse.recall_close(query, tier=tier)
            if close is not None and close.rows:
                # Under its own key: found and matches are for decisions that answer every word.
                out["close_decisions"] = [
                    {"id": m.id, "content": m.content, "date": _recall_date(m),
                     **({"decided_by": m.decided_by} if m.decided_by else {})} for m in close.rows]
                out["answer_rule"] = (
                    "%sclose_decisions holds the saved decision%s nearest to it. If one is about what "
                    "the artist means, it is the answer: give the decision with its reason, in its "
                    "own words, and its date. If none is, tell the artist that you found no decision about "
                    "it, and name the nearest one. Do not say that nothing was decided, and do not "
                    "offer a reason of your own. Do not search again for this."
                    % ("No saved decision has the word%s %s. " % (
                        "s" if len(close.missing) > 1 else "", ", ".join("\"%s\"" % w for w in close.missing))
                       if close.missing else "No saved decision answers the search word for word. ",
                       "" if len(close.rows) == 1 else "s"))
            elif _recall_list_on() and not notes and not raw_types and not elsewhere:
                # Its own key again: a list of what exists is not a match.
                listed = self._synapse.decision_list(tier=tier)
                if listed:
                    out["possible_decisions"] = listed
                    out["answer_rule"] = (
                        "No stored decision matches the words of this question. "
                        "possible_decisions lists other saved decisions without their "
                        "reasons. If one is clearly about this question, call "
                        "synapse_recall again with that line's own words and answer from "
                        "what it returns. If none is, tell the artist that you found no "
                        "matching decision. Do not offer a reason of your own.")
        else:
            # After a hit a small local model went on to redo the decision it had
            # just read (it called the build tool again) and never answered
            # (light-by-role probe, 2026-12-05). A hit says to answer now.
            # The record is what was written down on its date. It outlives an
            # undo, so it is not a reading of the scene; and a decision can be
            # stored with no reason, which must not be filled in.
            # Only a Reasoning label with nothing after it says that: a record
            # with no label can carry its reason in its prose.
            # (the label store.decision() writes next, or the end; a reason
            # may itself open with bold text)
            no_reason = re.search(r"\*\*Reasoning:\*\*\s*(\*\*Alternatives Considered:\*\*|\Z)",
                                  matches[0]["content"] or "", re.IGNORECASE)
            out["answer_rule"] = (
                ("A decision is stored but no reason was recorded with it. Tell "
                 "the artist that; do not supply a reason of your own. "
                 if no_reason else
                 "Answer the artist now with the stored reason, in its own words. ")
                + "This is what was recorded on its date, not a check of the "
                "scene as it is now. "
                "Do not call another tool or change the scene for this question.")
            if recalled[0].decided_by:
                out["answer_rule"] += " It was decided by: %s." % recalled[0].decided_by
            others = [m for m in recalled[1:] if recall_replaces(recalled[0], m)]
            newest = (self._synapse.replacement_of(recalled[0])
                      if recalled[0].memory_type == MemoryType.DECISION else None)
            if newest is not None and newest not in others:
                out["answer_rule"] += (
                    " A later decision replaced the first match. It is dated %s: \"%s\". "
                    "Give that as the current one." % (_recall_date(newest), newest.summary))
            elif others:
                newer = [m for m in others if (m.created_at or "") > (recalled[0].created_at or "")]
                out["answer_rule"] += (
                    " The first match is an earlier decision. A later one on the same "
                    "subject is dated %s: say so." % _recall_date(newer[0]) if newer else
                    " An earlier decision on the same subject is dated %s. The first "
                    "match is the newest one: give that as the current one."
                    % _recall_date(others[0]))
        given = None if "possible_decisions" in out else {m["id"] for m in [*matches, *out.get("close_decisions", ())]}
        open_ = self._open_words(given)
        if open_:
            out["answer_rule"] += " " + open_
        if given:
            rows = self._standing_rows(given)
            told = self._about(rows)
            out["answer_rule"] += "".join(" \"%s\": %s" % (d["decision"], told[d["id"]]) for d in rows if told.get(d["id"]))
        return out


def _settings_of(from_edits, guard):
    """The edits a decision was made with, unless its words give a limit: "never above 6",
    said after 5 was set, doesn't mean 5."""
    found = list(guard.targets) if guard is not None else []
    if not from_edits:
        return found
    limits = {(t["node"], t.get("parm")) for t in found if "low" in t or "high" in t}
    return [t for t in found if (t["node"], t.get("parm")) in limits] + [
        t for t in from_edits if not (isinstance(t, dict) and (t.get("node"), t.get("parm")) in limits)]


def _recall_list_on() -> bool:
    """Whether a missed recall lists other decisions for the model to look
    through. Off unless ``SYNAPSE_RECALL_LIST`` is set: a list can also tempt a
    small model to pick a wrong one, which has not been tested on the seat."""
    return os.environ.get("SYNAPSE_RECALL_LIST", "").strip().lower() in ("1", "true", "yes", "on")


def _recall_date(memory) -> str:
    """The artist's calendar day of a record, so "yesterday" and the date in
    the answer agree in the evening too, when the UTC day has moved on."""
    return _stamp_date(memory.created_at or "")


def _stamp_date(created_at: str) -> str:
    day = local_day(created_at)
    return day.isoformat() if day else created_at.split("T")[0]


# =============================================================================
# GLOBAL INSTANCE
# =============================================================================

_bridge: Optional[SynapseBridge] = None


def get_bridge() -> SynapseBridge:
    """Get or create the global SynapseBridge instance."""
    global _bridge
    if _bridge is None:
        _bridge = SynapseBridge()
    return _bridge


def reset_bridge():
    """Reset the bridge (e.g., when project changes)."""
    global _bridge
    _bridge = None


# Backwards compatibility
NexusBridge = SynapseBridge
EngramBridge = SynapseBridge
