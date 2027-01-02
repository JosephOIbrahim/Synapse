"""Detached native TOPs backend. Public methods perform no HOM/Qt/model calls."""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import uuid

from . import package as pkg
from . import report
from .models import FarmError
from .package import (FRAME_LIMIT_SECONDS, QUALIFIED_BUILD, atomic_json, isolated_environment,
                      owned_path, process_identity, profile_settings, read_json, scene_refusal,
                      validate_local_plan)


_WINDOWS = os.name == "nt"
# Measured on Windows (2026-12-26, one run per length). The job's TEMP folder, where Houdini adds a
# "houdini_temp" of its own: from 222 to 234 characters renders were good, at 235 husk wrote a broken picture
# and reported success. The worker's own folder, which is shorter: 246 fails, and from 248 starting the worker
# never returns. The ten characters of room below 234 are a guess: the temporary file's name may vary in length.
MAX_JOB_PATH = 224


def _file_version(path):
    """An executable's own version ("22.0.400"), Windows only."""
    if os.name != "nt":
        return None
    import ctypes
    api = ctypes.windll.version
    size = api.GetFileVersionInfoSizeW(str(path), None)
    data = ctypes.create_string_buffer(size) if size else None
    pointer, count = ctypes.c_void_p(), ctypes.c_uint()
    if (not size or not api.GetFileVersionInfoW(str(path), 0, size, data) or
            not api.VerQueryValueW(data, "\\", ctypes.byref(pointer), ctypes.byref(count))):
        return None
    fixed = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_uint32))
    # SideFX encodes 22.0.400 as Windows file version 22.0.0.400.
    return "{}.{}.{}".format(fixed[2] >> 16, fixed[2] & 65535, fixed[3] & 65535)


def install_build(hfs):
    """The build of an installation: its executable, else its folder name, else None."""
    hfs = Path(hfs)
    found = _file_version(hfs / "bin/houdini.exe")
    if found:
        return found
    named = re.search(r"(\d+\.\d+\.\d+)$", hfs.name)
    return named.group(1) if named else None


class NativeTopsBackend:
    """Build-pinned Karma CPU profile with durable, independently owned processes."""

    def __init__(self, hfs=None):
        self.hfs = Path(hfs or os.environ.get("SYNAPSE_FARM_HFS") or
                        "C:/Program Files/Side Effects Software/Houdini " + QUALIFIED_BUILD)
        self.driver = Path(__file__).with_name("native_driver.py")
        self._children = {}

    @staticmethod
    def _cancel_requested(plan, job_dir):
        marker = Path(job_dir) / "cancel-request.json"
        if not marker.is_file():
            return False
        cancel = read_json(marker)
        return (cancel.get("request_id") == plan["request_id"] and
                cancel.get("plan_digest") == plan["digest"])

    def _reap_children(self):
        for pid, child in tuple(self._children.items()):
            if child.poll() is not None:
                self._children.pop(pid, None)

    def capabilities(self):
        required = [self.hfs / "bin/hython.exe", self.hfs / "bin/husk.exe",
                    self.hfs / "python313/python.exe",
                    self.hfs / "houdini/python3.13libs/pdgjob/topcook.py"]
        missing = [str(path) for path in required if not path.is_file()]
        installed = install_build(self.hfs) if not missing else None
        available = _WINDOWS and not missing and installed == QUALIFIED_BUILD
        local_reason = ("Houdini {} files found. Preparation checks the runtime, license, "
                        "and portable scene. Karma CPU; per job: 2 threads, 1 task at a time; "
                        "120 frames, 2048 pixels, 128 samples maximum; one hour per frame.").format(QUALIFIED_BUILD)
        workstation_reason = ("Houdini {} files found. Karma XPU on this workstation's GPU (Karma uses its CPU device "
                              "when no GPU is available); per job: all CPU threads, 1 task at a time; 120 frames, "
                              "2048 pixels, 128 samples maximum; one hour per frame.").format(QUALIFIED_BUILD)
        if not available:
            local_reason = "This local profile needs the qualified Windows Houdini {} installation.".format(QUALIFIED_BUILD)
            workstation_reason = "The workstation profile needs the qualified Windows Houdini {} installation.".format(QUALIFIED_BUILD)
            if _WINDOWS and not missing:
                found = ("The installation found is Houdini {}.".format(installed) if installed
                         else "The version of the installation found could not be read.")
                local_reason, workstation_reason = local_reason + " " + found, workstation_reason + " " + found
        return {"build": QUALIFIED_BUILD, "installed_build": installed, "profiles": [
            {"id": "local", "label": "This computer", "available": available,
             "reason": local_reason, "missing": missing, "qualification": "bounded_preview",
             "limits": {"max_frames": 120, "max_width": 2048, "max_height": 2048,
                        "max_samples": 128, "frame_timeout_seconds": FRAME_LIMIT_SECONDS,
                        "threads": 2, "concurrent_tasks": 1}},
            {"id": "hqueue", "label": "Render farm", "available": False,
             "reason": "HQueue server, workers, shared storage and license concurrency have not been configured and qualified. No farm submission is available."},
            {"id": "workstation", "label": "This workstation (GPU)", "available": available,
             "reason": workstation_reason, "missing": missing, "qualification": "workstation",
             "limits": {"max_frames": 120, "max_width": 2048, "max_height": 2048,
                        "max_samples": 128, "frame_timeout_seconds": FRAME_LIMIT_SECONDS,
                        "threads": "all", "concurrent_tasks": 1, "renderer": "Karma XPU"}}],
            "license_entitlement": "checked when a detached process starts; farm concurrency unknown"}

    @staticmethod
    def folder_refusal(job_dir):
        """Why this render's own folders are too long for Windows, or None. Measures the real TEMP folder
        the job would get, so a mapped drive counts with the path behind it."""
        if not _WINDOWS:
            return None
        temp = str(Path(job_dir).resolve() / "native" / ("0" * 32) / "runtime" / "temp")
        over = len(temp.encode("utf-16-le", "surrogatepass")) // 2 - MAX_JOB_PATH
        if over <= 0:
            return None
        return ("The destination folder's path is too long for Windows once SYNAPSE adds its own folders. "
                "Choose a destination at least {} character{} shorter. Nothing was started.".format(
                    over, "" if over == 1 else "s"))

    def _launch(self, phase, plan, job_dir, record=None):
        self._reap_children()
        try:
            too_long = self.folder_refusal(job_dir)
            if too_long:
                raise ValueError(too_long)
            validate_local_plan(plan)
            # A profile without an id is the local profile (its historical first position).
            chosen = next((p for p in self.capabilities()["profiles"]
                           if p.get("id", "local") == plan["profile_id"]), {})
            if not chosen.get("available"):
                raise ValueError(chosen.get("reason") or "This render profile is unavailable.")
            refusal = scene_refusal(plan.get("source_hip", "")) if phase == "prepare" else None
            if refusal:
                raise ValueError(refusal)
        except ValueError as exc:
            return {"state": "failed", "note": str(exc), "verified_frames": [], "outputs": []}
        root = Path(job_dir).resolve()
        if self._cancel_requested(plan, root):
            return {"state": "cancelled", "note": "This request was cancelled before process admission.",
                    "verified_frames": [], "outputs": []}
        token = uuid.uuid4().hex
        operation = root / "native" / token
        operation.mkdir(parents=True, exist_ok=False)
        limit = plan.get("time_limit_minutes", 60) * 60
        phase_timeout = min(limit, 7200) if phase == "prepare" else limit
        prior = (record or {}).get("metadata", {})
        config = {"phase": phase, "plan": plan, "token": token,
                  "job_dir": str(root), "hfs": str(self.hfs),
                  "timeout_seconds": phase_timeout,
                  "attempt": (record or {}).get("attempt", 1),
                  "manifest_digest": prior.get("package_digest")}
        atomic_json(operation / "config.json", config)
        settings = profile_settings(plan["profile_id"])
        env = isolated_environment(self.hfs, operation / "runtime", threads=settings["threads"],
                                   shared_xpu_cache=settings.get("shared_xpu_cache", False))
        command = [str(self.hfs / "python313/python.exe"), "-B", str(self.driver),
                   "supervise", str(operation / "config.json")]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            with (operation / "supervisor.stdout.log").open("wb") as out, (operation / "supervisor.stderr.log").open("wb") as err:
                child = subprocess.Popen(command, cwd=str(operation), env=env,
                                         stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                         creationflags=creationflags, close_fds=True)
            self._children[child.pid] = child
        except Exception as exc:
            return {"state": "failed", "note": "The detached process could not start: " + str(exc),
                    "verified_frames": [], "outputs": []}
        try:
            identity = process_identity(child.pid)
        except Exception:
            # Popen already admitted a process. Preserve its token and receipts;
            # identity lookup failure must never turn into an absent launch.
            identity = None
        metadata = dict(prior)
        metadata.update({"native_token": token, "native_phase": phase,
                         "native_operation": str(operation.relative_to(root)).replace("\\", "/"),
                         "supervisor": identity or {"pid": child.pid, "alive": None},
                         "started_at": time.time(), "timeout_seconds": phase_timeout})
        return {"state": "preparing" if phase == "prepare" else "rendering",
                "note": "Preparing the frozen scene and visible TOP graph." if phase == "prepare" else "Rendering the frozen TOP graph in a separate process.",
                "backend_id": "local:{}:{}".format(child.pid, token),
                "verified_frames": [], "outputs": [], "total_frames": len(plan["frames"]),
                "metadata": metadata}

    def prepare(self, plan, job_dir):
        return self._launch("prepare", plan, job_dir)

    def submit(self, plan, job_dir, record):
        if not record.get("metadata", {}).get("package_digest"):
            return {"state": "failed", "note": "The frozen package is not ready for submission.",
                    "verified_frames": [], "outputs": []}
        result = self._launch("render", plan, job_dir, record)
        if result["state"] == "failed" and record.get("attempt", 1) > 1:
            # Finished frames of an earlier run outlive a run that could not start.
            return self._on_disk(plan, job_dir, record["metadata"], "worker", result["note"])
        return dict(result, metadata=self._with_progress(plan, job_dir, result["metadata"])) if result["state"] == "rendering" else result

    @staticmethod
    def _with_progress(plan, job_dir, meta):
        """With the frames that are written and checked by now. A count that can't be read is left out, not zero."""
        meta = {key: value for key, value in meta.items() if key != "progress"}
        try:
            meta["progress"] = report.progress(job_dir, plan, read_json(Path(job_dir) / "package.json"))
        except (OSError, ValueError, KeyError, TypeError):
            meta["progress"] = None
        return meta

    def preflight(self, plan, job_dir):
        """Why this render can't start right now, or None. Nothing is started or changed."""
        if "purpose" not in plan:
            return ("It was prepared before final renders were checked for stand-ins. Prepare it again.")
        reading = pkg.memory()
        if reading:
            free, needed = reading[0], int(pkg.memory_floor(reading[1]) * 1.25)
            if free < needed:
                return "Only {} of memory is free and a render needs {}. Close something and try again.".format(
                    report.size(free), report.size(needed))
        free = shutil.disk_usage(str(job_dir)).free
        if free < pkg.DRIVE_RESERVE_BYTES + pkg.largest_frame(plan):
            return "The drive has {} free and a render leaves at least {} free.".format(
                report.size(free), report.size(pkg.DRIVE_RESERVE_BYTES))
        used = pkg.folder_bytes(job_dir)
        if used + pkg.largest_frame(plan) >= plan["disk_limit_gb"] * 1024 ** 3:
            return "Its folder already holds {} and its disk limit is {} GB. Prepare it again with a higher limit.".format(
                report.size(used), plan["disk_limit_gb"])
        return None

    def running(self, plan, job_dir):
        """True while a render of this request has a live controller, or was launched seconds ago."""
        for path in (Path(job_dir) / "native").glob("*/config.json"):
            try:
                config = read_json(path)
                if config.get("phase") != "render" or (path.parent / "status.json").is_file():
                    continue
                if not (path.parent / "supervisor.json").is_file():
                    if time.time() - path.stat().st_mtime < 120:
                        return True
                    continue
                if self._alive(read_json(path.parent / "supervisor.json").get("identity") or {}) is not False:
                    return True
            except (OSError, ValueError):
                continue
        return False

    @staticmethod
    def _alive(owner, started=None):
        """True or False when this computer can prove it, else None."""
        current = process_identity(owner.get("pid", -1))
        if current is None:
            booted = pkg.booted_at()
            return False if started and booted and started < booted else None
        return bool(current.get("alive") and current.get("birth") == owner.get("birth"))

    def _on_disk(self, plan, job_dir, metadata, stop=None, note=None, **run):
        """The render's outcome worked out again from its files as they are now."""
        manifest = pkg.verify_manifest(job_dir, plan, metadata.get("package_digest"))
        told = metadata.get("report") or {}
        facts = {"started": told.get("started"), "ended": told.get("ended"),
                 "lowest_memory": told.get("lowest_free_memory"), **run}
        result = report.result(job_dir, plan, manifest, stop or told.get("stop", "worker"),
                               told.get("stop_note", "") if note is None else note, **facts)
        result["metadata"] = {**metadata, **result["metadata"]}
        return result

    def survey(self, plan, job_dir, record):
        """Look at an ended render's pictures again. Never starts work."""
        return self._on_disk(plan, job_dir, record["metadata"])

    def _interrupted(self, plan, job_dir, meta, operation):
        """A power cut or a killed controller: what it finished, or None if that can't be proved.

        Windows closes the render's process group with its controller, so a dead controller
        means nothing is still rendering. Elsewhere that isn't certain.
        """
        if not _WINDOWS or meta.get("native_phase") != "render":
            return None
        if self._cancel_requested(plan, job_dir):
            return {"state": "cancelled", "note": "The render stopped with its controller and this request is cancelled.",
                    "verified_frames": [], "outputs": [], "metadata": meta}
        times = [path.stat().st_mtime for path in (operation / "frames").glob("*.json")]
        try:
            return self._on_disk(plan, job_dir, meta, "interrupted", "", started=meta.get("started_at"),
                                 ended=max(times) if times else None, lowest_memory=None)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):      # its package is gone or differs: nothing can be proved
            return None

    def _recover_metadata(self, plan, job_dir, record):
        meta = dict(record.get("metadata", {}))
        rendering = record.get("submission_attempted") or record.get("state") in (
            "rendering", "verifying", "submitting", "submission_uncertain", "complete", "incomplete")
        if record.get("state") in ("cancel_requested", "status_unavailable", "cancelled", "failed"):
            rendering = rendering or meta.get("native_phase") == "render"
        phase = "render" if rendering else "prepare"

        def matches(config, operation):
            saved = config["plan"]
            if (saved.get("request_id") != plan["request_id"] or
                    saved.get("digest") != plan["digest"] or config.get("phase") != phase or
                    config.get("token") != operation.name or
                    config.get("attempt", 1) != record.get("attempt", 1) or
                    Path(config["job_dir"]).resolve() != Path(job_dir).resolve()):
                return False
            validate_local_plan(saved)
            return True

        # A lost submit acknowledgment commonly leaves the old prepare metadata
        # in the journal. Reuse it only when it identifies the current phase.
        if (meta.get("native_operation") and meta.get("native_token") and
                meta.get("native_phase") == phase):
            try:
                operation = self._operation(job_dir, {"metadata": meta})
                if matches(read_json(operation / "config.json"), operation):
                    return meta
            except (OSError, ValueError, KeyError, TypeError):
                pass
        native = Path(job_dir) / "native"
        candidates = []
        if native.is_dir() and not native.is_symlink():
            for operation in native.iterdir():
                if operation.is_symlink() or not operation.is_dir():
                    continue
                try:
                    config = read_json(operation / "config.json")
                    if not matches(config, operation):
                        continue
                    try:
                        owner = read_json(operation / "supervisor.json")
                    except (OSError, ValueError):
                        owner = None
                    candidates.append((operation, config, owner))
                except (OSError, ValueError, KeyError, TypeError):
                    continue
        if len(candidates) != 1:
            raise ValueError("Native launch recovery is ambiguous or has no durable process admission. No job will be relaunched.")
        operation, config, owner = candidates[0]
        if (not owner or owner.get("token") != config["token"] or
                owner.get("plan_digest") != plan["digest"] or not isinstance(owner.get("identity"), dict)):
            raise ValueError("The possible native launch has no durable process admission. No job will be relaunched.")
        meta.update({"native_operation": str(operation.relative_to(Path(job_dir))).replace("\\", "/"),
                     "native_token": config["token"], "native_phase": config["phase"],
                     "supervisor": owner["identity"], "timeout_seconds": config["timeout_seconds"],
                     "started_at": owner.get("started_at"), "recovered_from_native_receipt": True})
        if config.get("manifest_digest"):
            meta["package_digest"] = config["manifest_digest"]
        return meta

    def _operation(self, job_dir, record):
        meta = record.get("metadata", {})
        relative = meta.get("native_operation")
        token = meta.get("native_token")
        if not relative or not token:
            raise ValueError("The saved native process identity is unavailable.")
        path = owned_path(job_dir, relative)
        if path.name != token or path.parent.name != "native":
            raise ValueError("The native operation identity is invalid.")
        return path

    def poll(self, plan, job_dir, record):
        self._reap_children()
        try:
            meta = self._recover_metadata(plan, job_dir, record)
            operation = self._operation(job_dir, {"metadata": meta})
        except ValueError as exc:
            return {"state": "status_unavailable", "note": str(exc), "verified_frames": []}
        status_path = operation / "status.json"
        alive = None if status_path.is_file() else self._alive(meta.get("supervisor", {}), meta.get("started_at"))
        # Read after the process check: a controller writes its last receipt and then exits.
        if status_path.is_file():
            status = read_json(status_path)
            if (status.get("token") != meta["native_token"] or
                    status.get("plan_digest") != plan["digest"]):
                raise ValueError("The native receipt belongs to another request.")
            if status.get("state") in ("prepared", "complete", "incomplete", "failed", "cancelled", "status_unavailable"):
                meta.update(status.get("metadata", {}))
                result = {k: status[k] for k in ("state", "note", "verified_frames", "outputs", "verification") if k in status}
                if (status.get("state") != "status_unavailable" and
                        self._cancel_requested(plan, job_dir)):
                    # The supervisor publishes terminal receipts only after its
                    # worker exits and its owned descendant group is closed.
                    # A late cancel therefore converges without accepting a
                    # completion that raced the core's cancellation fence.
                    result = {"state": "cancelled", "note": "The owned processes have stopped and this request is cancelled.",
                              "verified_frames": [], "outputs": []}
                if result["state"] in ("complete", "incomplete") and meta.get("report"):
                    # Hours may have passed since that receipt; report the files as they are now.
                    result = self._on_disk(plan, job_dir, meta)
                    meta = result["metadata"]
                result["metadata"] = meta
                result["backend_id"] = "local:{}:{}".format(meta.get("supervisor", {}).get("pid"), meta["native_token"])
                return result
        ended = self._interrupted(plan, job_dir, meta, operation) if alive is False else None
        if ended:
            return ended
        if not alive:
            return {"state": "status_unavailable", "note": "The detached controller is unavailable without a final receipt. Outputs remain unverified; this request will not be resubmitted automatically.",
                    "verified_frames": [], "metadata": meta}
        if meta["native_phase"] == "render":
            meta = self._with_progress(plan, job_dir, meta)
        state = "cancel_requested" if (operation / "cancel.json").exists() else (
            "preparing" if meta["native_phase"] == "prepare" else "rendering")
        return {"state": state, "note": "Cancellation requested; waiting for the owned processes to stop." if state == "cancel_requested" else (
                    "Preparing the frozen scene and visible TOP graph." if state == "preparing" else "Rendering the frozen TOP graph."),
                "verified_frames": [], "metadata": meta}

    def cancel(self, plan, job_dir, record):
        pkg_cancel = {"request_id": plan["request_id"], "plan_digest": plan["digest"]}
        atomic_json(Path(job_dir) / "cancel-request.json", pkg_cancel)
        try:
            meta = self._recover_metadata(plan, job_dir, record)
        except ValueError:
            return {"state": "cancel_requested", "cancellation_delivered": True,
                    "note": "The stop request was delivered; process admission could not be confirmed.",
                    "verified_frames": record.get("verified_frames", []), "metadata": record.get("metadata", {})}
        record = dict(record, metadata=meta)
        operation = self._operation(job_dir, record)
        atomic_json(operation / "cancel.json", {"token": meta["native_token"],
                                                "plan_digest": plan["digest"]})
        status = self.poll(plan, job_dir, record)
        if status.get("state") == "cancelled":
            return dict(status, cancellation_delivered=True)
        return {"state": "cancel_requested", "cancellation_delivered": True,
                "note": "Cancellation requested for this render's owned processes.",
                "verified_frames": record.get("verified_frames", []), "metadata": record.get("metadata", {})}
