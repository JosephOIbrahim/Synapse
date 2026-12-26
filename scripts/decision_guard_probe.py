"""What only real Houdini can answer about guarding a decision. Run: hython scripts/decision_guard_probe.py

Clears the open scene and builds small ones of its own. Saves only into a new temp folder,
which it removes. Prints one JSON line per check and a count. ok is true where the setting is
found under the names that this Houdini gives its node types and parameters."""
import json
import os
import shutil
import sys
import tempfile
import time

import hou

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "python"))

from synapse.server import decided_nodes  # noqa: E402
from synapse.server.decision_guard import in_scene  # noqa: E402

RESULTS = []


def check(name, expected, measure):
    try:
        measured = measure()
        row = {"check": name, "ok": measured == expected, "measured": measured}
        if not row["ok"]:
            row["expected"] = expected
    except Exception as exc:  # noqa: BLE001 -- the other checks still run
        row = {"check": name, "ok": False, "measured": "%s: %s" % (type(exc).__name__, exc)}
    RESULTS.append(row["ok"])
    print(json.dumps(row, sort_keys=True, default=str), flush=True)


def new_node(parent, kind, name, **values):
    node = parent.createNode(kind, name)
    for said, value in values.items():
        parm = node.parm(decided_nodes.real_parm(node, said))      # it answers with a name
        if parm is None:
            raise ValueError("%s has no %s" % (node.type().name(), said))
        parm.set(value)
    return node


def guarded(line):
    """[(node name, decided value or limit)], and the parameter names for the record."""
    found = in_scene(hou, line)
    if not found.targets:
        return "note: %s" % found.why
    print(json.dumps({"line": line, "parms": sorted({str(t.get("parm", "whole node")) for t in found.targets})}), flush=True)
    out = []
    for t in found.targets:
        kept = t.get("value", t.get("high", t.get("low", "whole")))
        out.append([t["node"].rsplit("/", 1)[-1], round(kept, 4) if isinstance(kept, float) else kept])
    return out


def build():
    hou.hipFile.clear(suppress_save_prompt=True)
    stage, obj = hou.node("/stage"), hou.node("/obj")
    made = {}

    def make(parent, kind, name, values):
        try:
            made[name] = new_node(parent, kind, name, **values)
        except Exception as exc:  # noqa: BLE001 -- said, and the others are still built
            RESULTS.append(False)
            print(json.dumps({"check": "build " + name, "ok": False, "measured": str(exc)}), flush=True)
    for parent, kind, name, values in (
            (stage, "light", "key", {"exposure": 5.5}), (stage, "light", "fill", {"exposure": 2.0}),
            (stage, "domelight", "sky", {"exposure": 0.5}), (stage, "distantlight", "sun", {"exposure": 1.5}),
            (stage, "camera", "shotcam", {"focalLength": 35.0, "fStop": 2.8}),
            (stage, "karmarendersettings", "karma", {"samplesperpixel": 128}),
            (stage, "materiallibrary", "mats", {}), (obj, "geo", "cloth", {})):
        make(parent, kind, name, values)
    for parent, kind, name, values in (
            ("mats", "mtlxstandard_surface", "hero_metal", {"specular_roughness": 0.3}),
            ("cloth", "vellumsolver", "vellumsolver1", {"substeps": 5}), ("cloth", "filecache", "cache", {})):
        if parent in made:
            make(made[parent], kind, name, values)
    return made


def main():
    if hou.isUIAvailable():
        sys.exit("Run this with hython: it clears the open scene.")
    folder = tempfile.mkdtemp(prefix="synapse_decisions_")
    try:
        made = build()
        for line, expected in (
                ("the key stays at 5.5", [["key", 5.5]]),
                ("the key exposure never goes above 6", [["key", 6.0]]),
                ("the sky stays at 0.5", [["sky", 0.5]]),
                ("the sun exposure stays at 1.5", [["sun", 1.5]]),
                ("the camera stays at 35mm", [["shotcam", 35.0]]),
                ("the lens stays at 35mm and the f stop at 2.8", [["shotcam", 35.0], ["shotcam", 2.8]]),
                ("never more than 256 samples on this show", [["karma", 256]]),
                ("the hero metal roughness stays at 0.3", [["hero_metal", 0.3]]),
                ("the cloth stays at 5 substeps", [["vellumsolver1", 5]]),
                ("the camera is locked", [["shotcam", "whole"]]),
                ("never set the key to 9 again", "note: rule"),
                ("nobody publishes before the sup signs off", "note: rule")):
            check(line, expected, lambda line=line: guarded(line))
        check("xpu is read as this node's own menu value", True, lambda: [
            t["parm"] for t in in_scene(hou, "we always render on xpu").targets] != [])
        check("a position lock covers t and r", 6, lambda: len(in_scene(hou, "the key position is locked").targets))
        check("the key color lock covers its three parts", 3, lambda: len(in_scene(hou, "the key color is locked").targets))

        def follows_save_as_and_rename():
            found = in_scene(hou, "the key stays at 5.5")
            decided_nodes.mark(hou, found.targets)
            path = os.path.join(folder, "shot_v002.hip").replace("\\", "/")
            hou.hipFile.save(file_name=path)
            hou.hipFile.load(path, suppress_save_prompt=True, ignore_load_warnings=True)
            hou.node("/stage/key").setName("hero_key")
            return "/stage/key" in json.dumps(hou.node("/stage/hero_key").userDataDict())
        check("the node keeps its mark through Save As and a rename", True, follows_save_as_and_rename)

        def speed():
            parent = hou.node("/obj")
            for i in range(600):
                parent.createNode("geo", "filler_%d" % i)
            start = time.perf_counter()
            in_scene(hou, "the camera stays at 35mm")
            return round(time.perf_counter() - start, 2)
        try:
            print(json.dumps({"check": "seconds to look through 600 more nodes", "measured": speed()}), flush=True)
        except Exception as exc:  # noqa: BLE001 -- a timing, not a check
            print(json.dumps({"check": "speed", "measured": str(exc)}), flush=True)
    finally:
        hou.hipFile.clear(suppress_save_prompt=True)
        shutil.rmtree(folder, ignore_errors=True)
    print(json.dumps({"ok": sum(RESULTS), "of": len(RESULTS)}), flush=True)


if __name__ == "__main__":
    main()
