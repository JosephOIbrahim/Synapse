"""Does the Render Farm really render, and really stop, on this Houdini build?

    hython scripts/live_probes/probe_render_farm.py --build 22.0.508 [--out report.json]

Needs a Houdini licence, and a GPU for the workstation profile. Run it with an
empty profile folder; harness/release-5.105.9/check.py qualify does that.

The render worker is a separate process that reads QUALIFIED_BUILD from the
code on disk, so change that constant in the branch first. This probe refuses to
start until it names the build being tested. If the probe then fails, put the
constant back.

It saves a small neutral scene (sphere, camera, light) in a temporary folder and
sends it through the shipped service: two frames on the CPU profile, one on the
GPU profile, and one longer job that is cancelled. Every finished frame has to
pass the service's own checks and must not be black. How good a picture looks,
large scenes and a network farm are not tested here.
Prints JSON, then PASS or FAIL. Exit 0 only when every job ended as it should.
"""
import argparse
import json
import sys
import tempfile
import time
import traceback
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "python"), str(REPO)]

ENDED = {"complete", "failed", "cancelled"}


def save_scene(folder):
    """A lit sphere with one camera and one render product. (scene file, LOP path)"""
    import hou
    hou.hipFile.clear(suppress_save_prompt=True)
    stage = hou.node("/stage")
    last = None
    for kind, name, values in (
            ("sphere", "ball", {}),
            ("camera", "camera", {"primpath": "/cameras/probe", "tz": 7.0}),
            ("light", "key", {"primpath": "/lights/key", "tx": 1.0, "ty": 1.0, "tz": 3.0,
                              "xn__inputsexposure_control_wcb": "set", "xn__inputsexposure_vya": 4.0}),
            ("karmarendersettings", "settings", {"camera": "/cameras/probe"})):
        node = stage.createNode(kind, name)
        for parm, value in values.items():
            node.parm(parm).set(value)
        if last is not None:
            node.setInput(0, last)
        last = node
    last.setDisplayFlag(True)
    hou.hipFile.save(str(Path(folder) / "probe.hip"))
    return hou.hipFile.path(), last.path()       # the licence can change the extension


def brightest(path):
    import OpenImageIO as oiio
    return float(oiio.ImageBuf(str(path)).get_pixels(oiio.FLOAT)[..., :3].max())


def wait(service, request_id, done, seconds, pause=1.0):
    limit = time.monotonic() + seconds
    while True:
        job = service.refresh(request_id)
        if job["state"] in done or time.monotonic() > limit:
            return job
        time.sleep(pause)


def run_job(service, scene, node, folder, profile, frames, cancel=False,
            size=256, samples=8, seconds=900, pause=1.0, brightness=brightest):
    """Send one job through the service. (faults, last job record)"""
    request_id = "probe-" + uuid.uuid4().hex[:12]
    job = service.prepare({"request_id": request_id, "source_hip": scene, "source_node": node,
                           "frames": frames, "output_root": str(folder), "profile_id": profile,
                           "width": size, "height": size, "samples": samples})
    if job["state"] != "failed":
        job = wait(service, request_id, ENDED | {"prepared"}, seconds, pause)
    if job["state"] != "prepared":
        service.cancel(request_id)
        return ["was not prepared: %s, %s" % (job["state"], job.get("note"))], job
    service.submit(request_id, job["digest"])
    if cancel:
        service.cancel(request_id)
    job = wait(service, request_id, ENDED, seconds, pause)
    if job["state"] not in ENDED:
        service.cancel(request_id)               # never leave a render running behind the probe
    wanted = "cancelled" if cancel else "complete"
    if job["state"] != wanted:
        return ["ended %s instead of %s: %s" % (job["state"], wanted, job.get("note"))], job
    if cancel:
        return [], job
    faults = [] if job["verified"] and job["verified_frames"] == frames else ["frames were not verified"]
    faults += ["frame %s is black" % o["frame"] for o in job["outputs"] if not brightness(o["path"]) > 0]
    return faults, job


def probe(build):
    import hou
    from synapse.farm import package
    from synapse.farm.backend import NativeTopsBackend
    from synapse.farm.service import FarmService
    report = {"houdini": hou.applicationVersionString(), "jobs": {}, "faults": []}
    if report["houdini"] != build:
        report["faults"].append("this is Houdini " + report["houdini"])
    if package.QUALIFIED_BUILD != build:
        report["faults"].append("farm/package.py still names " + package.QUALIFIED_BUILD)
    if report["faults"]:
        return report
    folder = Path(tempfile.mkdtemp(prefix="synapse_farm_probe_"))
    report["folder"] = str(folder)
    scene, node = save_scene(folder)
    # This installation, not the default folder: another build could be there.
    service = FarmService(folder / "journal", NativeTopsBackend(hfs=hou.getenv("HFS")))
    for name, options in {
            "cpu": {"profile": "local", "frames": [1, 2]},
            "gpu": {"profile": "workstation", "frames": [1]},
            "cancel": {"profile": "local", "frames": list(range(1, 11)), "cancel": True,
                       "size": 1024, "samples": 128}}.items():
        faults, job = run_job(service, scene, node, folder, **options)
        report["jobs"][name] = {"state": job["state"], "note": job.get("note"),
                                "outputs": job.get("outputs"), "faults": faults}
        report["faults"] += [name + ": " + fault for fault in faults]
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--build", required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    try:
        report = probe(args.build)
    except Exception:
        report = {"faults": [traceback.format_exc()]}
    text = json.dumps(report, indent=2, default=str)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    print(text)
    print("FAIL" if report["faults"] else "PASS")
    return 1 if report["faults"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
