"""Run in Houdini, not by pytest: does a cache started by prompt really work?

    hython tests/assay_h22_sim_cache.py [result.json]

Builds a small moving box in a temporary folder, never in an artist's scene, and checks
what the unit tests can't: the background cook writes the right files, the scene copy
is found and removed, the scene keeps its name and its unsaved changes, a second run
takes a new version, old files are replaced only after a yes, and stop works.
Exit code 0 only when every check passed.
"""
import json
import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))

try:
    import hou
except ImportError:
    print("NOT RUN: this needs hython")
    sys.exit(2)

from synapse.sims import cache_control as C  # noqa: E402

CHECKS = []


def check(what, ok, seen=None):
    CHECKS.append({"check": what, "ok": bool(ok), "seen": seen})
    print(("ok    " if ok else "FAIL  ") + what + ("" if ok else f"  -> {seen}"))


def wait(path, seconds=240):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        out = C.status(path)
        if out["state"] != "running":
            return out
        time.sleep(0.5)
    return C.status(path)


def cooking(path):
    context = hou.node(path + "_synapse_cache/write_cache").getPDGGraphContext()
    return bool(context is not None and context.cooking)


def run(folder):
    scene = os.path.join(folder, "crate.hip").replace("\\", "/")
    hou.hipFile.save(scene)
    geo = hou.node("/obj").createNode("geo", "crate")
    box = geo.createNode("box")
    box.parm("tx").setExpression("$F")
    cache = geo.createNode("filecache::2.0", "fall_cache")
    cache.setInput(0, box)
    for name in ("f1", "f2", "f3"):
        cache.parm(name).deleteAllKeyframes()
    cache.parmTuple("f").set((1, 6, 1))
    path = cache.path()

    out = C.start(path)
    check("asks first", out["state"] == "needs_yes", out)
    check("asking wrote nothing", os.listdir(folder) == ["crate.hip"], os.listdir(folder))
    unsaved = hou.hipFile.hasUnsavedChanges()
    out = C.start(path, True)
    check("starts on a yes", out["state"] == "running", out)
    check("the scene keeps its name", hou.hipFile.path() == scene, hou.hipFile.path())
    check("unsaved changes stay unsaved", unsaved and hou.hipFile.hasUnsavedChanges(), unsaved)
    first = wait(path)
    check("finishes with every frame", first["state"] == "complete"
          and first["frames_written"] == 6, first)
    target = os.path.dirname(cache.parm("sopoutput").eval())
    names = sorted(os.listdir(target)) if os.path.isdir(target) else []
    check("done means the cook has closed", not cooking(path))
    check("six files in the scene's own folder", len(names) == 6, names)
    backup = os.path.join(folder, "backup")
    left = os.listdir(backup) if os.path.isdir(backup) else []
    check("the scene copy is removed", left == [], left)
    if names:
        size = hou.Geometry()
        size.loadFromFile(os.path.join(target, names[-1]))
        check("the last file holds the last frame",
              abs(size.boundingBox().center()[0] - 6) < 0.01, str(size.boundingBox()))

    C.set_mode(path, "auto")
    box.geometry()
    out = C.run_automatic(path)
    check("automatic starts without a question", out["state"] == "running", out)
    second = wait(path)
    check("a second run takes version 2", second["state"] == "complete"
          and second.get("version") == 2, second)

    cache.parm("enableversion").set(0)
    C.start(path, True)
    check("an unversioned run finishes", wait(path)["state"] == "complete", C.status(path))
    out = C.run_automatic(path)
    check("automatic asks before replacing files", out["state"] == "needs_yes"
          and out["overwrites"] == 6, out)
    C.start(path, True)
    again = wait(path)
    check("a yes really rewrites them", again["state"] == "complete", again)

    cache.parm("enableversion").set(1)
    cache.parmTuple("f").set((1, 5000, 1))
    C.start(path)
    C.start(path, True)
    time.sleep(8)
    out = C.stop(path)
    check("stop is taken", out["ok"] and (out["state"] == "stopped" or "Stopping" in out["says"]), out)
    out = wait(path)
    check("a stopped job ends as stopped", out["state"] == "stopped", out)
    check("stopped means the cook has closed", not cooking(path))
    count = C.status(path)["frames_written"]
    time.sleep(5)
    stamp = len(C._JOBS[path].plan.files())
    check("nothing more is written after stop", stamp <= count + 1, [count, stamp])


def main():
    folder = tempfile.mkdtemp(prefix="synapse_cache_")
    try:
        run(folder)
    except Exception as exc:  # noqa: BLE001
        check("ran to the end", False, f"{type(exc).__name__}: {exc}")
    finally:
        hou.hipFile.clear(suppress_save_prompt=True)
        shutil.rmtree(folder, ignore_errors=True)
    passed = bool(CHECKS) and all(c["ok"] for c in CHECKS)
    if len(sys.argv) > 1:
        with open(sys.argv[1], "w", encoding="utf-8") as fh:
            json.dump({"houdini": hou.applicationVersionString(), "passed": passed,
                       "checks": CHECKS}, fh, indent=2, default=str)
    print(f"{hou.applicationVersionString()}: {'PASSED' if passed else 'FAILED'}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
