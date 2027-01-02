"""Immutable local render-package utilities. Importable without Houdini."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import time
import uuid

QUALIFIED_BUILD = "22.0.508"
MAX_LOCAL_FRAMES = 120
MAX_LOCAL_DIMENSION = 2048
MAX_LOCAL_SAMPLES = 128
# One frame may take this long; the job's own time limit bounds the rest.
FRAME_LIMIT_SECONDS = 3600
# Kept free on the output drive, whatever the job's own disk limit says.
DRIVE_RESERVE_BYTES = 10 * 1024 ** 3
PURPOSES = ("final", "preview")


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False,
                      ensure_ascii=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def atomic_json(path, value):
    atomic_text(path, canonical(value))


def atomic_text(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    with temporary.open("x", encoding="utf-8") as stream:
        stream.write(value)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(str(temporary), str(path))


def read_json(path):
    with Path(path).open("r", encoding="utf-8") as stream:
        return json.load(stream)


_SAVE_VERSION = re.compile(rb"_HIP_SAVEVERSION\s*=\s*['\"]?(\d+\.\d+\.\d+)")


def scene_build(path):
    """The Houdini build a scene file says it was saved with, or None.

    Houdini writes ``_HIP_SAVEVERSION`` among the variables near the file's start.
    """
    try:
        with Path(path).open("rb") as stream:
            found = _SAVE_VERSION.search(stream.read(4 * 1024 * 1024))
    except OSError:
        return None
    return found.group(1).decode("ascii") if found else None


def scene_refusal(path, session_build=None):
    """Why this scene may not go to the render worker, or None.

    ``session_build`` stands in when the file does not say and is the open scene.
    """
    build = scene_build(path) or session_build
    if not build or build == QUALIFIED_BUILD:
        return None
    return ("This scene was saved in Houdini {}; the render worker runs {}. "
            "Nothing was started.".format(build, QUALIFIED_BUILD))


def owned_path(root, relative):
    root = Path(root).resolve()
    path = (root / relative).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        raise ValueError("A package path leaves this request's folder.")
    if path == root or Path(root / relative).is_symlink():
        raise ValueError("A package entry must name an owned regular file.")
    return path


def file_receipt(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("Required regular file is missing: " + path.name)
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
        after = os.fstat(stream.fileno())
    current = path.stat()
    key = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)
    if not after.st_size or key(before) != key(after) or key(after) != key(current):
        raise ValueError("Required file changed while reading: " + path.name)
    return {"sha256": sha.hexdigest(), "size": after.st_size,
            "mtime_ns": after.st_mtime_ns}


def frozen_copy(source, destination, expected_sha256=None):
    source, destination = Path(source), Path(destination)
    before = file_receipt(source)
    if expected_sha256 is not None and before["sha256"] != expected_sha256:
        raise ValueError("The saved scene changed after the plan was created. Prepare again.")
    if destination.exists():
        raise ValueError("The immutable snapshot destination already exists.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as src, destination.open("xb") as dst:
        shutil.copyfileobj(src, dst, length=1024 * 1024)
        dst.flush()
        os.fsync(dst.fileno())
    after, copied = file_receipt(source), file_receipt(destination)
    if before != after or copied["sha256"] != before["sha256"]:
        raise ValueError("An input changed during its snapshot. Prepare again.")
    return copied


# Render profiles this installation can run (R-2, 2026-09-30). Both share the bounded limits below; they differ
# in renderer, CPU threads and XPU caches. 'local' is the qualified preview profile and stays exactly as it was.
# 'shared_xpu_cache' (XPUCACHE, 2026-09-30): the workstation worker reuses this machine's Karma XPU caches, so the
# GPU joins each frame instead of leaving it to the CPU device (see machine_xpu_caches).
PROFILES = {
    "local": {"label": "local", "renderer": "BRAY_HdKarma", "renderer_name": "Karma CPU", "threads": 2},
    "workstation": {"label": "workstation", "renderer": "BRAY_HdKarmaXPU", "renderer_name": "Karma XPU", "threads": 0,
                    "shared_xpu_cache": True},
}


def profile_settings(profile_id):
    """Renderer and thread settings for a named profile; ValueError for anything not in PROFILES."""
    if profile_id not in PROFILES:
        raise ValueError("HQueue is not configured and qualified for this installation.")
    return dict(PROFILES[profile_id])


def folder_bytes(root):
    """Bytes of the regular files under a job folder. Files that vanish meanwhile don't count."""
    total = 0
    for folder, _, names in os.walk(str(root)):
        for name in names:
            try:
                total += os.lstat(os.path.join(folder, name)).st_size
            except OSError:
                pass
    return total


def memory():
    """``(free, total)`` bytes of this computer's memory, or None when it can't be read."""
    if os.name == "nt":
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32)] + [
                (name, ctypes.c_uint64) for name in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile",
                                                     "ullAvailPageFile", "ullTotalVirtual", "ullAvailVirtual",
                                                     "ullAvailExtendedVirtual")]
        status = Status()
        status.dwLength = ctypes.sizeof(status)
        if not ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
        return int(status.ullAvailPhys), int(status.ullTotalPhys)
    try:
        lines = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
        return tuple(int(lines[key].split()[0]) * 1024 for key in ("MemAvailable", "MemTotal"))
    except (OSError, KeyError, ValueError):
        return None


def booted_at():
    """When this computer last started, or None. Windows only."""
    if os.name != "nt":
        return None
    import ctypes
    tick = ctypes.WinDLL("kernel32").GetTickCount64
    tick.restype = ctypes.c_uint64
    return time.time() - tick() / 1000


def memory_floor(total):
    """A render stops below this much free memory: 15% of the computer, 20 GB at most.

    The local model server stops itself under 16 GB free; on a 128 GB computer this keeps 19 GB.
    """
    return min(20 * 1024 ** 3, int(total * 0.15))


def largest_frame(plan):
    """Upper bound for one RGBA picture: four uncompressed 32-bit floats a pixel, plus headers."""
    return plan["width"] * plan["height"] * 16 + 1024 ** 2


def validate_local_plan(plan):
    name = profile_settings(plan.get("profile_id"))["label"]
    frames = plan.get("frames", [])
    if len(frames) > MAX_LOCAL_FRAMES:
        raise ValueError("That is {} frames, and SYNAPSE renders up to {} at a time. Choose fewer, and the rest after it.".format(
            len(frames), MAX_LOCAL_FRAMES))
    if (not frames or
            any(type(f) is not int for f in frames) or sorted(set(frames)) != frames):
        raise ValueError("The {} profile needs whole frame numbers in rising order, each once.".format(name))
    if any(type(plan.get(k)) is not int or not 1 <= plan[k] <= MAX_LOCAL_DIMENSION
           for k in ("width", "height")):
        raise ValueError("The {} profile is limited to 2048 by 2048 pixels.".format(name))
    if type(plan.get("samples")) is not int or not 1 <= plan["samples"] <= MAX_LOCAL_SAMPLES:
        raise ValueError("The {} profile accepts 1–128 samples.".format(name))
    if "purpose" in plan and plan["purpose"] not in PURPOSES:
        raise ValueError("A render is either final or a preview.")
    expected = digest({k: v for k, v in plan.items() if k != "digest"})
    if plan.get("digest") != expected:
        raise ValueError("The reviewed plan's digest does not match its contents.")


def seal_manifest(job_dir, manifest):
    root = Path(job_dir)
    records = []
    for relative in manifest.pop("file_paths"):
        path = owned_path(root, relative)
        records.append({"path": str(path.relative_to(root.resolve())).replace("\\", "/"),
                        **file_receipt(path)})
    manifest["files"] = sorted(records, key=lambda entry: entry["path"])
    manifest["manifest_digest"] = digest(manifest)
    atomic_json(root / "package.json", manifest)
    return manifest


def verify_manifest(job_dir, plan, expected_manifest_digest):
    root = Path(job_dir)
    manifest = read_json(root / "package.json")
    observed = digest({k: v for k, v in manifest.items() if k != "manifest_digest"})
    if (not expected_manifest_digest or observed != expected_manifest_digest or
            manifest.get("manifest_digest") != observed or
            manifest.get("plan_digest") != plan["digest"] or
            manifest.get("frames") != plan["frames"]):
        raise ValueError("The frozen package differs from the prepared plan.")
    seen = set()
    for entry in manifest.get("files", []):
        if entry["path"] in seen:
            raise ValueError("Duplicate immutable package entry.")
        seen.add(entry["path"])
        actual = file_receipt(owned_path(root, entry["path"]))
        if (actual["sha256"], actual["size"]) != (entry["sha256"], entry["size"]):
            raise ValueError("A frozen package input changed: " + entry["path"])
    if not seen or manifest.get("graph") not in seen:
        raise ValueError("The frozen TOP graph is missing from the package.")
    if [entry.get("frame") for entry in manifest.get("outputs", [])] != plan["frames"]:
        raise ValueError("The prepared output set differs from the requested frames.")
    for output in manifest["outputs"]:
        owned_path(root, output["path"])
    return manifest


def machine_xpu_caches(environ):
    """This machine's own Karma XPU caches, read from the artist host's environment.

    XPU needs both OptiX's module cache and the VEX code cache in houdini_temp before the GPU can join a frame.
    Interactive Houdini and long-lived husk runs complete those kernels. A one-frame husk exits before its slowest
    compiles finish, so a per-job cache, or any fresh one, never fills and the CPU device renders every frame
    (RC-2c, 2026-09-30: 0% GPU on all 120 frames; frame 1 took 40 s cold and 5.8 s at 64% GPU on these caches).
    Values the host doesn't have are left out, which keeps the isolated behaviour.
    """
    caches = {}
    optix = environ.get("OPTIX_CACHE_PATH") or ""
    if not optix and environ.get("LOCALAPPDATA"):
        optix = str(Path(environ["LOCALAPPDATA"]) / "NVIDIA" / "OptixCache")
    if optix:
        caches["OPTIX_CACHE_PATH"] = optix
    temp_dir = environ.get("HOUDINI_TEMP_DIR") or ""
    if not temp_dir or "$" in temp_dir:
        base = environ.get("TEMP") or environ.get("TMP") or ""
        temp_dir = str(Path(base) / "houdini_temp") if base else ""
    if temp_dir:
        caches["HOUDINI_TEMP_DIR"] = temp_dir
    return caches


def factory_packages(hfs):
    """The package folders that ship inside this Houdini, in the order it lists them (KineFX, APEX and others)."""
    root = Path(hfs) / "packages"
    return sorted((p.with_suffix("") for p in root.glob("*.json") if p.with_suffix("").is_dir()), reverse=True)


def isolated_environment(hfs, runtime_dir, threads=2, shared_xpu_cache=False, environ=None):
    """Allowlist the worker environment; never forward model/application credentials.

    ``threads`` caps HOUDINI_MAXTHREADS; 0 leaves it unset so Houdini uses every core (workstation profile).
    ``shared_xpu_cache`` points OPTIX_CACHE_PATH and HOUDINI_TEMP_DIR at this machine's own caches, read from
    ``environ`` (default: this process's environment). They hold compiled kernels, not credentials; TEMP, APPDATA,
    LOCALAPPDATA and the prefs stay isolated either way.
    """
    hfs, runtime_dir = Path(hfs), Path(runtime_dir)
    for name in ("prefs", "temp", "appdata", "localappdata"):
        (runtime_dir / name).mkdir(parents=True, exist_ok=True)
    keep = ("SystemRoot", "WINDIR", "COMSPEC", "COMPUTERNAME", "USERNAME",
            "ProgramData", "ProgramFiles", "ProgramFiles(x86)")
    env = {key: os.environ[key] for key in keep if key in os.environ}
    search = [str(hfs / "bin"), str(hfs / "python313")]
    search.append(str(Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32"))
    env.update({"PATH": os.pathsep.join(search), "HFS": str(hfs),
                # The skip keeps add-ons out but also drops Houdini's own packages. A scene using
                # KineFX or APEX then loads without those nodes and renders wrong, with no error.
                "HOUDINI_PATH": os.pathsep.join([p.as_posix() for p in factory_packages(hfs)] + ["&"]),
                "HOUDINI_PACKAGE_SKIP": "1",
                "HOUDINI_NO_ENV_FILE": "1",
                "HOUDINI_USER_PREF_DIR": str(runtime_dir / "prefs/houdini__HVER__"),
                "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
                "TEMP": str(runtime_dir / "temp"), "TMP": str(runtime_dir / "temp"),
                "USERPROFILE": str(runtime_dir), "APPDATA": str(runtime_dir / "appdata"),
                "LOCALAPPDATA": str(runtime_dir / "localappdata")})
    if threads:
        env["HOUDINI_MAXTHREADS"] = str(int(threads))
    if shared_xpu_cache:
        env.update(machine_xpu_caches(os.environ if environ is None else environ))
    return env


def process_identity(pid):
    """Query a PID without signal delivery; None means inaccessible/unknown."""
    if os.name != "nt":
        try:
            fields = Path("/proc/{}/stat".format(int(pid))).read_text().split()
            return {"pid": int(pid), "birth": fields[21], "alive": fields[2] != "Z"}
        except FileNotFoundError:
            return {"pid": int(pid), "alive": False}
        except OSError:
            return None
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    handle = kernel.OpenProcess(0x1000 | 0x100000, False, int(pid))
    if not handle:
        return {"pid": int(pid), "alive": False} if ctypes.get_last_error() == 87 else None
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            return None
        birth = (times[0].dwHighDateTime << 32) + times[0].dwLowDateTime
        return {"pid": int(pid), "birth": str(birth),
                "alive": kernel.WaitForSingleObject(handle, 0) == 258}
    finally:
        kernel.CloseHandle(handle)
