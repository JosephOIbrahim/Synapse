"""What a smart cache reading adds to the artist's next save, Houdini 22.0.508, no window.

Run under scripts/run_sims_assays.ps1 -SmartHipOnly (throwaway prefs, temp $HIP, CPU
OpenCL, caches nothing). PC run 5 measured the sand scene at 236,237 bytes saved without a
reading and 356,027 after one. A reading syncs the delayed definitions of the locked assets
inside the solver; this probe asks whether that is the extra, and whether cooking alone (no
reading) adds the same, as an artist's own session would.

From one saved scene (a), it loads and saves again after each of:
  b  nothing            c  cooking frames 1 to 3      d  one reading
  e  a reading, then cooking frames 1 to 3            f  syncing every delayed node only
and lists, for each file, its size, the delayed nodes left, and the .hip's own entries that
were added, removed or changed size against (a): entry names and sizes only, no contents.
"""
from __future__ import annotations

import argparse
import os
import platform
import sys
import tempfile
import traceback
import uuid

try:
    import hou  # hython only
except ImportError:
    hou = None  # type: ignore

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_REPO, "python"))

from synapse.sims import h22_recipes as R  # noqa: E402
from synapse.sims import receipt as RC  # noqa: E402
from synapse.sims import smart_cache as S  # noqa: E402

SCHEMA = "smart_cache_hip_growth_probe/v1"


def entries(path):
    """Name -> size of each entry of a .hip (a cpio archive, "070707" headers)."""
    out = {}
    with open(path, "rb") as fh:
        data = fh.read()
    i = 0
    while i + 76 <= len(data):
        head = data[i:i + 76]
        if head[:6] != b"070707":
            out[f"<not cpio from byte {i}: starts {data[i:i + 8].hex()}>"] = len(data) - i
            break
        namesize = int(head[59:65], 8)
        filesize = int(head[65:76], 8)
        name = data[i + 76:i + 76 + namesize - 1].decode("utf-8", "replace")
        if name == "TRAILER!!!":
            break
        out[name] = out.get(name, 0) + filesize
        i += 76 + namesize + filesize
    return out


def diff(a, b, top=40):
    added = sorted(((n, b[n]) for n in b if n not in a), key=lambda x: -x[1])
    removed = sorted(((n, a[n]) for n in a if n not in b), key=lambda x: -x[1])
    changed = sorted(((n, a[n], b[n]) for n in a if n in b and a[n] != b[n]),
                     key=lambda x: -abs(x[2] - x[1]))
    return {"added": len(added), "added_bytes": sum(s for _, s in added),
            "removed": len(removed), "changed": len(changed),
            "changed_bytes": sum(y - x for _, x, y in changed),
            "largest_added": added[:top], "largest_changed": changed[:top],
            "removed_names": [n for n, _ in removed[:top]]}


def delayed_left():
    return sum(1 for n in hou.node("/obj").allSubChildren()
               if getattr(n, "isDelayedDefinition", lambda: False)())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--tmp", required=True)
    a = ap.parse_args(sys.argv[1:])
    doc = {"schema": SCHEMA, "run_id": uuid.uuid4().hex, "platform": platform.platform(),
           "exit_status": "not_run", "items": [], "files": {}}
    items = []

    def save(status="fail"):
        doc["items"] = [i.to_dict() for i in items]
        doc["exit_status"] = status
        RC.write_receipt(RC.finalize(doc, {"<TMP>": tempfile.gettempdir(), "<REPO>": _REPO,
                                           "<WORK>": a.tmp}), a.out)

    if hou is None:
        save("not_run")
        return 1
    if os.listdir(a.tmp):
        doc["error"] = "temp folder not empty"
        save()
        return 1
    try:
        hou.hipFile.clear(suppress_save_prompt=True)
        base = os.path.join(a.tmp, "a.hip")
        hou.hipFile.save(base)
        container = hou.node("/obj").createNode("geo", "smart_a")
        built = R.mpm_sand_pile(container)
        cache = R.cache_sim_versioned(hou.node(built["sim_node"]), name="sand_cache",
                                      frame_range=(1, 48))["cache_node"]
        sim = built["sim_node"]
        hou.hipFile.save(base)
        hou.hipFile.load(base, suppress_save_prompt=True)
        hou.hipFile.save(base)                      # (a): loaded once, saved, never read

        def cook():
            for f in (1, 2, 3):
                hou.setFrame(f)
                hou.node(sim).cook(force=False)

        def read():
            S.fingerprint(hou.node(cache), hou, list(range(1, 49)))

        def sync_only():
            todo = [hou.node("/obj/smart_a")]
            while todo:
                n = todo.pop()
                if n.isDelayedDefinition():
                    with hou.undos.disabler():
                        n.syncDelayedDefinition()
                todo += list(n.children())

        steps = {"b_nothing": [], "c_cooked": [cook], "d_read": [read],
                 "e_read_then_cooked": [read, cook], "f_synced_only": [sync_only]}
        ref = entries(base)
        doc["files"]["a_saved_never_read"] = {"bytes": os.path.getsize(base),
                                              "entries": len(ref)}
        for name, acts in steps.items():
            it = RC.AssayItem(len(items) + 1, name)
            items.append(it)
            hou.hipFile.load(base, suppress_save_prompt=True)
            delayed_before = delayed_left()
            for act in acts:
                act()
            path = os.path.join(a.tmp, f"{name}.hip")
            hou.hipFile.save(path)
            row = {"bytes": os.path.getsize(path), "delayed_before": delayed_before,
                   "delayed_after": delayed_left(), "against_a": diff(ref, entries(path))}
            doc["files"][name] = row
            it.passed({"bytes": row["bytes"], "delayed_after": row["delayed_after"]})
            save()
            print(f"[{name}] {row['bytes']} bytes, delayed {delayed_before} -> "
                  f"{row['delayed_after']}, added {row['against_a']['added']} entries "
                  f"({row['against_a']['added_bytes']} B), changed "
                  f"{row['against_a']['changed']} ({row['against_a']['changed_bytes']} B)")
        save("pass")
    except Exception:  # noqa: BLE001
        doc["error"] = traceback.format_exc()
        save()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
