"""Simulation caches a prepared render reads, and whether each still matches the scene.

Runs in the render worker, on the frozen copy of the scene. Which caches count is measured:
a cache node that plays files from disk and that Houdini cooked for these frames. Whether one
is outdated is the smart cache's own answer (``sims.cache_control.check``), which reads
settings and cooks nothing. Only File Cache and Vellum I/O nodes are looked at.
"""
from __future__ import annotations

from pathlib import Path
import sys

GOOD = "up_to_date"
# Nothing usable at the path, or files that no longer match: the picture would be wrong.
_REFUSED = {"out_of_date", "moved", "not_cached"}
# Only some frames are there: it depends on which ones this render needs.
_PARTLY = {"incomplete", "other_frames"}
SCOPE = "Files that other nodes read are not checked."


def _smart_cache():
    """The smart cache. The worker runs as a plain script, so SYNAPSE's folder is added last."""
    root = str(Path(__file__).resolve().parents[2])
    if root not in sys.path:
        sys.path.append(root)
    from synapse.sims import cache_control, cache_job
    return cache_control.check, cache_job.is_file_cache


def _plays_files(node):
    parm = node.parm("loadfromdisk")
    return parm is not None and bool(parm.eval()) and not node.isBypassed()


def _cooked(node):
    """Whether Houdini cooked this node, or something inside it, since the scene was loaded."""
    return node.cookCount() > 0 or any(n.cookCount() > 0 for n in node.allSubChildren())


def read(hou, frames):
    """``[{"path", "state", "says", "refused"}]`` for the caches cooked so far, by path."""
    check, is_file_cache = _smart_cache()
    # Found before the first check: reading a cache's settings could cook one that isn't used.
    used = [n.path() for n in hou.node("/").allSubChildren() if is_file_cache(n) and _plays_files(n) and _cooked(n)]
    found = []
    for path in sorted(used):
        said = check(path, hou_module=hou)
        gone = set(said.get("missing") or ()) & set(frames)
        found.append({"path": path, "state": said["state"], "says": _short(said["says"], path),
                      "refused": said["state"] in _REFUSED or said["state"] in _PARTLY and bool(gone)})
    return found


def _short(says, path, most=300):
    says = says[len(path) + 2:] if says.startswith(path + ": ") else says
    return says if len(says) <= most else says[:most - 3].rstrip() + "..."


def refusal(found):
    bad = [f for f in found if f["refused"]]
    more = " And {} more.".format(len(bad) - 3) if len(bad) > 3 else ""
    return ("This final render was not prepared: it would use {} that {} not match the scene. {}{} "
            "Cache again, save the scene and prepare it again. If the cache was made after the last save, "
            "saving is enough. A render marked as a preview may use it as it is.".format(
                "a cache" if len(bad) == 1 else "{} caches".format(len(bad)), "does" if len(bad) == 1 else "do",
                " ".join("{}: {}".format(f["path"], f["says"]) for f in bad[:3]), more))


def lines(found, most=5):
    """For the report and the question before a render: each cache that isn't known to be good, by name."""
    if not found:
        return ["Simulation caches: none were used. " + SCOPE]
    good = [f for f in found if f["state"] == GOOD]
    other = [f for f in found if f["state"] != GOOD]
    out = ["Simulation caches: {} of {} match{} the scene. {}".format(
        len(good), len(found), "es" if len(good) == 1 else "", SCOPE)]
    out += ["  {}: {}".format(f["path"], f["says"]) for f in other[:most]]
    if len(other) > most:
        out.append("  And {} more.".format(len(other) - most))
    return out
