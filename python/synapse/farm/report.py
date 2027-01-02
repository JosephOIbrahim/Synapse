"""What a render job really left on disk, and the morning report about it.

The worker writes one receipt per frame after it has decoded the picture. Everything
here is worked out again from those receipts and the files themselves, so a killed
worker, a power cut or a deleted picture can't leave a claim behind. Python only.
"""
from __future__ import annotations

from pathlib import Path
import time

if __package__:
    from . import caches
    from . import package as pkg
    from . import stand_ins
else:  # run as a plain script by the detached supervisor
    import caches
    import package as pkg
    import stand_ins

STOPS = {
    "finished": "every frame was tried",
    "time": "the time limit was reached",
    "disk": "the disk limit for this render was reached",
    "drive_full": "the drive was nearly full",
    "memory": "the computer was running out of memory",
    "cancelled": "it was cancelled",
    "worker": "the render process ended early",
    "interrupted": "the computer or the render process stopped before it could close the job",
}


def write_frame(operation, plan, frame, **facts):
    pkg.atomic_json(Path(operation) / "frames" / "{}.json".format(frame),
                    {"plan_digest": plan["digest"], "frame": frame, "at": time.time(), **facts})


def frame_receipts(job_dir, plan):
    """Every receipt of this plan, oldest first, by frame."""
    found = {}
    for path in (Path(job_dir) / "native").glob("*/frames/*.json"):
        try:
            receipt = pkg.read_json(path)
        except (OSError, ValueError):
            continue
        if receipt.get("plan_digest") == plan["digest"] and receipt.get("frame") in plan["frames"]:
            found.setdefault(receipt["frame"], []).append(receipt)
    for receipts in found.values():
        receipts.sort(key=lambda r: r.get("at", 0))
    return found


def survey(job_dir, plan, manifest):
    """``{frame: {"state": done | failed | missing, ...}}`` from the files as they are now."""
    receipts, frames = frame_receipts(job_dir, plan), {}
    for output in manifest["outputs"]:
        frame, path = output["frame"], pkg.owned_path(job_dir, output["path"])
        mine = receipts.get(frame, [])
        done = [r for r in mine if r.get("state") == "done"]
        try:
            now = pkg.file_receipt(path) if done else None
        except (OSError, ValueError):
            now = None
        match = next((r for r in reversed(done) if now and
                      (r["sha256"], r["size"]) == (now["sha256"], now["size"])), None)
        if match:
            frames[frame] = {"state": "done", "seconds": match.get("seconds"), "output": {
                "frame": frame, "path": str(path), **now, "width": plan["width"],
                "height": plan["height"], "verified": True}}
        elif mine and mine[-1].get("state") == "failed":
            frames[frame] = {"state": "failed", "note": str(mine[-1].get("note", ""))[:300],
                             "seconds": mine[-1].get("seconds")}
        else:
            frames[frame] = {"state": "missing", "note": "its finished picture is gone or changed" if done else ""}
    return frames


def progress(job_dir, plan, manifest):
    """How far a running render is: pictures on disk, and how many of them were also opened and checked.
    Cheap enough for every look: sizes only, no checksum. What an earlier run finished counts too."""
    receipts, written, checked = frame_receipts(job_dir, plan), 0, 0
    for output in manifest["outputs"]:
        try:
            size = pkg.owned_path(job_dir, output["path"]).stat().st_size
        except OSError:
            continue
        written += size > 0
        checked += size > 0 and any(r.get("state") == "done" and r.get("size") == size for r in receipts.get(output["frame"], []))
    return {"written": written, "checked": checked, "total": len(plan["frames"])}


def spans(frames):
    """1-4, 7, 9-10"""
    runs = []
    for frame in sorted(frames):
        if runs and frame == runs[-1][1] + 1:
            runs[-1][1] = frame
        else:
            runs.append([frame, frame])
    return ", ".join(str(a) if a == b else "{}-{}".format(a, b) for a, b in runs)


def length(seconds):
    seconds = int(round(seconds))
    if seconds < 60:
        return "{} s".format(seconds)
    if seconds < 3600:
        return "{} min {:02d} s".format(seconds // 60, seconds % 60)
    return "{} h {:02d} min".format(seconds // 3600, seconds % 3600 // 60)


def size(count):
    return "{:.1f} GB".format(count / 1024 ** 3) if count >= 1024 ** 3 else "{:.1f} MB".format(count / 1024 ** 2)


def build(job_dir, plan, manifest, stop, note="", started=None, ended=None, lowest_memory=None):
    """The facts of this job as they stand on disk."""
    frames = survey(job_dir, plan, manifest)
    by = {state: sorted(f for f, v in frames.items() if v["state"] == state) for state in ("done", "failed", "missing")}
    seconds = sorted(v["seconds"] for v in frames.values() if v["state"] == "done" and v.get("seconds"))
    outputs = [frames[f]["output"] for f in by["done"]]
    folder = Path(job_dir) / "outputs"
    named = {Path(o["path"]).name for o in outputs}
    other = sorted(p.name for p in folder.iterdir() if p.name not in named) if folder.is_dir() else []
    return {"purpose": plan.get("purpose"), "total": len(plan["frames"]), **by,
            "notes": {str(f): frames[f]["note"] for f in by["failed"] + by["missing"] if frames[f].get("note")},
            "outputs": outputs, "stop": stop, "stop_note": note, "started": started, "ended": ended,
            "seconds_typical": seconds[len(seconds) // 2] if seconds else None,
            "seconds_slowest": seconds[-1] if seconds else None,
            "picture_bytes": sum(o["size"] for o in outputs), "folder_bytes": pkg.folder_bytes(job_dir),
            "lowest_free_memory": lowest_memory, "other_files": other[:20], "folder": str(folder),
            "stand_ins": manifest.get("stand_ins", []), "caches": manifest.get("caches", [])}


def text(facts):
    """The report an artist reads in the morning. Plain words, the outcome first."""
    clock = lambda t: time.strftime("%a %H:%M", time.localtime(t))
    preview = facts["purpose"] != "final"
    lines = ["PREVIEW RENDER, not a final" if preview else "FINAL RENDER", "",
             "{} of {} frames are finished and checked.".format(len(facts["done"]), facts["total"])]
    if facts["failed"]:
        lines.append("Failed: " + spans(facts["failed"]))
    if facts["missing"]:
        lines.append("Not rendered: " + spans(facts["missing"]))
    for frame, note in list(facts["notes"].items())[:5]:
        lines.append("  Frame {}: {}".format(frame, note))
    lines.append("It ended because {}.".format(STOPS.get(facts["stop"], facts["stop"])))
    if facts["stop_note"]:
        lines.append(facts["stop_note"])
    lines.append("")
    if facts["started"] and facts["ended"]:
        lines.append("Ran {} to {}, {}.".format(clock(facts["started"]), clock(facts["ended"]),
                                                length(facts["ended"] - facts["started"])))
    if facts["seconds_typical"]:
        lines.append("Time per frame: {} typical, {} slowest.".format(
            length(facts["seconds_typical"]), length(facts["seconds_slowest"])))
    lines.append("Pictures: {}. Whole render folder: {}.".format(size(facts["picture_bytes"]), size(facts["folder_bytes"])))
    if facts["lowest_free_memory"] is not None:
        lines.append("Lowest free memory: {}.".format(size(facts["lowest_free_memory"])))
    if facts["other_files"]:
        lines.append("Other files beside the pictures, not checked: " + ", ".join(facts["other_files"][:5]))
    lines.append("Folder: " + facts["folder"])
    lines.append("")
    if preview:
        held = facts["stand_ins"]
        lines.append("Stand-ins in this preview: " + (stand_ins.listed(held) + "." if held else "none found."))
    else:
        lines.append("Stand-ins: none found. " + stand_ins.BLIND_SPOT)
    lines += caches.lines(facts["caches"])
    return "\n".join(lines)


def result(job_dir, plan, manifest, stop, note="", **run):
    """The job's outcome with its report, as a backend state. Also writes ``REPORT.txt``."""
    facts = build(job_dir, plan, manifest, stop, note, **run)
    words, outputs = text(facts), facts.pop("outputs")
    path = Path(job_dir) / "REPORT.txt"
    pkg.atomic_text(path, words + "\n")
    whole = facts["done"] == plan["frames"]
    state = "complete" if whole else "incomplete"
    out = {"state": state, "verified_frames": facts["done"], "outputs": outputs,
           "note": ("Every requested frame passed native execution and full RGBA EXR verification." if whole else
                    "{} of {} frames are finished and kept. It ended because {}.".format(
                        len(facts["done"]), facts["total"], STOPS.get(stop, stop))),
           "metadata": {"report": facts, "report_text": words, "report_file": str(path)}}
    if whole:
        out["verification"] = {"verified": True, "frames": plan["frames"], "decoder": "OpenImageIO full decode"}
    return out
