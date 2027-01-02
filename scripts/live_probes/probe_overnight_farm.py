"""Does an overnight render keep its frames, and refuse stand-ins and old caches, on this Houdini build?

    hython scripts/live_probes/probe_overnight_farm.py --build 22.0.508 [--only cut|exam|cache] [--frames 120] [--out report.json]

Needs a Houdini licence. CPU rendering only. Three parts, all through the shipped service:

cut   Eight small frames, or as many as --frames says. After three are finished, or half
      of a longer job, the probe ends the render's own controller, as a power cut would.
      The render must come back as incomplete with those frames kept, then render only the
      missing ones after a second submit, and the report must match the files on disk.
exam  The six planted stand-ins must be refused by name and the ten clean scenes prepared.
      The box-by-Configure-Stage cases use Houdini's real Configure Stage node.
cache A File Cache under Houdini's own default name ($HIPNAME), written by SYNAPSE and
      brought into the stage. Fresh, it must be prepared as up to date. After an edit above
      it, a final must be refused by name and a preview prepared. A second, outdated cache
      that the picture does not read must not be mentioned.

It writes in a new temporary folder, which stays for a look. Picture quality, GPU memory
beside a local model, and sleep are not tested here. Exit 0 only when every part passes.
"""
import argparse
import hashlib
import json
import os
import signal
import sys
import tempfile
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "tests/farm_fakes/cases")]
from probe_render_farm import save_scene, wait

ENDED = {"complete", "incomplete", "failed", "cancelled"}


def plan(name, scene, node, folder, frames, size=256, samples=8):
    return {"request_id": name, "source_hip": scene, "source_node": node, "frames": frames,
            "output_root": str(folder), "width": size, "height": size, "samples": samples,
            "time_limit_minutes": 30, "disk_limit_gb": 5}


def good_on_disk(job):
    """The frames whose picture still has the checksum in the record, read here and not by the farm."""
    return sorted(o["frame"] for o in job["outputs"] if Path(o["path"]).is_file()
                  and hashlib.sha256(Path(o["path"]).read_bytes()).hexdigest() == o["sha256"])


def cut(service, folder, count=8):
    scene, node = save_scene(folder)
    enough, seconds = 3 if count < 16 else count // 2, 900 + 60 * count
    service.prepare(plan("cut", scene, node, folder, "1-%d" % count, 1024 if count < 16 else 256, 64 if count < 16 else 8))
    job = wait(service, "cut", ENDED | {"prepared"}, seconds)
    if job["state"] != "prepared":
        return ["not prepared: " + job["note"]], {}
    service.submit("cut", job["digest"])
    receipts = lambda: list(Path(job["job_dir"]).glob("native/*/frames/*.json"))
    limit = time.monotonic() + seconds
    while len(receipts()) < enough and time.monotonic() < limit:
        time.sleep(0.2)
    os.kill(service.get_job("cut")["metadata"]["supervisor"]["pid"], signal.SIGTERM)
    time.sleep(5)
    night = wait(service, "cut", ENDED, 60)
    kept = {o["frame"]: o["sha256"] for o in night["outputs"]}
    faults = []
    if night["state"] != "incomplete" or not enough <= len(kept) < count:
        return ["after the cut it was %s with %d frames: %s" % (night["state"], len(kept), night["note"])], night
    if good_on_disk(night) != sorted(kept) or "%d of %d frames" % (len(kept), count) not in night["metadata"]["report_text"]:
        faults.append("the morning report does not match the files")
    started = service.submit("cut", job["digest"], 2)
    done = wait(service, "cut", ENDED, seconds)
    if done["state"] != "complete":
        return ["the second run ended %s: %s" % (done["state"], done["note"] or started["note"])], done
    if good_on_disk(done) != list(range(1, count + 1)):
        faults.append("the files do not match the last report")
    if any(o["sha256"] != kept.get(o["frame"], o["sha256"]) for o in done["outputs"]):
        faults.append("a kept frame changed")
    twice = json.loads(next(p for p in Path(job["job_dir"]).glob("native/*/render-started.json")
                            if len(json.loads(p.read_text())["frames"]) < count).read_text())["frames"]
    if set(twice) & set(kept):
        faults.append("a finished frame was rendered again")
    return faults, {"kept": sorted(kept), "second_run": twice, "report": night["metadata"]["report_text"]}


def exam_scene(folder, body, mask=None, load=True):
    import hou
    from stand_in_cases import write
    hou.hipFile.clear(suppress_save_prompt=True)
    stage, last = hou.node("/stage"), None
    for kind, values in (("sublayer", {"filepath1": str(write(folder, body)).replace("\\", "/")}),
                         ("camera", {"primpath": "/cameras/probe", "tz": 7.0}),
                         ("karmarendersettings", {"camera": "/cameras/probe"}),
                         ("configurestage", {
                             **({"editpopulate": "set", "populatepaths": " ".join(mask + ["/cameras", "/Render"])} if mask else {}),
                             **({} if load else {"editload": "set", "loadpaths": ""})})):
        node = stage.createNode(kind)
        for parm, value in values.items():
            node.parm(parm).set(value)
        if last is not None:
            node.setInput(0, last)
        last = node
    last.setDisplayFlag(True)
    hou.hipFile.save(str(folder / "exam.hip"))
    return hou.hipFile.path(), last.path()


def exam(service, folder):
    from stand_in_cases import CLEAN, PLANTED
    faults, told = [], {}
    for wanted, cases in (("failed", PLANTED), ("prepared", CLEAN)):
        for index, (name, (body, how)) in enumerate(cases.items()):
            place = folder / "{}_{}".format(wanted, index)
            place.mkdir()
            scene, node = exam_scene(place, body, **how)
            request = "exam-{}-{}".format(wanted, index)
            service.prepare(plan(request, scene, node, place, "1", 64, 1))
            job = wait(service, request, ENDED | {"prepared"}, 300)
            told[name] = [job["state"], job["note"]]
            if job["state"] != wanted or wanted == "failed" and "stand-ins" not in job["note"]:
                faults.append("%s: %s, %s" % (name, job["state"], job["note"]))
    return faults, told


def cache_scene(folder):
    """Two cached boxes, one of them brought into the stage. (the settings node, the used cache, its box, the other box)"""
    import hou
    from synapse.sims import cache_control
    scene, node = save_scene(folder)
    boxes, written = {}, {}
    for name in ("seen", "unseen"):
        geo = hou.node("/obj").createNode("geo", name)
        box = boxes[name] = geo.createNode("box")
        box.parm("ty").setExpression("$F * 0.1")
        fc = written[name] = geo.createNode("filecache::2.0", name + "_motion")
        fc.setInput(0, box)
        for part in ("f1", "f2", "f3"):
            fc.parm(part).deleteAllKeyframes()
        fc.parmTuple("f").set((1, 3, 1))
        fc.setDisplayFlag(True)
        cache_control.start(fc.path())
        cache_control.start(fc.path(), True)
        limit = time.monotonic() + 300
        while cache_control.status(fc.path())["state"] == "running" and time.monotonic() < limit:
            time.sleep(0.5)
        fc.parm("loadfromdisk").set(1)
    settings = hou.node(node)
    bring = hou.node("/stage").createNode("sopimport", "bring_in")
    bring.parm("soppath").set(written["seen"].path())
    bring.setInput(0, settings.inputs()[0])
    settings.setInput(0, bring)
    return settings, written["seen"], boxes["seen"], boxes["unseen"]


def cache(service, folder):
    import hou
    from synapse.sims import cache_control
    settings, used, box, other = cache_scene(folder)
    faults, told = [], {"in this session": cache_control.check(used.path())["says"]}
    other.parm("sizex").set(2)                          # the cache nobody looks at is outdated from the start

    def ask(name, wanted, purpose="final"):
        hou.hipFile.save()
        service.prepare({**plan("cache-" + name, hou.hipFile.path(), settings.path(), folder, "1-3", 64, 1), "purpose": purpose})
        job = wait(service, "cache-" + name, ENDED | {"prepared"}, 300)
        found = {c["path"]: c["state"] for c in job["metadata"].get("caches", [])}
        told[name] = [job["state"], job["note"], found]
        if job["state"] != wanted:
            faults.append("%s: %s, %s" % (name, job["state"], job["note"]))
        return job["note"], found

    if ask("fresh", "prepared")[1] != {used.path(): "up_to_date"}:
        faults.append("fresh: the caches it read were " + str(told["fresh"][2]))
    box.parm("sizex").set(3)
    if used.path() + ": Out of date" not in ask("edited", "failed")[0]:
        faults.append("edited: the refusal does not name the cache")
    if ask("preview", "prepared", "preview")[1] != {used.path(): "out_of_date"}:
        faults.append("preview: the caches it read were " + str(told["preview"][2]))
    return faults, told


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--build", required=True)
    parser.add_argument("--only", choices=("cut", "exam", "cache"))
    parser.add_argument("--frames", type=int, default=8, help="how many frames the cut job has")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    import hou
    from synapse.farm import package
    from synapse.farm.backend import NativeTopsBackend
    from synapse.farm.service import FarmService
    report = {"houdini": hou.applicationVersionString(), "faults": []}
    if {report["houdini"], package.QUALIFIED_BUILD} != {args.build}:
        report["faults"].append("this Houdini or farm/package.py is not " + args.build)
    else:
        folder = Path(tempfile.mkdtemp(prefix="synapse_overnight_probe_"))
        report["folder"] = str(folder)
        service = FarmService(folder / "journal", NativeTopsBackend(hfs=hou.getenv("HFS")))
        for name, part in (("cut", lambda s, f: cut(s, f, args.frames)), ("exam", exam), ("cache", cache)):
            if args.only in (None, name):
                try:
                    (folder / name).mkdir()
                    faults, report[name] = part(service, folder / name)
                except Exception:
                    faults = [traceback.format_exc()]
                report["faults"] += [name + ": " + fault for fault in faults]
    text = json.dumps(report, indent=2, default=str)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    print(text)
    print("FAIL" if report["faults"] else "PASS")
    return 1 if report["faults"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
