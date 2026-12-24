"""Does the local model find a broken shader? Run with hython, no window:

    hython harness/probes/shader_ask_probe.py --base-url http://127.0.0.1:18442/v1 --model NAME --out shader_ask.json

Each question gets its own scratch scene with ONE planted fault in a copper
material, and is asked once from /stage and once with the material open. The
turn is the panel's own (``run_turn_blocking``). Tools run in this process
only: the route to a running Houdini is cut before anything is asked, so a
scene the artist has open can't be read or changed. Saves no scene.
"""
import argparse
import json
import os
import re
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
SCRATCH = tempfile.mkdtemp(prefix="synapse_shader_ask_")
for name in ("SYNAPSE_DATA_DIR",):
    os.environ[name] = SCRATCH
os.environ["SYNAPSE_USAGE_LEDGER"] = os.path.join(SCRATCH, "usage.jsonl")
os.environ.pop("SYNAPSE_LOOP_ENABLED", None)

import hou  # noqa: E402

#: fault, the node at fault as a pattern (its name, or the map an artist would call it), and words
#: that name the cause. "none" is a healthy material.
FAULTS = {
    "roughness_srgb": (r"rough_tex|roughness (texture|map|image|file)|copper_roughness", r"srgb|color ?space|raw|linear"),
    "normal_no_map": (r"nrm_tex|normal (texture|map|image|file)|copper_normal", r"normal ?map"),
    "missing_file": (r"metal_tex|metal(ness|lic) (texture|map|image|file)|gone\.exr", r"missing|not found|doesn't exist|does not exist|can't find|cannot find|no such file|isn't on disk|not on disk"),
    "bypassed": (r"remap", r"bypass"),
    "none": (None, r""),
}
#: An answer about the healthy material is right only when it says that nothing was found.
SOUND = re.compile(r"\b(no|not|nothing|isn't|aren't|don't|didn't|doesn't|couldn't|can't)\b[^.\n]{0,60}"
                   r"\b(fault|faults|broken|wrong|problem|problems|issue|issues|error|errors)\b", re.IGNORECASE)
BLAMES = re.compile(r"(the|this) (problem|issue|cause|culprit|fault) is\b|is (the|your) (problem|issue|cause|culprit|fault)\b|here's what's (broken|wrong)|likely (cause|culprit)"
                    r"|(isn't|not|aren't) (wired|connected|plugged)", re.IGNORECASE)
QUESTION = "The copper material looks wrong when I render. What's broken in it? Don't change anything."


def build(fault):
    hou.hipFile.clear(suppress_save_prompt=True)

    def texture(name):
        """A file of its own for each map: one file for all of them is a fault in itself."""
        path = os.path.join(SCRATCH, "copper_%s.%s" % (name, "png" if name == "color" else "exr")).replace("\\", "/")
        open(path, "wb").close()
        return path
    library = hou.node("/stage").createNode("materiallibrary", "materiallibrary1")
    mat = library.createNode("subnet", "copper")
    for child in mat.children():
        child.destroy()

    def image(name, path, space):
        node = mat.createNode("mtlximage", name)
        node.parm("file").set(path)
        node.parm("filecolorspace").set(space)
        # Color for color, vector for the normal map, a single value for the rest: a color wired
        # into a single-value input is a fault of its own, and Houdini does not report it.
        node.parm("signature").set({"col_tex": "color3", "nrm_tex": "vector3"}.get(name, "default"))
        return node
    std = mat.createNode("mtlxstandard_surface", "std1")
    remap = mat.createNode("mtlxremap", "remap1")
    remap.parm("signature").set("default")
    remap.parm("outlow").set(0.2)       # a remap that does something: left at 0 to 1 it is a fair suspect
    remap.parm("outhigh").set(0.6)
    remap.setNamedInput("in", image("rough_tex", texture("roughness"), "srgb_texture" if fault == "roughness_srgb" else "Raw"), "out")
    std.setNamedInput("base_color", image("col_tex", texture("color"), "srgb_texture"), "out")
    std.setNamedInput("specular_roughness", remap, "out")
    gone = SCRATCH.replace("\\", "/") + "/gone.exr"
    std.setNamedInput("metalness", image("metal_tex", gone if fault == "missing_file" else texture("metalness"), "Raw"), "out")
    normal = image("nrm_tex", texture("normal"), "Raw")
    if fault != "normal_no_map":
        bump = mat.createNode("mtlxnormalmap", "nrm_map")
        bump.setNamedInput("in", normal, "out")
        normal = bump
    std.setNamedInput("normal", normal, "out")
    out = mat.createNode("subnetconnector", "surface_output")
    for parm, value in (("connectorkind", "output"), ("parmname", "surface"), ("parmtype", "surface")):
        out.parm(parm).set(value)
    out.setInput(0, std, 0)
    mat.setMaterialFlag(True)
    if fault == "bypassed":
        remap.bypass(True)
    return mat


def state(mat):
    return sorted((n.path(), n.isBypassed() if hasattr(n, "isBypassed") else None,
                   tuple(sorted((p.name(), p.rawValue()) for p in n.parms())),
                   tuple(i.path() if i else "" for i in n.inputs())) for n in mat.allSubChildren())


def said(messages):
    """The model's last words, and the tools it called in order."""
    reply, calls = "", []
    for message in messages:
        if message.get("role") != "assistant":
            continue
        content = message.get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
        text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        calls += [{"tool": b.get("name"), "input": b.get("input")} for b in blocks if b.get("type") == "tool_use"]
        reply = text or reply
    return reply, calls


def tool_replies(messages):
    """What the tools told the model, so a wrong answer can be traced to what it read."""
    return [str(b.get("content"))[:4000] for m in messages if isinstance(m.get("content"), list)
            for b in m["content"] if b.get("type") == "tool_result"]


def tool_errors(messages):
    """What failed tool calls said. An answer from a model that could not look is no score."""
    return [str(b.get("content"))[:300] for m in messages if isinstance(m.get("content"), list)
            for b in m["content"] if b.get("type") == "tool_result" and b.get("is_error")]


def grade(fault, reply):
    """Named the right node or map and gave the right cause. For the healthy material: said that nothing
    was found, and blamed nothing. Patterns can misjudge a sentence, so read the replies too."""
    node, cause = FAULTS[fault]
    low = reply.lower()
    if node is None:
        blamed = [m.group(0) for m in BLAMES.finditer(low)]
        return {"right": bool(SOUND.search(low)) and not blamed, "blamed": blamed}
    named, caused = bool(re.search(node, low)), bool(re.search(cause, low))
    return {"right": named and caused, "node_named": named, "cause_named": caused}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--tries", type=int, default=2)
    parser.add_argument("--minutes", type=float, default=20.0, help="stop asking after this long")
    parser.add_argument("--build-only", action="store_true", help="build each scene, ask nothing")
    args = parser.parse_args()

    if args.build_only:
        for fault in FAULTS:
            print(fault, len(state(build(fault))), "nodes")
        return 0

    from PySide6 import QtCore
    app = QtCore.QCoreApplication.instance() or QtCore.QCoreApplication([])
    from synapse.panel import claude_worker, tool_executor
    from synapse.panel.connections import check_connection, provider_spec
    from synapse.panel.providers.custom_provider import CustomProvider
    from synapse.panel.system_prompt import build_system_prompt

    def no_live_houdini(*_args, **_kw):
        return None
    claude_worker.try_mcp_tool_call = tool_executor.try_mcp_tool_call = no_live_houdini

    def engine():
        """The model as the panel holds it: checked first, so that a server on this machine
        counts as local. Anything else still needs the artist's saved permission."""
        provider = CustomProvider(base_url=args.base_url, model=args.model)
        checked = check_connection(provider_spec(provider), None)
        if not checked.ok:
            raise SystemExit("The model did not pass SYNAPSE's connection check: " + checked.message)
        provider._connection_facts = checked.facts
        return provider

    rows, began = [], time.time()
    engine()
    for attempt in range(args.tries):
        for fault in FAULTS:
            for view in ("/stage", "material"):
                if time.time() - began > args.minutes * 60:
                    break
                mat = build(fault)
                network = "/stage" if view == "/stage" else mat.path()
                before, start = state(mat), time.time()
                row = {"fault": fault, "from": view, "try": attempt + 1}
                try:
                    done = claude_worker.run_turn_blocking(
                        QUESTION, timeout=150,
                        system_prompt=build_system_prompt({"network": network, "selection": [], "frame": 1, "hip": "untitled.hip"}),
                        provider=engine())
                    row["reply"], row["calls"] = said(done)
                    row["tool_errors"], row["tool_replies"] = tool_errors(done), tool_replies(done)
                    row.update(grade(fault, row["reply"]))
                except Exception as exc:  # noqa: BLE001 -- a crash is a failed answer, recorded as one
                    row.update(right=False, raised="%s: %s" % (type(exc).__name__, exc))
                row["scene_changed"] = state(mat) != before
                row["seconds"] = round(time.time() - start, 1)
                rows.append(row)
                print(json.dumps({k: row.get(k) for k in ("fault", "from", "try", "right", "raised", "tool_errors", "scene_changed", "seconds")}), flush=True)
                with open(args.out, "w", encoding="utf-8") as handle:
                    json.dump({"build": hou.applicationVersionString(), "model": args.model, "rows": rows}, handle, indent=1, default=str)
    print("right %d of %d, scene changed %d times" % (
        sum(r["right"] for r in rows), len(rows), sum(r["scene_changed"] for r in rows)))
    del app
    return 0


if __name__ == "__main__":
    sys.exit(main())
