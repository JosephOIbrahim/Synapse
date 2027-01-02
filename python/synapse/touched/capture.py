"""The hooks around SYNAPSE's own edits.

``before``/``after`` go around a setting write, ``made`` after a node SYNAPSE made, and ``step`` for
everything SYNAPSE runs without saying what it changed. ``ran`` and ``failed`` are what the command
handler calls for the last two.

Nothing here may raise, change an edit's result or add an undo step. When something can't be
recorded the edit stands and it is counted as a step; a step that can't be logged waits in memory.
"""
from __future__ import annotations

import logging
import os
import time
import uuid
from contextlib import nullcontext
from typing import Any, Dict, Iterable, List, Optional

from ..core.farm_contract import FARM_CONTROL_COMMANDS
from ..core import request_scope, undo_record
from ..core.aliases import resolve_param_with_default
from ..core.protocol import normalize_command_type
from . import ledger, record

_log = logging.getLogger(__name__)

RUN = uuid.uuid4().hex          # session ids only mean something until another scene is opened
_watching = False
_trusted: tuple = ()          # (RUN, scene id) of a scene whose stamp is known to be its own
_homes: Dict[str, int] = {}     # change id -> session id of its node, for records from before the scene was opened
LATE = "the scene was opened before SYNAPSE started"
_unsure = LATE                  # why there are none
MOST_WAITING = 200
NO_FACTS = {"request": "", "words": "", "model": "", "by": ""}

#: Commands that never count as a step, and why. Read-only commands and farm controls never get
#: here (handlers.py drops them first). Anything not listed counts.
NOT_STEPPED = {
    **dict.fromkeys(("add_memory", "decide", "memory_write", "memory_query", "memory_status",
                     "project_setup", "sleep_pass"), "writes SYNAPSE's memory, not the scene"),
    **dict.fromkeys(("doctor", "hda_list", "query_prims", "propose_graph", "tops_diagnose"), "reads"),
    **dict.fromkeys(("tops_cook_node", "tops_batch_cook", "tops_cook_and_validate", "tops_generate_items",
                     "tops_cancel_cook", "tops_pause_cook", "tops_resume_cook", "tops_dirty_node",
                     "cops_batch_cook", "cops_temporal_analysis",
                     "cops_analyze_render"), "cooks or dirties; no setting is changed"),
    **dict.fromkeys(("render", "safe_render", "render_progressively", "render_sequence"),
                    "renders; what they set for the render is put back"),
    "layout_network": "moves nodes only",
    "write_report": "writes a file outside the scene",
    "undo": "history is refused to SYNAPSE",
    "redo": "history is refused to SYNAPSE",
    "batch_commands": "each of its steps is counted where it runs",
}

_waiting: List[tuple] = []      # (scene file or None, scene id or None, step body)


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def watch(hou: Any) -> None:
    """Notice when a scene is opened, saved or merged in, from when SYNAPSE's panel or server starts."""
    global _watching
    if _watching:
        return
    try:
        kinds = hou.hipFileEventType
        before: List[tuple] = []
        saving: List[tuple] = []

        def noticed(event, *_):
            global RUN
            try:
                if event in (kinds.AfterLoad, kinds.AfterClear):
                    RUN = uuid.uuid4().hex          # every node has a new session id
                    _homes.clear()
                    if not doubtful(hou):
                        _trust(hou)
                    _find_homes(hou)
                elif event == kinds.BeforeSave:
                    saving[:] = [(time.time(), _written(hou))]
                elif event == kinds.AfterSave:      # perhaps under another name
                    if _trusted == _this(hou):
                        _place(hou)
                    _saved(hou, *(saving.pop() if saving else (time.time(), None)))
                elif event == kinds.BeforeMerge:
                    before[:] = [(record.scene(hou), _carriers(hou))]
                elif event == kinds.AfterMerge:
                    _merged(hou, *(before.pop() if before else (None, {})))
            except Exception:  # noqa: BLE001 -- a scene event must never break
                _log.warning("touched: a scene event was not followed", exc_info=True)
        hou.hipFile.addEventCallback(noticed)
        _watching = True
        from . import wiring
        undo_record.watcher = lambda undos: wiring.around(hou) if undos is hou.undos else nullcontext()
        _find_homes(hou, late=True)
    except Exception:  # noqa: BLE001
        _log.debug("touched: opening a scene is not noticed", exc_info=True)


def run() -> str:
    """What a log line's session id goes with. "" when nobody would notice another scene being opened:
    the path decides then."""
    return RUN if _watching else ""


# -- which node a record is about, after the scene was closed -----------------------------------------
# A copy carries the same record, and once the file is opened again only paths are left. So each save that
# SYNAPSE sees logs the file's fingerprint and the records that sit on a copy. A file with that very
# fingerprint has every other record on the node it was made for. Any other file proves nothing.

def is_home(line: Dict[str, Any], node: Any) -> bool:
    """Whether this line of the log is about this very node."""
    if RUN and line.get("run") == RUN:
        return line.get("session") == node.sessionId()
    return home(line) == node.sessionId()


def home(line: Dict[str, Any]) -> Optional[int]:
    """The session id of the node that a line is about, or None when that isn't known."""
    return line.get("session") if RUN and line.get("run") == RUN else _homes.get(line.get("id") or "")


def not_home(line: Dict[str, Any]) -> str:
    """Why a node with this line's record isn't sure to be the one the line is about."""
    if home(line) is None and _unsure:
        return _unsure + ", so I can't tell whether this is that node or a copy"
    return "this is a copy of that node, or that node was collapsed into a subnet"


def _find_homes(hou: Any, late: bool = False) -> None:
    """``late``: SYNAPSE started after the scene was opened, so nodes may have been copied or renamed since."""
    global _unsure
    _homes.clear()
    _unsure = LATE
    here, file = record.scene(hou), _file(hou)
    if not here or not file or late and hou.hipFile.hasUnsavedChanges():
        return
    _unsure = "this file was saved without SYNAPSE running, or it is an autosave"
    was = ledger.lines(here["id"], "saved")
    print_ = ledger.fingerprint(file) if was else ""
    was = [line for line in was if print_ and line.get("print") == print_]
    if not was:
        return
    _unsure = ""
    copies = {tuple(pair) for line in was for pair in line.get("copies") or ()}
    for session, node in _carriers(hou).items():
        path = node.path()
        _homes.update({change["id"]: session for change in record.load(node)["changes"] if (path, change["id"]) not in copies})


def _written(hou: Any) -> Optional[tuple]:
    try:
        stat = os.stat(hou.hipFile.path())
        return hou.hipFile.path(), stat.st_mtime_ns, stat.st_size
    except OSError:
        return None


def _saved(hou: Any, began: float, was: Optional[tuple]) -> None:
    """Log what was just saved. A file that didn't change isn't what was saved: an autosave goes elsewhere."""
    here, file, is_ = record.scene(hou), _file(hou), _written(hou)
    known = {line.get("id"): line for line in ledger.lines(here["id"], "change")} if here else {}
    if not known or not file or is_ is None or is_ == was:
        return
    if (was is None or was[0] != is_[0]) and is_[1] < (began - 2) * 1e9:    # another name, and an older file
        return
    copies = []
    for node in _carriers(hou).values():
        copies += [(node.path(), change["id"]) for change in record.load(node)["changes"]
                   if change["id"] in known and not is_home(known[change["id"]], node)]
    ledger.write(here["id"], "saved", print=ledger.fingerprint(file), copies=copies, when=now())


# -- which scene this is ----------------------------------------------------------------------------

def _carriers(hou: Any) -> Dict[int, Any]:
    """The nodes that carry a record, by session id."""
    return {node.sessionId(): node for node in hou.node("/").allSubChildren(True, True) if node.userData(record.KEY) is not None}


def _merged(hou: Any, was: Optional[dict], had: Dict[int, Any]) -> None:
    """A merge puts the other scene's root user data, so its stamp too, in place of this scene's (measured in
    22.0.508). This scene gets its own back. What came in from another version of this same scene carries the
    same id, so its records get one of their own: they are about the other file."""
    if not was and not record.scene(hou):
        return
    here = record.merged(hou, was, now())
    other = record.new_id()
    with hou.undos.disabler():
        for session, node in _carriers(hou).items():
            if session not in had:
                record.renamed_scene(node, here["id"], other)
    _trust(hou)


def _this(hou: Any) -> tuple:
    here = record.scene(hou)
    return (RUN, here["id"]) if here else ()


def _trust(hou: Any) -> None:
    global _trusted
    _trusted = _this(hou)


def _file(hou: Any) -> str:
    """The scene file, or "" when it was never saved: every new scene has the same name."""
    return "" if hou.hipFile.isNewFile() else hou.hipFile.path()


def _place(hou: Any) -> None:
    here, file = record.scene(hou), _file(hou)
    if here and file:
        ledger.place(file, here["id"], here["logs"].get(ledger.extent(here["id"])[0], 0))


def doubtful(hou: Any) -> bool:
    """The scene's stamp isn't the one SYNAPSE last left in this file, or is further on. Either another scene was
    merged in while SYNAPSE wasn't there to notice, or this file was saved over then. Records under it prove
    nothing here. A stamp that is behind is a scene that was closed without saving."""
    here = record.scene(hou)
    if not here or _trusted == _this(hou):
        return False
    last, count = ledger.placed(_file(hou))
    return bool(last) and (last != here["id"] or here["logs"].get(ledger.extent(last)[0], 0) > count)


def _stamp(hou: Any) -> Dict[str, Any]:
    here = record.merged(hou, None, now()) if doubtful(hou) else record.stamp(hou, now())
    _trust(hou)
    return here


# -- who asked ------------------------------------------------------------------------------------

def _who() -> Dict[str, str]:
    """The request this edit came from. Its token came with the call, so another client that edits
    during the panel's turn is not credited to it."""
    scope = request_scope.asker()
    if scope is None:
        return dict(NO_FACTS)
    return {"request": "%s:%d" % (RUN, scope.id), "words": scope.words, "model": scope.model, "by": scope.by}


# -- settings -------------------------------------------------------------------------------------

def before(parms, hou: Any, mode: str = "", menu: Any = None) -> Optional[dict]:
    """What is typed in each setting about to be written. ``menu``: a setting flipped on the way.
    With ``write_source`` it is the source that is written."""
    try:
        from ..server.parm_authored import reference_source
        token: Dict[str, Any] = {"parms": [], "unread": []}
        for parm in [*parms, *([menu] if menu is not None else [])]:
            if mode == "write_source":
                parm = reference_source(parm) or parm
            if any(parm == p for p, _ in token["parms"]):
                continue
            try:
                token["parms"].append((parm, record.typed(parm, hou)))
            except Exception:  # noqa: BLE001 -- the write goes on; this setting is not itemised
                _log.debug("touched: a setting could not be read", exc_info=True)
                token["unread"].append(parm)
        return token
    except Exception:  # noqa: BLE001
        _log.warning("touched: an edit will not be itemised", exc_info=True)
        return {"parms": [], "unread": [None]}


def after(token: Optional[dict], tool: str, hou: Any) -> None:
    """Record what changed, one record a node. Read back from the setting, not from the request."""
    if token is None:
        return
    try:
        lost: List[str] = [_path_of(p) for p in token["unread"]]
        changed: Dict[str, tuple] = {}
        for parm, old in token["parms"]:
            try:
                new = record.typed(parm, hou)
                node = parm.node()
                _, settings, same = changed.setdefault(node.path(), (node, {}, {}))
                if record.fingerprint(new) != record.fingerprint(old):
                    settings[parm.name()] = (old, new)
                else:
                    same[parm.name()] = new
            except Exception:  # noqa: BLE001
                _log.debug("touched: a setting could not be read back", exc_info=True)
                lost.append(_path_of(parm))
        if changed:
            together = record.new_id() if len(changed) > 1 else ""
            for path, (node, settings, same) in changed.items():
                if not settings:
                    continue                # nothing happened: a record would be a step in the artist's undo list
                if not _record(node, settings, False, tool, hou, same, together):
                    lost.append(path)
        if lost:
            step(tool, [p for p in lost if p], hou)
    except Exception:  # noqa: BLE001
        _log.warning("touched: an edit was not itemised", exc_info=True)
        step(tool, [], hou)


def _path_of(parm) -> str:
    try:
        return parm.node().path()
    except Exception:  # noqa: BLE001
        _log.debug("touched: a setting's node has no path", exc_info=True)
        return ""


# -- nodes ----------------------------------------------------------------------------------------

def made(node: Any, tool: str, hou: Any, together: str = "") -> None:
    """SYNAPSE made this node: record the settings that aren't at their default. ``together``: see _record."""
    try:
        path = node.path()
        settings, unread = {}, False
        for parm in node.parms():
            try:
                if not parm.isAtDefault():
                    settings[parm.name()] = (None, record.typed(parm, hou))
            except Exception:  # noqa: BLE001
                _log.debug("touched: a setting of a new node could not be read", exc_info=True)
                unread = True
        if not _record(node, settings, True, tool, hou, together=together) or unread:
            step(tool, [path], hou)
    except Exception:  # noqa: BLE001
        _log.warning("touched: a new node was not itemised", exc_info=True)
        step(tool, [], hou)


def built(home: Any, tool: str, hou: Any, also: Iterable = ()) -> None:
    """SYNAPSE built this setup without a tool call: a record for ``home`` and every node in it. Call it
    inside the build's undo step. ``also``: paths outside it that the build touched."""
    also, together = list(also), record.new_id()
    try:
        for node in (home, *home.allSubChildren(recurse_in_locked_nodes=False)):
            made(node, tool, hou, together)
    except Exception:  # noqa: BLE001 -- the setup stands; it is counted
        _log.warning("touched: a setup was not itemised", exc_info=True)
        also.insert(0, home.path())
    if also:
        step(tool, also, hou)


def _in_asset(node) -> bool:
    """Inside an asset open for editing, so what is written here is saved into the asset. A node
    in the editable network of a locked asset is saved with the scene."""
    above = node.parent()
    for _ in range(64):  # deeper than any network, and a stand-in whose parents never end must not hang an edit
        if above is None:
            break
        if above.type().definition() is not None and not above.isLockedHDA():
            return True
        above = above.parent()
    return False


def _record(node, settings, was_made, tool, hou, same=(), together="") -> bool:
    """Log line first, node second. False when the edit has to be counted as a step instead.
    ``together``: what one step on several nodes shares when no request came with it, so "your last
    change" is all of it."""
    try:
        if _in_asset(node):
            return False
        watch(hou)
        scene = _stamp(hou)
        _flush(hou, scene["id"])
        who = _who()
        change = {"id": record.new_id(), "scene": scene["id"], "when": now(), "tool": tool,
                  "by": who["by"], "made": was_made,
                  "set": {name: [None if old is None else record.shown(old), record.shown(new)]
                          for name, (old, new) in settings.items()}}
        if same:
            change["same"] = sorted(same)
        ledger.write(scene["id"], "change", id=change["id"], record=record.digest(change), when=change["when"], path=node.path(),
                     session=node.sessionId(), run=run(),
                     states={name: {"old": old, "new": new} for name, (old, new) in settings.items()},
                     request=who["request"] or together, words=who["words"], model=who["model"], **({"same": same} if same else {}))
        tally(hou, scene["id"])
        record.add(node, change)
        return True
    except Exception:  # noqa: BLE001
        _log.warning("touched: a change was not recorded", exc_info=True)
        return False


# -- steps ----------------------------------------------------------------------------------------

def step(tool: str, paths: Iterable, hou: Any, busy: bool = False) -> None:
    """SYNAPSE ran something and didn't itemise it. ``busy``: Houdini's main thread didn't answer,
    so don't wait for it again."""
    try:
        paths = [p for p in dict.fromkeys(map(request_scope.normalize_path, paths)) if p]
        body = {"tool": tool, "paths": paths, "when": now(), "run": run(),
                "request": _who()["request"]}
        if not (busy or hou is None):
            try:
                _on_main(lambda: _log_step(hou, body))
                return
            except Exception:  # noqa: BLE001 -- kept for the next chance
                _log.debug("touched: a step waits to be logged", exc_info=True)
        _wait(None, None, body)
    except Exception:  # noqa: BLE001
        _log.warning("touched: a step was lost", exc_info=True)


def _on_main(fn, label="touched:step"):
    from ..server.main_thread import run_on_main
    return run_on_main(fn, timeout=2.0, record_stall=False, record_wait=False, label=label)


def _log_step(hou, body) -> None:
    file = scene = None
    try:
        file = hou.hipFile.path()
        scene = record.scene(hou)
        # A scene that isn't changed yet may be left that way: stamping it would be the change.
        if doubtful(hou) or scene is None and hou.hipFile.hasUnsavedChanges():
            scene = _stamp(hou)
        if scene is not None:
            _flush(hou, scene["id"])
            ledger.write(scene["id"], "step", **body)
            tally(hou, scene["id"])
            return
    except Exception:  # noqa: BLE001
        _log.warning("touched: a step could not be logged", exc_info=True)
    _wait(file, scene and scene["id"], body)


def tally(hou, scene: str) -> None:
    """The scene keeps how far this computer's log went, so a log that was lost, cut or put back from
    a backup, and one on another computer, show. Kept out of Undo, like the scene's id."""
    try:
        record.tally(hou, *ledger.extent(scene))
        _place(hou)
    except Exception:  # noqa: BLE001
        _log.debug("touched: the scene doesn't know how far the log went", exc_info=True)


def _wait(file, scene, body) -> None:
    _waiting.append((file, scene, body))
    del _waiting[:-MOST_WAITING]


def _here(entry, file, scene) -> bool:
    return entry[1] == scene if entry[1] else entry[0] in (None, file)


def _flush(hou, scene: str) -> None:
    """Log the steps that waited for this scene. Never raises: what stays, waits on."""
    try:
        file = hou.hipFile.path() if _waiting else None
        for entry in [e for e in _waiting if _here(e, file, scene)]:
            ledger.write(scene, "step", **entry[2])
            _waiting.remove(entry)
    except Exception:  # noqa: BLE001
        _log.debug("touched: steps still wait to be logged", exc_info=True)


def unlogged(hou: Any, but: tuple = ()) -> int:
    """Steps in the open scene that are only in memory: add these to the log's count. ``but``: tools that don't count."""
    try:
        scene = record.scene(hou)
        file = hou.hipFile.path()
        return sum(1 for e in _waiting if e[2].get("tool") not in but and _here(e, file, scene and scene["id"]))
    except Exception:  # noqa: BLE001
        _log.debug("touched: the scene could not be read, so every waiting step counts", exc_info=True)
        return len(_waiting)


# -- what the command handler calls ---------------------------------------------------------------

def around(command: str, payload: Any):
    """Around a command: what it makes, wires and switches is seen (wiring.py). Nothing is, around one that leaves the
    scene alone."""
    try:
        from ..server import handlers  # it imports this module
        from . import wiring
        command = normalize_command_type(command)
        if handlers.HOU_AVAILABLE and command not in handlers._READ_ONLY_COMMANDS and command not in FARM_CONTROL_COMMANDS \
                and (command not in NOT_STEPPED or command == "batch_commands"):
            return wiring.around(handlers.hou)
    except Exception:  # noqa: BLE001
        _log.warning("touched: a command's wires were not followed", exc_info=True)
    return nullcontext()


def note(command: str, payload: Any, result: Any = None, error: Optional[BaseException] = None,
         unknown: bool = False) -> None:
    """Tell the change record what ran. A command that only reads is never looked at, so it waits
    for nothing. ``unknown``: it may or may not have changed the scene. Never raises."""
    try:
        from ..server import handlers  # it imports this module
        from ..server.main_thread import MainThreadTimeout
        command = normalize_command_type(command)
        if not handlers.HOU_AVAILABLE or command in handlers._READ_ONLY_COMMANDS or command in FARM_CONTROL_COMMANDS:
            return
        if command == "render" and isinstance(payload, dict) and payload.get("poll"):
            return
        if error is None and not unknown:
            ran(command, payload, result, handlers.hou)
            return
        if getattr(error, "nothing_written", False) and not unknown:
            return
        failed(command, payload, handlers.hou,
               unknown=unknown or handlers._uncertain_batch_error(command, error),
               busy=isinstance(error, MainThreadTimeout))
    except Exception:  # noqa: BLE001
        _log.warning("touched: a command was not counted", exc_info=True)

def ran(command: str, payload: Any, result: Any, hou: Any) -> None:
    """A command that may change the scene came back."""
    try:
        command = normalize_command_type(command)
        payload = payload if isinstance(payload, dict) else {}
        result = result if isinstance(result, dict) else {}
        if command in NOT_STEPPED or result.get("dry_run") or _left_alone(command, payload, result):
            return
        from ..mcp._tool_registry import TOOL_DEFS
        tool = next((d[0] for d in TOOL_DEFS if d[1] == command), "")
        new = request_scope.created_paths_from_result(tool, result)
        step(command, [*_named(payload), *new], hou)
        if new and command != "create_node":
            _on_main(lambda: _made_afterwards(new, command, hou))
    except Exception:  # noqa: BLE001
        _log.warning("touched: %s was not recorded", command, exc_info=True)


def failed(command: str, payload: Any, hou: Any, unknown: bool, busy: bool = False) -> None:
    """A command raised, and most don't say how far they came, so it counts. The ones that itemise
    their own writes count only when it isn't known whether they wrote (``unknown``)."""
    try:
        command = normalize_command_type(command)
        # A batch that timed out: its step in flight can't say for itself.
        payload = payload if isinstance(payload, dict) else {}
        if command in NOT_STEPPED and not (unknown and command == "batch_commands"):
            return
        if unknown or not _left_alone(command, payload, {}):
            step(command, _named(payload), hou, busy=busy)
    except Exception:  # noqa: BLE001
        _log.warning("touched: a failed %s was not recorded", command, exc_info=True)


def _named(payload) -> list:
    return [payload.get(k) for k in ("node", "parent", "source", "target", "node_path", "parent_path")]


def _left_alone(command, payload, result) -> bool:
    """The calls that are itemised where they write, or that only read this time."""
    if command == "set_parm":
        return payload.get("flags") is None
    if command == "create_node":
        return not payload.get("contents")
    if command == "render_settings":
        return not (resolve_param_with_default(payload, "settings", {}) or payload.get("advanced_karma"))
    if command in ("manage_variant_set", "manage_collection"):
        return resolve_param_with_default(payload, "action", "list") == "list"
    if command == "sim_cache":      # estimate, status, stop and a refusal write nothing
        return result.get("state") != "running" or payload.get("action") != "run"
    if command == "autonomous_render":
        return bool(payload.get("task_id"))
    return False


def _made_afterwards(paths, tool, hou) -> None:
    with hou.undos.disabler():          # the tool's undo step is closed; this must not add one
        for path in paths:
            node = hou.node(path)
            if node is not None:
                made(node, tool, hou)
