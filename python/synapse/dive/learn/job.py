"""From the artist's session: say what a measurement would take, then, after a yes, start it.

:func:`plan` looks and changes nothing: no cook, no parameter, no file. :func:`start` saves
a copy of the scene beside it (the artist's file is never saved over), and runs ``hython``
on that copy. :class:`Job` reads how far it got and stops it. Only that process is ever
stopped.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
from typing import List, Optional

from . import enabled, network, sampling, store, worker, xray

OFF = "Learning from a branch is switched off. Set SYNAPSE_LEARN=1 to try it."
STOP_GRACE = 30.0


class PlanRefusal(Exception):
    """It can't be measured as asked. The text is for the artist."""


def _slider(hou, spec: dict) -> dict:
    """One slider with its name, place, range and value now."""
    parm = hou.parm(spec["parm"])
    if parm is None:
        raise PlanRefusal(f"There is no parameter {spec['parm']}.")
    owner = parm.node()
    if owner.isInsideLockedHDA() and not owner.isEditableInsideLockedHDA():
        raise PlanRefusal(f"{spec['parm']} is inside a locked asset. Use the slider on the "
                          f"asset itself.")
    template = parm.parmTemplate()
    if template.type() != hou.parmTemplateType.Float:
        raise PlanRefusal(f"{spec['parm']} is not a decimal slider. Switches, menus and whole "
                          f"numbers jump, so there is nothing smooth to measure.")
    if parm.isLocked():
        raise PlanRefusal(f"{spec['parm']} is locked.")
    lo, hi = spec.get("lo"), spec.get("hi")
    if lo is None:
        lo = template.minValue()
    if hi is None:
        hi = template.maxValue()
    if not float(hi) > float(lo):
        raise PlanRefusal(f"Give a low and a high value for {spec['parm']}.")
    return {"parm": parm.path(), "name": spec.get("name") or parm.name(),
            "lo": float(lo), "hi": float(hi), "value": float(parm.eval())}


def plan(hou, node_path: str, sliders: List[dict], mode: str = "xray",
         seconds_per_cook: Optional[float] = None, steps: int = xray.STEPS) -> dict:
    """``sliders``: ``{"parm": path, "lo":, "hi":, "name":}``. Nothing is cooked."""
    if not enabled():
        raise PlanRefusal(OFF)
    if mode not in ("xray", "learn"):
        raise PlanRefusal(f"I don't know how to {mode}.")
    node = hou.node(node_path)
    if node is None:
        raise PlanRefusal(f"There is no node {node_path}.")
    if node.type().category().name() != "Sop":
        raise PlanRefusal(f"{node_path} is not a geometry (SOP) node.")
    if not sliders or len(sliders) > sampling.MAX_SLIDERS:
        raise PlanRefusal("Pick the sliders to measure.")
    found = [_slider(hou, s) for s in sliders]
    if len({s["name"] for s in found}) != len(found):
        raise PlanRefusal("Two sliders have the same name. Give them different names.")
    notes = []
    if mode == "learn":
        if node.isInsideLockedHDA() and not node.isEditableInsideLockedHDA():
            raise PlanRefusal(f"{node_path} is inside a locked asset, so a preview can't be "
                              f"put beside it.")
        if len(found) > 3:
            notes.append("With more than three sliders expect the model to be refused.")
        if node.isTimeDependent():
            raise PlanRefusal(f"{node_path} changes with the frame. A preview only knows "
                              f"the sliders.")
        count = worker.sampling_for({"sliders": found})[0].total
    else:
        count = len(xray.sweep_settings(
            [xray.Slider(s["name"], s["value"], s["lo"], s["hi"]) for s in found], steps))
    points, sha = None, None
    if not node.needsToCook():              # only what is already cooked is read
        geo = node.geometry()
        if geo is not None:
            shape = worker.read_points(geo)
            points, sha = len(shape), hashlib.sha256(shape.tobytes()).hexdigest()
    else:
        notes.append("The node isn't cooked, so I can't check the copy of the scene against "
                     "what you see.")
    seconds = None if seconds_per_cook is None else seconds_per_cook * (count + 3)
    disk = None if points is None else count * points * 12 * 2
    how_long = ("The first cook is timed; if the whole run would pass the time allowed, it "
                "stops and asks." if seconds is None else
                f"About {max(seconds / 60, 0.1):.1f} minutes at {seconds_per_cook:.2g} s a cook.")
    text = (f"Cook {node_path} at {count} slider settings in a second Houdini, on a copy of the "
            f"scene. It takes a Houdini licence while it runs. {how_long}")
    if disk is not None:
        text += f" It writes about {disk / 1e6:.0f} MB under $HIP/ml/synapse."
    return {"mode": mode, "node": node_path, "sliders": found, "settings": count, "steps": steps,
            "seconds": seconds, "disk_bytes": disk, "points": points, "sha": sha,
            "frame": float(hou.frame()), "notes": notes, "text": text}


def _scene_copy(hou, job_id: str) -> str:
    """A copy of the scene as it is now, beside it so that ``$HIP`` means the same."""
    hip = hou.hipFile
    scene = hip.path()
    folder = os.path.dirname(scene)
    backups = os.path.join(folder, "backup")

    def listing():
        try:
            return {n: os.stat(os.path.join(backups, n)).st_mtime_ns for n in os.listdir(backups)}
        except OSError:
            return {}

    before = listing()
    returned = hip.saveAsBackup()
    if isinstance(returned, str) and os.path.isfile(returned):
        made = returned
    else:
        fresh = [n for n, t in listing().items() if before.get(n) != t]
        made = os.path.join(backups, fresh[0]) if len(fresh) == 1 else None
    if made is None or os.path.normpath(made) == os.path.normpath(scene):
        raise PlanRefusal("I could not write a copy of the scene to measure.")
    if hip.path() != scene:
        hip.setName(scene)
        raise PlanRefusal("Writing the copy renamed the scene, so I put the name back and "
                          "stopped.")
    stem, ext = os.path.splitext(os.path.basename(scene))
    target = os.path.join(folder, f"{stem}.synapse_{job_id}{ext}")
    if os.path.exists(target):
        raise PlanRefusal(f"{target} is already there. I won't write over it.")
    shutil.move(made, target)
    return target


def hython_path(hou) -> str:
    name = "hython.exe" if os.name == "nt" else "hython"
    path = os.path.join(hou.expandString("$HFS"), "bin", name)
    if not os.path.isfile(path):
        raise PlanRefusal(f"I can't find hython at {path}.")
    return path


def start(hou, planned: dict, yes: bool = False, max_seconds: Optional[float] = None,
          limit_share: Optional[float] = None, hython: Optional[str] = None,
          popen=subprocess.Popen, improve_from: Optional[str] = None,
          added: Optional[list] = None) -> "Job":
    """Start the second Houdini. ``yes`` is the artist's answer to ``planned["text"]``.

    ``improve_from`` is an earlier job folder and ``added`` the settings where its preview
    was off (see ``check.improve``). Its measured settings are copied to a new folder, so the
    preview that reads the old one keeps working. Only allowed while the branch is still the
    one they were measured on."""
    if not enabled():
        raise PlanRefusal(OFF)
    if not yes:
        raise PlanRefusal("This needs your yes first: " + planned["text"])
    if hou.hipFile.isNewFile():
        raise PlanRefusal("Save the scene once first. A new scene has no folder to work in.")
    program = hython or hython_path(hou)
    target = hou.node(planned["node"])
    now_print = network.fingerprint(hou, target, planned["sliders"])
    job_id = f"{int(time.time()):x}{os.getpid() % 4096:03x}"
    root = os.path.join(os.path.dirname(hou.hipFile.path()), "ml", "synapse")
    folder = os.path.join(root, f"{planned['mode']}_{target.name()}_{job_id}")
    old = None
    if improve_from:
        old = store.read_json(os.path.join(improve_from, "job.json"))
        from ...sims import smart_cache
        if (not old or not old.get("fingerprint") or now_print is None
                or old["node"] != planned["node"]
                or [s["parm"] for s in old["sliders"]] != [s["parm"] for s in planned["sliders"]]
                or smart_cache.compare(old["fingerprint"], now_print)["changed"]
                or old["frame"] != planned["frame"]):
            raise PlanRefusal("The scene moved on since that run, so its measurements can't be "
                              "reused. Start a new one.")
        shutil.copytree(os.path.join(improve_from, "samples"), os.path.join(folder, "samples"),
                        dirs_exist_ok=True)
    os.makedirs(folder, exist_ok=True)
    need = planned.get("disk_bytes") or 0
    free = shutil.disk_usage(folder).free
    if free < need * 1.2:
        raise PlanRefusal(f"Not enough disk space: about {need / 1e9:.1f} GB needed.")
    scene = hou.hipFile.path()
    copy = _scene_copy(hou, job_id)
    job = {"mode": planned["mode"], "hip": copy, "original": scene, "node": planned["node"],
           "frame": planned["frame"], "sliders": planned["sliders"], "steps": planned["steps"],
           "expect": {"sha": planned.get("sha")}, "fingerprint": now_print}
    if max_seconds is not None:
        job["max_seconds"] = float(max_seconds)
    if limit_share is not None:
        job["limit_share"] = float(limit_share)
    if old:
        job["added"] = (old.get("added") or []) + [list(map(float, v)) for v in added or []]
        job["round"] = int(old.get("round", 0)) + 1
    store.write_json(os.path.join(folder, "job.json"), job)
    package_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    runner = os.path.join(folder, "run.py")
    with open(runner, "w", encoding="utf-8") as f:
        f.write("import sys\n"
                f"sys.path.insert(0, {json.dumps(package_root)})\n"
                "from synapse.dive.learn.worker import main\n"
                f"main({json.dumps(folder)})\n")
    log = open(os.path.join(folder, "worker.log"), "ab")
    try:
        process = popen([program, runner], stdout=log, stderr=subprocess.STDOUT,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as exc:
        os.remove(copy)
        raise PlanRefusal(f"The second Houdini did not start: {exc}") from exc
    finally:
        log.close()
    return Job(folder, process, copy)


class Job:
    """One run. ``poll`` never waits."""

    def __init__(self, folder: str, process, scene_copy: str, clock=time.monotonic):
        self.folder, self.process, self.scene_copy, self._clock = folder, process, scene_copy, clock
        self._stop_asked: Optional[float] = None

    def poll(self) -> dict:
        """``running`` (with progress) or the worker's result."""
        ended = self.process.poll() is not None
        result = store.read_json(os.path.join(self.folder, "result.json"))
        if result is None and ended:
            started = os.path.exists(os.path.join(self.folder, "started.json"))
            why = ("The second Houdini stopped before it finished."
                   if started else
                   "The second Houdini did not start. No free licence is the usual reason.")
            if self._stop_asked is not None:
                result = {"state": "stopped", "message": "Stopped. Measured settings are kept."}
            else:
                result = {"state": "failed", "message": f"{why} See worker.log in {self.folder}."}
        if result is not None:
            if ended:
                self._clean_up()
            return result
        if self._stop_asked is not None and self._clock() - self._stop_asked > STOP_GRACE:
            self.process.kill()
        progress = store.read_json(os.path.join(self.folder, "progress.json")) or {}
        return {"state": "running", "done": progress.get("done", 0),
                "total": progress.get("total", 0),
                "seconds_per_cook": progress.get("seconds_per_cook", 0.0)}

    def stop(self) -> None:
        """Ask it to finish after the cook it is in. It is killed if it doesn't."""
        if self._stop_asked is None:
            self._stop_asked = self._clock()
            with open(os.path.join(self.folder, "stop"), "w", encoding="utf-8"):
                pass

    def discard(self, wait: float = 3.0) -> None:
        """Nobody is left to hear the result: end the run now and take its files away."""
        self.stop()
        try:
            self.process.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            self.process.kill()
            try:
                self.process.wait(timeout=wait)
            except subprocess.TimeoutExpired:
                return                      # still running: leave its files under it
        result = store.read_json(os.path.join(self.folder, "result.json"))
        self._clean_up()
        if result is not None and result.get("state") == "done":
            return                          # a finished run is the artist's to keep
        shutil.rmtree(self.folder, ignore_errors=True)
        for empty in (os.path.dirname(self.folder), os.path.dirname(os.path.dirname(self.folder))):
            try:
                os.rmdir(empty)             # ml/synapse and ml, only when nothing else is in them
            except OSError:
                break

    def _clean_up(self) -> None:
        if os.path.exists(self.scene_copy) and ".synapse_" in os.path.basename(self.scene_copy):
            try:
                os.remove(self.scene_copy)
            except OSError:
                pass
