"""Cache one File Cache or Vellum I/O SOP by prompt: estimate, start, watch, stop, automatic or manual.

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
import os
import re
import shutil
import time
from typing import Any, Dict, List, Optional

from . import cache_job as J
from . import mpm_device
from ..core import undo_record
from ..touched import capture
from . import smart_cache as S

_log = logging.getLogger(__name__)

logger = logging.getLogger(__name__)

MODE_PARM = "synapse_cache_mode"
MODES = ("manual", "auto")
MODE_LABELS = ("Manual", "Automatic")
AUTO_MAX_BYTES = 20 * 10 ** 9           # automatic asks above this

_JOBS: Dict[str, J.CacheJob] = {}       # node path -> its latest job
_ASKED: Dict[str, tuple] = {}           # node path -> signature of the question on screen
PRECOOK_FRAMES = 3
_FRAME_IN_NAME = re.compile(r"\.(-?\d+)\.[A-Za-z0-9]+(?:\.sc|\.gz|\.lz4)?$")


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
                             else "Which cache node?")
    if not J.is_file_cache(node):
        # The object or a node beside the cache is easy to name instead of the cache itself.
        around = node if node.type().category().name() == "Object" else node.parent()
        near = [n.path() for n in getattr(around, "children", tuple)() if J.is_file_cache(n)]
        raise J.CacheRefusal(f"{node.path()} is a {node.type().name()} node. I can only cache "
                             f"File Cache SOPs and Vellum I/O SOPs (version 2.0 or later)." +
                             (f" Name one of these: {', '.join(near[:5])}." if near else ""))
    return node


def _mode(node) -> str:
    """``auto`` only when the node's own parameter says exactly that."""
    parm = node.parm(MODE_PARM)
    try:
        return "auto" if parm is not None and parm.evalAsString() == "auto" else "manual"
    except Exception:  # noqa: BLE001 -- an unreadable setting is not a yes
        logger.warning("cache mode on %s is unreadable; manual", node.path(), exc_info=True)
        return "manual"


def _scene_name(hou) -> str:
    try:
        return str(hou.text.expandString("$HIPNAME"))
    except Exception:  # noqa: BLE001
        _log.debug("cache_control: scene name unread", exc_info=True)
        return ""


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
    reused = getattr(p, "reused", 0)
    if reused:
        what += (f", after the {reused} frames the pre-cook already wrote there, which are kept. "
                 f"The simulation still cooks those {reused} frames again to reach the next one")
    if p.overwrites:
        files = "file" if p.overwrites == 1 else "files"
        old = f"This can replace {p.overwrites} cache {files} already there."
    else:
        old = "No existing files are replaced."
    device = f" {p.device_note}" if p.device_note else ""
    return f"It writes {what} to {p.shown_folder}. {size} {old}{device}"


def _question(p: J.Plan) -> Dict[str, Any]:
    _ASKED[p.node_path] = p.signature()
    return _reply("needs_yes", f"Cache {p.node_path}? {_describe(p)} Start it?", **_facts(p))


def _running(path: str) -> Optional[J.CacheJob]:
    job = _JOBS.get(path)
    if job is None:
        return None
    if job.poll() == "running":
        return job
    _settle(job)
    return None


def _settle(job: J.CacheJob) -> None:
    """Write an ended job's record, whether or not anyone asked how it went."""
    if job.poll() != "running" and getattr(job, "record", None) is not None \
            and not job.record["ended"]:
        _finish_record(job, job.poll(), _measured_forecast(job))


def _job_reply(job: J.CacheJob) -> Dict[str, Any]:
    state, done, total, where = job.poll(), job.written(), job.expected, job.plan.shown_folder
    count = f"{done} of {total} frames"
    job.told = job.told or state != "running"
    fc = _measured_forecast(job)
    _settle(job)
    says = {
        "running": f"{job.node_path} is caching: {count} written to {where}.",
        "complete": f"{job.node_path} is cached: {count} in {where}. "
                    f"Turn on Load from Disk on the node to play it back.",
        "stopped": f"Stopped caching {job.node_path}. {count} were written and stay in {where}.",
    }.get(state, f"Caching {job.node_path} did not finish: {count} written to {where}. {job.error}")
    if state == "complete" and getattr(job, "record", None) is not None:
        try:
            now = check(job.node_path, hou_module=job.hou)
        except Exception:  # noqa: BLE001 -- the reply still says what was written
            _log.debug("cache_control: check after a finished cache failed", exc_info=True)
            now = None
        # "Current frame" asks for whatever frame the playbar is on: not a mismatch. A range that
        # was moved is one, and playing from disk would find no files.
        states = ("out_of_date", "cant_tell", "incomplete") + (("other_frames",) if total > 1 else ())
        if now is not None and now["state"] in states:
            rest = now["says"].split(": ", 1)[-1]
            if now["state"] == "cant_tell":     # not known to differ: don't say it does
                says = f"{job.node_path} was cached ({count} in {where}). {rest}"
            else:
                says = (f"{job.node_path} was cached ({count} in {where}), but it no longer "
                        f"matches the scene. {rest}")
            state_note = now["state"]
        else:
            state_note = None
    else:
        state_note = None
    if state == "running" and job.stopping:
        says = f"Stopping the cache on {job.node_path}. {count} are written and stay in {where}."
    warned: List[str] = []
    if fc is not None:
        if state == "running":
            warned = S.warnings(fc, free_bytes=_free(job.plan.folder),
                                time_limit=_time_limit(job.node))
            says += " " + S.describe(fc, J.human_bytes)
            if warned:
                says += (f" Careful: at this rate it {' and '.join(warned)}. "
                         f"Say stop to keep what is written.")
        elif getattr(job, "kind", "cache") == "precook" and state == "complete":
            full = getattr(job, "full_frames", None) or job.plan.frames
            says = (f"Pre-cook of {job.node_path} done: {count} written to {where}. "
                    + S.describe(S.forecast(fc["measured"], full, _previous_curve(job.node),
                                            restart=True), J.human_bytes)
                    + " Say \"cache the sim\" to write the rest; these frames are kept if "
                      "nothing upstream changes first.")
    return _reply(state, says, ok=state in ("running", "complete", "stopped"),
                  node=job.node_path, frames_written=done, frames=total, folder=where,
                  matches_scene=None if state_note is None else False, check=state_note,
                  version=job.plan.version, forecast=fc, warnings=warned or None)


def _frames_on_disk(folder: str, basename: str = "", explicit=None, frames=None,
                    static: bool = False) -> Dict[int, str]:
    """frame -> file path for the cache files in ``folder``. ``static``: the node writes one
    file with no frame number, so numbered files beside it are not its cache."""
    if explicit:
        return {f: p for f, p in zip(frames or (), explicit) if os.path.isfile(p)}
    try:
        names = os.listdir(folder)
    except OSError:
        return {}
    if static:
        one = re.compile(re.escape(basename) + r"(_v\d+)?\.[A-Za-z]\w*(\.sc|\.gz|\.lz4)?$")
        return {frames[0]: os.path.join(folder, n) for n in names if one.match(n)} if frames else {}
    out = {}
    for n in names:
        if basename and not n.startswith(basename):
            continue
        m = _FRAME_IN_NAME.search(n)
        if m:
            out[int(m.group(1))] = os.path.join(folder, n)
    return out


def _measured_forecast(job: J.CacheJob) -> Optional[Dict[str, Any]]:
    started = getattr(job, "started_wall", None)
    if started is None:
        return None
    p = job.plan
    files = _frames_on_disk(p.folder, p.basename, p.explicit, p.frames, p.static)
    before = getattr(job, "before_stamps", {})
    mine = {f: path for f, path in files.items() if f in set(p.frames)
            and before.get(f) != S._file_stamp(path)}
    measured = S.measure(mine, started)
    earlier = getattr(job, "earlier_measured", [])
    frames = getattr(job, "full_frames", None) or p.frames
    if getattr(job, "kind", "cache") == "precook":
        frames = p.frames
    # Kept pre-cook frames and nothing of this job's yet: its own start-up is still ahead.
    return S.forecast(list(earlier) + measured, frames, _previous_curve(job.node),
                      restart=bool(earlier) and not measured)


def _previous_curve(node) -> Optional[List[Dict[str, Any]]]:
    """Per-frame times of this node's last complete cache, if any."""
    try:
        recs = [r for r in S.read_records(node) if r.get("kind") == "cache"
                and r.get("ended") == "complete" and (r.get("actual") or {}).get("frames")]
    except Exception:  # noqa: BLE001
        _log.debug("cache_control: skipped at line 205", exc_info=True)
        return None
    return recs[-1]["actual"]["frames"] if recs else None


def _finish_record(job: J.CacheJob, state: str, fc: Optional[Dict[str, Any]]) -> None:
    rec = job.record
    rec["ended"] = state
    p = job.plan
    files = _frames_on_disk(p.folder, p.basename, p.explicit, p.frames, p.static)
    want = range(rec["frames"][0], rec["frames"][1] + 1) if rec.get("frames") else ()
    before, ours = getattr(job, "before_stamps", {}), set(p.frames)
    rec["files"] = {str(f): S._file_stamp(files[f]) for f in want if f in files
                    and (f not in ours or before.get(f) != S._file_stamp(files[f]))}
    rec["names"] = S.pack_names({int(f): os.path.basename(files[int(f)]) for f in rec["files"]})
    measured = fc["measured"] if fc else []
    rec["ended_frame"] = measured[-1]["frame"] if measured else None
    rec["startup_seconds"] = measured[0]["seconds"] if measured and measured[0].get("startup") else None
    rec["actual"] = {"frames": fc["measured"] if fc else [],
                     "total_seconds": sum(m["seconds"] for m in fc["measured"]) if fc else None,
                     "total_bytes": sum(m["bytes"] for m in fc["measured"]) if fc else None,
                     "peak_memory": None}          # not measured yet: the worker isn't watched
    try:
        S.write_record(job.node, rec, S.log_path(job.hou), hou=job.hou)
    except Exception:  # noqa: BLE001 -- the cache itself is fine; only its memory is lost
        logger.warning("cache record not kept for %s", job.node_path, exc_info=True)


def _free(folder: str) -> Optional[int]:
    probe = folder
    while probe and not os.path.isdir(probe) and os.path.dirname(probe) != probe:
        probe = os.path.dirname(probe)
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return None


def _time_limit(node) -> Optional[float]:
    try:
        text = node.userData(S.LIMIT_KEY)
        return float(text) if text else None
    except Exception:  # noqa: BLE001
        _log.debug("cache_control: skipped at line 244", exc_info=True)
        return None


def _begin(node, p: J.Plan, hou, kind: str = "cache", full_frames=None,
           earlier=None, forecast_shown=None) -> Dict[str, Any]:
    _ASKED.pop(p.node_path, None)
    _ASKED.pop("precook:" + p.node_path, None)
    job = J.CacheJob(node, p, hou)
    job.kind, job.full_frames, job.earlier_measured = kind, full_frames, list(earlier or [])
    unread = None
    try:
        fp = S.fingerprint(node, hou, full_frames or p.frames)
    except Exception as exc:  # noqa: BLE001 -- the cache can still run; its record says so
        logger.warning("upstream of %s not read", p.node_path, exc_info=True)
        unread = f"{type(exc).__name__}: {str(exc)[:160]}"
        fp = {"nodes": {}, "blind": [{"path": p.node_path, "why": f"upstream could not be read "
                                                                   f"({unread})"}],
              "own": {}, "houdini": "", "cut_off": False, "unread": unread}
    frames = p.frames if kind == "precook" else (full_frames or p.frames)
    job.record = S.new_record(kind, p.node_path, p.version, p.folder, frames, fp, forecast_shown)
    job.record["scene"] = _scene_name(hou)     # to know later whether the scene was renamed
    try:
        job.record["machine"] = S.machine(hou)
    except Exception:  # noqa: BLE001
        _log.debug("cache_control: skipped at line 265", exc_info=True)
        job.record["machine"] = None
    old = _JOBS.get(p.node_path)
    if old is not None:
        _settle(old)
    job.before_stamps = {f: S._file_stamp(path) for f, path in
                         _frames_on_disk(p.folder, p.basename, p.explicit, p.frames,
                                         p.static).items()}
    job.start()
    job.started_wall = time.time()
    _JOBS[p.node_path] = job
    warn = ""
    if unread:
        warn = (f" SYNAPSE could not read the nodes above it ({unread}), so it won't be able "
                f"to tell later whether these files match the scene.")
    if kind == "precook":
        return _reply("running", f"Pre-cooking {p.node_path} in the background: frames "
                                 f"{p.frames[0]} to {p.frames[-1]} to {p.shown_folder}, to measure "
                                 f"them.{warn} Ask how it is going.", upstream_read=not unread,
                      **_facts(p))
    return _reply("running", f"Caching {p.node_path} in the background. {_describe(p)}{warn} "
                             f"Ask how it is going, or tell me to stop it.",
                  upstream_read=not unread, **_facts(p))


# ------------------------------------------------------------------ the API


def estimate(node_path: str, *, hou_module=None) -> Dict[str, Any]:
    """Say what caching this node would write. Changes nothing and cooks nothing."""
    hou = _hou(hou_module)
    try:
        node = _node(node_path, hou)
        p = _plan(node, hou)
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
        p, pre = _plan_for(node, hou)
        asked = _ASKED.get(p.node_path)
        if confirmed is not True or (p.overwrites and asked is None) \
                or (asked is not None and asked != p.signature()):
            out = _question(p)
            if pre is not None:
                fc = S.forecast(pre["actual"]["frames"], _full_frames(node, hou),
                                _previous_curve(node), restart=True)
                out["says"] += " " + S.describe(fc, J.human_bytes)
                out["forecast"] = fc
            return out
        if pre is None:
            return _begin(node, p, hou)
        return _begin(node, p, hou, full_frames=_full_frames(node, hou),
                      earlier=pre["actual"]["frames"])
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
        p, pre = _plan_for(node, hou)
        if _mode(node) != "auto" or p.overwrites or not p.bytes or p.bytes > AUTO_MAX_BYTES:
            return _question(p)
        if pre is None:
            return _begin(node, p, hou)
        return _begin(node, p, hou, full_frames=_full_frames(node, hou),
                      earlier=pre["actual"]["frames"])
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
    for job in _JOBS.values():
        _settle(job)
    return tuple(job.node_path for job in _JOBS.values() if job.poll() == "running")


def news() -> bool:
    """A cache is being written, or one has ended and no reply has said so yet."""
    for job in _JOBS.values():
        _settle(job)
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


def _plan(node, hou) -> J.Plan:
    """J.plan, without trusting the last cache's average size once the inputs changed.

    Measured on sand: after a grain change the old average said 22 MB and the cache wrote
    170 MB, which can defeat the disk check.
    """
    p = J.plan(node, hou)
    p.device_note = mpm_device.note_above(node, hou)
    if p.bytes_basis != "the last cache":
        return p
    try:
        recs = [r for r in S.read_records(node) if r.get("kind") in ("cache", "precook")]
        if not recs:
            return p
        last = recs[-1]
        now = S.fingerprint(node, hou, _full_frames(node, hou))
        if last.get("ended") == "complete" \
                and last["fingerprint"].get("schema") == S.FINGERPRINT_SCHEMA and not (
                S.compare(last["fingerprint"], now)["changed"] or now["blind"]):
            return p
        # A stopped or partial cache, or one made from other inputs, says nothing reliable
        # about the size of this one.
    except Exception:  # noqa: BLE001 -- unreadable: say the size is unknown below
        _log.debug("cache_control: last cache's inputs unread", exc_info=True)
    per_frame = J.frame_bytes(node, hou) if node.inputs() else None
    if per_frame:
        p.bytes = int(per_frame * J.SIZE_SAFETY * len(p.frames))
        p.bytes_basis = ("the frame that is cooked now, not the last cache, because the last "
                         "one was stopped or its inputs changed since (this usually "
                         "over-estimates; a pre-cook measures it)")
        free = _free(p.folder)
        if free is not None and free < p.bytes * J.DISK_HEADROOM:
            raise J.CacheRefusal(f"Not enough disk space. This needs about "
                                 f"{J.human_bytes(p.bytes)} and {J.human_bytes(free)} is free "
                                 f"at {p.shown_folder}.")
    else:
        p.bytes, p.bytes_basis = None, ""
    return p


def _full_frames(node, hou) -> List[int]:
    return J._frames(node, hou)[0]


def _version_folder(node, version: Optional[int]) -> str:
    folder = node.parm("cachedir").evalAsString().rstrip("/\\")
    if version is None or not node.parm("enableversion").eval():
        return folder
    return os.path.join(os.path.dirname(folder), f"v{version}")


def _plan_for(node, hou):
    """The plan for a full cache. When a pre-cook of this node finished, nothing upstream
    changed since, and its files are still there, the plan writes the rest into that
    pre-cook's version folder."""
    p = _plan(node, hou)
    pre = _usable_precook(node, hou, p.frames)
    if pre is None:
        return p, None
    done = pre["frame_count"]
    p.version, p.folder = pre["version"], pre["folder"]
    p.shown_folder = J.display_path(p.folder, hou.text.expandString("$HIP"))
    p.frames = [f for f in p.frames if f > pre["frames"][1]]
    p.overwrites = len([f for f in _frames_on_disk(p.folder, p.basename) if f in set(p.frames)])
    measured = pre["actual"]["frames"]
    full = [f for f in J._frames(node, hou)[0] if f <= pre["frames"][1]] + list(p.frames)
    fc = S.forecast(measured, full)
    if fc["disk_low"] is not None:
        rest = fc["disk_low"] - sum(m["bytes"] for m in fc["measured"])
        p.bytes, p.bytes_basis = int(rest), "the pre-cook's measured frames (at least)"
    p.reused = p.kept = done
    return p, pre


def _usable_precook(node, hou, frames) -> Optional[Dict[str, Any]]:
    try:
        records = S.read_records(node)
    except Exception:  # noqa: BLE001
        _log.debug("cache_control: skipped at line 414", exc_info=True)
        return None
    pres = [r for r in records if r.get("kind") == "precook"
            and r.get("ended") == "complete" and not _someone_elses(node, r, hou)]
    if not pres or not frames:
        return None
    pre = pres[-1]
    first, last = pre["frames"]
    if first != frames[0] or last >= frames[-1] or pre.get("version") is None:
        return None
    on_disk = _frames_on_disk(pre["folder"])
    span = [f for f in frames if first <= f <= last]
    if any(f not in on_disk for f in span):
        return None
    stamps = pre.get("files")
    if stamps is not None and any(stamps.get(str(f)) != S._file_stamp(on_disk[f]) for f in span):
        return None                     # a pre-cook frame was replaced after it was written
    if any(f in on_disk for f in frames if f > last):
        return None
    if (pre.get("fingerprint") or {}).get("unread") \
            or (pre.get("fingerprint") or {}).get("schema") != S.FINGERPRINT_SCHEMA:
        return None                     # never read, or read by an earlier build
    try:
        now = S.fingerprint(node, hou, frames)
    except Exception:  # noqa: BLE001 -- unreadable now: start over rather than trust the files
        _log.debug("cache_control: upstream unread, pre-cook not reused", exc_info=True)
        return None
    if S.compare(pre["fingerprint"], now)["changed"] or now["blind"] or now.get("cut_off"):
        return None
    return pre


def precook(node_path: str, confirmed: bool = False, *, frames: int = PRECOOK_FRAMES,
            hou_module=None) -> Dict[str, Any]:
    """Write the first few frames to measure them. It writes files, so it asks first.

    They go into the next version folder, which stays visible. A later "cache it" with nothing
    changed upstream keeps them and writes the rest; otherwise they stay where they are
    (nothing is deleted).
    """
    hou = _hou(hou_module)
    try:
        node = _node(node_path, hou)
        job = _running(node.path())
        if job is not None:
            return _job_reply(job)
        p = _plan(node, hou)
        full = list(p.frames)
        if len(full) <= frames:
            return _refused(f"{node.path()} has only {len(full)} frames. Cache it instead: a "
                            f"pre-cook would be the whole thing.", node.path())
        p.frames = full[:frames]
        p.overwrites = len([f for f in _frames_on_disk(p.folder, p.basename, p.explicit[:frames]
                                                        if p.explicit else None, p.frames)
                            if f in set(p.frames)])
        if p.explicit:
            p.explicit = p.explicit[:frames]
        key = "precook:" + p.node_path
        asked = _ASKED.get(key)
        if confirmed is not True or (p.overwrites and asked is None) \
                or (asked is not None and asked != p.signature()):
            _ASKED[key] = p.signature()
            old = (f" This replaces {p.overwrites} cache file{'s' if p.overwrites != 1 else ''} "
                   f"already there." if p.overwrites else "")
            return _reply("needs_yes", f"Pre-cook {p.node_path}? It writes frames {p.frames[0]} "
                                       f"to {p.frames[-1]} to {p.shown_folder} and measures each "
                                       f"one's time and size.{old} The files stay there. "
                                       f"{p.device_note + ' ' if p.device_note else ''}"
                                       f"Start it?", **_facts(p))
        return _begin(node, p, hou, kind="precook", full_frames=full)
    except J.CacheRefusal as exc:
        return _refused(str(exc), node_path)


def check(node_path: str, *, hou_module=None) -> Dict[str, Any]:
    """Is the cache this node points at still up to date? Reads only; cooks nothing."""
    hou = _hou(hou_module)
    try:
        node = _node(node_path, hou)
        frames = _full_frames(node, hou)
    except J.CacheRefusal as exc:
        return _refused(str(exc), node_path)
    basename = node.parm("basename").evalAsString()
    explicit = node.parm("filemethod").evalAsString() == "explicit"
    version = None
    if not explicit and node.parm("enableversion").eval():
        version = int(node.parm("version").eval())
    static = not node.parm("timedependent").eval()
    if static:
        # One file for every frame: judge it as the frame it was written at. An explicit path
        # with $F in it still asks for another file on another frame.
        wrote = _written_frame(node, version)
        if wrote and (not explicit or node.parm("file").evalAsStringAtFrame(wrote[0])
                      == node.parm("file").evalAsStringAtFrame(frames[0])):
            frames = wrote
    if explicit:
        paths = [node.parm("file").evalAsStringAtFrame(f) for f in frames]

        def files(v):
            return _frames_on_disk("", explicit=paths, frames=frames)
    else:
        def files(v):
            return _frames_on_disk(_version_folder(node, v), basename, frames=frames, static=static)
    out = None
    here = files(version)
    # Copying or renaming a node takes its records along: one written under another path counts
    # only for files the node still reads, or, with none there, when no other node holds it.
    records = [r for r in S.read_records(node) if r.get("node") == node.path() or _wrote_any(r, here)
               or (not here and not _someone_elses(node, r, hou))]
    if not here and not (explicit and not static and _path_still_names_it(node, version)):
        # Nothing at the path it points to now: if SYNAPSE's last cache for it is elsewhere
        # (another version, or a $HIPNAME path after Save As), say so first.
        out = _moved_cache(node, version, hou)
    if out is None:
        out = S.state(node, hou, frames=frames, current_version=version, folder_files=files,
                      records=records)
    return _reply(out["state"], f"{node.path()}: {out['says']}", node=node.path(),
                  reasons=out.get("reasons") or None, valid_before=out.get("valid_before"),
                  missing=out.get("missing") or None)


def _wrote_any(rec, here) -> bool:
    """One of the files ``here`` is one that ``rec`` wrote: its name, in the same folder or,
    once the project has moved, with the same time and size."""
    def norm(path):
        return os.path.normcase(os.path.normpath(path))
    stamps, folder = rec.get("files") or {}, norm(rec.get("folder") or ".")
    wrote = {(norm(name), tuple(stamps.get(str(f)) or ())) for f, name in S.names_of(rec).items()}
    names = {name for name, _stamp in wrote}
    return any(norm(os.path.basename(p)) in names and (
        norm(os.path.dirname(p)) == folder
        or (norm(os.path.basename(p)), tuple(S._file_stamp(p) or ())) in wrote) for p in here.values())


def _path_still_names_it(node, version: Optional[int]) -> bool:
    """An explicit path that still gives a file SYNAPSE wrote, on that file's own frame: the node
    did not move, it only asks for other frames."""
    for rec in S.read_records(node):
        if rec.get("version") != version:
            continue
        for f, name in S.names_of(rec).items():
            now = node.parm("file").evalAsStringAtFrame(f)
            if os.path.basename(now) == name and os.path.isfile(now):
                return True
    return False


def _written_frame(node, version: Optional[int]) -> Optional[List[int]]:
    """[the frame] the newest single-frame cache of this version was written at."""
    for rec in reversed(S.read_records(node)):
        if rec.get("version") == version and rec.get("kind") == "cache":
            frames = rec.get("frames") or []
            return [frames[0]] if len(frames) == 2 and frames[0] == frames[1] else None
    return None


def _version_said(rec) -> str:
    return "" if rec.get("version") is None else f"version {rec['version']}, "


CHECK_SECONDS = 5.0                     # reading what feeds a big sim takes about a second


def check_each(node_paths, *, hou_module=None, clock=time.monotonic) -> Dict[str, Any]:
    """``check`` for several caches, one line each, every one by its path. It holds Houdini
    while it reads, so after ``CHECK_SECONDS`` the rest are named as not checked."""
    lines, replies, left = [], [], []
    began, busy = clock(), set(writing())
    for path in node_paths:
        if replies and clock() - began > CHECK_SECONDS:
            left.append(path)
            continue
        if path in busy:
            now = status(path)
            running = now.get("state", "running") == "running"      # it can end while this is asked
            out = _reply("running" if running else now["state"],
                         now["says"] + (" It is still being written." if running else ""), node=path)
        else:
            try:
                out = check(path, hou_module=hou_module)
            except Exception as exc:  # noqa: BLE001 -- one unread cache must not hide the others
                logger.warning("cache %s could not be checked", path, exc_info=True)
                out = _reply("cant_tell", f"{path}: Can't tell whether it is up to date: SYNAPSE could "
                                          f"not check it ({type(exc).__name__}: {str(exc)[:160]}).",
                             ok=False, node=path)
        replies.append(out)
        lines.append(out["says"] if path in out["says"] else f"{path}: {out['says']}")
    if left:
        lines.append("Not checked, to keep Houdini free: " + ", ".join(left) + ". Ask about one by its path.")
    return _reply("checked", "\n".join(lines), caches=replies, not_checked=left or None)


def _own_files(rec) -> list:
    """The files SYNAPSE wrote for ``rec`` that are still in its folder: by their stamp, or by
    name and size when only the time changed (a copy). Never just any file in that folder."""
    folder = rec.get("folder") or ""
    stamps = {f: tuple(st) for f, st in (rec.get("files") or {}).items() if st}
    if not stamps:
        return []
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    written = set(stamps.values())
    sizes = {(n, stamps[str(f)][1]) for f, n in S.names_of(rec).items() if str(f) in stamps}
    own = []
    for n in names:
        path = os.path.join(folder, n)
        stamp = S._file_stamp(path)
        if stamp and (tuple(stamp) in written or (n, stamp[1]) in sizes):
            own.append(path)
    return own


def _someone_elses(node, rec, hou) -> bool:
    """``rec`` came along when the node was copied: the node it was written for is still there,
    with the same record. A renamed node's old path is gone, or holds another node."""
    path = rec.get("node")
    if not path or path == node.path() or not rec.get("id"):
        return False
    try:
        first = hou.node(path)
        return first is not None and any(r.get("id") == rec["id"] for r in S.read_records(first))
    except Exception:  # noqa: BLE001 -- not sure: the record stays this node's
        _log.debug("cache_control: the record's own node was not read", exc_info=True)
        return False


def _moved_cache(node, version, hou) -> Optional[Dict[str, Any]]:
    """The node's path finds nothing, but SYNAPSE wrote a cache for it elsewhere: under another
    version, or a path built from $HIPNAME before the scene was saved under a new name."""
    try:
        recs = [r for r in S.read_records(node) if r.get("kind") in ("cache", "precook")
                and not _someone_elses(node, r, hou)]
    except Exception:  # noqa: BLE001
        _log.debug("cache_control: records unread", exc_info=True)
        return None
    for rec in reversed(recs):
        found = _own_files(rec)
        if found:
            why, way = _why_moved(node, rec, found, version, hou)
            wrote_for = "it"
            if rec.get("node") and rec["node"] != node.path():      # renamed, or a copy whose first node went
                wrote_for = rec["node"]
                way = "if this is that node under a new name, " + way
            return {"state": "moved", "reasons": [why], "folder": rec["folder"],
                    "says": f"Nothing at the path it points to now, but a cache SYNAPSE wrote for "
                            f"{wrote_for} ({_version_said(rec)}{len(found)} file{'' if len(found) == 1 else 's'}) "
                            f"is in {rec['folder']}. {why} Nothing was changed; {way}."}
    return None


def _why_moved(node, rec, found, version, hou) -> tuple:
    """(the cause, what to do). A cause is named only when it is the one difference seen."""
    def text(name, how="evalAsString"):
        try:
            return str(getattr(node.parm(name), how)())
        except Exception:  # noqa: BLE001 -- a parameter this type lacks, or one not readable
            _log.debug("cache_control: %s unread", name, exc_info=True)
            return ""
    then = rec.get("version")
    here = text("file") if text("filemethod") == "explicit" else text("cachedir")
    # Only the parameters the path is built from: "file" holds $HIPNAME by default, used or not.
    used = ("file",) if text("filemethod") == "explicit" else ("cachedir", "basename", "basedir")
    raw = " ".join(text(n, "unexpandedString") for n in used)
    scene, wrote_as = _scene_name(hou), rec.get("scene")
    if "HIPNAME" in raw and scene and wrote_as and scene != wrote_as:
        return (f"Its path uses $HIPNAME, and the scene was saved under a new name, so it now points at {here}.",
                "point the node there, or cache it again under the new name")
    if version is not None and then is not None and version != then \
            and os.path.dirname(here.rstrip("/\\")) == os.path.dirname(rec["folder"].rstrip("/\\")):
        return f"The node is set to version {version} now.", f"set it back to version {then}, or cache it again"
    if os.path.normcase(os.path.normpath(here or ".")) == os.path.normcase(os.path.normpath(rec["folder"] or ".")):
        return "The node looks for other file names in that folder now.", "set the node back, or cache it again"
    uses = " (its path uses $HIPNAME, the scene's name)" if "HIPNAME" in raw else ""
    return f"The node now points at {here}{uses}.", "point the node there, or cache it again"


def go_live(node_path: str, live: bool = True, *, hou_module=None) -> Dict[str, Any]:
    """Play the live simulation (``live``) or the cache. One undo step; the output node
    downstream stays the same."""
    hou = _hou(hou_module)
    try:
        node = _node(node_path, hou)
        with undo_record.writes(getattr(hou, "undos", None), "SYNAPSE: " + ("play the live sim" if live else "play the cache")):
            J.set_parm(node, "loadfromdisk", 0 if live else 1)
            capture.step("sim_cache", [node.path()], hou)
    except J.CacheRefusal as exc:
        return _refused(str(exc), node_path)
    if live:
        return _reply("live", f"{node.path()} now plays the live simulation. Its cache files "
                              f"are untouched.", node=node.path())
    return _reply("cached", f"{node.path()} now plays its cache from disk.", node=node.path())


def set_time_limit(node_path: str, seconds: Optional[float], *, hou_module=None) -> Dict[str, Any]:
    """The longest this node's cache should take. Used only to warn; it stops nothing."""
    hou = _hou(hou_module)
    try:
        node = _node(node_path, hou)
    except J.CacheRefusal as exc:
        return _refused(str(exc), node_path)
    node.setUserData(S.LIMIT_KEY, "" if not seconds else str(float(seconds)))
    if not seconds:
        return _reply("idle", f"{node.path()} has no time limit.", node=node.path())
    return _reply("idle", f"SYNAPSE warns if {node.path()}'s cache looks set to take longer "
                          f"than {S._duration(seconds)}.", node=node.path())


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
            undos = getattr(hou, "undos", None)
            with undo_record.step(f"SYNAPSE: set cache to {mode}", undos) as step, J.undo_group(hou, step.label):
                step.ran = True
                if node.parm(MODE_PARM) is None:
                    _add_mode_parm(node, hou)
                J.set_menu(node, MODE_PARM, mode)
                capture.step("sim_cache", [node.path()], hou)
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
