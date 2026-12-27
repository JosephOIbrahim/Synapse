"""Main-thread scene binding for the existing process memory authority.

This module owns context and a HIP callback, never a second store registry.
Only immutable memory records travel on Save As; outboxes and permissions stay
at their original addresses. The old store is retained on disk.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sys
import threading
import uuid

_LOG = logging.getLogger(__name__)
_callback = None
_callback_hou = None
_loading = False
_unsaved_base = None
_MAX_RECORDS = 2000
_MAX_BYTES = 8 * 1024 * 1024
#: User data on /obj that names a scene whatever its file is called. A random id, nothing else.
SCENE_ID_KEY = "synapse_scene_id"
_SCENE_ID = re.compile(r"[0-9a-f]{32}")
#: "_v003" in a file or folder name, and the number Houdini gives a backup.
_VERSION = re.compile(r"(?:^|[._\- ]+)v\d+[a-z]?(?=$|[._\- ])|_bak\d*$", re.I)
_saving = False         # between Houdini's BeforeSave and AfterSave, when the scene can get another name
_id_in_file = None      # the id that the open file was last loaded or saved with
_merging = None         # (the open scene's id, its decided nodes) while another file is merged in
_merged = []            # (scene id, {path there: path here}) of what came in, until it is asked about


@dataclass(frozen=True)
class MemoryBinding:
    hip_path: str
    scene_dir: Path
    project_dir: Path
    unsaved: bool
    project_source: str


def _key(path):
    return os.path.normcase(str(Path(path).resolve()))


def unsaved_sessions_dir():
    """``$HOUDINI_TEMP_DIR/untitled/sessions``: where each launch session of an unsaved scene is made."""
    from synapse.memory import store as module
    return Path(module._safe_unsaved_base()) / "sessions"


def existing_unsaved_base():
    """This launch's session folder if one has been created, else None. Never creates one.

    The read-only twin of ``ensure_unsaved_base``, for observers (the doctor and the write-plane
    probe) that report on the EXISTING session and must not mint one to get an answer. A base
    left over from another temp root is not this launch's session: it reads as None here, the
    case ``ensure_unsaved_base`` replaces, and it is left as found.
    """
    base = _unsaved_base
    if base is None:
        return None
    from synapse.memory import store as module
    base = Path(base)
    return base if base.is_relative_to(Path(module._safe_unsaved_base())) else None


def ensure_unsaved_base():
    """The launch session's folder for an unsaved scene, created lazily (BP12 items 1 and 18).

    ``$HOUDINI_TEMP_DIR/untitled/sessions/<id>``. Both the store and the ``claude/`` notes of an
    untitled scene live here, so they travel together. A base left over from another temp root
    (tests) is replaced rather than reused.
    """
    global _unsaved_base
    existing = existing_unsaved_base()
    if existing is not None:
        return existing
    _unsaved_base = unsaved_sessions_dir() / uuid.uuid4().hex
    return Path(_unsaved_base)


def current_binding(hou_module=None):
    """Read host context on main; choose an existing containing JOB or HIP."""
    from synapse.memory import store as module
    hou = hou_module if hou_module is not None else module.hou
    hip_path = str(hou.hipFile.path())
    unsaved = module.hip_is_unsaved(hip_path, hou)
    if unsaved:
        # Each untitled session gets its own store, as File > New already did
        # (BP12 item 1, 2026-09-29). The launch session used the shared untitled
        # root, so every launch inherited every earlier one's records and each
        # first save carried all of them into its project. A base left over
        # from another temp root (tests) is replaced rather than reused.
        base = ensure_unsaved_base().resolve()
        # Houdini gives every unsaved scene the same path. This one is the session's own,
        # so two scenes first saved into one project don't share what was decided.
        return MemoryBinding(str(base / "untitled.hip"), base, base, True, "unsaved")
    scene = Path(hip_path).resolve().parent
    raw = hou.getenv("JOB", "") if callable(getattr(hou, "getenv", None)) else ""
    # Embedded as well as whole-component tokens must not become disk paths.
    candidate = module._expand_and_validate(raw) if isinstance(raw, str) and raw.strip() else None
    source = "hip_directory"
    if candidate is not None and not re.search(r"\$[\w{]|%[^%]+%", str(candidate)):
        candidate = candidate.resolve()
        hfs = hou.getenv("HFS", "") if callable(getattr(hou, "getenv", None)) else ""
        install = Path(hfs).resolve() if isinstance(hfs, str) and hfs else None
        in_install = install is not None and candidate.is_relative_to(install)
        if (candidate.is_dir() and candidate != Path(candidate.anchor)
                and scene.is_relative_to(candidate) and not in_install):
            if not os.access(candidate, os.W_OK):
                raise RuntimeError(f"Configured project memory directory is not writable: {candidate}")
            return MemoryBinding(hip_path, scene, candidate, False, "job")
    return MemoryBinding(hip_path, scene, scene, False, source)


def _project_of(owner):
    """The project a memory owner serves, for failure reports.

    ``SynapseMemory`` knows its ``project_path``; anything else falls back to the
    directory the ``.synapse`` store lives in. Called only while recording a
    failure, so a missing attribute must read as unknown and never raise.
    """
    project = getattr(owner, "project_path", None)
    if project:
        return str(project)
    storage = getattr(owner, "storage_dir", None)
    if storage:
        path = Path(storage)
        return str(path.parent if path.name == ".synapse" else path)
    return None


def _record_pending_failure(owner, error, *, cause, hip_path, old_project, new_project):
    """Record a failed Save As / load transition on the owner that still serves.

    R-031: before this reader existed the failure was written to
    ``_memory_binding_error`` and nothing read it — the artist saved, believed
    memory followed, and it did not.
    """
    if owner is None:
        return
    try:
        owner._memory_binding_error = str(error)
        owner._memory_pending_cause = cause
        owner._memory_pending_hip = hip_path
        owner._memory_pending_old_project = old_project
        owner._memory_pending_new_project = new_project
    except Exception:  # noqa: BLE001 -- recording must never mask the real failure
        _LOG.debug("Could not record the failed memory binding", exc_info=True)


def _clear_pending_failure(owner):
    if owner is None:
        return
    owner._memory_binding_error = None
    owner._memory_pending_cause = None
    owner._memory_pending_hip = None
    owner._memory_pending_old_project = None
    owner._memory_pending_new_project = None


def pending_binding_report(owner=None):
    """The last failed memory rebind recorded on ``owner``, or ``None``.

    A PURE attribute read — no ``hou``, no store, no lock — so
    ``synapse_memory_status`` and ``synapse_health`` can call it from any thread
    and a broken store can never make the failure report itself fail. ``owner``
    defaults to the live process owner.

    Shape::

        {"status": "failed", "error": ..., "cause": "save"|"load"|"clear",
         "hip_path": ..., "old_project": ..., "new_project": ...,
         "recovery": ...}

    ``None`` means no failed carry is pending; a failed carry stays visible
    until the next ``ensure_current_memory`` retries it to success.
    """
    if owner is None:
        from synapse.memory import store as module
        owner = getattr(module, "_global_synapse", None)
    if owner is None:
        return None
    try:
        error = getattr(owner, "_memory_binding_error", None)
        if not error:
            return None
        return {
            "status": "failed",
            "error": str(error),
            "cause": getattr(owner, "_memory_pending_cause", None),
            "hip_path": getattr(owner, "_memory_pending_hip", None),
            "old_project": getattr(owner, "_memory_pending_old_project", None),
            "new_project": getattr(owner, "_memory_pending_new_project", None),
            "recovery": ("the next memory call retries this carry; a failure "
                         "reports the same reason"),
        }
    except Exception:  # noqa: BLE001 -- a status reader must never raise
        _LOG.debug("memory binding status could not be read", exc_info=True)
        return None


def _on_main(fn):
    from synapse.memory import store as module
    return module._read_on_main(fn, label="memory:lifecycle")


def _require_main():
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("Memory lifecycle requires the host main thread")


def register_owner(owner):
    """Called after host initialization; repeated panel opens add no callback."""
    global _callback, _callback_hou, _id_in_file
    from synapse.memory import store as module
    if getattr(owner, "_memory_binding", None) is None or not module.HOU_AVAILABLE:
        return
    hou = module.hou
    if _callback is not None and _callback_hou is hou:
        return
    if _callback is not None and _callback_hou is not None:
        _callback_hou.hipFile.removeEventCallback(_callback)
    _callback = _handle_event
    hou.hipFile.addEventCallback(_callback)
    _callback_hou = hou
    _id_in_file = _id_or_none(hou)      # only a saved decision puts one in the scene, and none came before this


def _handle_event(event):
    global _loading, _unsaved_base, _saving, _id_in_file
    from synapse.memory import store as module
    events = module.hou.hipFileEventType
    cause = None
    quit_event = getattr(events, "BeforeQuit", None)
    if quit_event is not None and event == quit_event:
        # Houdini is closing: a slow quit must not read as a frozen main thread.
        from synapse.server.freeze_chain import note_host_quitting
        note_host_quitting()
        return
    if event in [getattr(events, name, None) for name in ("BeforeSave", "BeforeMerge", "AfterMerge")]:
        try:
            if event == getattr(events, "BeforeSave", None):
                _saving = True
                _put_back_scene_id(module.hou, module._global_synapse)
                _new_id_for_a_new_shot(module.hou, module._global_synapse)
            else:
                _follow_merge(module.hou, before=event == getattr(events, "BeforeMerge", None))
        except Exception as exc:  # noqa: BLE001 -- saving and merging go on
            _LOG.warning("This scene's id was not looked after: %s", exc)
        return
    if event in (events.BeforeLoad, getattr(events, "BeforeClear", None)):
        _saving = False         # a save that failed never says so, and the next scene is not its copy
    if event == events.BeforeLoad:
        _loading = True
    elif event == events.AfterLoad:
        _loading = False
        cause = "load"
    elif event == events.AfterSave:
        cause = "save"
    elif event == events.AfterClear and not _loading:
        # New File must not inherit an old session from the shared untitled root.
        _unsaved_base = unsaved_sessions_dir() / uuid.uuid4().hex
        cause = "clear"
    if cause in ("load", "clear"):
        _merged.clear()
    if cause is not None:
        _id_in_file = _id_or_none(module.hou)
        try:
            ensure_current_memory(cause=cause)
        except Exception as exc:
            owner = module._global_synapse
            # ensure_current_memory records the transition with BOTH projects;
            # only a raise before binding resolution (e.g. current_binding on an
            # unwritable JOB) arrives here unrecorded. Same message => already
            # recorded, so do not overwrite the better record with a worse one.
            if str(getattr(owner, "_memory_binding_error", None) or "") != str(exc):
                _record_pending_failure(
                    owner, exc, cause=cause,
                    hip_path=str(module.hou.hipFile.path()),
                    old_project=_project_of(owner),
                    new_project=None,
                )
            _LOG.error("Memory %s binding failed; memory requests must retry or report unavailable: %s", cause, exc)
        finally:
            _saving = False


def _validate_jsonl(owner):
    """Legacy permissive reads must not authorize a lossy source rewrite."""
    from synapse.memory import store as module
    if not isinstance(owner.store, module.MemoryStore):
        return
    path = owner.store.memory_file
    if not path.exists():
        return
    if path.stat().st_size > _MAX_BYTES:
        raise RuntimeError("JSONL source exceeds the bounded migration read budget")
    crypto = module._get_crypto()
    seen = {}
    try:
        with path.open(encoding="utf-8") as stream:
            for number, raw in enumerate(stream, 1):
                line = raw.strip()
                if not line:
                    continue
                if crypto:
                    line = crypto.decrypt_line(line)
                data = json.loads(line)
                required = ("id", "created_at", "content", "memory_type")
                if (not isinstance(data, dict)
                        or any(not isinstance(data.get(key), str) for key in required)
                        or not data["id"] or not data["created_at"]):
                    raise ValueError(f"incomplete record on line {number}")
                # Validate enum/field decoding without inventing missing identity.
                module.Memory.from_dict(data)
                canonical = json.dumps(data, sort_keys=True)
                previous = seen.get(data["id"])
                if previous is not None and previous != canonical:
                    raise ValueError(f"conflicting duplicate identity on line {number}")
                seen[data["id"]] = canonical
    except Exception as exc:
        raise RuntimeError(f"Cannot migrate or rewrite incomplete JSONL source {path}: {exc}") from exc


def _require_carry_budget(records):
    """Bound the records one migration moves between stores, never a store's size."""
    if (len(records) > _MAX_RECORDS
            or sum(len(m.to_json().encode("utf-8")) for m in records) > _MAX_BYTES):
        raise RuntimeError("Memory migration exceeds the bounded record/byte budget")


def _repair_duplicate_identities(backend):
    """Converge duplicate identities through the live store, in-product (R-033).

    ``python -m synapse.memory.primary_repair`` is the offline tool: it must
    refuse while a host owns the snapshot, because a live ``save()`` rewrites
    the file whole. The store that owns the handle can run the same repair rule
    from inside the process, under the lock every write takes, so the
    save-a-scene transition heals instead of staying broken until a
    maintenance window. Returns the repair report when rows were converged,
    else ``None`` (the caller keeps its existing refusal).
    """
    repair = getattr(backend, "repair_duplicate_identities", None)
    if not callable(repair):
        return None
    try:
        report = repair(apply=True)
    except Exception as exc:  # noqa: BLE001 -- no repair is a refusal, never a crash here
        _LOG.error("In-product duplicate-identity repair failed: %s", exc)
        return None
    if not report.get("applied"):
        _LOG.error(
            "In-product duplicate-identity repair did not apply (%s)",
            report.get("refusals") or "no rows removed",
        )
        return None
    _LOG.warning(
        "In-product duplicate-identity repair converged ids=%s dropped=%d "
        "remaining=%s persistence=%s",
        report.get("duplicate_ids"), len(report.get("dropped") or []),
        report.get("remaining_duplicate_ids") or "none",
        report.get("persistence"),
    )
    return report


def _records(owner):
    backend = owner.store
    strict = getattr(backend, "_iter_memories", None)
    if callable(strict):
        backend._require_durable()
        records = strict(strict=True)
    else:
        _validate_jsonl(owner)
        records = backend.all()
        if getattr(backend, "_degraded_load", False):
            raise RuntimeError("Cannot migrate a degraded memory store")
    # No size refusal here (H-5, 2026-10-04). This read also serves destination
    # dedupe, post-rebind verification and adoption, so refusing a store for
    # its size made any store past the bound impossible to bind, load or adopt
    # into ever again -- and the refusal came after the read, so it bounded
    # nothing. The budget belongs to what is CARRIED: see _require_carry_budget.
    ids = [m.id for m in records]
    if len(ids) != len(set(ids)):
        # R-033: heal through the store that owns these rows before refusing.
        # The offline repair tool cannot run here (a live host owns the
        # snapshot); the store's own repair can, under the lock every write
        # takes, and the re-read below proves it actually converged.
        if _repair_duplicate_identities(backend) is not None and callable(strict):
            records = strict(strict=True)
            ids = [m.id for m in records]
    if len(ids) != len(set(ids)):
        raise RuntimeError("Source memory has duplicate identities")
    return records


def _persist(owner):
    backend = owner.store
    if hasattr(backend, "_require_durable"):
        backend.save(require_durable=True)
    else:
        _validate_jsonl(owner)
        backend.flush()
        backend.save()


def _release(owner):
    closer = getattr(owner.store, "close", None)
    if callable(closer):
        closer()
    else:
        try:
            _validate_jsonl(owner)
        except Exception:
            owner.store._flusher_running = False
            raise
        owner.store._shutdown_flush()
        owner.store.save()
        owner.store.retire()


def _drop(owner):
    """Let go of a store that never became the project's memory. The first error is the
    one to report, so a second refusal here is only logged."""
    try:
        _release(owner)
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("The unused memory copy was not closed cleanly: %s", exc)
        if hasattr(owner.store, "retire"):
            owner.store.retire()


def _never_installed(module, owner) -> bool:
    """Moneta isn't on this machine, so every project here is kept in the plain store, the first
    one too. A Moneta that is here and failed is still refused."""
    fell_back = module.backend_fallback() or {}
    return (str(fell_back.get("reason") or "").startswith(module.NOT_IMPORTABLE)
            and fell_back.get("storage_dir") == str(owner.storage_dir)
            and not (Path(owner.storage_dir) / ".moneta").exists())     # its records would seem to be gone


def _open(base):
    from synapse.memory import store as module
    owner = module.SynapseMemory(project_path=str(base))
    requested = os.environ.get("SYNAPSE_MEMORY_BACKEND", "jsonl").strip().lower()
    if requested == "moneta" and not hasattr(owner.store, "_require_durable") and not _never_installed(module, owner):
        _release(owner)
        raise RuntimeError("Project memory replacement did not open the requested Moneta backend")
    return owner


def _copy_records(destination, records):
    existing = {m.id: m.to_json() for m in _records(destination)}
    for record in records:
        if record.id in existing and existing[record.id] != record.to_json():
            raise RuntimeError(f"Destination has conflicting memory identity: {record.id}")
    absent = [record for record in records if record.id not in existing]
    many = getattr(destination.store, "add_durable_many_if_absent", None)
    if callable(many):
        # One checkpoint for the whole carry (BP12 item 1). Checkpointing per
        # record froze Houdini for minutes on the first save of an untitled
        # scene. The verified reopen in rebind_owner still guards publication.
        if absent:
            many(absent)
    else:
        for record in absent:
            add = getattr(destination.store, "add_durable_if_absent", destination.store.add)
            add(record)
    _persist(destination)
    actual = {m.id: m.to_json() for m in _records(destination)}
    if any(actual.get(record.id) != record.to_json() for record in records):
        raise RuntimeError("Migrated memory readback differs")


def _read_lineage(owner):
    """``scene_lineage.json`` as (hip -> inherited hips, scene id -> hips that carry it)."""
    path = Path(owner.storage_dir) / "scene_lineage.json"
    if not path.exists():
        return {}, {}
    if path.stat().st_size > 1024 * 1024:
        raise RuntimeError("Scene memory lineage exceeds the read budget")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or value.get("schema") != 1 or not isinstance(value.get("scenes"), dict):
        raise RuntimeError("Invalid scene memory lineage")
    ids = value.get("ids", {})
    if not isinstance(ids, dict) or any(not _SCENE_ID.fullmatch(key) for key in ids):
        raise RuntimeError("Invalid scene memory lineage identities")
    for table in (value["scenes"], ids):
        for key, hips in table.items():
            if not isinstance(key, str) or not isinstance(hips, list) or any(not isinstance(p, str) for p in hips):
                raise RuntimeError("Invalid scene memory lineage entry")
    return value["scenes"], ids


def _lineage(owner):
    return _read_lineage(owner)[0]


def _write_lineage(owner, scenes, ids):
    from synapse.cognitive.tools.write_report import write_report
    for table in (scenes, ids):
        if len(table) > 4096 or any(len(hips) > 256 for hips in table.values()):
            raise RuntimeError("Scene memory lineage exceeds the supported bound")
    value = {"schema": 1, "scenes": scenes}
    if ids:
        value["ids"] = ids
    serialized = json.dumps(value, sort_keys=True)
    if len(serialized.encode("utf-8")) > 1024 * 1024:
        raise RuntimeError("Scene memory lineage exceeds the byte budget")
    write_report("scene_lineage.json", serialized,
                 base_dir=str(owner.storage_dir), backups=1)


def _locked_lineage(owner):
    from synapse.core.file_lock import locked
    return locked(os.path.join(str(owner.storage_dir), "scene_lineage.json"))


def scene_hip_paths(owner, hip_path=None):
    """Provenance paths inherited by this HIP across Save As, also after restart."""
    binding = getattr(owner, "_memory_binding", None)
    hip = hip_path or (binding.hip_path if binding else "")
    if not hip:
        return set()
    key = _key(hip)
    return {_key(p) for p in _lineage(owner).get(key, [])} | {key}


def _save_lineage(owner, hip_path, sources):
    with _locked_lineage(owner):
        _add_lineage(owner, hip_path, sources)


def _add_lineage(owner, hip_path, sources):
    scenes, ids = _lineage(owner), _read_lineage(owner)[1]
    key = _key(hip_path)
    updated = sorted({_key(p) for p in sources} | {_key(p) for p in scenes.get(key, [])} | {key})
    if scenes.get(key) == updated:
        return
    scenes[key] = updated
    _write_lineage(owner, scenes, ids)


def _scene_id(hou):
    """The id this scene carries, or None. Reading user data cooks nothing."""
    value = hou.node("/obj").userData(SCENE_ID_KEY)
    return value if isinstance(value, str) and _SCENE_ID.fullmatch(value) else None


def _id_or_none(hou):
    try:
        return _scene_id(hou)
    except Exception as exc:  # noqa: BLE001 -- a scene without a readable id is one without an id
        _LOG.warning("This scene's id was not read: %s", str(exc))     # the error itself would keep the panel alive in a log
        return None


def id_is_in_file(hou):
    """Whether the file on disk carries this scene's id, so that a copy made outside SYNAPSE is known by it."""
    scene_id = _id_or_none(hou)
    return scene_id is not None and scene_id == _id_in_file


def _put_scene_id(hou, value):
    """Set the id on /obj, or take it off. Adds no undo step."""
    from synapse.server.main_thread import quiet_history
    with quiet_history(hou):
        if value is None:
            hou.node("/obj").destroyUserData(SCENE_ID_KEY)
        else:
            hou.node("/obj").setUserData(SCENE_ID_KEY, value)


def _register_scene(owner, hip_path, scene_id, *, unknown):
    """List a saved HIP under its scene id. One that is new to the id, with no lineage
    of its own (copied, moved, or saved without SYNAPSE), first inherits what the listed
    HIPs see. ``unknown`` also starts the list for an id this store has not met.
    True when something was inherited."""
    key = _key(hip_path)
    ids = _read_lineage(owner)[1]
    if key in ids.get(scene_id, []) or not (unknown or scene_id in ids):
        return False
    with _locked_lineage(owner):
        scenes, ids = _read_lineage(owner)
        listed = ids.get(scene_id, [])
        if key in listed:
            return False
        inherits = bool(listed) and key not in scenes
        if inherits:
            scenes[key] = sorted({_key(p) for hip in listed
                                  for p in [hip, *scenes.get(_key(hip), [])]} | {key})
        ids[scene_id] = listed + [key]
        _write_lineage(owner, scenes, ids)
    return inherits


def _follow_scene(owner, binding, cause):
    """Match a newly bound HIP with the scene it carries. Never blocks the binding."""
    if cause == "clear" or binding.unsaved:
        return False
    if cause not in ("load", "save") and getattr(owner, "_memory_identity_hip", None) == binding.hip_path:
        return False
    owner._memory_identity_hip = binding.hip_path
    try:
        from synapse.memory import store as module
        scene_id = _scene_id(module.hou)
        return bool(scene_id) and _register_scene(
            owner, binding.hip_path, scene_id, unknown=cause == "save")
    except Exception as exc:  # noqa: BLE001 -- the scene binds with or without its id
        _LOG.warning("This scene's saved decisions could not be matched by its id: %s", exc)
        return False


def remember_scene(hou, owner):
    """Name this scene, so its decisions are found if the file is copied or renamed.

    Called on the main thread once a scene decision is saved. Writes the id on /obj
    if there is none (no undo step) and lists a saved HIP under it; an untitled
    scene is listed by its first save. Returns the id, or None. Never raises."""
    from synapse.memory import store as module
    scene_id = None
    try:
        _require_main()
        scene_id = _scene_id(hou)
        if scene_id is None:
            fresh = uuid.uuid4().hex
            _put_scene_id(hou, fresh)
            scene_id = fresh
        hip_path = str(hou.hipFile.path())
        if not module.hip_is_unsaved(hip_path, hou):
            _register_scene(owner, hip_path, scene_id, unknown=True)
    except Exception as exc:  # noqa: BLE001 -- the decision is saved
        _LOG.warning("The decision will not be found if this scene file is copied or renamed: %s", exc)
    return scene_id


# -- a scene that began as a copy of another shot's ----------------------------------------------

def _without_version(path):
    folder, name = os.path.split(str(path).replace("\\", "/").lower())
    parts = [p for p in (_VERSION.sub("", part) for part in folder.split("/")) if p]
    if parts[-1:] == ["backup"]:
        parts.pop()
    return parts, _VERSION.sub("", os.path.splitext(name)[0])


def same_shot(first, second):
    """Whether two scene files are surely versions of one: the same folder and name but for the
    version. sh010.hip and sh020.hip can be two shots, and so can scene.hip and scene_closeup.hip."""
    return _without_version(first) == _without_version(second)


def _other_shots(hips, hip_path):
    # An untitled scene became this one with its first save.
    return {p for p in hips if not same_shot(p, _key(hip_path)) and os.path.basename(p) != "untitled.hip"}


#: On a decision that was copied in from another shot's file.
FROM_ANOTHER_SHOT = "from_another_shot"


def from_other_shots(owner):
    """The files of other shots whose decisions this scene sees until they are copied in, as ``_key`` has them."""
    binding = getattr(owner, "_memory_binding", None)
    return _other_shots(scene_hip_paths(owner), binding.hip_path) if binding is not None and not binding.unsaved else set()


def may_have_decisions(hou):
    """False when this scene carries no id and nothing has opened its memory yet."""
    from synapse.memory import store as module
    return hou is not None and (module._global_synapse is not None or _scene_id(hou) is not None)


def part_from_other_shots():
    """Make the decisions that came along with a copied file this scene's own, once.

    A scene sees what was decided in the files it came from. That is right for a version. For a
    new shot it would also bring in whatever the old shot decides later, and taking one back here
    would take it back there. So what stands today is copied, and the tie is cut. The old shot's
    records stay as they are. Returns ``(copies, the files they are from)``."""
    owner = ensure_current_memory()

    def part():
        binding = getattr(owner, "_memory_binding", None)
        if binding is None or binding.unsaved:
            return [], []
        others = _other_shots(scene_hip_paths(owner), binding.hip_path)
        if not others:
            return [], []
        from synapse.memory.models import Memory, MemoryTier
        came = [m for m in owner.standing_decisions()
                if m.tier == MemoryTier.SHOT and m.hip_file and _key(m.hip_file) in others]
        copies = [Memory.from_dict({**m.to_dict(), "id": "mem_" + uuid.uuid4().hex[:12],
                                    "tags": sorted({*m.tags, FROM_ANOTHER_SHOT}),
                                    "hip_file": binding.hip_path, "links": []}) for m in came]
        if copies:
            _copy_records(owner, copies)
        with _locked_lineage(owner):
            scenes, ids = _read_lineage(owner)
            key = _key(binding.hip_path)
            scenes[key] = sorted({key, *scenes.get(key, [])} - others)
            _write_lineage(owner, scenes, ids)
        _refresh_bridge(owner)
        return copies, sorted({m.hip_file for m in came})
    return _on_main(part)


def _follow_merge(hou, *, before):
    """A merge puts the other scene's user data on /obj, so its id over this scene's (measured in
    22.0.508). This scene gets its own back, and the nodes that came in lose the note that ties
    them to a decision. What was decided about them waits in ``_merged`` for a question."""
    global _merging
    from synapse.server import decided_nodes
    if before:
        _merging = (_scene_id(hou), None)
        _merging = (_merging[0], set(decided_nodes.marked(hou)))
        return
    if _merging is None:
        return
    (own, there), _merging = _merging, None
    came = _scene_id(hou)
    if came != own:
        _put_scene_id(hou, own)
    moved = decided_nodes.release(hou, there) if there is not None else {}
    if came is not None and came != own:
        _merged.append((came, moved))


def merged_decisions():
    """What was decided in the scenes merged in since this was last asked, for this scene: records
    that are not saved yet, with the paths their nodes have here. Only what this project's memory
    knows. A setting whose node didn't come in is left out."""
    owner = ensure_current_memory()

    def read():
        from synapse.memory.decision_links import standing
        from synapse.memory.models import Memory, MemoryTier, MemoryType
        came, _merged[:] = list(_merged), []
        binding, ids, out, files = getattr(owner, "_memory_binding", None), _read_lineage(owner)[1], [], set()
        for scene_id, moved in came if binding is not None else ():
            hips = set().union(*[scene_hip_paths(owner, hip) for hip in ids.get(scene_id, [])]) - scene_hip_paths(owner)
            there = standing(m for m in owner.store.get_by_type(MemoryType.DECISION)
                             if m.tier == MemoryTier.SHOT and m.hip_file and _key(m.hip_file) in hips)
            for m in there:
                targets = [{**t, "node": moved[t["node"]],
                            **({"value": moved[t["value"]]} if t.get("value") in moved and str(t.get("parm")).startswith("input ") else {})}
                           for t in m.targets or () if t.get("node") in moved]
                out.append(Memory.from_dict({**m.to_dict(), "id": "mem_" + uuid.uuid4().hex[:12], "links": [],
                                             "tags": sorted({*m.tags, FROM_ANOTHER_SHOT}),
                                             "hip_file": binding.hip_path, "targets": targets}))
                files.add(m.hip_file)
        return out, sorted(files)
    return _on_main(read)


def take_in(records):
    """Save what ``merged_decisions`` offered. The scene can be another one by now: then nothing is."""
    owner = ensure_current_memory()

    def save():
        from synapse.memory import store as module
        from synapse.server import decided_nodes
        if any(m.hip_file != owner._memory_binding.hip_path for m in records):
            raise RuntimeError("another scene is open now")
        _copy_records(owner, records)
        remember_scene(module.hou, owner)
        decided_nodes.mark(module.hou, [t for m in records for t in m.targets or ()])
        _refresh_bridge(owner)
    _on_main(save)


def _put_back_scene_id(hou, owner):
    """A decision puts the id in the open scene. Opened again without a save, the file has none, though
    its path is listed: it gets the same id again when it is saved. Opening a file never changes it."""
    binding = getattr(owner, "_memory_binding", None)
    if binding is None or binding.unsaved or _scene_id(hou) is not None:
        return
    key = _key(binding.hip_path)
    known = [scene_id for scene_id, hips in _read_lineage(owner)[1].items() if key in hips]
    if len(known) == 1:
        _put_scene_id(hou, known[0])


def _new_id_for_a_new_shot(hou, owner):
    """A copy made for another shot carries the first shot's id, so a copy of that one would bring
    in the decisions of both. It gets an id of its own when it is saved: opening a file never changes it."""
    binding = getattr(owner, "_memory_binding", None)
    scene_id = _scene_id(hou)
    if binding is None or binding.unsaved or scene_id is None:
        return
    scenes, ids = _read_lineage(owner)
    others = _other_shots(ids.get(scene_id, []), binding.hip_path)
    own = scenes.get(_key(binding.hip_path))
    if others and own is not None and not others & set(own):
        _put_scene_id(hou, uuid.uuid4().hex)


def _refresh_bridge(owner):
    tracker = sys.modules.get("synapse.session.tracker")
    bridge = getattr(tracker, "_bridge", None)
    if bridge is not None:
        from synapse.memory.markdown import MarkdownSync
        bridge._synapse = owner
        bridge._markdown_sync = MarkdownSync(owner.storage_dir)
        bridge.invalidate_context_cache()


def rebind_owner(project_path, *, records=None, binding=None, inherited_hips=None):
    """Verified destination reopen before publishing; no directory-tree copy."""
    _require_main()
    from synapse.memory import store as module
    target = Path(project_path).resolve()
    if target.is_file() or target.suffix.lower() in {".hip", ".hiplc", ".hipnc"}:
        target = target.parent
    with module._GLOBAL_LOCK:
        old = module._global_synapse
        if old is None:
            raise RuntimeError("The host has not initialized memory")
        if _key(target / ".synapse") == _key(old.storage_dir):
            return {"status": "UNCHANGED", "storage_dir": str(old.storage_dir)}
        carried = list(records or [])
        _require_carry_budget(carried)
        _persist(old)
        replacement = _open(target)
        try:
            _copy_records(replacement, carried)
            if binding is not None and inherited_hips:
                _save_lineage(replacement, binding.hip_path, inherited_hips)
            # Verification must read persisted bytes, not just the deposit cache.
            _release(replacement)
            replacement = _open(target)
            verified = {m.id: m.to_json() for m in _records(replacement)}
            if any(verified.get(m.id) != m.to_json() for m in carried):
                raise RuntimeError("Reopened migrated memory differs")
            _release(old)
        except Exception:
            _drop(replacement)
            raise
        if binding is not None:
            replacement._memory_binding = binding
        module._global_synapse = replacement
        _refresh_bridge(replacement)
        return {"status": "REBOUND", "source": str(old.storage_dir),
                "storage_dir": str(replacement.storage_dir),
                "carried_records": len(carried), "verified_records": len(verified),
                "snapshot_copied": False,
                "records_sha256": hashlib.sha256(json.dumps(
                    {m.id: m.to_json() for m in carried}, sort_keys=True).encode()).hexdigest()}


def _adopt_scene_store(owner, binding):
    """Only this saved scene's legacy directory, never a cross-scene scan."""
    from synapse.memory import store as module
    source = binding.scene_dir / ".synapse"
    if binding.unsaved or _key(source) == _key(owner.storage_dir) or not source.is_dir():
        return
    adopted = getattr(owner, "_memory_adopted", set())
    if _key(source) in adopted:
        return
    if not (source / ".moneta" / "snapshot.json").exists() and not (source / "memory.jsonl").exists():
        return
    # A temporary, main-thread source reader has one different storage URI.
    # JSONL-only legacy sources must not be accidentally opened as empty Moneta.
    if not (source / ".moneta" / "snapshot.json").exists():
        from types import SimpleNamespace
        legacy = SimpleNamespace(storage_dir=source,
            store=module.MemoryStore(source, background_load=False))
    else:
        if not hasattr(owner.store, "_require_durable"):
            raise RuntimeError("This legacy scene uses Moneta; select Moneta to adopt its canonical records")
        legacy = _open(binding.scene_dir)
    try:
        records = _records(legacy)
        _require_carry_budget(records)
        _copy_records(owner, records)
    finally:
        _release(legacy)
    owner._memory_adopted = adopted | {_key(source)}


def ensure_current_memory(*, cause=None):
    """Host request entry point. Call inside main-thread handler dispatch."""
    def sync():
        _require_main()
        from synapse.memory import store as module
        owner = module.get_synapse_memory()
        if not module.HOU_AVAILABLE:
            return owner
        binding = current_binding()
        previous = getattr(owner, "_memory_binding", None)
        effective_cause = cause
        if (effective_cause is None
                and getattr(owner, "_memory_pending_hip", None) == binding.hip_path):
            effective_cause = getattr(owner, "_memory_pending_cause", None)
        if effective_cause is None and _saving and previous is not None and previous.hip_path != binding.hip_path:
            # Somebody asked before this module heard AfterSave: the panel counts the decisions there. Without
            # the cause, the scene would be bound under its new name and what it came from would be forgotten.
            effective_cause = "save"
        inherited = set()
        records = []
        source_project = _project_of(owner)
        try:
            if effective_cause == "save" and previous is not None:
                inherited = scene_hip_paths(owner, previous.hip_path)
                if previous.unsaved:
                    records = _records(owner)
                elif _key(previous.project_dir) != _key(binding.project_dir):
                    from synapse.memory.models import MemoryTier
                    records = [m for m in _records(owner)
                               if m.tier != MemoryTier.SHOW and m.hip_file and _key(m.hip_file) in inherited]
            if _key(owner.storage_dir) != _key(binding.project_dir / ".synapse"):
                rebind_owner(binding.project_dir, records=records, binding=binding, inherited_hips=inherited)
                owner = module._global_synapse
            elif effective_cause == "save":
                _persist(owner)
                if inherited:
                    _save_lineage(owner, binding.hip_path, inherited)
            owner._memory_binding = binding
            _adopt_scene_store(owner, binding)
        except Exception as exc:
            # R-031: a failed rebind must outlive this frame. The rebind did not
            # publish, so the owner still serving is the OLD one; record the
            # failure there, naming both sides of the move, and let status and
            # health report it. The next memory call retries via the pending
            # cause/hip (above) and either succeeds or fails with this reason.
            _record_pending_failure(
                module._global_synapse or owner, exc,
                cause=effective_cause,
                hip_path=binding.hip_path,
                old_project=source_project,
                new_project=str(binding.project_dir),
            )
            raise
        _clear_pending_failure(owner)
        register_owner(owner)
        inherited_by_id = _follow_scene(owner, binding, effective_cause)
        if inherited_by_id or previous != binding:
            _refresh_bridge(owner)
        return owner
    return _on_main(sync)
