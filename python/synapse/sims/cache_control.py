"""Cache one File Cache SOP by prompt: estimate, start, watch, stop, automatic or manual.

The API for a code-driven prompt router. No model is involved, and every function returns
a dict that always holds:

* ``says``  -- the reply in plain words, ready to show;
* ``ok``    -- False when the request could not be carried out;
* ``state`` -- one of ``estimated``, ``needs_yes``, ``running``, ``complete``, ``failed``,
  ``stopped``, ``lost``, ``refused``, ``none``, ``manual``, ``auto``, ``idle``.

Who starts a write:

* :func:`start` writes only with ``confirmed=True``. Without it, it returns the question
  (``state: needs_yes``). Pass ``confirmed=True`` only for the artist's own yes to that
  question, never for anything a model said.
* A yes covers what was asked. If the target, the frames or the number of files to replace
  changed since the question, or files would be replaced and no question was asked, the
  question comes back instead.
* :func:`run_automatic` writes without a question, and only on a node the artist set to
  automatic. It never replaces a file, and it asks when the size is unknown or large.
  Every node is manual until :func:`set_mode` says otherwise.

Nothing calls :func:`run_automatic` on a timer or a scene event. The model's tool
(``synapse_sim_cache`` run) calls it; a router may call it once after a request.

The mode is a spare parameter on the node (``synapse_cache_mode``), so it is saved with
the scene and shown on the node's SYNAPSE tab. Jobs are kept for this Houdini session.

Call everything on Houdini's main thread. ``hou`` is imported when needed; tests pass
``hou_module``.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from . import cache_job as J

logger = logging.getLogger(__name__)

MODE_PARM = "synapse_cache_mode"
MODES = ("manual", "auto")
MODE_LABELS = ("Manual", "Automatic")
AUTO_MAX_BYTES = 20 * 10 ** 9           # automatic asks above this

_JOBS: Dict[str, J.CacheJob] = {}       # node path -> its latest job
_ASKED: Dict[str, tuple] = {}           # node path -> signature of the question on screen


def _hou(hou_module=None):
    if hou_module is not None:
        return hou_module
    import hou
    return hou


def _reply(state: str, says: str, *, ok: bool = True, **more) -> Dict[str, Any]:
    out = {"ok": ok, "state": state, "says": says}
    out.update({k: v for k, v in more.items() if v is not None})
    return out


def _refused(says: str, node_path=None) -> Dict[str, Any]:
    return _reply("refused", says, ok=False, node=node_path)


def _node(node_path, hou):
    node = hou.node(node_path.strip()) if isinstance(node_path, str) and node_path.strip() else None
    if node is None:
        raise J.CacheRefusal(f"I can't find a node at {node_path}." if node_path
                             else "Which File Cache node?")
    if not J.is_file_cache(node):
        raise J.CacheRefusal(f"{node.path()} is a {node.type().name()} node. I can only cache "
                             f"File Cache SOPs (version 2.0 or later).")
    return node


def _mode(node) -> str:
    """``auto`` only when the node's own parameter says exactly that."""
    parm = node.parm(MODE_PARM)
    try:
        return "auto" if parm is not None and parm.evalAsString() == "auto" else "manual"
    except Exception:  # noqa: BLE001 -- an unreadable setting is not a yes
        logger.warning("cache mode on %s is unreadable; manual", node.path(), exc_info=True)
        return "manual"


def _facts(p: J.Plan) -> Dict[str, Any]:
    return {"node": p.node_path, "frames": len(p.frames), "first": p.frames[0],
            "last": p.frames[-1], "folder": p.shown_folder, "version": p.version,
            "bytes": p.bytes, "overwrites": p.overwrites}


def _describe(p: J.Plan) -> str:
    n = len(p.frames)
    if n == 1:
        what = f"frame {p.frames[0]}"
    else:
        what = f"frames {p.frames[0]} to {p.frames[-1]} ({n} files)"
    size = (f"About {J.human_bytes(p.bytes)}, going by {p.bytes_basis}." if p.bytes
            else "I can't tell the size before it runs.")
    if p.overwrites:
        files = "file" if p.overwrites == 1 else "files"
        old = f"This can replace {p.overwrites} cache {files} already there."
    else:
        old = "No existing files are replaced."
    return f"It writes {what} to {p.shown_folder}. {size} {old}"


def _question(p: J.Plan) -> Dict[str, Any]:
    _ASKED[p.node_path] = p.signature()
    return _reply("needs_yes", f"Cache {p.node_path}? {_describe(p)} Start it?", **_facts(p))


def _running(path: str) -> Optional[J.CacheJob]:
    job = _JOBS.get(path)
    return job if job is not None and job.poll() == "running" else None


def _job_reply(job: J.CacheJob) -> Dict[str, Any]:
    state, done, total, where = job.poll(), job.written(), job.expected, job.plan.shown_folder
    count = f"{done} of {total} frames"
    job.told = job.told or state != "running"
    says = {
        "running": f"{job.node_path} is caching: {count} written to {where}.",
        "complete": f"{job.node_path} is cached: {count} in {where}. "
                    f"Turn on Load from Disk on the node to play it back.",
        "stopped": f"Stopped caching {job.node_path}. {count} were written and stay in {where}.",
    }.get(state, f"Caching {job.node_path} did not finish: {count} written to {where}. {job.error}")
    if state == "running" and job.stopping:
        says = f"Stopping the cache on {job.node_path}. {count} are written and stay in {where}."
    return _reply(state, says, ok=state in ("running", "complete", "stopped"),
                  node=job.node_path, frames_written=done, frames=total, folder=where,
                  version=job.plan.version)


def _begin(node, p: J.Plan, hou) -> Dict[str, Any]:
    _ASKED.pop(p.node_path, None)
    job = J.CacheJob(node, p, hou)
    job.start()
    _JOBS[p.node_path] = job
    return _reply("running", f"Caching {p.node_path} in the background. {_describe(p)} "
                             f"Ask how it is going, or tell me to stop it.", **_facts(p))


# ------------------------------------------------------------------ the API


def estimate(node_path: str, *, hou_module=None) -> Dict[str, Any]:
    """Say what caching this node would write. Changes nothing and cooks nothing."""
    hou = _hou(hou_module)
    try:
        node = _node(node_path, hou)
        p = J.plan(node, hou)
    except J.CacheRefusal as exc:
        return _refused(str(exc), node_path)
    return _reply("estimated", f"Caching {p.node_path}: {_describe(p)}", mode=_mode(node),
                  **_facts(p))


def start(node_path: str, confirmed: bool = False, *, hou_module=None) -> Dict[str, Any]:
    """Start the cache after the artist's yes; without it, return the question to ask."""
    hou = _hou(hou_module)
    try:
        node = _node(node_path, hou)
        job = _running(node.path())
        if job is not None:
            return _job_reply(job)
        p = J.plan(node, hou)
        asked = _ASKED.get(p.node_path)
        if confirmed is not True or (p.overwrites and asked is None) \
                or (asked is not None and asked != p.signature()):
            return _question(p)
        return _begin(node, p, hou)
    except J.CacheRefusal as exc:
        return _refused(str(exc), node_path)


def run_automatic(node_path: str, *, hou_module=None) -> Dict[str, Any]:
    """Start the cache if the artist set this node to automatic; else return the question."""
    hou = _hou(hou_module)
    try:
        node = _node(node_path, hou)
        job = _running(node.path())
        if job is not None:
            return _job_reply(job)
        p = J.plan(node, hou)
        if _mode(node) != "auto" or p.overwrites or not p.bytes or p.bytes > AUTO_MAX_BYTES:
            return _question(p)
        return _begin(node, p, hou)
    except J.CacheRefusal as exc:
        return _refused(str(exc), node_path)


def status(node_path: Optional[str] = None, *, hou_module=None) -> Dict[str, Any]:
    """How the cache on this node is going, or every cache started this session."""
    if node_path:
        job = _JOBS.get(node_path.strip())
        if job is None:
            return _reply("none", f"I haven't cached {node_path} in this session.",
                          node=node_path)
        return _job_reply(job)
    if not _JOBS:
        return _reply("none", "I haven't started any caches in this session.", jobs=[])
    jobs = [_job_reply(job) for job in _JOBS.values()]
    active = any(j["state"] == "running" for j in jobs)
    return _reply("running" if active else "idle", "\n".join(j["says"] for j in jobs), jobs=jobs)


def writing() -> tuple:
    """The nodes whose cache is being written now."""
    return tuple(job.node_path for job in _JOBS.values() if job.poll() == "running")


def news() -> bool:
    """A cache is being written, or one has ended and no reply has said so yet."""
    return any(job.poll() == "running" or not job.told for job in _JOBS.values())


def stop(node_path: str, *, hou_module=None) -> Dict[str, Any]:
    """Stop the cache on this node. Frames already written stay on disk."""
    job = _JOBS.get(node_path.strip()) if isinstance(node_path, str) else None
    if job is None:
        return _reply("none", f"I'm not caching {node_path}, so there is nothing to stop.",
                      node=node_path)
    if job.poll() != "running":
        out = _job_reply(job)
        out["says"] = "It had already ended. " + out["says"]
        return out
    if not job.stop():
        return _reply("running", f"I couldn't stop {job.node_path}. {job.error} Cancel it on "
                                 f"its TOP network.", ok=False, node=job.node_path)
    return _job_reply(job)


def set_mode(node_path: str, mode: str, *, hou_module=None) -> Dict[str, Any]:
    """Set one node to ``auto`` or ``manual``. Starts nothing."""
    hou = _hou(hou_module)
    if mode not in MODES:
        return _refused("A cache can be automatic or manual.", node_path)
    try:
        node = _node(node_path, hou)
        if node.parm(MODE_PARM) is None and mode == "manual":
            pass                                    # already the default: no edit
        else:
            with J.undo_group(hou, f"SYNAPSE: set cache to {mode}"):
                if node.parm(MODE_PARM) is None:
                    _add_mode_parm(node, hou)
                J.set_menu(node, MODE_PARM, mode)
    except J.CacheRefusal as exc:
        return _refused(str(exc), node_path)
    except Exception as exc:  # noqa: BLE001 -- e.g. a node inside a locked asset
        logger.warning("cache mode not set on %s", node_path, exc_info=True)
        return _refused(f"I couldn't change {node_path} ({type(exc).__name__}: {exc}).", node_path)
    if _mode(node) != mode:
        return _refused(f"{node.path()} did not keep the setting.", node.path())
    if mode == "auto":
        says = (f"{node.path()} is now automatic. When a request needs this cache, SYNAPSE can "
                f"start it without asking. It still asks before replacing files, or when the "
                f"size is unknown or over {J.human_bytes(AUTO_MAX_BYTES)}. Nothing has started.")
    else:
        says = f"{node.path()} is manual. SYNAPSE asks you before each cache."
        if _running(node.path()) is not None:
            says += " The one running now keeps going until you stop it."
    return _reply(mode, says, node=node.path(), mode=mode)


def _add_mode_parm(node, hou) -> None:
    group = node.parmTemplateGroup()
    group.append(hou.FolderParmTemplate("synapse_folder", "SYNAPSE", parm_templates=[
        hou.MenuParmTemplate(
            MODE_PARM, "Cache Mode", MODES, menu_labels=MODE_LABELS, default_value=0,
            help="Manual: SYNAPSE asks before each cache. Automatic: SYNAPSE can start this "
                 "cache without asking. It never replaces files without asking.")]))
    node.setParmTemplateGroup(group)


# ------------------------------------------------------------------ the model's tool

TOOL_ACTIONS = ("estimate", "run", "status", "stop")


def for_tool(node_path: str, action: str, *, hou_module=None) -> Dict[str, Any]:
    """``synapse_sim_cache``: the same functions without the two only the artist may use.

    ``run`` is :func:`run_automatic`, so a model can never pass a yes, and there is no way
    to set the mode here. A folder outside the scene's own is not named to the model.
    """
    call = {"estimate": estimate, "run": run_automatic, "status": status, "stop": stop}[action]
    out = call(node_path, hou_module=hou_module)
    folder = out.get("folder")
    if folder and not folder.startswith("$HIP"):
        out["says"] = out["says"].replace(folder, "a folder outside $HIP")
        out["folder"] = "a folder outside $HIP"
    return out
